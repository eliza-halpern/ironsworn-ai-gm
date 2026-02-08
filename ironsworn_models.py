from pydantic import BaseModel, Field, field_validator
from typing import List, Dict, Optional, Set
from enum import Enum


# 1. Enums for strict value control
class StatName(str, Enum):
    EDGE = "edge"
    HEART = "heart"
    IRON = "iron"
    SHADOW = "shadow"
    WITS = "wits"


class Rank(str, Enum):
    TROUBLESOME = "troublesome"
    DANGEROUS = "dangerous"
    FORMIDABLE = "formidable"
    EXTREME = "extreme"
    EPIC = "epic"


class Condition(str, Enum):
    """The specific conditions (debilities) defined in Ironsworn."""

    # Health related
    WOUNDED = "Wounded"
    MAIMED = "Maimed"
    # Spirit related
    SHAKEN = "Shaken"
    CORRUPTED = "Corrupted"
    # Supply/Gear related
    UNPREPARED = "Unprepared"
    ENCUMBERED = "Encumbered"  # Future: triggered by gear/inventory system
    # Curse related
    CURSED = "Cursed"          # Future: triggered by narrative curse events
    TORMENTED = "Tormented"    # Future: triggered by narrative trauma events


# 2. Sub-Models
class MomentumTrack(BaseModel):
    current: int = Field(default=2, ge=-6, le=10)
    max_value: int = 10    # Future: use in effective_momentum_max instead of hardcoded 10
    reset_value: int = 2   # Future: use when implementing momentum burn (reset momentum to this value)


class HealthTrack(BaseModel):
    current: int = Field(default=5, ge=0, le=5)
    max_value: int = 5  # Future: use in update_resource instead of hardcoded 5


class Asset(BaseModel):
    name: str  # e.g., "Pathfinder"
    category: str  # "Path", "Combat Talent", etc.
    abilities: List[str]  # The specific text or IDs of enabled abilities
    health: Optional[int] = None  # Future: companion damage/healing during play (0-4 or 0-5)
    move_bonuses: Dict[str, int] = {}  # move_id -> +adds (e.g. {"strike": 1})


class ProgressTrack(BaseModel):
    """
    Generic progress track used for combat foes, journeys, and other challenges.
    Ironsworn uses 10 boxes (40 ticks). The amount marked per success depends on rank:
      Troublesome: 3 boxes (12 ticks)
      Dangerous:   2 boxes (8 ticks)
      Formidable:  1 box   (4 ticks)
      Extreme:     2 ticks
      Epic:        1 tick
    """

    name: str               # "Bandit Leader", "Journey to Highcrag"
    rank: Rank
    ticks: int = Field(default=0, ge=0, le=40)
    track_type: str = "generic"  # "combat", "journey", "vow", "other"
    turn_the_tide_available: bool = True  # Once-per-fight flag for Turn the Tide

    @property
    def progress_score(self) -> int:
        """Progress score (0-10) for progress rolls. Each full box = 1."""
        return self.ticks // 4

    @property
    def progress_display(self) -> str:
        boxes = self.ticks // 4
        partial = self.ticks % 4
        bar = "■" * boxes + ("◧" if partial else "") + "□" * (10 - boxes - (1 if partial else 0))
        return f"[{bar}] {boxes}/10 ({self.rank.value})"

    def mark_progress(self) -> int:
        """Mark progress based on rank. Returns ticks added."""
        ticks_per_rank = {
            Rank.TROUBLESOME: 12,   # 3 boxes
            Rank.DANGEROUS: 8,      # 2 boxes
            Rank.FORMIDABLE: 4,     # 1 box
            Rank.EXTREME: 2,        # half a box
            Rank.EPIC: 1,           # quarter box
        }
        added = ticks_per_rank.get(self.rank, 4)
        self.ticks = min(40, self.ticks + added)
        return added


# 3. The Master Schema
class IronswornCharacter(BaseModel):
    name: str

    # Experience (Ticks, not full points)
    xp_earned: int = 0
    xp_spent: int = 0  # Future: decremented when XP spending/upgrade system is implemented

    # Stats
    stats: Dict[StatName, int] = {
        StatName.EDGE: 1,
        StatName.HEART: 1,
        StatName.IRON: 1,
        StatName.SHADOW: 1,
        StatName.WITS: 1,
    }

    # Tracks
    health: HealthTrack = Field(default_factory=HealthTrack)
    spirit: HealthTrack = Field(default_factory=HealthTrack)
    supply: HealthTrack = Field(default_factory=HealthTrack)
    momentum: MomentumTrack = Field(default_factory=MomentumTrack)

    # Progress Tracks
    bonds: int = Field(default=0, ge=0, le=40)  # 4 ticks per box * 10 boxes = 40 ticks
    # Vows are tracked via ProgressTrack (track_type="vow") in IronswornGameState,
    # not on the character model. This supports multiple concurrent vows with
    # tick-level granularity and rank-aware progress marking.

    # Assets & Conditions
    assets: List[Asset] = []
    debilities: Set[Condition] = set()  # Using Set prevents duplicate conditions

    # VALIDATION
    @field_validator("stats")
    def validate_stats(cls, v):
        required = {s.value for s in StatName}
        current = {k.value for k in v.keys()}
        if not required.issubset(current):
            missing = required - current
            raise ValueError(f"Character is missing stats: {missing}")
        return v
