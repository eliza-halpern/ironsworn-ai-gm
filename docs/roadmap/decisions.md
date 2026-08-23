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

## Settled — house rules removed

These were deliberate departures from the book, added to make play work with an LLM at the table.
**All are removed.** The canonical layer is now the whole game.

| ID | Rule | Was | Status |
|---|---|---|---|
| D-012 | Pay the Price re-weighted "for TEETH" | house | canonical version in the IR; legacy path dies with `graph.py` |
| D-013 | Combat misses remapped into the harm range | house | **removed** |
| D-014 | Mercy bounce: +2 momentum after 3 straight misses | house | **removed** |
| D-015 | Vow cap | guards | **removed** |
| D-016 | Prep cap on repeated Secure an Advantage | guards | **removed** |
| D-017 | Tactical cooldown on a just-failed move | guards | **removed** |

**D-012 is the one exception, and deliberately so.** Removing the re-weighting from
`agent/graph.py`'s `apply_pay_the_price` means applying the canonical row's effect instead — but the
Datasworn rows are prose, so those effects had to be authored. They now exist, attached per row in
`ironsworn.canonical.ruleir.json`. Back-porting them into `graph.py` would be work on a function
scheduled for deletion once the IR move path replaces it, so the legacy partition stays until then.
Until that swap lands, the running engine still has one active house rule. Tracked as
[O-005](#o-005--legacy-pay-the-price-still-uses-the-house-partition--open).

**Why they existed.** Two reasons, and neither survives contact with the corrected rules.

The first was compensation for bugs. D-012 and D-013 added severity to miss outcomes — but misses
were under-costed only because tier-based momentum (D-001) was handing out +2 on every strong hit
and fights ran roughly three times too long (D-008). D-014 then softened the death spiral that the
first two created. The book's own economy, applied correctly, already has the teeth these were
reaching for.

The second was compensation for a weak model. D-015 through D-017 exist because an early LLM player
looped: swearing vows compulsively, farming Secure an Advantage, retrying a move that had just
failed. That is a property of the agent, not of Ironsworn, and it belongs to prompt engineering and
classifier quality rather than to the rules. Note too that with D-001 fixed, prep farming is no
longer even profitable — Secure an Advantage now pays +1 on a weak hit rather than +2 plus tier
momentum, and a miss carries a real Pay the Price cost.

**What replaces them: measurement.** Deleting the guards moves the anti-looping burden onto the
prompt, which makes it an empirical question rather than a settled one. The classification eval set
in [Phase 2 §2.1](03-phase-2-equivalence-harness.md#21-two-comparators-different-jobs) gains
explicit loop metrics — consecutive identical moves, vows opened per session, prep-to-action ratio,
retry-after-failure rate. If looping returns, it shows up as a number rather than as a vibe, and the
fix goes in the prompt where it belongs.

**The layering machinery stays.** `canonical` / `house` / `guards` remains in the schema and the
loader even though nothing now ships in the latter two. It is still what keeps the canonical layer a
clean, falsifiable claim about the book, and it is the same mechanism homebrew and supplements will
use ([Phase 4 §4.4](06-phase-4-unknown-systems.md#44-beyond-one-book)). Zero content, machinery
intact.

**One consequence for the differential test, and it is a good one.** With no house layer, the engine
and the golden IR make the same claim about Ironsworn, so Phase 3 scores against an unambiguous
target. The contamination problem described in
[00-current-state.md §3.3](00-current-state.md#33-the-oracle-is-contaminated-with-house-rules) is
resolved by deletion rather than by separation.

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

### D-019 · The GM agent proposes a rank; the player may override · `settled`

- **Book** — "You (or the GM) will choose a rank appropriate to the situation" (SRD:249). Ranks are
  troublesome / dangerous / formidable / extreme / epic.
- **Engine** — hardcoded `DEFAULT_FOE_RANK = DANGEROUS` for every foe and every vow.
- **IR** — the move's setup emits a rank proposal; the GM agent picks one from the fiction, the
  player can override it, and `dangerous` is the fallback when neither speaks.
- **Why** — rank is the single largest lever on pacing, so a hardcoded default is a real loss of
  expressiveness; but prompting on every fight is friction the book does not ask for. Proposing with
  an override keeps the book's intent while staying playable. The fallback keeps replay
  deterministic when no agent is in the loop.
- **Interacts with** [D-008](#d-008--harm-is-weapon-based-and-marks-progress-per-point--settled) —
  with harm corrected, `dangerous` may prove too soft as a default. Re-measure once the corpus runs.

### O-005 · Legacy Pay the Price still uses the house partition · `open`

`agent/graph.py:apply_pay_the_price` continues to apply the "TEETH" re-weighting, and so also
continues to narrate a canonical Datasworn row while applying a different effect (the D-004 bug).
The canonical replacement is already authored in the IR. This closes when the IR move path replaces
the legacy function, which is the next milestone after the 35 moves land. Flagged rather than
silently carried, because until then "all house rules removed" is true of the IR and not yet of the
running engine.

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
