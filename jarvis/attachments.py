"""Files and pictures you give Jarvis along with a request: screenshots, photos, PDFs, Office files, text.

An Attachment is read once, when you add it, into what the models need:
- pictures: a PNG/JPEG (base64), scaled down so it isn't huge;
- PDFs: the file itself (Claude reads PDFs natively) and its text (for the local model);
- Word, Excel, PowerPoint, text and code files: their text.
Only the standard library and Pillow/pypdf are used, so nothing extra has to be installed.
"""
from __future__ import annotations

import base64
import csv
import io
import os
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

MAX_FILES = 10
MAX_BYTES = 25 * 1024 * 1024  # per file
MAX_TEXT = 120_000  # characters of text kept per file for Claude
LOCAL_TEXT = 6_000  # characters per file for the small local model (it has a small memory)
IMAGE_LONG_EDGE = 1568

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".xml", ".html", ".htm", ".log",
            ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".cs", ".cpp", ".c", ".h", ".go", ".rs", ".rb", ".php",
            ".sql", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".ps1", ".bat", ".sh", ".css", ".srt",
            ".vtt", ".rtf", ".tex"}
OFFICE_EXT = {".docx", ".xlsx", ".pptx"}


class AttachmentError(ValueError):
    pass


@dataclass
class Attachment:
    name: str
    kind: str  # image, pdf or text
    media_type: str = ""
    data_b64: str = ""  # image or PDF bytes
    text: str = ""  # extracted text (documents; PDFs too)
    pages: int = 0
    note: str = ""  # e.g. "text only: pages 1-30"
    size: int = 0
    extra: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        icon = {"image": "🖼", "pdf": "📄", "text": "📝"}.get(self.kind, "📎")
        return f"{icon} {self.name}"

    # -- for Claude: Messages API content blocks
    def claude_blocks(self) -> list[dict]:
        if self.kind == "image":
            return [{"type": "image", "source": {"type": "base64", "media_type": self.media_type,
                                                 "data": self.data_b64}}]
        if self.kind == "pdf":
            return [{"type": "document", "title": self.name,
                     "source": {"type": "base64", "media_type": "application/pdf", "data": self.data_b64}}]
        return [{"type": "document", "title": self.name,
                 "source": {"type": "text", "media_type": "text/plain", "data": self.text[:MAX_TEXT] or "(empty)"}}]

    # -- for the local model: images go in the images list, documents as text
    def local_text(self) -> str:
        if self.kind == "image":
            return f"[Attached picture: {self.name}]"
        body = self.text[:LOCAL_TEXT]
        cut = " (cut short)" if len(self.text) > LOCAL_TEXT else ""
        return f"[Attached file: {self.name}{cut}]\n{body or '(no text found in it)'}\n[End of {self.name}]"


def describe(atts: list[Attachment]) -> str:
    """One line naming the attachments, put in front of the request."""
    if not atts:
        return ""
    return "The user attached: " + ", ".join(a.name for a in atts) + "."


# ---------------------------------------------------------------------------------------------- loading
def load(path: str | os.PathLike) -> Attachment:
    p = Path(path)
    if not p.is_file():
        raise AttachmentError(f"{p.name}: not a file")
    size = p.stat().st_size
    if size > MAX_BYTES:
        raise AttachmentError(f"{p.name} is {size // (1024 * 1024)} MB. The limit is {MAX_BYTES // (1024 * 1024)} MB.")
    ext = p.suffix.lower()
    raw = p.read_bytes()
    if ext in IMAGE_EXT:
        return from_image_bytes(raw, p.name)
    if ext == ".pdf":
        return from_pdf_bytes(raw, p.name)
    if ext == ".docx":
        return Attachment(p.name, "text", text=_cap(docx_text(raw)), size=size)
    if ext == ".xlsx":
        return Attachment(p.name, "text", text=_cap(xlsx_text(raw)), size=size)
    if ext == ".pptx":
        return Attachment(p.name, "text", text=_cap(pptx_text(raw)), size=size)
    if ext in TEXT_EXT or _looks_like_text(raw):
        text = _decode(raw)
        if ext == ".rtf":
            text = _strip_rtf(text)
        return Attachment(p.name, "text", text=_cap(text), size=size)
    raise AttachmentError(f"{p.name}: I can read pictures, PDFs, Word, Excel, PowerPoint and text files, "
                          f"not {ext or 'this kind of'} files.")


def from_image(img, name: str = "screenshot.png") -> Attachment:
    """A PIL image, e.g. pasted from the clipboard."""
    img = _fit(img)
    buf = io.BytesIO()
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        img.save(buf, format="PNG", optimize=False)
        media = "image/png"
    else:
        img = img.convert("RGB")
        img.save(buf, format="JPEG", quality=88)
        media = "image/jpeg"
    data = buf.getvalue()
    return Attachment(name, "image", media_type=media, data_b64=base64.b64encode(data).decode(), size=len(data),
                      extra={"width": img.width, "height": img.height})


def from_image_bytes(raw: bytes, name: str) -> Attachment:
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception as e:
        raise AttachmentError(f"{name}: couldn't open this picture ({e}).") from e
    if getattr(img, "n_frames", 1) > 1:
        img.seek(0)  # first frame of a GIF
    return from_image(img, name)


def from_pdf_bytes(raw: bytes, name: str) -> Attachment:
    text, pages = "", 0
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw))
        pages = len(reader.pages)
        parts = []
        for i, page in enumerate(reader.pages):
            if sum(len(x) for x in parts) > MAX_TEXT:
                break
            parts.append(f"--- page {i + 1} ---\n{page.extract_text() or ''}")
        text = "\n".join(parts)
    except Exception:
        pass  # Claude still reads the PDF itself; the local model just gets less
    return Attachment(name, "pdf", media_type="application/pdf", data_b64=base64.b64encode(raw).decode(),
                      text=_cap(text), pages=pages, size=len(raw))


# ---------------------------------------------------------------------------------------------- Office files
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _zip(raw: bytes, name: str) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as e:
        raise AttachmentError(f"This {name} file looks damaged.") from e


def docx_text(raw: bytes) -> str:
    z = _zip(raw, "Word")
    root = ET.fromstring(z.read("word/document.xml"))
    lines = []
    for para in root.iter(_W + "p"):
        bits = []
        for node in para.iter():
            if node.tag == _W + "t" and node.text:
                bits.append(node.text)
            elif node.tag == _W + "tab":
                bits.append("\t")
            elif node.tag in (_W + "br", _W + "cr"):
                bits.append("\n")
        lines.append("".join(bits))
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def xlsx_text(raw: bytes, max_rows: int = 2000) -> str:
    z = _zip(raw, "Excel")
    shared: list[str] = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(_S + "si"):
            shared.append("".join(t.text or "" for t in si.iter(_S + "t")))
    names = {}
    try:
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        targets = {r.get("Id"): r.get("Target") for r in rels}
        rid = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
        for sh in wb.iter(_S + "sheet"):
            t = targets.get(sh.get(rid), "")
            names["xl/" + t.lstrip("/").removeprefix("xl/")] = sh.get("name")
    except KeyError:
        pass
    sheets = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
    out = []
    for sheet in sheets:
        rows = []
        for row in ET.fromstring(z.read(sheet)).iter(_S + "row"):
            cells = {}
            for c in row.iter(_S + "c"):
                ref = c.get("r", "")
                col = _col_index(re.sub(r"\d", "", ref)) if ref else len(cells)
                v = c.find(_S + "v")
                typ = c.get("t")
                if typ == "s" and v is not None and v.text is not None:
                    val = shared[int(v.text)] if int(v.text) < len(shared) else ""
                elif typ == "inlineStr":
                    val = "".join(t.text or "" for t in c.iter(_S + "t"))
                else:
                    val = v.text if v is not None and v.text is not None else ""
                cells[col] = val
            if cells:
                rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
            if len(rows) >= max_rows:
                break
        buf = io.StringIO()
        csv.writer(buf).writerows(rows)
        out.append(f"--- sheet: {names.get(sheet, sheet.rsplit('/', 1)[-1])} ---\n{buf.getvalue().strip()}")
    return "\n\n".join(out)


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return max(0, n - 1)


def pptx_text(raw: bytes) -> str:
    z = _zip(raw, "PowerPoint")
    slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                    key=lambda n: int(re.findall(r"\d+", n)[-1]))
    out = []
    for i, name in enumerate(slides, 1):
        root = ET.fromstring(z.read(name))
        paras = []
        for para in root.iter(_A + "p"):
            line = "".join(t.text or "" for t in para.iter(_A + "t")).strip()
            if line:
                paras.append(line)
        out.append(f"--- slide {i} ---\n" + "\n".join(paras))
    return "\n\n".join(out)


# ---------------------------------------------------------------------------------------------- helpers
def _fit(img):
    w, h = img.size
    scale = min(1.0, IMAGE_LONG_EDGE / max(w, h))
    if scale < 1.0:
        img = img.resize((max(1, round(w * scale)), max(1, round(h * scale))))
    return img


def _cap(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "\n[…the rest was cut off]"


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _looks_like_text(raw: bytes) -> bool:
    sample = raw[:4096]
    if not sample or b"\x00" in sample:
        return False
    try:
        sample.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _strip_rtf(text: str) -> str:
    text = re.sub(r"\\par[d]? ?", "\n", text)
    text = re.sub(r"\{\\\*[^{}]*\}", "", text)
    text = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", text)
    return re.sub(r"[{}]", "", text).strip()


def from_clipboard():
    """What's on the clipboard as attachments: a copied picture or screenshot (Win+Shift+S), or files copied in
    File Explorer. Returns (attachments, errors), or None if the clipboard has neither."""
    try:
        from PIL import ImageGrab

        got = ImageGrab.grabclipboard()
    except Exception:
        return None
    if got is None:
        return None
    if isinstance(got, list):
        atts, errors = [], []
        for path in got:
            try:
                atts.append(load(path))
            except AttachmentError as e:
                errors.append(str(e))
        return atts, errors
    return [from_image(got, "pasted picture.png")], []
