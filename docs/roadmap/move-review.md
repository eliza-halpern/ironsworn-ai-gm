# Move-by-Move Review Against the SRD

A slow, manual pass: for each move, read the **complete** SRD text beside the
**complete** encoding, and decide. One move at a time.

**Status: all 35 reviewed. 10 clean, 25 with findings — including 3 moves that
crash on invocation and 5 with major defects.**

| Severity | Count | Meaning |
|---|---:|---|
| **Crash** | 3 | raises on any invocation; two are reachable from common play |
| **Major** | 5 | a core mechanic is absent or unreachable |
| **Bug** | 6 | the rule is encoded, and encoded wrongly |
| **Gap** | 8 | a stated effect is missing |
| Minor | 3 | small omissions |
| Clean | 10 | |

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

---

# Moves 10–35

## Move 10 — Sojourn  ❌

| Element | SRD | Encoded | |
|---|---|---|---|
| Roll | "+heart. **If you share a bond, add +1**" | `+heart`, bonus absent | ⚠️ |
| Strong / weak | choose two / choose one | `choose(2)` / `choose(1)` | ✓ |
| **Extra pick** | **"If you share a bond, choose one more"** | absent | ❌ |
| **Focus roll** | **"On a hit… focus on one of your chosen recover actions and roll +heart again… strong hit +2 more, weak hit +1 more, miss loses all benefits for that action"** | **absent entirely** | ❌ |
| Mend / Hearten / Equip | clear a debility, +1 track | all three | ✓ |
| Recuperate | "+2 health for yourself **and any companions**" | self only | ⚠️ |
| Consort / Provision / Plan | +2 spirit / supply / momentum | all three | ✓ |
| Take a quest | "Swear an Iron Vow and add +1" | `grant_option` | ✓ |
| Miss | "Pay the Price" | `invoke pay_the_price` | ✓ |
| Uniqueness | choose-two constraint | not enforced | ❌ |

**Finding 11 — the focus roll is absent entirely.** A nested resolution: after
choosing, roll +heart again on one chosen action for +2/+1 more, or lose that
action's benefit on a miss. It *is* expressible (a `sojourn_focus` sub-move
invoked from the outcome), so unlike Findings 7 and 8 this is an authoring
omission, not a missing capability.

**Finding 12** — "choose one more if bonded" needs `choose.count` to accept an
expression rather than a literal.

---

## Move 11 — Draw the Circle  ⚠️

| Element | SRD | Encoded | |
|---|---|---|---|
| Roll | "+heart. **+1 if you share a bond with this community**" | bonus absent | ⚠️ |
| Setup | you hold initiative at the start | `initiative = True` | ✓ |
| Strong hit | "+1 momentum… **up to three** boasts, +1 momentum each" | `momentum +1`, `choose(3)` | ✓ |
| Weak hit | "one boast in exchange for +1 momentum" | `choose(1)` | ✓ |
| Grant first strike | "Your foe has initiative" | `initiative = False` | ✓ |
| Bare yourself | "**your foe's harm is +1**" | sets `bared`, **never read** | ⚠️ |
| Hold no iron | "your harm is 1" | `weapon = unarmed` → derived harm 1 | ✓ |
| Bloody yourself | "Endure Harm (1 harm)" | `invoke endure_harm value=1` | ✓ |
| To the death | narrative | sets `to_the_death` | ✓ |
| Miss | foe has initiative, Pay the Price | both | ✓ |
| Uniqueness | — | same boast 3× = +3 momentum | ❌ |

**Finding 13** — `bared` is written but nothing reads it; foe harm is not
computed from the sheet, so the boast is mechanically inert.

---

## Move 12 — Forge a Bond  ❌

| Element | SRD | Encoded | |
|---|---|---|---|
| Roll | +heart | +heart | ✓ |
| **Reroll** | **"If you make this move after you successfully Fulfill Your Vow to their benefit, you may reroll any dice"** | **absent — no reroll op exists** | ❌ |
| Strong hit | "mark a tick on your bond progress track" | `mark_progress bonds` — **rank-based** | ❌ |
| Strong hit | choose: +1 spirit / +2 momentum | both | ✓ |
| **Weak hit** | **"do it (or Swear an Iron Vow), and mark the bond. If you decline or fail, Pay the Price"** | **no mechanical effect** | ❌ |
| Miss | "you are refused. Pay the Price" | `invoke pay_the_price` | ✓ |

**Finding 14 — bonds mark a flat tick, not a rank-based one.** SRD:265: *"you
always mark 1 tick… Bonds are not given a challenge rank."* `mark_progress`
reads `rank.ticks_per_mark`, and the bonds track has no rank. Combined with
Finding 7, the bonds track is never created either.

**Finding 15** — no reroll capability exists in the IR.
**Finding 16** — the weak hit is an empty list.

---

## Move 13 — Test Your Bond  ❌

| Element | SRD | Encoded | |
|---|---|---|---|
| Strong hit | choose: +1 spirit / +2 momentum | both | ✓ |
| **Weak hit** | "prove your loyalty… **If you decline or fail, clear the bond and Pay the Price**" | no effect | ❌ |
| **Miss** | "**clear the bond** and Pay the Price" | Pay the Price only | ❌ |

**Finding 17 — "clear the bond" cannot be expressed.** `mark_progress` runs
`range(max(0, times))`, so a negative count is a silent no-op. There is **no way
to reduce a progress track by ticks** — the same missing capability as Finding 8.

---

## Move 14 — Aid Your Ally  ❌ *(self-inflicted regression)*

| Element | SRD | Encoded | |
|---|---|---|---|
| Roll | Secure an Advantage's five stats | all five | ✓ |
| Strong hit | "you **and your ally** have initiative" | `initiative = True` | ✓ |
| — option 0 | "your ally takes +2 momentum" | narrative (ally unmodelled) | ✓ |
| — option 1 | "**your ally** makes an immediate move with a +1 add" | `invoke PLAYER CHOICE +1` → **benefits the actor** | ❌ |
| Weak / miss | both lose initiative | `initiative = False` | ✓ |

**Finding 18 — introduced by my own fix earlier in this session.** Correcting the
deferred-invocation bug, I added an immediate invoke to option 1 — but the book
gives that move to the **ally**. Option 0 correctly no-ops because allies are
unmodelled (O-006); option 1 now hands the acting character a free +1 move. The
two options contradict each other, and I made them so.

---

## Move 15 — Write Your Epilogue  ✓ *(with a caveat)*

| Element | SRD | Encoded | |
|---|---|---|---|
| Type | progress move vs bonds, momentum ignored | `progress_roll`, `+bonds` | ✓ |
| Strong / weak / miss | all purely narrative | no effects | ✓ |

Correct as written — but given Findings 7 and 14 the bonds track is never
created and never correctly marked, so this always rolls a progress score of
**0**. The move is right; its input is broken.

---

## Move 16 — Enter the Fray  ❌ **major**

| Element | SRD | Encoded | |
|---|---|---|---|
| **Setup** | **"first set the rank of each of your foes"** + rank table | **no track created** | ❌ |
| Rank table | 3/2/1 progress per harm; inflicts 1–5 harm | in sheet `ranks` | ✓ |
| Rolls | heart (face off) / shadow (unaware) / wits (ambushed) | all three | ✓ |
| Strong hit | "+2 momentum. You have initiative" | both | ✓ |
| Weak hit | choose: +2 momentum / take initiative | `choose(1)` of 2 | ✓ |
| Miss | "Pay the Price. Your foe has initiative" | both | ✓ |

Everything correct **except** it never creates the foe track, so every
subsequent Strike marks progress on nothing.

---

## Move 17 — Strike  ✓

| Element | SRD | Encoded | |
|---|---|---|---|
| Precondition | "When you have initiative" | `requires initiative` | ✓ |
| Rolls | +iron close / +edge ranged | both | ✓ |
| Strong hit | "inflict +1 harm. You retain initiative" | `times = harm + 1`, `initiative = True` | ✓ |
| Weak hit | "inflict your harm and lose initiative" | `times = harm`, `initiative = False` | ✓ |
| Miss | "Pay the Price. Your foe has initiative" | both | ✓ |

**Clean.**

---

## Move 18 — Clash  ✓

| Element | SRD | Encoded | |
|---|---|---|---|
| Precondition | "When your foe has initiative" | `requires not initiative` | ✓ |
| Rolls | +iron close / +edge volley | both | ✓ |
| Strong hit | "inflict your harm and choose one. You have the initiative" | harm, `initiative = True`, `choose(1)` | ✓ |
| — bolster | "+1 momentum" | `momentum +1` | ✓ |
| — opening | "Inflict +1 harm" | `mark_progress times=1` | ✓ |
| Weak hit | "inflict your harm, but then Pay the Price. Your foe has initiative" | all three | ✓ |
| Miss | "outmatched… Pay the Price. Your foe has initiative" | both | ✓ |

**Clean.**

---

## Move 19 — Turn the Tide  ⚠️

| Element | SRD | Encoded | |
|---|---|---|---|
| **"Once per fight"** | stated | **not enforced** | ❌ |
| Steal initiative | "steal initiative from your foe" | `initiative = True` | ✓ |
| Make a move | "to make a move (not a progress move)… add +1" | `invoke PLAYER CHOICE, not progress_roll, +1` | ✓ |
| On a hit | "take +1 momentum on a hit" | `on_hit: momentum +1` | ✓ |
| On a miss | "If you fail to score a hit on that move… Pay the Price" | `on_miss: invoke pay_the_price` | ✓ |

**Finding 19** — the old engine tracked `turn_the_tide_available` on the progress
track; the IR dropped it and nothing replaced it, so it can be used every round.

---

## Move 20 — End the Fight  ⚠️

| Element | SRD | Encoded | |
|---|---|---|---|
| **Trigger** | "**When you make a move to take decisive action, and score a strong hit**" | only `has_combat_track` | ⚠️ |
| Type | progress move, momentum ignored | `progress_roll` | ✓ |
| Strong hit | "this foe is no longer in the fight" | `clear_progress` | ✓ |
| Weak hit | "as above, but choose one" — 6 costs | `clear_progress` + `choose(1)` of 6 | ✓ |
| Miss | "you have lost this fight. Pay the Price" | `invoke pay_the_price`, track kept | ✓ |

**Finding 20** — the prior-strong-hit trigger is unmodelled (audit C10). The
strong hit also sets `initiative = False`, which the book does not state.

---

## Move 21 — Battle  ✓

| Element | SRD | Encoded | |
|---|---|---|---|
| Rolls | five approaches | all five | ✓ |
| Strong hit | "achieve your objective unconditionally. Take +2 momentum" | `momentum +2` | ✓ |
| Weak hit | "achieve your objective, but not without cost. Pay the Price" | `invoke pay_the_price` | ✓ |
| Miss | "defeated and the objective is lost. Pay the Price" | `invoke pay_the_price` | ✓ |

**Clean.**

---

## Move 22 — Endure Harm  ⚠️

| Element | SRD | Encoded | |
|---|---|---|---|
| Damage | "suffer -health equal to your foe's rank" | `setup: health -value` | ✓ |
| **Overflow** | **"If your health is 0, suffer -momentum equal to any remaining -health"** | **absent** | ❌ |
| Roll | "+health or +iron, **whichever is higher**" | `method: highest` | ✓ |
| Strong hit | Shake it off (if health > 0) / Embrace the pain | both, guard present | ✓ |
| Weak hit | "you press on" | no effect | ✓ |
| Miss | "-1 momentum. If at 0 health, mark wounded **or maimed**, or roll the table" | `momentum -1` + guarded `choose` | ⚠️ |

**Finding 21 — damage past zero does not convert to momentum.** `health` has no
`on_underflow_move`, and wiring one would still be wrong: the hook passes
`{"amount": abs(delta)}`, the *requested* delta rather than the **unabsorbed
remainder**. Three harm at one health should cost two momentum; the hook reports
three. Identical gap for spirit in Endure Stress.

**Finding 22** — the miss offers only "wounded"; the book offers "wounded or maimed".

> A note on method: my review tool initially did not render `when` guards on
> `choose` effects, and I nearly recorded a false finding here. Fixed mid-review.
> The instrument needed checking as much as the data did.

---

## Move 23 — Face Death  ❌

| Element | SRD | Encoded | |
|---|---|---|---|
| Roll | +heart | +heart | ✓ |
| Strong hit | "death rejects you" — narrative | no effect | ✓ |
| Weak hit | choose: die nobly / bargain | `choose(1)` of 2 | ✓ |
| — bargain | "Swear an Iron Vow… **If you fail to score a hit… or refuse the quest, you are dead.** Otherwise you return… cursed" | `add_condition cursed` **then** `invoke swear_an_iron_vow` | ❌ |
| Miss | "you are dead" | `dead = True` | ✓ |

**Finding 23 — the order is backwards and the failure case is dropped.** `cursed`
is applied *before* the vow resolves, and "if you fail the vow, you are dead" is
unencoded. A player who bargains and then misses survives, cursed, instead of
dying.

---

## Move 24 — Companion Endure Harm  ⚠️

| Element | SRD | Encoded | |
|---|---|---|---|
| Damage | "-health equal to harm inflicted" | `setup: health -value` scope companion | ✓ |
| **Overflow** | "exchange leftover -health for -momentum" | absent | ❌ |
| Roll | "+heart or +your companion's health, **whichever is higher**" | `+heart, +asset`, `highest` | ✓ |
| Strong hit | "your companion rallies. Give them +1 health" | `health +1` companion | ✓ |
| Weak hit | "**they cannot assist you until they gain +1 health**" | absent | ⚠️ |
| Miss | "-1 momentum" | `momentum -1` | ✓ |
| Miss | "**gravely wounded and out of action… they die in an hour or two**" | absent | ⚠️ |
| Miss with a 1 | "**if you roll a miss with a 1 on your action die and their health is 0, they are now dead. Take 1 experience per marked ability and remove the asset**" | absent | ❌ |

**Finding 24 — a rule keyed on the raw action die is inexpressible.** Outcome
rules see `tier`, `score` and `dice`, but on an action roll the action die is
folded into the score and never exposed separately.

---

## Move 25 — Endure Stress  ⚠️

Structurally identical to Endure Harm and correct throughout, with the **same
spirit→momentum overflow gap** (Finding 21). Guards render correctly, confirming
the `spirit == 0` condition is present on the miss branch.

---

## Move 26 — Face Desolation  ❌

Carries the **same defect as Face Death** (Finding 23): `tormented` applied before
the vow resolves, and "if you fail the vow, you are lost" unencoded. A failed
bargain leaves the character alive and tormented instead of lost.

---

## Move 27 — Out of Supply  ❌ **crashes**

| Element | SRD | Encoded | |
|---|---|---|---|
| Trigger | "when your supply is exhausted (reduced to 0)" | **nothing invokes it** | ❌ |
| Mark | "mark unprepared" | `add_condition unprepared` | ✓ |
| Overflow | "exchange each additional -supply for -health, -spirit or -momentum" | guarded on **`unprepared_overflow`** | ❌ |
| Restriction | "you cannot increase your supply track while unprepared" | absent | ⚠️ |

**Finding 25 — a guard references a variable that does not exist.**
`unprepared_overflow` is defined nowhere; `_guard_passes` raises
`ExpressionError` on any invocation. Verified by running the move.

**Finding 26 — and nothing ever invokes it.** `supply` has no
`on_underflow_move`. The `unprepared` condition is granted automatically via
`on_resource_zero`, which masks the symptom — the move is dead code that would
crash if reached.

---

## Move 28 — Face a Setback  ⚠️

| Element | SRD | Encoded | |
|---|---|---|---|
| Trigger | momentum at −6 and losing more | invoked via `on_underflow_move` | ✓ |
| Exchange | "for health, spirit, or supply" | three options, `amount` threaded | ✓ |
| **Undermine progress** | "for each additional -momentum, clear 1 unit of progress per rank" | `mark_progress times = 0 - amount` → **silent no-op** | ❌ |

Runs cleanly, but the fourth option does nothing: `range(max(0, negative))` is
empty. Finding 17 again.

---

## Move 29 — Swear an Iron Vow  ❌ **major**

| Element | SRD | Encoded | |
|---|---|---|---|
| **Setup** | "write your vow and **give the quest a rank**" | **no track created** | ❌ |
| Roll | "+heart. **+1 if bonded**" | `+heart`, bonus absent | ⚠️ |
| Strong hit | "+2 momentum" | `momentum +2` | ✓ |
| Weak hit | "+1 momentum" | `momentum +1` | ✓ |
| Miss | choose: press on (−2 momentum) / give up (Forsake) | both | ✓ |

Third confirmation of Finding 7 — the vow track is never created, so
`fulfill_your_vow` can never fire.

---

## Move 30 — Reach a Milestone  ✓

| Element | SRD | Encoded | |
|---|---|---|---|
| Effect | "mark progress" at the quest's rank (3/2/1/2t/1t) | `mark_progress vow times=1` at rank rate | ✓ |

**Clean.**

---

## Move 31 — Fulfill Your Vow  ❌ **major**

| Element | SRD | Encoded | |
|---|---|---|---|
| Type | progress move, momentum ignored | `progress_roll` | ✓ |
| Strong hit | "quest complete. **Mark experience** (1/2/3/4/5 by rank)" | `clear_progress` only — **no XP** | ❌ |
| Weak hit | "**mark experience** (0/1/2/3/4 by rank)" | no XP | ❌ |
| Weak hit | "You may Swear an Iron Vow to set things right. If you do, add +1" | `grant_option` — correct, it is conditional | ✓ |
| Miss | "You recommit: clear all but one filled progress, raise the rank" | **empty** | ❌ |
| Miss | "You give up: Forsake Your Vow" | `invoke forsake_your_vow` | ✓ |

**Finding 27 — XP is never awarded anywhere in the system.** No effect op writes
it, `xp_earned` and `xp_spent` are absent from `eval_context`, and Fulfill Your
Vow is Ironsworn's **only** XP source. Character advancement is entirely
non-functional.

---

## Move 32 — Forsake Your Vow  ❌ **crashes**

| Element | SRD | Encoded | |
|---|---|---|---|
| Clear | "clear the vow" | `clear_progress vow` | ✓ |
| Stress | "Endure Stress, -spirit equal to the rank of your quest" | `invoke endure_stress value='rank_value'` | ❌ |

**`rank_value` is defined nowhere.** Raises `ExpressionError`. Reachable from
three common paths: Swear an Iron Vow's miss, Fulfill Your Vow's miss, and the
Endure Stress miss table. A player who misses a vow roll and chooses "give up"
crashes the engine.

---

## Move 33 — Advance  ❌ **crashes**

| Element | SRD | Encoded | |
|---|---|---|---|
| Spend | "3 experience for a new asset, 2 to upgrade" | `choose(1)`, guards on **`xp_available`** | ❌ |

`xp_available` does not exist. Moot regardless, since no XP is ever earned
(Finding 27).

---

## Move 34 — Pay the Price  ✓

| Element | SRD | Encoded | |
|---|---|---|---|
| Option 1 | "Make the most obvious negative outcome happen" | narrative, no effect | ✓ |
| Option 2 | "Envision two outcomes… Ask the Oracle" | `invoke ask_the_oracle` | ✓ |
| Option 3 | "Roll on the following table" | `roll_table pay_the_price` | ✓ |

**Clean.**

---

## Move 35 — Ask the Oracle  ✓

| Element | SRD | Encoded | |
|---|---|---|---|
| Draw a conclusion | decide yourself | narrative, no effect | ✓ |
| Yes/no | five likelihood tables at 11/26/51/76/91 | all five | ✓ |
| Pick two | "rate one as likely and roll" | covered by the likely table | ✓ |
| Spark an idea | brainstorm / random prompt | not encoded — purely narrative | ✓ |

**Clean.**

---

# Complete findings

| Severity | Count |
|---|---:|
| **Crash on invocation** | 3 |
| **Major** — a core mechanic absent or unreachable | 5 |
| **Bug** — encoded, and encoded wrongly | 6 |
| **Gap** — a stated effect missing | 8 |
| Minor | 3 |
| Clean | 10 |

## The three crashers

| Move | Cause | Reachable from |
|---|---|---|
| `out_of_supply` | guard on undefined `unprepared_overflow` | nothing invokes it (also dead) |
| `forsake_your_vow` | `rank_value` undefined | Swear an Iron Vow miss, Fulfill Your Vow miss, Endure Stress miss table |
| `advance` | guards on undefined `xp_available` | player choice |

All three share one cause: **an expression referencing a name that exists
nowhere**. Nothing validates that a `when` guard or an `args` expression only
uses names the sheet can supply. A load-time check over every expression in an
IR would have caught all three, and will catch the same class in extracted IRs.

## Missing IR capabilities

These are not authoring errors; the format cannot express them.

| Capability | Needed by |
|---|---|
| `create_track` | Enter the Fray, Undertake a Journey, Swear an Iron Vow |
| reduce a track by ticks | Test Your Bond, Face a Setback, Reach Your Destination, Fulfill Your Vow |
| mutate a track's rank | Reach Your Destination, Fulfill Your Vow |
| award XP | Fulfill Your Vow (Ironsworn's only source) |
| flat vs rank-based marking | Forge a Bond (bonds mark 1 tick, no rank) |
| reroll dice | Forge a Bond |
| expose the raw action die | Companion Endure Harm |
| overflow remainder to another resource | Endure Harm, Endure Stress, Companion Endure Harm |
| enforce choice uniqueness | Make Camp, Sojourn, Draw the Circle |
| once-per-scene limits | Turn the Tide |
| `choose.count` as an expression | Sojourn |

## Recurring patterns

**The empty effects list is the single most common defect.** Nine outcomes are
encoded as `[]` where the book states a mechanical effect. An empty list is
well-formed, validates, and passes every test that does not specifically assert
the missing behaviour — so it is invisible to all three automated checks. When
the format could not express something, I wrote nothing and moved on.

**Conditional bonuses are systematically dropped.** Five moves carry a "+1 if you
share a bond" style clause; none is encoded. The trigger schema has no place for
a conditional add.

**Companions are modelled but ignored.** `AdjustEffect.scope="companion"` exists
and Sena Vell's Kestrel has a health track, yet Make Camp and Sojourn heal only
the character.

## What this changes

**Phase 3 scoring was meaningless as planned.** With 25 of 35 moves carrying
findings, a correct extraction would have been penalised for disagreeing with a
wrong golden, and a wrong one might have been rewarded for sharing a mistake.

**The test suite was measuring the wrong thing.** 639 tests passed against three
crashing moves and an entirely non-functional advancement system. The tests
encode the author's reading, and in Finding 7's case actively concealed the
defect by constructing state the engine cannot produce.

**The instrument needed auditing too.** My review tool did not render `when`
guards on `choose` effects, and I nearly filed a false finding because of it.

**The format is still holding.** Of 25 findings, 11 are missing capabilities and
1 is an interpreter defect; the remaining 13 are authoring errors in data.
Nothing here suggests the IR's shape is wrong — it suggests that authoring 35
moves by hand, against a book, is exactly as error-prone as expecting a model to
do it, which is the premise the whole project rests on.
