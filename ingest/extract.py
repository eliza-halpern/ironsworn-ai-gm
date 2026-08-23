"""
ingest.extract — turn a rules chunk into Rule IR nodes.

Two passes over the same chunk, scored separately, because they are different
problems with different error rates:

  text pass       transcription. Trigger prose, outcome prose, which stats a
                  move may roll. Near-mechanical; a model reading the page
                  should get this right almost always.
  behaviour pass  interpretation. Turning "suffer -1 momentum, or Endure Harm"
                  into a `choose` with two branches. This is the hard half, and
                  the whole project, since Datasworn already supplies the first
                  pass for Ironsworn.

Collapsing them into one call hides which half is failing.

Two things are deliberately withheld from the model:

  the move id     taken from the chunk heading. Asked to infer one from trigger
                  text, a model produces plausible inventions — `take_action`
                  for Face Danger, in an early probe.
  prior knowledge the system prompt forbids using anything not in the chunk.
                  Asked for the Ironsworn stats from memory, the same model
                  answered "Spirit" instead of "Shadow". A rulebook the model
                  half-remembers is more dangerous than one it has never seen.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ingest.chunk import Chunk
from ingest.provider import Completion, Provider, ProviderError

__all__ = ["ExtractedMove", "MoveExtractor", "TEXT_SCHEMA", "BEHAVIOUR_SCHEMA"]


GROUNDING = (
    "You are extracting rules from a tabletop RPG rulebook into structured data.\n"
    "Use ONLY the text provided. Do not use prior knowledge of this or any game — "
    "if you think you recognise the system, ignore what you remember and read the text. "
    "If the text does not state something, leave the field empty rather than inferring it.\n"
    "Quote values exactly as written: '+1 momentum' is 1, 'suffer -2 supply' is -2."
)

TEXT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "trigger_text": {"type": "string"},
        "roll_stats": {"type": "array", "items": {"type": "string"}},
        "roll_method": {"type": "string",
                        "enum": ["player_choice", "highest", "lowest", "all", "none"]},
        "is_progress_move": {"type": "boolean"},
        "is_reactive": {"type": "boolean"},
        "outcomes": {
            "type": "object",
            "properties": {
                "strong_hit": {"type": "string"},
                "weak_hit": {"type": "string"},
                "miss": {"type": "string"},
            },
        },
    },
    "required": ["name", "trigger_text", "roll_stats", "roll_method", "outcomes"],
}

# A flattened effect vocabulary. Closer to the page than the IR's nested form:
# a model asked to emit arbitrarily nested effects produces malformed trees,
# and the nesting it does need — a choice whose branches carry effects — is
# given one explicit level rather than open recursion.
_EFFECT = {
    "type": "object",
    "properties": {
        "op": {"type": "string",
               "enum": ["adjust", "invoke_move", "mark_progress", "add_condition",
                        "remove_condition", "grant_bonus", "none"]},
        "target": {"type": "string"},
        "value": {"type": "integer"},
        "move": {"type": "string"},
    },
    "required": ["op"],
}

BEHAVIOUR_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "outcomes": {
            "type": "object",
            "properties": {
                tier: {
                    "type": "object",
                    "properties": {
                        "effects": {"type": "array", "items": _EFFECT},
                        "is_choice": {"type": "boolean"},
                        "choice_prompt": {"type": "string"},
                        "choices": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "label": {"type": "string"},
                                    "effects": {"type": "array", "items": _EFFECT},
                                },
                                "required": ["label", "effects"],
                            },
                        },
                    },
                    "required": ["effects", "is_choice"],
                }
                for tier in ("strong_hit", "weak_hit", "miss")
            },
        },
    },
    "required": ["outcomes"],
}


@dataclass
class ExtractedMove:
    """One move as extracted, with everything needed to score and audit it."""

    move_id: str
    chunk: Chunk
    text: Dict[str, Any] = field(default_factory=dict)
    behaviour: Dict[str, Any] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)
    text_seconds: float = 0.0
    behaviour_seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.errors


class MoveExtractor:
    def __init__(self, provider: Provider, resource_names: Optional[List[str]] = None,
                 stat_names: Optional[List[str]] = None):
        self.provider = provider
        # Supplying the sheet vocabulary is legitimate grounding, not an answer
        # key: it tells the model what a resource is called in this system, and
        # in the real case comes from the character-sheet pass, not the golden IR.
        self.resource_names = resource_names or []
        self.stat_names = stat_names or []

    # ── pass 1: transcription ───────────────────────────────────────

    def extract_text(self, chunk: Chunk) -> Completion:
        vocab = ""
        if self.stat_names:
            vocab = (f"\nThe character sheet in this system has these stats: "
                     f"{', '.join(self.stat_names)}. Use these exact names in roll_stats, "
                     f"and only if the text names them.")
        prompt = (
            f"Extract the rule below.{vocab}\n\n"
            f"roll_method: 'player_choice' if the text offers a choice of stats, "
            f"'highest'/'lowest' if it says to use whichever is higher/lower, "
            f"'none' if no roll is made.\n"
            f"is_progress_move: true only if the text says to roll challenge dice against "
            f"a progress track rather than making an action roll.\n"
            f"is_reactive: true if the system triggers this move rather than the player "
            f"choosing it.\n\n"
            f"--- RULE TEXT ---\n{chunk.text}\n--- END ---"
        )
        return self.provider.complete(prompt, TEXT_SCHEMA, system=GROUNDING)

    # ── pass 2: interpretation ──────────────────────────────────────

    def extract_behaviour(self, chunk: Chunk, text_data: Dict[str, Any]) -> Completion:
        resources = ", ".join(self.resource_names) or "the character's tracks"
        prompt = (
            f"For each outcome of the rule below, state its MECHANICAL effects.\n\n"
            f"Resources in this system: {resources}.\n\n"
            f"Rules for this task:\n"
            f"- 'take +N X' is adjust target=X value=N. 'suffer -N X' is value=-N.\n"
            f"- If the text says to make another named move (for example 'Pay the Price', "
            f"'Endure Harm'), use invoke_move with move set to that move's name in "
            f"lower_snake_case.\n"
            f"- If the text says 'choose one' and lists options, set is_choice true, put the "
            f"list in choices, and leave effects empty.\n"
            f"- If an outcome has no mechanical effect and only describes fiction, return an "
            f"empty effects list. Many outcomes are purely narrative — do not invent a cost.\n"
            f"- Never add an effect the text does not state.\n\n"
            f"--- RULE TEXT ---\n{chunk.text}\n--- END ---"
        )
        return self.provider.complete(prompt, BEHAVIOUR_SCHEMA, system=GROUNDING)

    # ── both ────────────────────────────────────────────────────────

    def extract(self, chunk: Chunk) -> ExtractedMove:
        result = ExtractedMove(move_id=chunk.slug(), chunk=chunk)
        try:
            completion = self.extract_text(chunk)
            result.text = completion.data
            result.text_seconds = completion.seconds
        except ProviderError as exc:
            result.errors.append(f"text pass: {exc}")
            return result
        try:
            completion = self.extract_behaviour(chunk, result.text)
            result.behaviour = completion.data
            result.behaviour_seconds = completion.seconds
        except ProviderError as exc:
            result.errors.append(f"behaviour pass: {exc}")
        return result
