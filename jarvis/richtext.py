"""A little Markdown for the chat transcript: headings, bullets, numbered lists, **bold**, *italic*, `code`
and fenced code blocks. Turns text into (text, tags) pieces that a Tk Text widget can insert."""
from __future__ import annotations

import re

INLINE = re.compile(r"(\*\*[^*\n]+\*\*|__[^_\n]+__|`[^`\n]+`|(?<![\w*])\*[^*\n]+\*(?![\w*])|\[[^\]\n]+\]\([^)\s]+\))")


def segments(text: str, base: str = "j") -> list[tuple[str, tuple[str, ...]]]:
    out: list[tuple[str, tuple[str, ...]]] = []
    lines = text.replace("\r\n", "\n").split("\n")
    in_code = False
    for i, line in enumerate(lines):
        nl = "\n" if i < len(lines) - 1 else ""
        if line.strip().startswith("```"):
            in_code = not in_code
            continue  # the fence itself isn't shown
        if in_code:
            out.append((line + "\n", (base, "codeblock")))
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            out += _inline(m.group(2), (base, "h"))
            out.append((nl, (base,)))
            continue
        m = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
        if m:
            depth = min(len(m.group(1)) // 2, 3)
            tag = f"bullet{depth}"
            out.append(("• ", (base, tag)))
            out += _inline(m.group(2), (base, tag))
            out.append((nl, (base, tag)))
            continue
        m = re.match(r"^(\s*)(\d+[.)])\s+(.*)$", line)
        if m:
            out.append((m.group(2) + " ", (base, "bullet0")))
            out += _inline(m.group(3), (base, "bullet0"))
            out.append((nl, (base, "bullet0")))
            continue
        if re.match(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$", line):
            out.append(("─" * 24 + nl, (base, "muted")))
            continue
        out += _inline(line, (base,))
        out.append((nl, (base,)))
    return [(t, tags) for t, tags in out if t]


def _inline(line: str, tags: tuple[str, ...]) -> list[tuple[str, tuple[str, ...]]]:
    out = []
    pos = 0
    for m in INLINE.finditer(line):
        if m.start() > pos:
            out.append((line[pos:m.start()], tags))
        tok = m.group(0)
        if tok.startswith(("**", "__")):
            out.append((tok[2:-2], tags + ("b",)))
        elif tok.startswith("`"):
            out.append((tok[1:-1], tags + ("code",)))
        elif tok.startswith("["):
            label, url = re.match(r"\[([^\]]+)\]\(([^)]+)\)", tok).groups()
            out.append((label, tags + ("link", "url:" + url)))
        else:
            out.append((tok[1:-1], tags + ("i",)))
        pos = m.end()
    if pos < len(line):
        out.append((line[pos:], tags))
    return out


def plain(text: str) -> str:
    """Markdown without the symbols, for reading aloud."""
    text = re.sub(r"```.*?```", " (code shown in the panel) ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"(\*\*|__|`)", "", text)
    text = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"\1", text)
    text = re.sub(r"^\s*#{1,6}\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.M)
    return re.sub(r"\n{2,}", "\n", text).strip()
