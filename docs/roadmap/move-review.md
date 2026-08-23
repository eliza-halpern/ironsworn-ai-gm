# Move-by-Move Review Against the SRD

A slow, manual pass: for each move, read the **complete** SRD text beside the
**complete** encoding, and decide. One move at a time.

**Status: 9 of 35 reviewed. 4 serious defects, 4 lesser gaps, 3 moves clean.**

> This work is based on Ironsworn (found at www.ironswornrpg.com), created by
> Shawn Tomkin, and licensed for our use under the Creative Commons Attribution
> 4.0 International License https://creativecommons.org/licenses/by/4.0/.

---

## Why this pass exists

Three automated checks already cover the golden IR, and all three passed while
the defects below were present:

| Check | What it sees | What it cannot see |
|---|---|---|
| [`tools/verify_against_srd.py`](../../tools/verify_against_srd.py) | explicit numeric resource deltas | choices, conditionals, preconditions, ordering, missing ops, anything in prose |
| 639 unit tests | the behaviour they assert | behaviour nobody thought to assert; state the tests construct by hand |
| [harness mutation testing](03-phase-2-equivalence-harness.md) | injected corruptions of the golden | defects already *in* the golden — a mutation is measured against it, not the book |

The blind spot is structural. Every automated check compares the IR to
**itself** or to a machine-readable derivative. Only reading the book catches a
rule that was never encoded, because there is nothing for a diff to find.

Two findings below (#7, #8) are *missing IR capabilities* rather than authoring
slips. Those are invisible to every check by construction: an empty effects list
is well-formed, validates, and passes every test that does not specifically
assert the absent behaviour.

---

## Method

For each move, in order:

1. **Extract** — the full SRD text for the move's recorded line span
2. **Compare** — the full encoding rendered readably, including nested effects
3. **Analyse** — element by element, in a table
4. **Confirm** — a verdict, and a recorded finding if not clean

Tooling: [`tools/review_move.py`](../../tools/review_move.py). Findings logged to
`artifacts/review_findings.md` as the pass proceeds.

---

## Move 1 — Face Danger  ✓

**SRD:909.** *"When you attempt something risky or react to an imminent threat,
envision your action and roll."*

| Element | SRD | Encoded | |
|---|---|---|---|
| Trigger | risky action / imminent threat | same | ✓ |
| Stats | edge, heart, iron, shadow, wits | all five, `player_choice` | ✓ |
| Strong hit | "Take +1 momentum" | `momentum +1` | ✓ |
| Weak hit | "Choose one" — 4 costs | `choose(1)` of 4 | ✓ |
| — option 1 | "Suffer -1 momentum" | `momentum -1` | ✓ |
| — option 2 | "Endure Harm (1 harm)" | `invoke endure_harm value=1` | ✓ |
| — option 3 | "Endure Stress (1 stress)" | `invoke endure_stress value=1` | ✓ |
| — option 4 | "Suffer -1 supply" | `supply -1` | ✓ |
| Miss | "Pay the Price" | `invoke pay_the_price` | ✓ |
| Precondition | none stated | none | ✓ |

**Clean.** The most-used move in the game, and the reference for how a
four-option cost should look.

---

## Move 2 — Secure an Advantage  ✓

**SRD:938.**

| Element | SRD | Encoded | |
|---|---|---|---|
| Stats | all five | all five, `player_choice` | ✓ |
| Strong hit | "Choose one" | `choose(1)` of 2 | ✓ |
| — Take control | "Make another move **now** (not a progress move); when you do, add +1" | `invoke_move: PLAYER CHOICE, not progress_roll, +1` | ✓ |
| — Prepare to act | "Take +2 momentum" | `momentum +2` | ✓ |
| Weak hit | "advantage is short-lived. Take +1 momentum" | `momentum +1` | ✓ |
| Miss | "Pay the Price" | `invoke pay_the_price` | ✓ |

**Clean — after correction.** This move was encoded with a deferred
`grant_option` until earlier in this session. See [Finding 2](#finding-2)
for why that was wrong and what it cost.

---

## Move 3 — Gather Information  ⚠️

**SRD:967.**

| Element | SRD | Encoded | |
|---|---|---|---|
| Stat | +wits | +wits | ✓ |
| **Conditional bonus** | **"If you act within a community or ask questions of a person with whom you share a bond, add +1"** | **absent** | ❌ |
| Strong hit | "+2 momentum" | `momentum +2` | ✓ |
| Weak hit | "+1 momentum" | `momentum +1` | ✓ |
| Miss | "Pay the Price" | `invoke pay_the_price` | ✓ |

**Finding 1.** The conditional +1 is missing. It was recorded as audit item C4
("minor — not implemented") and then neither implemented nor re-flagged, so it
silently became part of the golden.

Genuinely awkward to encode: the condition is fictional — *within a community*,
*share a bond with **this** person* — and the sheet models bonds only as a tick
count, not as relationships with named entities. It cannot be auto-evaluated.
But dropping it is wrong; it should be a **declarable** bonus the player can
invoke, which is a small addition to the trigger schema.

---

## Move 4 — Heal  ❌

**SRD:987.**

| Element | SRD | Encoded | |
|---|---|---|---|
| Roll | "+wits. If mending **your own** wounds, +wits or +iron, **whichever is lower**" | `+wits, +iron` method `player_choice` | ❌ |
| Strong hit | "you **may** clear [wounded]" | unconditional `remove_condition` | ⚠️ |
| Strong hit | "take or give **up to** +2 health" | flat `health +2` | ⚠️ |
| Weak hit | "as above, but -1 supply or -1 momentum" | same, plus `choose(1)` of 2 | ✓ |
| Miss | "Pay the Price" | `invoke pay_the_price` | ✓ |

**Finding 2 — the roll method is inverted, and it matters.**

`player_choice` lets the player take the **higher** of the two stats. The book
gives the **lower** when self-healing, and plain +wits otherwise. For Kara
Ironhand (wits 1, iron 3):

| | Stat used |
|---|---|
| SRD, self-healing | **1** (lower of 1 and 3) |
| SRD, healing an ally | **1** (+wits) |
| As encoded | **3** (player picks the better) |

A two-point swing on a 1d6 + stat roll — roughly a 33% shift in the action
score. Not a rounding difference.

Compounding it: `method: "lowest"` **already exists** in the IR. It was built
for Endure Harm's "+health or +iron, whichever is higher" and simply not used
here.

**Finding 3.** "Take or give up to +2 health" is a player choice of 0/1/2, and
may target an ally. Encoded as a flat +2 to self.

**Finding 4.** "You may clear it" is optional; encoded unconditional. Low
severity — clearing is strictly beneficial, so no player would decline.

---

## Move 5 — Resupply  ✓

**SRD:1005.**

| Element | SRD | Encoded | |
|---|---|---|---|
| Stat | +wits | +wits | ✓ |
| Strong hit | "+2 supply" | `supply +2` | ✓ |
| Weak hit | "up to +2 supply, but suffer -1 momentum for each" | `choose(1)`: +2/−2, +1/−1, nothing | ✓ |
| Miss | "Pay the Price" | `invoke pay_the_price` | ✓ |
| Precondition | "If you have the unprepared condition marked, you can't resupply" | `'unprepared' not in conditions` | ✓ |

**Clean.** The weak-hit enumeration of "up to +2 … −1 for each" into three
discrete options is already recorded as an accepted divergence in the SRD
verifier — a faithful reading, just enumerated rather than parametric.

---

## Move 6 — Make Camp  ⚠️

**SRD:1021.**

| Element | SRD | Encoded | |
|---|---|---|---|
| Roll | "+supply" (a track, not a stat) | `+supply` resource | ✓ |
| Strong / weak | choose **two** / choose **one** | `choose(2)` / `choose(1)` | ✓ |
| Recuperate | "+1 health **for you and any companions**" | `health +1`, self only | ⚠️ |
| Partake | "−1 supply, +1 health **for you and any companions**" | self only | ⚠️ |
| Relax | "+1 spirit" | `spirit +1` | ✓ |
| Focus | "+1 momentum" | `momentum +1` | ✓ |
| Prepare | "**When you break camp**, add +1 if you Undertake a Journey" | `grant_option` → `undertake_a_journey` | ✓ |
| **Uniqueness** | **"You may not select a single option more than once"** | **not enforced** | ❌ |
| Miss | "Pay the Price" | `invoke pay_the_price` | ✓ |

**Finding 5 — multi-select choices do not deduplicate.** `_choose` iterates
`picked[:count]` with no uniqueness check, so a chooser returning `[3, 3]` takes
Focus twice for +2 momentum. The book forbids it in as many words. This is an
**interpreter** defect, not an authoring one, so it affects every multi-select
in every system — Sojourn has the identical shape.

**Finding 6.** Recuperate and Partake omit companions. Unlike the ally cases
elsewhere, companions **are** modelled (Sena Vell's Kestrel carries a health
track and `AdjustEffect.scope="companion"` exists), so this one is fixable
rather than out of scope.

**Worth noting the contrast with Finding 2:** `grant_option` is **correct**
here. "When you break camp" is genuinely deferred. The distinction between a
deferred bonus and an immediate invocation is real, and the format expresses
both — the error in Findings 2 and 9 was choosing the wrong one, not lacking
the vocabulary.

---

## Move 7 — Undertake a Journey  ❌ **major**

**SRD:1045.**

| Element | SRD | Encoded | |
|---|---|---|---|
| Setup | "**first set the rank of your journey**" | **nothing** | ❌ |
| Stat | +wits | +wits | ✓ |
| Conditional bonus | "If setting off from a community with which you share a bond, add +1 to your **initial** roll" | absent | ⚠️ |
| Strong hit | "Choose one" | `choose(1)` of 2 | ✓ |
| — resources | "Mark progress" | `mark_progress journey` | ✓ |
| — at speed | "Mark progress and take +1 momentum, but suffer -1 supply" | all three | ✓ |
| Weak hit | "mark progress, but suffer -1 supply" | both | ✓ |
| Miss | "Pay the Price"; "You do not mark progress on a miss" | `invoke pay_the_price`, no marking | ✓ |

**Finding 7 — no move anywhere creates a progress track.**

Verified empirically: running `undertake_a_journey` on a fresh character leaves
`get_track('journey')` as `None`, and `mark_progress` silently reports
*"no active journey track"*. A scan of all 35 moves finds `setup` effects on
only four (`draw_the_circle`, `endure_harm`, `endure_stress`,
`companion_endure_harm`) and **none of them creates a track**.

There is no `create_track` op in the IR at all.

The old engine did this in `handle_progress_effects`: `enter_the_fray` created
the foe track, `undertake_a_journey` the journey, `swear_an_iron_vow` the vow.
None of it survived the port, and nothing caught the loss.

Consequences cascade:

| Move | Creates its track? | Consequence |
|---|---|---|
| `enter_the_fray` | no | no foe track ever exists |
| `undertake_a_journey` | no | marks progress on nothing |
| `swear_an_iron_vow` | no | no vow track ever exists |
| `end_the_fight` | — | `requires has_combat_track` → **can never fire** |
| `reach_your_destination` | — | `requires has_journey_track` → **can never fire** |
| `fulfill_your_vow` | — | `requires has_vow_track` → **can never fire** |

**Three of the four progress moves are unreachable in normal play.**

The tests did not catch it because they call `sheet.add_track(...)` by hand
before exercising combat or journeys — constructing state the game itself
cannot produce. The harness did not catch it because its replay scripts do the
same. This is the clearest example in the project of a test suite validating
the author's model rather than the system.

---

## Move 8 — Reach Your Destination  ❌

**SRD:1114.**

| Element | SRD | Encoded | |
|---|---|---|---|
| Type | progress move; "Momentum is ignored on this roll" | `progress_roll` | ✓ |
| Precondition | a journey must be under way | `has_journey_track` | ✓ |
| Strong hit | "Choose one" | `choose(1)` of 2 | ✓ |
| — move now | "Make another move now (not a progress move), and add +1" | `invoke_move: PLAYER CHOICE, not progress_roll, +1` | ✓ |
| — momentum | "Take +1 momentum" | `momentum +1` | ✓ |
| Strong/weak | journey ends on arrival | `clear_progress journey` | ✓ |
| Weak hit | "you arrive but face an unforeseen hazard" — narrative | clears track only | ✓ |
| **Miss** | **"clear all but one filled progress, and raise the journey's rank by one (if not already epic)"** | **no mechanical effect** | ❌ |

**Finding 8 — the miss branch is an empty list.** Two stated mechanical effects,
neither encoded, because **neither op exists**:

- *"clear all but one filled progress"* — `clear_progress` deletes the entire
  track; there is no partial reduction
- *"raise the rank by one"* — no rank-mutation op

Unlike Heal, this is not a misreading. It is a missing capability that an empty
effects list quietly absorbed: well-formed, valid, passing every test. The same
shape recurs in Fulfill Your Vow's "You recommit" branch.

---

## Move 9 — Compel  ❌

**SRD:1143.**

| Element | SRD | Encoded | |
|---|---|---|---|
| Charm / pacify | "+heart (**add +1 if you share a bond**)" | `+heart`, bonus absent | ⚠️ |
| Threaten | "+iron" | `+iron` | ✓ |
| Lie / swindle | "+shadow" | `+shadow` | ✓ |
| Strong hit | "+1 momentum" | `momentum +1` | ✓ |
| Strong hit | "If you use this exchange to Gather Information, **make that move now** and add +1" | `grant_option` → deferred | ❌ |
| Weak hit | "as above, but they ask something of you in return" | `momentum +1` | ✓ |
| Miss | "Pay the Price" | `invoke pay_the_price` | ✓ |

**Finding 9 — the earlier fix was incomplete, and the reason is instructive.**

This is the same defect as Finding 2. When correcting it I searched the SRD for
*"make another move now"* and patched the four hits. Compel reads *"make **that**
move now"*, so it was missed.

**I fixed by string-match rather than by meaning — the exact failure mode I had
just criticised the extractor for** when it turned "Make another move now (not a
progress move)" into `invoke_move: another_move_now_(not_a_progress_move)`.

A proper search over all phrasings (`make that|another|an immediate|a move`)
confirms Compel was the last remaining instance.

It differs from the four already fixed in two ways, so it needs a different
encoding: the target is **named** (`gather_information`, not player-chosen), and
the invocation is **optional** ("if you use this exchange to…"), so it requires
a two-option `choose` rather than a bare invoke.

**Finding 10.** "+1 if you share a bond" on the heart approach is missing —
third instance of the same class as Finding 1.

---

## Findings so far

| # | Move(s) | Severity | Finding |
|---|---|---|---|
| 1 | gather_information | gap | conditional +1 (community / bonded person) not encoded |
| 2 | heal | **bug** | roll method `player_choice` takes the *higher* of wits/iron; SRD says *lower*. `lowest` existed and was unused |
| 3 | heal | gap | "up to +2 health" encoded as flat +2; "or give" (ally targeting) absent |
| 4 | heal | minor | "you **may** clear it" encoded unconditional |
| 5 | make_camp, sojourn | **bug** | `choose(n)` does not enforce uniqueness — interpreter-level, affects all systems |
| 6 | make_camp | gap | Recuperate/Partake omit companions, which *are* modelled |
| 7 | enter_the_fray, undertake_a_journey, swear_an_iron_vow | **major** | no `create_track` op exists; three progress moves unreachable |
| 8 | reach_your_destination, fulfill_your_vow | **major** | miss branch needs partial progress reduction and rank mutation; neither op exists |
| 9 | compel | **bug** | "make that move now" encoded as deferred; missed by string-matching the fix |
| 10 | compel, undertake_a_journey, gather_information | gap | conditional "+1 if bonded" unencoded in three places |

### By kind

| Kind | Count | Examples |
|---|---|---|
| Missing IR capability | 3 | `create_track`, partial progress reduction, rank mutation |
| Interpreter defect | 1 | `choose(n)` uniqueness |
| Misreading of the text | 2 | Heal's roll method, Compel's deferral |
| Unencoded conditional | 3 | the "+1 if bonded" family |
| Modellable but omitted | 2 | companion healing, ally targeting |

---

## What this means

**The extraction score would have been meaningless.** Phase 3 scores an
extracted IR against the golden. With at least four defects in the golden, a
correct extraction would have been penalised for disagreeing with a wrong
answer, and an incorrect one might have been rewarded for sharing a mistake.
Scoring had to wait for this pass.

**"639 tests passing" was giving false confidence.** The tests encode the
author's reading, so a misreading is asserted rather than caught. Worse, in
Finding 7 the tests actively concealed the defect by constructing state the
engine cannot produce.

**Three automated checks all passed.** Each compares the IR to itself or to a
machine-readable derivative of it. None reads the book. That is the structural
gap this pass fills, and it is why the pass cannot be automated away — a rule
that was never encoded leaves nothing for a diff to find.

**The format is holding up better than the encoding.** Of ten findings, three
are missing capabilities and one is an interpreter defect; the other six are
authoring errors in data. That ratio is consistent with the
[second-system probes](second-system-findings.md): the shape is sound, the
content needs care.

---

## Next

Moves 10–35 remain. Reviewing all of them before fixing anything, so the fix
list is complete rather than patched against a moving target — and because
Finding 9 shows that fixing one instance of a pattern without searching for the
rest is how these survive.
