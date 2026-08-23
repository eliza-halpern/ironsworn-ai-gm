"""
ruleir.sheet — a character sheet whose shape comes from the IR, not from Python.

Replaces core/models.py's IronswornCharacter and the bounds scattered through
game/state.py. Every clamp, every maximum, every escalation rule is read from a
SheetSchema, so a system with "armour class" and "spell slots" needs no code
change to hold a character.

Two corrections from the audit land here:

  D-006  Momentum reset scales with debilities as 2 / 1 / 0 (SRD:213) — NOT
         linearly. Max momentum is separately linear at 10 - count (SRD:232);
         the old engine had max right and reset unimplemented.
  D-005  Initiative is real state (SRD:1365), not something the LLM infers from
         narration.
"""

from __future__ import annotations

import copy
import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from ruleir.expr import ExpressionEvaluator
from ruleir.schema import ResourceDef, RuleIR, SheetSchema

__all__ = ["ProgressTrack", "Grant", "Asset", "Item", "Sheet", "SheetError"]


class SheetError(ValueError):
    """Raised on an operation the schema does not permit."""


@dataclass
class ProgressTrack:
    """
    A row of boxes filled with ticks. Box count and ticks-per-box come from the
    schema, so a system using clocks or a 6-segment track needs no new code.
    """

    name: str
    rank: str
    track_type: str = "generic"
    ticks: int = 0
    boxes: int = 10
    ticks_per_box: int = 4
    meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def max_ticks(self) -> int:
        return self.boxes * self.ticks_per_box

    @property
    def progress_score(self) -> int:
        """Fully filled boxes only — a partial box does not count (SRD:278)."""
        return self.ticks // self.ticks_per_box

    def mark(self, ticks: int) -> int:
        before = self.ticks
        self.ticks = max(0, min(self.max_ticks, self.ticks + ticks))
        return self.ticks - before

    def display(self) -> str:
        full = self.ticks // self.ticks_per_box
        partial = self.ticks % self.ticks_per_box
        bar = "■" * full + ("◧" if partial else "") + "□" * (self.boxes - full - (1 if partial else 0))
        return f"[{bar}] {full}/{self.boxes} ({self.rank})"


@dataclass
class Item:
    """One entry in a container. `size` lets a bulky item occupy two slots."""

    id: str
    name: str = ""
    size: int = 1
    tags: List[str] = field(default_factory=list)


@dataclass
class Asset:
    """
    A character asset: companion, path, combat talent, or ritual (SRD:578).

    Companions carry their own health track and can suffer harm, which is what
    the Companion Endure Harm move acts on. Other asset types leave *health*
    as None.
    """

    name: str
    category: str = "path"
    abilities: List[str] = field(default_factory=list)
    health: Optional[int] = None
    max_health: int = 5
    move_bonuses: Dict[str, int] = field(default_factory=dict)

    @property
    def is_companion(self) -> bool:
        return self.health is not None


@dataclass
class Grant:
    """A fleeting bonus awaiting a later move (SRD:955, SRD:1414)."""

    id: str
    adds: int = 0
    applies_to: List[str] = field(default_factory=list)
    uses_left: int = 1
    # Effects that fire depending on how the move this grant is spent on resolves.
    on_hit: List[Any] = field(default_factory=list)
    on_miss: List[Any] = field(default_factory=list)

    def applies(self, move_id: str) -> bool:
        return not self.applies_to or move_id in self.applies_to


class Sheet:
    """
    Live character state, bounded by a SheetSchema.

    Resource values, stats, conditions, flags and progress tracks all live here.
    Nothing about Ironsworn is hardcoded; the constructor reads defaults from the
    schema and every mutation is validated against it.
    """

    def __init__(self, schema: SheetSchema, name: str = "",
                 rng: Optional[random.Random] = None):
        self.schema = schema
        self.name = name
        self.expr = ExpressionEvaluator(rng or random.Random())

        self.stats: Dict[str, int] = {s.id: s.default for s in schema.stats}
        self.resources: Dict[str, int] = {r.id: r.default for r in schema.resources}
        self.conditions: Set[str] = set()
        self.flags: Dict[str, Any] = dict(schema.flags)
        self.tracks: Dict[str, Dict[str, ProgressTrack]] = {}
        self.grants: List[Grant] = []
        self.assets: List[Asset] = []
        self.containers: Dict[str, List[Item]] = {c.id: [] for c in schema.containers}
        self.xp_earned: int = 0
        self.xp_spent: int = 0
        # Unabsorbed part of the most recent adjust, for underflow_to.
        self.last_remainder: int = 0
        # Scopes closed this session, for once_per limits.
        self.used_once: set = set()

    # ── schema lookups ──────────────────────────────────────────────

    def _resource_def(self, key: str) -> ResourceDef:
        for r in self.schema.resources:
            if r.id == key:
                return r
        raise SheetError(f"unknown resource {key!r}")

    def eval_context(self, include_derived: bool = True) -> Dict[str, Any]:
        ctx: Dict[str, Any] = {
            **self.stats,
            **self.resources,
            **{k: v for k, v in self.flags.items()
               if isinstance(v, (int, float, bool, str))},
            **{f"{c.id}_used": self.slots_used(c.id) for c in self.schema.containers},
            # Each container's contents by name, so a rule can ask whether a
            # specific entry is present — "do you share a bond with them?"
            **{f"{c.id}_items": sorted(i.id for i in self.containers.get(c.id, []))
               for c in self.schema.containers},
            "xp_earned": self.xp_earned,
            "xp_spent": self.xp_spent,
            "xp_available": self.xp_earned - self.xp_spent,
            "conditions": sorted(self.conditions),
            "items": sorted(i.id for bucket in self.containers.values() for i in bucket),
            "stats": dict(self.stats),
        }
        if include_derived:
            ctx.update(self.derived_values(ctx))
        return ctx

    def derived_values(self, base: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Evaluate the schema's derived expressions against the live sheet."""
        scope = base if base is not None else self.eval_context(include_derived=False)
        out: Dict[str, Any] = {}
        for name, expression in self.schema.derived.items():
            try:
                out[name] = self.expr.evaluate(expression, {**scope, **out}).value
            except Exception as exc:
                raise SheetError(f"derived value {name!r} failed: {exc}") from exc
        return out

    def resource_max(self, key: str) -> int:
        """Effective maximum, honouring any max_expr (SRD:232 for momentum)."""
        rd = self._resource_def(key)
        if rd.max_expr:
            return int(self.expr.eval_int(rd.max_expr, self.eval_context()).value)
        return rd.max

    def resource_reset(self, key: str) -> int:
        """
        Reset value, honouring reset_expr.

        Ironsworn's momentum reset is 2 / 1 / 0 by debility count (SRD:213), a
        step function rather than a linear one — expressed as a nested ternary
        in the IR rather than as arithmetic.
        """
        rd = self._resource_def(key)
        if rd.reset_expr:
            return int(self.expr.eval_int(rd.reset_expr, self.eval_context()).value)
        return rd.reset if rd.reset is not None else rd.default

    # ── reads ───────────────────────────────────────────────────────

    def get(self, key: str, default: int = 0) -> int:
        if key in self.stats:
            return self.stats[key]
        if key in self.resources:
            return self.resources[key]
        if key in self.flags:
            value = self.flags[key]
            return int(value) if isinstance(value, (int, bool)) else default
        return default

    def has_condition(self, condition: str) -> bool:
        return condition in self.conditions

    # ── writes ──────────────────────────────────────────────────────

    def set_resource(self, key: str, value: int) -> int:
        rd = self._resource_def(key)
        self.resources[key] = max(rd.min, min(self.resource_max(key), int(value)))
        return self.resources[key]

    def adjust(self, key: str, delta: int) -> Tuple[int, bool]:
        """
        Change a resource by *delta*, clamped to the schema.

        Returns ``(new_value, underflowed)``. ``underflowed`` is True when a
        decrease was requested at the minimum — Ironsworn turns that into the
        Face a Setback move (SRD:226) rather than silently absorbing it.
        """
        if key in self.stats:
            sd = next(s for s in self.schema.stats if s.id == key)
            self.stats[key] = max(sd.min, min(sd.max, self.stats[key] + delta))
            return self.stats[key], False

        rd = self._resource_def(key)
        current = self.resources[key]
        cap = self.resource_max(key)
        wanted = current + delta
        clamped = max(rd.min, min(cap, wanted))
        # The part of the change the track could not absorb. Ironsworn converts
        # it: damage past 0 health becomes lost momentum (SRD:1589). Reporting
        # the requested delta instead would over-charge.
        self.last_remainder = abs(wanted - clamped)
        underflowed = delta < 0 and clamped == rd.min and self.last_remainder > 0
        overflowed = delta > 0 and clamped >= cap
        self.resources[key] = clamped
        return clamped, (underflowed or overflowed)

    def set_flag(self, key: str, value: Any) -> Any:
        self.flags[key] = value
        return value

    def add_condition(self, condition: str) -> bool:
        """
        Mark a condition, escalating if it is already present (wounded -> maimed).

        Returns True if anything changed. Also re-clamps resources whose maximum
        depends on the condition count.
        """
        known = {c.id for c in self.schema.conditions}
        if condition not in known:
            raise SheetError(f"unknown condition {condition!r}")

        cd = next(c for c in self.schema.conditions if c.id == condition)
        if condition in self.conditions:
            if cd.escalates_to and cd.escalates_to not in self.conditions:
                self.conditions.add(cd.escalates_to)
                self._reclamp()
                return True
            return False

        # Do not re-grant a condition the character has already escalated past.
        if cd.escalates_to and cd.escalates_to in self.conditions:
            return False

        self.conditions.add(condition)
        self._reclamp()
        return True

    def remove_condition(self, condition: str) -> bool:
        if condition in self.conditions:
            self.conditions.discard(condition)
            self._reclamp()
            return True
        return False

    def _reclamp(self) -> None:
        """Re-apply maxima after a change that may have lowered them."""
        for rd in self.schema.resources:
            cap = self.resource_max(rd.id)
            if self.resources[rd.id] > cap:
                self.resources[rd.id] = cap

    def check_resource_conditions(self) -> List[str]:
        """
        Apply conditions triggered by a resource hitting zero.

        Only grants the first tier. Escalation (wounded -> maimed) belongs to the
        suffer moves, which is why this is safe to call every turn.
        """
        granted: List[str] = []
        for cd in self.schema.conditions:
            if not cd.on_resource_zero:
                continue
            if self.resources.get(cd.on_resource_zero, 1) == 0:
                if cd.id not in self.conditions and (
                    not cd.escalates_to or cd.escalates_to not in self.conditions
                ):
                    self.conditions.add(cd.id)
                    granted.append(cd.id)
        if granted:
            self._reclamp()
        return granted

    # ── progress tracks ─────────────────────────────────────────────

    def add_track(self, track_type: str, name: str, rank: str, **meta) -> ProgressTrack:
        cfg = self.schema.tracks
        track = ProgressTrack(name=name, rank=rank, track_type=track_type,
                              boxes=cfg.boxes, ticks_per_box=cfg.ticks_per_box, meta=meta)
        self.tracks.setdefault(track_type, {})[name] = track
        return track

    def clear_scope(self, scope: str) -> None:
        """
        Release once-per-<scope> limits. Without this a "once per fight" limit
        is really once per character, since nothing would ever reset it.
        """
        self.used_once = {k for k in self.used_once if not k.endswith(f"@{scope}")}

    def rank_ladder(self) -> List[str]:
        return [r.id for r in self.schema.tracks.ranks]

    def set_track_rank(self, track: ProgressTrack, rank: Optional[str] = None,
                       delta: int = 0) -> str:
        """Set or shift a track's rank, clamped to the ladder's ends."""
        ladder = self.rank_ladder()
        if rank:
            if rank not in ladder:
                raise SheetError(f"unknown rank {rank!r}")
            track.rank = rank
        elif delta and track.rank in ladder:
            i = ladder.index(track.rank)
            track.rank = ladder[max(0, min(len(ladder) - 1, i + delta))]
        return track.rank

    def unmark(self, track: ProgressTrack, ticks: int) -> int:
        """Remove ticks. Returns how many were actually removed."""
        before = track.ticks
        track.ticks = max(0, track.ticks - max(0, ticks))
        return before - track.ticks

    def get_track(self, track_type: str, name: Optional[str] = None) -> Optional[ProgressTrack]:
        bucket = self.tracks.get(track_type, {})
        if not bucket:
            return None
        if name:
            return bucket.get(name)
        if len(bucket) == 1:
            return next(iter(bucket.values()))
        return max(bucket.values(), key=lambda t: t.ticks)

    def remove_track(self, track_type: str, name: Optional[str] = None) -> Optional[ProgressTrack]:
        bucket = self.tracks.get(track_type, {})
        if not bucket:
            return None
        key = name if name else (next(iter(bucket)) if len(bucket) == 1 else None)
        if key is None:
            return None
        removed = bucket.pop(key, None)
        if not bucket:
            self.tracks.pop(track_type, None)
        return removed

    def tracks_of(self, track_type: str) -> Dict[str, ProgressTrack]:
        return dict(self.tracks.get(track_type, {}))

    # ── containers ──────────────────────────────────────────────────

    def _container_def(self, container: str):
        for c in self.schema.containers:
            if c.id == container:
                return c
        raise SheetError(f"unknown container {container!r}")

    def capacity(self, container: str) -> int:
        """Slots available. May be an expression — Blades reads the load level."""
        cd = self._container_def(container)
        if cd.unlimited:
            return 10 ** 6
        if isinstance(cd.capacity, str):
            return int(self.expr.eval_int(cd.capacity, self.eval_context()).value)
        return int(cd.capacity)

    def slots_used(self, container: str) -> int:
        return sum(i.size for i in self.containers.get(container, []))

    def slots_free(self, container: str) -> int:
        return max(0, self.capacity(container) - self.slots_used(container))

    def is_full(self, container: str) -> bool:
        return self.slots_used(container) >= self.capacity(container)

    def has_item(self, container: str, item_id: str) -> bool:
        return any(i.id == item_id for i in self.containers.get(container, []))

    def add_item(self, container: str, item: Item) -> bool:
        """Add an item. Returns whether the container became full."""
        self._container_def(container)
        self.containers.setdefault(container, []).append(item)
        return self.is_full(container)

    def remove_item(self, container: str, item_id: str) -> bool:
        bucket = self.containers.get(container, [])
        for i, item in enumerate(bucket):
            if item.id == item_id:
                bucket.pop(i)
                return True
        return False

    # ── assets and companions ───────────────────────────────────────

    def add_asset(self, asset: Asset) -> Asset:
        self.assets.append(asset)
        return asset

    def get_companion(self, name: Optional[str] = None) -> Optional[Asset]:
        for asset in self.assets:
            if asset.is_companion and (name is None or asset.name.lower() == name.lower()):
                return asset
        return None

    def adjust_companion_health(self, name: str, delta: int) -> Optional[int]:
        companion = self.get_companion(name)
        if companion is None:
            return None
        companion.health = max(0, min(companion.max_health, (companion.health or 0) + delta))
        return companion.health

    def asset_bonus(self, move_id: str) -> int:
        """Total adds this character's assets contribute to *move_id*."""
        return sum(a.move_bonuses.get(move_id, 0) for a in self.assets)

    # ── grants ──────────────────────────────────────────────────────

    def add_grant(self, grant: Grant) -> None:
        self.grants.append(grant)

    def consume_grants(self, move_id: str) -> int:
        """Spend any fleeting bonuses applying to *move_id*, returning total adds."""
        total = 0
        remaining: List[Grant] = []
        for grant in self.grants:
            if grant.applies(move_id):
                total += grant.adds
                grant.uses_left -= 1
                if grant.uses_left > 0:
                    remaining.append(grant)
            else:
                remaining.append(grant)
        self.grants = remaining
        return total

    # ── serialisation ───────────────────────────────────────────────

    def to_dict(self) -> Dict[str, Any]:
        """
        A plain dict. This is deliberately the storage form: it drops straight
        into a LangGraph TypedDict field and into a Postgres JSONB column
        without a translation layer.
        """
        return {
            "name": self.name,
            "stats": dict(self.stats),
            "resources": dict(self.resources),
            "conditions": sorted(self.conditions),
            "flags": copy.deepcopy(self.flags),
            "xp_earned": self.xp_earned,
            "xp_spent": self.xp_spent,
            "tracks": {
                ttype: {
                    name: {
                        "name": t.name, "rank": t.rank, "track_type": t.track_type,
                        "ticks": t.ticks, "boxes": t.boxes,
                        "ticks_per_box": t.ticks_per_box, "meta": copy.deepcopy(t.meta),
                    }
                    for name, t in bucket.items()
                }
                for ttype, bucket in self.tracks.items()
            },
            "grants": [
                {"id": g.id, "adds": g.adds, "applies_to": list(g.applies_to),
                 "uses_left": g.uses_left}   # conditional effects are re-derived from the IR
                for g in self.grants
            ],
            "containers": {k: [{"id": i.id, "name": i.name, "size": i.size,
                                "tags": list(i.tags)} for i in v]
                           for k, v in self.containers.items()},
            "assets": [
                {"name": a.name, "category": a.category, "abilities": list(a.abilities),
                 "health": a.health, "max_health": a.max_health,
                 "move_bonuses": dict(a.move_bonuses)}
                for a in self.assets
            ],
        }

    @classmethod
    def from_dict(cls, schema: SheetSchema, data: Dict[str, Any],
                  rng: Optional[random.Random] = None) -> "Sheet":
        sheet = cls(schema, name=data.get("name", ""), rng=rng)
        sheet.stats.update(data.get("stats", {}))
        sheet.resources.update(data.get("resources", {}))
        sheet.conditions = set(data.get("conditions", []))
        sheet.flags.update(data.get("flags", {}))
        sheet.xp_earned = data.get("xp_earned", 0)
        sheet.xp_spent = data.get("xp_spent", 0)
        for ttype, bucket in data.get("tracks", {}).items():
            for name, td in bucket.items():
                sheet.tracks.setdefault(ttype, {})[name] = ProgressTrack(
                    name=td["name"], rank=td["rank"], track_type=td.get("track_type", ttype),
                    ticks=td.get("ticks", 0), boxes=td.get("boxes", schema.tracks.boxes),
                    ticks_per_box=td.get("ticks_per_box", schema.tracks.ticks_per_box),
                    meta=td.get("meta", {}),
                )
        sheet.grants = [Grant(**g) for g in data.get("grants", [])]
        sheet.assets = [Asset(**a) for a in data.get("assets", [])]
        for cid, items in data.get("containers", {}).items():
            sheet.containers[cid] = [Item(**i) for i in items]
        return sheet

    @classmethod
    def create(cls, ir: RuleIR, name: str = "", rng: Optional[random.Random] = None) -> "Sheet":
        return cls(ir.sheet, name=name, rng=rng)
