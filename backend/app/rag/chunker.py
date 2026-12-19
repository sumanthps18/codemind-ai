"""Produce contiguous, addressable ranges using syntax boundaries where available."""

from dataclasses import dataclass
from itertools import pairwise

from app.rag.parser import Parsed


@dataclass
class Passage:
    start_line: int
    end_line: int
    content: str
    symbol: str | None


def chunk(content: str, parsed: Parsed, *, max_lines=64, max_chars=1800, overlap=5):
    lines = content.removesuffix("\n").split("\n")
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line) + 1)
    boundaries = {1: None, len(lines) + 1: None}
    # Only leading comments can belong to the next declaration. A trailing
    # comment on the previous function's return line must stay in that function.
    comments = {
        end + 1: start
        for start, end in parsed.comments
        if start <= len(lines) and lines[start - 1].lstrip().startswith(("#", "//", "/*"))
    }
    large_classes = set()
    for symbol in parsed.symbols:
        start, end = symbol.start_line, symbol.end_line
        if end > len(lines) or start > end:
            continue
        if symbol.parent and symbol.parent not in large_classes:
            continue
        if symbol.kind == "class" and (
            end - start >= max_lines or offsets[end] - offsets[start - 1] > max_chars
        ):
            large_classes.add(symbol.name)
        while start in comments:  # leading comment block
            start = comments[start]
        name = f"{symbol.parent}.{symbol.name}" if symbol.parent else symbol.name
        boundaries[start] = name
        boundaries.setdefault(end + 1, symbol.parent)

    points = sorted(boundaries)
    for section, stop in pairwise(points):
        start = section
        while start < stop:
            end = min(stop - 1, start + max_lines - 1)
            while end > start and offsets[end] - offsets[start - 1] > max_chars:
                end -= 1
            if end < stop - 1:  # prefer blank lines near a long passage boundary
                for candidate in range(end, max(start, end - 10), -1):
                    if not lines[candidate - 1].strip():
                        end = candidate
                        break
            text = "\n".join(lines[start - 1 : end])
            if text.strip():
                yield Passage(start, end, text, boundaries[section])
            if end >= stop - 1:
                break
            start = end + 1 - min(overlap, (end + 1 - start) // 3)
