"""
ingest.pipeline — assemble extracted chunks into a Rule IR and score it.

Scope of the first run is deliberately narrow: **moves only**. The sheet schema
and resolution profiles live in a rulebook's opening chapter, not in its move
entries, so extracting them is a different problem with a different chunking
strategy. Mixing the two would produce one number that moves for unrelated
reasons — the same isolation applied everywhere else in this project.

So the assembled IR borrows the golden sheet and resolution, and every move is
extracted. What the score then measures is move extraction, and nothing else.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ingest.chunk import Chunk, chunk_document, find_move_chunks
from ingest.extract import ExtractedMove, MoveExtractor
from ingest.provider import Provider
from ruleir.schema import RuleIR

__all__ = ["assemble_move", "assemble_ir", "run_extraction", "ExtractionRun"]


def _effects(raw: List[Dict[str, Any]], resources: List[str]) -> List[Dict[str, Any]]:
    """Map the flattened extraction vocabulary onto IR effects."""
    out: List[Dict[str, Any]] = []
    for e in raw or []:
        op = e.get("op")
        if op in (None, "none"):
            continue
        if op == "adjust":
            target = (e.get("target") or "").lower().strip()
            if target not in resources:
                continue                      # an invented target is dropped, not guessed at
            out.append({"op": "adjust", "target": target, "value": int(e.get("value") or 0)})
        elif op == "invoke_move":
            move = (e.get("move") or "").lower().strip().replace(" ", "_")
            if move:
                out.append({"op": "invoke_move", "move": move})
        elif op == "mark_progress":
            out.append({"op": "mark_progress",
                        "track_type": (e.get("target") or "progress").lower()})
        elif op in ("add_condition", "remove_condition"):
            condition = (e.get("target") or "").lower().strip()
            if condition:
                out.append({"op": op, "condition": condition})
        elif op == "grant_bonus":
            out.append({"op": "grant_option", "id": "advantage",
                        "adds": int(e.get("value") or 1), "expires_after": 1})
    return out


def assemble_move(extracted: ExtractedMove, resources: List[str]) -> Dict[str, Any]:
    """One extracted chunk as an IR move dict."""
    text = extracted.text or {}
    behaviour = extracted.behaviour or {}
    chunk = extracted.chunk

    outcomes: Dict[str, Any] = {}
    for tier in ("strong_hit", "weak_hit", "miss"):
        prose = (text.get("outcomes") or {}).get(tier, "")
        node = (behaviour.get("outcomes") or {}).get(tier) or {}
        if node.get("is_choice") and node.get("choices"):
            effects = [{
                "op": "choose",
                "prompt": node.get("choice_prompt") or "Choose one.",
                "options": [{"label": c.get("label", ""),
                             "effects": _effects(c.get("effects"), resources)}
                            for c in node["choices"]],
            }]
        else:
            effects = _effects(node.get("effects"), resources)
        outcomes[tier] = {"text": prose, "effects": effects}

    stats = [s.lower().strip() for s in (text.get("roll_stats") or [])]
    method = text.get("roll_method") or "player_choice"
    progress = bool(text.get("is_progress_move"))

    if progress:
        roll_options = [{"using": "progress", "track_type": "vow"}]
        resolution = "progress_roll"
    elif stats:
        roll_options = [{"using": "stat", "stat": s} for s in stats]
        resolution = "action_roll"
    else:
        roll_options, resolution = [], None

    return {
        "id": extracted.move_id,
        "name": text.get("name") or chunk.title,
        "category": (chunk.parent or "").lower().replace(" moves", "").strip() or None,
        "reactive": bool(text.get("is_reactive")),
        "trigger": {
            "text": text.get("trigger_text", ""),
            "method": "player_choice" if method in ("none", None) else method,
            "roll_options": roll_options,
        },
        "resolution": resolution,
        "outcomes": outcomes,
        "provenance": {
            "method": "extracted",
            "source": chunk.source_ref(),
            "span": chunk.span,
            "confidence": 0.5 if extracted.errors else 0.9,
        },
    }


@dataclass
class ExtractionRun:
    moves: List[ExtractedMove] = field(default_factory=list)
    ir: Optional[RuleIR] = None
    invalid: List[str] = field(default_factory=list)
    seconds: float = 0.0

    def summary(self) -> str:
        ok = sum(1 for m in self.moves if m.ok)
        return (f"{ok}/{len(self.moves)} moves extracted without error in "
                f"{self.seconds:.0f}s; {len(self.invalid)} rejected by the schema")


def assemble_ir(golden: RuleIR, moves: List[Dict[str, Any]]) -> tuple:
    """
    Build an IR from extracted moves, borrowing the golden sheet and resolution.

    Moves that reference something the system does not define are dropped rather
    than silently repaired — a hallucinated `invoke_move` target is a real
    extraction error and hiding it would flatter the score.
    """
    known = {m["id"] for m in moves}
    invalid: List[str] = []
    kept: List[Dict[str, Any]] = []

    def walk(effects):
        """Every effect, including those nested inside a choice's options."""
        for e in effects:
            yield e
            if e.get("op") == "choose":
                for option in e.get("options", []):
                    yield from walk(option.get("effects", []))

    def strip(effects, dangling):
        """
        Remove dangling invokes at any depth.

        The first version only stripped at the top level, so a hallucinated
        reference inside a choice option survived and crashed validation after
        the whole extraction had run.
        """
        out = []
        for e in effects:
            if e.get("op") == "invoke_move" and e.get("move") in dangling:
                continue
            if e.get("op") == "choose":
                e = dict(e, options=[dict(o, effects=strip(o.get("effects", []), dangling))
                                     for o in e.get("options", [])])
            out.append(e)
        return out

    for move in moves:
        refs = [e.get("move") for o in move["outcomes"].values()
                for e in walk(o["effects"]) if e.get("op") == "invoke_move"]
        dangling = {r for r in refs if r and r not in known}
        if dangling:
            invalid.append(f"{move['id']}: invokes unknown {sorted(dangling)}")
            for outcome in move["outcomes"].values():
                outcome["effects"] = strip(outcome["effects"], dangling)
        kept.append(move)

    data = golden.model_dump(mode="json")
    data["id"] = f"{golden.id}_extracted"
    data["moves"] = kept
    data["tables"] = []
    return RuleIR.model_validate(data), invalid


def run_extraction(golden: RuleIR, document: str, provider: Provider,
                   move_level: int = 4, limit: Optional[int] = None,
                   progress=None, raw_path: Optional[Path] = None) -> ExtractionRun:
    """
    Extract, then assemble.

    *raw_path* persists each chunk's extraction as it completes. Assembly is
    cheap and model calls are not, so a crash in assembly must never cost the
    extraction — it did once, and twelve minutes of GPU time went with it.
    """
    import time
    started = time.time()
    chunks = find_move_chunks(chunk_document(document, move_level=move_level),
                              [m.id for m in golden.moves])
    if limit:
        chunks = chunks[:limit]

    extractor = MoveExtractor(provider,
                              resource_names=golden.sheet.resource_ids(),
                              stat_names=golden.sheet.stat_ids())
    run = ExtractionRun()
    assembled: List[Dict[str, Any]] = []
    for i, chunk in enumerate(chunks, 1):
        extracted = extractor.extract(chunk)
        run.moves.append(extracted)
        assembled.append(assemble_move(extracted, golden.sheet.resource_ids()))
        if raw_path:
            raw_path.write_text(json.dumps(
                [{"move_id": m.move_id, "line_start": m.chunk.line_start,
                  "line_end": m.chunk.line_end, "title": m.chunk.title,
                  "parent": m.chunk.parent, "text": m.text, "behaviour": m.behaviour,
                  "errors": m.errors}
                 for m in run.moves], indent=2, ensure_ascii=False))
        if progress:
            progress(i, len(chunks), extracted)

    run.ir, run.invalid = assemble_ir(golden, assembled)
    run.seconds = time.time() - started
    return run
