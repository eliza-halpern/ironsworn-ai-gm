"""
Unit tests for phase1_mechanics.IronswornMechanics.

Test categories:
----------------
1. resolve_action
   - Strong hit when action score beats both challenge dice
   - Weak hit (partial) when action score beats one challenge die
   - Miss when action score beats neither
   - Match trigger when challenge dice are equal
   - Action score capped at 10
   - Adds contribute to action score
   - Manual dice produce deterministic results

2. resolve_progress_roll
   - Strong hit when progress score beats both challenge dice
   - Weak hit when progress score beats one
   - Miss when progress score beats neither
   - Match trigger on doubles
   - No resource_updates (progress rolls are clean)
   - Manual dice produce deterministic results

3. calculate_odds
   - High stat+adds → majority success
   - Zero stat+adds → majority failure
   - Probabilities sum to ~1.0
   - All outcome types present in result dict

4. calculate_progress_odds
   - Progress 10 → high success rate (exact)
   - Progress 0 → zero success rate (exact)
   - Probabilities sum to exactly 1.0 (exact enumeration)
   - Known exact values for progress=5

5. Resource updates from resolve_action
   - Miss → momentum -1
   - Strong hit → momentum +2
   - Partial → no momentum change
"""

import unittest
from core_architecture import ActionProposal, OutcomeType, DieRoll
from phase1_mechanics import IronswornMechanics


def _proposal(stat="edge", base_value=3, adds=0, move_id="face_danger"):
    """Helper to build a minimal ActionProposal for testing."""
    return ActionProposal(
        move_id=move_id,
        move_name=move_id.replace("_", " ").title(),
        stat_to_roll=stat,
        base_value=base_value,
        adds=adds,
        risk_level="Standard",
        reasoning="test",
    )


class TestResolveAction(unittest.TestCase):
    def setUp(self):
        self.m = IronswornMechanics()

    # --- Outcome determination ---

    def test_strong_hit_beats_both(self):
        # d6=6 + stat 3 = 9, vs challenge 2 and 4 → beats both → Success
        result = self.m.resolve_action(_proposal(base_value=3), manual_dice=[6, 2, 4])
        self.assertEqual(result.outcome, OutcomeType.SUCCESS)

    def test_weak_hit_beats_one(self):
        # d6=3 + stat 2 = 5, vs challenge 4 and 8 → beats 4 only → Partial
        result = self.m.resolve_action(_proposal(base_value=2), manual_dice=[3, 4, 8])
        self.assertEqual(result.outcome, OutcomeType.PARTIAL)

    def test_miss_beats_neither(self):
        # d6=1 + stat 1 = 2, vs challenge 5 and 7 → beats neither → Failure
        result = self.m.resolve_action(_proposal(base_value=1), manual_dice=[1, 5, 7])
        self.assertEqual(result.outcome, OutcomeType.FAILURE)

    def test_tie_goes_to_challenge(self):
        # d6=3 + stat 2 = 5, vs challenge 5 and 5 → ties don't beat → Critical Failure (match)
        result = self.m.resolve_action(_proposal(base_value=2), manual_dice=[3, 5, 5])
        self.assertEqual(result.outcome, OutcomeType.CRITICAL_FAILURE)

    def test_beats_exactly_one_tie_other(self):
        # d6=4 + stat 2 = 6, vs challenge 5 and 6 → beats 5, ties 6 → Partial
        result = self.m.resolve_action(_proposal(base_value=2), manual_dice=[4, 5, 6])
        self.assertEqual(result.outcome, OutcomeType.PARTIAL)

    # --- Match trigger ---

    def test_match_trigger_on_doubles(self):
        result = self.m.resolve_action(_proposal(base_value=3), manual_dice=[6, 4, 4])
        self.assertTrue(result.match_trigger)

    def test_no_match_on_different_challenge(self):
        result = self.m.resolve_action(_proposal(base_value=3), manual_dice=[6, 3, 7])
        self.assertFalse(result.match_trigger)

    # --- Action score cap ---

    def test_action_score_capped_at_10(self):
        # d6=6 + stat 5 + adds 3 = 14, should be capped at 10
        result = self.m.resolve_action(
            _proposal(base_value=5, adds=3), manual_dice=[6, 1, 1]
        )
        self.assertEqual(result.score, 10)

    def test_action_score_below_cap(self):
        # d6=2 + stat 2 + adds 0 = 4
        result = self.m.resolve_action(_proposal(base_value=2), manual_dice=[2, 1, 1])
        self.assertEqual(result.score, 4)

    # --- Adds ---

    def test_adds_contribute_to_score(self):
        # d6=3 + stat 2 + adds 2 = 7
        result = self.m.resolve_action(
            _proposal(base_value=2, adds=2), manual_dice=[3, 1, 1]
        )
        self.assertEqual(result.score, 7)

    # --- Roll recording ---

    def test_three_dice_recorded(self):
        result = self.m.resolve_action(_proposal(base_value=2), manual_dice=[4, 5, 6])
        self.assertEqual(len(result.rolls), 3)
        self.assertEqual(result.rolls[0].die_type, "d6")
        self.assertEqual(result.rolls[0].value, 4)
        self.assertEqual(result.rolls[1].die_type, "d10")
        self.assertEqual(result.rolls[1].value, 5)
        self.assertEqual(result.rolls[2].die_type, "d10")
        self.assertEqual(result.rolls[2].value, 6)

    # --- Raw formula ---

    def test_raw_formula_present(self):
        result = self.m.resolve_action(_proposal(base_value=3), manual_dice=[4, 5, 6])
        self.assertIn("d6(4)", result.raw_formula)
        self.assertIn("5", result.raw_formula)
        self.assertIn("6", result.raw_formula)

    # --- Resource updates ---

    def test_miss_gives_negative_momentum(self):
        result = self.m.resolve_action(_proposal(base_value=1), manual_dice=[1, 9, 10])
        self.assertEqual(result.resource_updates.get("momentum"), -1)

    def test_strong_hit_gives_positive_momentum(self):
        result = self.m.resolve_action(_proposal(base_value=3), manual_dice=[6, 1, 2])
        self.assertEqual(result.resource_updates.get("momentum"), 2)

    def test_partial_hit_no_momentum_change(self):
        result = self.m.resolve_action(_proposal(base_value=2), manual_dice=[3, 4, 8])
        self.assertNotIn("momentum", result.resource_updates)

    # --- Random roll (no manual dice) ---

    def test_random_roll_returns_valid_result(self):
        result = self.m.resolve_action(_proposal(base_value=3))
        self.assertIn(result.outcome, list(OutcomeType))
        self.assertGreaterEqual(result.score, 1)
        self.assertLessEqual(result.score, 10)
        self.assertEqual(len(result.rolls), 3)


class TestResolveProgressRoll(unittest.TestCase):
    def setUp(self):
        self.m = IronswornMechanics()

    def test_strong_hit(self):
        # progress 8 vs 3, 5 → beats both
        result = self.m.resolve_progress_roll(8, manual_dice=[3, 5])
        self.assertEqual(result.outcome, OutcomeType.SUCCESS)

    def test_weak_hit(self):
        # progress 5 vs 3, 8 → beats 3, not 8
        result = self.m.resolve_progress_roll(5, manual_dice=[3, 8])
        self.assertEqual(result.outcome, OutcomeType.PARTIAL)

    def test_miss(self):
        # progress 2 vs 5, 7 → beats neither
        result = self.m.resolve_progress_roll(2, manual_dice=[5, 7])
        self.assertEqual(result.outcome, OutcomeType.FAILURE)

    def test_match_trigger(self):
        result = self.m.resolve_progress_roll(8, manual_dice=[3, 3])
        self.assertTrue(result.match_trigger)

    def test_no_match(self):
        result = self.m.resolve_progress_roll(8, manual_dice=[3, 5])
        self.assertFalse(result.match_trigger)

    def test_progress_score_recorded(self):
        result = self.m.resolve_progress_roll(7, manual_dice=[2, 4])
        self.assertEqual(result.score, 7)

    def test_rolls_recorded(self):
        result = self.m.resolve_progress_roll(6, manual_dice=[3, 8])
        self.assertEqual(len(result.rolls), 3)
        self.assertEqual(result.rolls[0].die_type, "progress")
        self.assertEqual(result.rolls[0].value, 6)
        self.assertEqual(result.rolls[1].value, 3)
        self.assertEqual(result.rolls[2].value, 8)

    def test_no_resource_updates(self):
        result = self.m.resolve_progress_roll(8, manual_dice=[3, 5])
        self.assertEqual(result.resource_updates, {})

    def test_tie_is_not_a_beat(self):
        # progress 5 vs 5, 5 → ties both, beats neither → Critical Failure (match)
        result = self.m.resolve_progress_roll(5, manual_dice=[5, 5])
        self.assertEqual(result.outcome, OutcomeType.CRITICAL_FAILURE)

    def test_random_roll_returns_valid_result(self):
        result = self.m.resolve_progress_roll(6)
        self.assertIn(result.outcome, list(OutcomeType))
        self.assertEqual(len(result.rolls), 3)


class TestCalculateOdds(unittest.TestCase):
    def setUp(self):
        self.m = IronswornMechanics()

    def test_probabilities_sum_to_exactly_one(self):
        odds = self.m.calculate_odds(3, 0)
        total = sum(odds.values())
        self.assertAlmostEqual(total, 1.0, places=10)

    def test_all_outcome_types_present(self):
        odds = self.m.calculate_odds(3, 0)
        for ot in OutcomeType:
            self.assertIn(ot.value, odds)

    def test_high_stat_favors_success(self):
        odds = self.m.calculate_odds(5, 2)
        hit_pct = odds["Success"] + odds["Critical Success"]
        miss_pct = odds["Failure"] + odds["Critical Failure"]
        self.assertGreater(hit_pct, miss_pct)

    def test_zero_stat_favors_failure(self):
        odds = self.m.calculate_odds(0, 0)
        hit_pct = odds["Success"] + odds["Critical Success"]
        miss_pct = odds["Failure"] + odds["Critical Failure"]
        self.assertGreater(miss_pct, hit_pct)

    def test_higher_stat_more_success(self):
        odds_low = self.m.calculate_odds(1, 0)
        odds_high = self.m.calculate_odds(4, 0)
        low_hit = odds_low["Success"] + odds_low["Critical Success"]
        high_hit = odds_high["Success"] + odds_high["Critical Success"]
        self.assertGreater(high_hit, low_hit)

    def test_adds_improve_odds(self):
        odds_no_adds = self.m.calculate_odds(2, 0)
        odds_with_adds = self.m.calculate_odds(2, 2)
        no_adds_hit = odds_no_adds["Success"] + odds_no_adds["Critical Success"]
        with_adds_hit = odds_with_adds["Success"] + odds_with_adds["Critical Success"]
        self.assertGreater(with_adds_hit, no_adds_hit)

    def test_deterministic_across_calls(self):
        """Exact enumeration should return identical results every time."""
        odds1 = self.m.calculate_odds(3, 1)
        odds2 = self.m.calculate_odds(3, 1)
        self.assertEqual(odds1, odds2)

    def test_stat_zero_adds_zero_known_values(self):
        """
        stat=0, adds=0: action score = d6 (1-6), each with P=1/6.
        Manually verified exact probabilities for each tier.
        - action_score 1: beats 0/10 → 0 strong, 0 partial per 100 combos → all miss
        - action_score 2: beats d10=1 → strong=0 (only 1 beaten), partial when
          exactly one is 1 → 18 partial, 81 miss+crit, 1 crit_fail (1,1 match)
          Actually let me just verify the total strong hit rate:
        For each action_score s, P(beat c) = (s-1)/10 for s in 1..10.
        P(strong) = ((s-1)/10)^2, P(partial) = 2*(s-1)/10 * (1-(s-1)/10)
        With s = d6+0+0 = {1,2,3,4,5,6} each P=1/6:
        Total P(strong incl crit) = sum_{s=1}^{6} (1/6) * ((s-1)/10)^2
          = (1/6) * (0 + 1 + 4 + 9 + 16 + 25)/100
          = (1/6) * 55/100 = 55/600
        """
        odds = self.m.calculate_odds(0, 0)
        strong = odds["Success"] + odds["Critical Success"]
        self.assertAlmostEqual(strong, 55 / 600, places=10)

    def test_action_score_cap_affects_high_stat(self):
        """
        stat=5, adds=5: action score = min(10, d6+10).
        d6=1..6 → scores 11,12,13,14,15,16 all capped to 10.
        So every combination has action_score=10, same as calculate_progress_odds(10).
        """
        odds_action = self.m.calculate_odds(5, 5)
        odds_progress = self.m.calculate_progress_odds(10)
        for key in odds_action:
            self.assertAlmostEqual(odds_action[key], odds_progress[key], places=10)


class TestCalculateProgressOdds(unittest.TestCase):
    def setUp(self):
        self.m = IronswornMechanics()

    def test_probabilities_sum_to_exactly_one(self):
        odds = self.m.calculate_progress_odds(5)
        total = sum(odds.values())
        self.assertAlmostEqual(total, 1.0, places=10)

    def test_progress_zero_no_successes(self):
        # Progress 0 can't beat any d10 (1-10), so 0 strong/weak hits
        odds = self.m.calculate_progress_odds(0)
        self.assertEqual(odds["Success"], 0.0)
        self.assertEqual(odds["Critical Success"], 0.0)
        self.assertEqual(odds["Partial Success"], 0.0)

    def test_progress_ten_high_success(self):
        # Progress 10 beats d10 values 1-9 (misses 10)
        odds = self.m.calculate_progress_odds(10)
        hit_pct = odds["Success"] + odds["Critical Success"]
        self.assertGreater(hit_pct, 0.7)

    def test_progress_five_known_values(self):
        # Progress 5: beats d10 values 1-4 (4 out of 10)
        # P(beat one die) = 4/10 = 0.4
        # P(beat both) = 0.4 * 0.4 = 0.16 (minus matches for crit)
        # P(beat neither) = 0.6 * 0.6 = 0.36 (minus matches for crit fail)
        # P(beat exactly one) = 2 * 0.4 * 0.6 = 0.48
        odds = self.m.calculate_progress_odds(5)
        # Strong hit (including crit) = 16%
        strong = odds["Success"] + odds["Critical Success"]
        self.assertAlmostEqual(strong, 0.16, places=10)
        # Partial = 48%
        self.assertAlmostEqual(odds["Partial Success"], 0.48, places=10)
        # Miss (including crit) = 36%
        miss = odds["Failure"] + odds["Critical Failure"]
        self.assertAlmostEqual(miss, 0.36, places=10)

    def test_all_outcome_types_present(self):
        odds = self.m.calculate_progress_odds(5)
        for ot in OutcomeType:
            self.assertIn(ot.value, odds)

    def test_higher_progress_more_success(self):
        odds_low = self.m.calculate_progress_odds(3)
        odds_high = self.m.calculate_progress_odds(8)
        low_hit = odds_low["Success"] + odds_low["Critical Success"]
        high_hit = odds_high["Success"] + odds_high["Critical Success"]
        self.assertGreater(high_hit, low_hit)


if __name__ == "__main__":
    unittest.main()
