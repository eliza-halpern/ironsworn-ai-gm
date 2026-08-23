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

### D-020 · Datasworn disagrees with the SRD on a Pay the Price boundary · `settled`

- **Book** — SRD:1884 puts "It is stressful" at **69-77** and "A surprising development complicates
  your quest" at **78-85**.
- **Datasworn** — has 69-76 and 77-85. Every other row in the table matches.
- **IR** — follows the SRD. A roll of 77 is "It is stressful."
- **Why it matters beyond one row** — the engine inherited this silently, and the two rows differ in
  kind, not just in text: "It is stressful" carries a mechanical cost (Endure Stress) while "A
  surprising development" is purely narrative. So a roll of 77 cost the player *nothing* when it
  should have cost spirit.
- **The general lesson** — the golden IR must be authored against the **book**, not inherited from a
  machine-readable edition, however convenient. Datasworn is a community project and can be wrong.
  This is exactly the class of error the differential test exists to surface, found here by reading
  the SRD rather than by running the pipeline. It also revises D-011: Datasworn is a good source for
  *structure* (a move's legal stats) but every value it supplies still needs checking against the
  text.

---

### D-022 · The golden IR is the ground truth, not the old Python engine · `settled`

- **The experiment** — compare the hand-authored `ironsworn.canonical.ruleir.json` against the IR an
  LLM extracts from the Ironsworn PDF. Two encodings of one rulebook, in one format, run by one
  engine.
- **Not the experiment** — comparing the old Python engine against the IR engine. That is a port
  check, and a weak one.
- **Why the distinction matters.** Three consequences follow, and all three simplify the work:

  1. **The old engine has no role as an oracle.** Reading the SRD against it found
     [18 places where it was wrong](rules-conformance-audit.md), including momentum paid by outcome
     tier, initiative never tracked, and harm roughly 3x too low. A control group that misreads the
     book in eighteen places cannot certify anything. The rulebook is the authority.
  2. **Phase 2 gets much simpler.** Both sides of the diff are the same schema, so there is no
     adapter between two state models, no mapping between two outcome vocabularies, and a structural
     diff is meaningful because both sides have the same shape. Behavioural replay runs the *same*
     engine twice with different IRs loaded, which means any divergence is attributable to the data
     rather than to the runtime — a strictly stronger claim than comparing two implementations,
     where a difference could always be a bug in either.
  3. **The comparator is calibrated by mutation testing, not by a second implementation.** Corrupt
     the golden IR in known ways and confirm each corruption is caught.

- **What the old engine was actually for** — source material. The hand-authored IR was drafted from
  it and then corrected against the SRD move by move. That job is done. It survives only until
  `app.py` is cut over to `agent/turn.py`, and then it is deleted; the earlier plan to keep it alive
  through Phase 2 calibration was based on the mistaken framing.

---

## Settled — house rules removed

These were deliberate departures from the book, added to make play work with an LLM at the table.
**All are removed.** The canonical layer is now the whole game.

| ID | Rule | Was | Status |
|---|---|---|---|
| D-012 | Pay the Price re-weighted "for TEETH" | house | **removed** |
| D-013 | Combat misses remapped into the harm range | house | **removed** |
| D-014 | Mercy bounce: +2 momentum after 3 straight misses | house | **removed** |
| D-015 | Vow cap | guards | **removed** |
| D-016 | Prep cap on repeated Secure an Advantage | guards | **removed** |
| D-017 | Tactical cooldown on a just-failed move | guards | **removed** |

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

### O-006 · Aid Your Ally has no target in a single-character engine · `open`

Aid Your Ally (SRD:1294) transfers the benefit of Secure an Advantage to "an ally (another player's
character)". This engine models one character; companions are assets, not allies. So the momentum
transfer has nowhere to land and is encoded as narrative, while the initiative effects — which are
the acting character's own state — do apply.

The move is the only one in the set that assumes co-op play, so it is a thin edge of a much larger
question: does the engine ever model a party? Deferred until there is a reason to answer it. Noted
here so the move's empty effects read as a known limitation rather than an authoring miss.

### O-003 · Does the IR model packs? · `open`

SRD:1360 combines multiple foes into one track with rank increased by one (small pack) or two
(large). Not implemented. It is a rank transform rather than new machinery, so it is cheap — but it
needs the IR to express "derive a track from N entities," which no other rule requires. Deferred
until the second system shows whether that generalises.

### D-021 · The UI renders from the schema, like the rules · `settled`

- **Problem** — the engine is system-agnostic but its face is not. `app.py:1020` hardcodes
  `st.columns(5)` and a literal five-stat list; `r1.metric("❤️ Health", f"{hp}/5")` hardcodes the
  maximum. A four-stat PbtA game breaks the layout, and any system with different track bounds
  displays the wrong numbers. Roughly 40 Ironsworn literals are baked into the view layer.
- **Decision** — the sheet panel, the move affordances, and the choice prompts all generate from
  `SheetSchema` and the IR, exactly as the mechanics now do.
- **Why** — this is not an addition to the universality goal, it is part of it. Without it the
  claim stops at the engine boundary: a system-agnostic core wearing an Ironsworn-shaped face. Two
  pieces are already forced rather than optional — `ChooseEffect` produces option lists the UI
  cannot know in advance, and the schema-driven resource bounds have no fixed maximum to print.
- **Supersedes O-004.** The earlier lean was to freeze `app.py` against the interfaces and rewrite
  later. That is now the wrong call: every turn spent maintaining hardcoded panels against a
  schema that is still moving is wasted, and much of `app.py` (save/load, meta-commands) is slated
  for deletion regardless.

**Three levels, with different verdicts:**

| Level | What | Verdict |
|---|---|---|
| 1 | Sheet panel generated from `SheetSchema` — stats, resources with real bounds, conditions, tracks | Required |
| 2 | Move affordances and `choose` prompts generated from the IR | Required, already forced |
| 3 | Theming: palette, type, tone, panel naming | Authored per system, never extracted |

**Level 3 is where the caution goes.** Theming is a design problem, not a schema problem, and a
generic theming system tends toward a lowest-common-denominator look that is worse than an
opinionated one. The current "Psyche / World" framing is good *because* it is opinionated. So the
layout engine is generic, the presentation vocabulary (how a track renders, how a condition badge
looks) is one shared design system, and a system may ship optional tokens — palette, display names,
panel labels — to tint it. Hand-authored or user-chosen, with a strong default.

Explicitly **not** extracted from the rulebook. "What this game should feel like" is already on the
list of things that will not survive extraction
([Phase 4 §4.3](06-phase-4-unknown-systems.md#43-what-will-not-survive-extraction)), and reading a
book's own palette and typography is a different and much harder problem than reading its rules,
for far less return.

**Timing — build it alongside the second hand-authored system.** Levels 1 and 2 depend on the moves
landing, so they cannot start before then. Pairing them with the second system
([Phase 4 §4.1](06-phase-4-unknown-systems.md#41-do-the-second-system-early), already recommended
for the end of Phase 1) means one exercise tests engine *and* UI genericity together, and any
Ironsworn assumption still hiding in either shows up immediately. Building the dynamic UI without a
second system to point it at would be guessing at which assumptions matter.

Note it does not gate Phase 2: the equivalence harness is headless.

---

## Template

```markdown
### D-0NN · One-line statement · `settled` | `open`

- **Book** — what the SRD says, with a line reference.
- **Engine** — what 27e42d7 did, with a file reference.
- **IR** — what the golden IR encodes.
- **Why** — the reasoning, especially where these differ.
```
