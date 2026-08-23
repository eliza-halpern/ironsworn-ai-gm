"""
ingest.chunk — layout-aware chunking of a rules document.

Fixed-size token chunking destroys the thing being extracted: split a weapon
table between the name column and the damage column and you get two chunks,
neither of which is a rule. So chunks follow the document's own structure.

Three unit types, matching how rulebooks actually present rules:

    move     a heading through the next same-or-higher heading — one move,
             one IR node
    table    a whole markdown table, never split
    section  page- or chapter-level, for cross-cutting mechanics that no
             move-level chunk can see (momentum burn is defined chapters away
             from every move that uses it)

Every chunk carries its source line span. Provenance is not decoration: without
it a scored divergence cannot be triaged into "misread the page" versus "read
it right and encoded it wrong", the review UI has nothing to link to, and the
extraction cannot be audited at all.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional

__all__ = ["Chunk", "chunk_document", "find_move_chunks"]

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
TABLE_ROW_RE = re.compile(r"^\s*\|?.*\|.*$")


@dataclass
class Chunk:
    """One semantic unit of a rules document, with its source span."""

    kind: str                      # "move" | "table" | "section"
    title: str
    text: str
    line_start: int                # 1-indexed, inclusive
    line_end: int                  # 1-indexed, inclusive
    level: int = 0                 # heading depth
    parent: Optional[str] = None   # enclosing section title
    tables: List[str] = field(default_factory=list)

    @property
    def span(self) -> List[int]:
        return [self.line_start, self.line_end]

    def source_ref(self, prefix: str = "SRD") -> str:
        return f"{prefix}:{self.line_start}"

    def slug(self) -> str:
        """
        A stable id from the heading.

        The heading is the reliable source for a move's identity — asked to
        infer an id from trigger text alone, a model will produce plausible
        inventions like `take_action` for Face Danger. So the id comes from
        here and the extractor is never asked for one.

        Order matters: the qualifier is stripped *before* punctuation, or
        "Face Danger: Adventure Move" loses its colon and survives whole.
        """
        text = self.title.lower()
        text = re.sub(r"\s*:.*$", "", text)             # "Face Danger: Adventure Move"
        text = re.sub(r"[^\w\s-]", "", text)
        return re.sub(r"[\s-]+", "_", text.strip())

    def word_count(self) -> int:
        return len(self.text.split())


def _headings(lines: List[str]) -> List[tuple]:
    out = []
    for i, line in enumerate(lines):
        m = HEADING_RE.match(line)
        if m:
            out.append((i, len(m.group(1)), m.group(2)))
    return out


def _extract_tables(text: str) -> List[str]:
    """Whole markdown tables, kept intact. A split table is not a rule."""
    tables, current = [], []
    for line in text.split("\n"):
        if TABLE_ROW_RE.match(line) and line.count("|") >= 2:
            current.append(line)
        else:
            if len(current) >= 2:
                tables.append("\n".join(current))
            current = []
    if len(current) >= 2:
        tables.append("\n".join(current))
    return tables


def chunk_document(text: str, move_level: Optional[int] = None,
                   min_words: int = 12) -> List[Chunk]:
    """
    Split *text* into chunks at heading boundaries.

    *move_level* is the heading depth at which one heading means one move. When
    omitted it is inferred as the deepest level that has several siblings, which
    is what a rules chapter looks like — a handful of section headings, each
    containing many move headings.
    """
    lines = text.split("\n")
    heads = _headings(lines)
    if not heads:
        return [Chunk(kind="section", title="(document)", text=text,
                      line_start=1, line_end=len(lines))]

    if move_level is None:
        counts: Dict[int, int] = {}
        for _, level, _ in heads:
            counts[level] = counts.get(level, 0) + 1
        move_level = max(counts, key=lambda lv: (counts[lv], lv))

    chunks: List[Chunk] = []
    section_stack: Dict[int, str] = {}

    for idx, (line_no, level, title) in enumerate(heads):
        end = heads[idx + 1][0] - 1 if idx + 1 < len(heads) else len(lines) - 1
        # A move chunk runs to the next heading at the same level or shallower,
        # so its subsections travel with it.
        if level == move_level:
            for later_line, later_level, _ in heads[idx + 1:]:
                if later_level <= level:
                    end = later_line - 1
                    break
            else:
                end = len(lines) - 1

        body = "\n".join(lines[line_no:end + 1]).strip()
        section_stack[level] = title
        parent = next((section_stack[lv] for lv in sorted(section_stack, reverse=True)
                       if lv < level), None)

        kind = "move" if level == move_level else "section"
        chunk = Chunk(kind=kind, title=title, text=body,
                      line_start=line_no + 1, line_end=end + 1,
                      level=level, parent=parent,
                      tables=_extract_tables(body))
        if chunk.word_count() >= min_words or chunk.tables:
            chunks.append(chunk)

    return chunks


def find_move_chunks(chunks: List[Chunk], known_ids: Optional[List[str]] = None) -> List[Chunk]:
    """
    Chunks that look like a move definition.

    *known_ids* biases selection toward a system whose move list is already
    known — used to measure extraction quality against a golden IR without also
    measuring whether the chunker found the right pages. Omit it for a system
    nobody has encoded, which is the real case.
    """
    moves = [c for c in chunks if c.kind == "move"]
    if known_ids is None:
        return moves
    wanted = set(known_ids)
    return [c for c in moves if c.slug() in wanted]
