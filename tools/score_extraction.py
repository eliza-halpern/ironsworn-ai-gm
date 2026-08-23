"""
Score an extracted Rule IR against the hand-authored one.

This is the measurement the whole project is built to make: two encodings of
one rulebook, in one format, run by one engine. Not old-implementation versus
new — see docs/roadmap/decisions.md (D-022).

Reports the two numbers separately because they answer different questions:
structural agreement says how much of the book was read correctly, behavioural
agreement says how much of the game plays correctly. They fail differently.

Corpus size is printed alongside the behavioural figure deliberately.
Behavioural catch rate is a function of how much play the corpus covers, not a
fixed property of the comparator, so the number is meaningless without it.

Usage:  python -m tools.score_extraction artifacts/ironsworn.extracted.ruleir.json
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from harness.compare import Verdict, compare_structural
from harness.replay import compare_behavioural
from harness.scripts import ALL
from ruleir.loader import load_system
from ruleir.schema import RuleIR

CHARACTER = Path("systems/ironsworn/characters/kara-ironhand.json")
SEEDS = list(range(1, 41))
CHOICES = [0, 1, 2, 0, 1]


def per_field_detail(golden: RuleIR, candidate: RuleIR) -> Counter:
    """Which *kind* of thing diverged, aggregated — the actionable view."""
    kinds: Counter = Counter()
    g = {m.id: m for m in golden.moves}
    c = {m.id: m for m in candidate.moves}
    for move_id in set(g) & set(c):
        gm, cm = g[move_id], c[move_id]
        if {o.stat or o.resource for o in gm.trigger.roll_options} != \
           {o.stat or o.resource for o in cm.trigger.roll_options}:
            kinds["roll options"] += 1
        if gm.resolution != cm.resolution:
            kinds["resolution profile"] += 1
        if gm.reactive != cm.reactive:
            kinds["reactive flag"] += 1
        for tier in set(gm.outcomes) | set(cm.outcomes):
            ge = gm.outcomes.get(tier)
            ce = cm.outcomes.get(tier)
            gops = [e.op for e in (ge.effects if ge else [])]
            cops = [e.op for e in (ce.effects if ce else [])]
            if gops != cops:
                kinds[f"{tier} effects"] += 1
    return kinds


def main(path: str) -> int:
    golden = load_system("ironsworn")
    candidate = RuleIR.model_validate(json.loads(Path(path).read_text()))

    print(f"golden     {len(golden.moves)} moves   (hand-authored from the SRD)")
    print(f"candidate  {len(candidate.moves)} moves   {path}\n")

    structural = compare_structural(golden, candidate)
    print(structural.render())

    scripts = list(ALL.values())
    behavioural = compare_behavioural(golden, candidate, CHARACTER, scripts, SEEDS, CHOICES)
    print()
    print(behavioural.render())
    print(f"  corpus          {len(scripts)} scripts x {len(SEEDS)} seeds")

    kinds = per_field_detail(golden, candidate)
    if kinds:
        print("\nDIVERGENCE BY KIND")
        for kind, count in kinds.most_common():
            print(f"  {kind:24} {count:>3} move(s)")

    exact = structural.count(Verdict.EXACT) + structural.count(Verdict.EQUIVALENT)
    print(f"\nHEADLINE  structural {structural.agreement:.1%} "
          f"({exact}/{structural.total} nodes)   "
          f"behavioural {behavioural.agreement:.1%} "
          f"({behavioural.agreed}/{behavioural.turns} turns)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1
                  else "artifacts/ironsworn.extracted.ruleir.json"))
