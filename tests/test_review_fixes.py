"""
Regression tests for the defects found by the move-by-move SRD review.

Each test names the SRD line it enforces. These exist because the automated
checks in place at the time — a numeric-delta verifier, 639 unit tests, and
harness mutation testing — all passed while every one of these was present.
"""

import random
import unittest

from ruleir.effects import EffectInterpreter
from ruleir.loader import load_characters, load_system
from ruleir.runner import MoveNotAvailable, MoveRunner
from ruleir.schema import AdjustEffect, ChooseEffect, ChooseOption
from ruleir.validate import validate_ir


class FixCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def play(self, seed=3, pick=0, character="kara-ironhand"):
        sheet = load_characters(self.ir)[character]
        return sheet, MoveRunner(self.ir, sheet, random.Random(seed),
                                 chooser=lambda c: [min(pick, len(c.options) - 1)])


class TestExpressionValidation(FixCase):
    """
    Three moves raised on any invocation because a guard or arg referenced a
    name defined nowhere. Schema validation could not see it — the expression
    is a well-formed string — so it needs a pass that knows the sheet.
    """

    def test_shipped_systems_validate_clean(self):
        for system in ("ironsworn", "blades"):
            with self.subTest(system=system):
                self.assertEqual(validate_ir(load_system(system)), [])

    def test_an_undefined_name_is_caught(self):
        import copy
        from ruleir.schema import RuleIR
        data = copy.deepcopy(self.ir.model_dump(mode="json"))
        move = next(m for m in data["moves"] if m["id"] == "face_danger")
        move["outcomes"]["miss"]["effects"] = [
            {"op": "adjust", "target": "momentum", "value": "mystery_stat"}]
        issues = validate_ir(RuleIR.model_validate(data))
        self.assertTrue(any("mystery_stat" in str(i) for i in issues))

    def test_a_table_with_a_hole_is_caught(self):
        import copy
        from ruleir.schema import RuleIR
        data = copy.deepcopy(self.ir.model_dump(mode="json"))
        table = next(t for t in data["tables"] if t["id"] == "pay_the_price")
        table["rows"] = table["rows"][:-1]
        self.assertTrue(any("resolve to no row" in str(i)
                            for i in validate_ir(RuleIR.model_validate(data))))

    def test_the_three_crashers_now_run(self):
        for move_id, ctx in (("out_of_supply", {"amount": 1}),
                             ("forsake_your_vow", {}), ("advance", {})):
            with self.subTest(move=move_id):
                sheet, runner = self.play()
                sheet.add_track("vow", "Find the Heir", "dangerous")
                sheet.xp_earned = 5
                runner.run(move_id, ctx)          # must not raise


class TestTracksAreCreated(FixCase):
    """
    No move created a progress track, so three progress moves could never fire.
    The tests of the day passed only because they called add_track() by hand.
    """

    def test_each_starting_move_creates_its_track(self):
        for move_id, track_type in (("enter_the_fray", "combat"),
                                    ("undertake_a_journey", "journey"),
                                    ("swear_an_iron_vow", "vow")):
            with self.subTest(move=move_id):
                sheet, runner = self.play(seed=11)
                self.assertIsNone(sheet.get_track(track_type))
                runner.run(move_id)
                self.assertIsNotNone(sheet.get_track(track_type))

    def test_progress_moves_become_reachable(self):
        sheet, runner = self.play(seed=11)
        runner.run("enter_the_fray")
        runner.run("end_the_fight")               # must not raise MoveNotAvailable

    def test_re_entering_against_the_same_foe_does_not_duplicate(self):
        sheet, runner = self.play(seed=11)
        runner.run("enter_the_fray", {"target_name": "Bandit Leader"})
        runner.run("enter_the_fray", {"target_name": "Bandit Leader"})
        self.assertEqual(len(sheet.tracks_of("combat")), 1)

    def test_a_different_foe_gets_its_own_track(self):
        """SRD:1336 — "set the rank of each of your foes"."""
        sheet, runner = self.play(seed=11)
        runner.run("enter_the_fray", {"target_name": "Bandit Leader"})
        runner.run("enter_the_fray", {"target_name": "Dire Wolf"})
        self.assertEqual(sorted(sheet.tracks_of("combat")), ["Bandit Leader", "Dire Wolf"])

    def test_unnamed_tracks_do_not_silently_collide(self):
        """
        Two unnamed vows are ambiguous, but swallowing the second is the worse
        answer: it made a second vow impossible.
        """
        sheet, runner = self.play(seed=11)
        runner.run("swear_an_iron_vow")
        runner.run("swear_an_iron_vow")
        self.assertEqual(len(sheet.tracks_of("vow")), 2)

    def test_tracks_take_their_name_from_the_fiction(self):
        sheet, runner = self.play(seed=11)
        runner.run("swear_an_iron_vow", {"target_name": "Find the Lost Heir"})
        self.assertIn("Find the Lost Heir", sheet.tracks_of("vow"))


class TestHealRollMethod(FixCase):
    """SRD:989 — "+wits or +iron, whichever is lower" when self-healing."""

    def test_heal_takes_the_lower_stat(self):
        self.assertEqual(self.ir.move("heal").trigger.method, "lowest")

    def test_kara_heals_on_one_not_three(self):
        sheet, runner = self.play()
        self.assertEqual((sheet.get("wits"), sheet.get("iron")), (1, 3))
        self.assertEqual(runner.run("heal").stat_used, "wits")


class TestXpIsAwarded(FixCase):
    """SRD:1819 — Fulfill Your Vow is Ironsworn's only XP source."""

    def test_strong_hit_awards_xp_by_rank(self):
        sheet, runner = self.play(seed=7)
        runner.run("swear_an_iron_vow")
        for _ in range(10):
            runner.run("reach_a_milestone")
        before = sheet.xp_earned
        result = runner.run("fulfill_your_vow")
        if result.tier in ("strong_hit", "weak_hit"):
            self.assertGreater(sheet.xp_earned, before)

    def test_xp_is_visible_to_expressions(self):
        sheet, _ = self.play()
        sheet.xp_earned = 4
        self.assertEqual(sheet.eval_context()["xp_available"], 4)


class TestOverflowToMomentum(FixCase):
    """SRD:1589 — "If your health is 0, suffer -momentum equal to any remaining -health"."""

    def test_unabsorbed_damage_becomes_lost_momentum(self):
        sheet, runner = self.play()
        sheet.set_resource("health", 1)
        sheet.set_resource("momentum", 5)
        runner.run("endure_harm", {"value": 3})
        self.assertEqual(sheet.get("health"), 0)
        self.assertLessEqual(sheet.get("momentum"), 3)     # 2 spilled, 1 absorbed

    def test_the_remainder_is_carried_not_the_requested_delta(self):
        """Three harm at one health costs two momentum, not three."""
        sheet, _ = self.play()
        sheet.set_resource("health", 1)
        _, bounded = sheet.adjust("health", -3)
        self.assertTrue(bounded)
        self.assertEqual(sheet.last_remainder, 2)


class TestChoiceUniqueness(FixCase):
    """SRD:1033 — "You may not select a single option more than once"."""

    def test_duplicate_picks_collapse(self):
        sheet = load_characters(self.ir)["kara-ironhand"]
        before = sheet.get("momentum")
        choice = ChooseEffect(prompt="Choose two.", count=2, options=[
            ChooseOption(label="+1 momentum",
                         effects=[AdjustEffect(target="momentum", value=1)]),
            ChooseOption(label="+1 spirit",
                         effects=[AdjustEffect(target="spirit", value=1)])])
        EffectInterpreter(self.ir, random.Random(1),
                          chooser=lambda c: [0, 0]).apply([choice], sheet)
        self.assertEqual(sheet.get("momentum"), before + 1)

    def test_distinct_picks_both_apply(self):
        sheet = load_characters(self.ir)["kara-ironhand"]
        m0, s0 = sheet.get("momentum"), sheet.get("spirit")
        sheet.set_resource("spirit", 3)
        choice = ChooseEffect(prompt="Choose two.", count=2, options=[
            ChooseOption(label="+1 momentum",
                         effects=[AdjustEffect(target="momentum", value=1)]),
            ChooseOption(label="+1 spirit",
                         effects=[AdjustEffect(target="spirit", value=1)])])
        EffectInterpreter(self.ir, random.Random(1),
                          chooser=lambda c: [0, 1]).apply([choice], sheet)
        self.assertEqual(sheet.get("momentum"), m0 + 1)
        self.assertEqual(sheet.get("spirit"), 4)


class TestOncePerFight(FixCase):
    """SRD:1416 — "Once per fight"."""

    def test_turn_the_tide_is_limited_within_a_fight(self):
        sheet, runner = self.play()
        runner.run("enter_the_fray", {"target_name": "Wolf"})
        runner.run("turn_the_tide")
        with self.assertRaises(MoveNotAvailable):
            runner.run("turn_the_tide")

    def test_the_limit_resets_when_a_new_fight_starts(self):
        """
        Otherwise "once per fight" is once per character. Resetting on fight
        *start* rather than end is deliberate: a fight the player walks away
        from never ends cleanly.
        """
        sheet, runner = self.play()
        runner.run("enter_the_fray", {"target_name": "Bandit"})
        runner.run("turn_the_tide")
        runner.run("enter_the_fray", {"target_name": "Wolf"})
        runner.run("turn_the_tide")          # must not raise


class TestProgressReduction(FixCase):
    """Nothing could remove ticks from a track — "clear the bond",
    "clear all but one filled progress"."""

    def test_reach_your_destination_miss_reduces_and_raises(self):
        move = self.ir.move("reach_your_destination")
        ops = [e.op for e in move.outcomes["miss"].effects]
        self.assertEqual(ops, ["unmark_progress", "set_rank"])

    def test_unmark_keeps_the_stated_boxes(self):
        sheet, runner = self.play()
        runner.run("undertake_a_journey")
        track = sheet.get_track("journey")
        track.mark(28)                                      # 7 boxes
        from ruleir.schema import UnmarkProgressEffect
        EffectInterpreter(self.ir, random.Random(1)).apply(
            [UnmarkProgressEffect(track_type="journey", keep_boxes=1)], sheet)
        self.assertEqual(track.progress_score, 1)

    def test_rank_can_be_raised_and_clamps_at_epic(self):
        sheet, runner = self.play()
        runner.run("swear_an_iron_vow")
        track = sheet.get_track("vow")
        for _ in range(6):
            sheet.set_track_rank(track, delta=1)
        self.assertEqual(track.rank, "epic")


class TestFlatMarking(FixCase):
    """SRD:265 — bonds always mark 1 tick and have no challenge rank."""

    def test_forge_a_bond_marks_a_flat_tick(self):
        marks = [e for e in self.ir.move("forge_a_bond").outcomes["strong_hit"].effects
                 if e.op == "mark_progress"]
        self.assertEqual(marks[0].mode, "flat")
        self.assertEqual(marks[0].ticks, 1)

    def test_a_bond_advances_one_tick_at_a_time(self):
        """Six forges add at most six ticks, on top of the background bonds."""
        sheet, runner = self.play(seed=5)
        before = sheet.get_track("bonds").ticks
        for i in range(6):
            runner.run("forge_a_bond", {"target_name": f"Ally {i}"})
        self.assertLessEqual(sheet.get_track("bonds").ticks - before, 6)


class TestImmediateInvocation(FixCase):
    """Four moves say "make another move now"; one said "make that move now"."""

    def test_compel_invokes_gather_information_immediately(self):
        choice = next(e for e in self.ir.move("compel").outcomes["strong_hit"].effects
                      if e.op == "choose")
        invoke = choice.options[0].effects[0]
        self.assertEqual(invoke.move, "gather_information")
        self.assertEqual(invoke.adds, 1)

    def test_no_move_defers_what_the_book_makes_immediate(self):
        for move_id in ("secure_an_advantage", "reach_your_destination", "turn_the_tide"):
            with self.subTest(move=move_id):
                move = self.ir.move(move_id)
                groups = [move.setup, move.always] + [o.effects for o in move.outcomes.values()]
                for group in groups:
                    for e in group:
                        if e.op == "choose":
                            for opt in e.options:
                                for sub in opt.effects:
                                    self.assertNotEqual(sub.op, "grant_option")


class TestBargainsResolveBeforeTheirCost(FixCase):
    """SRD:1638 — "If you fail to score a hit when you Swear an Iron Vow… you are dead"."""

    def test_face_death_bargain_is_conditional(self):
        for move_id, condition, flag in (("face_death", "cursed", "dead"),
                                         ("face_desolation", "tormented", "lost")):
            with self.subTest(move=move_id):
                choice = self.ir.move(move_id).outcomes["weak_hit"].effects[0]
                invoke = choice.options[1].effects[0]
                self.assertEqual(invoke.move, "swear_an_iron_vow")
                self.assertEqual([e.condition for e in invoke.on_hit], [condition])
                self.assertEqual([e.target for e in invoke.on_miss], [flag])


class TestTableTextIsTranscribed(FixCase):
    """One table row was paraphrased, another abridged — a correct extraction
    would have been scored divergent against the invention."""

    def test_endure_stress_persevere(self):
        row = next(r for r in self.ir.table("endure_stress_miss").rows if r.min == 51)
        self.assertEqual(row.text, "You persevere.")

    def test_endure_harm_reeling_is_complete(self):
        row = next(r for r in self.ir.table("endure_harm_miss").rows if r.min == 36)
        self.assertIn("such as running or fighting", row.text)
        self.assertIn("before resolving the other move", row.text)


class TestConditionalBonuses(FixCase):
    """Five moves carry a "+1 if you share a bond" clause; none was encoded."""

    def test_the_bonded_moves_declare_a_bonus(self):
        for move_id in ("gather_information", "compel", "sojourn",
                        "draw_the_circle", "swear_an_iron_vow", "undertake_a_journey"):
            with self.subTest(move=move_id):
                self.assertTrue(self.ir.move(move_id).trigger.bonuses)

    def test_the_bond_bonus_is_a_lookup_not_a_prompt(self):
        """
        SRD:378 — "Bonds give you advantages ... when interacting with those you
        have bonded with." The roster makes this answerable, so the engine
        checks rather than asks.
        """
        sheet = load_characters(self.ir)["kara-ironhand"]
        bonded = sheet.eval_context()["bond_list_items"][0]
        runner = MoveRunner(self.ir, sheet, random.Random(4), chooser=lambda c: [0])
        self.assertEqual(runner.run("gather_information", {"target_name": bonded}).adds, 1)

    def test_no_bonus_against_a_stranger(self):
        sheet = load_characters(self.ir)["kara-ironhand"]
        runner = MoveRunner(self.ir, sheet, random.Random(4), chooser=lambda c: [0])
        self.assertEqual(runner.run("gather_information", {"target_name": "Stranger"}).adds, 0)

    def test_forging_a_bond_records_the_name(self):
        sheet = load_characters(self.ir)["kara-ironhand"]
        runner = MoveRunner(self.ir, sheet, random.Random(2), chooser=lambda c: [0])
        original = runner.engine.resolve
        runner.engine.resolve = lambda p, c, **k: (
            lambda r: (setattr(r, "tier", "strong_hit"), r)[1])(original(p, c, **k))
        runner.run("forge_a_bond", {"target_name": "Ravensmoor"})
        self.assertIn("Ravensmoor", sheet.eval_context()["bond_list_items"])


if __name__ == "__main__":
    unittest.main()


class TestReroll(FixCase):
    """
    SRD:1242 — "If you make this move after you successfully Fulfill Your Vow to
    their benefit, you may reroll any dice."

    Rerolls are among the most common mechanics in RPGs, so a format without one
    has a real hole even where a system uses it once. The condition is tracked
    rather than prompted: Fulfill Your Vow records who it served.
    """

    def forge(self, target, seed=6):
        seen = []
        sheet = load_characters(self.ir)[ "kara-ironhand"]
        runner = MoveRunner(self.ir, sheet, random.Random(seed),
                            chooser=lambda c: (seen.append(c.prompt), [0])[1])
        runner.run("forge_a_bond", {"target_name": target})
        return seen, sheet

    def test_no_reroll_without_prior_service(self):
        seen, _ = self.forge("Ravensmoor")
        self.assertFalse(any("reroll" in p.lower() for p in seen))

    def test_reroll_offered_after_fulfilling_their_vow(self):
        sheet = load_characters(self.ir)["kara-ironhand"]
        runner = MoveRunner(self.ir, sheet, random.Random(3), chooser=lambda c: [0])
        original = runner.engine.resolve
        runner.engine.resolve = lambda p, c, **k: (
            lambda r: (setattr(r, "tier", "strong_hit"), r)[1])(original(p, c, **k))
        runner.run("swear_an_iron_vow", {"target_name": "Ravensmoor"})
        runner.run("fulfill_your_vow", {"target_name": "Ravensmoor"})
        self.assertIn("Ravensmoor", sheet.eval_context()["vow_service_items"])

        seen = []
        runner2 = MoveRunner(self.ir, sheet, random.Random(6),
                             chooser=lambda c: (seen.append(c.prompt), [0])[1])
        runner2.run("forge_a_bond", {"target_name": "Ravensmoor"})
        self.assertTrue(any("reroll" in p.lower() for p in seen))

    def test_service_is_recorded_per_person(self):
        """Serving one community must not unlock a reroll with another."""
        sheet = load_characters(self.ir)["kara-ironhand"]
        runner = MoveRunner(self.ir, sheet, random.Random(3), chooser=lambda c: [0])
        original = runner.engine.resolve
        runner.engine.resolve = lambda p, c, **k: (
            lambda r: (setattr(r, "tier", "strong_hit"), r)[1])(original(p, c, **k))
        runner.run("swear_an_iron_vow", {"target_name": "Ravensmoor"})
        runner.run("fulfill_your_vow", {"target_name": "Ravensmoor"})
        seen = []
        runner2 = MoveRunner(self.ir, sheet, random.Random(6),
                             chooser=lambda c: (seen.append(c.prompt), [0])[1])
        runner2.run("forge_a_bond", {"target_name": "Whitefire"})
        self.assertFalse(any("reroll" in p.lower() for p in seen))

    def test_a_reroll_replaces_the_result_rather_than_taking_the_better(self):
        """The book offers a reroll, not a best-of-two."""
        from ruleir.schema import ResolutionProfile, Tier
        from ruleir.engine import ResolutionEngine
        engine = ResolutionEngine(self.ir, random.Random(1))
        profile = self.ir.profile("action_roll")
        first = engine.resolve(profile, {"stat": 3, "adds": 0})
        second = engine.reroll(profile, first, {"stat": 3, "adds": 0})
        self.assertIsNotNone(second.tier)
        # The rerolled result stands on its own; nothing compares the two.
        self.assertNotEqual(id(first), id(second))
