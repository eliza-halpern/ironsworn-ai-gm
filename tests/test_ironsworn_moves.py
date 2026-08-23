"""
The complete canonical Ironsworn move set, asserted against the SRD.

These tests are the record of what the golden IR claims Ironsworn says. Phase 3
scores an extraction against exactly these values, so each assertion carries its
SRD line.
"""

import unittest
from collections import Counter

from ruleir.loader import load_system
from ruleir.schema import AdjustEffect, ChooseEffect, InvokeMoveEffect, SetEffect


def walk(effects):
    for e in effects:
        yield e
        if isinstance(e, ChooseEffect):
            for opt in e.options:
                yield from walk(opt.effects)


def all_effects(move):
    groups = [move.setup, move.always] + [o.effects for o in move.outcomes.values()]
    for g in groups:
        yield from walk(g)


class TestMoveSet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def test_move_count(self):
        """
        35 from the SRD's move list, plus sojourn_focus — the second roll
        Sojourn makes on a hit (SRD:1175), encoded as a sub-move because the
        book states it as a nested resolution rather than a listed move.
        """
        self.assertEqual(len(self.ir.moves), 36)
        self.assertIsNotNone(self.ir.move("sojourn_focus"))

    def test_category_counts(self):
        counts = Counter(m.category for m in self.ir.moves)
        self.assertEqual(dict(counts),
                         {"adventure": 8, "relationship": 8, "combat": 6,
                          "suffer": 7, "quest": 5, "fate": 2})

    def test_every_move_has_provenance(self):
        # sojourn_focus is authored from Sojourn's own entry, so it shares the span.
        for m in self.ir.moves:
            with self.subTest(move=m.id):
                self.assertTrue(m.provenance.source, f"{m.id} has no SRD citation")
                self.assertTrue(m.provenance.source.startswith("SRD:"))

    def test_rolling_moves_declare_options(self):
        for m in self.ir.moves:
            if m.resolution == "action_roll":
                with self.subTest(move=m.id):
                    self.assertTrue(m.trigger.roll_options, f"{m.id} rolls but has no options")

    def test_progress_moves_use_the_progress_profile(self):
        """SRD:269 — the four progress moves, plus Write Your Epilogue."""
        expected = {"reach_your_destination", "end_the_fight",
                    "fulfill_your_vow", "write_your_epilogue"}
        actual = {m.id for m in self.ir.moves if m.resolution == "progress_roll"}
        self.assertEqual(actual, expected)

    def test_reactive_moves_are_marked(self):
        reactive = {m.id for m in self.ir.moves if m.reactive}
        self.assertTrue({"endure_harm", "endure_stress", "face_death", "face_desolation",
                         "out_of_supply", "face_a_setback", "pay_the_price"} <= reactive)


class TestMomentumIsPaidPerMove(unittest.TestCase):
    """D-001 / SRD:184 — the correction with the widest blast radius."""

    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def momentum_on(self, move_id, tier):
        move = self.ir.move(move_id)
        return [e.value for e in walk(move.outcomes[tier].effects)
                if isinstance(e, AdjustEffect) and e.target == "momentum"]

    def test_face_danger_strong_hit_is_plus_one(self):
        """SRD:919. The old engine paid +2 on every strong hit, regardless of move."""
        self.assertEqual(self.momentum_on("face_danger", "strong_hit"), [1])

    def test_gather_information_pays_two_then_one(self):
        """SRD:973."""
        self.assertEqual(self.momentum_on("gather_information", "strong_hit"), [2])
        self.assertEqual(self.momentum_on("gather_information", "weak_hit"), [1])

    def test_secure_an_advantage_weak_hit_is_plus_one(self):
        """SRD:959. The old engine paid nothing."""
        self.assertEqual(self.momentum_on("secure_an_advantage", "weak_hit"), [1])

    def test_swear_an_iron_vow_pays_two_then_one(self):
        """SRD:1772."""
        self.assertEqual(self.momentum_on("swear_an_iron_vow", "strong_hit"), [2])
        self.assertEqual(self.momentum_on("swear_an_iron_vow", "weak_hit"), [1])

    def test_no_move_pays_momentum_merely_for_missing(self):
        """
        A miss carries no inherent momentum penalty; the cost is Pay the Price.

        Four moves are exceptions because the book says so explicitly: the three
        Endure moves each read "On a miss, also suffer -1 momentum" (SRD:1601,
        SRD:1691, SRD:1660), and Swear an Iron Vow offers -2 momentum as one
        branch of its miss choice (SRD:1776).
        """
        allowed = {"endure_harm", "endure_stress", "companion_endure_harm",
                   "swear_an_iron_vow"}
        for m in self.ir.moves:
            if "miss" not in m.outcomes or m.id in allowed:
                continue
            with self.subTest(move=m.id):
                deltas = [e.value for e in walk(m.outcomes["miss"].effects)
                          if isinstance(e, AdjustEffect) and e.target == "momentum"]
                self.assertEqual(deltas, [], f"{m.id} penalises momentum on a miss")

    def test_most_moves_grant_no_momentum_at_all(self):
        """Momentum is a per-move reward, not a tier-based one (D-001)."""
        granting = {m.id for m in self.ir.moves
                    if any(isinstance(e, AdjustEffect) and e.target == "momentum" and
                           isinstance(e.value, int) and e.value > 0
                           for e in all_effects(m))}
        self.assertLessEqual(len(granting), len(self.ir.moves) * 0.6)


class TestChoicesAreOffered(unittest.TestCase):
    """D-010 — decisions the book gives the player, which the old engine took."""

    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def choose_ops(self, move_id):
        return [e for e in all_effects(self.ir.move(move_id)) if isinstance(e, ChooseEffect)]

    def test_face_danger_weak_hit_offers_four_costs(self):
        """SRD:921. The old engine offered none and applied nothing."""
        choice = self.ir.move("face_danger").outcomes["weak_hit"].effects[0]
        self.assertIsInstance(choice, ChooseEffect)
        self.assertEqual(len(choice.options), 4)

    def test_secure_an_advantage_strong_hit_offers_two(self):
        """SRD:955 — +1 to your next move, or +2 momentum. The old engine always took +2."""
        choice = self.ir.move("secure_an_advantage").outcomes["strong_hit"].effects[0]
        self.assertEqual([o.label.split(":")[0] for o in choice.options],
                         ["Take control", "Prepare to act"])

    def test_enter_the_fray_weak_hit_offers_initiative(self):
        """SRD:1354 — the old engine auto-took +2 momentum, discarding initiative."""
        choice = self.ir.move("enter_the_fray").outcomes["weak_hit"].effects[0]
        labels = " ".join(o.label for o in choice.options)
        self.assertIn("initiative", labels.lower())
        self.assertIn("momentum", labels.lower())

    def test_make_camp_takes_two_on_strong_one_on_weak(self):
        """SRD:1023."""
        strong = self.ir.move("make_camp").outcomes["strong_hit"].effects[0]
        weak = self.ir.move("make_camp").outcomes["weak_hit"].effects[0]
        self.assertEqual((strong.count, len(strong.options)), (2, 5))
        self.assertEqual(weak.count, 1)

    def test_endure_harm_offers_shake_it_off_or_embrace(self):
        """SRD:1593."""
        choice = self.ir.move("endure_harm").outcomes["strong_hit"].effects[0]
        self.assertEqual(len(choice.options), 2)
        self.assertEqual(choice.options[0].when, "health > 0")

    def test_total_choice_count(self):
        total = sum(len(self.choose_ops(m.id)) for m in self.ir.moves)
        self.assertGreaterEqual(total, 20)


class TestInitiative(unittest.TestCase):
    """D-005 / SRD:1365 — never tracked by the old engine."""

    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def initiative_writes(self, move_id):
        return [e.value for e in all_effects(self.ir.move(move_id))
                if isinstance(e, SetEffect) and e.target == "initiative"]

    def test_strike_retains_on_strong_loses_otherwise(self):
        """SRD:1371."""
        move = self.ir.move("strike")
        def w(tier):
            return [e.value for e in walk(move.outcomes[tier].effects)
                    if isinstance(e, SetEffect) and e.target == "initiative"]
        self.assertEqual(w("strong_hit"), [True])
        self.assertEqual(w("weak_hit"), [False])
        self.assertEqual(w("miss"), [False])

    def test_clash_takes_initiative_on_strong_only(self):
        """SRD:1391."""
        move = self.ir.move("clash")
        def w(tier):
            return [e.value for e in walk(move.outcomes[tier].effects)
                    if isinstance(e, SetEffect) and e.target == "initiative"]
        self.assertEqual(w("strong_hit"), [True])
        self.assertEqual(w("weak_hit"), [False])

    def test_turn_the_tide_steals_initiative(self):
        """SRD:1414."""
        self.assertEqual(self.initiative_writes("turn_the_tide"), [True])

    def test_combat_moves_all_touch_initiative(self):
        for move_id in ("enter_the_fray", "strike", "clash", "turn_the_tide"):
            with self.subTest(move=move_id):
                self.assertTrue(self.initiative_writes(move_id))


class TestHarmModel(unittest.TestCase):
    """D-008 / SRD:1371, SRD:300 — harm is weapon-based and marks per point."""

    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def test_strike_strong_hit_adds_one_harm(self):
        mark = next(e for e in walk(self.ir.move("strike").outcomes["strong_hit"].effects)
                    if e.op == "mark_progress")
        self.assertEqual(mark.times, "harm + 1")

    def test_strike_weak_hit_marks_base_harm(self):
        mark = next(e for e in walk(self.ir.move("strike").outcomes["weak_hit"].effects)
                    if e.op == "mark_progress")
        self.assertEqual(mark.times, "harm")

    def test_clash_weak_hit_inflicts_harm_and_pays_the_price(self):
        """SRD:1395 — the old engine only paid the price on a miss."""
        effects = list(walk(self.ir.move("clash").outcomes["weak_hit"].effects))
        self.assertTrue(any(e.op == "mark_progress" for e in effects))
        self.assertTrue(any(isinstance(e, InvokeMoveEffect) and e.move == "pay_the_price"
                            for e in effects))


class TestReferentialIntegrity(unittest.TestCase):
    """Validated at load time, asserted here so a regression is legible."""

    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def test_every_invoked_move_exists(self):
        ids = {m.id for m in self.ir.moves}
        for m in self.ir.moves:
            for e in all_effects(m):
                if isinstance(e, InvokeMoveEffect):
                    if e.move is None:
                        # A player-choice invocation has no fixed target:
                        # "Make another move now (not a progress move)".
                        self.assertTrue(e.player_choice)
                        continue
                    with self.subTest(move=m.id, invokes=e.move):
                        self.assertIn(e.move, ids)

    def test_every_rolled_table_exists(self):
        ids = {t.id for t in self.ir.tables}
        for m in self.ir.moves:
            for e in all_effects(m):
                if e.op == "roll_table":
                    with self.subTest(move=m.id, table=e.table):
                        self.assertIn(e.table, ids)

    def test_oracle_tables_cover_the_d100(self):
        for t in self.ir.tables:
            if t.id.startswith("oracle_"):
                with self.subTest(table=t.id):
                    for roll in (1, 50, 100):
                        self.assertIsNotNone(t.lookup(roll))



if __name__ == "__main__":
    unittest.main()


class TestEffectTargetsAreDeclared(unittest.TestCase):
    """
    Every target a move writes to must exist in the sheet schema.

    An undeclared `adjust` target raises at runtime; an undeclared `set` target
    silently creates a flag nothing renders. Both are the kind of error that
    only shows up on the one turn that triggers the rule, so it is checked
    statically here instead.
    """

    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")
        cls.numeric = set(cls.ir.sheet.resource_ids()) | set(cls.ir.sheet.stat_ids())
        cls.flags = set(cls.ir.sheet.flags)

    def test_adjust_targets_are_resources_or_stats(self):
        for m in self.ir.moves:
            for e in all_effects(m):
                if isinstance(e, AdjustEffect):
                    with self.subTest(move=m.id, target=e.target):
                        self.assertIn(e.target, self.numeric)

    def test_set_targets_are_declared(self):
        for m in self.ir.moves:
            for e in all_effects(m):
                if isinstance(e, SetEffect):
                    with self.subTest(move=m.id, target=e.target):
                        self.assertIn(e.target, self.numeric | self.flags)

    def test_conditions_referenced_by_moves_exist(self):
        known = {c.id for c in self.ir.sheet.conditions}
        for m in self.ir.moves:
            for e in all_effects(m):
                if e.op in ("add_condition", "remove_condition"):
                    with self.subTest(move=m.id, condition=e.condition):
                        self.assertIn(e.condition, known)

    def test_no_move_is_left_at_low_confidence(self):
        """draw_the_circle and aid_your_ally were re-authored from the SRD."""
        low = {m.id: m.provenance.confidence
               for m in self.ir.moves if m.provenance.confidence < 1.0}
        self.assertEqual(low, {})


class TestDrawTheCircle(unittest.TestCase):
    """SRD:1214 — boasts are self-imposed handicaps traded for momentum."""

    @classmethod
    def setUpClass(cls):
        cls.move = load_system("ironsworn").move("draw_the_circle")

    def test_rolls_heart_only(self):
        self.assertEqual([o.stat for o in self.move.trigger.roll_options], ["heart"])

    def test_starts_with_initiative(self):
        """SRD:1232 — you have initiative unless you miss or grant first strike."""
        self.assertEqual([e.value for e in self.move.setup
                          if isinstance(e, SetEffect) and e.target == "initiative"], [True])

    def test_strong_hit_offers_up_to_three_boasts(self):
        effects = self.move.outcomes["strong_hit"].effects
        self.assertEqual(effects[0].value, 1)                      # base +1 momentum
        choice = effects[1]
        self.assertEqual(choice.count, 3)
        self.assertEqual(len(choice.options), 5)

    def test_weak_hit_offers_one_boast(self):
        self.assertEqual(self.move.outcomes["weak_hit"].effects[0].count, 1)

    def test_grant_first_strike_hands_over_initiative(self):
        boast = self.move.outcomes["weak_hit"].effects[0].options[0]
        self.assertIn("first strike", boast.label.lower())
        self.assertFalse(next(e.value for e in boast.effects
                              if isinstance(e, SetEffect) and e.target == "initiative"))

    def test_miss_gives_the_foe_initiative(self):
        self.assertFalse(next(e.value for e in self.move.outcomes["miss"].effects
                              if isinstance(e, SetEffect) and e.target == "initiative"))


class TestVerifiedAgainstSRD(unittest.TestCase):
    """
    Regression guards for the two bugs the SRD cross-check found.

    The full check lives in tools/verify_against_srd.py and needs the SRD text,
    which is not vendored. These pin the specific values it caught.
    """

    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def test_turn_the_tide_makes_a_move_immediately(self):
        """
        SRD:1416 — "steal initiative from your foe **to make a move** (not a
        progress move). When you do, add +1 and take +1 momentum on a hit."

        Encoded as an immediate player-chosen invocation, not a deferred grant:
        the book says the move happens now.
        """
        invoke = next(e for e in self.ir.move("turn_the_tide").always
                      if e.op == "invoke_move")
        self.assertTrue(invoke.player_choice)
        self.assertEqual(invoke.exclude_resolution, ["progress_roll"])
        self.assertEqual(invoke.adds, 1)
        self.assertEqual([(x.target, x.value) for x in invoke.on_hit], [("momentum", 1)])

    def test_turn_the_tide_pays_the_price_on_a_miss(self):
        """SRD:1418 — 'if you fail to score a hit on that move… Pay the Price.'"""
        invoke = next(e for e in self.ir.move("turn_the_tide").always
                      if e.op == "invoke_move")
        self.assertEqual([x.move for x in invoke.on_miss], ["pay_the_price"])

    def test_turn_the_tide_is_once_per_fight(self):
        """
        SRD:1416 — "Once per fight".

        The scope names the *track type* that bounds it, because that is what
        can reset it. Naming it "fight" while the track type was "combat" meant
        nothing ever cleared it, so the limit was silently once per character.
        """
        move = self.ir.move("turn_the_tide")
        self.assertEqual(move.once_per, "combat")
        self.assertEqual(move.once_per_label, "fight")

    def test_companion_endure_harm_strong_hit_heals_the_companion(self):
        """SRD:1659 — 'your companion rallies. Give them +1 health.' The outcome
        had text but an empty effects list."""
        effects = self.ir.move("companion_endure_harm").outcomes["strong_hit"].effects
        self.assertEqual(len(effects), 1)
        self.assertEqual((effects[0].target, effects[0].value, effects[0].scope),
                         ("health", 1, "companion"))

    def test_companion_endure_harm_applies_harm_to_the_companion(self):
        setup = self.ir.move("companion_endure_harm").setup
        self.assertEqual(setup[0].scope, "companion")

    def test_companion_scope_reaches_the_asset_not_the_character(self):
        """An adjust with companion scope must not touch the character's health."""
        import random
        from ruleir.effects import EffectInterpreter
        from ruleir.loader import load_characters
        sheet = load_characters(self.ir)["sena-vell"]        # the fixture with a companion
        before_self, before_comp = sheet.get("health"), sheet.get_companion().health
        EffectInterpreter(self.ir, random.Random(1)).apply(
            self.ir.move("companion_endure_harm").outcomes["strong_hit"].effects,
            sheet, {"value": 1})
        self.assertEqual(sheet.get("health"), before_self)
        self.assertEqual(sheet.get_companion().health, min(before_comp + 1, 4))
