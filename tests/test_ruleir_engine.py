"""
Tests for ruleir.engine — generic resolution driven by ResolutionProfiles.

The headline test is parity with the old hand-written engine: the IR-driven
odds calculation must reproduce game/mechanics.py's 600-combination enumeration
exactly, for every (stat, adds) pair. That is the Phase 1 proof that the
resolution profile encodes Ironsworn correctly — see
docs/roadmap/02-phase-1-rule-ir.md.
"""

import random
import unittest

from game.mechanics import IronswornMechanics
from ruleir.engine import ResolutionEngine
from ruleir.schema import (
    MatchModifier, ResolutionProfile, RuleIR, Tier,
)


def ironsworn_profile(**overrides) -> ResolutionProfile:
    defaults = dict(
        id="action_roll",
        score="min(10, 1d6 + stat + adds)",
        challenge=["1d10", "1d10"],
        tiers=[
            Tier(id="strong_hit", when="score > c[0] and score > c[1]"),
            Tier(id="weak_hit", when="score > c[0] or score > c[1]"),
            Tier(id="miss", when="True"),
        ],
        modifiers=[MatchModifier(id="match", when="c[0] == c[1]", cue="Add a twist.")],
    )
    defaults.update(overrides)
    return ResolutionProfile(**defaults)


def make_engine(profile=None, seed=0):
    profile = profile or ironsworn_profile()
    ir = RuleIR(id="ironsworn", name="Ironsworn", resolution=[profile])
    return ResolutionEngine(ir, random.Random(seed)), profile


class TestOddsParity(unittest.TestCase):
    """The IR profile must reproduce the legacy exact enumeration."""

    def test_matches_legacy_engine_for_every_stat_and_adds(self):
        engine, profile = make_engine()
        legacy = IronswornMechanics()
        for stat in range(0, 6):
            for adds in range(0, 6):
                with self.subTest(stat=stat, adds=adds):
                    old = legacy.calculate_odds(stat, adds)
                    new = engine.odds(profile, {"stat": stat, "adds": adds})
                    # The legacy engine split matches into Critical tiers; the IR
                    # keeps match as a narrative modifier (D-002), so fold them back.
                    self.assertAlmostEqual(new["strong_hit"], old["Success"] + old["Critical Success"], places=12)
                    self.assertAlmostEqual(new["weak_hit"], old["Partial Success"], places=12)
                    self.assertAlmostEqual(new["miss"], old["Failure"] + old["Critical Failure"], places=12)

    def test_probabilities_sum_to_one(self):
        engine, profile = make_engine()
        for stat in range(0, 6):
            self.assertAlmostEqual(sum(engine.odds(profile, {"stat": stat}).values()), 1.0, places=12)


class TestResolution(unittest.TestCase):
    def test_ties_go_to_the_challenge_dice(self):
        """SRD:155 — the score must exceed, not equal, a challenge die."""
        engine, profile = make_engine()
        r = engine.resolve(profile, {"stat": 0, "adds": 0}, pinned_score=[5], pinned_challenge=[5, 5])
        self.assertEqual(r.tier, "miss")

    def test_score_is_capped_at_ten(self):
        """SRD:136 — anything over 10 is ignored."""
        engine, profile = make_engine()
        r = engine.resolve(profile, {"stat": 5, "adds": 5}, pinned_score=[6], pinned_challenge=[1, 1])
        self.assertEqual(r.score, 10)

    def test_tier_boundaries(self):
        engine, profile = make_engine()
        cases = [([8], [3, 5], "strong_hit"), ([8], [3, 9], "weak_hit"), ([2], [9, 9], "miss")]
        for score_dice, challenge, expected in cases:
            with self.subTest(challenge=challenge):
                r = engine.resolve(profile, {"stat": 0}, pinned_score=score_dice, pinned_challenge=challenge)
                self.assertEqual(r.tier, expected)

    def test_match_is_a_cue_not_an_amplifier(self):
        """D-002 / SRD:157 — a match prompts a twist; it changes no mechanics."""
        engine, profile = make_engine()
        r = engine.resolve(profile, {"stat": 3}, pinned_score=[6], pinned_challenge=[4, 4])
        self.assertTrue(r.matched)
        self.assertEqual(r.tier, "strong_hit")     # not promoted to a critical
        self.assertIn("Add a twist.", r.cues)

    def test_match_cannot_produce_a_weak_hit(self):
        """Equal challenge dice make a weak hit arithmetically impossible."""
        engine, profile = make_engine()
        for face in range(1, 11):
            for score in range(1, 11):
                r = engine.resolve(profile, {"stat": 0}, pinned_score=[score], pinned_challenge=[face, face])
                if r.matched:
                    self.assertNotEqual(r.tier, "weak_hit")

    def test_no_momentum_is_paid_by_tier(self):
        """D-001 — resolution yields a tier only. Momentum is a move's business."""
        engine, profile = make_engine()
        r = engine.resolve(profile, {"stat": 3})
        self.assertFalse(hasattr(r, "resource_updates"))


class TestNegativeMomentum(unittest.TestCase):
    """SRD:222 — momentum below 0 matching the action die cancels it."""

    def setUp(self):
        self.engine, self.profile = make_engine(ironsworn_profile(negative_momentum_cancels_die=True))

    def test_cancels_when_momentum_matches_action_die(self):
        engine = ResolutionEngine(self.engine.ir, random.Random(0))
        found = False
        for seed in range(300):
            e = ResolutionEngine(self.engine.ir, random.Random(seed))
            r = e.resolve(self.profile, {"stat": 3, "adds": 0, "momentum": -4})
            if r.action_die_cancelled:
                found = True
                self.assertEqual(r.score, 3)   # stat only, action die dropped
        self.assertTrue(found, "expected at least one cancellation across 300 seeds")

    def test_odds_account_for_cancellation(self):
        plain, profile_plain = make_engine()
        neutral = plain.odds(profile_plain, {"stat": 3, "momentum": 0})
        negative = self.engine.odds(self.profile, {"stat": 3, "momentum": -3})
        self.assertLess(negative["strong_hit"], neutral["strong_hit"])


class TestMomentumBurn(unittest.TestCase):
    """SRD:201 — burning cancels challenge dice below the momentum value."""

    def setUp(self):
        self.engine, self.profile = make_engine(ironsworn_profile(allow_momentum_burn=True))

    def test_burn_converts_a_miss_to_a_hit(self):
        r = self.engine.resolve(self.profile, {"stat": 1}, pinned_score=[3], pinned_challenge=[5, 8])
        self.assertEqual(r.tier, "miss")
        option = self.engine.burn_option(self.profile, r, momentum=6, reset_to=2, ctx={"stat": 1})
        self.assertTrue(option.available)
        self.assertEqual(option.cancels, [5])
        self.assertEqual(option.would_become, "weak_hit")

    def test_no_burn_offered_without_positive_momentum(self):
        r = self.engine.resolve(self.profile, {"stat": 1}, pinned_score=[3], pinned_challenge=[5, 8])
        self.assertFalse(self.engine.burn_option(self.profile, r, 0, 2, {"stat": 1}).available)

    def test_no_burn_offered_when_it_would_not_help(self):
        r = self.engine.resolve(self.profile, {"stat": 5}, pinned_score=[6], pinned_challenge=[1, 2])
        self.assertEqual(r.tier, "strong_hit")
        self.assertFalse(self.engine.burn_option(self.profile, r, 8, 2, {"stat": 5}).available)

    def test_burn_disabled_on_progress_rolls(self):
        """SRD:288 — momentum is ignored entirely on a progress roll."""
        engine, profile = make_engine(ironsworn_profile(id="progress_roll", score="progress",
                                                        allow_momentum_burn=False))
        r = engine.resolve(profile, {"progress": 4}, pinned_challenge=[1, 2])
        self.assertFalse(engine.burn_option(profile, r, 9, 2, {"progress": 4}).available)


class TestDeterminism(unittest.TestCase):
    def test_same_seed_reproduces_resolution(self):
        def run(seed):
            engine, profile = make_engine(seed=seed)
            return [(r.tier, r.score, tuple(r.challenge))
                    for r in (engine.resolve(profile, {"stat": 2}) for _ in range(100))]
        self.assertEqual(run(5), run(5))
        self.assertNotEqual(run(5), run(6))


class TestGenericity(unittest.TestCase):
    """The engine must not assume Ironsworn's shape."""

    def test_pbta_two_d6_profile(self):
        """A PbtA 2d6 game: three thresholds, no challenge dice, no match."""
        profile = ResolutionProfile(
            id="pbta", score="2d6 + stat", challenge=[],
            tiers=[Tier(id="hit", when="score >= 10"),
                   Tier(id="mixed", when="score >= 7"),
                   Tier(id="miss", when="True")],
        )
        engine, _ = make_engine(profile)
        odds = engine.odds(profile, {"stat": 1})
        self.assertAlmostEqual(sum(odds.values()), 1.0, places=12)
        self.assertEqual(set(odds), {"hit", "mixed", "miss"})

    def test_d20_target_number_profile(self):
        profile = ResolutionProfile(
            id="d20", score="1d20 + stat", challenge=[],
            tiers=[Tier(id="success", when="score >= dc"), Tier(id="failure", when="True")],
        )
        engine, _ = make_engine(profile)
        odds = engine.odds(profile, {"stat": 3, "dc": 15})
        self.assertAlmostEqual(odds["success"], 9 / 20, places=12)


if __name__ == "__main__":
    unittest.main()
