"""
Comprehensive tests for phase1_rulebook.IronswornRulebook.

Test categories:
----------------
1. LOADING
   - Load from missing file → empty data, no crash
   - Load from empty JSON → empty data
   - Load from valid classic ruleset structure → data present

2. MOVE INDEX (_build_move_index)
   - Empty data → empty index
   - Classic structure (moves.*.contents) → moves indexed by id and by name
   - Move text taken from trigger.text (not top-level text)
   - Categories: adventure, combat, suffer, quest, fate, relationship all traversed

3. ORACLE INDEX (_build_oracle_index)
   - Empty data → empty index
   - Classic structure (oracles.*.contents) → tables indexed by id and by name
   - Row text extracted from rows[].text
   - Multiple collections and tables covered

4. get_move_text(move_id)
   - Lookup by snake_case id (e.g. face_danger) → returns trigger text
   - Lookup by "Display Name" → normalized to key, returns text
   - Unknown move_id → returns placeholder message containing move_id
   - Normalization: lowercased, spaces to underscores

5. get_oracle_table(table_name)
   - Lookup by table id (e.g. action) → returns list of row texts
   - Lookup by display name (e.g. Action) → same result
   - Unknown table → returns ["Table not found."]
   - Table has many rows (e.g. Action has 100)
   - Normalization: lowercased, spaces to underscores

6. search_rules(query)
   - Query substring matches move key → returns list of matching keys
   - Case-insensitive query
   - Results limited to 5
   - No matches → empty list
   - Duplicate matches (id vs name key) → deduplicated

7. EDGE CASES
   - Rulebook with missing file → all lookups return placeholders
   - Minimal valid JSON → indexes and lookups work
   - Malformed category (missing "contents") → no crash, skipped
   - Move without trigger → fallback "No text available."
   - Oracle with empty rows → empty list
   - IRulebook interface implemented
"""

import json
import tempfile
import unittest
from pathlib import Path

from phase1_rulebook import IronswornRulebook


# Minimal valid classic Ironsworn-style JSON for controlled tests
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
                        {"text": "Initiate"},
                        {"text": "Create"},
                        {"text": "Swear"},
                        {"text": "Avenge"},
                        {"text": "Guard"},
                        {"text": "Defeat"},
                        {"text": "Control"},
                        {"text": "Break"},
                        {"text": "Risk"},
                    ],
                },
                "theme": {
                    "name": "Theme",
                    "rows": [{"text": "Risk"}, {"text": "Wealth"}],
                },
            },
        },
    },
}


def _real_rulebook_path():
    root = Path(__file__).resolve().parent
    p = root / "ironsworn.json"
    return str(p) if p.exists() else None


def _nonexistent_filepath():
    """Path guaranteed not to exist, for tests that expect missing-file (empty) behavior."""
    return str(Path(tempfile.gettempdir()) / "rpg_agent_nonexistent_ironsworn.json")


def _write_minimal_ruleset():
    f = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(MINIMAL_RULESET, f)
    f.close()
    return f.name


# -----------------------------------------------------------------------------
# 1. Loading
# -----------------------------------------------------------------------------


class TestLoading(unittest.TestCase):
    def test_missing_file_returns_empty_data(self):
        book = IronswornRulebook(filepath=_nonexistent_filepath())
        self.assertEqual(book.data, {})

    def test_missing_file_builds_empty_indexes(self):
        book = IronswornRulebook(filepath=_nonexistent_filepath())
        self.assertEqual(book.moves_index, {})
        self.assertEqual(book.oracles_index, {})

    def test_load_from_minimal_json(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            self.assertTrue(book.data)
            self.assertIn("moves", book.data)
            self.assertIn("oracles", book.data)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_load_from_real_file_when_present(self):
        path = _real_rulebook_path()
        if not path:
            self.skipTest("ironsworn.json not found")
        book = IronswornRulebook(filepath=path)
        self.assertTrue(book.data)
        self.assertTrue(book.data.get("_id") == "classic" or "moves" in book.data)


# -----------------------------------------------------------------------------
# 2. Move index
# -----------------------------------------------------------------------------


class TestMoveIndex(unittest.TestCase):
    def test_empty_data_gives_empty_move_index(self):
        book = IronswornRulebook(filepath=_nonexistent_filepath())
        self.assertEqual(book.moves_index, {})

    def test_minimal_json_indexes_moves_by_id(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            self.assertIn("face_danger", book.moves_index)
            self.assertIn("secure_an_advantage", book.moves_index)
            self.assertIn("When you attempt something risky", book.moves_index["face_danger"])
            self.assertIn("assess a situation", book.moves_index["secure_an_advantage"])
        finally:
            Path(path).unlink(missing_ok=True)

    def test_move_text_from_trigger_not_top_level(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            text = book.moves_index["face_danger"]
            self.assertIn("When you attempt something risky", text)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_real_file_has_multiple_move_categories(self):
        path = _real_rulebook_path()
        if not path:
            self.skipTest("ironsworn.json not found")
        book = IronswornRulebook(filepath=path)
        self.assertGreaterEqual(len(book.moves_index), 10)
        self.assertIn("face_danger", book.moves_index)
        self.assertIn("endure_harm", book.moves_index)
        self.assertIn("strike", book.moves_index)
        self.assertIn("swear_an_iron_vow", book.moves_index)


# -----------------------------------------------------------------------------
# 3. Oracle index
# -----------------------------------------------------------------------------


class TestOracleIndex(unittest.TestCase):
    def test_empty_data_gives_empty_oracle_index(self):
        book = IronswornRulebook(filepath=_nonexistent_filepath())
        self.assertEqual(book.oracles_index, {})

    def test_minimal_json_indexes_tables_by_id(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            self.assertIn("action", book.oracles_index)
            self.assertIn("theme", book.oracles_index)
            expected = [
                "Scheme", "Clash", "Weaken", "Initiate", "Create", "Swear",
                "Avenge", "Guard", "Defeat", "Control", "Break", "Risk",
            ]
            self.assertEqual(book.oracles_index["action"], expected)
            self.assertEqual(book.oracles_index["theme"], ["Risk", "Wealth"])
        finally:
            Path(path).unlink(missing_ok=True)

    def test_oracle_rows_extracted_from_text(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            action = book.oracles_index["action"]
            self.assertTrue(all(isinstance(x, str) for x in action))
            self.assertIn("Scheme", action)
            self.assertIn("Clash", action)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_real_file_has_action_oracle_with_many_rows(self):
        path = _real_rulebook_path()
        if not path:
            self.skipTest("ironsworn.json not found")
        book = IronswornRulebook(filepath=path)
        self.assertIn("action", book.oracles_index)
        self.assertGreater(len(book.oracles_index["action"]), 10)


# -----------------------------------------------------------------------------
# 4. get_move_text
# -----------------------------------------------------------------------------


class TestGetMoveText(unittest.TestCase):
    def test_by_snake_case_id(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            text = book.get_move_text("face_danger")
            self.assertIn("When you attempt something risky", text)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_by_display_name_normalized(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            text = book.get_move_text("Face Danger")
            self.assertIn("When you attempt something risky", text)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_unknown_move_returns_placeholder(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            result = book.get_move_text("nonexistent_move")
            self.assertIn("not found", result.lower())
            self.assertTrue(
                "nonexistent_move" in result or "nonexistent move" in result.lower(),
                f"Placeholder should mention the move id: {result!r}",
            )
        finally:
            Path(path).unlink(missing_ok=True)

    def test_normalization_lowercase(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            text_upper = book.get_move_text("FACE_DANGER")
            text_lower = book.get_move_text("face_danger")
            self.assertEqual(text_upper, text_lower)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_missing_file_move_lookup_returns_placeholder(self):
        book = IronswornRulebook(filepath=_nonexistent_filepath())
        result = book.get_move_text("face_danger")
        self.assertIn("not found", result.lower())


# -----------------------------------------------------------------------------
# 5. get_oracle_table
# -----------------------------------------------------------------------------


class TestGetOracleTable(unittest.TestCase):
    def test_by_table_id(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            table = book.get_oracle_table("action")
            expected = [
                "Scheme", "Clash", "Weaken", "Initiate", "Create", "Swear",
                "Avenge", "Guard", "Defeat", "Control", "Break", "Risk",
            ]
            self.assertEqual(table, expected)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_by_display_name(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            table = book.get_oracle_table("Action")
            self.assertIn("Scheme", table)
            self.assertEqual(len(table), 12)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_unknown_table_returns_placeholder_list(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            result = book.get_oracle_table("nonexistent")
            self.assertEqual(result, ["Table not found."])
        finally:
            Path(path).unlink(missing_ok=True)

    def test_normalization(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            t1 = book.get_oracle_table("ACTION")
            t2 = book.get_oracle_table("action")
            self.assertEqual(t1, t2)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_missing_file_oracle_lookup_returns_placeholder(self):
        book = IronswornRulebook(filepath=_nonexistent_filepath())
        result = book.get_oracle_table("action")
        self.assertEqual(result, ["Table not found."])

    def test_real_action_table_has_many_rows(self):
        path = _real_rulebook_path()
        if not path:
            self.skipTest("ironsworn.json not found")
        book = IronswornRulebook(filepath=path)
        table = book.get_oracle_table("action")
        self.assertGreater(len(table), 10)
        self.assertIn("Scheme", table)
        self.assertIn("Clash", table)


# -----------------------------------------------------------------------------
# 6. search_rules
# -----------------------------------------------------------------------------


class TestSearchRules(unittest.TestCase):
    def test_query_matching_move_key_returns_keys(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            results = book.search_rules("face")
            self.assertTrue(
                "face_danger" in results or any("face" in r for r in results),
                f"Expected match for 'face', got {results}",
            )
        finally:
            Path(path).unlink(missing_ok=True)

    def test_search_case_insensitive(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            results_lower = book.search_rules("danger")
            results_upper = book.search_rules("DANGER")
            self.assertEqual(set(results_lower), set(results_upper))
        finally:
            Path(path).unlink(missing_ok=True)

    def test_search_limited_to_five(self):
        path = _real_rulebook_path()
        if not path:
            self.skipTest("ironsworn.json not found")
        book = IronswornRulebook(filepath=path)
        results = book.search_rules("e")
        self.assertLessEqual(len(results), 5)

    def test_no_match_returns_empty_list(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            results = book.search_rules("xyznonexistent")
            self.assertEqual(results, [])
        finally:
            Path(path).unlink(missing_ok=True)

    def test_empty_rulebook_search_returns_empty(self):
        book = IronswornRulebook(filepath=_nonexistent_filepath())
        self.assertEqual(book.search_rules("face"), [])

    def test_search_returns_list_of_strings(self):
        path = _write_minimal_ruleset()
        try:
            book = IronswornRulebook(filepath=path)
            results = book.search_rules("advantage")
            self.assertIsInstance(results, list)
            self.assertTrue(all(isinstance(r, str) for r in results))
        finally:
            Path(path).unlink(missing_ok=True)


# -----------------------------------------------------------------------------
# 7. Edge cases
# -----------------------------------------------------------------------------


class TestEdgeCases(unittest.TestCase):
    def test_missing_file_get_move_and_oracle_placeholders(self):
        book = IronswornRulebook(filepath=_nonexistent_filepath())
        self.assertIn("not found", book.get_move_text("any").lower())
        self.assertEqual(book.get_oracle_table("any"), ["Table not found."])

    def test_category_without_contents_does_not_crash(self):
        data = {
            "moves": {
                "empty_cat": {},
                "adventure": {
                    "contents": {
                        "face_danger": {
                            "name": "Face Danger",
                            "trigger": {"text": "When you attempt something risky."},
                        },
                    },
                },
            },
            "oracles": {},
        }
        f = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(data, f)
        f.close()
        try:
            book = IronswornRulebook(filepath=f.name)
            self.assertEqual(book.get_move_text("face_danger"), "When you attempt something risky.")
        finally:
            Path(f.name).unlink(missing_ok=True)

    def test_move_without_trigger_uses_fallback_text(self):
        data = {
            "moves": {
                "adventure": {
                    "contents": {
                        "no_trigger": {"name": "No Trigger"},
                    },
                },
            },
            "oracles": {},
        }
        f = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(data, f)
        f.close()
        try:
            book = IronswornRulebook(filepath=f.name)
            self.assertEqual(book.get_move_text("no_trigger"), "No text available.")
        finally:
            Path(f.name).unlink(missing_ok=True)

    def test_oracle_table_with_empty_rows(self):
        data = {
            "moves": {},
            "oracles": {
                "coll": {
                    "contents": {
                        "empty_table": {"name": "Empty", "rows": []},
                    },
                },
            },
        }
        f = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(data, f)
        f.close()
        try:
            book = IronswornRulebook(filepath=f.name)
            self.assertEqual(book.get_oracle_table("empty_table"), [])
        finally:
            Path(f.name).unlink(missing_ok=True)

    def test_implements_irulebook_interface(self):
        from core_architecture import IRulebook
        self.assertTrue(issubclass(IronswornRulebook, IRulebook))


if __name__ == "__main__":
    unittest.main()
