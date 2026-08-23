"""
Blades in the Dark, running on the same engine as Ironsworn.

The second system exists to catch assumptions the format inherited from the
first. It is mechanically distant on purpose: dice pools read by single highest
rather than summed, a critical defined over the dice multiset, outcomes that
depend on position as well as tier, and a resource that fills upward.

The exit criterion is that it plays with **zero Python changes** — every test
here uses the same ResolutionEngine, EffectInterpreter and MoveRunner that run
Ironsworn.

Based on Blades in the Dark, product of One Seven Design, developed and
authored by John Harper, licensed under CC BY 3.0.
"""

import random
import unittest
from pathlib import Path

from ruleir.loader import load_character, load_system
from ruleir.runner import MoveRunner

CHARACTER = Path("systems/blades/characters/silver.json")


class BladesCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("blades")

    def play(self, seed=1, chooser=lambda c: [0]):
        sheet = load_character(self.ir, CHARACTER, random.Random(seed))
        return sheet, MoveRunner(self.ir, sheet, random.Random(seed), chooser=chooser)

    def roll(self, runner, rating=3, bonus=0, position="risky"):
        return runner.run("skirmish", {"rating": rating, "bonus": bonus, "position": position})


class TestSystemLoads(BladesCase):
    def test_validates(self):
        self.assertEqual(self.ir.id, "blades")
        self.assertEqual(len(self.ir.sheet.stats), 12)

    def test_attribution_present(self):
        self.assertIn("John Harper", self.ir.source["attribution"])
        self.assertIn("creativecommons.org", self.ir.source["attribution"])

    def test_declares_position_and_effect_axes(self):
        """W8 — axes beyond the outcome tier."""
        self.assertEqual(self.ir.sheet.axes["position"],
                         ["controlled", "risky", "desperate"])
        self.assertEqual(self.ir.sheet.axes["effect"], ["limited", "standard", "great"])

    def test_clocks_declare_their_allowed_sizes(self):
        """W6 — 4, 6 or 8 segments, unlike Ironsworn's uniform 10x4."""
        self.assertEqual(self.ir.sheet.tracks.allowed_sizes, [4, 6, 8])


class TestDicePool(BladesCase):
    """W2, W4, W5 — a pool sized at runtime, read as a set."""

    def test_pool_size_follows_the_rating(self):
        for rating in (1, 2, 3, 4):
            with self.subTest(rating=rating):
                _, runner = self.play(seed=rating)
                self.assertEqual(len(self.roll(runner, rating=rating).resolution.dice), rating)

    def test_score_is_the_highest_die(self):
        for seed in range(1, 25):
            _, runner = self.play(seed=seed)
            result = self.roll(runner, rating=3)
            self.assertEqual(result.resolution.score, max(result.resolution.dice))

    def test_bonus_dice_enlarge_the_pool(self):
        _, runner = self.play(seed=2)
        self.assertEqual(len(self.roll(runner, rating=2, bonus=2).resolution.dice), 4)

    def test_tiers_follow_the_single_die(self):
        for seed in range(1, 60):
            _, runner = self.play(seed=seed)
            result = self.roll(runner, rating=3)
            best = max(result.resolution.dice)
            expected = "full" if best >= 6 else ("partial" if best >= 4 else "bad")
            if "critical" not in result.resolution.modifiers:
                self.assertEqual(result.tier, expected)


class TestCritical(BladesCase):
    """
    W2 — critical is two or more 6s in the pool. A predicate over the dice
    multiset, which no threshold on a total can express.
    """

    def test_two_sixes_is_critical(self):
        seen = False
        for seed in range(500):
            _, runner = self.play(seed=seed)
            result = self.roll(runner, rating=4)
            if result.resolution.dice.count(6) >= 2:
                seen = True
                self.assertIn("critical", result.resolution.modifiers)
                self.assertEqual(result.tier, "critical")
        self.assertTrue(seen, "expected a double-six in 500 rolls of 4d6")

    def test_one_six_is_a_full_success_not_a_critical(self):
        for seed in range(300):
            _, runner = self.play(seed=seed)
            result = self.roll(runner, rating=4)
            if result.resolution.dice.count(6) == 1:
                self.assertNotIn("critical", result.resolution.modifiers)
                self.assertEqual(result.tier, "full")

    def test_zero_dice_cannot_crit(self):
        """'You can't roll a critical when you have zero dice.'"""
        for seed in range(300):
            _, runner = self.play(seed=seed)
            result = self.roll(runner, rating=0)
            self.assertNotIn("critical", result.resolution.modifiers)


class TestZeroDice(BladesCase):
    """W9 — roll two dice and take the single lowest."""

    def test_rolls_two_dice(self):
        for seed in range(1, 20):
            _, runner = self.play(seed=seed)
            self.assertEqual(len(self.roll(runner, rating=0).resolution.dice), 2)

    def test_takes_the_lowest(self):
        for seed in range(1, 40):
            _, runner = self.play(seed=seed)
            result = self.roll(runner, rating=0)
            self.assertEqual(result.resolution.score, min(result.resolution.dice))

    def test_a_real_pool_still_takes_the_highest(self):
        """The conditional must not leak into the normal case (W3)."""
        for seed in range(1, 40):
            _, runner = self.play(seed=seed)
            result = self.roll(runner, rating=3)
            self.assertEqual(result.resolution.score, max(result.resolution.dice))

    def test_the_untaken_branch_does_not_roll(self):
        """
        W3 — eager substitution would roll both branches and consume RNG from
        the unused one, silently breaking seeded replay.
        """
        _, runner = self.play(seed=7)
        result = self.roll(runner, rating=0)
        pool_rolls = [r for r in result.resolution.rolls if r.notation.endswith("d6")]
        self.assertEqual(len(pool_rolls), 1, "more than one pool was rolled")


class TestPositionAxis(BladesCase):
    """
    W1 — the deepest finding. Outcome depends on tier *and* position, so the
    same partial success costs different things at each position.
    """

    def outcome_at(self, position, tier_wanted, limit=400):
        for seed in range(limit):
            _, runner = self.play(seed=seed)
            result = self.roll(runner, rating=3, position=position)
            if result.tier == tier_wanted:
                return result
        return None

    def test_partial_resolves_differently_at_each_position(self):
        ids = {}
        for position in ("controlled", "risky", "desperate"):
            result = self.outcome_at(position, "partial")
            self.assertIsNotNone(result, f"no partial found at {position}")
            ids[position] = result.outcome_id
        self.assertEqual(len(set(ids.values())), 3, f"positions collapsed: {ids}")

    def test_bad_resolves_differently_at_each_position(self):
        ids = {p: self.outcome_at(p, "bad").outcome_id
               for p in ("controlled", "risky", "desperate")}
        self.assertEqual(len(set(ids.values())), 3, f"positions collapsed: {ids}")

    def test_worse_position_costs_more_stress(self):
        def stress_for(position):
            for seed in range(400):
                sheet, runner = self.play(seed=seed)
                result = self.roll(runner, rating=3, position=position)
                if result.tier == "partial":
                    return sheet.get("stress")
            return None
        self.assertLess(stress_for("controlled"), stress_for("desperate"))

    def test_full_success_ignores_position(self):
        ids = {p: self.outcome_at(p, "full").outcome_id
               for p in ("controlled", "risky", "desperate")}
        self.assertEqual(set(ids.values()), {"full"})


class TestStressAndTrauma(BladesCase):
    """W7 — a resource that fills upward and triggers at its maximum."""

    def test_harm_adds_stress(self):
        sheet, runner = self.play()
        runner.run("suffer_harm", {"level": 2})
        self.assertEqual(sheet.get("stress"), 2)

    def test_filling_the_last_box_triggers_trauma(self):
        sheet, runner = self.play(chooser=lambda c: [1])
        sheet.set_resource("stress", 8)
        runner.run("suffer_harm", {"level": 2})
        self.assertEqual(len(sheet.conditions), 1)

    def test_trauma_resets_stress_to_zero(self):
        sheet, runner = self.play(chooser=lambda c: [0])
        sheet.set_resource("stress", 8)
        runner.run("suffer_harm", {"level": 3})
        self.assertEqual(sheet.get("stress"), 0)

    def test_stress_below_the_cap_does_not_trigger(self):
        sheet, runner = self.play()
        sheet.set_resource("stress", 5)
        runner.run("suffer_harm", {"level": 2})
        self.assertEqual(sheet.conditions, set())
        self.assertEqual(sheet.get("stress"), 7)

    def test_push_yourself_costs_two_stress_and_grants_a_die(self):
        sheet, runner = self.play()
        runner.run("push_yourself")
        self.assertEqual(sheet.get("stress"), 2)
        self.assertEqual(sheet.consume_grants("skirmish"), 1)


class TestNoIronswornAssumptions(BladesCase):
    """Ironsworn must not have leaked into the runtime."""

    def test_blades_has_no_ironsworn_vocabulary(self):
        data = self.ir.model_dump_json()
        for term in ("momentum", "iron", "supply", "vow", "troublesome"):
            with self.subTest(term=term):
                self.assertNotIn(f'"{term}"', data)

    def test_both_systems_load_side_by_side(self):
        ironsworn = load_system("ironsworn")
        self.assertNotEqual(ironsworn.sheet.stat_ids(), self.ir.sheet.stat_ids())
        self.assertEqual(len(ironsworn.moves), 35)
        self.assertEqual(len(self.ir.moves), 4)

    def test_determinism(self):
        def play(seed):
            sheet, runner = self.play(seed=seed)
            return [(self.roll(runner).tier, tuple(self.roll(runner).resolution.dice))
                    for _ in range(5)]
        self.assertEqual(play(31), play(31))
        self.assertNotEqual(play(31), play(32))


if __name__ == "__main__":
    unittest.main()
