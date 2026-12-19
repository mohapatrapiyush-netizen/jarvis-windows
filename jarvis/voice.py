"""Speech to text on this PC: microphone via sounddevice, transcription with faster-whisper (offline)."""
from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
RATE = 16000
BLOCK = 480  # 30 ms


class VoiceUnavailable(RuntimeError):
    pass


def end_of_speech(levels: list[float], block_s: float, floor: float, silence_s: float = 1.0) -> tuple[bool, bool]:
    """Given RMS levels so far, return (heard_speech, finished). Pure, so it can be tested."""
    threshold = max(floor * 3.0, 0.012)
    heard = False
    quiet = 0.0
    for lvl in levels:
        if lvl >= threshold:
            heard = True
            quiet = 0.0
        elif heard:
            quiet += block_s
    return heard, heard and quiet >= silence_s


class Voice:
    def __init__(self, model_name: str = "base.en"):
        self.model_name = model_name
        self._model = None
        self._lock = threading.Lock()
        self.error: str | None = None

    def preload(self) -> None:
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        with self._lock:
            if self._model is not None:
                return self._model
            try:
                from faster_whisper import WhisperModel
            except ImportError as e:
                self.error = "Voice needs faster-whisper (pip install faster-whisper)."
                raise VoiceUnavailable(self.error) from e
            # int8 on CPU keeps base.en fast on any laptop; the model downloads once (~150 MB).
            self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
            return self._model

    def record(self, stop: threading.Event, on_level=None, max_seconds: float = 20.0,
               no_speech_timeout: float = 7.0):
        """Record until the speaker pauses, `stop` is set, or time runs out. Returns float32 mono audio."""
        try:
            import numpy as np
            import sounddevice as sd
        except ImportError as e:
            raise VoiceUnavailable("Voice needs sounddevice and numpy.") from e
        chunks: list = []
        levels: list[float] = []
        block_s = BLOCK / RATE
        start = time.monotonic()
        try:
            with sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK) as stream:
                while not stop.is_set():
                    data, _ = stream.read(BLOCK)
                    mono = data[:, 0].copy()
                    chunks.append(mono)
                    lvl = float(np.sqrt(np.mean(mono * mono)) if mono.size else 0.0)
                    levels.append(lvl)
                    if on_level:
                        on_level(lvl)
                    elapsed = time.monotonic() - start
                    calib = levels[: max(1, int(0.3 / block_s))]
                    floor = float(np.median(calib)) if calib else 0.0
                    heard, finished = end_of_speech(levels[len(calib):], block_s, floor)
                    if finished or elapsed > max_seconds or (not heard and elapsed > no_speech_timeout):
                        break
        except Exception as e:  # no microphone, device busy, privacy setting off
            raise VoiceUnavailable(f"Can't use the microphone: {e}. Check Settings > Privacy & security > "
                                   "Microphone, and let desktop apps use it.") from e
        if not chunks:
            return None
        return np.concatenate(chunks)

    def transcribe(self, audio) -> str:
        if audio is None or len(audio) < RATE * 0.3:
            return ""
        model = self._load()
        segments, _info = model.transcribe(audio, language="en" if self.model_name.endswith(".en") else None,
                                           beam_size=1, vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()
