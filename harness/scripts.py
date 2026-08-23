"""
harness.scripts — the replay corpus.

Behavioural comparison can only catch a defect in a rule it actually exercises.
Calibration showed several mutations scoring 100% agreement purely because the
mutated move never came up, so these scripts are built for *coverage* first:
every non-reactive move appears, and the reactive ones are reached through the
chains that trigger them.
"""

from typing import Dict, List, Sequence

COMBAT: List[str] = [
    "enter_the_fray", "strike", "clash", "secure_an_advantage", "strike",
    "turn_the_tide", "strike", "end_the_fight",
]

QUEST: List[str] = [
    "swear_an_iron_vow", "gather_information", "reach_a_milestone",
    "undertake_a_journey", "make_camp", "reach_your_destination",
    "fulfill_your_vow",
]

SURVIVAL: List[str] = [
    "face_danger", "heal", "resupply", "make_camp", "face_danger",
    "resupply", "heal",
]

SOCIAL: List[str] = [
    "compel", "sojourn", "forge_a_bond", "test_your_bond",
    "draw_the_circle", "aid_your_ally", "compel",
]

DUEL: List[str] = [
    "draw_the_circle", "clash", "strike", "turn_the_tide", "battle",
]

ENDGAME: List[str] = [
    "swear_an_iron_vow", "reach_a_milestone", "fulfill_your_vow",
    "forsake_your_vow", "advance", "write_your_epilogue",
]

ORACLE: List[str] = ["ask_the_oracle", "face_danger", "ask_the_oracle", "pay_the_price"]

ALL: Dict[str, List[str]] = {
    "combat": COMBAT, "quest": QUEST, "survival": SURVIVAL, "social": SOCIAL,
    "duel": DUEL, "endgame": ENDGAME, "oracle": ORACLE,
}


def coverage(scripts: Sequence[Sequence[str]], move_ids: Sequence[str]) -> Dict[str, List[str]]:
    """Which moves the corpus exercises, and which it never reaches."""
    used = {m for script in scripts for m in script}
    return {
        "covered": sorted(used & set(move_ids)),
        "uncovered": sorted(set(move_ids) - used),
        "unknown": sorted(used - set(move_ids)),
    }
