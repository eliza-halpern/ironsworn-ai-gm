"""
Tests for ruleir.prompt — the classifier prompt generated from the IR.

Replaces a 42,893-character hand-written literal. The two properties worth
protecting are that it cannot drift from the IR, and that it carries no
Ironsworn-specific text of its own.
"""

import random
import unittest

from ruleir.loader import load_characters, load_system
from ruleir.prompt import PromptBuilder
from ruleir.schema import (
    Move, ResolutionProfile, RuleIR, SheetSchema, StatDef, Tier, Trigger, RollOption,
)


class TestCatalogue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")
        cls.pb = PromptBuilder(cls.ir)

    def test_reactive_moves_are_never_offered(self):
        """Offering Endure Harm invites the model to classify being hurt as a choice."""
        offered = {m.id for m in self.pb.available_moves()}
        for reactive in ("endure_harm", "endure_stress", "face_death",
                         "face_desolation", "pay_the_price", "out_of_supply"):
            self.assertNotIn(reactive, offered)

    def test_player_moves_are_offered(self):
        offered = {m.id for m in self.pb.available_moves()}
        for playable in ("face_danger", "secure_an_advantage", "gather_information",
                         "compel", "swear_an_iron_vow", "make_camp"):
            self.assertIn(playable, offered)

    def test_catalogue_lists_stat_options(self):
        text = self.pb.move_catalogue()
        self.assertIn("gather_information", text)
        self.assertIn("+wits", text)

    def test_disambiguation_hints_appear(self):
        text = self.pb.move_catalogue()
        self.assertIn("NOT:", text)
        self.assertIn("Lethal weapon attacks only", text)

    def test_every_offered_move_appears_in_the_prompt(self):
        prompt = self.pb.classification_prompt()
        for move in self.pb.available_moves():
            with self.subTest(move=move.id):
                self.assertIn(move.id, prompt)

    def test_prompt_is_far_smaller_than_the_literal_it_replaces(self):
        self.assertLess(len(self.pb.classification_prompt()), 15000)


class TestStateAwareness(unittest.TestCase):
    """Preconditions mean the catalogue can offer only what is legal now."""

    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")
        cls.pb = PromptBuilder(cls.ir)

    def sheet(self, **flags):
        s = load_characters(self.ir)["kara-ironhand"]
        for k, v in flags.items():
            s.set_flag(k, v)
        return s

    def test_strike_is_withheld_without_initiative(self):
        s = self.sheet(initiative=False)
        s.add_track("combat", "Wolf", "dangerous")
        self.assertNotIn("strike", {m.id for m in self.pb.available_moves(s)})

    def test_strike_is_offered_with_initiative(self):
        s = self.sheet(initiative=True)
        s.add_track("combat", "Wolf", "dangerous")
        self.assertIn("strike", {m.id for m in self.pb.available_moves(s)})

    def test_clash_and_strike_are_never_both_offered(self):
        for initiative in (True, False):
            s = self.sheet(initiative=initiative)
            s.add_track("combat", "Wolf", "dangerous")
            offered = {m.id for m in self.pb.available_moves(s)}
            self.assertEqual(len({"strike", "clash"} & offered), 1)

    def test_progress_moves_withheld_without_their_track(self):
        s = self.sheet()
        offered = {m.id for m in self.pb.available_moves(s)}
        self.assertNotIn("fulfill_your_vow", offered)
        self.assertNotIn("reach_your_destination", offered)

    def test_blocked_moves_carry_a_redirect(self):
        s = self.sheet(initiative=False)
        s.add_track("combat", "Wolf", "dangerous")
        blocked = self.pb.blocked_moves(s)
        self.assertIn("strike", blocked)
        self.assertIn("Clash instead", blocked)

    def test_blocked_section_appears_in_the_prompt(self):
        s = self.sheet(initiative=False)
        s.add_track("combat", "Wolf", "dangerous")
        self.assertIn("CURRENTLY UNAVAILABLE", self.pb.classification_prompt(s))

    def test_resupply_withheld_while_unprepared(self):
        s = self.sheet()
        s.add_condition("unprepared")
        self.assertNotIn("resupply", {m.id for m in self.pb.available_moves(s)})


class TestGenericity(unittest.TestCase):
    """No Ironsworn text may be baked into the builder itself."""

    def pbta_ir(self):
        return RuleIR(
            id="pbta", name="Cauldron",
            sheet=SheetSchema(stats=[StatDef(id="cool", name="Cool"),
                                     StatDef(id="sharp", name="Sharp")]),
            resolution=[ResolutionProfile(
                id="basic", score="2d6 + stat",
                tiers=[Tier(id="hit", when="score >= 10"),
                       Tier(id="mixed", when="score >= 7"),
                       Tier(id="miss", when="True")])],
            moves=[
                Move(id="act_under_fire", name="Act Under Fire", category="basic",
                     resolution="basic",
                     trigger=Trigger(text="When you act under fire, roll +cool.",
                                     roll_options=[RollOption(using="stat", stat="cool")])),
                Move(id="read_a_situation", name="Read a Situation", category="basic",
                     resolution="basic",
                     trigger=Trigger(text="When you read a charged situation, roll +sharp.",
                                     roll_options=[RollOption(using="stat", stat="sharp")]),
                     disambiguation="NOT for reading a person — use Read a Person."),
            ])

    def test_builds_a_prompt_for_another_system(self):
        pb = PromptBuilder(self.pbta_ir())
        prompt = pb.classification_prompt()
        self.assertIn("Cauldron", prompt)
        self.assertIn("act_under_fire", prompt)
        self.assertIn("+cool", prompt)

    def test_no_ironsworn_vocabulary_leaks_in(self):
        prompt = PromptBuilder(self.pbta_ir()).classification_prompt().lower()
        for term in ("ironsworn", "momentum", "iron vow", "face danger",
                     "edge", "shadow", "supply"):
            with self.subTest(term=term):
                self.assertNotIn(term, prompt)

    def test_builder_source_names_no_moves(self):
        """The generator must not hardcode any move id."""
        import pathlib
        source = pathlib.Path("ruleir/prompt.py").read_text()
        for move_id in ("face_danger", "secure_an_advantage", "strike", "clash",
                        "swear_an_iron_vow", "endure_harm"):
            with self.subTest(move=move_id):
                self.assertNotIn(move_id, source)


if __name__ == "__main__":
    unittest.main()
