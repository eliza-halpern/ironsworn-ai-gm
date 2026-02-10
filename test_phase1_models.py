"""
Unit tests for phase1_models.IronswornGameState.

Test categories:
----------------
1. get_stat
   - Core stats (edge, heart, iron, shadow, wits) return correct values
   - Track stats (health, spirit, supply) return .current
   - Momentum returns .current
   - Bonds returns raw tick value
   - Unknown key returns 0
   - Case-insensitive lookup

2. update_resource
   - Momentum: positive delta, negative delta, clamped to [-6, 10]
   - Health: positive delta, negative delta, clamped to [0, 5]
   - Spirit: positive delta, negative delta, clamped to [0, 5]
   - Supply: positive delta, negative delta, clamped to [0, 5]
   - Unknown resource returns 0

3. Progress track management
   - set_track / get_track round-trip
   - get_track returns None for missing type
   - remove_track returns and removes
   - remove_track on missing type returns None
   - Multiple track types coexist

4. Snapshot (create_snapshot / load_snapshot)
   - Round-trip preserves character data
   - Round-trip preserves log_history
   - Round-trip preserves chat_history
   - Snapshot is a deep copy (mutations don't bleed)

5. get_active_assets
   - Empty assets returns empty list
   - Assets are returned as dicts

6. Chat / log history
   - Starts empty
   - Append and retrieve
"""

import unittest
from ironsworn_models import IronswornCharacter, ProgressTrack, Rank, Asset
from phase1_models import IronswornGameState


def _default_character():
    """Creates a character with known stats for deterministic testing."""
    return IronswornCharacter(
        name="TestHero",
        stats={"edge": 3, "heart": 2, "iron": 1, "shadow": 2, "wits": 1},
    )


class TestGetStat(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())

    def test_core_stat_edge(self):
        self.assertEqual(self.state.get_stat("edge"), 3)

    def test_core_stat_heart(self):
        self.assertEqual(self.state.get_stat("heart"), 2)

    def test_core_stat_iron(self):
        self.assertEqual(self.state.get_stat("iron"), 1)

    def test_core_stat_shadow(self):
        self.assertEqual(self.state.get_stat("shadow"), 2)

    def test_core_stat_wits(self):
        self.assertEqual(self.state.get_stat("wits"), 1)

    def test_health_returns_current(self):
        self.assertEqual(self.state.get_stat("health"), 5)

    def test_spirit_returns_current(self):
        self.assertEqual(self.state.get_stat("spirit"), 5)

    def test_supply_returns_current(self):
        self.assertEqual(self.state.get_stat("supply"), 5)

    def test_momentum_returns_current(self):
        self.assertEqual(self.state.get_stat("momentum"), 2)

    def test_bonds_returns_value(self):
        self.assertEqual(self.state.get_stat("bonds"), 0)

    def test_unknown_key_returns_zero(self):
        self.assertEqual(self.state.get_stat("nonexistent"), 0)

    def test_case_insensitive(self):
        self.assertEqual(self.state.get_stat("EDGE"), 3)
        self.assertEqual(self.state.get_stat("Health"), 5)


class TestUpdateResource(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())

    # --- Momentum ---

    def test_momentum_positive_delta(self):
        result = self.state.update_resource("momentum", 3)
        self.assertEqual(result, 5)  # 2 + 3
        self.assertEqual(self.state.get_stat("momentum"), 5)

    def test_momentum_negative_delta(self):
        result = self.state.update_resource("momentum", -1)
        self.assertEqual(result, 1)  # 2 - 1
        self.assertEqual(self.state.get_stat("momentum"), 1)

    def test_momentum_clamped_at_max(self):
        result = self.state.update_resource("momentum", 20)
        self.assertEqual(result, 10)

    def test_momentum_clamped_at_min(self):
        result = self.state.update_resource("momentum", -20)
        self.assertEqual(result, -6)

    # --- Health ---

    def test_health_negative_delta(self):
        result = self.state.update_resource("health", -2)
        self.assertEqual(result, 3)  # 5 - 2
        self.assertEqual(self.state.get_stat("health"), 3)

    def test_health_positive_delta(self):
        self.state.update_resource("health", -3)  # drop to 2
        result = self.state.update_resource("health", 1)
        self.assertEqual(result, 3)  # 2 + 1

    def test_health_clamped_at_zero(self):
        result = self.state.update_resource("health", -10)
        self.assertEqual(result, 0)

    def test_health_clamped_at_max(self):
        result = self.state.update_resource("health", 10)
        self.assertEqual(result, 5)

    # --- Spirit ---

    def test_spirit_negative_delta(self):
        result = self.state.update_resource("spirit", -2)
        self.assertEqual(result, 3)  # 5 - 2
        self.assertEqual(self.state.get_stat("spirit"), 3)

    def test_spirit_positive_delta(self):
        self.state.update_resource("spirit", -4)  # drop to 1
        result = self.state.update_resource("spirit", 2)
        self.assertEqual(result, 3)  # 1 + 2

    def test_spirit_clamped_at_zero(self):
        result = self.state.update_resource("spirit", -10)
        self.assertEqual(result, 0)

    def test_spirit_clamped_at_max(self):
        result = self.state.update_resource("spirit", 10)
        self.assertEqual(result, 5)

    # --- Supply ---

    def test_supply_negative_delta(self):
        result = self.state.update_resource("supply", -3)
        self.assertEqual(result, 2)  # 5 - 3
        self.assertEqual(self.state.get_stat("supply"), 2)

    def test_supply_clamped_at_zero(self):
        result = self.state.update_resource("supply", -10)
        self.assertEqual(result, 0)

    def test_supply_clamped_at_max(self):
        result = self.state.update_resource("supply", 10)
        self.assertEqual(result, 5)

    # --- Unknown ---

    def test_unknown_resource_returns_zero(self):
        result = self.state.update_resource("xp", 5)
        self.assertEqual(result, 0)

    # --- Case insensitive ---

    def test_case_insensitive(self):
        result = self.state.update_resource("HEALTH", -1)
        self.assertEqual(result, 4)


class TestProgressTracks(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())

    def test_get_track_missing_returns_none(self):
        self.assertIsNone(self.state.get_track("combat"))

    def test_set_and_get_track(self):
        track = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        self.state.set_track("combat", "Foe", track)
        retrieved = self.state.get_track("combat")
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.name, "Foe")

    def test_get_track_by_name(self):
        track = ProgressTrack(name="Goblin", rank=Rank.DANGEROUS, track_type="combat")
        self.state.set_track("combat", "Goblin", track)
        retrieved = self.state.get_track("combat", "Goblin")
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.name, "Goblin")

    def test_remove_track(self):
        track = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        self.state.set_track("combat", "Foe", track)
        removed = self.state.remove_track("combat", "Foe")
        self.assertEqual(removed.name, "Foe")
        self.assertIsNone(self.state.get_track("combat"))

    def test_remove_singleton_track_no_name(self):
        track = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        self.state.set_track("combat", "Foe", track)
        removed = self.state.remove_track("combat")
        self.assertEqual(removed.name, "Foe")
        self.assertIsNone(self.state.get_track("combat"))

    def test_remove_missing_track_returns_none(self):
        self.assertIsNone(self.state.remove_track("combat"))

    def test_multiple_track_types(self):
        combat = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        journey = ProgressTrack(name="Journey", rank=Rank.FORMIDABLE, track_type="journey")
        self.state.set_track("combat", "Foe", combat)
        self.state.set_track("journey", "Journey", journey)
        self.assertEqual(self.state.get_track("combat").name, "Foe")
        self.assertEqual(self.state.get_track("journey").name, "Journey")

    def test_set_track_replaces_existing(self):
        t1 = ProgressTrack(name="Bandit", rank=Rank.DANGEROUS, track_type="combat")
        t2 = ProgressTrack(name="Dragon", rank=Rank.EXTREME, track_type="combat")
        self.state.set_track("combat", "Bandit", t1)
        self.state.set_track("combat", "Dragon", t2)
        # Two combat tracks now coexist
        self.assertEqual(self.state.get_track("combat", "Dragon").name, "Dragon")
        self.assertEqual(self.state.get_track("combat", "Bandit").name, "Bandit")

    def test_multiple_combat_tracks(self):
        """Multiple concurrent combat tracks (Goblin + Wolf)."""
        g = ProgressTrack(name="Goblin", rank=Rank.DANGEROUS, ticks=16, track_type="combat")
        w = ProgressTrack(name="Wolf", rank=Rank.TROUBLESOME, ticks=8, track_type="combat")
        self.state.set_track("combat", "Goblin", g)
        self.state.set_track("combat", "Wolf", w)
        self.assertEqual(self.state.get_track("combat", "Goblin").name, "Goblin")
        self.assertEqual(self.state.get_track("combat", "Wolf").name, "Wolf")
        # Smart default returns highest ticks
        self.assertEqual(self.state.get_track("combat").name, "Goblin")


class TestMultiVowTracks(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())

    def test_multiple_vows_coexist(self):
        v1 = ProgressTrack(name="Protect Village", rank=Rank.DANGEROUS, track_type="vow")
        v2 = ProgressTrack(name="Slay the Beast", rank=Rank.FORMIDABLE, track_type="vow")
        self.state.set_track("vow", "Protect Village", v1)
        self.state.set_track("vow", "Slay the Beast", v2)
        self.assertEqual(self.state.get_track("vow", "Protect Village").name, "Protect Village")
        self.assertEqual(self.state.get_track("vow", "Slay the Beast").name, "Slay the Beast")

    def test_find_tracks_by_type_returns_all_vows(self):
        v1 = ProgressTrack(name="Vow A", rank=Rank.DANGEROUS, track_type="vow")
        v2 = ProgressTrack(name="Vow B", rank=Rank.EPIC, track_type="vow")
        combat = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        self.state.set_track("vow", "Vow A", v1)
        self.state.set_track("vow", "Vow B", v2)
        self.state.set_track("combat", "Foe", combat)
        vows = self.state.find_tracks_by_type("vow")
        self.assertEqual(len(vows), 2)
        self.assertIn("Vow A", vows)
        self.assertIn("Vow B", vows)

    def test_find_tracks_by_type_excludes_other_types(self):
        v1 = ProgressTrack(name="Vow A", rank=Rank.DANGEROUS, track_type="vow")
        combat = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        self.state.set_track("vow", "Vow A", v1)
        self.state.set_track("combat", "Foe", combat)
        combats = self.state.find_tracks_by_type("combat")
        self.assertEqual(len(combats), 1)
        self.assertIn("Foe", combats)

    def test_find_tracks_by_type_empty(self):
        self.assertEqual(self.state.find_tracks_by_type("vow"), {})

    def test_find_best_track_returns_highest_progress(self):
        v1 = ProgressTrack(name="Low", rank=Rank.DANGEROUS, ticks=8, track_type="vow")
        v2 = ProgressTrack(name="High", rank=Rank.DANGEROUS, ticks=32, track_type="vow")
        v3 = ProgressTrack(name="Mid", rank=Rank.DANGEROUS, ticks=16, track_type="vow")
        self.state.set_track("vow", "Low", v1)
        self.state.set_track("vow", "High", v2)
        self.state.set_track("vow", "Mid", v3)
        best = self.state.find_best_track("vow")
        self.assertIsNotNone(best)
        name, track = best
        self.assertEqual(name, "High")
        self.assertEqual(track.name, "High")

    def test_find_best_track_single_track(self):
        combat = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, ticks=16, track_type="combat")
        self.state.set_track("combat", "Foe", combat)
        best = self.state.find_best_track("combat")
        self.assertIsNotNone(best)
        name, track = best
        self.assertEqual(name, "Foe")
        self.assertEqual(track.name, "Foe")

    def test_find_best_track_none_when_empty(self):
        self.assertIsNone(self.state.find_best_track("vow"))

    def test_remove_specific_vow_leaves_others(self):
        v1 = ProgressTrack(name="Vow A", rank=Rank.DANGEROUS, track_type="vow")
        v2 = ProgressTrack(name="Vow B", rank=Rank.EPIC, track_type="vow")
        self.state.set_track("vow", "Vow A", v1)
        self.state.set_track("vow", "Vow B", v2)
        removed = self.state.remove_track("vow", "Vow A")
        self.assertEqual(removed.name, "Vow A")
        self.assertIsNone(self.state.get_track("vow", "Vow A"))
        self.assertIsNotNone(self.state.get_track("vow", "Vow B"))

    def test_vows_show_in_status_iteration(self):
        """All vow tracks appear when iterating progress_tracks (like the status command)."""
        v1 = ProgressTrack(name="Vow A", rank=Rank.DANGEROUS, track_type="vow")
        v2 = ProgressTrack(name="Vow B", rank=Rank.EPIC, track_type="vow")
        self.state.set_track("vow", "Vow A", v1)
        self.state.set_track("vow", "Vow B", v2)
        # Nested structure: progress_tracks["vow"] = {"Vow A": ..., "Vow B": ...}
        vow_bucket = self.state.progress_tracks.get("vow", {})
        names = [t.name for t in vow_bucket.values()]
        self.assertIn("Vow A", names)
        self.assertIn("Vow B", names)

    def test_has_tracks(self):
        self.assertFalse(self.state.has_tracks("combat"))
        track = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        self.state.set_track("combat", "Foe", track)
        self.assertTrue(self.state.has_tracks("combat"))


class TestSnapshot(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())

    def test_round_trip_preserves_character(self):
        self.state.update_resource("health", -2)
        snapshot = self.state.create_snapshot()
        # Mutate state after snapshot
        self.state.update_resource("health", -2)
        self.assertEqual(self.state.get_stat("health"), 1)
        # Restore
        self.state.load_snapshot(snapshot)
        self.assertEqual(self.state.get_stat("health"), 3)

    def test_round_trip_preserves_log_history(self):
        self.state.log_history.append("Action: attack -> Success")
        snapshot = self.state.create_snapshot()
        self.state.log_history.append("extra")
        self.state.load_snapshot(snapshot)
        self.assertEqual(self.state.log_history, ["Action: attack -> Success"])

    def test_round_trip_preserves_chat_history(self):
        self.state.chat_history.append({"role": "user", "content": "hello"})
        snapshot = self.state.create_snapshot()
        self.state.chat_history.append({"role": "assistant", "content": "hi"})
        self.state.load_snapshot(snapshot)
        self.assertEqual(len(self.state.chat_history), 1)
        self.assertEqual(self.state.chat_history[0]["content"], "hello")

    def test_snapshot_is_deep_copy(self):
        self.state.log_history.append("turn 1")
        snapshot = self.state.create_snapshot()
        # Mutate original — should not affect snapshot
        self.state.log_history.append("turn 2")
        self.assertEqual(len(snapshot.log_history), 1)

    def test_snapshot_has_timestamp(self):
        snapshot = self.state.create_snapshot()
        self.assertIsInstance(snapshot.timestamp, str)
        self.assertGreater(len(snapshot.timestamp), 0)


class TestGetActiveAssets(unittest.TestCase):
    def test_empty_assets(self):
        state = IronswornGameState(_default_character())
        self.assertEqual(state.get_active_assets(), [])

    def test_assets_returned_as_dicts(self):
        char = _default_character()
        char.assets.append(
            Asset(name="Pathfinder", category="Path", abilities=["Scout ahead"])
        )
        state = IronswornGameState(char)
        assets = state.get_active_assets()
        self.assertEqual(len(assets), 1)
        self.assertIsInstance(assets[0], dict)
        self.assertEqual(assets[0]["name"], "Pathfinder")


class TestHistories(unittest.TestCase):
    def test_log_history_starts_empty(self):
        state = IronswornGameState(_default_character())
        self.assertEqual(state.log_history, [])

    def test_chat_history_starts_empty(self):
        state = IronswornGameState(_default_character())
        self.assertEqual(state.chat_history, [])

    def test_append_log(self):
        state = IronswornGameState(_default_character())
        state.log_history.append("turn 1")
        self.assertEqual(len(state.log_history), 1)

    def test_append_chat(self):
        state = IronswornGameState(_default_character())
        state.chat_history.append({"role": "user", "content": "hello"})
        self.assertEqual(len(state.chat_history), 1)


if __name__ == "__main__":
    unittest.main()
