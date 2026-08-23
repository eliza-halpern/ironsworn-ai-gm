"""
ruleir.party — several characters sharing a session.

The design constraint that shapes this: an LLM-controlled party member uses the
same harness as a human one. There is no "NPC ally" code path. A member is a
Sheet plus a Controller, and the only difference between a person and a model is
which Controller answers.

That mirrors the Narrator protocol, where a scripted stub and a live model are
interchangeable, and it means multiplayer and solo-with-companions are the same
feature rather than two.

Ironsworn's party rules fall into three patterns, and the SRD is explicit about
each:

  shared state        "you share the same supply value" (SRD:1015);
                      "you share a progress track" for a common quest, journey
                      or fight (SRD:292)
  group roll          "only one of you makes this roll for the group"
                      (SRD:1039) — but the distribution of the result differs
                      per move: Make Camp lets each member choose their own
                      benefit, Forge a Bond gives everyone a tick and only the
                      roller the momentum, Reach Your Destination gives the
                      roller everything
  per-character roll  "each of you make your own move to Enter the Fray"
                      (SRD:1352)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, Iterator, List, Optional, Protocol

from ruleir.effects import PendingChoice
from ruleir.schema import RuleIR
from ruleir.sheet import ProgressTrack, Sheet

__all__ = ["Controller", "ScriptedController", "Member", "Party"]


class Controller(Protocol):
    """
    Whatever decides for a character. A human UI and a model implement the same
    thing, so nothing downstream knows which it is talking to.
    """

    def choose(self, pending: PendingChoice) -> List[int]: ...


@dataclass
class ScriptedController:
    """A fixed set of answers. Used by tests, replay, and the harness."""

    picks: List[int] = field(default_factory=lambda: [0])
    name: str = "scripted"

    def choose(self, pending: PendingChoice) -> List[int]:
        # Key on the decision rather than call order, so adding a choice
        # elsewhere does not shift every later answer.
        index = self.picks[hash(pending.prompt) % len(self.picks)] if self.picks else 0
        return [min(index, len(pending.options) - 1)]


@dataclass
class Member:
    id: str
    sheet: Sheet
    controller: Controller


class Party:
    """
    A group of characters, with the sharing rules the IR declares.

    Sharing is read from the schema rather than hardcoded: a resource marked
    shared is one value the party holds in common, and a track type marked
    shared is one track everyone marks. A system with no party rules declares
    neither and behaves exactly as before.
    """

    def __init__(self, ir: RuleIR, members: Optional[List[Member]] = None):
        self.ir = ir
        self.members: List[Member] = list(members or [])

    # ── membership ──────────────────────────────────────────────────

    def add(self, member: Member) -> Member:
        if any(m.id == member.id for m in self.members):
            raise ValueError(f"duplicate member {member.id!r}")
        self.members.append(member)
        return member

    def get(self, member_id: str) -> Optional[Member]:
        return next((m for m in self.members if m.id == member_id), None)

    def others(self, member_id: str) -> List[Member]:
        return [m for m in self.members if m.id != member_id]

    def sheets(self) -> List[Sheet]:
        return [m.sheet for m in self.members]

    def __len__(self) -> int:
        return len(self.members)

    def __iter__(self) -> Iterator[Member]:
        return iter(self.members)

    # ── what the IR says is shared ──────────────────────────────────

    def shared_resources(self) -> List[str]:
        return [r.id for r in self.ir.sheet.resources if r.shared]

    def shared_track_types(self) -> List[str]:
        return list(self.ir.sheet.tracks.shared_types)

    def is_shared_resource(self, resource: str) -> bool:
        return resource in self.shared_resources()

    def is_shared_track(self, track_type: str) -> bool:
        return track_type in self.shared_track_types()

    # ── keeping shared state in step ────────────────────────────────

    def sync_resource(self, resource: str, value: int) -> None:
        """
        Push a shared resource to every member.

        SRD:1015 — "you share the same supply value ... each of you adjust your
        supply track." Modelled as one value mirrored rather than as a party
        object, so a member's sheet remains complete on its own and can be
        saved, replayed or handed to a solo session unchanged.
        """
        for member in self.members:
            if resource in member.sheet.resources:
                member.sheet.resources[resource] = value

    def sync_track(self, track_type: str, track: ProgressTrack) -> None:
        """Mirror a shared track onto every member (SRD:292)."""
        for member in self.members:
            bucket = member.sheet.tracks.setdefault(track_type, {})
            existing = bucket.get(track.name)
            if existing is None:
                bucket[track.name] = ProgressTrack(
                    name=track.name, rank=track.rank, track_type=track_type,
                    ticks=track.ticks, boxes=track.boxes,
                    ticks_per_box=track.ticks_per_box)
            else:
                existing.ticks = track.ticks
                existing.rank = track.rank

    def sync_all(self, source: Sheet) -> None:
        """Mirror every shared resource and track from *source* to the rest."""
        for resource in self.shared_resources():
            if resource in source.resources:
                self.sync_resource(resource, source.resources[resource])
        for track_type in self.shared_track_types():
            for track in source.tracks_of(track_type).values():
                self.sync_track(track_type, track)

    # ── distribution ────────────────────────────────────────────────

    def targets(self, scope: str, roller_id: str, ally_id: Optional[str] = None) -> List[Sheet]:
        """
        Which sheets an effect at *scope* applies to.

          self    the character who rolled
          party   everyone, including the roller
          allies  everyone except the roller
          ally    one named other member
        """
        roller = self.get(roller_id)
        if scope == "party":
            return self.sheets()
        if scope == "allies":
            return [m.sheet for m in self.others(roller_id)]
        if scope == "ally":
            target = self.get(ally_id) if ally_id else None
            return [target.sheet] if target else []
        return [roller.sheet] if roller else []
