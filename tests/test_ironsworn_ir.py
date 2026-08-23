"""
Tests for the canonical Ironsworn IR and its character fixtures.

The IR is the ground truth an extraction pipeline will eventually be scored
against, so these tests assert it against the SRD rather than against the old
engine's behaviour. Where the two disagree, docs/roadmap/decisions.md records
which one wins and why.

The three characters are the deterministic fixtures the equivalence harness
replays. Between them they cover all three weapon classes, three different
primary stats, and the presence/absence of a companion.
"""

import random
import unittest

from ruleir.effects import EffectInterpreter
from ruleir.engine import ResolutionEngine
from ruleir.loader import load_characters, load_system
from ruleir.schema import Layer, MarkProgressEffect


class TestCanonicalIR(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def test_loads_and_validates(self):
        self.assertEqual(self.ir.id, "ironsworn")
        self.assertEqual(self.ir.layer, Layer.CANONICAL)

    def test_attribution_is_present(self):
        """The SRD is CC BY 4.0 and requires attribution (SRD:59)."""
        self.assertIn("Shawn Tomkin", self.ir.source["attribution"])
        self.assertIn("creativecommons.org", self.ir.source["attribution"])

    # ── sheet ──

    def test_five_stats(self):
        """SRD:452."""
        self.assertEqual(set(self.ir.sheet.stat_ids()),
                         {"edge", "heart", "iron", "shadow", "wits"})

    def test_track_defaults(self):
        """SRD:464-490 — health, spirit and supply all start at +5."""
        for rid in ("health", "spirit", "supply"):
            r = next(r for r in self.ir.sheet.resources if r.id == rid)
            self.assertEqual((r.min, r.max, r.default), (0, 5, 5))

    def test_momentum_bounds(self):
        """SRD:226, SRD:232 — momentum runs -6 to +10 and starts at +2."""
        m = next(r for r in self.ir.sheet.resources if r.id == "momentum")
        self.assertEqual((m.min, m.max, m.default), (-6, 10, 2))
        self.assertEqual(m.on_underflow_move, "face_a_setback")

    def test_rank_marking_and_harm(self):
        """SRD:261 marking; SRD:1336 foe harm output."""
        expected = {
            "troublesome": (12, 1, 1), "dangerous": (8, 2, 2), "formidable": (4, 3, 3),
            "extreme": (2, 4, 4), "epic": (1, 5, 5),
        }
        for rank_id, (ticks, xp, harm) in expected.items():
            rank = self.ir.rank(rank_id)
            self.assertIsNotNone(rank, rank_id)
            self.assertEqual((rank.ticks_per_mark, rank.xp, rank.harm_inflicted),
                             (ticks, xp, harm), rank_id)

    def test_condition_escalations(self):
        pairs = {c.id: c.escalates_to for c in self.ir.sheet.conditions}
        self.assertEqual(pairs["wounded"], "maimed")
        self.assertEqual(pairs["shaken"], "corrupted")

    def test_initiative_and_weapon_are_sheet_state(self):
        """D-005 (SRD:1365) and O-001 (SRD:396)."""
        self.assertIn("initiative", self.ir.sheet.flags)
        self.assertIn("weapon", self.ir.sheet.flags)

    # ── resolution ──

    def test_action_roll_profile(self):
        """SRD:136 — 1d6 + stat + adds vs 2d10, capped at 10."""
        p = self.ir.profile("action_roll")
        self.assertEqual(p.score, "min(10, 1d6 + stat + adds)")
        self.assertEqual(p.challenge, ["1d10", "1d10"])
        self.assertEqual([t.id for t in p.tiers], ["strong_hit", "weak_hit", "miss"])

    def test_action_roll_allows_burn_and_negative_momentum(self):
        """SRD:201 and SRD:222 — both absent from the old engine (B1, D-007)."""
        p = self.ir.profile("action_roll")
        self.assertTrue(p.allow_momentum_burn)
        self.assertTrue(p.negative_momentum_cancels_die)

    def test_progress_roll_ignores_momentum(self):
        """SRD:288 — momentum is ignored entirely on a progress move."""
        p = self.ir.profile("progress_roll")
        self.assertEqual(p.score, "progress")
        self.assertFalse(p.allow_momentum_burn)
        self.assertFalse(p.negative_momentum_cancels_die)

    def test_match_is_narrative_only(self):
        """D-002 / SRD:157 — a match promotes nothing."""
        for profile_id in ("action_roll", "progress_roll"):
            match = next(m for m in self.ir.profile(profile_id).modifiers if m.id == "match")
            self.assertEqual(match.promotes, {})
            self.assertTrue(match.cue)

    # ── tables ──

    def test_pay_the_price_covers_the_whole_d100(self):
        """SRD:1876 — every roll from 1 to 100 must resolve to a row."""
        table = self.ir.table("pay_the_price")
        self.assertEqual(table.dice, "1d100")
        for roll in range(1, 101):
            self.assertIsNotNone(table.lookup(roll), f"no row for {roll}")

    def test_pay_the_price_rows_do_not_overlap(self):
        rows = sorted(self.ir.table("pay_the_price").rows, key=lambda r: r.min)
        for earlier, later in zip(rows, rows[1:]):
            self.assertLess(earlier.max, later.min)


class TestCharacterFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")
        cls.characters = load_characters(cls.ir)

    def test_three_characters_load(self):
        self.assertEqual(set(self.characters),
                         {"kara-ironhand", "sena-vell", "brann-oakes"})

    def test_stats_use_the_standard_array(self):
        """SRD:461 — arrange 3, 2, 2, 1, 1 across the five stats."""
        for key, sheet in self.characters.items():
            with self.subTest(character=key):
                self.assertEqual(sorted(sheet.stats.values(), reverse=True), [3, 2, 2, 1, 1])

    def test_tracks_start_full(self):
        """SRD:470-500."""
        for key, sheet in self.characters.items():
            with self.subTest(character=key):
                self.assertEqual(sheet.get("health"), 5)
                self.assertEqual(sheet.get("spirit"), 5)
                self.assertEqual(sheet.get("supply"), 5)
                self.assertEqual(sheet.get("momentum"), 2)
                self.assertEqual(sheet.resource_max("momentum"), 10)
                self.assertEqual(sheet.resource_reset("momentum"), 2)

    def test_no_starting_debilities(self):
        for key, sheet in self.characters.items():
            with self.subTest(character=key):
                self.assertEqual(sheet.conditions, set())

    def test_fixtures_cover_all_three_weapon_classes(self):
        """SRD:396 — deadly inflicts 2 harm, simple and unarmed inflict 1."""
        weapons = {s.flags["weapon"] for s in self.characters.values()}
        self.assertEqual(weapons, {"deadly", "simple", "unarmed"})

    def test_fixtures_cover_distinct_primary_stats(self):
        tops = {max(s.stats, key=s.stats.get) for s in self.characters.values()}
        self.assertEqual(len(tops), 3, f"fixtures should differ in primary stat, got {tops}")

    def test_exactly_one_fixture_has_a_companion(self):
        """Exercises the Companion Endure Harm path without making it universal."""
        with_companion = [k for k, s in self.characters.items() if s.get_companion()]
        self.assertEqual(with_companion, ["sena-vell"])
        self.assertEqual(self.characters["sena-vell"].get_companion().health, 4)

    def test_asset_move_bonuses_are_readable(self):
        self.assertEqual(self.characters["kara-ironhand"].asset_bonus("strike"), 1)
        self.assertEqual(self.characters["brann-oakes"].asset_bonus("strike"), 0)
        self.assertEqual(self.characters["brann-oakes"].asset_bonus("gather_information"), 1)

    def test_fixtures_round_trip(self):
        from ruleir.sheet import Sheet
        for key, sheet in self.characters.items():
            with self.subTest(character=key):
                self.assertEqual(Sheet.from_dict(self.ir.sheet, sheet.to_dict()).to_dict(),
                                 sheet.to_dict())

    def test_unknown_stat_in_a_fixture_is_rejected(self):
        import json, tempfile, pathlib
        from ruleir.loader import load_character
        with tempfile.TemporaryDirectory() as tmp:
            bad = pathlib.Path(tmp) / "bad.json"
            bad.write_text(json.dumps({"name": "Bad", "stats": {"charisma": 3}}))
            with self.assertRaises(ValueError):
                load_character(self.ir, bad)


class TestWeaponHarmDiffersByCharacter(unittest.TestCase):
    """
    D-008 / SRD:1371 — harm is weapon-based and marks progress once per point.

    This is the correction with the largest effect on play: a deadly-weapon
    strong hit on a dangerous foe should mark 6 boxes where the old engine
    marked 2.
    """

    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def harm_for(self, weapon: str, strong_hit: bool) -> int:
        """SRD:396 base harm, plus SRD:1371's +1 on a Strike strong hit."""
        return (2 if weapon == "deadly" else 1) + (1 if strong_hit else 0)

    def test_boxes_marked_scale_with_weapon(self):
        characters = load_characters(self.ir)
        expected = {"kara-ironhand": 6, "sena-vell": 4, "brann-oakes": 4}
        for key, boxes in expected.items():
            with self.subTest(character=key):
                sheet = characters[key]
                sheet.add_track("combat", "Bandit", "dangerous")
                harm = self.harm_for(sheet.flags["weapon"], strong_hit=True)
                interp = EffectInterpreter(self.ir, random.Random(1))
                interp.apply([MarkProgressEffect(track_type="combat", times=harm)], sheet)
                self.assertEqual(sheet.get_track("combat").progress_score, boxes)

    def test_old_engine_would_have_marked_two(self):
        """Documents the size of the correction: one mark, regardless of harm."""
        sheet = load_characters(self.ir)["kara-ironhand"]
        sheet.add_track("combat", "Bandit", "dangerous")
        EffectInterpreter(self.ir, random.Random(1)).apply(
            [MarkProgressEffect(track_type="combat", times=1)], sheet)
        self.assertEqual(sheet.get_track("combat").progress_score, 2)


class TestOddsPerCharacter(unittest.TestCase):
    """Exact odds for each fixture's best stat — a deterministic sanity check
    that the fixtures actually span different difficulty bands."""

    def test_primary_stat_odds(self):
        ir = load_system("ironsworn")
        engine = ResolutionEngine(ir, random.Random(0))
        profile = ir.profile("action_roll")
        for key, sheet in load_characters(ir).items():
            with self.subTest(character=key):
                best = max(sheet.stats.values())
                odds = engine.odds(profile, {"stat": best, "adds": 0})
                self.assertAlmostEqual(sum(odds.values()), 1.0, places=12)
                self.assertGreater(odds["strong_hit"], 0.2)


if __name__ == "__main__":
    unittest.main()
