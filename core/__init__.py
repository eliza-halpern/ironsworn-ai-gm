"""Core interfaces and shared data models for the Ironsworn RPG engine."""

from core.architecture import (
    OutcomeType,
    DieRoll,
    ResolutionResult,
    ActionProposal,
    GameSnapshot,
    IGameState,
    IRulebook,
    IMechanics,
    IGameMaster,
    IInteractionLogger,
)
from core.models import (
    StatName,
    Rank,
    Condition,
    IronswornCharacter,
    Asset,
    ProgressTrack,
)

__all__ = [
    # Architecture
    "OutcomeType",
    "DieRoll",
    "ResolutionResult",
    "ActionProposal",
    "GameSnapshot",
    "IGameState",
    "IRulebook",
    "IMechanics",
    "IGameMaster",
    "IInteractionLogger",
    # Models
    "StatName",
    "Rank",
    "Condition",
    "IronswornCharacter",
    "Asset",
    "ProgressTrack",
]
