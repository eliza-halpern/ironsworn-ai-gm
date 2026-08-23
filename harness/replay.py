"""
harness.replay — behavioural comparison of two Rule IRs.

The gate. Structural diff says which rule text differs; this says whether the
game plays differently, which is the question that matters.

Both IRs are run through the *same* engine with the same seeds and the same
scripted moves, so any divergence is attributable to the data rather than to
the runtime. That is a stronger claim than comparing two implementations, where
a difference could always be a bug in either one.

Tolerating equivalent encodings is the point of comparing behaviour rather than
structure: two IRs that spell a rule differently but play identically must
score 100% here, and a comparator that cannot do that would make a correct
extraction look broken.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ruleir.loader import load_character
from ruleir.runner import MoveNotAvailable, MoveRunner
from ruleir.schema import RuleIR
from ruleir.sheet import Sheet

__all__ = ["TurnRecord", "ReplayReport", "replay", "compare_behavioural", "ANNOTATION_OPS"]

# Log entries that record *how* a turn was narrated rather than what changed.
# Behavioural comparison is about game state, so these are excluded: an IR that
# wraps an effect in a single-option `choose` produces an extra annotation but
# plays identically, and reporting that as a divergence would be a false
# negative against a correct extraction.
ANNOTATION_OPS = {"choose", "cue"}


@dataclass
class TurnRecord:
    """One turn's observable outcome, in a comparable form."""

    index: int
    move_id: str
    tier: Optional[str]
    blocked: Optional[str]
    state: Dict[str, Any]
    effects: List[Tuple]

    def comparable(self) -> Tuple:
        return (self.move_id, self.tier, self.blocked, _freeze(self.state), tuple(self.effects))


def _freeze(value):
    if isinstance(value, dict):
        return tuple(sorted((k, _freeze(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    return value


@dataclass
class Divergence:
    turn: int
    move_id: str
    field: str
    golden: Any
    candidate: Any


@dataclass
class ReplayReport:
    turns: int = 0
    agreed: int = 0
    divergences: List[Divergence] = field(default_factory=list)
    error: Optional[str] = None

    @property
    def agreement(self) -> float:
        return self.agreed / self.turns if self.turns else 1.0

    def moves_affected(self) -> List[str]:
        return sorted({d.move_id for d in self.divergences})

    def render(self) -> str:
        lines = [
            "BEHAVIOURAL",
            f"  turns replayed  {self.turns:>6}",
            f"  turns agreeing  {self.agreed:>6}   {self.agreement:.1%}",
            f"  moves affected  {len(self.moves_affected()):>6}",
        ]
        if self.divergences:
            first = self.divergences[0]
            lines.append(f"  first divergence turn {first.turn} ({first.move_id})")
            lines.append("")
            for d in self.divergences[:15]:
                lines.append(f"  turn {d.turn:>4} {d.move_id:24} {d.field}")
                lines.append(f"        golden={_short(d.golden)}")
                lines.append(f"     candidate={_short(d.candidate)}")
        if self.error:
            lines.append(f"  ERROR: {self.error}")
        return "\n".join(lines)


def _short(value, limit=80):
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


def replay(ir: RuleIR, character_file, script: Sequence[str], seed: int,
           choices: Optional[Sequence[int]] = None) -> List[TurnRecord]:
    """
    Run a scripted sequence of moves and record what happened each turn.

    The classifier is bypassed entirely: the script pins which move is made, so
    the comparison isolates *mechanics* from classification quality. Those are
    separate questions with separate failure modes, and conflating them produces
    a number that moves for two unrelated reasons.
    """
    rng = random.Random(seed)
    sheet = load_character(ir, character_file, rng)
    picks = list(choices or [])

    def chooser(pending):
        """
        Resolve a choice deterministically *from the choice itself*, never from
        how many choices came before it.

        A running counter seems natural and is wrong: adding or removing a
        single decision point anywhere in a run shifts every later pick, so two
        IRs that differ only in an inlined single-option `choose` diverge
        everywhere downstream. That is a harness artefact reported as a rule
        difference, and it is exactly the false negative that would make a
        correct extraction look broken. Keying off a stable hash of the prompt
        keeps each decision independent.
        """
        if not picks:
            return [0]
        key = hash((pending.prompt, len(pending.options))) % len(picks)
        return [min(picks[key], len(pending.options) - 1)]

    runner = MoveRunner(ir, sheet, rng, chooser=chooser, on_burn=lambda o: False)

    records: List[TurnRecord] = []
    for i, move_id in enumerate(script):
        blocked = None
        tier = None
        effects: List[Tuple] = []
        try:
            result = runner.run(move_id)
            tier = result.tier
            effects = [log.key() for log in result.flatten()
                       if log.op not in ANNOTATION_OPS]
        except MoveNotAvailable as exc:
            blocked = exc.reason
        except Exception as exc:                      # an IR defect, recorded not raised
            blocked = f"error: {type(exc).__name__}: {exc}"
        records.append(TurnRecord(i, move_id, tier, blocked, sheet.to_dict(), effects))
    return records


def compare_behavioural(golden: RuleIR, candidate: RuleIR, character_file,
                        scripts: Sequence[Sequence[str]], seeds: Sequence[int],
                        choices: Optional[Sequence[int]] = None) -> ReplayReport:
    """Replay every script under every seed through both IRs and diff."""
    report = ReplayReport()
    turn_index = 0

    for script in scripts:
        for seed in seeds:
            try:
                a = replay(golden, character_file, script, seed, choices)
                b = replay(candidate, character_file, script, seed, choices)
            except Exception as exc:
                report.error = f"{type(exc).__name__}: {exc}"
                return report

            for ra, rb in zip(a, b):
                turn_index += 1
                report.turns += 1
                if ra.comparable() == rb.comparable():
                    report.agreed += 1
                    continue
                for label, ga, gb in (("tier", ra.tier, rb.tier),
                                      ("blocked", ra.blocked, rb.blocked),
                                      ("effects", ra.effects, rb.effects),
                                      ("state", ra.state, rb.state)):
                    if ga != gb:
                        report.divergences.append(
                            Divergence(turn_index, ra.move_id, label, ga, gb))
                        break
    return report
