"""
ruleir.schema — the Rule IR: a declarative representation of an RPG system.

The IR is the pivot of this project. It is simultaneously:

  * the format a generic engine executes,
  * the target an ingestion pipeline extracts into, and
  * the artefact two implementations are diffed against.

Those three jobs constrain the design. It must be executable (a closed set of
effect ops, no embedded code), diffable (stable ids, canonical ordering), and
extractable — which means its shape follows how rulebooks actually present
rules (trigger, roll, outcome tiers, consequences) rather than how any
particular engine happens to be organised.

See docs/roadmap/02-phase-1-rule-ir.md for the design rationale.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = [
    "Layer", "Provenance", "StatDef", "ResourceDef", "ConditionDef", "RankDef",
    "TrackConfig", "SheetSchema", "Tier", "MatchModifier", "ResolutionProfile",
    "Effect", "AdjustEffect", "SetEffect", "AddConditionEffect", "RemoveConditionEffect",
    "MarkProgressEffect", "ClearProgressEffect", "UnmarkProgressEffect",
    "CreateTrackEffect", "SetRankEffect", "AwardXpEffect",
    "AddItemEffect", "RemoveItemEffect",
    "ContainerDef", "RollTableEffect", "InvokeMoveEffect",
    "ChooseEffect", "ChooseOption", "GrantOptionEffect", "Outcome", "OutcomeRule",
    "Trigger", "TriggerBonus", "RerollOption",
    "RollOption", "Move", "TableRow", "Table", "RuleIR",
]


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Layer(str, Enum):
    """
    Which claim a definition is making.

    ``canonical`` asserts what the rulebook says — falsifiable against the
    source, and the only layer an extractor is scored on. ``house`` is a
    deliberate rules variant. ``guards`` are agent-behaviour constraints that
    are not game rules at all and apply across every system.
    """

    CANONICAL = "canonical"
    HOUSE = "house"
    GUARDS = "guards"


class Provenance(_Base):
    """
    Where a node came from. Required on every canonical node.

    Without this, a Phase 3 divergence cannot be triaged: there is no way to
    tell "the extractor misread page 71" from "the extractor read it correctly
    and encoded it wrong".
    """

    method: Literal["hand", "datasworn", "extracted"] = "hand"
    source: Optional[str] = None          # e.g. "SRD:919" or "Ironsworn Rulebook"
    page: Optional[int] = None
    span: Optional[List[int]] = Field(default=None, min_length=2, max_length=2)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


# ══════════════════════════════════════════════════════════════════
#  Sheet — the character schema, as data
# ══════════════════════════════════════════════════════════════════

class StatDef(_Base):
    id: str
    name: str
    min: int = 0
    max: int = 5
    default: int = 1
    domain: Optional[str] = None          # narrative guidance for the classifier


class ResourceDef(_Base):
    """A track with a current value: health, spirit, supply, momentum."""

    id: str
    name: Optional[str] = None
    min: int = 0
    max: int = 5
    default: int = 5
    # Expressions, evaluated against the live sheet. Ironsworn's max momentum is
    # "10 - count(conditions)" (SRD:232) and its reset is 2/1/0 by debility
    # count (SRD:213) — note the reset is NOT linear.
    max_expr: Optional[str] = None
    reset: Optional[int] = None
    reset_expr: Optional[str] = None
    # Move to make when a decrease is attempted at minimum (Ironsworn: Face a
    # Setback at -6 momentum, SRD:226).
    on_underflow_move: Optional[str] = None
    # Move to make when the maximum is reached. Ironsworn resources drain toward
    # zero; Blades stress fills toward nine and then triggers trauma. Same shape,
    # opposite direction, and only one end of it used to be expressible (W7).
    on_overflow_move: Optional[str] = None
    # Where an unabsorbed decrease goes. "If your health is 0, suffer -momentum
    # equal to any remaining -health" (SRD:1589). The *remainder* is carried,
    # not the requested delta.
    underflow_to: Optional[str] = None
    # One value the whole party holds in common. SRD:1015 — "you share the same
    # supply value ... each of you adjust your supply track."
    shared: bool = False
    # Value to reset to after an overflow fires (Blades: stress returns to 0).
    overflow_reset: Optional[int] = None


class ContainerDef(_Base):
    """
    A bounded collection of items — inventory, load, a spell satchel.

    Distinct from a resource because a resource is a *number* and a container
    has *contents*: a counter can say six of ten slots are used, but not whether
    the torch is one of them.

    Designed from two real instances rather than invented:

      Cairn   ten slots; most items take one, bulky items take two, Fatigue is a
              non-item entry that still occupies a slot, and a full inventory
              drops the character to 0 HP.
      Blades  capacity set per score by load level (3/5/6, or 5/7/8 with the
              Mule ability), items checked off as they are used.

    D&D-style spell slots are deliberately *not* modelled here: they are
    counters keyed by level, not contents, and scalar resources already cover
    them.
    """

    id: str
    name: Optional[str] = None
    # Literal, or an expression — Blades' capacity comes from the chosen load level.
    capacity: Union[int, str] = 0
    # A roster rather than a bag: Ironsworn's bond list records who you are
    # bonded with and has no slot limit (SRD:513).
    unlimited: bool = False
    # Move to make when the container fills (Cairn: reduced to 0 HP).
    on_full_move: Optional[str] = None


class ConditionDef(_Base):
    """A debility: wounded, shaken, unprepared."""

    id: str
    name: Optional[str] = None
    escalates_to: Optional[str] = None
    on_resource_zero: Optional[str] = None


class RankDef(_Base):
    id: str
    ticks_per_mark: int
    xp: int = 0
    harm_inflicted: int = 0               # what a foe of this rank deals (SRD:1336)


class TrackConfig(_Base):
    """
    Default track geometry. A track may override it at creation — Blades clocks
    pick 4, 6 or 8 segments per clock, where Ironsworn's are uniformly 10x4 (W6).
    """

    boxes: int = 10
    ticks_per_box: int = 4
    ranks: List[RankDef] = Field(default_factory=list)
    # Track types a party holds in common. SRD:292 — "when you and your allies
    # are working together to resolve a challenge ... you share a progress
    # track and mark progress together."
    shared_types: List[str] = Field(default_factory=list)
    # Sizes a track may be created with. Empty means only the default.
    allowed_sizes: List[int] = Field(default_factory=list)


class SheetSchema(_Base):
    """
    Replaces a hardcoded character model. Every bound the engine enforces comes
    from here rather than from Python constants.
    """

    stats: List[StatDef] = Field(default_factory=list)
    resources: List[ResourceDef] = Field(default_factory=list)
    conditions: List[ConditionDef] = Field(default_factory=list)
    containers: List[ContainerDef] = Field(default_factory=list)
    tracks: TrackConfig = Field(default_factory=TrackConfig)
    # Simple typed fields with no track semantics, e.g. Ironsworn's initiative
    # boolean (SRD:1365) or a weapon class.
    flags: Dict[str, Any] = Field(default_factory=dict)
    # Named axes a roll can be positioned on, beyond the outcome tier. Blades
    # sets a position (controlled/risky/desperate) and an effect level before
    # every action roll, and its outcome table reads both (W8).
    axes: Dict[str, List[str]] = Field(default_factory=dict)
    # Values computed from the rest of the sheet, as expressions. Keeps
    # system-specific arithmetic out of the runtime: Ironsworn's harm is
    # "2 if weapon == 'deadly' else 1" (SRD:396), which a d20 system would
    # simply not declare.
    derived: Dict[str, str] = Field(default_factory=dict)

    def stat_ids(self) -> List[str]:
        return [s.id for s in self.stats]

    def resource_ids(self) -> List[str]:
        return [r.id for r in self.resources]


# ══════════════════════════════════════════════════════════════════
#  Resolution — dice as data
# ══════════════════════════════════════════════════════════════════

class Tier(_Base):
    """
    One possible outcome band. Tiers are tested in order; the first whose
    ``when`` holds wins, so a final ``when: "true"`` acts as the fallthrough.
    """

    id: str
    when: str
    name: Optional[str] = None


class MatchModifier(_Base):
    """
    A condition that reclassifies an outcome. Ironsworn's match (SRD:157) is
    narrative only, so ``promotes`` is empty and only ``cue`` is set — the
    mechanical amplification the old engine applied was not a rule (D-002).
    """

    id: str
    when: str
    promotes: Dict[str, str] = Field(default_factory=dict)
    cue: Optional[str] = None


class ResolutionProfile(_Base):
    """
    How a roll is turned into an outcome. One profile per resolution style;
    a system may have several (Ironsworn has an action roll and a progress roll).
    """

    id: str
    # A pool rolled once and exposed to every later expression as `dice`, for
    # systems that read a set rather than a sum. Blades' critical is
    # "count_matching(dice, 6) >= 2", which no threshold on a total can express.
    pool: Optional[str] = None            # e.g. "pool(action_rating, 6)"
    score: str                            # e.g. "min(10, 1d6 + stat + adds)" or "highest(dice)"
    challenge: List[str] = Field(default_factory=list)   # e.g. ["1d10", "1d10"]
    tiers: List[Tier] = Field(default_factory=list)
    modifiers: List[MatchModifier] = Field(default_factory=list)
    # Ironsworn ignores momentum entirely on progress rolls (SRD:288).
    allow_momentum_burn: bool = False
    negative_momentum_cancels_die: bool = False


# ══════════════════════════════════════════════════════════════════
#  Effects — a closed op vocabulary
# ══════════════════════════════════════════════════════════════════

class _EffectBase(_Base):
    # Optional guard, evaluated against the sheet before the effect applies.
    when: Optional[str] = None


class AdjustEffect(_EffectBase):
    op: Literal["adjust"] = "adjust"
    target: str
    value: Union[int, str]                # literal or expression
    # Whose track this affects.
    #   self     the character making the move
    #   companion  a companion asset's own health track (SRD:582)
    #   party    every member, including the roller (SRD:1015)
    #   allies   every member except the roller
    #   ally     one named member — Aid Your Ally hands the benefit over
    scope: Literal["self", "companion", "party", "allies", "ally"] = "self"


class SetEffect(_EffectBase):
    op: Literal["set"] = "set"
    target: str
    value: Union[int, bool, str]


class AddConditionEffect(_EffectBase):
    op: Literal["add_condition"] = "add_condition"
    condition: str


class RemoveConditionEffect(_EffectBase):
    op: Literal["remove_condition"] = "remove_condition"
    condition: str


class MarkProgressEffect(_EffectBase):
    op: Literal["mark_progress"] = "mark_progress"
    track_type: str
    track: Optional[str] = None           # None = the active track of that type
    # Number of marks. Ironsworn marks once per point of harm (SRD:300), so a
    # 3-harm strike on a dangerous foe marks 3 times.
    times: Union[int, str] = 1
    # "rank" uses the track's rank to size each mark; "flat" marks `ticks`
    # regardless. Bonds always mark 1 tick and are not given a rank (SRD:265),
    # which the rank-only version could not express.
    mode: Literal["rank", "flat"] = "rank"
    ticks: int = 1
    # Who marks. SRD:1272 — "each of you may mark a tick on your bond progress
    # track", where only the roller takes the move's other benefits.
    scope: Literal["self", "party", "allies", "ally"] = "self"


class ClearProgressEffect(_EffectBase):
    op: Literal["clear_progress"] = "clear_progress"
    track_type: str
    track: Optional[str] = None


class AddItemEffect(_EffectBase):
    op: Literal["add_item"] = "add_item"
    container: str
    item: str
    name: Optional[str] = None
    size: Union[int, str] = 1
    tags: List[str] = Field(default_factory=list)


class RemoveItemEffect(_EffectBase):
    op: Literal["remove_item"] = "remove_item"
    container: str
    item: str


class CreateTrackEffect(_EffectBase):
    """
    Start a progress track. Ironsworn's Enter the Fray, Undertake a Journey and
    Swear an Iron Vow each begin by setting a rank; without this no track ever
    existed, so three progress moves could never fire.
    """

    op: Literal["create_track"] = "create_track"
    track_type: str
    name: Optional[str] = None            # None = ask, or use a default
    rank: Optional[str] = None            # None = ask, or use default_rank
    default_rank: Optional[str] = None
    boxes: Optional[int] = None           # override the system default (Blades clocks)
    replace: bool = False                 # reuse an existing track of the same name


class UnmarkProgressEffect(_EffectBase):
    """
    Remove progress. "Clear the bond", "clear all but one filled progress",
    "for each -momentum, clear 1 unit of progress per rank".
    """

    op: Literal["unmark_progress"] = "unmark_progress"
    track_type: str
    track: Optional[str] = None
    times: Union[int, str] = 1            # units to remove
    mode: Literal["rank", "flat"] = "rank"
    ticks: Optional[Union[int, str]] = None   # exact ticks, when mode is flat
    keep_boxes: Optional[int] = None      # "clear all but one filled progress"


class SetRankEffect(_EffectBase):
    """Change a track's rank. "Raise the journey's rank by one (if not already epic)"."""

    op: Literal["set_rank"] = "set_rank"
    track_type: str
    track: Optional[str] = None
    rank: Optional[str] = None            # absolute
    delta: int = 0                        # relative, clamped to the rank ladder


class AwardXpEffect(_EffectBase):
    """
    Mark experience. Fulfill Your Vow is Ironsworn's only source, and nothing
    could write it.
    """

    op: Literal["award_xp"] = "award_xp"
    value: Union[int, str] = 0
    by_rank: Optional[str] = None         # track_type whose rank sets the amount
    offset: int = 0                       # weak hit awards rank-1


class RollTableEffect(_EffectBase):
    op: Literal["roll_table"] = "roll_table"
    table: str
    # Bind the row's result so later effects can reference it.
    bind: Optional[str] = None


class InvokeMoveEffect(_EffectBase):
    """
    Run another move as part of resolving this one.

    Usually the target is named — a miss invokes Pay the Price. But several
    Ironsworn outcomes instead say to make *a move of the player's choosing,
    immediately*, with a constraint and a bonus:

        Reach Your Destination  "Make another move now (not a progress move),
                                 and add +1"                        SRD:1121
        Secure an Advantage     "Take control: Make another move now
                                 (not a progress move); when you do, add +1"  SRD:955
        Turn the Tide           "...to make a move (not a progress move).
                                 When you do, add +1"               SRD:1416
        Aid Your Ally           "making an immediate move with a +1 add"  SRD:1300

    Encoding those as a deferred `grant_option` is wrong: the book says *now*,
    where a grant lets the player narrate, rest, and collect the bonus later.
    So `move` is optional, and `player_choice` means the target is chosen at
    resolution time — subject to `exclude_resolution`, which is how
    "not a progress move" is expressed.
    """

    op: Literal["invoke_move"] = "invoke_move"
    move: Optional[str] = None
    player_choice: bool = False
    # Resolution profile ids the chosen move may not use ("not a progress move").
    exclude_resolution: List[str] = Field(default_factory=list)
    # Bonus applied to the invoked move.
    adds: int = 0
    # Effects conditional on how the invoked move resolves.
    on_hit: List["Effect"] = Field(default_factory=list)
    on_miss: List["Effect"] = Field(default_factory=list)
    args: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _needs_a_target(self):
        if not self.move and not self.player_choice:
            raise ValueError("invoke_move needs either a move id or player_choice")
        return self


class ChooseOption(_Base):
    label: str
    effects: List["Effect"] = Field(default_factory=list)
    when: Optional[str] = None            # option only offered if this holds


class ChooseEffect(_EffectBase):
    """
    A player decision. Surfaced through the orchestrator as a human-in-the-loop
    interrupt.

    This is how the book's "choose one" outcomes stay choices instead of being
    silently auto-resolved (D-010) — Face Danger's weak hit (SRD:921), Secure an
    Advantage's strong hit (SRD:955), Enter the Fray's weak hit (SRD:1354).
    """

    op: Literal["choose"] = "choose"
    prompt: str
    options: List[ChooseOption] = Field(min_length=1)
    # How many options the player picks. An expression where the number depends
    # on the sheet — Sojourn offers one more if you share a bond.
    count: Union[int, str] = 1
    # "You may not select a single option more than once" (SRD:1033).
    unique: bool = True
    # Offered to every member independently, each answering for themselves.
    # SRD:1039 — "only one of you makes this roll for the group. Each of you may
    # then choose your own benefits."
    per_member: bool = False


class GrantOptionEffect(_EffectBase):
    """
    A fleeting bonus consumed by a later move — Secure an Advantage's "+1 to
    your next move" (SRD:955), Turn the Tide's +1 (SRD:1414).
    """

    op: Literal["grant_option"] = "grant_option"
    id: str
    adds: int = 0
    applies_to: List[str] = Field(default_factory=list)   # move ids; empty = any
    expires_after: int = 1                                # in uses
    # Effects conditional on how the move the grant is spent on resolves.
    # Turn the Tide (SRD:1414) reads "add +1 and take +1 momentum on a hit... if
    # you fail to score a hit on that move, Pay the Price" — a bonus that also
    # carries a reward and a penalty depending on what it is spent on.
    on_hit: List["Effect"] = Field(default_factory=list)
    on_miss: List["Effect"] = Field(default_factory=list)


Effect = Annotated[
    Union[
        AdjustEffect, SetEffect, AddConditionEffect, RemoveConditionEffect,
        MarkProgressEffect, ClearProgressEffect, UnmarkProgressEffect,
        CreateTrackEffect, SetRankEffect, AwardXpEffect,
        AddItemEffect, RemoveItemEffect,
        RollTableEffect, InvokeMoveEffect, ChooseEffect, GrantOptionEffect,
    ],
    Field(discriminator="op"),
]

ChooseOption.model_rebuild()
GrantOptionEffect.model_rebuild()
InvokeMoveEffect.model_rebuild()


# ══════════════════════════════════════════════════════════════════
#  Moves
# ══════════════════════════════════════════════════════════════════

class RollOption(_Base):
    """One way to roll a move: a stat, a resource, or a progress score."""

    using: Literal["stat", "resource", "progress", "asset"] = "stat"
    stat: Optional[str] = None
    resource: Optional[str] = None
    track_type: Optional[str] = None
    text: Optional[str] = None            # "With speed, agility, or precision"


class TriggerBonus(_Base):
    """
    A conditional add on the roll. Five Ironsworn moves carry a "+1 if you share
    a bond" style clause, and the trigger schema had nowhere to put them.

    Most such conditions are fictional — *within a community*, *with a person
    you share a bond with* — and the sheet cannot evaluate them. So `when` is
    optional: with it the bonus applies automatically, without it the bonus is
    *offered* for the player or GM to confirm.
    """

    adds: int = 1
    text: str = ""
    when: Optional[str] = None
    applies_to: List[str] = Field(default_factory=list)   # roll option ids; empty = all


class Trigger(_Base):
    text: str = ""
    roll_options: List[RollOption] = Field(default_factory=list)
    method: Literal["player_choice", "highest", "lowest", "all"] = "player_choice"
    bonuses: List[TriggerBonus] = Field(default_factory=list)


class Outcome(_Base):
    text: str = ""
    effects: List[Effect] = Field(default_factory=list)


class OutcomeRule(_Base):
    """
    One entry in a move's outcome table, selected by condition rather than by a
    single key.

    `Move.outcomes` keyed by tier encodes *outcome = f(tier)*, which is true of
    Ironsworn and false in general. Blades in the Dark is
    *outcome = f(tier, position)* — the tier decides whether you succeed, the
    position decides what it costs, giving nine cells rather than three. Fate
    resolves on a shift count. Rules are tested in order, first match wins, so a
    system with one axis writes one condition per tier and a system with two
    writes the product.

    See docs/roadmap/second-system-findings.md (W1).
    """

    when: str                             # e.g. "tier == 'partial' and position == 'desperate'"
    text: str = ""
    effects: List[Effect] = Field(default_factory=list)
    id: Optional[str] = None              # for diffing and provenance


class RerollOption(_Base):
    """
    An offer to reroll after seeing the result.

    Structurally a sibling of momentum burn: the roll resolves, then the player
    may spend or invoke something to change it. Rerolls are among the most
    common mechanics across RPGs — advantage, Fate points, luck abilities — so a
    format without one has a real hole, even where a given system uses it once.

    `scope` names which dice may be rerolled: the whole pool, the action die
    only, or the challenge dice only.
    """

    when: Optional[str] = None            # None = always offered
    scope: Literal["any", "action", "challenge"] = "any"
    text: str = ""
    limit: int = 1                        # rerolls per roll


class Move(_Base):
    id: str
    name: str
    category: Optional[str] = None
    layer: Layer = Layer.CANONICAL
    trigger: Trigger = Field(default_factory=Trigger)
    # None means the move resolves with no roll (Pay the Price, Advance).
    resolution: Optional[str] = None
    # Outcome selection by condition, for systems whose result depends on more
    # than the tier. Checked before `outcomes`; the two are mutually exclusive
    # in practice but both are allowed so existing single-axis systems need no
    # change at all.
    outcome_rules: List[OutcomeRule] = Field(default_factory=list)
    # An expression that must hold for the move to be legal. Ironsworn's Strike
    # requires initiative and Clash requires the foe to have it (SRD:1365,
    # SRD:1387); without this, tracking initiative would be decorative.
    requires: Optional[str] = None
    requires_text: Optional[str] = None   # what to tell the player when it fails
    # An offer to reroll after seeing the result (SRD:1242 for Forge a Bond).
    reroll: Optional[RerollOption] = None
    outcomes: Dict[str, Outcome] = Field(default_factory=dict)
    # Effects applied before the roll, e.g. Enter the Fray creating a foe track.
    setup: List[Effect] = Field(default_factory=list)
    # Effects applied on any result.
    always: List[Effect] = Field(default_factory=list)
    reactive: bool = False                # triggered by the system, not the player
    # "Once per fight" (Turn the Tide, SRD:1416).
    #
    # The scope must name a *track type*, because that is what bounds it: the
    # limit resets when a track of that type starts, or when the last one ends.
    # Naming it "fight" while the track type was "combat" meant nothing ever
    # reset it, making "once per fight" silently once per character.
    once_per: Optional[str] = None        # a track_type, e.g. "combat"
    once_per_label: Optional[str] = None  # player-facing wording, e.g. "fight"
    # Guidance for the intent classifier: what this move is NOT for. Authored
    # judgment rather than anything extractable, but per-system, so it lives in
    # the IR instead of in a hardcoded prompt.
    disambiguation: Optional[str] = None
    provenance: Provenance = Field(default_factory=Provenance)


# ══════════════════════════════════════════════════════════════════
#  Tables
# ══════════════════════════════════════════════════════════════════

class TableRow(_Base):
    min: int
    max: int
    text: str
    effects: List[Effect] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_range(self):
        if self.min > self.max:
            raise ValueError(f"table row min {self.min} exceeds max {self.max}")
        return self


class Table(_Base):
    id: str
    name: Optional[str] = None
    dice: str = "1d100"
    rows: List[TableRow] = Field(default_factory=list)
    provenance: Provenance = Field(default_factory=Provenance)

    def lookup(self, roll: int) -> Optional[TableRow]:
        for row in self.rows:
            if row.min <= roll <= row.max:
                return row
        return None


# ══════════════════════════════════════════════════════════════════
#  Root
# ══════════════════════════════════════════════════════════════════

class RuleIR(_Base):
    """A complete system definition, or an overlay onto one."""

    ir_version: str = "0.1"
    id: str
    name: str
    layer: Layer = Layer.CANONICAL
    extends: Optional[str] = None         # base system id, for overlays
    source: Dict[str, Any] = Field(default_factory=dict)

    # Names the caller supplies at resolution time, beyond what the sheet holds.
    # Blades passes `rating` and `bonus` for the dice pool. Declaring them makes
    # the system's runtime interface explicit and lets validation check the rest.
    context_names: List[str] = Field(default_factory=list)

    sheet: SheetSchema = Field(default_factory=SheetSchema)
    resolution: List[ResolutionProfile] = Field(default_factory=list)
    moves: List[Move] = Field(default_factory=list)
    tables: List[Table] = Field(default_factory=list)

    # ── lookups ──
    def move(self, move_id: str) -> Optional[Move]:
        return next((m for m in self.moves if m.id == move_id), None)

    def profile(self, profile_id: str) -> Optional[ResolutionProfile]:
        return next((p for p in self.resolution if p.id == profile_id), None)

    def table(self, table_id: str) -> Optional[Table]:
        return next((t for t in self.tables if t.id == table_id), None)

    def rank(self, rank_id: str) -> Optional[RankDef]:
        return next((r for r in self.sheet.tracks.ranks if r.id == rank_id), None)

    @model_validator(mode="after")
    def _check_references(self):
        """
        Referential integrity. An extracted IR will routinely reference moves and
        profiles that were never produced; catching it at load time turns a
        confusing runtime failure into a clear validation error.
        """
        profile_ids = {p.id for p in self.resolution}
        move_ids = {m.id for m in self.moves}
        problems: List[str] = []

        for move in self.moves:
            if move.resolution and move.resolution not in profile_ids:
                problems.append(f"move '{move.id}' references unknown profile '{move.resolution}'")

        # Overlays legitimately reference the base system's moves and tables.
        if self.extends is None:
            table_ids = {t.id for t in self.tables}
            for move in self.moves:
                for ref, kind in _collect_refs(move):
                    if kind == "move" and ref not in move_ids:
                        problems.append(f"move '{move.id}' invokes unknown move '{ref}'")
                    if kind == "table" and ref not in table_ids:
                        problems.append(f"move '{move.id}' rolls unknown table '{ref}'")

        if problems:
            raise ValueError("; ".join(problems))
        return self


def _walk_effects(effects: List[Any]):
    for effect in effects:
        yield effect
        if isinstance(effect, ChooseEffect):
            for option in effect.options:
                yield from _walk_effects(option.effects)


def _collect_refs(move: Move):
    groups = [move.setup, move.always] + [o.effects for o in move.outcomes.values()]
    for group in groups:
        for effect in _walk_effects(group):
            if isinstance(effect, InvokeMoveEffect):
                if effect.move:                       # player_choice has no fixed target
                    yield effect.move, "move"
            elif isinstance(effect, RollTableEffect):
                yield effect.table, "table"
