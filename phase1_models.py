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
        # Active progress tracks — nested by type, then by name:
        # { "combat": {"Goblin": TrackObj, "Wolf": TrackObj},
        #   "journey": {"Journey to Highcrag": TrackObj},
        #   "vow": {"Slay the Dragon": TrackObj} }
        self.progress_tracks: Dict[str, Dict[str, ProgressTrack]] = {}
        # Turn the Tide: +1 adds to the next strike/clash after activation
        self._turn_the_tide_bonus: bool = False

    # --- Progress track management ---

    def get_track(self, track_type: str, name: str = None) -> Optional[ProgressTrack]:
        """Get a track by type and optional name.

        - If *name* is provided, return that specific named track.
        - If *name* is ``None`` and exactly one track of that type exists,
          return it (smart default for singletons like "combat").
        - If multiple tracks exist and no name is given, return the one with
          the highest ``ticks`` (proxy for "most recently updated").
        """
        bucket = self.progress_tracks.get(track_type, {})
        if not bucket:
            return None
        if name:
            return bucket.get(name)
        if len(bucket) == 1:
            return next(iter(bucket.values()))
        # Multiple tracks: return the most-progressed one
        return max(bucket.values(), key=lambda t: t.ticks)

    def set_track(self, track_type: str, name: str, track: ProgressTrack) -> None:
        """Set or replace a named track within a type bucket."""
        if track_type not in self.progress_tracks:
            self.progress_tracks[track_type] = {}
        self.progress_tracks[track_type][name] = track

    def remove_track(self, track_type: str, name: str = None) -> Optional[ProgressTrack]:
        """Remove a specific named track (or the only track if *name* is None)."""
        bucket = self.progress_tracks.get(track_type, {})
        if not bucket:
            return None
        if name:
            removed = bucket.pop(name, None)
        elif len(bucket) == 1:
            key = next(iter(bucket))
            removed = bucket.pop(key)
        else:
            return None
        # Clean up empty type buckets
        if not bucket and track_type in self.progress_tracks:
            del self.progress_tracks[track_type]
        return removed

    def find_best_track(self, track_type: str) -> Optional[Tuple[str, ProgressTrack]]:
        """
        Find the track of a given track_type with the highest progress score.
        Returns ``(name, track)`` or ``None`` if no tracks of that type exist.
        """
        bucket = self.progress_tracks.get(track_type, {})
        if not bucket:
            return None
        best_name = max(bucket, key=lambda n: bucket[n].progress_score)
        return best_name, bucket[best_name]

    def find_tracks_by_type(self, track_type: str) -> Dict[str, ProgressTrack]:
        """Returns a *copy* of all active tracks matching the given track_type."""
        return dict(self.progress_tracks.get(track_type, {}))

    def has_tracks(self, track_type: str) -> bool:
        """Return True if at least one track of *track_type* exists."""
        return bool(self.progress_tracks.get(track_type))

    @property
    def effective_momentum_max(self) -> int:
        """Momentum max is reduced by 1 for each active debility."""
        return max(0, 10 - len(self.character.debilities))

    def check_and_apply_conditions(self) -> List[str]:
        """
        Safety-net check: apply INITIAL conditions when resources hit 0.
        Returns human-readable messages for newly added conditions.

        IMPORTANT: This function does NOT escalate conditions
        (Wounded→Maimed, Shaken→Corrupted). Escalation is handled
        exclusively by the suffer move chain (endure_harm / endure_stress)
        on a miss with the resource at 0. Calling this every turn is safe
        because it only grants the first-tier condition once.
        """
        messages: List[str] = []
        debils = self.character.debilities

        # Health == 0: Grant Wounded (first time only — no escalation)
        if self.character.health.current == 0:
            if Condition.WOUNDED not in debils and Condition.MAIMED not in debils:
                debils.add(Condition.WOUNDED)
                messages.append("💀 Gained condition: Wounded")

        # Spirit == 0: Grant Shaken (first time only — no escalation)
        if self.character.spirit.current == 0:
            if Condition.SHAKEN not in debils and Condition.CORRUPTED not in debils:
                debils.add(Condition.SHAKEN)
                messages.append("💀 Gained condition: Shaken")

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

        # Serialize nested progress_tracks: {type: {name: track_dump}}
        serialized_tracks: Dict[str, Dict] = {}
        for track_type, bucket in self.progress_tracks.items():
            serialized_tracks[track_type] = {
                name: track.model_dump() for name, track in bucket.items()
            }

        return GameSnapshot(
            timestamp=datetime.datetime.now().isoformat(),
            character_data=self.character.model_dump(),
            log_history=self.log_history.copy(),
            chat_history=[m.copy() for m in self.chat_history],
            extra_data={
                "progress_tracks": serialized_tracks,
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

        # Restore nested progress tracks from extra_data
        extra = getattr(snapshot, "extra_data", None) or {}
        tracks_raw = extra.get("progress_tracks", {})
        self.progress_tracks = {}
        for track_type, bucket_raw in tracks_raw.items():
            if isinstance(bucket_raw, dict):
                # Check if this is a nested dict (new format) or a flat
                # ProgressTrack dump (legacy format).
                first_val = next(iter(bucket_raw.values()), None)
                if isinstance(first_val, dict) and "name" in first_val:
                    # New nested format: {type: {name: track_dump}}
                    self.progress_tracks[track_type] = {
                        name: ProgressTrack.model_validate(td)
                        for name, td in bucket_raw.items()
                    }
                else:
                    # Legacy flat format: the bucket_raw IS a single track dump
                    track = ProgressTrack.model_validate(bucket_raw)
                    self.progress_tracks.setdefault(track.track_type, {})[track.name] = track
        self._turn_the_tide_bonus = extra.get("turn_the_tide_bonus", False)
