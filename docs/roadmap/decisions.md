# Decision Log

The audit trail for ground truth. Every place the golden Rule IR departs from what
`27e42d7` did, and why.

**Why this file gates the experiment.** Phase 3 scores an extractor by diffing its output against
the golden IR. When they disagree, there are two possible causes — the extractor misread the book,
or the golden IR is wrong. Without a record of every deliberate choice, those are indistinguishable
and the score means nothing. A decision recorded here is a claim that can be checked against the
SRD by someone who doubts it.

Format: what the book says · what the engine did · what the IR encodes · why.

Status: **settled** (the book decides) · **open** (a design call still to make).

---

## Settled — the book decides

These are not judgement calls. The SRD is unambiguous and the engine was wrong. Recorded so a
Phase 3 divergence at these nodes is read as "the extractor agrees with the old bug," not as an
extraction failure.

### D-001 · Momentum is paid by move, not by outcome tier · `settled`

- **Book** — momentum is granted by individual move outcomes (SRD:184). Face Danger strong hit is
  +1; Gather Information strong hit is +2; most moves grant none. A miss carries no inherent
  momentum penalty.
- **Engine** — [`mechanics.py:118-135`](../../game/mechanics.py#L118) paid +2/−1 (and +3/−2 on a
  match) on *every* action roll, regardless of move.
- **IR** — no tier-based momentum. Deltas live in each move's outcome effects.
- **Why** — the largest correction in the audit. Momentum drives burning, reset, max, and the Face a
  Setback trigger; wrong income distorts every downstream mechanic. See
  [audit A1](rules-conformance-audit.md#a1-momentum-is-granted-by-outcome-tier-instead-of-by-move--critical).

### D-002 · A match is a narrative prompt, not a mechanical amplifier · `settled`

- **Book** — a match on the challenge dice prompts a twist or complication (SRD:157). No extra
  momentum, no doubled harm. Only strong hit and miss are described.
- **Engine** — promoted to `CRITICAL_*` and paid amplified momentum; `graph.py:222` doubled harm.
- **IR** — match is detected and surfaced as a narrative cue. No mechanical effect.
- **Why** — the engine's match-on-weak-hit branch ([`mechanics.py:143`](../../game/mechanics.py#L143))
  is provably dead: if `c1 == c2` a weak hit is arithmetically impossible. The book omits the case
  for the same reason.
- **Kept** — `OutcomeType.CRITICAL_SUCCESS` / `CRITICAL_FAILURE` stay in the enum as cross-system
  vocabulary (D&D nat 20/1). Ironsworn simply never pays differently for them.

### D-003 · Harm on a miss comes from Pay the Price, not a fixed table · `settled`

- **Book** — a miss on Strike says *Pay the Price* (SRD:1377). Harm is one row among many.
- **Engine** — `HARM_ON_MISS` / `STRESS_ON_MISS` were empty dicts, so `add_miss_consequences` was a
  no-op — but four tests still asserted the −2 health / −1 spirit behaviour they once drove.
- **IR** — `strike.outcomes.miss.effects = [invoke_move(pay_the_price)]`.
- **Why** — the code was right and the tests were vestigial. The four tests are deleted, not fixed.
- **Resolves** — `test_all_moves.py::TestAddMissConsequences` (4 failures).

### D-004 · Pay the Price text and effect must describe the same outcome · `settled`

- **Book** — one d100 roll, one row, one consequence (SRD:1876).
- **Engine** — canonical text from Datasworn, house-tuned effect from a different partition of the
  same roll. On a 30 the player read *"Something of value is lost or destroyed"* while losing health
  and momentum. [`graph.py:216-219`](../../agent/graph.py#L216) then re-rolled combat misses *after*
  narrating the original.
- **IR** — canonical layer: the effect matches the row. Re-weighting moves to the house overlay,
  which narrates from its own table.
- **Why** — under any reading, telling the player one thing and doing another is a bug, independent
  of whether the re-weighting is desirable.

### D-005 · Combat initiative is character state · `settled`

- **Book** — Strike requires initiative (SRD:1365); Clash is for when the foe has it (SRD:1387);
  Turn the Tide steals it (SRD:1414); Enter the Fray sets it (SRD:1350).
- **Engine** — no initiative anywhere. The word appears only in narration strings and the classifier
  prompt; the LLM was asked to infer what should be a boolean.
- **IR** — `initiative: bool` on the sheet, set and read by move effects.
- **Why** — without it Strike and Clash are interchangeable and Enter the Fray's weak-hit choice is
  meaningless. Combat is not the book's game.

### D-006 · Momentum burn and debility-scaled reset are implemented · `settled`

- **Book** — burn cancels challenge dice below the momentum value, then resets (SRD:201). Reset is
  +2, dropping to +1 at one debility and 0 at more than one (SRD:213).
- **Engine** — absent. `reset_value` existed annotated `# Future:` and was never read.
- **IR** — burn is a `choose` offered after any action roll where it would change the tier; reset is
  an expression over the debility count.
- **Note** — reset does **not** scale linearly. It is 2 / 1 / 0, not `2 − n`. Max momentum *is*
  linear (`10 − n`, SRD:232) and the engine already had that right.

### D-007 · Negative momentum cancels a matching action die · `settled`

- **Book** — momentum below 0 that equals the action die cancels it; the score becomes stat + adds
  (SRD:222).
- **Engine** — absent.
- **IR** — part of the `action_roll` resolution profile.
- **Consequence** — `calculate_odds` must take momentum as an input. It is an exact enumeration, so
  the odds shown at negative momentum are currently wrong, not merely approximate.

### D-008 · Harm is weapon-based and marks progress per point · `settled`

- **Book** — 2 harm with a deadly weapon, 1 otherwise, +1 more on a Strike strong hit (SRD:1371).
  *Each point* marks progress at the foe's rank (SRD:300).
- **Engine** — one `mark_progress()` call per hit; weapon ignored.
- **IR** — harm is a quantity; marking loops per point.
- **Why it matters** — a deadly-weapon Strike strong hit on a dangerous foe should mark 3 × 2 = 6
  boxes. The engine marked 2. Fights ran roughly 3× longer than intended, which is plausibly why
  several Class D guards were needed at all.
- **Blocked on** — [O-001](#o-001--how-does-the-engine-know-the-character-is-armed--open).

### D-009 · Foes inflict harm by rank · `settled`

- **Book** — troublesome 1, dangerous 2, formidable 3, extreme 4, epic 5 (SRD:1336).
- **Engine** — flat 1, doubled on a critical ([`graph.py:222`](../../agent/graph.py#L222)).
- **IR** — foe rank drives harm output.

### D-010 · Player choices are offered, not auto-resolved · `settled`

Face Danger weak hit (SRD:921), Secure an Advantage strong hit (SRD:955), Enter the Fray weak hit
(SRD:1354), Clash strong hit (SRD:1391), Heal weak hit (SRD:995), End the Fight weak hit (SRD:1440).

- **Engine** — auto-picked one branch, or applied nothing. Enter the Fray silently took +2 momentum
  ([`graph.py:528`](../../agent/graph.py#L528)), discarding the initiative option.
- **IR** — the `choose` effect op, surfaced through LangGraph `interrupt()`.
- **Why** — these are the game's decision points. Auto-resolving them removes the player's agency
  and, in Enter the Fray's case, silently discards a mechanic. This is also the paper's central HITL
  example.

### D-011 · Move stat options are derived from Datasworn, not hand-typed · `settled`

- **Engine** — `move_mappings` ([`gm.py:56-104`](../../agent/gm.py#L56)) hand-typed 35 moves' stat
  options that `data/ironsworn.json` already carries under
  `trigger.conditions[].roll_options[].stat`.
- **IR** — derived at build time from Datasworn, with the hand-written table kept only as a
  verification fixture.
- **Why** — duplicated data that can drift silently. Deriving it also demonstrates the extraction
  target is achievable for at least this field.

---

## Settled — deliberate departures from the book, kept

Not bugs. Design decisions that make the game work with an LLM at the table. They move to overlays
so the canonical layer is a clean statement of the book, and are excluded from Phase 3 scoring.

| ID | Rule | Layer | Rationale |
|---|---|---|---|
| D-012 | Pay the Price re-weighted "for TEETH" | `house` | The book's table is swingy; the tuned one has more consistent bite |
| D-013 | Combat misses remapped into the harm range | `house` | Combat misses that cost nothing physical read as anticlimactic |
| D-014 | Mercy bounce: +2 momentum after 3 straight misses | `house` | Prevents unrecoverable death spirals in solo play |
| D-015 | Vow cap | `guards` | An LLM player swears vows compulsively |
| D-016 | Prep cap on repeated Secure an Advantage | `guards` | Prevents infinite risk-free momentum farming |
| D-017 | Tactical cooldown on a just-failed move | `guards` | Prevents retry loops on the same failed action |

**`house` vs `guards`** — `house` rules are alternative *game* rules; a human GM could adopt them.
`guards` are agent-behaviour constraints that are not about Ironsworn at all and should apply to
every system.

**Re-evaluate after D-001 and D-008 land.** Several of these were tuned to compensate for the bugs
above — inflated momentum income and under-damaged foes. With the economy corrected, the game may
already have the teeth they were added to supply. Keep them behind a flag and measure.

---

## Open — still to decide

### D-018 · Weapon class is a character property, not inventory · `settled`

- **Book** — SRD:396: you are "armed and armored as appropriate to your vision
  for your character." A deadly weapon (sword, axe, spear, bow) inflicts 2 harm; unarmed or a
  simple/improvised weapon (shield, stick, club, staff, rock) inflicts 1. The same section is
  explicit that Ironsworn does not track inventory — supply is the abstraction, and mundane gear
  is "not to fuss over."
- **Engine** — no equipment model at all; harm was a flat 1.
- **IR** — a `weapon` flag on the sheet: `deadly` / `simple` / `unarmed`, defaulting to `deadly`.
- **Why** — this was filed as open question O-001, on the assumption an equipment system might be
  needed. Reading SRD:396 settles it: the book treats armament as a character-vision property
  rather than as gear, so a sheet flag is the *faithful* encoding, not a shortcut. It is also
  deterministic, which the replay harness needs — inferring armament from the fiction each turn
  would make transcripts unreproducible.
- **Narrative override** — the GM layer may set the flag when the fiction demands it (disarmed,
  picking up a fallen axe). The flag remains the single source of truth for harm.

### O-002 · Who sets foe and vow rank? · `open`

The book has the player or GM set a rank when combat, a journey, or a vow begins (SRD:249). The
engine hardcodes `DEFAULT_FOE_RANK = DANGEROUS`
([`graph.py:27-28`](../../agent/graph.py#L27)) and `Rank.DANGEROUS` for vows.

Rank is the single biggest lever on pacing, so defaulting it is a real loss. Options: prompt the
player (`choose`), let the GM agent judge from the fiction, or keep a default and allow override.
Interacts with D-008 — with harm corrected, a dangerous default may be too soft.

### O-003 · Does the IR model packs? · `open`

SRD:1360 combines multiple foes into one track with rank increased by one (small pack) or two
(large). Not implemented. It is a rank transform rather than new machinery, so it is cheap — but it
needs the IR to express "derive a track from N entities," which no other rule requires. Deferred
until the second system shows whether that generalises.

### O-004 · How much of `app.py` survives? · `open`

1,440 lines mixing UI, session lifecycle, save/load, and meta-commands. Save/load becomes redundant
once state moves into `GraphState`
([persistence track](05-parallel-track-persistence.md#1-move-game-state-into-graphstate)), and the
meta-commands (`_do_undo`, `_do_oracle`, `_do_milestone`, `_do_forsake`) are game actions living in
the UI layer — they should be moves in the IR.

Open question is sequencing: refactor the UI alongside the engine, or freeze it against the
interfaces and rewrite once the IR is stable. Freezing risks it rotting; refactoring in parallel
risks churn. Leaning toward freezing until Phase 1 step 5.

---

## Template

```markdown
### D-0NN · One-line statement · `settled` | `open`

- **Book** — what the SRD says, with a line reference.
- **Engine** — what 27e42d7 did, with a file reference.
- **IR** — what the golden IR encodes.
- **Why** — the reasoning, especially where these differ.
```
