from ppydantic import BaseModel, Field, field_validator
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
    ENCUMBERED = "Encumbered"
    # Curse related
    CURSED = "Cursed"
    TORMENTED = "Tormented"


# 2. Sub-Models
class MomentumTrack(BaseModel):
    current: int = Field(default=2, ge=-6, le=10)
    max_value: int = 10
    reset_value: int = 2


class HealthTrack(BaseModel):
    current: int = Field(default=5, ge=0, le=5)
    max_value: int = 5


class Asset(BaseModel):
    name: str  # e.g., "Pathfinder"
    category: str  # "Path", "Combat Talent", etc.
    abilities: List[str]  # The specific text or IDs of enabled abilities
    health: Optional[int] = None  # For Companions (0-4 or 0-5)


class Vow(BaseModel):
    name: str
    rank: Rank
    progress: int = Field(default=0, ge=0, le=10)  # Progress boxes (0-10)
    is_completed: bool = False


# 3. The Master Schema
class IronswornCharacter(BaseModel):
    name: str

    # Experience (Ticks, not full points)
    xp_earned: int = 0
    xp_spent: int = 0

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
    vows: List[Vow] = []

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
