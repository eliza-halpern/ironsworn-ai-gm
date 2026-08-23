"""
Tests for ruleir.runner — executing a move end to end from the IR.

The runner replaces roughly 590 lines of per-move Python in agent/graph.py, so
these cover the behaviour those functions used to hand-code: suffer chains,
progress marking, initiative, fleeting bonuses and momentum burn.
"""

import random
import unittest

from ruleir.effects import PendingChoice
from ruleir.loader import load_characters, load_system
from ruleir.runner import MoveError, MoveRunner


class RunnerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def make(self, character="kara-ironhand", seed=7, chooser=lambda c: [0], **flags):
        sheet = load_characters(self.ir)[character]
        for k, v in flags.items():
            sheet.set_flag(k, v)
        return sheet, MoveRunner(self.ir, sheet, random.Random(seed), chooser=chooser)

    def force(self, runner, tier):
        """Pin the resolution engine to a given tier."""
        original = runner.engine.resolve

        def fixed(profile, ctx, **kw):
            res = original(profile, ctx, **kw)
            res.tier = tier
            return res
        runner.engine.resolve = fixed


class TestBasicResolution(RunnerCase):
    def test_runs_a_move_and_reports_the_tier(self):
        _, runner = self.make()
        result = runner.run("face_danger")
        self.assertEqual(result.move_id, "face_danger")
        self.assertIn(result.tier, ("strong_hit", "weak_hit", "miss"))
        self.assertIsNotNone(result.resolution)

    def test_unknown_move_is_an_error(self):
        _, runner = self.make()
        with self.assertRaises(MoveError):
            runner.run("kick_the_dog")

    def test_caller_can_pick_the_stat(self):
        sheet, runner = self.make()
        result = runner.run("face_danger", {"stat": "shadow"})
        self.assertEqual(result.stat_used, "shadow")

    def test_invalid_stat_choice_is_rejected(self):
        _, runner = self.make()
        with self.assertRaises(MoveError):
            runner.run("gather_information", {"stat": "iron"})

    def test_highest_method_picks_the_better_option(self):
        """SRD:1589 — Endure Harm rolls +health or +iron, whichever is higher."""
        sheet, runner = self.make()          # Kara: iron 3, health 5
        result = runner.run("endure_harm", {"value": 0})
        self.assertEqual(result.stat_used, "health")
        sheet.set_resource("health", 1)
        self.assertEqual(runner.run("endure_harm", {"value": 0}).stat_used, "iron")

    def test_asset_bonus_is_applied(self):
        """Kara's Sword-Master gives +1 to Strike."""
        sheet, runner = self.make(initiative=True)
        sheet.add_track("combat", "Bandit", "dangerous")
        self.assertEqual(runner.run("strike").adds, 1)
        self.assertEqual(runner.run("face_danger").adds, 0)


class TestWeaponDrivenHarm(RunnerCase):
    """D-008 / SRD:396, SRD:1371 — harm comes from the weapon and marks per point."""

    def boxes_after_strike(self, character, tier):
        sheet, runner = self.make(character, initiative=True)
        sheet.add_track("combat", "Bandit", "dangerous")
        self.force(runner, tier)
        runner.run("strike")
        return sheet.get_track("combat").progress_score

    def test_deadly_weapon_strong_hit_marks_six_boxes(self):
        """2 harm + 1 for the strong hit = 3 marks x 2 boxes on a dangerous foe."""
        self.assertEqual(self.boxes_after_strike("kara-ironhand", "strong_hit"), 6)

    def test_deadly_weapon_weak_hit_marks_four(self):
        self.assertEqual(self.boxes_after_strike("kara-ironhand", "weak_hit"), 4)

    def test_unarmed_marks_less(self):
        self.assertEqual(self.boxes_after_strike("brann-oakes", "strong_hit"), 4)
        self.assertEqual(self.boxes_after_strike("brann-oakes", "weak_hit"), 2)

    def test_simple_weapon_matches_unarmed(self):
        """SRD:396 — a simple or improvised weapon inflicts 1 harm, as unarmed does."""
        self.assertEqual(self.boxes_after_strike("sena-vell", "weak_hit"), 2)


class TestInitiative(RunnerCase):
    """D-005 / SRD:1365 — never tracked before."""

    def tier_run(self, move_id, tier, **flags):
        sheet, runner = self.make(**flags)
        sheet.add_track("combat", "Bandit", "dangerous")
        self.force(runner, tier)
        runner.run(move_id)
        return sheet.flags["initiative"]

    def test_strike_retains_initiative_on_a_strong_hit(self):
        self.assertTrue(self.tier_run("strike", "strong_hit", initiative=True))

    def test_strike_loses_initiative_on_a_weak_hit(self):
        self.assertFalse(self.tier_run("strike", "weak_hit", initiative=True))

    def test_clash_takes_initiative_back_on_a_strong_hit(self):
        self.assertTrue(self.tier_run("clash", "strong_hit", initiative=False))

    def test_enter_the_fray_grants_initiative_on_a_strong_hit(self):
        self.assertTrue(self.tier_run("enter_the_fray", "strong_hit", initiative=False))

    def test_a_miss_hands_initiative_to_the_foe(self):
        self.assertFalse(self.tier_run("strike", "miss", initiative=True))


class TestChaining(RunnerCase):
    """invoke_move replaces process_suffer_chain and the pending_moves queue."""

    def test_a_miss_chains_into_pay_the_price(self):
        sheet, runner = self.make(chooser=lambda c: [2])   # choose "roll the table"
        self.force(runner, "miss")
        result = runner.run("face_danger")
        self.assertTrue(any(c.move_id == "pay_the_price" for c in result.chained))

    def test_chained_logs_are_flattened_in_order(self):
        _, runner = self.make(chooser=lambda c: [2])
        self.force(runner, "miss")
        result = runner.run("face_danger")
        self.assertGreater(len(result.flatten()), len(result.logs))

    def test_face_danger_weak_hit_cost_can_chain_to_endure_harm(self):
        """SRD:921 — the second option is Endure Harm."""
        sheet, runner = self.make(chooser=lambda c: [1])
        self.force(runner, "weak_hit")
        result = runner.run("face_danger")
        self.assertTrue(any(c.move_id == "endure_harm" for c in result.chained))

    def test_chain_depth_is_bounded(self):
        _, runner = self.make(chooser=lambda c: [0])
        runner.MAX_DEPTH = 2
        with self.assertRaises(MoveError):
            runner.run("face_death", depth=3)


class TestGrants(RunnerCase):
    """Fleeting bonuses — Secure an Advantage and Turn the Tide."""

    def test_secure_an_advantage_grants_plus_one_to_the_next_move(self):
        """SRD:955 — 'Take control: make another move now; when you do, add +1.'"""
        sheet, runner = self.make(chooser=lambda c: [0])   # take control
        self.force(runner, "strong_hit")
        runner.run("secure_an_advantage")
        self.assertEqual(len(sheet.grants), 1)
        self.assertEqual(runner.run("face_danger").adds, 1)

    def test_a_grant_is_spent_once(self):
        sheet, runner = self.make(chooser=lambda c: [0])
        self.force(runner, "strong_hit")
        runner.run("secure_an_advantage")
        runner.run("face_danger")
        self.assertEqual(runner.run("face_danger").adds, 0)

    def test_prepare_to_act_gives_momentum_instead(self):
        sheet, runner = self.make(chooser=lambda c: [1])   # prepare to act
        before = sheet.get("momentum")
        self.force(runner, "strong_hit")
        runner.run("secure_an_advantage")
        self.assertEqual(sheet.get("momentum"), before + 2)
        self.assertEqual(sheet.grants, [])

    def test_turn_the_tide_pays_momentum_when_the_next_move_hits(self):
        """SRD:1416 — 'add +1 and take +1 momentum on a hit.'"""
        sheet, runner = self.make()
        sheet.add_track("combat", "Bandit", "dangerous")
        runner.run("turn_the_tide")
        self.assertTrue(sheet.flags["initiative"])
        before = sheet.get("momentum")
        self.force(runner, "strong_hit")
        result = runner.run("strike")
        self.assertEqual(result.adds, 2)                    # +1 grant, +1 Sword-Master
        self.assertGreater(sheet.get("momentum"), before)

    def test_turn_the_tide_pays_the_price_when_the_next_move_misses(self):
        """SRD:1418 — 'if you fail to score a hit on that move ... Pay the Price.'"""
        sheet, runner = self.make(chooser=lambda c: [0])
        sheet.add_track("combat", "Bandit", "dangerous")
        runner.run("turn_the_tide")
        self.force(runner, "miss")
        result = runner.run("strike")
        self.assertTrue(any(c.move_id == "pay_the_price" for c in result.chained))


class TestMomentumBurn(RunnerCase):
    """SRD:201 — offered, never applied silently."""

    def test_burn_is_offered_and_can_change_the_tier(self):
        sheet, runner = self.make()
        sheet.set_resource("momentum", 9)
        runner.on_burn = lambda option: True
        seen = []
        for _ in range(60):
            result = runner.run("face_danger")
            if result.burn and result.burn.available:
                seen.append(result)
        self.assertTrue(seen, "expected at least one burnable roll at +9 momentum")
        self.assertTrue(any(r.tier != r.resolution.tier for r in seen))

    def test_declining_the_burn_leaves_the_result_alone(self):
        sheet, runner = self.make()
        sheet.set_resource("momentum", 9)
        runner.on_burn = lambda option: False
        for _ in range(40):
            result = runner.run("face_danger")
            self.assertEqual(result.tier, result.resolution.tier)

    def test_burning_resets_momentum(self):
        """
        SRD:213 — burning resets momentum to the reset value.

        The move's own outcome then applies on top, so the final value is not
        necessarily the reset value: Face Danger's strong hit adds +1 after the
        reset. The reset itself is asserted from the log.
        """
        sheet, runner = self.make()
        runner.on_burn = lambda option: True
        for _ in range(80):
            sheet.set_resource("momentum", 9)
            result = runner.run("face_danger")
            if result.burn and result.burn.available and result.tier != result.resolution.tier:
                burn_log = next(l for l in result.logs if l.op == "burn_momentum")
                self.assertEqual(burn_log.value, 2)
                self.assertLess(sheet.get("momentum"), 9)
                return
        self.skipTest("no burnable roll in 80 attempts")

    def test_progress_moves_never_offer_a_burn(self):
        """SRD:288 — momentum is ignored on a progress roll."""
        sheet, runner = self.make()
        sheet.set_resource("momentum", 9)
        sheet.add_track("combat", "Bandit", "dangerous")
        runner.on_burn = lambda option: True
        for _ in range(20):
            self.assertIsNone(runner.run("end_the_fight").burn)


class TestProgressMoves(RunnerCase):
    def test_end_the_fight_rolls_the_track(self):
        sheet, runner = self.make()
        track = sheet.add_track("combat", "Bandit", "dangerous")
        track.mark(24)                                       # 6 boxes
        result = runner.run("end_the_fight")
        self.assertEqual(result.resolution.score, 6)

    def test_strong_hit_clears_the_track(self):
        sheet, runner = self.make()
        sheet.add_track("combat", "Bandit", "dangerous").mark(40)
        self.force(runner, "strong_hit")
        runner.run("end_the_fight")
        self.assertIsNone(sheet.get_track("combat"))


class TestDeterminism(RunnerCase):
    def test_same_seed_reproduces_the_session(self):
        """
        The equivalence harness replays transcripts through two engines, so a
        seed must fully determine the run.

        Compared as the sequence of rolls and tiers rather than the final sheet:
        two different sessions can land on the same end state by coincidence, so
        final state alone is a weak signal.
        """
        def play(seed):
            sheet = load_characters(self.ir)["kara-ironhand"]
            runner = MoveRunner(self.ir, sheet, random.Random(seed), chooser=lambda c: [0])
            sheet.add_track("combat", "Bandit", "dangerous")
            sheet.set_flag("initiative", True)      # Strike requires it (SRD:1365)
            trace = []
            for move in ("face_danger", "secure_an_advantage", "gather_information",
                         "endure_harm"):
                r = runner.run(move, {"value": 1} if move == "endure_harm" else None)
                trace.append((r.move_id, r.tier, r.resolution.score if r.resolution else None,
                              tuple(r.resolution.challenge) if r.resolution else ()))
            return trace, sheet.to_dict()

        self.assertEqual(play(11), play(11))
        self.assertNotEqual(play(11)[0], play(12)[0])


if __name__ == "__main__":
    unittest.main()


class TestPreconditions(RunnerCase):
    """
    SRD:1365, SRD:1387 — Strike requires initiative, Clash requires the foe to
    have it. Tracking initiative without enforcing it would leave it decorative,
    which is what the old engine effectively did.
    """

    def attempt(self, move_id, **setup):
        from ruleir.runner import MoveNotAvailable
        sheet = load_characters(self.ir)["kara-ironhand"]
        if setup.pop("combat_track", True):
            sheet.add_track("combat", "Wolf", "dangerous")
        for condition in setup.pop("conditions", []):
            sheet.add_condition(condition)
        for k, v in setup.items():
            sheet.set_flag(k, v)
        runner = MoveRunner(self.ir, sheet, random.Random(3), chooser=lambda c: [0])
        try:
            runner.run(move_id)
            return None
        except MoveNotAvailable as exc:
            return exc.reason

    def test_strike_requires_initiative(self):
        self.assertIsNotNone(self.attempt("strike", initiative=False))
        self.assertIsNone(self.attempt("strike", initiative=True))

    def test_clash_requires_the_foe_to_have_initiative(self):
        self.assertIsNone(self.attempt("clash", initiative=False))
        self.assertIsNotNone(self.attempt("clash", initiative=True))

    def test_strike_and_clash_are_mutually_exclusive(self):
        """The distinction the old engine could not make."""
        for initiative in (True, False):
            blocked = [m for m in ("strike", "clash")
                       if self.attempt(m, initiative=initiative)]
            self.assertEqual(len(blocked), 1, f"exactly one should be legal at {initiative}")

    def test_end_the_fight_requires_a_foe(self):
        self.assertIsNotNone(self.attempt("end_the_fight", combat_track=False))
        self.assertIsNone(self.attempt("end_the_fight", combat_track=True))

    def test_resupply_is_blocked_while_unprepared(self):
        """SRD:1019 — 'If you have the unprepared condition marked, you can't resupply.'"""
        self.assertIsNotNone(self.attempt("resupply", conditions=["unprepared"]))
        self.assertIsNone(self.attempt("resupply"))

    def test_progress_moves_require_their_track(self):
        self.assertIsNotNone(self.attempt("fulfill_your_vow", combat_track=False))
        self.assertIsNotNone(self.attempt("reach_your_destination", combat_track=False))

    def test_blocked_move_reports_a_playable_reason(self):
        reason = self.attempt("strike", initiative=False)
        self.assertIn("Clash", reason)
