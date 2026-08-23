"""
agent/turn.py — the turn pipeline, driven by the Rule IR.

Replaces agent/graph.py's 1,120-line build_turn_graph closure. Three structural
changes come with the rewrite, each fixing something recorded in
docs/roadmap/simplifications.md:

  §9  Nodes are methods, not closures over a mutable outer scope, so each is
      unit-testable and no per-session state hides in closure cells.
  §3  The character lives *in* the graph state as a plain dict, so the
      checkpointer actually captures the game. Undo becomes a checkpoint
      rewind and save becomes a checkpoint export; the bespoke GameSnapshot
      and create_save_data paths both become redundant.
  §7  Reactive moves chain through the IR's invoke_move rather than through a
      hand-rolled pending_moves queue.

The narrative layer is injected as a protocol so the pipeline can be tested
without API access, and so a different narrator can be dropped in.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, TypedDict

from ruleir.effects import EffectLog, PendingChoice
from ruleir.engine import BurnOption
from ruleir.loader import load_system
from ruleir.prompt import PromptBuilder
from ruleir.runner import MoveNotAvailable, MoveResult, MoveRunner
from ruleir.schema import RuleIR
from ruleir.sheet import Sheet

__all__ = ["TurnState", "Narrator", "Classification", "TurnEngine", "TurnOutcome"]


@dataclass
class Classification:
    """What the narrative layer decided the player is trying to do."""

    move_id: str                      # a move id, "narrative_only", or "narrative_pushback"
    confidence: float = 1.0
    presumed_goal: str = ""
    stat: Optional[str] = None
    target_name: str = ""


class Narrator(Protocol):
    """
    The LLM-facing half of a turn. Everything mechanical happens without it, so
    a stub implementation makes the whole pipeline testable offline.
    """

    def classify(self, user_input: str, prompt: str,
                 history: List[Dict[str, str]]) -> Classification: ...

    def narrate(self, user_input: str, result: Optional[MoveResult],
                logs: List[EffectLog], history: List[Dict[str, str]]) -> str: ...

    def respond(self, user_input: str, history: List[Dict[str, str]]) -> str: ...


class TurnState(TypedDict, total=False):
    """
    One turn's state. The character is here rather than in a closed-over object,
    which is what makes checkpointing meaningful.
    """

    user_input: str
    character: Dict[str, Any]
    move_id: str
    confidence: float
    presumed_goal: str
    turn_type: str                    # "move" | "narrative" | "pushback" | "blocked"
    tier: str
    logs: List[Dict[str, Any]]
    narrative: str
    blocked_reason: str
    pending_choice: Optional[Dict[str, Any]]
    game_over: bool
    history: List[Dict[str, str]]


@dataclass
class TurnOutcome:
    """The result of one turn, for a UI or a harness to render."""

    turn_type: str
    move_id: str = ""
    tier: str = ""
    narrative: str = ""
    blocked_reason: str = ""
    logs: List[EffectLog] = field(default_factory=list)
    result: Optional[MoveResult] = None
    game_over: bool = False

    def mechanical_summary(self) -> List[str]:
        return [log.message for log in self.logs if log.message]


class TurnEngine:
    """
    Runs one turn: classify, check legality, resolve, narrate.

    *chooser* and *on_burn* surface player decisions. In the Streamlit app they
    map to LangGraph interrupts; in tests and the harness they are plain
    callables, which is why they are parameters rather than graph nodes.
    """

    def __init__(self, ir: RuleIR, sheet: Sheet, narrator: Narrator,
                 rng: Optional[random.Random] = None,
                 chooser=None, on_burn=None):
        self.ir = ir
        self.sheet = sheet
        self.narrator = narrator
        self.rng = rng or random.Random()
        self.prompts = PromptBuilder(ir)
        self.runner = MoveRunner(ir, sheet, self.rng, chooser=chooser, on_burn=on_burn)
        self.history: List[Dict[str, str]] = []

    # ── the turn ────────────────────────────────────────────────────

    def take_turn(self, user_input: str) -> TurnOutcome:
        self.history.append({"role": "user", "content": user_input})

        if self.is_game_over():
            return TurnOutcome(turn_type="game_over", game_over=True,
                               narrative=self._ending())

        classification = self.narrator.classify(
            user_input, self.prompts.classification_prompt(self.sheet), self.history)

        if classification.move_id in ("narrative_only", "narrative_pushback"):
            reply = self.narrator.respond(user_input, self.history)
            self.history.append({"role": "assistant", "content": reply})
            return TurnOutcome(
                turn_type="pushback" if classification.move_id == "narrative_pushback"
                else "narrative",
                narrative=reply)

        try:
            result = self.runner.run(
                classification.move_id,
                {"stat": classification.stat} if classification.stat else None)
        except MoveNotAvailable as exc:
            # A legal game state, not an error: tell the player why and what to
            # do instead, rather than failing the turn.
            self.history.append({"role": "assistant", "content": exc.reason})
            return TurnOutcome(turn_type="blocked", move_id=exc.move_id,
                               blocked_reason=exc.reason, narrative=exc.reason)

        logs = result.flatten()
        narrative = self.narrator.narrate(user_input, result, logs, self.history)
        self.history.append({"role": "assistant", "content": narrative})

        return TurnOutcome(
            turn_type="move", move_id=result.move_id, tier=result.tier or "",
            narrative=narrative, logs=logs, result=result,
            game_over=self.is_game_over())

    # ── terminal states ─────────────────────────────────────────────

    def is_game_over(self) -> bool:
        """
        Read from the sheet's own flags rather than by scanning message text.

        The old engine matched against a tuple of literal strings
        ("You are dead.", ...), which coupled game-over detection to narration
        wording. Face Death and Face Desolation now set flags (SRD:1632, 1726).
        """
        return bool(self.sheet.flags.get("dead") or self.sheet.flags.get("lost"))

    def _ending(self) -> str:
        if self.sheet.flags.get("dead"):
            return "Your story ends here. You are dead."
        return "You succumb to despair. You are lost."

    # ── state, for checkpointing and undo ───────────────────────────

    def snapshot(self) -> TurnState:
        return TurnState(character=self.sheet.to_dict(),
                         history=[dict(m) for m in self.history])

    def restore(self, state: TurnState) -> None:
        self.sheet = Sheet.from_dict(self.ir.sheet, state["character"], self.rng)
        self.history = [dict(m) for m in state.get("history", [])]
        self.runner.sheet = self.sheet

    @classmethod
    def create(cls, system_id: str, character_file, narrator: Narrator,
               rng: Optional[random.Random] = None, **kw) -> "TurnEngine":
        from ruleir.loader import load_character
        ir = load_system(system_id)
        sheet = load_character(ir, character_file, rng)
        return cls(ir, sheet, narrator, rng, **kw)
