"""
Unit tests for core/architecture.py data classes, enums, and interfaces.

Test categories:
----------------
1. OutcomeType enum
   - All expected members exist
   - Values are human-readable strings
   - Can compare by identity and value

2. DieRoll dataclass
   - Fields assigned correctly
   - Repr includes all fields

3. ResolutionResult dataclass
   - All fields stored correctly
   - Defaults for optional fields (resource_updates, narrative_cues, raw_formula)
   - match_trigger flag works

4. ActionProposal dataclass
   - All fields assigned correctly

5. GameSnapshot dataclass
   - Fields assigned, including defaults
   - chat_history defaults to empty list

6. Abstract base classes
   - IGameState, IRulebook, IMechanics, IGameMaster cannot be instantiated
   - IGameMaster default methods return expected values
"""

import unittest
from dataclasses import fields as dataclass_fields
from core.architecture import (
    OutcomeType,
    DieRoll,
    ResolutionResult,
    ActionProposal,
    GameSnapshot,
    IGameState,
    IRulebook,
    IMechanics,
    IGameMaster,
    IInteractionLogger,
)


# ── OutcomeType ──────────────────────────────────────────────


class TestOutcomeType(unittest.TestCase):
    def test_all_members_exist(self):
        expected = {
            "CRITICAL_SUCCESS",
            "SUCCESS",
            "PARTIAL",
            "FAILURE",
            "CRITICAL_FAILURE",
        }
        actual = {m.name for m in OutcomeType}
        self.assertEqual(actual, expected)

    def test_values_are_strings(self):
        for member in OutcomeType:
            self.assertIsInstance(member.value, str)

    def test_specific_values(self):
        self.assertEqual(OutcomeType.SUCCESS.value, "Success")
        self.assertEqual(OutcomeType.PARTIAL.value, "Partial Success")
        self.assertEqual(OutcomeType.FAILURE.value, "Failure")
        self.assertEqual(OutcomeType.CRITICAL_SUCCESS.value, "Critical Success")
        self.assertEqual(OutcomeType.CRITICAL_FAILURE.value, "Critical Failure")

    def test_comparison(self):
        self.assertEqual(OutcomeType.SUCCESS, OutcomeType.SUCCESS)
        self.assertNotEqual(OutcomeType.SUCCESS, OutcomeType.FAILURE)


# ── DieRoll ──────────────────────────────────────────────────


class TestDieRoll(unittest.TestCase):
    def test_fields(self):
        d = DieRoll(die_type="d6", value=4, label="Action Die")
        self.assertEqual(d.die_type, "d6")
        self.assertEqual(d.value, 4)
        self.assertEqual(d.label, "Action Die")

    def test_different_die_types(self):
        d10 = DieRoll("d10", 7, "Challenge Die 1")
        self.assertEqual(d10.die_type, "d10")
        self.assertEqual(d10.value, 7)

    def test_repr_contains_info(self):
        d = DieRoll("d20", 15, "Attack")
        r = repr(d)
        self.assertIn("d20", r)
        self.assertIn("15", r)


# ── ResolutionResult ─────────────────────────────────────────


class TestResolutionResult(unittest.TestCase):
    def _make_result(self, **overrides):
        defaults = dict(
            outcome=OutcomeType.SUCCESS,
            score=7,
            rolls=[
                DieRoll("d6", 4, "Action"),
                DieRoll("d10", 3, "Challenge 1"),
                DieRoll("d10", 5, "Challenge 2"),
            ],
            match_trigger=False,
        )
        defaults.update(overrides)
        return ResolutionResult(**defaults)

    def test_required_fields(self):
        r = self._make_result()
        self.assertEqual(r.outcome, OutcomeType.SUCCESS)
        self.assertEqual(r.score, 7)
        self.assertEqual(len(r.rolls), 3)
        self.assertFalse(r.match_trigger)

    def test_default_resource_updates_empty(self):
        r = self._make_result()
        self.assertEqual(r.resource_updates, {})

    def test_default_narrative_cues_empty(self):
        r = self._make_result()
        self.assertEqual(r.narrative_cues, [])

    def test_default_raw_formula_empty(self):
        r = self._make_result()
        self.assertEqual(r.raw_formula, "")

    def test_custom_resource_updates(self):
        r = self._make_result(resource_updates={"momentum": 2})
        self.assertEqual(r.resource_updates["momentum"], 2)

    def test_match_trigger_true(self):
        r = self._make_result(match_trigger=True)
        self.assertTrue(r.match_trigger)

    def test_raw_formula_stored(self):
        r = self._make_result(raw_formula="d6(4) + edge(3) vs 3, 5")
        self.assertEqual(r.raw_formula, "d6(4) + edge(3) vs 3, 5")

    def test_mutable_default_isolation(self):
        """Ensure default_factory creates independent dicts/lists per instance."""
        r1 = self._make_result()
        r2 = self._make_result()
        r1.resource_updates["health"] = -1
        self.assertNotIn("health", r2.resource_updates)


# ── ActionProposal ───────────────────────────────────────────


class TestActionProposal(unittest.TestCase):
    def test_fields(self):
        p = ActionProposal(
            move_id="face_danger",
            move_name="Face Danger",
            stat_to_roll="edge",
            base_value=3,
            adds=1,
            risk_level="Risky",
            reasoning="Climbing a cliff.",
        )
        self.assertEqual(p.move_id, "face_danger")
        self.assertEqual(p.move_name, "Face Danger")
        self.assertEqual(p.stat_to_roll, "edge")
        self.assertEqual(p.base_value, 3)
        self.assertEqual(p.adds, 1)
        self.assertEqual(p.risk_level, "Risky")
        self.assertEqual(p.reasoning, "Climbing a cliff.")


# ── GameSnapshot ─────────────────────────────────────────────


class TestGameSnapshot(unittest.TestCase):
    def test_fields(self):
        snap = GameSnapshot(
            timestamp="2025-01-01T00:00:00",
            character_data={"name": "Kara"},
            log_history=["turn 1"],
        )
        self.assertEqual(snap.timestamp, "2025-01-01T00:00:00")
        self.assertEqual(snap.character_data, {"name": "Kara"})
        self.assertEqual(snap.log_history, ["turn 1"])

    def test_chat_history_defaults_empty(self):
        snap = GameSnapshot(
            timestamp="t", character_data={}, log_history=[]
        )
        self.assertEqual(snap.chat_history, [])

    def test_chat_history_provided(self):
        snap = GameSnapshot(
            timestamp="t",
            character_data={},
            log_history=[],
            chat_history=[{"role": "user", "content": "hi"}],
        )
        self.assertEqual(len(snap.chat_history), 1)


# ── Abstract base classes ────────────────────────────────────


class TestAbstractClasses(unittest.TestCase):
    def test_igamestate_cannot_instantiate(self):
        with self.assertRaises(TypeError):
            IGameState()

    def test_irulebook_cannot_instantiate(self):
        with self.assertRaises(TypeError):
            IRulebook()

    def test_imechanics_cannot_instantiate(self):
        with self.assertRaises(TypeError):
            IMechanics()

    def test_igamemaster_cannot_instantiate(self):
        with self.assertRaises(TypeError):
            IGameMaster()

    def test_iinteractionlogger_cannot_instantiate(self):
        with self.assertRaises(TypeError):
            IInteractionLogger()


class TestIGameMasterDefaults(unittest.TestCase):
    """Test the default (non-abstract) method implementations on IGameMaster."""

    def _make_concrete_gm(self):
        """Create a minimal concrete IGameMaster to test default methods."""

        class MinimalGM(IGameMaster):
            def perceive_intent(self, user_input, rulebook, chat_history=None):
                return {"move_id": "narrative_only", "confidence": 1.0}

            def propose_action(self, move_id, state):
                return None

            def execute_turn(self, proposal, mechanics):
                return None

            def narrate_outcome(self, resolution, context, chat_history=None, state=None):
                return ""

        return MinimalGM()

    def test_deliver_opening_scene_default_returns_none(self):
        gm = self._make_concrete_gm()
        self.assertIsNone(gm.deliver_opening_scene("Hero"))

    def test_respond_narrative_default_returns_none(self):
        gm = self._make_concrete_gm()
        self.assertIsNone(gm.respond_narrative("hello", [], "Hero"))


if __name__ == "__main__":
    unittest.main()
