"""Structure-aware chunking.

- Chunks never cross a heading, and carry the heading trail as context.
- A long table is split between rows and every piece repeats the header row.
- Short neighbours merge; long text splits on sentences (including the Hindi danda)
  with a small overlap.
"""

import hashlib
import re
from dataclasses import dataclass

from .parsers import Block

TARGET = 1000
OVERLAP = 120


@dataclass
class Piece:
    text: str
    heading: str
    kind: str
    page: int | None

    @property
    def embed_text(self) -> str:
        return f"{self.heading}\n{self.text}" if self.heading else self.text

    @property
    def hash(self) -> str:
        return hashlib.sha256(f"{self.kind}\0{self.embed_text}".encode()).hexdigest()


def _split_long(text: str) -> list[str]:
    if len(text) <= TARGET:
        return [text]
    units = []
    for unit in re.split(r"(?<=[.!?।॥])\s+|\n+", text):
        while len(unit) > TARGET:
            cut = unit.rfind(" ", TARGET // 2, TARGET)
            cut = cut if cut > 0 else TARGET
            units.append(unit[:cut])
            unit = unit[cut:].strip()
        if unit:
            units.append(unit)
    out, current = [], ""
    for unit in units:
        if current and len(current) + len(unit) + 1 > TARGET:
            out.append(current)
            tail = current[-OVERLAP:]
            tail = tail[tail.find(" ") + 1 :] if " " in tail else ""
            current = tail if len(tail) + len(unit) < TARGET else ""
        current = f"{current} {unit}".strip()
    if current:
        out.append(current)
    return out


def _split_table(text: str) -> list[str]:
    lines = text.split("\n")
    if len(text) <= TARGET or len(lines) < 4:
        return _split_long(text) if len(text) > TARGET * 4 else [text]
    head, rows = "\n".join(lines[:2]), lines[2:]
    out, current = [], []
    size = len(head)
    for row in rows:
        if current and size + len(row) > TARGET:
            out.append("\n".join([head, *current]))
            current, size = [], len(head)
        current.append(row)
        size += len(row) + 1
    out.append("\n".join([head, *current]))
    return out


def chunk(blocks: list[Block], title: str) -> list[Piece]:
    trail: list[tuple[int, str]] = []
    pieces: list[Piece] = []
    seen: set[str] = set()

    def add(text: str, kind: str, page: int | None):
        heading = " > ".join([title, *(t for _, t in trail if t != title)])[:500]
        piece = Piece(text, heading, kind, page)
        last = pieces[-1] if pieces else None
        if (kind == "text" and last and last.kind == "text" and last.heading == heading
                and last.page == page and len(last.text) + len(text) + 2 <= TARGET):  # fmt: skip
            seen.discard(last.hash)
            last.text = f"{last.text}\n\n{text}"
            seen.add(last.hash)
            return
        if piece.hash not in seen:  # repeated page headers and footers
            seen.add(piece.hash)
            pieces.append(piece)

    for block in blocks:
        if block.kind == "heading":
            trail = [h for h in trail if h[0] < block.level] + [(block.level, block.text)]
        elif block.kind == "table":
            for part in _split_table(block.text):
                add(part, "table", block.page)
        else:
            for part in _split_long(block.text.strip()):
                add(part, "text", block.page)
    return pieces
