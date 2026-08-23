"""
harness.compare — diffs two Rule IRs.

The instrument the project is measured with. Phase 3 scores an extracted IR
against the hand-authored one; both are instances of the same schema, so the
comparison is between two encodings of one rulebook rather than between two
implementations.

Two comparators, with different jobs:

  structural   normalises both sides and diffs node by node. Says *which* rule
               diverged and how. Tolerates a different-but-equivalent encoding,
               because there is more than one correct way to express most rules
               and a comparator that demands one spelling will fail correct
               extractions.

  behavioural  replays a corpus through the same engine with each IR loaded and
               diffs the resulting state. This is the gate. Because the engine
               is identical, any divergence is attributable to the IR rather
               than to the runtime.

See docs/roadmap/03-phase-2-equivalence-harness.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from ruleir.schema import ChooseEffect, GrantOptionEffect, Move, RuleIR, Table

__all__ = ["Verdict", "NodeDiff", "StructuralReport", "compare_structural", "normalise_move"]


class Verdict(str, Enum):
    EXACT = "exact"                 # identical after normalisation
    EQUIVALENT = "equivalent"       # different encoding, same semantics
    DIVERGENT = "divergent"         # both present, they disagree
    MISSING = "missing"             # in golden, absent from candidate
    EXTRA = "extra"                 # in candidate only — possible hallucination


@dataclass
class NodeDiff:
    node: str                       # "moves.face_danger.outcomes.weak_hit"
    verdict: Verdict
    detail: str = ""
    golden: Any = None
    candidate: Any = None


@dataclass
class StructuralReport:
    diffs: List[NodeDiff] = field(default_factory=list)

    def count(self, verdict: Verdict) -> int:
        return sum(1 for d in self.diffs if d.verdict == verdict)

    @property
    def total(self) -> int:
        return len(self.diffs)

    @property
    def agreement(self) -> float:
        """Exact plus equivalent, as a fraction of all compared nodes."""
        if not self.total:
            return 1.0
        return (self.count(Verdict.EXACT) + self.count(Verdict.EQUIVALENT)) / self.total

    def problems(self) -> List[NodeDiff]:
        return [d for d in self.diffs
                if d.verdict in (Verdict.DIVERGENT, Verdict.MISSING, Verdict.EXTRA)]

    def render(self) -> str:
        lines = [
            "STRUCTURAL",
            f"  exact       {self.count(Verdict.EXACT):>5} / {self.total}",
            f"  equivalent  {self.count(Verdict.EQUIVALENT):>5} / {self.total}",
            f"  divergent   {self.count(Verdict.DIVERGENT):>5} / {self.total}",
            f"  missing     {self.count(Verdict.MISSING):>5} / {self.total}",
            f"  extra       {self.count(Verdict.EXTRA):>5}",
            f"  agreement   {self.agreement:>7.1%}",
        ]
        problems = self.problems()
        if problems:
            lines.append("")
            for d in problems[:40]:
                lines.append(f"  [{d.verdict.value}] {d.node}")
                if d.detail:
                    lines.append(f"        {d.detail}")
        return "\n".join(lines)


# ── normalisation ───────────────────────────────────────────────────
#
# Two encodings can be correct and unequal. Normalisation folds the differences
# that carry no meaning, so the diff reports semantics rather than spelling.
# Each rule here is an assumption about what "the same" means, so the set is
# kept small and explicit — an over-eager normaliser silently converts real
# divergences into false agreement.

def _norm_effect(effect: Any) -> Any:
    """One effect as a comparable primitive."""
    data = effect.model_dump(mode="json", exclude_none=True)

    # Prose carries no mechanical meaning.
    data.pop("text", None)

    # A `choose` with exactly one option is that option's effects inline.
    if isinstance(effect, ChooseEffect) and len(effect.options) == 1:
        return [_norm_effect(e) for e in effect.options[0].effects]

    if isinstance(effect, ChooseEffect):
        data["options"] = sorted(
            ({"label": o.label, "effects": _norm_effects(o.effects)}
             for o in effect.options),
            key=lambda o: repr(o["effects"]))          # label wording is not semantics
        for option in data["options"]:
            option.pop("label", None)

    if isinstance(effect, GrantOptionEffect):
        data["on_hit"] = _norm_effects(effect.on_hit)
        data["on_miss"] = _norm_effects(effect.on_miss)

    return data


def _norm_effects(effects: List[Any]) -> List[Any]:
    """
    Effects as a comparable list.

    Order is preserved: `adjust` then `invoke_move` can differ from the reverse
    when the invoked move reads the adjusted value. Only single-option `choose`
    unwrapping flattens, and that is order-preserving.
    """
    out: List[Any] = []
    for effect in effects:
        normalised = _norm_effect(effect)
        out.extend(normalised) if isinstance(normalised, list) else out.append(normalised)
    return out


def normalise_move(move: Move) -> Dict[str, Any]:
    """A move reduced to what a diff should care about."""
    return {
        "category": move.category,
        "resolution": move.resolution,
        "reactive": move.reactive,
        "requires": move.requires,
        "roll_options": sorted(
            f"{o.using}:{o.stat or o.resource or o.track_type or ''}"
            for o in move.trigger.roll_options),
        "method": move.trigger.method,
        "setup": _norm_effects(move.setup),
        "always": _norm_effects(move.always),
        "outcomes": {tier: _norm_effects(o.effects)
                     for tier, o in sorted(move.outcomes.items())},
    }


def normalise_table(table: Table) -> Dict[str, Any]:
    return {
        "dice": table.dice,
        "rows": [{"min": r.min, "max": r.max, "effects": _norm_effects(r.effects)}
                 for r in sorted(table.rows, key=lambda r: r.min)],
    }


# ── structural comparison ───────────────────────────────────────────

def _diff_fields(node: str, golden: Dict[str, Any], candidate: Dict[str, Any]) -> List[str]:
    problems = []
    for key in sorted(set(golden) | set(candidate)):
        g, c = golden.get(key), candidate.get(key)
        if g != c:
            problems.append(f"{key}: golden={_short(g)} candidate={_short(c)}")
    return problems


def _short(value: Any, limit: int = 90) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


def compare_structural(golden: RuleIR, candidate: RuleIR) -> StructuralReport:
    """Diff two IRs node by node."""
    report = StructuralReport()

    g_moves = {m.id: m for m in golden.moves}
    c_moves = {m.id: m for m in candidate.moves}

    for move_id in sorted(set(g_moves) | set(c_moves)):
        node = f"moves.{move_id}"
        if move_id not in c_moves:
            report.diffs.append(NodeDiff(node, Verdict.MISSING,
                                         "in golden, absent from candidate"))
            continue
        if move_id not in g_moves:
            report.diffs.append(NodeDiff(node, Verdict.EXTRA,
                                         "in candidate only — possible hallucination"))
            continue

        g_raw = g_moves[move_id].model_dump(mode="json", exclude_none=True)
        c_raw = c_moves[move_id].model_dump(mode="json", exclude_none=True)
        for raw in (g_raw, c_raw):
            raw.pop("provenance", None)

        g_norm, c_norm = normalise_move(g_moves[move_id]), normalise_move(c_moves[move_id])
        if g_norm == c_norm:
            verdict = Verdict.EXACT if g_raw == c_raw else Verdict.EQUIVALENT
            detail = "" if verdict is Verdict.EXACT else "same semantics, different encoding"
            report.diffs.append(NodeDiff(node, verdict, detail))
        else:
            report.diffs.append(NodeDiff(
                node, Verdict.DIVERGENT, "; ".join(_diff_fields(node, g_norm, c_norm)),
                golden=g_norm, candidate=c_norm))

    g_tables = {t.id: t for t in golden.tables}
    c_tables = {t.id: t for t in candidate.tables}
    for table_id in sorted(set(g_tables) | set(c_tables)):
        node = f"tables.{table_id}"
        if table_id not in c_tables:
            report.diffs.append(NodeDiff(node, Verdict.MISSING)); continue
        if table_id not in g_tables:
            report.diffs.append(NodeDiff(node, Verdict.EXTRA)); continue
        g_norm, c_norm = normalise_table(g_tables[table_id]), normalise_table(c_tables[table_id])
        if g_norm == c_norm:
            report.diffs.append(NodeDiff(node, Verdict.EXACT))
        else:
            rows_g = {(r["min"], r["max"]) for r in g_norm["rows"]}
            rows_c = {(r["min"], r["max"]) for r in c_norm["rows"]}
            detail = (f"row boundaries differ: {sorted(rows_g ^ rows_c)[:6]}"
                      if rows_g != rows_c else "row effects differ")
            report.diffs.append(NodeDiff(node, Verdict.DIVERGENT, detail))

    # Sheet and resolution profiles are compared as single nodes: a system with
    # the wrong stat list or the wrong dice is wrong everywhere at once.
    for node, g_obj, c_obj in (
        ("sheet", golden.sheet, candidate.sheet),
        ("resolution", {p.id: p for p in golden.resolution},
                       {p.id: p for p in candidate.resolution}),
    ):
        g_data = (g_obj.model_dump(mode="json") if hasattr(g_obj, "model_dump")
                  else {k: v.model_dump(mode="json") for k, v in g_obj.items()})
        c_data = (c_obj.model_dump(mode="json") if hasattr(c_obj, "model_dump")
                  else {k: v.model_dump(mode="json") for k, v in c_obj.items()})
        if g_data == c_data:
            report.diffs.append(NodeDiff(node, Verdict.EXACT))
        else:
            report.diffs.append(NodeDiff(node, Verdict.DIVERGENT,
                                         "; ".join(_diff_fields(node, g_data, c_data))[:400]))

    return report
