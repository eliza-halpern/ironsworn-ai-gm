"""
Unit tests for phase1_logger.JSONLInteractionLogger.

Test categories:
----------------
1. log_turn
   - Creates file and writes a JSON line
   - Entry contains all expected fields (timestamp, session_id, turn, type, input,
     move_id, proposal, result, narrative)
   - Proposal fields captured correctly
   - Result fields captured correctly (outcome, rolls, match, formula, resource_updates)
   - Turn number increments

2. log_narrative
   - Writes a narrative-only entry
   - Entry type is "narrative"
   - Response can be None

3. File behavior
   - Multiple entries append to same file
   - Each line is valid JSON
   - Session ID stored in every entry

4. Interface compliance
   - Implements IInteractionLogger
"""

import json
import tempfile
import unittest
from pathlib import Path

from core_architecture import (
    ActionProposal,
    ResolutionResult,
    OutcomeType,
    DieRoll,
    IInteractionLogger,
)
from phase1_logger import JSONLInteractionLogger


def _sample_proposal():
    return ActionProposal(
        move_id="strike",
        move_name="Strike",
        stat_to_roll="iron",
        base_value=3,
        adds=0,
        risk_level="Risky (Strong Hit 35% / Weak Hit 30% / Miss 35%)",
        reasoning="Auto-selected highest stat (iron) for strike.",
    )


def _sample_result():
    return ResolutionResult(
        outcome=OutcomeType.SUCCESS,
        score=7,
        rolls=[
            DieRoll("d6", 4, "Action Die"),
            DieRoll("d10", 3, "Challenge Die 1"),
            DieRoll("d10", 5, "Challenge Die 2"),
        ],
        match_trigger=False,
        resource_updates={"momentum": 2},
        raw_formula="d6(4) + iron(3) + adds(0) vs 3, 5",
    )


class TestLogTurn(unittest.TestCase):
    def setUp(self):
        self.tmpfile = tempfile.NamedTemporaryFile(
            mode="w", suffix=".jsonl", delete=False
        )
        self.tmpfile.close()
        self.logger = JSONLInteractionLogger(
            filepath=self.tmpfile.name, session_id="test-session-123"
        )

    def tearDown(self):
        Path(self.tmpfile.name).unlink(missing_ok=True)

    def test_creates_file_and_writes_line(self):
        self.logger.log_turn("I attack", _sample_proposal(), _sample_result(), "The blade strikes true.")
        content = Path(self.tmpfile.name).read_text()
        self.assertGreater(len(content.strip()), 0)

    def test_entry_is_valid_json(self):
        self.logger.log_turn("I attack", _sample_proposal(), _sample_result(), "Story.")
        line = Path(self.tmpfile.name).read_text().strip()
        entry = json.loads(line)
        self.assertIsInstance(entry, dict)

    def test_entry_has_expected_fields(self):
        self.logger.log_turn("I attack", _sample_proposal(), _sample_result(), "Story.")
        entry = json.loads(Path(self.tmpfile.name).read_text().strip())
        self.assertIn("timestamp", entry)
        self.assertIn("session_id", entry)
        self.assertIn("turn", entry)
        self.assertIn("type", entry)
        self.assertIn("input", entry)
        self.assertIn("move_id", entry)
        self.assertIn("proposal", entry)
        self.assertIn("result", entry)
        self.assertIn("narrative", entry)

    def test_entry_type_is_move(self):
        self.logger.log_turn("I attack", _sample_proposal(), _sample_result(), "Story.")
        entry = json.loads(Path(self.tmpfile.name).read_text().strip())
        self.assertEqual(entry["type"], "move")

    def test_session_id_stored(self):
        self.logger.log_turn("I attack", _sample_proposal(), _sample_result(), "Story.")
        entry = json.loads(Path(self.tmpfile.name).read_text().strip())
        self.assertEqual(entry["session_id"], "test-session-123")

    def test_input_stored(self):
        self.logger.log_turn("I swing my sword", _sample_proposal(), _sample_result(), "Story.")
        entry = json.loads(Path(self.tmpfile.name).read_text().strip())
        self.assertEqual(entry["input"], "I swing my sword")

    def test_move_id_stored(self):
        self.logger.log_turn("I attack", _sample_proposal(), _sample_result(), "Story.")
        entry = json.loads(Path(self.tmpfile.name).read_text().strip())
        self.assertEqual(entry["move_id"], "strike")

    def test_proposal_fields(self):
        self.logger.log_turn("I attack", _sample_proposal(), _sample_result(), "Story.")
        entry = json.loads(Path(self.tmpfile.name).read_text().strip())
        proposal = entry["proposal"]
        self.assertEqual(proposal["move_name"], "Strike")
        self.assertEqual(proposal["stat"], "iron")
        self.assertEqual(proposal["base_value"], 3)
        self.assertEqual(proposal["adds"], 0)
        self.assertIn("Risky", proposal["risk_level"])
        self.assertIn("reasoning", proposal)
        self.assertEqual(proposal["reasoning"], _sample_proposal().reasoning)

    def test_result_fields(self):
        self.logger.log_turn("I attack", _sample_proposal(), _sample_result(), "Story.")
        entry = json.loads(Path(self.tmpfile.name).read_text().strip())
        result = entry["result"]
        self.assertEqual(result["outcome"], "Success")
        self.assertEqual(result["score"], 7)
        self.assertEqual(len(result["rolls"]), 3)
        self.assertFalse(result["match"])
        self.assertIn("d6(4)", result["formula"])
        self.assertEqual(result["resource_updates"]["momentum"], 2)

    def test_narrative_stored(self):
        self.logger.log_turn("I attack", _sample_proposal(), _sample_result(), "The blade hits!")
        entry = json.loads(Path(self.tmpfile.name).read_text().strip())
        self.assertEqual(entry["narrative"], "The blade hits!")

    def test_turn_number_increments(self):
        self.logger.log_turn("turn 1", _sample_proposal(), _sample_result(), "A")
        self.logger.log_turn("turn 2", _sample_proposal(), _sample_result(), "B")
        lines = Path(self.tmpfile.name).read_text().strip().split("\n")
        self.assertEqual(json.loads(lines[0])["turn"], 1)
        self.assertEqual(json.loads(lines[1])["turn"], 2)


class TestLogNarrative(unittest.TestCase):
    def setUp(self):
        self.tmpfile = tempfile.NamedTemporaryFile(
            mode="w", suffix=".jsonl", delete=False
        )
        self.tmpfile.close()
        self.logger = JSONLInteractionLogger(
            filepath=self.tmpfile.name, session_id="test-narr"
        )

    def tearDown(self):
        Path(self.tmpfile.name).unlink(missing_ok=True)

    def test_narrative_entry_written(self):
        self.logger.log_narrative("What do I see?", "A dark forest stretches ahead.")
        content = Path(self.tmpfile.name).read_text().strip()
        self.assertGreater(len(content), 0)

    def test_narrative_entry_type(self):
        self.logger.log_narrative("Hello", "Greetings, traveler.")
        entry = json.loads(Path(self.tmpfile.name).read_text().strip())
        self.assertEqual(entry["type"], "narrative")

    def test_narrative_input_and_response(self):
        self.logger.log_narrative("What beasts?", "Wolves and worse.")
        entry = json.loads(Path(self.tmpfile.name).read_text().strip())
        self.assertEqual(entry["input"], "What beasts?")
        self.assertEqual(entry["response"], "Wolves and worse.")

    def test_narrative_response_none(self):
        self.logger.log_narrative("Hello", None)
        entry = json.loads(Path(self.tmpfile.name).read_text().strip())
        self.assertIsNone(entry["response"])

    def test_turn_number_shared_with_log_turn(self):
        self.logger.log_narrative("Hello", "Hi")
        self.logger.log_turn("attack", _sample_proposal(), _sample_result(), "Story.")
        self.logger.log_narrative("What now?", "You decide.")
        lines = Path(self.tmpfile.name).read_text().strip().split("\n")
        self.assertEqual(json.loads(lines[0])["turn"], 1)
        self.assertEqual(json.loads(lines[1])["turn"], 2)
        self.assertEqual(json.loads(lines[2])["turn"], 3)


class TestFileBehavior(unittest.TestCase):
    def setUp(self):
        self.tmpfile = tempfile.NamedTemporaryFile(
            mode="w", suffix=".jsonl", delete=False
        )
        self.tmpfile.close()
        self.logger = JSONLInteractionLogger(
            filepath=self.tmpfile.name, session_id="sess"
        )

    def tearDown(self):
        Path(self.tmpfile.name).unlink(missing_ok=True)

    def test_multiple_entries_append(self):
        self.logger.log_narrative("a", "b")
        self.logger.log_narrative("c", "d")
        self.logger.log_turn("e", _sample_proposal(), _sample_result(), "f")
        lines = Path(self.tmpfile.name).read_text().strip().split("\n")
        self.assertEqual(len(lines), 3)

    def test_each_line_is_valid_json(self):
        self.logger.log_narrative("a", "b")
        self.logger.log_turn("c", _sample_proposal(), _sample_result(), "d")
        for line in Path(self.tmpfile.name).read_text().strip().split("\n"):
            entry = json.loads(line)
            self.assertIsInstance(entry, dict)


class TestInterface(unittest.TestCase):
    def test_implements_iinteractionlogger(self):
        self.assertTrue(issubclass(JSONLInteractionLogger, IInteractionLogger))


if __name__ == "__main__":
    unittest.main()
