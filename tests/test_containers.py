"""
Tests for the container model — bounded collections of items.

Distinct from a resource because a resource is a number and a container has
contents: a counter can say six of ten slots are used, but not whether the
torch is one of them.

Designed from two real systems rather than invented, and tested against both:

  Cairn   ten slots, bulky items take two, Fatigue is a non-item entry that
          still occupies a slot, and a full inventory drops you to 0 HP.
  Blades  capacity set per score by load level (3/5/6, or 5/7/8 with Mule).

D&D-style spell slots are deliberately out of scope: they are counters keyed by
level rather than contents, and scalar resources already express them.
"""

import random
import unittest

from ruleir.effects import EffectInterpreter
from ruleir.expr import ExpressionEvaluator
from ruleir.schema import (
    AddItemEffect, ContainerDef, Move, RemoveItemEffect, ResourceDef, RuleIR,
    SetEffect, SheetSchema, StatDef,
)
from ruleir.sheet import Item, Sheet, SheetError


def cairn_ir() -> RuleIR:
    return RuleIR(
        id="cairn", name="Cairn",
        sheet=SheetSchema(
            stats=[StatDef(id="str", name="STR", min=0, max=20, default=10)],
            resources=[ResourceDef(id="hp", min=0, max=20, default=4)],
            containers=[ContainerDef(id="inventory", name="Inventory", capacity=10,
                                     on_full_move="encumbered")]),
        moves=[Move(id="encumbered", name="Encumbered", reactive=True,
                    always=[SetEffect(target="hp", value=0)])])


def blades_ir() -> RuleIR:
    return RuleIR(
        id="blades_load", name="Load",
        sheet=SheetSchema(
            resources=[ResourceDef(id="stress", min=0, max=9, default=0)],
            containers=[ContainerDef(
                id="load",
                capacity="3 if load_level == 'light' else "
                         "(5 if load_level == 'normal' else 6)")],
            flags={"load_level": "normal"}))


class ContainerCase(unittest.TestCase):
    def cairn(self):
        ir = cairn_ir()
        sheet = Sheet(ir.sheet, "Bea")
        calls = []
        interp = EffectInterpreter(ir, random.Random(1),
                                   invoke_move=lambda m, a, d: calls.append(m) or [])
        return ir, sheet, interp, calls

    def add(self, interp, sheet, item, size=1, container="inventory"):
        return interp.apply(
            [AddItemEffect(container=container, item=item, name=item.title(), size=size)], sheet)


class TestCapacityAndSize(ContainerCase):
    def test_items_occupy_one_slot_by_default(self):
        _, sheet, interp, _ = self.cairn()
        self.add(interp, sheet, "torch")
        self.assertEqual(sheet.slots_used("inventory"), 1)

    def test_bulky_items_occupy_two(self):
        """Cairn: 'Bulky items take up two slots.'"""
        _, sheet, interp, _ = self.cairn()
        self.add(interp, sheet, "greatsword", size=2)
        self.assertEqual(sheet.slots_used("inventory"), 2)

    def test_free_slots_track_contents(self):
        _, sheet, interp, _ = self.cairn()
        self.add(interp, sheet, "torch")
        self.add(interp, sheet, "greatsword", size=2)
        self.assertEqual(sheet.slots_free("inventory"), 7)

    def test_removing_a_bulky_item_frees_both_slots(self):
        _, sheet, interp, _ = self.cairn()
        self.add(interp, sheet, "greatsword", size=2)
        interp.apply([RemoveItemEffect(container="inventory", item="greatsword")], sheet)
        self.assertEqual(sheet.slots_used("inventory"), 0)

    def test_removing_an_absent_item_is_a_no_op(self):
        _, sheet, interp, _ = self.cairn()
        self.assertEqual(
            interp.apply([RemoveItemEffect(container="inventory", item="ghost")], sheet), [])

    def test_unknown_container_is_rejected(self):
        _, sheet, _, _ = self.cairn()
        with self.assertRaises(SheetError):
            sheet.add_item("saddlebag", Item(id="rope"))


class TestFullContainerTriggersAMove(ContainerCase):
    """Cairn: 'Anyone carrying a full inventory is reduced to 0 HP.'"""

    def test_filling_the_last_slot_fires_the_hook(self):
        _, sheet, interp, calls = self.cairn()
        for n in range(10):
            self.add(interp, sheet, f"item{n}")
        self.assertEqual(calls, ["encumbered"])

    def test_a_partly_full_container_does_not_fire(self):
        _, sheet, interp, calls = self.cairn()
        for n in range(9):
            self.add(interp, sheet, f"item{n}")
        self.assertEqual(calls, [])

    def test_a_bulky_item_can_fill_the_container(self):
        _, sheet, interp, calls = self.cairn()
        for n in range(8):
            self.add(interp, sheet, f"item{n}")
        self.add(interp, sheet, "greatsword", size=2)
        self.assertEqual(calls, ["encumbered"])

    def test_fatigue_is_an_ordinary_entry(self):
        """Cairn: 'Each Fatigue occupies one slot.' Not every entry is gear."""
        _, sheet, interp, _ = self.cairn()
        for n in range(3):
            self.add(interp, sheet, f"fatigue{n}")
        self.assertEqual(sheet.slots_used("inventory"), 3)


class TestExpressionCapacity(unittest.TestCase):
    """Blades: capacity is chosen per score, so it must be an expression."""

    def setUp(self):
        self.ir = blades_ir()
        self.sheet = Sheet(self.ir.sheet, "Silver")

    def test_capacity_follows_the_load_level(self):
        for level, expected in (("light", 3), ("normal", 5), ("heavy", 6)):
            with self.subTest(level=level):
                self.sheet.set_flag("load_level", level)
                self.assertEqual(self.sheet.capacity("load"), expected)

    def test_lowering_load_can_make_a_container_over_full(self):
        """Dropping to light with five items carried is a legal, detectable state."""
        self.sheet.set_flag("load_level", "heavy")
        for n in range(5):
            self.sheet.add_item("load", Item(id=f"gear{n}"))
        self.sheet.set_flag("load_level", "light")
        self.assertTrue(self.sheet.is_full("load"))
        self.assertEqual(self.sheet.slots_free("load"), 0)


class TestRulesCanReadContents(ContainerCase):
    """The point of a container over a counter: rules can ask what is in it."""

    def test_has_item_in_expressions(self):
        _, sheet, interp, _ = self.cairn()
        self.add(interp, sheet, "torch")
        e = ExpressionEvaluator(random.Random(1))
        ctx = sheet.eval_context()
        self.assertTrue(e.evaluate("has(items, 'torch')", ctx).value)
        self.assertFalse(e.evaluate("has(items, 'lantern')", ctx).value)

    def test_slots_used_is_exposed_to_expressions(self):
        _, sheet, interp, _ = self.cairn()
        self.add(interp, sheet, "greatsword", size=2)
        self.assertEqual(sheet.eval_context()["inventory_used"], 2)

    def test_an_effect_can_be_gated_on_carrying_something(self):
        ir, sheet, interp, _ = self.cairn()
        gated = [SetEffect(target="hp", value=1, when="has(items, 'torch')")]
        interp.apply(gated, sheet)
        self.assertEqual(sheet.get("hp"), 4)          # no torch, nothing happened
        self.add(interp, sheet, "torch")
        interp.apply(gated, sheet)
        self.assertEqual(sheet.get("hp"), 1)


class TestSerialisation(ContainerCase):
    def test_round_trip_preserves_contents(self):
        ir, sheet, interp, _ = self.cairn()
        self.add(interp, sheet, "torch")
        self.add(interp, sheet, "greatsword", size=2)
        restored = Sheet.from_dict(ir.sheet, sheet.to_dict())
        self.assertEqual(restored.to_dict(), sheet.to_dict())
        self.assertTrue(restored.has_item("inventory", "torch"))
        self.assertEqual(restored.slots_used("inventory"), 3)


class TestContainersInShippedSystems(unittest.TestCase):
    """
    Ironsworn uses a container for its bond roster; Blades declares none.

    SRD:513 — "Make a note of the people or communities you share bonds with."
    That roster is what makes "add +1 if you share a bond" answerable, and it
    is separate from the bonds progress track that counts them.
    """

    def test_blades_declares_no_containers(self):
        from ruleir.loader import load_system
        self.assertEqual(load_system("blades").sheet.containers, [])

    def test_ironsworn_declares_unlimited_rosters(self):
        """
        Two rosters, both unlimited: who you are bonded with (SRD:513), and
        whose vows you have fulfilled — the latter because Forge a Bond's
        reroll depends on it (SRD:1242).
        """
        from ruleir.loader import load_system
        containers = {c.id: c for c in load_system("ironsworn").sheet.containers}
        self.assertEqual(set(containers), {"bond_list", "vow_service"})
        for c in containers.values():
            self.assertTrue(c.unlimited)

    def test_characters_start_with_background_bonds(self):
        """SRD:513 — "up to three background bonds"."""
        from ruleir.loader import load_characters, load_system
        ir = load_system("ironsworn")
        for key, sheet in load_characters(ir).items():
            with self.subTest(character=key):
                bonds = sheet.eval_context()["bond_list_items"]
                self.assertGreaterEqual(len(bonds), 1)
                self.assertLessEqual(len(bonds), 3)
                self.assertEqual(sheet.get_track("bonds").ticks, len(bonds))


if __name__ == "__main__":
    unittest.main()
