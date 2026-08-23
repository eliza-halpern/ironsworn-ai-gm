"""
harness.mutate — corrupts a Rule IR in known ways, to calibrate the comparator.

With no second implementation to check the harness against, mutation testing is
how it earns trust: inject a defect, confirm the comparator catches it. A
mutation that survives is a blind spot, and it is far better to find one here
than to have Phase 3 report a falsely clean 98%.

The mutation set is drawn from failure modes actually observed while authoring
the Ironsworn IR by hand, on the theory that a machine reading the same book
will make the same mistakes. Every one of these is a real bug from this repo's
history:

  effects_emptied      an outcome left with its text but no effects
                       (companion_endure_harm's strong hit)
  value_off_by_one     a number transcribed one point out
                       (the Datasworn 69-76 vs SRD 69-77 boundary, D-020)
  branch_dropped       a conditional branch omitted entirely
                       (Turn the Tide's on_hit and on_miss)
  choice_collapsed     a `choose` reduced to its first option
                       (what the old engine did at every decision point)
"""

from __future__ import annotations

import copy
import random
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from ruleir.schema import RuleIR

__all__ = ["Mutation", "MUTATIONS", "apply_mutation", "all_mutations"]


@dataclass
class Mutation:
    name: str
    target: str            # what it corrupted, for the report
    description: str


def _moves(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    return data.get("moves", [])


def _with_outcome_effects(data):
    """Moves that have at least one outcome carrying effects."""
    return [(m, tier) for m in _moves(data)
            for tier, o in m.get("outcomes", {}).items() if o.get("effects")]


def _find_effects(effects, predicate, path=()):
    """Walk nested effects, yielding (container_list, index) for matches."""
    for i, e in enumerate(effects):
        if predicate(e):
            yield effects, i
        if e.get("op") == "choose":
            for opt in e.get("options", []):
                yield from _find_effects(opt.get("effects", []), predicate)
        if e.get("op") in ("grant_option", "invoke_move"):
            for key in ("on_hit", "on_miss"):
                yield from _find_effects(e.get(key, []), predicate)


# ── the mutations ───────────────────────────────────────────────────

def mut_effects_emptied(data, rng) -> Optional[Mutation]:
    """An outcome keeps its prose but loses its mechanics."""
    candidates = _with_outcome_effects(data)
    if not candidates:
        return None
    move, tier = rng.choice(candidates)
    move["outcomes"][tier]["effects"] = []
    return Mutation("effects_emptied", f"{move['id']}.{tier}",
                    "outcome text kept, effects removed")


def mut_value_off_by_one(data, rng) -> Optional[Mutation]:
    """A resource delta transcribed one point out."""
    spots = []
    for move in _moves(data):
        for tier, o in move.get("outcomes", {}).items():
            for container, i in _find_effects(
                    o.get("effects", []),
                    lambda e: e.get("op") == "adjust" and isinstance(e.get("value"), int)):
                spots.append((move["id"], tier, container, i))
    if not spots:
        return None
    move_id, tier, container, i = rng.choice(spots)
    container[i]["value"] += 1
    return Mutation("value_off_by_one", f"{move_id}.{tier}",
                    f"adjust {container[i]['target']} shifted by 1")


def mut_table_boundary(data, rng) -> Optional[Mutation]:
    """A table row boundary moved by one — the D-020 failure exactly."""
    tables = [t for t in data.get("tables", []) if len(t.get("rows", [])) > 2]
    if not tables:
        return None
    table = rng.choice(tables)
    i = rng.randrange(len(table["rows"]) - 1)
    table["rows"][i]["max"] -= 1
    table["rows"][i + 1]["min"] -= 1
    return Mutation("table_boundary", table["id"],
                    f"row {i} boundary shifted by 1")


def mut_branch_dropped(data, rng) -> Optional[Mutation]:
    """
    Conditional effects removed from whichever op carries them.

    Both `grant_option` and `invoke_move` take on_hit/on_miss — Turn the Tide
    moved from the first to the second when its deferred encoding was corrected
    to an immediate invocation, and a mutation that only knew about grants
    silently stopped applying.
    """
    spots = []
    for move in _moves(data):
        groups = [move.get("setup", []), move.get("always", [])]
        groups += [o.get("effects", []) for o in move.get("outcomes", {}).values()]
        for group in groups:
            for container, i in _find_effects(
                    group, lambda e: e.get("op") in ("grant_option", "invoke_move")
                    and (e.get("on_hit") or e.get("on_miss"))):
                spots.append((move["id"], container, i))
    if not spots:
        return None
    move_id, container, i = rng.choice(spots)
    container[i]["on_hit"] = []
    container[i]["on_miss"] = []
    return Mutation("branch_dropped", move_id,
                    f"{container[i]['op']} conditional effects removed")


def mut_choice_collapsed(data, rng) -> Optional[Mutation]:
    """A `choose` reduced to its first option — the old engine's habit."""
    spots = []
    for move in _moves(data):
        for tier, o in move.get("outcomes", {}).items():
            for container, i in _find_effects(
                    o.get("effects", []),
                    lambda e: e.get("op") == "choose" and len(e.get("options", [])) > 1):
                spots.append((move["id"], tier, container, i))
    if not spots:
        return None
    move_id, tier, container, i = rng.choice(spots)
    container[i]["options"] = container[i]["options"][:1]
    return Mutation("choice_collapsed", f"{move_id}.{tier}",
                    "choose reduced to its first option")


def mut_precondition_dropped(data, rng) -> Optional[Mutation]:
    """A move's legality guard removed — Strike without initiative."""
    guarded = [m for m in _moves(data) if m.get("requires")]
    if not guarded:
        return None
    move = rng.choice(guarded)
    move.pop("requires", None)
    move.pop("requires_text", None)
    return Mutation("precondition_dropped", move["id"], "requires clause removed")


def mut_stat_swapped(data, rng) -> Optional[Mutation]:
    """A move rolls the wrong stat."""
    spots = [m for m in _moves(data)
             if len(m.get("trigger", {}).get("roll_options", [])) == 1
             and m["trigger"]["roll_options"][0].get("stat")]
    if not spots:
        return None
    move = rng.choice(spots)
    stats = [s["id"] for s in data["sheet"]["stats"]]
    current = move["trigger"]["roll_options"][0]["stat"]
    move["trigger"]["roll_options"][0]["stat"] = rng.choice([s for s in stats if s != current])
    return Mutation("stat_swapped", move["id"],
                    f"rolls {move['trigger']['roll_options'][0]['stat']} instead of {current}")


def mut_move_deleted(data, rng) -> Optional[Mutation]:
    """A move the extractor failed to find. Only safe on unreferenced moves."""
    referenced = set()
    for move in _moves(data):
        for container, i in _find_effects(
                [e for o in move.get("outcomes", {}).values() for e in o.get("effects", [])]
                + move.get("always", []) + move.get("setup", []),
                lambda e: e.get("op") == "invoke_move"):
            referenced.add(container[i]["move"])
    droppable = [m for m in _moves(data) if m["id"] not in referenced]
    if not droppable:
        return None
    move = rng.choice(droppable)
    data["moves"] = [m for m in _moves(data) if m["id"] != move["id"]]
    return Mutation("move_deleted", move["id"], "move absent from candidate")


def mut_tier_boundary(data, rng) -> Optional[Mutation]:
    """A resolution tier condition weakened — the classic off-by-one on a roll."""
    profiles = [p for p in data.get("resolution", []) if len(p.get("tiers", [])) > 1]
    if not profiles:
        return None
    profile = rng.choice(profiles)
    tier = profile["tiers"][0]
    tier["when"] = tier["when"].replace(">", ">=")
    return Mutation("tier_boundary", f"{profile['id']}.{tier['id']}",
                    "comparison loosened from > to >=")


MUTATIONS: Dict[str, Callable] = {
    "effects_emptied": mut_effects_emptied,
    "value_off_by_one": mut_value_off_by_one,
    "table_boundary": mut_table_boundary,
    "branch_dropped": mut_branch_dropped,
    "choice_collapsed": mut_choice_collapsed,
    "precondition_dropped": mut_precondition_dropped,
    "stat_swapped": mut_stat_swapped,
    "move_deleted": mut_move_deleted,
    "tier_boundary": mut_tier_boundary,
}


def apply_mutation(ir: RuleIR, name: str, rng: Optional[random.Random] = None):
    """Return (mutated_ir, Mutation) or (None, None) if it does not apply."""
    rng = rng or random.Random()
    data = copy.deepcopy(ir.model_dump(mode="json"))
    mutation = MUTATIONS[name](data, rng)
    if mutation is None:
        return None, None
    return RuleIR.model_validate(data), mutation


def all_mutations(ir: RuleIR, seed: int = 0):
    """One instance of every mutation kind."""
    out = []
    for i, name in enumerate(MUTATIONS):
        mutated, mutation = apply_mutation(ir, name, random.Random(seed + i))
        if mutated is not None:
            out.append((mutated, mutation))
    return out
