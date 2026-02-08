import json
import datetime
from pathlib import Path
from typing import Optional

from core_architecture import IInteractionLogger, ActionProposal, ResolutionResult


class JSONLInteractionLogger(IInteractionLogger):
    """
    Logs each game turn as a JSON line to a .jsonl file.
    Each line is a self-contained record of one interaction.

    Two entry types:
    - "move": a resolved move (has proposal, dice result, narrative)
    - "narrative": a narrative-only exchange (no dice)
    """

    def __init__(self, filepath: str = "game_log.jsonl", session_id: str = ""):
        self.filepath = Path(filepath)
        self.session_id = session_id
        self._turn_number = 0

    def _write_entry(self, entry: dict) -> None:
        """Append a JSON line to the log file."""
        with open(self.filepath, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    def log_turn(
        self,
        input_text: str,
        proposal: ActionProposal,
        result: ResolutionResult,
        narrative: str,
    ) -> None:
        """Log a resolved move turn (intent → proposal → dice → narrative)."""
        self._turn_number += 1
        entry = {
            "timestamp": datetime.datetime.now().isoformat(),
            "session_id": self.session_id,
            "turn": self._turn_number,
            "type": "move",
            "input": input_text,
            "move_id": proposal.move_id,
            "proposal": {
                "move_name": proposal.move_name,
                "stat": proposal.stat_to_roll,
                "base_value": proposal.base_value,
                "adds": proposal.adds,
                "risk_level": proposal.risk_level,
                "reasoning": proposal.reasoning,
            },
            "result": {
                "outcome": result.outcome.value,
                "score": result.score,
                "rolls": [
                    {"die": r.die_type, "value": r.value, "label": r.label}
                    for r in result.rolls
                ],
                "match": result.match_trigger,
                "formula": result.raw_formula,
                "resource_updates": result.resource_updates,
            },
            "narrative": narrative,
        }
        self._write_entry(entry)

    def log_narrative(self, input_text: str, response: Optional[str]) -> None:
        """Log a narrative-only exchange (no dice, no move)."""
        self._turn_number += 1
        entry = {
            "timestamp": datetime.datetime.now().isoformat(),
            "session_id": self.session_id,
            "turn": self._turn_number,
            "type": "narrative",
            "input": input_text,
            "response": response,
        }
        self._write_entry(entry)
