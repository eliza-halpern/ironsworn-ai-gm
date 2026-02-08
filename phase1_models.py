from typing import List, Dict, Any, Optional
from core_architecture import IGameState, GameSnapshot
from ironsworn_models import IronswornCharacter, ProgressTrack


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
        # Active progress tracks keyed by type ("combat", "journey")
        self.progress_tracks: Dict[str, ProgressTrack] = {}

    # --- Progress track management ---

    def get_track(self, track_type: str) -> Optional[ProgressTrack]:
        """Get the active track of a given type (combat, journey, etc.)."""
        return self.progress_tracks.get(track_type)

    def set_track(self, track_type: str, track: ProgressTrack) -> None:
        """Set or replace the active track of a given type."""
        self.progress_tracks[track_type] = track

    def remove_track(self, track_type: str) -> Optional[ProgressTrack]:
        """Remove and return the active track of a given type."""
        return self.progress_tracks.pop(track_type, None)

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
            # Clamp manually just to be safe before setting, or let Pydantic raise error
            # For Phase 1 PoC, we clamp to avoid crashes during gameplay
            new_val = max(-6, min(10, new_val))
            self.character.momentum.current = new_val
            return new_val

        # Handle Health
        if key == "health":
            new_val = self.character.health.current + delta
            new_val = max(0, min(5, new_val))
            self.character.health.current = new_val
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

    def create_snapshot(self) -> GameSnapshot:
        """
        Saves the current state for Undo functionality.
        """
        import datetime

        return GameSnapshot(
            timestamp=datetime.datetime.now().isoformat(),
            character_data=self.character.model_dump(),
            log_history=self.log_history.copy(),
            chat_history=[m.copy() for m in self.chat_history],
        )

    def load_snapshot(self, snapshot: GameSnapshot) -> None:
        """
        Restores the state from a snapshot.
        This is where Pydantic shines - it validates the data coming back in.
        """
        self.character = IronswornCharacter.model_validate(snapshot.character_data)
        self.log_history = snapshot.log_history.copy()
        self.chat_history = list(getattr(snapshot, "chat_history", []) or [])
