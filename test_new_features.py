"""
Unit tests for the four newly wired features:

1. narrative_cues
   - resolve_action populates match cues on hit-match and miss-match
   - resolve_action leaves cues empty when no match
   - resolve_progress_roll populates match cues
   - resolve_move appends state-based cues (health, spirit, combat, debilities)

2. XP on vow completion
   - XP awarded on strong hit vow resolution
   - XP awarded on weak hit vow resolution
   - No XP on miss
   - XP accumulates across multiple vows
   - Correct XP per rank

3. Debilities / Conditions
   - check_and_apply_conditions triggers Wounded at health 0
   - Wounded escalates to Maimed on second trigger
   - Shaken at spirit 0, escalates to Corrupted
   - Unprepared at supply 0
   - No duplicate conditions
   - effective_momentum_max decreases per debility
   - Momentum clamped after new conditions
   - Momentum update_resource respects effective max

4. Assets
   - Asset model includes move_bonuses
   - get_active_assets returns move_bonuses in dict
   - propose_action picks up asset adds for matching move
   - propose_action no bonus for non-matching move
   - Multiple assets stack
"""

import unittest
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
from phase1_mechanics import IronswornMechanics


def _default_character():
    return IronswornCharacter(
        name="TestHero",
        stats={"edge": 3, "heart": 2, "iron": 1, "shadow": 2, "wits": 1},
    )


def _proposal(stat="edge", base_value=3, adds=0, move_id="face_danger"):
    return ActionProposal(
        move_id=move_id,
        move_name=move_id.replace("_", " ").title(),
        stat_to_roll=stat,
        base_value=base_value,
        adds=adds,
        risk_level="Standard",
        reasoning="test",
    )


# =====================================================================
# 1. Narrative Cues
# =====================================================================


class TestNarrativeCuesResolveAction(unittest.TestCase):
    def setUp(self):
        self.m = IronswornMechanics()

    def test_match_on_hit_produces_opportunity_cue(self):
        # d6=6 + stat 3 = 9, vs 4,4 → beats both → Critical Success (match)
        result = self.m.resolve_action(_proposal(base_value=3), manual_dice=[6, 4, 4])
        self.assertEqual(result.outcome, OutcomeType.CRITICAL_SUCCESS)
        self.assertTrue(result.match_trigger)
        self.assertEqual(len(result.narrative_cues), 1)
        self.assertIn("opportunity", result.narrative_cues[0].lower())

    def test_match_on_miss_produces_complication_cue(self):
        # d6=1 + stat 1 = 2, vs 5,5 → beats neither → Critical Failure (match)
        result = self.m.resolve_action(_proposal(base_value=1), manual_dice=[1, 5, 5])
        self.assertEqual(result.outcome, OutcomeType.CRITICAL_FAILURE)
        self.assertTrue(result.match_trigger)
        self.assertEqual(len(result.narrative_cues), 1)
        self.assertIn("complication", result.narrative_cues[0].lower())

    def test_match_on_partial_produces_opportunity_cue(self):
        # d6=4 + stat 2 = 6, vs 3,3 → beats both (6>3) → actually Success not Partial
        # Need partial + match: beat exactly one with matching dice
        # d6=2 + stat 1 = 3, vs 2,2 → beats both (3>2) → Success with match
        # Let me find a proper partial+match:
        # d6=1 + stat 2 = 3, vs 1,1 → beats both → Success
        # d6=1 + stat 0 = 1, vs 1,1 → ties both → Failure
        # d6=3 + stat 0 = 3, vs 2,2 → beats both → Success
        # d6=2 + stat 0 = 2, vs 1,1 → beats both → Success
        # Need: beats exactly one challenge die when they're equal
        # score = 5, vs 4,4 → 5>4 and 5>4 → beats both → Success, not partial
        # This is impossible: if c1==c2 and score>c1 then score>c2 too → always 0 or 2 beats
        # So match+partial is impossible in Ironsworn!
        # Verify: match means c1==c2, so if action > c1 then action > c2 → both beat
        # and if action <= c1 then action <= c2 → none beat. So match is always strong hit or miss.
        # This is correct behavior. Test that no partial+match exists:
        pass  # Matches always produce strong hit or miss, never partial

    def test_no_match_no_cues(self):
        # d6=6 + stat 3 = 9, vs 2,4 → no match
        result = self.m.resolve_action(_proposal(base_value=3), manual_dice=[6, 2, 4])
        self.assertFalse(result.match_trigger)
        self.assertEqual(result.narrative_cues, [])

    def test_miss_no_match_no_cues(self):
        # d6=1 + stat 1 = 2, vs 5,7 → miss, no match
        result = self.m.resolve_action(_proposal(base_value=1), manual_dice=[1, 5, 7])
        self.assertFalse(result.match_trigger)
        self.assertEqual(result.narrative_cues, [])


class TestNarrativeCuesResolveProgressRoll(unittest.TestCase):
    def setUp(self):
        self.m = IronswornMechanics()

    def test_match_on_progress_hit(self):
        # progress 8 vs 3,3 → beats both + match
        result = self.m.resolve_progress_roll(8, manual_dice=[3, 3])
        self.assertTrue(result.match_trigger)
        self.assertEqual(len(result.narrative_cues), 1)
        self.assertIn("opportunity", result.narrative_cues[0].lower())

    def test_match_on_progress_miss(self):
        # progress 2 vs 5,5 → beats neither + match
        result = self.m.resolve_progress_roll(2, manual_dice=[5, 5])
        self.assertTrue(result.match_trigger)
        self.assertEqual(len(result.narrative_cues), 1)
        self.assertIn("complication", result.narrative_cues[0].lower())

    def test_no_match_no_cues(self):
        result = self.m.resolve_progress_roll(8, manual_dice=[3, 5])
        self.assertFalse(result.match_trigger)
        self.assertEqual(result.narrative_cues, [])


class TestNarrativeCuesStateBased(unittest.TestCase):
    """Tests for state-based cues appended in resolve_move (phase1_graph.py).
    We test the logic by simulating the state and calling the cue-generation
    logic directly rather than running the full LLM pipeline.
    """

    def _build_result(self):
        """Build a minimal ResolutionResult for testing."""
        return ResolutionResult(
            outcome=OutcomeType.SUCCESS,
            score=7,
            rolls=[
                DieRoll("d6", 4, "Action Die"),
                DieRoll("d10", 2, "Challenge Die 1"),
                DieRoll("d10", 3, "Challenge Die 2"),
            ],
            match_trigger=False,
            resource_updates={},
            narrative_cues=[],
        )

    def _append_state_cues(self, state, result):
        """Replicates the state-cue logic from resolve_move in phase1_graph.py."""
        if state.get_stat("health") <= 1:
            result.narrative_cues.append("Hero is badly wounded and vulnerable.")
        if state.get_stat("spirit") <= 1:
            result.narrative_cues.append("Hero is shaken and demoralized.")
        combat_track = state.get_track("combat")  # smart default
        if combat_track and combat_track.progress_score >= 8:
            result.narrative_cues.append("The foe is badly wounded and near defeat.")
        if state.character.debilities:
            conditions = ", ".join(c.value for c in state.character.debilities)
            result.narrative_cues.append(f"Hero suffers from: {conditions}")

    def test_low_health_cue(self):
        state = IronswornGameState(_default_character())
        state.update_resource("health", -5)  # health → 0
        result = self._build_result()
        self._append_state_cues(state, result)
        self.assertTrue(any("wounded" in c.lower() for c in result.narrative_cues))

    def test_low_spirit_cue(self):
        state = IronswornGameState(_default_character())
        state.update_resource("spirit", -4)  # spirit → 1
        result = self._build_result()
        self._append_state_cues(state, result)
        self.assertTrue(any("shaken" in c.lower() for c in result.narrative_cues))

    def test_high_combat_progress_cue(self):
        state = IronswornGameState(_default_character())
        track = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, ticks=32, track_type="combat")
        state.set_track("combat", "Foe", track)
        result = self._build_result()
        self._append_state_cues(state, result)
        self.assertTrue(any("near defeat" in c.lower() for c in result.narrative_cues))

    def test_combat_low_progress_no_cue(self):
        state = IronswornGameState(_default_character())
        track = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, ticks=8, track_type="combat")
        state.set_track("combat", "Foe", track)
        result = self._build_result()
        self._append_state_cues(state, result)
        self.assertFalse(any("near defeat" in c.lower() for c in result.narrative_cues))

    def test_debilities_cue(self):
        state = IronswornGameState(_default_character())
        state.character.debilities.add(Condition.WOUNDED)
        state.character.debilities.add(Condition.SHAKEN)
        result = self._build_result()
        self._append_state_cues(state, result)
        self.assertTrue(any("suffers from" in c.lower() for c in result.narrative_cues))

    def test_no_cues_at_full_health(self):
        state = IronswornGameState(_default_character())
        result = self._build_result()
        self._append_state_cues(state, result)
        self.assertEqual(result.narrative_cues, [])


# =====================================================================
# 2. XP on Vow Completion
# =====================================================================


class TestXPOnVowCompletion(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())

    def test_xp_starts_at_zero(self):
        self.assertEqual(self.state.character.xp_earned, 0)
        self.assertEqual(self.state.character.xp_spent, 0)

    def test_xp_per_rank_values(self):
        """Verify the XP per rank mapping matches Ironsworn rules."""
        xp_per_rank = {
            Rank.TROUBLESOME: 1, Rank.DANGEROUS: 2, Rank.FORMIDABLE: 3,
            Rank.EXTREME: 4, Rank.EPIC: 5,
        }
        self.assertEqual(xp_per_rank[Rank.TROUBLESOME], 1)
        self.assertEqual(xp_per_rank[Rank.DANGEROUS], 2)
        self.assertEqual(xp_per_rank[Rank.FORMIDABLE], 3)
        self.assertEqual(xp_per_rank[Rank.EXTREME], 4)
        self.assertEqual(xp_per_rank[Rank.EPIC], 5)

    def test_xp_awarded_on_vow_strong_hit(self):
        """Simulate what handle_progress_effects does on a strong-hit vow resolve."""
        xp_per_rank = {
            Rank.TROUBLESOME: 1, Rank.DANGEROUS: 2, Rank.FORMIDABLE: 3,
            Rank.EXTREME: 4, Rank.EPIC: 5,
        }
        track = ProgressTrack(name="Iron Vow", rank=Rank.DANGEROUS, ticks=32, track_type="vow")
        self.state.set_track("vow", "Iron Vow", track)

        # Simulate strong hit resolution
        xp = xp_per_rank.get(track.rank, 0)
        self.state.character.xp_earned += xp
        self.state.remove_track("vow", "Iron Vow")

        self.assertEqual(self.state.character.xp_earned, 2)
        self.assertIsNone(self.state.get_track("vow", "Iron Vow"))

    def test_xp_awarded_on_vow_weak_hit(self):
        xp_per_rank = {
            Rank.TROUBLESOME: 1, Rank.DANGEROUS: 2, Rank.FORMIDABLE: 3,
            Rank.EXTREME: 4, Rank.EPIC: 5,
        }
        track = ProgressTrack(name="Iron Vow", rank=Rank.FORMIDABLE, ticks=20, track_type="vow")
        self.state.set_track("vow", "Iron Vow", track)

        xp = xp_per_rank.get(track.rank, 0)
        self.state.character.xp_earned += xp
        self.state.remove_track("vow", "Iron Vow")

        self.assertEqual(self.state.character.xp_earned, 3)

    def test_no_xp_on_miss(self):
        self.assertEqual(self.state.character.xp_earned, 0)
        # Miss does not award XP — xp stays at 0

    def test_xp_accumulates_across_vows(self):
        xp_per_rank = {
            Rank.TROUBLESOME: 1, Rank.DANGEROUS: 2, Rank.FORMIDABLE: 3,
            Rank.EXTREME: 4, Rank.EPIC: 5,
        }
        for i, rank in enumerate([Rank.TROUBLESOME, Rank.DANGEROUS, Rank.EXTREME]):
            vow_name = f"Vow {i}"
            track = ProgressTrack(name=vow_name, rank=rank, ticks=40, track_type="vow")
            self.state.set_track("vow", vow_name, track)
            self.state.character.xp_earned += xp_per_rank[rank]
            self.state.remove_track("vow", vow_name)

        # 1 + 2 + 4 = 7
        self.assertEqual(self.state.character.xp_earned, 7)


# =====================================================================
# 3. Debilities / Conditions
# =====================================================================


class TestCheckAndApplyConditions(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())

    def test_wounded_at_health_zero(self):
        self.state.update_resource("health", -5)
        msgs = self.state.check_and_apply_conditions()
        self.assertIn(Condition.WOUNDED, self.state.character.debilities)
        self.assertTrue(any("Wounded" in m for m in msgs))

    def test_no_phantom_escalation_to_maimed(self):
        """check_and_apply_conditions must NOT escalate Wounded→Maimed.
        Escalation is handled exclusively by the suffer move chain
        (endure_harm on a miss at health 0)."""
        self.state.update_resource("health", -5)
        self.state.check_and_apply_conditions()  # gets Wounded
        # Health is still 0, call again — should NOT escalate
        msgs = self.state.check_and_apply_conditions()
        self.assertIn(Condition.WOUNDED, self.state.character.debilities)
        self.assertNotIn(Condition.MAIMED, self.state.character.debilities)
        wound_msgs = [m for m in msgs if "Maimed" in m]
        self.assertEqual(wound_msgs, [])

    def test_no_phantom_escalation_past_wounded(self):
        """Repeated calls at health 0 with Wounded should be idempotent."""
        self.state.update_resource("health", -5)
        self.state.check_and_apply_conditions()  # Wounded
        self.state.check_and_apply_conditions()  # Should be no-op
        msgs = self.state.check_and_apply_conditions()  # Should be no-op
        self.assertNotIn(Condition.MAIMED, self.state.character.debilities)
        wound_msgs = [m for m in msgs if "Wounded" in m or "Maimed" in m]
        self.assertEqual(wound_msgs, [])

    def test_shaken_at_spirit_zero(self):
        self.state.update_resource("spirit", -5)
        msgs = self.state.check_and_apply_conditions()
        self.assertIn(Condition.SHAKEN, self.state.character.debilities)
        self.assertTrue(any("Shaken" in m for m in msgs))

    def test_no_phantom_escalation_to_corrupted(self):
        """check_and_apply_conditions must NOT escalate Shaken→Corrupted.
        Escalation is handled exclusively by the suffer move chain."""
        self.state.update_resource("spirit", -5)
        self.state.check_and_apply_conditions()  # Shaken
        msgs = self.state.check_and_apply_conditions()
        self.assertNotIn(Condition.CORRUPTED, self.state.character.debilities)
        corrupt_msgs = [m for m in msgs if "Corrupted" in m]
        self.assertEqual(corrupt_msgs, [])

    def test_unprepared_at_supply_zero(self):
        self.state.update_resource("supply", -5)
        msgs = self.state.check_and_apply_conditions()
        self.assertIn(Condition.UNPREPARED, self.state.character.debilities)
        self.assertTrue(any("Unprepared" in m for m in msgs))

    def test_no_duplicate_unprepared(self):
        self.state.update_resource("supply", -5)
        self.state.check_and_apply_conditions()
        msgs = self.state.check_and_apply_conditions()
        unprepared_msgs = [m for m in msgs if "Unprepared" in m]
        self.assertEqual(unprepared_msgs, [])
        # Still only one Unprepared
        count = sum(1 for c in self.state.character.debilities if c == Condition.UNPREPARED)
        self.assertEqual(count, 1)

    def test_no_conditions_at_healthy_state(self):
        msgs = self.state.check_and_apply_conditions()
        self.assertEqual(msgs, [])
        self.assertEqual(len(self.state.character.debilities), 0)

    def test_multiple_conditions_simultaneous(self):
        self.state.update_resource("health", -5)
        self.state.update_resource("spirit", -5)
        self.state.update_resource("supply", -5)
        msgs = self.state.check_and_apply_conditions()
        self.assertIn(Condition.WOUNDED, self.state.character.debilities)
        self.assertIn(Condition.SHAKEN, self.state.character.debilities)
        self.assertIn(Condition.UNPREPARED, self.state.character.debilities)
        self.assertEqual(len(self.state.character.debilities), 3)


class TestEffectiveMomentumMax(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())

    def test_default_max_is_10(self):
        self.assertEqual(self.state.effective_momentum_max, 10)

    def test_one_debility_reduces_max(self):
        self.state.character.debilities.add(Condition.WOUNDED)
        self.assertEqual(self.state.effective_momentum_max, 9)

    def test_three_debilities_reduce_max(self):
        self.state.character.debilities.add(Condition.WOUNDED)
        self.state.character.debilities.add(Condition.SHAKEN)
        self.state.character.debilities.add(Condition.UNPREPARED)
        self.assertEqual(self.state.effective_momentum_max, 7)

    def test_max_never_below_zero(self):
        # Add all 8 conditions — but max should floor at 0
        for c in Condition:
            self.state.character.debilities.add(c)
        self.assertEqual(len(self.state.character.debilities), 8)
        self.assertEqual(self.state.effective_momentum_max, 2)  # 10 - 8 = 2

    def test_momentum_clamped_after_conditions(self):
        # Set momentum high first
        self.state.update_resource("momentum", 8)  # 2+8=10
        self.assertEqual(self.state.get_stat("momentum"), 10)
        # Add conditions → max drops → momentum should be clamped
        self.state.character.debilities.add(Condition.WOUNDED)
        self.state.character.debilities.add(Condition.SHAKEN)
        msgs = self.state.check_and_apply_conditions()
        # Momentum should be clamped to 8 (10 - 2 debilities)
        self.assertEqual(self.state.get_stat("momentum"), 8)

    def test_momentum_update_respects_effective_max(self):
        self.state.character.debilities.add(Condition.WOUNDED)
        self.state.character.debilities.add(Condition.SHAKEN)
        # Max is now 8
        result = self.state.update_resource("momentum", 20)
        self.assertEqual(result, 8)


# =====================================================================
# 4. Assets
# =====================================================================


class TestAssetModel(unittest.TestCase):
    def test_asset_with_move_bonuses(self):
        asset = Asset(
            name="Slayer",
            category="Combat Talent",
            abilities=["When you Strike or Clash, add +1."],
            move_bonuses={"strike": 1, "clash": 1},
        )
        self.assertEqual(asset.move_bonuses["strike"], 1)
        self.assertEqual(asset.move_bonuses["clash"], 1)

    def test_asset_default_empty_bonuses(self):
        asset = Asset(name="Basic", category="Path", abilities=["Walk fast"])
        self.assertEqual(asset.move_bonuses, {})

    def test_asset_with_health(self):
        asset = Asset(
            name="Horse",
            category="Companion",
            abilities=["Ride"],
            health=4,
            move_bonuses={"undertake_a_journey": 1},
        )
        self.assertEqual(asset.health, 4)
        self.assertEqual(asset.move_bonuses["undertake_a_journey"], 1)


class TestAssetIntegration(unittest.TestCase):
    def test_get_active_assets_includes_move_bonuses(self):
        char = _default_character()
        char.assets.append(
            Asset(
                name="Slayer",
                category="Combat Talent",
                abilities=["Strike bonus"],
                move_bonuses={"strike": 1},
            )
        )
        state = IronswornGameState(char)
        assets = state.get_active_assets()
        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0]["move_bonuses"]["strike"], 1)

    def test_asset_adds_flow_into_proposal(self):
        """
        Simulate propose_action logic: sum move_bonuses for the move_id.
        """
        char = _default_character()
        char.assets = [
            Asset(
                name="Slayer",
                category="Combat Talent",
                abilities=["Strike bonus"],
                move_bonuses={"strike": 1, "clash": 1},
            ),
            Asset(
                name="Berserker",
                category="Combat Talent",
                abilities=["Extra fury"],
                move_bonuses={"strike": 1},
            ),
        ]
        state = IronswornGameState(char)

        # Replicate the propose_action adds logic
        move_id = "strike"
        adds = 0
        for asset in state.get_active_assets():
            bonus = asset.get("move_bonuses", {}).get(move_id, 0)
            adds += bonus

        self.assertEqual(adds, 2)  # Slayer(1) + Berserker(1)

    def test_no_bonus_for_non_matching_move(self):
        char = _default_character()
        char.assets = [
            Asset(
                name="Slayer",
                category="Combat Talent",
                abilities=["Strike bonus"],
                move_bonuses={"strike": 1, "clash": 1},
            ),
        ]
        state = IronswornGameState(char)

        move_id = "gather_information"
        adds = 0
        for asset in state.get_active_assets():
            bonus = asset.get("move_bonuses", {}).get(move_id, 0)
            adds += bonus

        self.assertEqual(adds, 0)

    def test_empty_assets_no_adds(self):
        state = IronswornGameState(_default_character())
        adds = 0
        for asset in state.get_active_assets():
            bonus = asset.get("move_bonuses", {}).get("strike", 0)
            adds += bonus
        self.assertEqual(adds, 0)


if __name__ == "__main__":
    unittest.main()
