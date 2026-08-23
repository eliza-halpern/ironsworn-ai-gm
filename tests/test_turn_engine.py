"""
Tests for agent/turn.py — the IR-driven turn pipeline.

Replaces agent/graph.py's 1,120-line closure. The narrative layer is a
protocol, so the entire mechanical pipeline is tested here without an API key
or a network call — which the old graph could not be.
"""

import random
import unittest

from agent.turn import Classification, TurnEngine, TurnOutcome
from ruleir.loader import load_characters, load_system


class ScriptedNarrator:
    """Returns a fixed sequence of classifications; records what it was asked."""

    def __init__(self, moves, stat=None):
        self.moves = list(moves)
        self.stat = stat
        self.prompts_seen = []

    def classify(self, user_input, prompt, history):
        self.prompts_seen.append(prompt)
        move = self.moves.pop(0) if self.moves else "narrative_only"
        return Classification(move_id=move, confidence=1.0, stat=self.stat)

    def narrate(self, user_input, result, logs, history):
        return f"[{result.name} -> {result.tier}]"

    def respond(self, user_input, history):
        return "[narrative reply]"


class EngineCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ir = load_system("ironsworn")

    def engine(self, moves, character="kara-ironhand", seed=5, chooser=lambda c: [0], **flags):
        sheet = load_characters(self.ir)[character]
        for k, v in flags.items():
            sheet.set_flag(k, v)
        narrator = ScriptedNarrator(moves)
        eng = TurnEngine(self.ir, sheet, narrator, random.Random(seed),
                         chooser=chooser, on_burn=lambda o: False)
        return sheet, eng, narrator


class TestTurnFlow(EngineCase):
    def test_a_move_turn_resolves_and_narrates(self):
        _, engine, _ = self.engine(["face_danger"])
        out = engine.take_turn("I leap the chasm")
        self.assertEqual(out.turn_type, "move")
        self.assertEqual(out.move_id, "face_danger")
        self.assertIn(out.tier, ("strong_hit", "weak_hit", "miss"))
        self.assertTrue(out.narrative)

    def test_narrative_input_skips_the_mechanics(self):
        _, engine, _ = self.engine(["narrative_only"])
        out = engine.take_turn("I look at the sky")
        self.assertEqual(out.turn_type, "narrative")
        self.assertEqual(out.logs, [])
        self.assertIsNone(out.result)

    def test_pushback_is_distinguished_from_narrative(self):
        _, engine, _ = self.engine(["narrative_pushback"])
        self.assertEqual(engine.take_turn("I cast fireball").turn_type, "pushback")

    def test_history_accumulates_both_sides(self):
        _, engine, _ = self.engine(["face_danger", "narrative_only"])
        engine.take_turn("I jump")
        engine.take_turn("I rest")
        roles = [m["role"] for m in engine.history]
        self.assertEqual(roles, ["user", "assistant", "user", "assistant"])


class TestIllegalMovesAreRecoverable(EngineCase):
    """A blocked move is a game state, not a failure."""

    def test_strike_without_initiative_is_blocked_not_raised(self):
        sheet, engine, _ = self.engine(["strike"], initiative=False)
        sheet.add_track("combat", "Wolf", "dangerous")
        out = engine.take_turn("I attack")
        self.assertEqual(out.turn_type, "blocked")
        self.assertIn("Clash", out.blocked_reason)

    def test_a_blocked_turn_changes_nothing(self):
        sheet, engine, _ = self.engine(["strike"], initiative=False)
        sheet.add_track("combat", "Wolf", "dangerous")
        before = sheet.to_dict()
        engine.take_turn("I attack")
        self.assertEqual(sheet.to_dict(), before)

    def test_the_player_is_told_what_to_do_instead(self):
        sheet, engine, _ = self.engine(["fulfill_your_vow"])
        out = engine.take_turn("I complete my quest")
        self.assertEqual(out.turn_type, "blocked")
        self.assertTrue(out.narrative)


class TestPromptIsStateAware(EngineCase):
    def test_the_classifier_sees_only_legal_moves(self):
        sheet, engine, narrator = self.engine(["narrative_only"], initiative=False)
        sheet.add_track("combat", "Wolf", "dangerous")
        engine.take_turn("what now?")
        prompt = narrator.prompts_seen[0]
        self.assertIn("CURRENTLY UNAVAILABLE", prompt)
        self.assertIn("clash", prompt)

    def test_the_prompt_tracks_changing_state(self):
        sheet, engine, narrator = self.engine(["enter_the_fray", "narrative_only"])
        sheet.add_track("combat", "Wolf", "dangerous")
        sheet.set_flag("initiative", False)
        engine.take_turn("I attack the wolf")
        sheet.set_flag("initiative", True)
        engine.take_turn("what now?")
        first, second = narrator.prompts_seen
        self.assertNotEqual(first, second)


class TestGameOver(EngineCase):
    """Terminal state is read from sheet flags, not by matching narration text."""

    def test_death_ends_the_game(self):
        sheet, engine, _ = self.engine(["face_danger"])
        sheet.set_flag("dead", True)
        out = engine.take_turn("I keep going")
        self.assertEqual(out.turn_type, "game_over")
        self.assertTrue(out.game_over)

    def test_desolation_ends_the_game(self):
        sheet, engine, _ = self.engine(["face_danger"])
        sheet.set_flag("lost", True)
        self.assertTrue(engine.take_turn("I keep going").game_over)

    def test_a_living_character_is_not_game_over(self):
        _, engine, _ = self.engine(["face_danger"])
        self.assertFalse(engine.take_turn("I jump").game_over)


class TestStateLivesInTheGraph(EngineCase):
    """§3 — the character is graph state, so a checkpoint captures the game."""

    def test_snapshot_carries_the_character_and_history(self):
        sheet, engine, _ = self.engine(["face_danger"])
        engine.take_turn("I jump")
        snap = engine.snapshot()
        self.assertIn("character", snap)
        self.assertIn("history", snap)
        self.assertEqual(snap["character"]["name"], "Kara Ironhand")

    def test_restore_rewinds_the_game(self):
        sheet, engine, _ = self.engine(["face_danger", "face_danger"])
        before = engine.snapshot()
        engine.take_turn("I jump")
        engine.take_turn("I jump again")
        after = engine.snapshot()
        engine.restore(before)
        self.assertEqual(engine.snapshot(), before)
        self.assertNotEqual(after, before)

    def test_restore_reconnects_the_runner(self):
        """A rewind must not leave the runner holding the old sheet."""
        sheet, engine, _ = self.engine(["face_danger", "face_danger"])
        snap = engine.snapshot()
        engine.take_turn("I jump")
        engine.restore(snap)
        self.assertIs(engine.runner.sheet, engine.sheet)
        engine.narrator.moves = ["face_danger"]
        engine.take_turn("I jump")          # must not raise


class TestDeterminism(EngineCase):
    def test_same_seed_reproduces_the_session(self):
        def play(seed):
            sheet, engine, _ = self.engine(
                ["face_danger", "secure_an_advantage", "gather_information"], seed=seed)
            traces = [engine.take_turn(t) for t in ("a", "b", "c")]
            return [(o.move_id, o.tier) for o in traces], sheet.to_dict()
        self.assertEqual(play(21), play(21))
        self.assertNotEqual(play(21)[0], play(99)[0])


class TestNoIronswornInTheEngine(unittest.TestCase):
    def test_engine_source_names_no_move_or_stat(self):
        import pathlib
        source = pathlib.Path("agent/turn.py").read_text()
        for term in ("face_danger", "strike", "clash", "momentum", "edge", "iron", "supply"):
            with self.subTest(term=term):
                self.assertNotIn(term, source)


if __name__ == "__main__":
    unittest.main()
