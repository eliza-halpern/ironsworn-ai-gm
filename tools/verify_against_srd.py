"""
Cross-check the canonical Ironsworn IR against the SRD text.

Not a substitute for reading the book — it only catches divergence in explicit
numeric resource deltas ("take +2 momentum", "suffer -1 supply"). It cannot see
rules stated in prose, choices, or anything conditional. But it is mechanical,
so it catches the class of error that a careful read misses through fatigue:
a value transcribed wrong, or an outcome whose effects were left empty.

This is a miniature of the Phase 2 structural comparator, pointed at prose
instead of at another IR.

Usage:  python -m tools.verify_against_srd path/to/srd.md
"""

from __future__ import annotations

import collections
import re
import sys
from pathlib import Path

from ruleir.loader import load_system
from ruleir.schema import AdjustEffect, ChooseEffect, GrantOptionEffect, InvokeMoveEffect

RESOURCES = r"(momentum|health|spirit|supply)"

# Divergences that are understood and accepted, with the reason. Anything not
# listed here is a finding.
ACCEPTED = {
    "aid_your_ally": "SRD:1294 transfers the benefit to another player's character; "
                     "this engine models one character (O-006).",
    "out_of_supply": "SRD:1745 says 'any combination of -health, -spirit or -momentum' "
                     "without stating amounts, so the options cannot be matched numerically.",
    "resupply": "SRD:1009 says 'up to +2 supply, but suffer -1 momentum for each', "
                "which the IR enumerates as discrete options.",
    "sojourn_focus": "SRD:1175 says 'take +2 more' / '+1 more for that action' without "
                     "naming a track, so the per-track options cannot be matched textually.",
    "heal": "SRD:993 says 'take or give up to +2 health', which the IR enumerates as "
            "discrete amounts.",
}


def walk(effects):
    """Every effect, including those nested inside choices and conditional grants."""
    for e in effects:
        yield e
        if isinstance(e, ChooseEffect):
            for opt in e.options:
                yield from walk(opt.effects)
        elif isinstance(e, (GrantOptionEffect, InvokeMoveEffect)):
            # Both carry conditional effects. Turn the Tide's "+1 momentum on a
            # hit" moved from a grant to an invoke when its deferred encoding
            # was corrected, and a walker that only knew about grants stopped
            # seeing it.
            yield from walk(e.on_hit)
            yield from walk(e.on_miss)


def all_effects(move):
    for group in [move.setup, move.always] + [o.effects for o in move.outcomes.values()]:
        yield from walk(group)


def srd_section(lines: list[str], line_no: int) -> str:
    i = line_no - 1
    j = next((k for k in range(i + 1, len(lines)) if lines[k].startswith("#### ")), len(lines))
    return "\n".join(lines[i:j])


def srd_deltas(text: str) -> set:
    found = set()
    for m in re.finditer(rf"([+-])(\d+)\s+{RESOURCES}", text, re.I):
        sign = 1 if m.group(1) == "+" else -1
        found.add((m.group(3).lower(), int(m.group(2)) * sign))
    return found


def ir_deltas(move) -> set:
    """
    Every explicit numeric delta the move encodes, at any scope.

    Companion-scope deltas are included because the SRD states them in the same
    prose form ("give them +1 health") that the text scan picks up.
    """
    return {(e.target, e.value) for e in all_effects(move)
            if isinstance(e, AdjustEffect) and isinstance(e.value, int)}


def verify(srd_path: Path):
    lines = srd_path.read_text(encoding="utf-8").split("\n")
    ir = load_system("ironsworn")
    findings = []

    for move in sorted(ir.moves, key=lambda m: m.id):
        if not move.provenance.source or not move.provenance.source.startswith("SRD:"):
            findings.append((move.id, "no SRD citation"))
            continue
        text = srd_section(lines, int(move.provenance.source.split(":")[1]))
        stated, encoded = srd_deltas(text), ir_deltas(move)
        missing, extra = stated - encoded, encoded - stated
        if not (missing or extra):
            continue
        if move.id in ACCEPTED:
            continue
        detail = []
        if missing:
            detail.append(f"stated in SRD but not encoded: {sorted(missing)}")
        if extra:
            detail.append(f"encoded but not stated: {sorted(extra)}")
        findings.append((move.id, "; ".join(detail)))

    return findings, ir


if __name__ == "__main__":
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "srd.md")
    if not path.exists():
        sys.exit(f"SRD not found at {path}. Pass the path as an argument.")
    findings, ir = verify(path)
    print(f"checked {len(ir.moves)} moves against {path}")
    print(f"{len(ACCEPTED)} known-and-accepted divergences: {', '.join(sorted(ACCEPTED))}")
    if findings:
        print(f"\n{len(findings)} FINDING(S):")
        for move_id, detail in findings:
            print(f"  {move_id}: {detail}")
        sys.exit(1)
    print("\nno unexplained divergences")
