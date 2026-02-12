from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
from enum import Enum

# ==========================================
# 1. THE SHARED LANGUAGE (Data Classes)
# ==========================================


class OutcomeType(Enum):
    """Standardized outcomes for any RPG system."""

    # The Good
    CRITICAL_SUCCESS = (
        "Critical Success"  # Ironsworn: Strong Hit + Match (Opportunity) / D&D: Nat 20
    )
    SUCCESS = "Success"  # Ironsworn: Strong Hit / D&D: DC met
    # The Mixed
    PARTIAL = (
        "Partial Success"  # Ironsworn: Weak Hit / PbtA: 7-9 / D&D: Success with cost
    )
    # The Bad
    FAILURE = "Failure"  # Ironsworn: Miss / D&D: DC not met
    CRITICAL_FAILURE = (
        "Critical Failure"  # Ironsworn: Miss + Match (Complication) / D&D: Nat 1
    )


@dataclass
class DieRoll:
    """Represents a single die being rolled."""

    die_type: str  # "d6", "d10", "d20"
    value: int  # The result (e.g., 5)
    label: str  # "Action Die", "Challenge Die", "Damage"


@dataclass
class ResolutionResult:
    """The 'Receipt' returned by the Mechanics engine."""

    outcome: OutcomeType
    score: int  # Final calculated score
    rolls: List[DieRoll]  # Every die rolled
    match_trigger: bool  # Specific to Ironsworn (doubles)
    resource_updates: Dict[str, int] = field(default_factory=dict)
    narrative_cues: List[str] = field(default_factory=list)  # e.g. "Twist detected"
    raw_formula: str = ""  # Human-readable formula, e.g. "d6(4) + edge(3) vs 2, 4"


@dataclass
class ActionProposal:
    """
    The 'Pause State'.
    The GM sends this to the Player BEFORE rolling dice.
    """

    move_id: str  # "face_danger"
    move_name: str  # "Face Danger"
    stat_to_roll: str  # "edge"
    base_value: int  # 3 (current Edge)
    adds: int  # +1 (from asset)
    risk_level: str  # "Risky" (based on probability calc)
    reasoning: str  # "You are climbing a cliff, so rolling +Edge."


@dataclass
class GameSnapshot:
    """A frozen point in time for Undo functionality."""

    timestamp: str
    character_data: Dict[str, Any]
    log_history: List[str]
    chat_history: List[Dict[str, str]] = field(default_factory=list)
    extra_data: Dict[str, Any] = field(default_factory=dict)  # progress_tracks, counters, etc.


# ==========================================
# 2. THE CONTRACTS (Abstract Base Classes)
# ==========================================


class IGameState(ABC):
    """The Memory (Pydantic or Postgres/JSONB)."""

    @abstractmethod
    def get_stat(self, key: str) -> int:
        pass

    @abstractmethod
    def update_resource(self, key: str, delta: int) -> int:
        pass

    @abstractmethod
    def get_active_assets(self) -> List[Dict]:
        """Returns modifiers like +1 from assets."""
        pass

    @abstractmethod
    def create_snapshot(self) -> GameSnapshot:
        pass

    @abstractmethod
    def load_snapshot(self, snapshot: GameSnapshot) -> None:
        pass


class IRulebook(ABC):
    """The Library (JSON Lookup or RAG)."""

    @abstractmethod
    def get_move_text(self, move_id: str) -> str:
        """Returns the raw text of a rule."""
        pass

    @abstractmethod
    def get_oracle_table(self, table_name: str) -> List[str]:
        """Returns the full table (for random selection)."""
        pass

    @abstractmethod
    def search_rules(self, query: str) -> List[str]:
        """Fuzzy/Semantic search for rules."""
        pass


class IMechanics(ABC):
    """The Arbiter (Hardcoded Math or Sandbox)."""

    @abstractmethod
    def resolve_action(
        self, proposal: ActionProposal, manual_dice: Optional[List[int]] = None
    ) -> ResolutionResult:
        """
        Calculates outcome.
        'manual_dice' allows passing specific rolls for testing/cheating.
        """
        pass

    @abstractmethod
    def calculate_odds(self, stat_val: int, adds: int) -> Dict[str, float]:
        """Returns probability distribution (e.g. {'Success': 0.6})."""
        pass


class IGameMaster(ABC):
    """The Orchestrator (LangGraph or Hardcoded Loop)."""

    @abstractmethod
    def perceive_intent(
        self,
        user_input: str,
        rulebook: IRulebook,
        chat_history: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        """
        Step 1: Classification.
        Decides IF a move triggers and WHICH one.
        Returns dict with 'move_id' (e.g. 'face_danger') and 'confidence' (0.0-1.0).
        chat_history: recent conversation for context (user/assistant messages).
        """
        pass

    @abstractmethod
    def propose_action(self, move_id: str, state: IGameState, user_input: str) -> ActionProposal:
        """
        Step 2: The Pause.
        Constructs the ActionProposal for user review.
        Does NOT roll dice yet.
        Now accepts user_input so the Agent can reason about WHICH stat fits the narrative.
        """
        pass

    @abstractmethod
    def execute_turn(
        self, proposal: ActionProposal, mechanics: IMechanics
    ) -> ResolutionResult:
        """
        Step 3: The Roll.
        Executes the approved proposal.
        """
        pass

    @abstractmethod
    def narrate_outcome(
        self,
        resolution: ResolutionResult,
        context: List[str],
        chat_history: Optional[List[Dict[str, str]]] = None,
        state=None,
    ) -> str:
        """
        Step 4: The Story.
        Weaves the math into the narrative.
        chat_history: recent conversation so narration stays consistent.
        state: optional game state for vitality-aware narration.
        """
        pass

    def deliver_opening_scene(self, hero_name: str) -> Optional[str]:
        """
        Optional: narrative context before the first player input (e.g. scene-setting).
        Called once at session start. Return None or empty string to skip.
        """
        return None

    def respond_narrative(
        self,
        user_input: str,
        context: List[str],
        hero_name: str,
        chat_history: Optional[List[Dict[str, str]]] = None,
    ) -> Optional[str]:
        """
        Optional: GM reply when the player's input is narrative-only (no move).
        Must stay purely narrative—no dice, no move resolution, no mechanics.
        chat_history: recent conversation so the GM stays consistent.
        Return None to skip or on failure.
        """
        return None


# ==========================================
# 3. THE GOLDEN RECORD (Logging Interface)
# ==========================================


class IInteractionLogger(ABC):
    """
    Saves every turn to a file.
    Essential for comparing Phase 1 (Hardcoded) vs Phase 2 (AI).
    """

    @abstractmethod
    def log_turn(
        self,
        input_text: str,
        proposal: ActionProposal,
        result: ResolutionResult,
        narrative: str,
    ):
        pass

    @abstractmethod
    def log_narrative(self, input_text: str, response: Optional[str]) -> None:
        pass
