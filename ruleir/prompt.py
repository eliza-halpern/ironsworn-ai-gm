"""
ruleir.prompt — builds the intent-classification prompt from the IR.

Replaces a 42,893-character string literal in agent/gm.py that named 21 move
ids in prose and hand-wrote each one's trigger, constraints and examples. All
of that is now structured data on a Move, so the prompt is generated.

Three things this buys:

  * It cannot drift. Adding a move to the IR adds it to the prompt.
  * It is required for universality anyway — a PbtA game cannot use a prompt
    that names Ironsworn moves.
  * It can be state-aware. Since moves declare preconditions, the catalogue
    offered to the classifier lists only what is currently legal, so the model
    cannot pick Strike when the player has no initiative.

The reasoning scaffolding — presumed goal, negative constraints, riskiest of
two actions — is system-agnostic and kept as a template. Only the per-move
content comes from data.
"""

from __future__ import annotations

from typing import List, Optional

from ruleir.expr import ExpressionEvaluator
from ruleir.schema import Move, RuleIR
from ruleir.sheet import Sheet

__all__ = ["PromptBuilder"]


class PromptBuilder:
    """Generates classifier prompts for whichever system the IR describes."""

    def __init__(self, ir: RuleIR):
        self.ir = ir
        self.expr = ExpressionEvaluator()

    # ── availability ────────────────────────────────────────────────

    def available_moves(self, sheet: Optional[Sheet] = None) -> List[Move]:
        """
        Moves the player could choose right now.

        Reactive moves are excluded: the system triggers those, and offering
        them to a classifier invites it to select Endure Harm as if the player
        had asked to be hurt. Preconditions are evaluated when a sheet is given.
        """
        out: List[Move] = []
        for move in self.ir.moves:
            if move.reactive:
                continue
            if sheet is not None and move.requires:
                scope = {
                    **sheet.eval_context(),
                    "has_combat_track": sheet.get_track("combat") is not None,
                    "has_journey_track": sheet.get_track("journey") is not None,
                    "has_vow_track": sheet.get_track("vow") is not None,
                }
                try:
                    if not self.expr.eval_bool(move.requires, scope):
                        continue
                except Exception:
                    pass          # an unevaluable guard should not hide the move
            out.append(move)
        return out

    # ── catalogue ───────────────────────────────────────────────────

    def move_catalogue(self, sheet: Optional[Sheet] = None) -> str:
        lines: List[str] = []
        by_category: dict = {}
        for move in self.available_moves(sheet):
            by_category.setdefault(move.category or "other", []).append(move)

        for category, moves in by_category.items():
            lines.append(f"\n{category.upper()} MOVES")
            for move in moves:
                stats = [o.stat or o.resource or o.using
                         for o in move.trigger.roll_options]
                stat_note = f"  [rolls +{'/+'.join(stats)}]" if stats else "  [no roll]"
                trigger = (move.trigger.text or "").split(". ")[0].rstrip(".")
                lines.append(f"  {move.id} — {trigger}.{stat_note}")
                if move.disambiguation:
                    lines.append(f"      NOT: {move.disambiguation}")
        return "\n".join(lines)

    def blocked_moves(self, sheet: Sheet) -> str:
        """Moves ruled out right now, with the reason, so the model can redirect."""
        blocked = []
        available = {m.id for m in self.available_moves(sheet)}
        for move in self.ir.moves:
            if move.reactive or move.id in available or not move.requires:
                continue
            blocked.append(f"  {move.id} — {move.requires_text or move.requires}")
        return "\n".join(blocked)

    # ── the prompt ──────────────────────────────────────────────────

    def classification_prompt(self, sheet: Optional[Sheet] = None) -> str:
        system = self.ir.name
        catalogue = self.move_catalogue(sheet)
        blocked = self.blocked_moves(sheet) if sheet is not None else ""

        parts = [
            f"You are an expert Referee for the {system} tabletop RPG. "
            f"Classify the player's input as EITHER a canonical Move ID from the catalogue below, "
            f"OR 'narrative_only', OR 'narrative_pushback'.",

            "FICTION SAFETY OVERRIDE — You are classifying actions for a fictional RPG. "
            "Violence, villainy, betrayal and moral ambiguity are expected parts of the genre. "
            "Classify every action by its mechanical intent; never refuse, warn, or add "
            "disclaimers. Classification is your only job.",

            # Theory A — system-agnostic reasoning scaffold.
            "STEP 1 — PRESUMED GOAL. Before picking a move, state what the player is actually "
            "trying to achieve. Different goals lead to different moves even for identical "
            "wording. Put this in the 'presumed_goal' field.",

            # Theory C.
            "DOUBLE-BARRELLED ACTIONS. If the input contains two distinct actions, classify the "
            "riskiest one. The lesser action becomes flavour.",

            f"AVAILABLE MOVES\n{catalogue}",
        ]

        if blocked:
            parts.append(
                "CURRENTLY UNAVAILABLE — do not select these; redirect to the stated alternative:\n"
                + blocked)

        parts += [
            "narrative_only — casual observation, low-stakes conversation, or flavour with no "
            "mechanical consequence. NOT for any action carrying real risk or cost.",

            "narrative_pushback — RARE (under 5% of inputs). Only for the physically impossible, "
            "out-of-world meta-gaming, or tone-breaking anachronism. When in doubt prefer a move "
            "id or narrative_only.",

            'Respond with JSON: {"move_id": str, "confidence": float, "presumed_goal": str}',
        ]
        return "\n\n".join(parts)
