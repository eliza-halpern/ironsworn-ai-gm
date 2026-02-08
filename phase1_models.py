from typing import List, Dict, Optional, Tuple
from core_architecture import IGameState, GameSnapshot
from ironsworn_models import IronswornCharacter, ProgressTrack, Asset, Condition


class IronswornGameState(IGameState):
    """
    Phase 1 Implementation of Memory.
    This works by wrapping the Pydantic model in the standard Interface.
    """

    def __init__(self, character: IronswornCharacter):
        self.character = character
        self.log_history: List[str] = []
        # OpenAI-format messages for API context: [{"role": "user"|"assistant", "content": str}, ...]
        self.chat_history: List[Dict[str, str]] = []
        # Active progress tracks keyed by type ("combat", "journey") or
        # unique key for multi-instance types ("vow:1", "vow:2", etc.)
        self.progress_tracks: Dict[str, ProgressTrack] = {}
        # Counter for generating unique vow keys
        self._next_vow_id: int = 0
        # Turn the Tide: +1 adds to the next strike/clash after activation
        self._turn_the_tide_bonus: bool = False

    # --- Progress track management ---

    def get_track(self, key: str) -> Optional[ProgressTrack]:
        """Get a track by its dict key (e.g. 'combat', 'vow:1')."""
        return self.progress_tracks.get(key)

    def set_track(self, key: str, track: ProgressTrack) -> None:
        """Set or replace a track by its dict key."""
        self.progress_tracks[key] = track

    def remove_track(self, key: str) -> Optional[ProgressTrack]:
        """Remove and return a track by its dict key."""
        return self.progress_tracks.pop(key, None)

    def find_best_track(self, track_type: str) -> Optional[Tuple[str, ProgressTrack]]:
        """
        Find the track of a given track_type with the highest progress score.
        Returns (key, track) or None if no tracks of that type exist.
        For single-instance types (combat, journey) this returns the one track.
        For multi-instance types (vow) this returns the best candidate.
        """
        candidates = {
            k: v for k, v in self.progress_tracks.items()
            if v.track_type == track_type
        }
        if not candidates:
            return None
        best_key = max(candidates, key=lambda k: candidates[k].progress_score)
        return best_key, candidates[best_key]

    def find_tracks_by_type(self, track_type: str) -> Dict[str, ProgressTrack]:
        """Returns all active tracks matching the given track_type."""
        return {
            k: v for k, v in self.progress_tracks.items()
            if v.track_type == track_type
        }

    def create_vow_key(self) -> str:
        """Generate a unique dict key for a new vow track."""
        self._next_vow_id += 1
        return f"vow:{self._next_vow_id}"

    @property
    def effective_momentum_max(self) -> int:
        """Momentum max is reduced by 1 for each active debility."""
        return max(0, 10 - len(self.character.debilities))

    def check_and_apply_conditions(self) -> List[str]:
        """
        Check resources at 0 and apply appropriate conditions.
        Returns human-readable messages for newly added conditions.
        """
        messages: List[str] = []
        debils = self.character.debilities

        # Health == 0: Wounded, or escalate to Maimed
        if self.character.health.current == 0:
            if Condition.WOUNDED not in debils and Condition.MAIMED not in debils:
                debils.add(Condition.WOUNDED)
                messages.append("💀 Gained condition: Wounded")
            elif Condition.WOUNDED in debils and Condition.MAIMED not in debils:
                debils.add(Condition.MAIMED)
                messages.append("💀 Condition escalated: Maimed")

        # Spirit == 0: Shaken, or escalate to Corrupted
        if self.character.spirit.current == 0:
            if Condition.SHAKEN not in debils and Condition.CORRUPTED not in debils:
                debils.add(Condition.SHAKEN)
                messages.append("💀 Gained condition: Shaken")
            elif Condition.SHAKEN in debils and Condition.CORRUPTED not in debils:
                debils.add(Condition.CORRUPTED)
                messages.append("💀 Condition escalated: Corrupted")

        # Supply == 0: Unprepared
        if self.character.supply.current == 0:
            if Condition.UNPREPARED not in debils:
                debils.add(Condition.UNPREPARED)
                messages.append("💀 Gained condition: Unprepared")

        # Clamp momentum if it now exceeds the reduced max
        mom_max = self.effective_momentum_max
        if self.character.momentum.current > mom_max:
            self.character.momentum.current = mom_max
            messages.append(f"   ⚡ Momentum clamped to new max: {mom_max}")

        return messages

    def get_stat(self, key: str) -> int:
        """
        Retrieves a stat or track value.
        The Agent asks for 'edge' or 'health', and this adapter
        finds where it lives in the Pydantic model.
        """
        key = key.lower()

        # 1. Check Core Stats (Edge, Iron, etc.)
        # We assume the key matches the Enum value (e.g., 'edge')
        if key in self.character.stats:
            return self.character.stats[key]

        # 2. Check Tracks (Health, Spirit, Supply, Momentum)
        # These are objects, so we need to return their .current value
        if hasattr(self.character, key):
            track = getattr(self.character, key)
            if hasattr(track, "current"):
                return track.current

        # 3. Check Progress Tracks (Bonds)
        if key == "bonds":
            return self.character.bonds

        # Default fallback
        return 0

    def update_resource(self, key: str, delta: int) -> int:
        """
        Updates a resource and ensures it stays within bounds.
        """
        key = key.lower()

        # Handle Momentum (typical resource update)
        if key == "momentum":
            # Pydantic validation handles the bounds logic (max +10, min -6)
            new_val = self.character.momentum.current + delta
            # Clamp to effective max (reduced by debilities) and floor of -6
            new_val = max(-6, min(self.effective_momentum_max, new_val))
            self.character.momentum.current = new_val
            return new_val

        # Handle Health
        if key == "health":
            new_val = self.character.health.current + delta
            new_val = max(0, min(5, new_val))
            self.character.health.current = new_val
            return new_val

        # Handle Spirit
        if key == "spirit":
            new_val = self.character.spirit.current + delta
            new_val = max(0, min(5, new_val))
            self.character.spirit.current = new_val
            return new_val

        # Handle Supply
        if key == "supply":
            new_val = self.character.supply.current + delta
            new_val = max(0, min(5, new_val))
            self.character.supply.current = new_val
            return new_val

        return 0

    def get_active_assets(self) -> List[Dict]:
        """
        Returns a simplified dictionary of assets for the Agent to read.
        """
        active_assets = []
        for asset in self.character.assets:
            # We dump the Pydantic model to a dict so the Agent can read it easily
            active_assets.append(asset.model_dump())
        return active_assets

    # --- Companion management ---

    def get_companion(self, name: str = None) -> Optional[Asset]:
        """Find a companion asset (one with health field set)."""
        for asset in self.character.assets:
            if asset.health is not None:
                if name is None or asset.name.lower() == name.lower():
                    return asset
        return None

    def update_companion_health(self, name: str, delta: int) -> Optional[int]:
        """
        Update a companion's health by delta. Clamps to [0, 5].
        Returns new health value, or None if companion not found.
        """
        companion = self.get_companion(name)
        if companion is None:
            return None
        new_val = max(0, min(5, companion.health + delta))
        companion.health = new_val
        return new_val

    def create_snapshot(self) -> GameSnapshot:
        """
        Saves the current state for Undo functionality.
        Captures character, histories, progress tracks, and vow counter.
        """
        import datetime

        return GameSnapshot(
            timestamp=datetime.datetime.now().isoformat(),
            character_data=self.character.model_dump(),
            log_history=self.log_history.copy(),
            chat_history=[m.copy() for m in self.chat_history],
            extra_data={
                "progress_tracks": {
                    k: v.model_dump() for k, v in self.progress_tracks.items()
                },
                "next_vow_id": self._next_vow_id,
                "turn_the_tide_bonus": self._turn_the_tide_bonus,
            },
        )

    def load_snapshot(self, snapshot: GameSnapshot) -> None:
        """
        Restores the state from a snapshot.
        This is where Pydantic shines - it validates the data coming back in.
        """
        self.character = IronswornCharacter.model_validate(snapshot.character_data)
        self.log_history = snapshot.log_history.copy()
        self.chat_history = list(getattr(snapshot, "chat_history", []) or [])

        # Restore progress tracks and vow counter from extra_data
        extra = getattr(snapshot, "extra_data", None) or {}
        tracks_raw = extra.get("progress_tracks", {})
        self.progress_tracks = {
            k: ProgressTrack.model_validate(v) for k, v in tracks_raw.items()
        }
        self._next_vow_id = extra.get("next_vow_id", 0)
        self._turn_the_tide_bonus = extra.get("turn_the_tide_bonus", False)
