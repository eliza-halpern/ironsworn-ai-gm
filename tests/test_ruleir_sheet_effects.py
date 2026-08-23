"""
Tests for ruleir.sheet and ruleir.effects.

These cover the audit corrections that live in the state and effect layers:
D-004 (table text matches its effect), D-005 (initiative is real state),
D-006 (momentum reset is a 2/1/0 step function), D-008 (progress is marked once
per point of harm) and D-010 (choices are offered, not auto-resolved).
"""

import random
import unittest

from ruleir.effects import EffectError, EffectInterpreter, PendingChoice
from ruleir.schema import (
    AddConditionEffect, AdjustEffect, ChooseEffect, ChooseOption, ClearProgressEffect,
    ConditionDef, GrantOptionEffect, InvokeMoveEffect, MarkProgressEffect, RankDef,
    ResourceDef, RollTableEffect, RuleIR, SetEffect, SheetSchema, StatDef, Table,
    TableRow, TrackConfig,
)
from ruleir.sheet import Sheet, SheetError


def ironsworn_sheet_schema() -> SheetSchema:
    return SheetSchema(
        stats=[StatDef(id=s, name=s.title()) for s in ("edge", "heart", "iron", "shadow", "wits")],
        resources=[
            ResourceDef(id="health", max=5, default=5),
            ResourceDef(id="spirit", max=5, default=5),
            ResourceDef(id="supply", max=5, default=5),
            ResourceDef(
                id="momentum", min=-6, max=10, default=2,
                max_expr="10 - count(conditions)",
                reset_expr="2 if count(conditions) == 0 else (1 if count(conditions) == 1 else 0)",
                on_underflow_move="face_a_setback",
            ),
        ],
        conditions=[
            ConditionDef(id="wounded", escalates_to="maimed", on_resource_zero="health"),
            ConditionDef(id="maimed"),
            ConditionDef(id="shaken", escalates_to="corrupted", on_resource_zero="spirit"),
            ConditionDef(id="corrupted"),
            ConditionDef(id="unprepared", on_resource_zero="supply"),
        ],
        tracks=TrackConfig(boxes=10, ticks_per_box=4, ranks=[
            RankDef(id="troublesome", ticks_per_mark=12, xp=1, harm_inflicted=1),
            RankDef(id="dangerous", ticks_per_mark=8, xp=2, harm_inflicted=2),
            RankDef(id="formidable", ticks_per_mark=4, xp=3, harm_inflicted=3),
            RankDef(id="extreme", ticks_per_mark=2, xp=4, harm_inflicted=4),
            RankDef(id="epic", ticks_per_mark=1, xp=5, harm_inflicted=5),
        ]),
        flags={"initiative": False, "weapon": "deadly"},
    )


def make_ir() -> RuleIR:
    return RuleIR(
        id="ironsworn", name="Ironsworn", sheet=ironsworn_sheet_schema(),
        tables=[Table(id="pay_the_price", name="Pay the Price", dice="1d100", rows=[
            TableRow(min=1, max=50, text="It is harmful.",
                     effects=[AdjustEffect(target="health", value=-1)]),
            TableRow(min=51, max=100, text="It is stressful.",
                     effects=[AdjustEffect(target="spirit", value=-1)]),
        ])],
    )


class TestSheetBounds(unittest.TestCase):
    def setUp(self):
        self.schema = ironsworn_sheet_schema()
        self.sheet = Sheet(self.schema, "Kara")

    def test_defaults_come_from_schema(self):
        self.assertEqual(self.sheet.get("health"), 5)
        self.assertEqual(self.sheet.get("momentum"), 2)
        self.assertEqual(self.sheet.get("edge"), 1)

    def test_resources_clamp_to_schema_bounds(self):
        self.assertEqual(self.sheet.set_resource("health", 99), 5)
        self.assertEqual(self.sheet.set_resource("health", -99), 0)
        self.assertEqual(self.sheet.set_resource("momentum", -99), -6)

    def test_unknown_resource_rejected(self):
        with self.assertRaises(SheetError):
            self.sheet.set_resource("mana", 3)

    def test_unknown_condition_rejected(self):
        with self.assertRaises(SheetError):
            self.sheet.add_condition("hangry")


class TestMomentumRules(unittest.TestCase):
    """SRD:213 and SRD:232 — max is linear, reset is a step function."""

    def setUp(self):
        self.sheet = Sheet(ironsworn_sheet_schema(), "Kara")

    def test_max_momentum_is_linear_in_debilities(self):
        self.assertEqual(self.sheet.resource_max("momentum"), 10)
        self.sheet.add_condition("wounded")
        self.assertEqual(self.sheet.resource_max("momentum"), 9)
        self.sheet.add_condition("shaken")
        self.assertEqual(self.sheet.resource_max("momentum"), 8)

    def test_reset_is_two_one_zero_not_linear(self):
        """D-006 — the distinction the old engine never implemented."""
        self.assertEqual(self.sheet.resource_reset("momentum"), 2)
        self.sheet.add_condition("wounded")
        self.assertEqual(self.sheet.resource_reset("momentum"), 1)
        self.sheet.add_condition("shaken")
        self.assertEqual(self.sheet.resource_reset("momentum"), 0)
        self.sheet.add_condition("unprepared")
        self.assertEqual(self.sheet.resource_reset("momentum"), 0)   # floors at 0

    def test_momentum_reclamped_when_a_debility_lowers_the_max(self):
        self.sheet.set_resource("momentum", 10)
        self.sheet.add_condition("wounded")
        self.assertEqual(self.sheet.get("momentum"), 9)

    def test_underflow_is_reported(self):
        """SRD:226 — a decrease at minimum becomes Face a Setback."""
        self.sheet.set_resource("momentum", -6)
        value, underflowed = self.sheet.adjust("momentum", -1)
        self.assertEqual(value, -6)
        self.assertTrue(underflowed)


class TestConditions(unittest.TestCase):
    def setUp(self):
        self.sheet = Sheet(ironsworn_sheet_schema(), "Kara")

    def test_condition_escalates_on_second_grant(self):
        self.sheet.add_condition("wounded")
        self.sheet.add_condition("wounded")
        self.assertIn("maimed", self.sheet.conditions)

    def test_does_not_regrant_below_an_escalation(self):
        self.sheet.add_condition("wounded")
        self.sheet.add_condition("wounded")
        self.sheet.remove_condition("wounded")
        self.assertFalse(self.sheet.add_condition("wounded"))

    def test_zero_resource_grants_first_tier_only(self):
        self.sheet.set_resource("health", 0)
        self.assertEqual(self.sheet.check_resource_conditions(), ["wounded"])
        self.assertEqual(self.sheet.check_resource_conditions(), [])


class TestInitiativeIsRealState(unittest.TestCase):
    """D-005 / SRD:1365 — the old engine only ever mentioned initiative in prose."""

    def test_initiative_flag_round_trips(self):
        sheet = Sheet(ironsworn_sheet_schema(), "Kara")
        self.assertFalse(sheet.flags["initiative"])
        sheet.set_flag("initiative", True)
        self.assertTrue(Sheet.from_dict(sheet.schema, sheet.to_dict()).flags["initiative"])


class TestProgressTracks(unittest.TestCase):
    def setUp(self):
        self.sheet = Sheet(ironsworn_sheet_schema(), "Kara")

    def test_progress_score_counts_full_boxes_only(self):
        """SRD:278 — a partially filled box does not count."""
        track = self.sheet.add_track("combat", "Bandit", "dangerous")
        track.mark(4 * 6 + 3)
        self.assertEqual(track.progress_score, 6)

    def test_ticks_are_capped_at_the_track_length(self):
        track = self.sheet.add_track("combat", "Bandit", "dangerous")
        track.mark(999)
        self.assertEqual(track.ticks, 40)


class TestSerialisation(unittest.TestCase):
    def test_round_trip_is_lossless(self):
        sheet = Sheet(ironsworn_sheet_schema(), "Kara")
        sheet.add_condition("wounded")
        sheet.set_resource("health", 2)
        sheet.set_flag("initiative", True)
        sheet.add_track("combat", "Bandit", "dangerous").mark(12)
        sheet.add_grant(__import__("ruleir.sheet", fromlist=["Grant"]).Grant(id="advantage", adds=1))
        self.assertEqual(Sheet.from_dict(sheet.schema, sheet.to_dict()).to_dict(), sheet.to_dict())


class TestEffects(unittest.TestCase):
    def setUp(self):
        self.ir = make_ir()
        self.sheet = Sheet(self.ir.sheet, "Kara")
        self.interp = EffectInterpreter(self.ir, random.Random(1), chooser=lambda c: [0])

    def test_adjust_reports_actual_delta_after_clamping(self):
        self.sheet.set_resource("health", 1)
        logs = self.interp.apply([AdjustEffect(target="health", value=-5)], self.sheet)
        self.assertEqual(logs[0].delta, -1)
        self.assertEqual(self.sheet.get("health"), 0)

    def test_adjust_by_expression(self):
        self.interp.apply([AdjustEffect(target="health", value="0 - iron")], self.sheet)
        self.assertEqual(self.sheet.get("health"), 4)

    def test_when_guard_blocks_an_effect(self):
        logs = self.interp.apply(
            [AdjustEffect(target="health", value=-1, when="health < 3")], self.sheet)
        self.assertEqual(logs, [])
        self.assertEqual(self.sheet.get("health"), 5)

    def test_set_flag(self):
        self.interp.apply([SetEffect(target="initiative", value="true")], self.sheet)
        self.assertIs(self.sheet.flags["initiative"], True)

    def test_harm_marks_progress_once_per_point(self):
        """D-008 / SRD:300 — 3 harm on a dangerous foe is 3 marks, not 1."""
        self.sheet.add_track("combat", "Bandit", "dangerous")
        logs = self.interp.apply(
            [MarkProgressEffect(track_type="combat", times=3)], self.sheet)
        self.assertEqual(logs[0].delta, 24)                     # 3 x 8 ticks
        self.assertEqual(self.sheet.get_track("combat").progress_score, 6)

    def test_marking_a_missing_track_is_reported_not_fatal(self):
        logs = self.interp.apply([MarkProgressEffect(track_type="combat")], self.sheet)
        self.assertIn("no active combat track", logs[0].message)

    def test_clear_progress_removes_the_track(self):
        self.sheet.add_track("combat", "Bandit", "dangerous")
        self.interp.apply([ClearProgressEffect(track_type="combat")], self.sheet)
        self.assertIsNone(self.sheet.get_track("combat"))

    def test_table_text_and_effect_come_from_the_same_row(self):
        """D-004 — the old engine narrated one row and applied another."""
        for seed in range(40):
            sheet = Sheet(self.ir.sheet, "Kara")
            interp = EffectInterpreter(self.ir, random.Random(seed))
            logs = interp.apply([RollTableEffect(table="pay_the_price")], sheet)
            roll_log = logs[0]
            if "harmful" in roll_log.message:
                self.assertLessEqual(roll_log.value, 50)
                self.assertEqual(sheet.get("health"), 4)
            else:
                self.assertGreater(roll_log.value, 50)
                self.assertEqual(sheet.get("spirit"), 4)

    def test_unknown_table_is_an_error(self):
        with self.assertRaises(EffectError):
            self.interp.apply([RollTableEffect(table="nope")], self.sheet)

    def test_grant_option_is_consumed_by_the_named_move(self):
        self.interp.apply(
            [GrantOptionEffect(id="advantage", adds=1, applies_to=["strike"])], self.sheet)
        self.assertEqual(self.sheet.consume_grants("clash"), 0)
        self.assertEqual(self.sheet.consume_grants("strike"), 1)
        self.assertEqual(self.sheet.consume_grants("strike"), 0)   # expired


class TestChoose(unittest.TestCase):
    """D-010 — the book's 'choose one' outcomes stay player decisions."""

    def setUp(self):
        self.ir = make_ir()
        self.sheet = Sheet(self.ir.sheet, "Kara")
        self.choice = ChooseEffect(prompt="Choose your cost", options=[
            ChooseOption(label="-1 momentum", effects=[AdjustEffect(target="momentum", value=-1)]),
            ChooseOption(label="-1 health", effects=[AdjustEffect(target="health", value=-1)]),
            ChooseOption(label="-1 supply", effects=[AdjustEffect(target="supply", value=-1)]),
        ])

    def test_chooser_selection_is_applied(self):
        interp = EffectInterpreter(self.ir, random.Random(1), chooser=lambda c: [1])
        interp.apply([self.choice], self.sheet)
        self.assertEqual(self.sheet.get("health"), 4)
        self.assertEqual(self.sheet.get("momentum"), 2)   # untouched

    def test_chooser_receives_the_prompt_and_options(self):
        seen = {}

        def chooser(choice: PendingChoice):
            seen["prompt"], seen["options"] = choice.prompt, choice.options
            return [0]

        EffectInterpreter(self.ir, random.Random(1), chooser=chooser).apply([self.choice], self.sheet)
        self.assertEqual(seen["prompt"], "Choose your cost")
        self.assertEqual(len(seen["options"]), 3)

    def test_unavailable_options_are_filtered_out(self):
        gated = ChooseEffect(prompt="Choose", options=[
            ChooseOption(label="-1 supply", when="supply > 0",
                         effects=[AdjustEffect(target="supply", value=-1)]),
            ChooseOption(label="-1 health", effects=[AdjustEffect(target="health", value=-1)]),
        ])
        self.sheet.set_resource("supply", 0)
        offered = {}
        EffectInterpreter(self.ir, random.Random(1),
                          chooser=lambda c: (offered.update(o=c.options), [0])[1]
                          ).apply([gated], self.sheet)
        self.assertEqual(offered["o"], ["-1 health"])

    def test_missing_chooser_is_a_clear_error(self):
        with self.assertRaises(EffectError):
            EffectInterpreter(self.ir, random.Random(1)).apply([self.choice], self.sheet)

    def test_out_of_range_selection_is_rejected(self):
        interp = EffectInterpreter(self.ir, random.Random(1), chooser=lambda c: [99])
        with self.assertRaises(EffectError):
            interp.apply([self.choice], self.sheet)


class TestInvokeMove(unittest.TestCase):
    def test_invoke_move_delegates_to_the_runner(self):
        ir = make_ir()
        sheet = Sheet(ir.sheet, "Kara")
        calls = []
        interp = EffectInterpreter(ir, random.Random(1),
                                   invoke_move=lambda mid, args, depth: calls.append((mid, args)) or [])
        interp.apply([InvokeMoveEffect(move="endure_harm", args={"value": 2})], sheet)
        self.assertEqual(calls, [("endure_harm", {"value": 2})])

    def test_invoke_without_a_runner_is_a_clear_error(self):
        ir = make_ir()
        with self.assertRaises(EffectError):
            EffectInterpreter(ir, random.Random(1)).apply(
                [InvokeMoveEffect(move="endure_harm")], Sheet(ir.sheet))

    def test_underflow_triggers_the_configured_move(self):
        """SRD:226 — momentum drained at -6 becomes Face a Setback."""
        ir = make_ir()
        sheet = Sheet(ir.sheet, "Kara")
        sheet.set_resource("momentum", -6)
        calls = []
        interp = EffectInterpreter(ir, random.Random(1),
                                   invoke_move=lambda mid, args, depth: calls.append(mid) or [])
        interp.apply([AdjustEffect(target="momentum", value=-2)], sheet)
        self.assertEqual(calls, ["face_a_setback"])

    def test_depth_limit_stops_a_self_invoking_move(self):
        """A suffer chain that loops must terminate, not blow the stack."""
        ir = make_ir()
        sheet = Sheet(ir.sheet, "Kara")
        interp = EffectInterpreter(ir, random.Random(1))
        # A move whose only effect is to invoke itself.
        interp.invoke_move = lambda mid, args, depth: interp.apply(
            [InvokeMoveEffect(move="loop")], sheet, depth=depth)
        with self.assertRaises(EffectError):
            interp.apply([InvokeMoveEffect(move="loop")], sheet)

    def test_depth_is_passed_to_the_runner(self):
        ir = make_ir()
        seen = []
        interp = EffectInterpreter(ir, random.Random(1),
                                   invoke_move=lambda mid, args, depth: seen.append(depth) or [])
        interp.apply([InvokeMoveEffect(move="endure_harm")], Sheet(ir.sheet))
        self.assertEqual(seen, [1])


if __name__ == "__main__":
    unittest.main()
