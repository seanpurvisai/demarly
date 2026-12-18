import re
from dataclasses import dataclass
from hashlib import sha256

_ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*)|$)")
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_INLINE_CODE = re.compile(r"(`+)[^`].*?\1(?!`)")
_WIKI = re.compile(r"(?<!\\)\[\[([^\[\]\n|#]{1,240})(?:[#|][^\[\]\n]*)?\]\]")
_RECORD_SIZE = 1800


@dataclass(frozen=True)
class Chunk:
    heading: str
    text: str
    start_line: int
    end_line: int


def digest(text: str) -> str:
    return sha256(text.encode()).hexdigest()


def prepare(body: str) -> tuple[list[Chunk], list[str]]:
    """Keep paragraph order, the current heading path and source line numbers."""
    chunks: list[Chunk] = []
    targets: set[str] = set()
    headings: dict[int, str] = {}
    paragraph: list[tuple[int, str]] = []
    fence = ""

    def flush() -> None:
        if not paragraph:
            return
        heading = " / ".join(headings.values())[:480]
        block: list[str] = []
        size = 0
        start = end = paragraph[0][0]
        for line_no, line in paragraph:
            for offset in range(0, max(1, len(line)), _RECORD_SIZE):
                part = line[offset : offset + _RECORD_SIZE]
                if block and size + 1 + len(part) > _RECORD_SIZE:
                    chunks.append(Chunk(heading, "\n".join(block), start, end))
                    block.clear()
                    size = 0
                if not block:
                    start = line_no
                block.append(part)
                size += len(part) + 1
                end = line_no
        text = "\n".join(block).strip()
        if text:
            chunks.append(Chunk(heading, text, start, end))
        paragraph.clear()

    for line_no, line in enumerate(body.split("\n"), 1):
        line = line.rstrip()
        fence_match = _FENCE.match(line)
        if fence:
            paragraph.append((line_no, line))
            if fence_match and fence_match[1].startswith(fence) and not fence_match[2].strip():
                fence = ""
                flush()
            continue
        if fence_match:
            flush()
            fence = fence_match[1]
            paragraph.append((line_no, line))
            continue
        atx = _ATX.match(line)
        setext = _SETEXT.match(line) if len(paragraph) == 1 else None
        if atx or setext:
            if atx:
                flush()
                level = len(atx[1])
                title = re.sub(r"[ \t]+#+$", "", atx[2] or "").strip()
            else:
                level = 1 if setext[1][0] == "=" else 2
                _, title = paragraph.pop()
            headings = {depth: name for depth, name in headings.items() if depth < level}
            headings[level] = title
            if title:
                targets.update(" ".join(match.lower().split()) for match in _WIKI.findall(_INLINE_CODE.sub("", title)))
            continue
        if line:
            paragraph.append((line_no, line))
            targets.update(" ".join(match.lower().split()) for match in _WIKI.findall(_INLINE_CODE.sub("", line)))
        else:
            flush()
    flush()
    return chunks, sorted(targets - {""})
