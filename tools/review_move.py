"""
Show one move's full SRD text beside its IR encoding, for manual review.

The SRD verifier only compares explicit numeric deltas. It cannot see choices,
conditionals, ordering, or anything stated in prose — and three separate
encoding errors so far were invisible to it. This exists for the slow pass:
read the whole rule, read the whole encoding, decide.

The SRD entry is always printed in full. An earlier review pass displayed it
through fixed line ranges, which silently truncated 22 of 35 moves and led to
several judgements made on partial text — including one move marked clean that
was not.

Usage:  python -m tools.review_move face_danger
"""

from __future__ import annotations

import sys
from pathlib import Path

from ruleir.loader import load_system
from ruleir.schema import ChooseEffect, GrantOptionEffect, InvokeMoveEffect

SRD = Path("/tmp/claude-1001/-home-eliza-ironsworn-ai-gm/"
           "08b14eb4-34e3-4a02-bbb3-9df6b51cf749/scratchpad/rules/srd.md")


def render_effect(e, indent="      ") -> list:
    out = []
    op = e.op
    if isinstance(e, ChooseEffect):
        guard = f"  [when {e.when}]" if e.when else ""
        out.append(f"{indent}choose (pick {e.count}){guard}: {e.prompt}")
        for i, opt in enumerate(e.options):
            guard = f"  [when {opt.when}]" if opt.when else ""
            out.append(f"{indent}  {i}. {opt.label}{guard}")
            for sub in opt.effects:
                out.extend(render_effect(sub, indent + "      "))
        return out
    if isinstance(e, InvokeMoveEffect):
        guard = f"  [when {e.when}]" if e.when else ""
        if e.player_choice:
            excl = f", not {'/'.join(e.exclude_resolution)}" if e.exclude_resolution else ""
            adds = f", +{e.adds}" if e.adds else ""
            out.append(f"{indent}invoke_move: PLAYER CHOICE{excl}{adds}{guard}")
        else:
            adds = f", +{e.adds}" if e.adds else ""
            out.append(f"{indent}invoke_move: {e.move}{adds} args={e.args or ''}{guard}")
        for label, group in (("on_hit", e.on_hit), ("on_miss", e.on_miss)):
            for sub in group:
                out.append(f"{indent}  {label}:")
                out.extend(render_effect(sub, indent + "      "))
        return out
    if isinstance(e, GrantOptionEffect):
        scope = "/".join(e.applies_to) if e.applies_to else "any move"
        out.append(f"{indent}grant_option {e.id}: +{e.adds} to {scope} "
                   f"(expires after {e.expires_after})")
        for label, group in (("on_hit", e.on_hit), ("on_miss", e.on_miss)):
            for sub in group:
                out.append(f"{indent}  {label}:")
                out.extend(render_effect(sub, indent + "      "))
        return out
    detail = " ".join(
        f"{k}={v}" for k, v in e.model_dump(exclude_none=True).items()
        if k not in ("op",) and v not in ([], {}, "", False))
    guard = f"  [when {e.when}]" if getattr(e, "when", None) else ""
    out.append(f"{indent}{op}: {detail}{guard}")
    return out


def main(move_id: str) -> int:
    ir = load_system("ironsworn")
    move = ir.move(move_id)
    if move is None:
        print(f"unknown move {move_id!r}")
        return 1

    span = move.provenance.span
    lines = SRD.read_text().split("\n")
    text = "\n".join(lines[span[0] - 1:span[1]]) if span else "(no span recorded)"

    print("=" * 78)
    print(f"  {move.name}   [{move.id}]   {move.provenance.source}  lines {span}")
    print("=" * 78)
    body = text.strip()
    print(f"\n--- SRD TEXT ({len(body.splitlines())} lines, complete) " + "-" * 40)
    print(body)
    print("\n--- ENCODED " + "-" * 65)
    print(f"  category      {move.category}")
    print(f"  reactive      {move.reactive}")
    print(f"  resolution    {move.resolution}")
    print(f"  requires      {move.requires or '-'}")
    opts = ", ".join(f"+{o.stat or o.resource or o.track_type or o.using}"
                     for o in move.trigger.roll_options) or "-"
    print(f"  rolls         {opts}   (method: {move.trigger.method})")
    for b in move.trigger.bonuses:
        scope = f" [{'/'.join(b.applies_to)}]" if b.applies_to else ""
        cond = f"when {b.when}" if b.when else "offered — condition is fictional"
        print(f"  bonus         +{b.adds}{scope}: {b.text}  ({cond})")
    if move.once_per:
        print(f"  once_per      {move.once_per}")
    for group_name in ("setup", "always"):
        group = getattr(move, group_name)
        if group:
            print(f"  {group_name}:")
            for e in group:
                print("\n".join(render_effect(e)))
    for tier in ("strong_hit", "weak_hit", "miss"):
        outcome = move.outcomes.get(tier)
        if outcome is None:
            continue
        print(f"  {tier}:")
        if not outcome.effects:
            print("      (no mechanical effect)")
        for e in outcome.effects:
            print("\n".join(render_effect(e)))
    if move.outcome_rules:
        print("  outcome_rules:")
        for rule in move.outcome_rules:
            print(f"      when {rule.when}")
            for e in rule.effects:
                print("\n".join(render_effect(e, "          ")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "face_danger"))
