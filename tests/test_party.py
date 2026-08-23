"""
Party play.

The architectural constraint: an LLM-controlled member uses the same harness as
a human one. There is no NPC-ally code path — a member is a Sheet plus a
Controller, and the only difference between a person and a model is which
Controller answers. Multiplayer and solo-with-AI-companions are therefore the
same feature, not two.

Ironsworn's party rules fall into three patterns, each tested here:
shared state, group rolls with per-move distribution, and per-character rolls.
"""

import random
import unittest

from ruleir.loader import load_characters, load_system
from ruleir.party import Member, Party, ScriptedController
from ruleir.runner import MoveRunner
from ruleir.schema import AdjustEffect


class PartyCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def make_party(self, picks=None, wounded=True):
        chars = load_characters(self.ir)
        if wounded:
            for c in chars.values():
                c.set_resource("health", 2)
                c.set_resource("spirit", 2)
                c.set_resource("momentum", 0)
        picks = picks or {"kara": [3], "sena": [2], "brann": [0]}
        party = Party(self.ir, [
            Member("kara", chars["kara-ironhand"], ScriptedController(picks["kara"], "Kara")),
            Member("sena", chars["sena-vell"], ScriptedController(picks["sena"], "Sena")),
            Member("brann", chars["brann-oakes"], ScriptedController(picks["brann"], "Brann")),
        ])
        return party

    def runner(self, party, member_id, seed=3, force=None, picks=None):
        member = party.get(member_id)
        controller = ScriptedController(picks, member_id) if picks else member.controller
        r = MoveRunner(self.ir, member.sheet, random.Random(seed),
                       chooser=controller.choose, party=party, actor=member_id)
        if force:
            original = r.engine.resolve
            r.engine.resolve = lambda p, c, **k: (
                lambda x: (setattr(x, "tier", force), x)[1])(original(p, c, **k))
        return r


class TestSharedResources(PartyCase):
    """SRD:1015 — "you share the same supply value"."""

    def test_supply_is_declared_shared(self):
        supply = next(r for r in self.ir.sheet.resources if r.id == "supply")
        self.assertTrue(supply.shared)

    def test_spending_supply_moves_every_sheet(self):
        party = self.make_party()
        runner = self.runner(party, "kara")
        runner._interp.apply([AdjustEffect(target="supply", value=-2)], runner.sheet, {})
        self.assertEqual({m.sheet.get("supply") for m in party}, {3})

    def test_unshared_resources_stay_personal(self):
        party = self.make_party()
        runner = self.runner(party, "kara")
        runner._interp.apply([AdjustEffect(target="health", value=-1)], runner.sheet, {})
        self.assertEqual(party.get("kara").sheet.get("health"), 1)
        self.assertEqual(party.get("sena").sheet.get("health"), 2)


class TestSharedTracks(PartyCase):
    """SRD:292 — a common quest, journey or fight is one shared track."""

    def test_the_shared_types_are_declared(self):
        self.assertEqual(set(self.ir.sheet.tracks.shared_types),
                         {"combat", "journey", "vow"})

    def test_a_foe_track_exists_on_every_sheet_from_creation(self):
        party = self.make_party()
        self.runner(party, "kara", seed=11).run("enter_the_fray",
                                                {"target_name": "Bandit Leader"})
        for member in party:
            with self.subTest(member=member.id):
                self.assertIn("Bandit Leader", member.sheet.tracks_of("combat"))

    def test_harm_marked_by_one_shows_for_all(self):
        party = self.make_party()
        runner = self.runner(party, "kara", seed=11)
        runner.run("enter_the_fray", {"target_name": "Bandit Leader"})
        runner.sheet.set_flag("initiative", True)
        runner.run("strike")
        ticks = {m.sheet.get_track("combat").ticks for m in party}
        self.assertEqual(len(ticks), 1, f"tracks diverged: {ticks}")
        self.assertGreater(ticks.pop(), 0)


class TestGroupRollDistribution(PartyCase):
    """One roller, but the distribution of the result differs per move."""

    def test_make_camp_lets_each_member_choose(self):
        """SRD:1039 — "each of you may then choose your own benefits"."""
        party = self.make_party()
        before = {m.id: (m.sheet.get("health"), m.sheet.get("spirit"),
                         m.sheet.get("momentum")) for m in party}
        self.runner(party, "kara", force="strong_hit").run("make_camp")
        after = {m.id: (m.sheet.get("health"), m.sheet.get("spirit"),
                        m.sheet.get("momentum")) for m in party}
        # Each picked a different option, so each gained on a different track.
        self.assertEqual(after["kara"][2], before["kara"][2] + 1)     # Focus
        self.assertEqual(after["sena"][1], before["sena"][1] + 1)     # Relax
        self.assertEqual(after["brann"][0], before["brann"][0] + 1)   # Recuperate

    def test_forge_a_bond_ticks_everyone_but_pays_only_the_roller(self):
        """SRD:1272 — "each of you may mark a tick ... only the character
        making the move takes the mechanical benefits"."""
        party = self.make_party()
        ticks = {m.id: m.sheet.get_track("bonds").ticks for m in party}
        spirit = {m.id: m.sheet.get("spirit") for m in party}
        self.runner(party, "kara", force="strong_hit",
                    picks=[0]).run("forge_a_bond", {"target_name": "Ravensmoor"})
        for member in party:
            with self.subTest(member=member.id):
                self.assertEqual(member.sheet.get_track("bonds").ticks,
                                 ticks[member.id] + 1)
        self.assertEqual(party.get("kara").sheet.get("spirit"), spirit["kara"] + 1)
        self.assertEqual(party.get("sena").sheet.get("spirit"), spirit["sena"])

    def test_aid_your_ally_gives_the_benefit_to_the_ally(self):
        """SRD:1300 — the ally takes +2 momentum, not the character acting."""
        party = self.make_party()
        kara, sena = party.get("kara").sheet, party.get("sena").sheet
        before = (kara.get("momentum"), sena.get("momentum"))
        self.runner(party, "kara", force="strong_hit",
                    picks=[0]).run("aid_your_ally", {"ally": "sena"})
        self.assertEqual(kara.get("momentum"), before[0])
        self.assertEqual(sena.get("momentum"), before[1] + 2)


class TestControllersAreInterchangeable(PartyCase):
    """
    A human and a model answer through the same interface, so nothing
    downstream can tell them apart.
    """

    def test_any_callable_controller_works(self):
        class AlwaysFirst:
            """Stands in for a model: same protocol, different reasoning."""
            def __init__(self):
                self.asked = []

            def choose(self, pending):
                self.asked.append(pending.prompt)
                return [0]

        chars = load_characters(self.ir)
        for c in chars.values():
            c.set_resource("health", 2)
        model = AlwaysFirst()
        party = Party(self.ir, [
            Member("kara", chars["kara-ironhand"], ScriptedController([0], "human")),
            Member("sena", chars["sena-vell"], model),
        ])
        self.runner(party, "kara", force="strong_hit").run("make_camp")
        self.assertTrue(model.asked, "the model-controlled member was never consulted")

    def test_a_solo_game_needs_no_party(self):
        """Every party scope collapses to self when no party is present."""
        sheet = load_characters(self.ir)["kara-ironhand"]
        runner = MoveRunner(self.ir, sheet, random.Random(1), chooser=lambda c: [0])
        self.assertIsNone(runner.party)
        runner.run("face_danger")          # must not raise


class TestPartyBookkeeping(PartyCase):
    def test_duplicate_members_are_rejected(self):
        party = self.make_party()
        with self.assertRaises(ValueError):
            party.add(Member("kara", party.get("kara").sheet, ScriptedController()))

    def test_others_excludes_the_named_member(self):
        party = self.make_party()
        self.assertEqual({m.id for m in party.others("kara")}, {"sena", "brann"})

    def test_scopes_resolve_to_the_right_sheets(self):
        party = self.make_party()
        self.assertEqual(len(party.targets("party", "kara")), 3)
        self.assertEqual(len(party.targets("allies", "kara")), 2)
        self.assertEqual(len(party.targets("self", "kara")), 1)
        self.assertEqual(party.targets("ally", "kara", "sena")[0].name, "Sena Vell")


if __name__ == "__main__":
    unittest.main()
