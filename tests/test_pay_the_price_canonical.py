"""
Pay the Price must apply the effect belonging to the row it just narrated.

This is D-004, the bug where the engine showed the player the canonical
Datasworn row while applying a different, house-tuned partition of the same
d100 — so a roll of 30 read "Something of value is lost or destroyed" while
deducting health and momentum.

It also pins D-020: the table is authored from the SRD, which disagrees with
Datasworn on one boundary.
"""

import random
import unittest

from core.architecture import DieRoll, OutcomeType, ResolutionResult
from core.models import IronswornCharacter
from game.mechanics import IronswornMechanics
from game.rulebook import IronswornRulebook
from game.state import IronswornGameState
from ruleir.loader import load_system


def miss_result() -> ResolutionResult:
    return ResolutionResult(
        outcome=OutcomeType.FAILURE, score=3,
        rolls=[DieRoll("d6", 1, "Action Die"), DieRoll("d10", 8, "Challenge Die 1"),
               DieRoll("d10", 9, "Challenge Die 2")],
        match_trigger=False,
    )


class TestCanonicalTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.table = load_system("ironsworn").table("pay_the_price")

    def test_srd_row_boundaries(self):
        """SRD:1884. Note 69-77 and 78-85 — Datasworn has 69-76 and 77-85 (D-020)."""
        expected = [(1, 2), (3, 5), (6, 9), (10, 16), (17, 23), (24, 32), (33, 41),
                    (42, 50), (51, 59), (60, 68), (69, 77), (78, 85), (86, 90),
                    (91, 94), (95, 98), (99, 100)]
        self.assertEqual([(r.min, r.max) for r in self.table.rows], expected)

    def test_roll_of_77_follows_the_srd_not_datasworn(self):
        """The one place the machine-readable source is wrong."""
        self.assertEqual(self.table.lookup(77).text, "It is stressful.")

    def test_every_roll_resolves(self):
        for roll in range(1, 101):
            self.assertIsNotNone(self.table.lookup(roll), f"no row for {roll}")

    def test_most_rows_are_purely_narrative(self):
        """SRD:1917 — a result may carry no immediate mechanical cost."""
        mechanical = [r for r in self.table.rows if r.effects]
        self.assertEqual(len(mechanical), 7)
        self.assertEqual(len(self.table.rows) - len(mechanical), 9)

    def test_mechanical_rows_match_the_books_mapping(self):
        """SRD:1907-1913."""
        expected = {
            60: ("invoke_move", "endure_harm"),        # physical hardship
            69: ("invoke_move", "endure_stress"),      # disheartened or frightened
            86: ("adjust", "supply"),                  # exhausted resources
            51: ("adjust", "momentum"),                # wasted moments / poor position
            95: ("invoke_move", "companion_endure_harm"),
        }
        for roll, (op, target) in expected.items():
            with self.subTest(roll=roll):
                effect = self.table.lookup(roll).effects[0]
                self.assertEqual(effect.op, op)
                self.assertEqual(getattr(effect, "target", None) or effect.move, target)


class TestLegacyEngineUsesCanonicalEffects(unittest.TestCase):
    """The legacy graph path must agree with the table it narrates."""

    @classmethod
    def setUpClass(cls):
        cls.rulebook = IronswornRulebook()
        cls.table = load_system("ironsworn").table("pay_the_price")

    def run_ptp(self, roll: int):
        """Apply Pay the Price with the d100 pinned to *roll*."""
        from agent.graph import apply_pay_the_price
        mech = IronswornMechanics(rulebook=self.rulebook, rng=random.Random(0))
        mech.resolve_pay_the_price = lambda manual_roll=None: {
            "roll": roll, "result": self.table.lookup(roll).text}
        state = IronswornGameState(IronswornCharacter(name="Kara"))
        before = {k: state.get_stat(k) for k in ("health", "spirit", "supply", "momentum")}
        messages = apply_pay_the_price("face_danger", miss_result(), state, mech)
        after = {k: state.get_stat(k) for k in ("health", "spirit", "supply", "momentum")}
        return messages, before, after

    def test_narrative_rows_cost_nothing(self):
        """A row with no mechanical effect must not silently deduct anything."""
        for roll in (4, 8, 12, 20, 30, 38, 45, 80, 92):
            with self.subTest(roll=roll):
                messages, before, after = self.run_ptp(roll)
                self.assertEqual(before, after,
                                 f"roll {roll} ({self.table.lookup(roll).text}) changed state")
                self.assertIn(self.table.lookup(roll).text, messages[0])

    def test_harmful_row_applies_harm(self):
        """
        The row deducts health, then Endure Harm resolves (SRD:1589).

        Net health can return to its starting value: a strong hit lets the
        character "Shake it off" for +1 health at the cost of -1 momentum. So the
        assertion is that harm was applied and *something* was paid, not that
        health specifically ended lower.
        """
        messages, before, after = self.run_ptp(64)
        self.assertIn("Health -1", " ".join(messages))
        self.assertNotEqual(before, after, "harm was applied but nothing was paid")

    def test_stressful_row_applies_stress(self):
        messages, before, after = self.run_ptp(72)
        self.assertIn("Spirit -1", " ".join(messages))
        self.assertNotEqual(before, after)

    def test_roll_of_77_is_stressful_not_narrative(self):
        """Directly exercises the Datasworn boundary bug (D-020).

        Under the inherited Datasworn boundaries a 77 was "A surprising
        development", which carries no mechanical cost at all — so this roll
        silently cost the player nothing."""
        messages, before, after = self.run_ptp(77)
        self.assertIn("It is stressful", messages[0])
        self.assertIn("Spirit -1", " ".join(messages))
        self.assertNotEqual(before, after)

    def test_wasted_resources_row_costs_supply(self):
        _, before, after = self.run_ptp(88)
        self.assertLess(after["supply"], before["supply"])

    def test_delay_row_costs_momentum(self):
        _, before, after = self.run_ptp(55)
        self.assertLess(after["momentum"], before["momentum"])

    def test_narrated_text_always_matches_the_row(self):
        """The D-004 regression guard, over the whole d100."""
        for roll in range(1, 101):
            with self.subTest(roll=roll):
                messages, _, _ = self.run_ptp(roll)
                self.assertIn(self.table.lookup(roll).text, messages[0])

    def test_no_effect_without_a_narrated_row(self):
        """Every state change must be attributable to the row that was shown."""
        for roll in range(1, 101):
            with self.subTest(roll=roll):
                _, before, after = self.run_ptp(roll)
                if before == after:
                    continue
                # Something changed, so the row must define an effect (or chain to one).
                self.assertTrue(self.table.lookup(roll).effects,
                                f"roll {roll} changed state but its row defines no effect")


if __name__ == "__main__":
    unittest.main()
