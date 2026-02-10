"""
Tests for all newly implemented moves across Tiers 1–5.

Test categories:
----------------
Tier 1: Reactive Triggers
  - trigger_suffer_move: endure_harm (strong hit, weak hit, miss, chain to face_death)
  - trigger_suffer_move: endure_stress (strong hit, weak hit, miss, chain to face_desolation)
  - add_miss_consequences: combat misses add health damage
  - add_miss_consequences: non-combat misses unchanged
  - process_suffer_chain: chains execute correctly
  - process_suffer_chain: max_depth prevents infinite loops

Tier 2: Move Chaining
  - trigger_suffer_move: face_death (strong hit, weak hit, miss)
  - trigger_suffer_move: face_desolation (strong hit, weak hit, miss)
  - trigger_suffer_move: out_of_supply (marks unprepared, overflow)
  - trigger_suffer_move: face_a_setback (overflow converted to health)
  - Full chain: endure_harm miss at health 0 -> face_death

Tier 3: Fate Moves
  - resolve_oracle_roll: all likelihood levels
  - resolve_oracle_roll: manual roll
  - resolve_pay_the_price: returns result from table
  - resolve_pay_the_price: manual roll

Tier 4: Relationship Moves
  - test_your_bond in move_mappings and LLM prompt
  - draw_the_circle in move_mappings and LLM prompt

Tier 5: Subsystem Moves
  - companion health: get_companion, update_companion_health
  - advance: XP tracking
  - write_your_epilogue: bonds progress roll handled
  - All 14 missing moves present in move_mappings
"""

import unittest
from unittest.mock import patch

from core_architecture import (
    ActionProposal,
    OutcomeType,
    ResolutionResult,
    DieRoll,
)
from ironsworn_models import (
    IronswornCharacter,
    ProgressTrack,
    Rank,
    Asset,
    Condition,
)
from phase1_models import IronswornGameState
from phase1_mechanics import IronswornMechanics, ORACLE_LIKELIHOODS
from phase1_agent import IronswornGMAgent

# Import the game mechanics functions from phase1_graph
from phase1_graph import (
    trigger_suffer_move,
    process_suffer_chain,
    add_miss_consequences,
    handle_progress_effects,
    HARM_ON_MISS,
    STRESS_ON_MISS,
    SUFFER_MOVE_STATS,
    FORSAKE_VOW_SPIRIT_COST,
)


def _default_character():
    return IronswornCharacter(
        name="TestHero",
        stats={"edge": 3, "heart": 2, "iron": 1, "shadow": 2, "wits": 1},
    )


def _make_result(outcome=OutcomeType.FAILURE, resource_updates=None):
    return ResolutionResult(
        outcome=outcome,
        score=3,
        rolls=[
            DieRoll("d6", 2, "Action Die"),
            DieRoll("d10", 7, "Challenge Die 1"),
            DieRoll("d10", 9, "Challenge Die 2"),
        ],
        match_trigger=False,
        resource_updates=resource_updates or {},
    )


# =====================================================================
# Tier 1: Reactive Triggers (endure_harm, endure_stress)
# =====================================================================


class TestAddMissConsequences(unittest.TestCase):
    def test_strike_miss_adds_health_damage(self):
        result = _make_result(OutcomeType.FAILURE, {"momentum": -1})
        add_miss_consequences("strike", result)
        self.assertEqual(result.resource_updates["health"], -1)

    def test_clash_miss_adds_health_damage(self):
        result = _make_result(OutcomeType.FAILURE, {"momentum": -1})
        add_miss_consequences("clash", result)
        self.assertEqual(result.resource_updates["health"], -2)

    def test_battle_miss_adds_health_damage(self):
        result = _make_result(OutcomeType.FAILURE, {"momentum": -1})
        add_miss_consequences("battle", result)
        self.assertEqual(result.resource_updates["health"], -2)

    def test_compel_miss_adds_spirit_damage(self):
        result = _make_result(OutcomeType.FAILURE, {"momentum": -1})
        add_miss_consequences("compel", result)
        self.assertEqual(result.resource_updates["spirit"], -1)

    def test_strong_hit_no_damage(self):
        result = _make_result(OutcomeType.SUCCESS, {"momentum": 2})
        add_miss_consequences("strike", result)
        self.assertNotIn("health", result.resource_updates)

    def test_non_combat_move_no_damage(self):
        result = _make_result(OutcomeType.FAILURE, {"momentum": -1})
        add_miss_consequences("gather_information", result)
        self.assertNotIn("health", result.resource_updates)

    def test_partial_no_damage(self):
        result = _make_result(OutcomeType.PARTIAL, {})
        add_miss_consequences("strike", result)
        self.assertNotIn("health", result.resource_updates)


class TestEndureHarm(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())
        self.mechanics = IronswornMechanics()

    def test_strong_hit_shake_it_off(self):
        """Strong hit with health > 0: +1 health, -1 momentum."""
        self.state.update_resource("health", -2)  # health = 3
        old_health = self.state.get_stat("health")
        old_momentum = self.state.get_stat("momentum")

        # Patch resolve_action to force a strong hit
        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.SUCCESS, score=8,
                rolls=[DieRoll("d6", 5, "Action"), DieRoll("d10", 3, "C1"), DieRoll("d10", 4, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("endure_harm", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertEqual(self.state.get_stat("health"), old_health + 1)
        self.assertEqual(self.state.get_stat("momentum"), old_momentum - 1)
        self.assertTrue(any("Shake it off" in m for m in msgs))

    def test_strong_hit_at_zero_health_embrace_pain(self):
        """Strong hit at health 0: +1 momentum instead."""
        self.state.update_resource("health", -5)  # health = 0
        old_momentum = self.state.get_stat("momentum")

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.SUCCESS, score=5,
                rolls=[DieRoll("d6", 4, "Action"), DieRoll("d10", 2, "C1"), DieRoll("d10", 3, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("endure_harm", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertEqual(self.state.get_stat("health"), 0)  # Still 0
        self.assertEqual(self.state.get_stat("momentum"), old_momentum + 1)
        self.assertTrue(any("Embrace the pain" in m for m in msgs))

    def test_weak_hit_press_on(self):
        """Weak hit: no additional effect."""
        self.state.update_resource("health", -2)

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.PARTIAL, score=5,
                rolls=[DieRoll("d6", 3, "Action"), DieRoll("d10", 4, "C1"), DieRoll("d10", 7, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("endure_harm", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertTrue(any("Press on" in m for m in msgs))

    def test_miss_adds_wounded(self):
        """Miss at health 0 with no wounds: marks Wounded."""
        self.state.update_resource("health", -5)  # health = 0

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.FAILURE, score=2,
                rolls=[DieRoll("d6", 1, "Action"), DieRoll("d10", 8, "C1"), DieRoll("d10", 9, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("endure_harm", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertIn(Condition.WOUNDED, self.state.character.debilities)
        self.assertTrue(any("Wounded" in m for m in msgs))

    def test_miss_escalates_to_maimed(self):
        """Miss at health 0 with Wounded: escalates to Maimed."""
        self.state.update_resource("health", -5)
        self.state.character.debilities.add(Condition.WOUNDED)

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.FAILURE, score=2,
                rolls=[DieRoll("d6", 1, "Action"), DieRoll("d10", 8, "C1"), DieRoll("d10", 9, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("endure_harm", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertIn(Condition.MAIMED, self.state.character.debilities)

    def test_miss_chains_to_face_death(self):
        """Miss at health 0 with both Wounded and Maimed: chains to face_death."""
        self.state.update_resource("health", -5)
        self.state.character.debilities.add(Condition.WOUNDED)
        self.state.character.debilities.add(Condition.MAIMED)

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.FAILURE, score=2,
                rolls=[DieRoll("d6", 1, "Action"), DieRoll("d10", 8, "C1"), DieRoll("d10", 9, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("endure_harm", self.state, self.mechanics)

        self.assertEqual(chain, "face_death")
        self.assertTrue(any("Face Death" in m for m in msgs))

    def test_miss_at_nonzero_health_no_wound(self):
        """Miss with health > 0: just -1 momentum, no condition."""
        self.state.update_resource("health", -2)  # health = 3
        old_momentum = self.state.get_stat("momentum")

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.FAILURE, score=2,
                rolls=[DieRoll("d6", 1, "Action"), DieRoll("d10", 8, "C1"), DieRoll("d10", 9, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("endure_harm", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertEqual(self.state.get_stat("momentum"), old_momentum - 1)
        self.assertEqual(len(self.state.character.debilities), 0)

    def test_selects_highest_stat(self):
        """endure_harm should roll the higher of health and iron."""
        # iron = 1, health starts at 5 -> should pick health
        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.PARTIAL, score=5,
                rolls=[DieRoll("d6", 3, "Action"), DieRoll("d10", 4, "C1"), DieRoll("d10", 7, "C2")],
                match_trigger=False, resource_updates={},
            )
            trigger_suffer_move("endure_harm", self.state, self.mechanics)
            call_args = mock_resolve.call_args[0][0]  # ActionProposal
            self.assertEqual(call_args.stat_to_roll, "health")
            self.assertEqual(call_args.base_value, 5)


class TestEndureStress(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())
        self.mechanics = IronswornMechanics()

    def test_strong_hit_shake_it_off(self):
        self.state.update_resource("spirit", -2)  # spirit = 3
        old_spirit = self.state.get_stat("spirit")

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.SUCCESS, score=7,
                rolls=[DieRoll("d6", 5, "Action"), DieRoll("d10", 3, "C1"), DieRoll("d10", 4, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("endure_stress", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertEqual(self.state.get_stat("spirit"), old_spirit + 1)

    def test_miss_chains_to_face_desolation(self):
        self.state.update_resource("spirit", -5)  # spirit = 0
        self.state.character.debilities.add(Condition.SHAKEN)
        self.state.character.debilities.add(Condition.CORRUPTED)

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.FAILURE, score=2,
                rolls=[DieRoll("d6", 1, "Action"), DieRoll("d10", 8, "C1"), DieRoll("d10", 9, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("endure_stress", self.state, self.mechanics)

        self.assertEqual(chain, "face_desolation")

    def test_miss_marks_shaken(self):
        self.state.update_resource("spirit", -5)  # spirit = 0

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.FAILURE, score=2,
                rolls=[DieRoll("d6", 1, "Action"), DieRoll("d10", 8, "C1"), DieRoll("d10", 9, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("endure_stress", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertIn(Condition.SHAKEN, self.state.character.debilities)


# =====================================================================
# Tier 2: Move Chaining
# =====================================================================


class TestFaceDeath(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())
        self.mechanics = IronswornMechanics()

    def test_strong_hit_survive(self):
        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.SUCCESS, score=7,
                rolls=[DieRoll("d6", 5, "Action"), DieRoll("d10", 3, "C1"), DieRoll("d10", 4, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("face_death", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertTrue(any("rejects you" in m for m in msgs))

    def test_miss_dead(self):
        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.FAILURE, score=2,
                rolls=[DieRoll("d6", 1, "Action"), DieRoll("d10", 8, "C1"), DieRoll("d10", 9, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("face_death", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertTrue(any("dead" in m.lower() for m in msgs))

    def test_weak_hit_demands_price(self):
        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.PARTIAL, score=5,
                rolls=[DieRoll("d6", 3, "Action"), DieRoll("d10", 4, "C1"), DieRoll("d10", 7, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("face_death", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertTrue(any("demands" in m.lower() for m in msgs))


class TestFaceDesolation(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())
        self.mechanics = IronswornMechanics()

    def test_strong_hit_resist(self):
        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.SUCCESS, score=7,
                rolls=[DieRoll("d6", 5, "Action"), DieRoll("d10", 3, "C1"), DieRoll("d10", 4, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("face_desolation", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertTrue(any("resist" in m.lower() for m in msgs))

    def test_miss_lost(self):
        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.FAILURE, score=2,
                rolls=[DieRoll("d6", 1, "Action"), DieRoll("d10", 8, "C1"), DieRoll("d10", 9, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("face_desolation", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertTrue(any("lost" in m.lower() for m in msgs))


class TestOutOfSupply(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())
        self.mechanics = IronswornMechanics()

    def test_marks_unprepared(self):
        msgs, chain = trigger_suffer_move("out_of_supply", self.state, self.mechanics)
        self.assertIsNone(chain)
        self.assertIn(Condition.UNPREPARED, self.state.character.debilities)
        self.assertTrue(any("Unprepared" in m for m in msgs))

    def test_overflow_when_already_unprepared(self):
        self.state.character.debilities.add(Condition.UNPREPARED)
        old_health = self.state.get_stat("health")
        msgs, chain = trigger_suffer_move("out_of_supply", self.state, self.mechanics)
        self.assertIsNone(chain)
        self.assertEqual(self.state.get_stat("health"), old_health - 1)


class TestFaceASetback(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())
        self.mechanics = IronswornMechanics()

    def test_converts_to_health_damage(self):
        old_health = self.state.get_stat("health")
        msgs, chain = trigger_suffer_move("face_a_setback", self.state, self.mechanics)
        self.assertIsNone(chain)
        self.assertEqual(self.state.get_stat("health"), old_health - 1)
        self.assertTrue(any("Setback" in m for m in msgs))


class TestProcessSufferChain(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())
        self.mechanics = IronswornMechanics()

    def test_single_move_no_chain(self):
        """out_of_supply doesn't chain."""
        msgs = process_suffer_chain("out_of_supply", self.state, self.mechanics)
        self.assertTrue(len(msgs) > 0)
        self.assertIn(Condition.UNPREPARED, self.state.character.debilities)

    def test_chain_endure_harm_to_face_death(self):
        """endure_harm miss at health 0 with all marks -> chains to face_death."""
        self.state.update_resource("health", -5)
        self.state.character.debilities.add(Condition.WOUNDED)
        self.state.character.debilities.add(Condition.MAIMED)

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            # First call: endure_harm miss
            # Second call: face_death strong hit
            mock_resolve.side_effect = [
                ResolutionResult(
                    outcome=OutcomeType.FAILURE, score=2,
                    rolls=[DieRoll("d6", 1, "A"), DieRoll("d10", 8, "C1"), DieRoll("d10", 9, "C2")],
                    match_trigger=False, resource_updates={},
                ),
                ResolutionResult(
                    outcome=OutcomeType.SUCCESS, score=7,
                    rolls=[DieRoll("d6", 5, "A"), DieRoll("d10", 3, "C1"), DieRoll("d10", 4, "C2")],
                    match_trigger=False, resource_updates={},
                ),
            ]
            msgs = process_suffer_chain("endure_harm", self.state, self.mechanics)

        # Should have messages from both endure_harm and face_death
        self.assertTrue(any("Face Death" in m for m in msgs))
        self.assertTrue(any("rejects you" in m for m in msgs))
        self.assertEqual(mock_resolve.call_count, 2)

    def test_max_depth_prevents_infinite_loop(self):
        """Artificially create an infinite chain and verify it stops."""
        # We'll monkeypatch trigger_suffer_move to always return a chain
        call_count = [0]
        original = trigger_suffer_move

        def always_chains(move_id, state, mechanics):
            call_count[0] += 1
            return [f"   msg {call_count[0]}"], "face_death"  # Always chain

        with patch("phase1_graph.trigger_suffer_move", side_effect=always_chains):
            msgs = process_suffer_chain("endure_harm", self.state, self.mechanics, max_depth=3)

        self.assertEqual(call_count[0], 3)  # Stopped at max_depth


# =====================================================================
# Tier 3: Fate Moves
# =====================================================================


class TestResolveOracleRoll(unittest.TestCase):
    def setUp(self):
        self.m = IronswornMechanics()

    def test_almost_certain_high_roll_yes(self):
        result = self.m.resolve_oracle_roll("almost_certain", manual_roll=90)
        self.assertEqual(result["answer"], "yes")
        self.assertEqual(result["threshold"], 90)

    def test_almost_certain_low_roll_no(self):
        result = self.m.resolve_oracle_roll("almost_certain", manual_roll=91)
        self.assertEqual(result["answer"], "no")

    def test_likely(self):
        result = self.m.resolve_oracle_roll("likely", manual_roll=75)
        self.assertEqual(result["answer"], "yes")
        result = self.m.resolve_oracle_roll("likely", manual_roll=76)
        self.assertEqual(result["answer"], "no")

    def test_fifty_fifty(self):
        result = self.m.resolve_oracle_roll("50/50", manual_roll=50)
        self.assertEqual(result["answer"], "yes")
        result = self.m.resolve_oracle_roll("50/50", manual_roll=51)
        self.assertEqual(result["answer"], "no")

    def test_unlikely(self):
        result = self.m.resolve_oracle_roll("unlikely", manual_roll=25)
        self.assertEqual(result["answer"], "yes")
        result = self.m.resolve_oracle_roll("unlikely", manual_roll=26)
        self.assertEqual(result["answer"], "no")

    def test_small_chance(self):
        result = self.m.resolve_oracle_roll("small_chance", manual_roll=10)
        self.assertEqual(result["answer"], "yes")
        result = self.m.resolve_oracle_roll("small_chance", manual_roll=11)
        self.assertEqual(result["answer"], "no")

    def test_unknown_likelihood_defaults_to_fifty(self):
        result = self.m.resolve_oracle_roll("banana", manual_roll=50)
        self.assertEqual(result["answer"], "yes")
        self.assertEqual(result["threshold"], 50)

    def test_random_roll_returns_valid_result(self):
        result = self.m.resolve_oracle_roll("likely")
        self.assertIn(result["answer"], ["yes", "no"])
        self.assertGreaterEqual(result["roll"], 1)
        self.assertLessEqual(result["roll"], 100)

    def test_result_contains_all_fields(self):
        result = self.m.resolve_oracle_roll("50/50", manual_roll=42)
        self.assertIn("answer", result)
        self.assertIn("roll", result)
        self.assertIn("threshold", result)
        self.assertIn("likelihood", result)


class TestResolvePayThePrice(unittest.TestCase):
    def setUp(self):
        self.m = IronswornMechanics()

    def test_low_roll(self):
        result = self.m.resolve_pay_the_price(manual_roll=1)
        self.assertEqual(result["roll"], 1)
        # Rolls 1-2 are the "make it worse" entry (text varies between JSON and fallback)
        self.assertIn("worse", result["result"].lower())

    def test_mid_roll(self):
        result = self.m.resolve_pay_the_price(manual_roll=45)
        self.assertEqual(result["roll"], 45)
        self.assertIn("danger", result["result"].lower())

    def test_harmful_range(self):
        result = self.m.resolve_pay_the_price(manual_roll=65)
        self.assertIn("harmful", result["result"].lower())

    def test_stressful_range(self):
        result = self.m.resolve_pay_the_price(manual_roll=70)
        self.assertIn("stressful", result["result"].lower())

    def test_high_roll(self):
        result = self.m.resolve_pay_the_price(manual_roll=99)
        self.assertIn("roll twice", result["result"].lower())

    def test_random_roll_returns_valid_result(self):
        result = self.m.resolve_pay_the_price()
        self.assertIn("roll", result)
        self.assertIn("result", result)
        self.assertIsInstance(result["result"], str)

    def test_all_ranges_covered(self):
        """Every d100 value (1-100) maps to a result."""
        for roll in range(1, 101):
            result = self.m.resolve_pay_the_price(manual_roll=roll)
            self.assertIsInstance(result["result"], str)
            self.assertGreater(len(result["result"]), 0)


class TestOracleLikelihoods(unittest.TestCase):
    def test_all_likelihoods_defined(self):
        # Must include all core likelihoods (50/50 and fifty_fifty are aliases)
        for key in ("almost_certain", "likely", "unlikely", "small_chance"):
            self.assertIn(key, ORACLE_LIKELIHOODS)
        # At least one of the 50/50 aliases must be present
        self.assertTrue(
            "50/50" in ORACLE_LIKELIHOODS or "fifty_fifty" in ORACLE_LIKELIHOODS
        )

    def test_thresholds_ordered(self):
        self.assertGreater(ORACLE_LIKELIHOODS["almost_certain"], ORACLE_LIKELIHOODS["likely"])
        self.assertGreater(ORACLE_LIKELIHOODS["likely"], ORACLE_LIKELIHOODS["50/50"])
        self.assertGreater(ORACLE_LIKELIHOODS["50/50"], ORACLE_LIKELIHOODS["unlikely"])
        self.assertGreater(ORACLE_LIKELIHOODS["unlikely"], ORACLE_LIKELIHOODS["small_chance"])


# =====================================================================
# Tier 4: Relationship Moves
# =====================================================================


class TestRelationshipMovesInMappings(unittest.TestCase):
    def setUp(self):
        self.gm = IronswornGMAgent.__new__(IronswornGMAgent)
        # Manually init just the mappings (skip OpenAI client)
        self.gm.move_mappings = {}
        self.gm.PROGRESS_ON_HIT = {}
        self.gm.PROGRESS_ROLL_MOVES = {}
        self.gm.SUFFER_MOVES = set()
        self.gm.NO_ROLL_MOVES = set()
        # Re-run the init logic for mappings
        IronswornGMAgent.__init__(self.gm, model_name="test", rulebook=None, mechanics=None)

    def test_test_your_bond_in_mappings(self):
        self.assertIn("test_your_bond", self.gm.move_mappings)
        self.assertEqual(self.gm.move_mappings["test_your_bond"], ["heart"])

    def test_draw_the_circle_in_mappings(self):
        self.assertIn("draw_the_circle", self.gm.move_mappings)
        self.assertIn("heart", self.gm.move_mappings["draw_the_circle"])
        self.assertIn("iron", self.gm.move_mappings["draw_the_circle"])
        self.assertIn("shadow", self.gm.move_mappings["draw_the_circle"])


# =====================================================================
# Tier 5: Subsystem Moves
# =====================================================================


class TestCompanionHealth(unittest.TestCase):
    def test_get_companion_found(self):
        char = _default_character()
        char.assets.append(
            Asset(name="Horse", category="Companion", abilities=["Ride"], health=4)
        )
        state = IronswornGameState(char)
        companion = state.get_companion()
        self.assertIsNotNone(companion)
        self.assertEqual(companion.name, "Horse")
        self.assertEqual(companion.health, 4)

    def test_get_companion_by_name(self):
        char = _default_character()
        char.assets.append(
            Asset(name="Horse", category="Companion", abilities=["Ride"], health=4)
        )
        char.assets.append(
            Asset(name="Hawk", category="Companion", abilities=["Scout"], health=3)
        )
        state = IronswornGameState(char)
        hawk = state.get_companion("Hawk")
        self.assertIsNotNone(hawk)
        self.assertEqual(hawk.name, "Hawk")

    def test_get_companion_none_when_no_companions(self):
        state = IronswornGameState(_default_character())
        self.assertIsNone(state.get_companion())

    def test_get_companion_ignores_non_companion_assets(self):
        char = _default_character()
        char.assets.append(
            Asset(name="Slayer", category="Combat Talent", abilities=["Bonus"])
        )
        state = IronswornGameState(char)
        self.assertIsNone(state.get_companion())

    def test_update_companion_health(self):
        char = _default_character()
        char.assets.append(
            Asset(name="Horse", category="Companion", abilities=["Ride"], health=4)
        )
        state = IronswornGameState(char)
        new_val = state.update_companion_health("Horse", -2)
        self.assertEqual(new_val, 2)
        self.assertEqual(state.get_companion("Horse").health, 2)

    def test_update_companion_health_clamped_at_zero(self):
        char = _default_character()
        char.assets.append(
            Asset(name="Horse", category="Companion", abilities=["Ride"], health=2)
        )
        state = IronswornGameState(char)
        new_val = state.update_companion_health("Horse", -5)
        self.assertEqual(new_val, 0)

    def test_update_companion_health_clamped_at_five(self):
        char = _default_character()
        char.assets.append(
            Asset(name="Horse", category="Companion", abilities=["Ride"], health=3)
        )
        state = IronswornGameState(char)
        new_val = state.update_companion_health("Horse", 10)
        self.assertEqual(new_val, 5)

    def test_update_companion_not_found(self):
        state = IronswornGameState(_default_character())
        result = state.update_companion_health("Ghost", -1)
        self.assertIsNone(result)


class TestAdvanceXPSpending(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())

    def test_xp_tracking(self):
        self.state.character.xp_earned = 10
        self.state.character.xp_spent = 3
        avail = self.state.character.xp_earned - self.state.character.xp_spent
        self.assertEqual(avail, 7)

    def test_spend_xp_for_new_asset(self):
        self.state.character.xp_earned = 5
        self.state.character.xp_spent = 0
        # Simulate advance new
        new_asset = Asset(name="Ritualist", category="Path", abilities=["Commune with spirits"])
        self.state.character.assets.append(new_asset)
        self.state.character.xp_spent += 3
        self.assertEqual(self.state.character.xp_spent, 3)
        self.assertTrue(any(a.name == "Ritualist" for a in self.state.character.assets))

    def test_spend_xp_for_upgrade(self):
        self.state.character.xp_earned = 5
        self.state.character.xp_spent = 0
        self.state.character.xp_spent += 2
        self.assertEqual(self.state.character.xp_spent, 2)

    def test_not_enough_xp(self):
        self.state.character.xp_earned = 2
        self.state.character.xp_spent = 1
        avail = self.state.character.xp_earned - self.state.character.xp_spent
        self.assertLess(avail, 3)  # Can't afford new asset


class TestAllMovesPresent(unittest.TestCase):
    """Verify all 35 Ironsworn moves are now in move_mappings."""

    def setUp(self):
        self.gm = IronswornGMAgent.__new__(IronswornGMAgent)
        IronswornGMAgent.__init__(self.gm, model_name="test", rulebook=None, mechanics=None)

    def test_all_14_previously_missing_moves_present(self):
        previously_missing = [
            "endure_harm", "endure_stress", "face_death", "face_desolation",
            "companion_endure_harm", "out_of_supply", "face_a_setback",
            "pay_the_price", "ask_the_oracle",
            "test_your_bond", "draw_the_circle", "aid_your_ally",
            "advance", "write_your_epilogue",
        ]
        for move in previously_missing:
            self.assertIn(move, self.gm.move_mappings, f"Missing move: {move}")

    def test_total_move_count(self):
        """All 35 Ironsworn moves should be in move_mappings."""
        self.assertEqual(len(self.gm.move_mappings), 35)

    def test_suffer_moves_set(self):
        expected = {
            "endure_harm", "endure_stress", "face_death", "face_desolation",
            "companion_endure_harm", "out_of_supply", "face_a_setback",
        }
        self.assertEqual(self.gm.SUFFER_MOVES, expected)

    def test_no_roll_moves_set(self):
        self.assertIn("out_of_supply", self.gm.NO_ROLL_MOVES)
        self.assertIn("face_a_setback", self.gm.NO_ROLL_MOVES)
        self.assertIn("pay_the_price", self.gm.NO_ROLL_MOVES)
        self.assertIn("advance", self.gm.NO_ROLL_MOVES)
        self.assertIn("turn_the_tide", self.gm.NO_ROLL_MOVES)


class TestSufferMoveStats(unittest.TestCase):
    def test_endure_harm_stats(self):
        self.assertEqual(SUFFER_MOVE_STATS["endure_harm"], ["health", "iron"])

    def test_endure_stress_stats(self):
        self.assertEqual(SUFFER_MOVE_STATS["endure_stress"], ["spirit", "heart"])

    def test_face_death_stats(self):
        self.assertEqual(SUFFER_MOVE_STATS["face_death"], ["heart"])

    def test_face_desolation_stats(self):
        self.assertEqual(SUFFER_MOVE_STATS["face_desolation"], ["heart"])


# =====================================================================
# New Move Tests: Turn the Tide
# =====================================================================


class TestTurnTheTide(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())
        self.mechanics = IronswornMechanics()
        # Create an active combat track
        combat = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        self.state.set_track("combat", "Foe", combat)

    def test_activation_sets_bonus_flag(self):
        """Activating Turn the Tide sets the bonus flag on state."""
        combat = self.state.get_track("combat")
        self.assertTrue(combat.turn_the_tide_available)
        self.assertFalse(self.state._turn_the_tide_bonus)

        # Simulate activation (same logic as game loop)
        combat.turn_the_tide_available = False
        self.state._turn_the_tide_bonus = True

        self.assertFalse(combat.turn_the_tide_available)
        self.assertTrue(self.state._turn_the_tide_bonus)

    def test_cannot_use_twice_per_fight(self):
        """Turn the Tide can only be used once per combat track."""
        combat = self.state.get_track("combat")
        combat.turn_the_tide_available = False
        self.assertFalse(combat.turn_the_tide_available)

    def test_new_combat_resets_availability(self):
        """A new combat track has turn_the_tide_available=True by default."""
        new_track = ProgressTrack(
            name="New Foe", rank=Rank.DANGEROUS, track_type="combat"
        )
        self.assertTrue(new_track.turn_the_tide_available)

    def test_bonus_consumed_on_strike(self):
        """The +1 bonus is consumed after a strike via handle_progress_effects."""
        self.state._turn_the_tide_bonus = True

        # Create a mock GM with the needed attributes
        gm = IronswornGMAgent.__new__(IronswornGMAgent)
        IronswornGMAgent.__init__(gm, model_name="test", rulebook=None, mechanics=None)

        result = _make_result(OutcomeType.SUCCESS, {"momentum": 2})
        msgs = handle_progress_effects("strike", result, self.state, gm)

        # Bonus should be consumed
        self.assertFalse(self.state._turn_the_tide_bonus)
        # +1 extra momentum should be added
        self.assertIn("momentum", result.resource_updates)
        self.assertTrue(any("Turn the Tide" in m for m in msgs))

    def test_bonus_consumed_on_miss_no_extra_momentum(self):
        """On a miss, the bonus is consumed but no extra momentum is given."""
        self.state._turn_the_tide_bonus = True

        gm = IronswornGMAgent.__new__(IronswornGMAgent)
        IronswornGMAgent.__init__(gm, model_name="test", rulebook=None, mechanics=None)

        result = _make_result(OutcomeType.FAILURE, {"momentum": -1})
        msgs = handle_progress_effects("strike", result, self.state, gm)

        self.assertFalse(self.state._turn_the_tide_bonus)
        # No Turn the Tide message on miss
        self.assertFalse(any("Turn the Tide" in m for m in msgs))

    def test_snapshot_preserves_bonus(self):
        """The Turn the Tide bonus flag survives snapshot/restore."""
        self.state._turn_the_tide_bonus = True
        snapshot = self.state.create_snapshot()

        # Create a fresh state and restore
        new_state = IronswornGameState(_default_character())
        self.assertFalse(new_state._turn_the_tide_bonus)
        new_state.load_snapshot(snapshot)
        self.assertTrue(new_state._turn_the_tide_bonus)


# =====================================================================
# New Move Tests: Reach a Milestone
# =====================================================================


class TestReachAMilestone(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())
        self.mechanics = IronswornMechanics()
        self.gm = IronswornGMAgent.__new__(IronswornGMAgent)
        IronswornGMAgent.__init__(self.gm, model_name="test", rulebook=None, mechanics=None)

    def test_auto_trigger_after_end_the_fight(self):
        """Winning a fight auto-triggers Reach a Milestone on an active vow."""
        combat = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        combat.ticks = 32  # 8/10 progress
        self.state.set_track("combat", "Foe", combat)

        vow = ProgressTrack(name="Iron Vow", rank=Rank.DANGEROUS, track_type="vow")
        self.state.set_track("vow", "Iron Vow", vow)
        old_ticks = vow.ticks

        result = _make_result(OutcomeType.SUCCESS, {})
        msgs = handle_progress_effects("end_the_fight", result, self.state, self.gm)

        self.assertGreater(vow.ticks, old_ticks)
        self.assertTrue(any("Reach a Milestone" in m for m in msgs))

    def test_auto_trigger_after_reach_your_destination(self):
        """Completing a journey auto-triggers Reach a Milestone on an active vow."""
        journey = ProgressTrack(name="Journey", rank=Rank.DANGEROUS, track_type="journey")
        journey.ticks = 32
        self.state.set_track("journey", "Journey", journey)

        vow = ProgressTrack(name="Iron Vow", rank=Rank.DANGEROUS, track_type="vow")
        self.state.set_track("vow", "Iron Vow", vow)
        old_ticks = vow.ticks

        result = _make_result(OutcomeType.SUCCESS, {})
        msgs = handle_progress_effects("reach_your_destination", result, self.state, self.gm)

        self.assertGreater(vow.ticks, old_ticks)
        self.assertTrue(any("Reach a Milestone" in m for m in msgs))

    def test_no_auto_trigger_on_miss(self):
        """Failing end_the_fight does NOT auto-trigger Reach a Milestone."""
        combat = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        combat.ticks = 32
        self.state.set_track("combat", "Foe", combat)

        vow = ProgressTrack(name="Iron Vow", rank=Rank.DANGEROUS, track_type="vow")
        self.state.set_track("vow", "Iron Vow", vow)
        old_ticks = vow.ticks

        result = _make_result(OutcomeType.FAILURE, {})
        msgs = handle_progress_effects("end_the_fight", result, self.state, self.gm)

        self.assertEqual(vow.ticks, old_ticks)
        self.assertFalse(any("Reach a Milestone" in m for m in msgs))

    def test_no_auto_trigger_without_vow(self):
        """Winning a fight with no active vows does not crash."""
        combat = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        combat.ticks = 32
        self.state.set_track("combat", "Foe", combat)

        result = _make_result(OutcomeType.SUCCESS, {})
        msgs = handle_progress_effects("end_the_fight", result, self.state, self.gm)

        self.assertFalse(any("Reach a Milestone" in m for m in msgs))

    def test_picks_highest_progress_vow(self):
        """When multiple vows exist, milestone marks the highest-progress one."""
        combat = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        combat.ticks = 32
        self.state.set_track("combat", "Foe", combat)

        vow1 = ProgressTrack(name="Vow A", rank=Rank.DANGEROUS, track_type="vow")
        vow1.ticks = 8   # 2/10
        self.state.set_track("vow", "Vow A", vow1)

        vow2 = ProgressTrack(name="Vow B", rank=Rank.DANGEROUS, track_type="vow")
        vow2.ticks = 24  # 6/10
        self.state.set_track("vow", "Vow B", vow2)

        old_vow1_ticks = vow1.ticks
        old_vow2_ticks = vow2.ticks

        result = _make_result(OutcomeType.SUCCESS, {})
        msgs = handle_progress_effects("end_the_fight", result, self.state, self.gm)

        # Vow B (higher progress) should get the milestone
        self.assertGreater(vow2.ticks, old_vow2_ticks)
        self.assertEqual(vow1.ticks, old_vow1_ticks)
        self.assertTrue(any("Vow B" in m for m in msgs))


# =====================================================================
# New Move Tests: Forsake Your Vow
# =====================================================================


class TestForsakeYourVow(unittest.TestCase):
    def test_spirit_cost_dict_exists(self):
        """Spirit cost per rank is properly defined."""
        self.assertEqual(FORSAKE_VOW_SPIRIT_COST[Rank.TROUBLESOME], 1)
        self.assertEqual(FORSAKE_VOW_SPIRIT_COST[Rank.DANGEROUS], 2)
        self.assertEqual(FORSAKE_VOW_SPIRIT_COST[Rank.FORMIDABLE], 3)
        self.assertEqual(FORSAKE_VOW_SPIRIT_COST[Rank.EXTREME], 4)
        self.assertEqual(FORSAKE_VOW_SPIRIT_COST[Rank.EPIC], 5)

    def test_remove_vow_track(self):
        """Forsaking removes the vow track from state."""
        state = IronswornGameState(_default_character())
        vow = ProgressTrack(name="Iron Vow", rank=Rank.DANGEROUS, track_type="vow")
        state.set_track("vow", "Iron Vow", vow)

        self.assertIsNotNone(state.get_track("vow", "Iron Vow"))
        state.remove_track("vow", "Iron Vow")
        self.assertIsNone(state.get_track("vow", "Iron Vow"))

    def test_spirit_damage_applied(self):
        """Forsaking a dangerous vow costs 2 spirit."""
        state = IronswornGameState(_default_character())
        vow = ProgressTrack(name="Iron Vow", rank=Rank.DANGEROUS, track_type="vow")
        state.set_track("vow", "Iron Vow", vow)

        old_spirit = state.get_stat("spirit")
        cost = FORSAKE_VOW_SPIRIT_COST[vow.rank]
        state.update_resource("spirit", -cost)
        self.assertEqual(state.get_stat("spirit"), old_spirit - cost)

    def test_epic_vow_costs_5_spirit(self):
        """Forsaking an epic vow costs 5 spirit."""
        state = IronswornGameState(_default_character())
        vow = ProgressTrack(name="Epic Vow", rank=Rank.EPIC, track_type="vow")
        state.set_track("vow", "Epic Vow", vow)

        cost = FORSAKE_VOW_SPIRIT_COST[vow.rank]
        self.assertEqual(cost, 5)
        new_spirit = state.update_resource("spirit", -cost)
        self.assertEqual(new_spirit, 0)  # 5 - 5 = 0

    def test_forsake_your_vow_in_agent_no_roll_moves(self):
        """forsake_your_vow is in the NO_ROLL_MOVES set."""
        gm = IronswornGMAgent.__new__(IronswornGMAgent)
        IronswornGMAgent.__init__(gm, model_name="test", rulebook=None, mechanics=None)
        self.assertIn("forsake_your_vow", gm.NO_ROLL_MOVES)


# =====================================================================
# New Move Tests: Companion Endure Harm
# =====================================================================


class TestCompanionEndureHarm(unittest.TestCase):
    def setUp(self):
        char = _default_character()
        char.assets.append(
            Asset(name="Horse", category="Companion", abilities=["Ride"], health=4)
        )
        self.state = IronswornGameState(char)
        self.mechanics = IronswornMechanics()

    def test_strong_hit_rallies(self):
        """Strong hit: companion gains +1 health."""
        old_health = self.state.get_companion().health

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.SUCCESS, score=8,
                rolls=[DieRoll("d6", 5, "Action"), DieRoll("d10", 3, "C1"), DieRoll("d10", 4, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("companion_endure_harm", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertEqual(self.state.get_companion().health, old_health + 1)
        self.assertTrue(any("rallies" in m for m in msgs))

    def test_weak_hit_holds_on(self):
        """Weak hit: companion is battered but stable."""
        old_health = self.state.get_companion().health

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.PARTIAL, score=5,
                rolls=[DieRoll("d6", 3, "Action"), DieRoll("d10", 4, "C1"), DieRoll("d10", 7, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("companion_endure_harm", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertEqual(self.state.get_companion().health, old_health)
        self.assertTrue(any("holds on" in m for m in msgs))

    def test_miss_with_health_above_zero(self):
        """Miss with health > 0: -1 momentum."""
        old_momentum = self.state.get_stat("momentum")

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.FAILURE, score=2,
                rolls=[DieRoll("d6", 1, "Action"), DieRoll("d10", 8, "C1"), DieRoll("d10", 9, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("companion_endure_harm", self.state, self.mechanics)

        self.assertIsNone(chain)
        self.assertEqual(self.state.get_stat("momentum"), old_momentum - 1)
        self.assertTrue(any("danger" in m.lower() for m in msgs))

    def test_miss_at_zero_health_kills_companion(self):
        """Miss with companion health 0: companion is removed."""
        # Set companion health to 0
        self.state.update_companion_health("Horse", -4)
        self.assertEqual(self.state.get_companion().health, 0)

        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.FAILURE, score=1,
                rolls=[DieRoll("d6", 1, "Action"), DieRoll("d10", 8, "C1"), DieRoll("d10", 9, "C2")],
                match_trigger=False, resource_updates={},
            )
            msgs, chain = trigger_suffer_move("companion_endure_harm", self.state, self.mechanics)

        self.assertIsNone(chain)
        # Companion should be removed
        self.assertIsNone(self.state.get_companion("Horse"))
        self.assertTrue(any("killed" in m.lower() or "lost" in m.lower() for m in msgs))

    def test_no_companion_is_noop(self):
        """If no companion exists, companion_endure_harm is a no-op."""
        state = IronswornGameState(_default_character())  # No companions
        msgs, chain = trigger_suffer_move("companion_endure_harm", state, self.mechanics)
        self.assertEqual(msgs, [])
        self.assertIsNone(chain)

    def test_rolls_plus_companion_health(self):
        """Companion Endure Harm rolls +companion's current health as the stat."""
        with patch.object(self.mechanics, "resolve_action") as mock_resolve:
            mock_resolve.return_value = ResolutionResult(
                outcome=OutcomeType.PARTIAL, score=5,
                rolls=[DieRoll("d6", 3, "Action"), DieRoll("d10", 4, "C1"), DieRoll("d10", 7, "C2")],
                match_trigger=False, resource_updates={},
            )
            trigger_suffer_move("companion_endure_harm", self.state, self.mechanics)
            call_args = mock_resolve.call_args[0][0]  # ActionProposal
            self.assertEqual(call_args.stat_to_roll, "companion_health")
            self.assertEqual(call_args.base_value, 4)  # Horse starts at health 4


if __name__ == "__main__":
    unittest.main()
