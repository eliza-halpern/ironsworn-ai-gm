"""
Unit tests for the three newly wired utility features:

1. Snapshot undo (create_snapshot / load_snapshot with progress tracks)
   - Round-trip preserves progress_tracks
   - Round-trip preserves _next_vow_id
   - Snapshot is independent of post-snapshot mutations to tracks
   - load_snapshot restores tracks after removal
   - extra_data field on GameSnapshot

2. Oracle table rolls (get_oracle_table integration)
   - Random oracle roll from a table
   - Fallback for missing table
   - Action+theme oracle cue on miss
   - No oracle cue on hit

3. Rules search (search_rules integration)
   - search_rules returns matching move keys
   - get_move_text returns trigger text for matched keys
   - Empty query returns empty list
   - Unknown query returns empty list
"""

import random
import unittest
from unittest.mock import patch

from core_architecture import (
    GameSnapshot,
    OutcomeType,
    ResolutionResult,
    DieRoll,
)
from ironsworn_models import (
    IronswornCharacter,
    ProgressTrack,
    Rank,
    Condition,
)
from phase1_models import IronswornGameState
from phase1_rulebook import IronswornRulebook

import json
import tempfile
from pathlib import Path


def _default_character():
    return IronswornCharacter(
        name="TestHero",
        stats={"edge": 3, "heart": 2, "iron": 1, "shadow": 2, "wits": 1},
    )


MINIMAL_RULESET = {
    "moves": {
        "adventure": {
            "name": "Adventure Moves",
            "contents": {
                "face_danger": {
                    "name": "Face Danger",
                    "trigger": {
                        "text": "When you attempt something risky or react to an imminent threat.",
                    },
                },
                "secure_an_advantage": {
                    "name": "Secure an Advantage",
                    "trigger": {"text": "When you assess a situation..."},
                },
            },
        },
    },
    "oracles": {
        "action_and_theme": {
            "name": "Action and Theme",
            "contents": {
                "action": {
                    "name": "Action",
                    "rows": [
                        {"text": "Scheme"},
                        {"text": "Clash"},
                        {"text": "Weaken"},
                        {"text": "Create"},
                    ],
                },
                "theme": {
                    "name": "Theme",
                    "rows": [{"text": "Risk"}, {"text": "Wealth"}, {"text": "Power"}],
                },
            },
        },
    },
}


def _write_minimal_ruleset():
    f = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(MINIMAL_RULESET, f)
    f.close()
    return f.name


def _nonexistent_filepath():
    return str(Path(tempfile.gettempdir()) / "rpg_agent_nonexistent_test.json")


# =====================================================================
# 1. Snapshot Undo with Progress Tracks
# =====================================================================


class TestSnapshotWithProgressTracks(unittest.TestCase):
    def setUp(self):
        self.state = IronswornGameState(_default_character())

    def test_snapshot_preserves_progress_tracks(self):
        track = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, ticks=16, track_type="combat")
        self.state.set_track("combat", track)
        snapshot = self.state.create_snapshot()

        # Mutate after snapshot
        self.state.get_track("combat").ticks = 32
        self.assertEqual(self.state.get_track("combat").ticks, 32)

        # Restore
        self.state.load_snapshot(snapshot)
        self.assertEqual(self.state.get_track("combat").ticks, 16)

    def test_snapshot_preserves_multiple_tracks(self):
        combat = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, ticks=8, track_type="combat")
        vow = ProgressTrack(name="Iron Vow", rank=Rank.FORMIDABLE, ticks=20, track_type="vow")
        self.state.set_track("combat", combat)
        self.state.set_track("vow:1", vow)
        snapshot = self.state.create_snapshot()

        # Remove tracks after snapshot
        self.state.remove_track("combat")
        self.state.remove_track("vow:1")
        self.assertEqual(len(self.state.progress_tracks), 0)

        # Restore
        self.state.load_snapshot(snapshot)
        self.assertEqual(len(self.state.progress_tracks), 2)
        self.assertEqual(self.state.get_track("combat").name, "Foe")
        self.assertEqual(self.state.get_track("vow:1").name, "Iron Vow")
        self.assertEqual(self.state.get_track("vow:1").ticks, 20)

    def test_snapshot_preserves_next_vow_id(self):
        self.state.create_vow_key()  # vow:1
        self.state.create_vow_key()  # vow:2
        snapshot = self.state.create_snapshot()

        # Generate more keys after snapshot
        self.state.create_vow_key()  # vow:3
        self.assertEqual(self.state._next_vow_id, 3)

        # Restore
        self.state.load_snapshot(snapshot)
        self.assertEqual(self.state._next_vow_id, 2)
        # Next key should be vow:3 again
        self.assertEqual(self.state.create_vow_key(), "vow:3")

    def test_snapshot_restores_empty_tracks(self):
        snapshot = self.state.create_snapshot()

        # Add a track after snapshot
        track = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat")
        self.state.set_track("combat", track)
        self.assertEqual(len(self.state.progress_tracks), 1)

        # Restore to empty
        self.state.load_snapshot(snapshot)
        self.assertEqual(len(self.state.progress_tracks), 0)

    def test_snapshot_extra_data_field_exists(self):
        snapshot = self.state.create_snapshot()
        self.assertIsInstance(snapshot.extra_data, dict)
        self.assertIn("progress_tracks", snapshot.extra_data)
        self.assertIn("next_vow_id", snapshot.extra_data)

    def test_snapshot_tracks_are_deep_copy(self):
        track = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, ticks=8, track_type="combat")
        self.state.set_track("combat", track)
        snapshot = self.state.create_snapshot()

        # Mutate original track — should NOT affect snapshot
        track.ticks = 40
        self.state.load_snapshot(snapshot)
        self.assertEqual(self.state.get_track("combat").ticks, 8)

    def test_snapshot_with_debilities_and_resources(self):
        """Full integration: snapshot captures character state + tracks."""
        self.state.update_resource("health", -3)
        self.state.character.debilities.add(Condition.WOUNDED)
        track = ProgressTrack(name="Foe", rank=Rank.DANGEROUS, ticks=24, track_type="combat")
        self.state.set_track("combat", track)
        snapshot = self.state.create_snapshot()

        # Mutate everything
        self.state.update_resource("health", -2)
        self.state.character.debilities.add(Condition.SHAKEN)
        self.state.remove_track("combat")

        # Restore
        self.state.load_snapshot(snapshot)
        self.assertEqual(self.state.get_stat("health"), 2)
        self.assertIn(Condition.WOUNDED, self.state.character.debilities)
        self.assertNotIn(Condition.SHAKEN, self.state.character.debilities)
        self.assertEqual(self.state.get_track("combat").ticks, 24)

    def test_load_snapshot_backward_compat_no_extra_data(self):
        """Old snapshots without extra_data should still load (empty tracks)."""
        import datetime
        old_snapshot = GameSnapshot(
            timestamp=datetime.datetime.now().isoformat(),
            character_data=self.state.character.model_dump(),
            log_history=[],
            chat_history=[],
            # no extra_data — defaults to {}
        )
        self.state.set_track("combat", ProgressTrack(name="Foe", rank=Rank.DANGEROUS, track_type="combat"))
        self.state.load_snapshot(old_snapshot)
        # Tracks should be cleared since snapshot had no track data
        self.assertEqual(len(self.state.progress_tracks), 0)
        self.assertEqual(self.state._next_vow_id, 0)


# =====================================================================
# 2. Oracle Table Rolls
# =====================================================================


class TestOracleRoll(unittest.TestCase):
    def test_oracle_table_returns_list(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            table = book.get_oracle_table("action")
            self.assertIsInstance(table, list)
            self.assertEqual(len(table), 4)
            self.assertIn("Scheme", table)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_random_choice_from_oracle(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            table = book.get_oracle_table("action")
            roll = random.choice(table)
            self.assertIn(roll, ["Scheme", "Clash", "Weaken", "Create"])
        finally:
            Path(path).unlink(missing_ok=True)

    def test_missing_table_fallback(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            table = book.get_oracle_table("nonexistent")
            self.assertEqual(table, ["Table not found."])
        finally:
            Path(path).unlink(missing_ok=True)

    def test_oracle_tables_listed(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            tables = sorted(book.oracles_index.keys())
            self.assertIn("action", tables)
            self.assertIn("theme", tables)
        finally:
            Path(path).unlink(missing_ok=True)


class TestOracleMissCue(unittest.TestCase):
    """Test the action+theme oracle cue generated on misses."""

    def _make_miss_result(self):
        return ResolutionResult(
            outcome=OutcomeType.FAILURE,
            score=3,
            rolls=[
                DieRoll("d6", 2, "Action Die"),
                DieRoll("d10", 7, "Challenge Die 1"),
                DieRoll("d10", 9, "Challenge Die 2"),
            ],
            match_trigger=False,
            resource_updates={"momentum": -1},
            narrative_cues=[],
        )

    def _make_hit_result(self):
        return ResolutionResult(
            outcome=OutcomeType.SUCCESS,
            score=9,
            rolls=[
                DieRoll("d6", 6, "Action Die"),
                DieRoll("d10", 3, "Challenge Die 1"),
                DieRoll("d10", 4, "Challenge Die 2"),
            ],
            match_trigger=False,
            resource_updates={"momentum": 2},
            narrative_cues=[],
        )

    def test_miss_generates_oracle_hint(self):
        """Replicate the resolve_move oracle logic for a miss."""
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            result = self._make_miss_result()

            # Replicate the oracle cue logic from resolve_move
            if result.outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE):
                action_table = book.get_oracle_table("action")
                theme_table = book.get_oracle_table("theme")
                if action_table != ["Table not found."] and theme_table != ["Table not found."]:
                    oracle_hint = f"{random.choice(action_table)} + {random.choice(theme_table)}"
                    result.narrative_cues.append(f"Pay the Price oracle hint: {oracle_hint}")

            self.assertEqual(len(result.narrative_cues), 1)
            self.assertIn("Pay the Price", result.narrative_cues[0])
            # Should contain " + " separator
            self.assertIn(" + ", result.narrative_cues[0])
        finally:
            Path(path).unlink(missing_ok=True)

    def test_hit_does_not_generate_oracle_hint(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            result = self._make_hit_result()

            if result.outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE):
                action_table = book.get_oracle_table("action")
                theme_table = book.get_oracle_table("theme")
                if action_table != ["Table not found."] and theme_table != ["Table not found."]:
                    oracle_hint = f"{random.choice(action_table)} + {random.choice(theme_table)}"
                    result.narrative_cues.append(f"Pay the Price oracle hint: {oracle_hint}")

            self.assertEqual(result.narrative_cues, [])
        finally:
            Path(path).unlink(missing_ok=True)

    def test_critical_miss_generates_oracle_hint(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            result = self._make_miss_result()
            result.outcome = OutcomeType.CRITICAL_FAILURE
            result.match_trigger = True

            if result.outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE):
                action_table = book.get_oracle_table("action")
                theme_table = book.get_oracle_table("theme")
                if action_table != ["Table not found."] and theme_table != ["Table not found."]:
                    oracle_hint = f"{random.choice(action_table)} + {random.choice(theme_table)}"
                    result.narrative_cues.append(f"Pay the Price oracle hint: {oracle_hint}")

            self.assertTrue(any("Pay the Price" in c for c in result.narrative_cues))
        finally:
            Path(path).unlink(missing_ok=True)

    def test_no_oracle_hint_when_tables_missing(self):
        """When oracle tables are not loaded, no hint is generated."""
        book = IronswornRulebook(filepath=_nonexistent_filepath())
        result = self._make_miss_result()

        if result.outcome in (OutcomeType.FAILURE, OutcomeType.CRITICAL_FAILURE):
            action_table = book.get_oracle_table("action")
            theme_table = book.get_oracle_table("theme")
            if action_table != ["Table not found."] and theme_table != ["Table not found."]:
                oracle_hint = f"{random.choice(action_table)} + {random.choice(theme_table)}"
                result.narrative_cues.append(f"Pay the Price oracle hint: {oracle_hint}")

        self.assertEqual(result.narrative_cues, [])


# =====================================================================
# 3. Rules Search
# =====================================================================


class TestRulesSearch(unittest.TestCase):
    def test_search_finds_matching_move(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            matches = book.search_rules("danger")
            self.assertTrue(any("face_danger" in m for m in matches))
        finally:
            Path(path).unlink(missing_ok=True)

    def test_search_finds_advantage(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            matches = book.search_rules("advantage")
            self.assertTrue(any("secure_an_advantage" in m for m in matches))
        finally:
            Path(path).unlink(missing_ok=True)

    def test_search_no_match_returns_empty(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            matches = book.search_rules("xyznonexistent")
            self.assertEqual(matches, [])
        finally:
            Path(path).unlink(missing_ok=True)

    def test_search_case_insensitive(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            lower = book.search_rules("danger")
            upper = book.search_rules("DANGER")
            self.assertEqual(set(lower), set(upper))
        finally:
            Path(path).unlink(missing_ok=True)

    def test_get_move_text_for_search_result(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            matches = book.search_rules("danger")
            self.assertTrue(len(matches) > 0)
            text = book.get_move_text(matches[0])
            self.assertIn("risky", text.lower())
        finally:
            Path(path).unlink(missing_ok=True)

    def test_empty_rulebook_search(self):
        book = IronswornRulebook(filepath=_nonexistent_filepath())
        matches = book.search_rules("anything")
        self.assertEqual(matches, [])

    def test_search_returns_list_of_strings(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            matches = book.search_rules("face")
            self.assertIsInstance(matches, list)
            self.assertTrue(all(isinstance(m, str) for m in matches))
        finally:
            Path(path).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
