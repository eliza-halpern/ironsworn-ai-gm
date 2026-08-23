# Rules Conformance Audit: Engine vs. the Ironsworn SRD

Every mechanical claim in this document is checked against the official
[Ironsworn System Reference Document](https://tedtschopp.github.io/Ironsworn-SRD/). Line references
below (`SRD:nnn`) are into the SRD converted to Markdown; code references are into this repo at
`27e42d7`.

> This work is based on Ironsworn (found at www.ironswornrpg.com), created by Shawn Tomkin, and
> licensed for our use under the Creative Commons Attribution 4.0 International License
> https://creativecommons.org/licenses/by/4.0/.

**Why this document exists.** The plan is to validate a PDF-ingestion pipeline by diffing what it
extracts against what this engine encodes by hand. That only works if the hand-encoded side is
*right*. It substantially is not. The findings below are the corrections that must land before the
engine can serve as ground truth — and, restated as data, they are the seed of the golden Rule IR.

**Verdict summary.**

| Class | Finding | Count |
|---|---|---|
| A | Systemic — affects every action roll | 3 |
| B | Core mechanic absent entirely | 4 |
| C | Per-move divergence from the book | 11 |
| D | Deliberate house rule — keep, but label | 6 |

Classes A–C are bugs. Class D is intentional design that must be *moved*, not fixed.

---

## Class A — Systemic errors

### A1. Momentum is granted by outcome tier instead of by move · **critical**

[`game/mechanics.py:118-135`](../../game/mechanics.py#L118) awards momentum on *every* action roll
purely from the result tier:

```python
if outcome == OutcomeType.CRITICAL_FAILURE:   resource_updates["momentum"] = -2
elif outcome == OutcomeType.FAILURE:          resource_updates["momentum"] = -1
elif outcome == OutcomeType.CRITICAL_SUCCESS: resource_updates["momentum"] = 3
elif outcome == OutcomeType.SUCCESS:          resource_updates["momentum"] = 2
```

This is not an Ironsworn rule. The SRD is explicit that momentum comes from *individual move
outcomes* — "You gain momentum as an outcome or option when making moves… If a move tells you to
add momentum" (SRD:184). There is no tier-based momentum economy.

The per-move truth, from the book:

| Move | Strong hit | Weak hit | Miss |
|---|---|---|---|
| Face Danger (SRD:919) | +1 momentum | *player chooses a cost* | Pay the Price |
| Secure an Advantage (SRD:948) | *choose:* +1 to next move **or** +2 momentum | +1 momentum | Pay the Price |
| Gather Information (SRD:973) | +2 momentum | +1 momentum | Pay the Price |
| Enter the Fray (SRD:1350) | +2 momentum, initiative | *choose:* +2 momentum **or** initiative | Pay the Price |

So Face Danger's strong hit pays **+1**, and the engine pays **+2**. Gather Information's weak hit
pays **+1**, and the engine pays **0**. Every miss loses momentum in the engine; the book attaches
no momentum penalty to a miss at all — the cost comes from Pay the Price.

Impact: momentum drives burning, resets, max, and the Face a Setback trigger. Getting its income
wrong distorts the entire game economy on every single turn. This is the single most consequential
finding in the audit.

**Fix:** delete the tier-based block. Momentum deltas move into per-move outcome effects.

### A2. Matches are treated as mechanical amplifiers · **major**

[`mechanics.py:107-115`](../../game/mechanics.py#L107) promotes a match to `CRITICAL_SUCCESS` /
`CRITICAL_FAILURE`, then pays amplified momentum (+3 / −2), and
[`graph.py:222`](../../agent/graph.py#L222) doubles harm on a critical.

The SRD treats a match as a **narrative prompt**, not a mechanical modifier (SRD:157-166): it is
the trigger to add a twist, a complication, or a new danger. Strong hit and miss are the only two
cases the book describes. No extra momentum, no doubled harm.

Two supporting observations:

- The engine's `elif outcome in (SUCCESS, PARTIAL)` match branch
  ([`mechanics.py:143`](../../game/mechanics.py#L143)) is **dead code**. If `c1 == c2`, then
  `score > c1` and `score > c2` are the same test — a match makes a weak hit arithmetically
  impossible. This is exactly why the SRD only documents the two cases.
- `OutcomeType.CRITICAL_SUCCESS` / `CRITICAL_FAILURE` are still useful as a cross-system vocabulary
  (D&D nat 20/1). Ironsworn simply should not *pay* differently for them.

**Fix:** keep match detection and surface it as a narrative cue; drop the mechanical amplification.

### A3. Miss consequences are re-weighted away from the book, and the text lies · **major**

Already flagged in [00-current-state.md §3.3](00-current-state.md#33-the-oracle-is-contaminated-with-house-rules).
Restated here because it is a correctness bug, not just contamination:
`resolve_pay_the_price` ([`mechanics.py:329`](../../game/mechanics.py#L329)) returns the canonical
Datasworn row for the d100 roll, but `apply_pay_the_price`
([`graph.py:222-300`](../../agent/graph.py#L222)) applies effects from a different, hand-tuned
partition of the same d100. On a roll of 30 the player reads *"Something of value is lost or
destroyed"* (canonical 24–32) while the engine deducts health and momentum (house 23–42).

[`graph.py:216-219`](../../agent/graph.py#L216) compounds it: on a combat miss rolling 63–82, a
*second* random draw silently replaces the roll — after the original has already been narrated.

**Fix:** the canonical layer applies the effect matching the text. The re-weighting moves to the
house overlay (Class D), where narration is regenerated from the overlay's own table.

---

## Class B — Core mechanics not implemented

### B1. Burning momentum · **critical**

The SRD calls this "a powerful option… central to playing Ironsworn" (SRD:201). After a roll, with
positive momentum, the player may cancel any challenge die lower than their momentum, converting a
miss into a weak or strong hit — then resets momentum.

Absent from the codebase. `MomentumTrack.reset_value` exists at
[`core/models.py:44`](../../core/models.py#L44) annotated `# Future:` and is never read. Datasworn
carries `allow_momentum_burn: true` per move; the loader never reads it.

This is a player-agency mechanic, so it needs a HITL prompt — the `choose` effect op in the Rule IR
is exactly the right vehicle.

### B2. Momentum reset scaling with debilities · **major**

SRD:213 — default reset is +2; **one** debility lowers it to +1; **more than one** lowers it to 0.
Not implemented (blocked on B1, which is the only thing that triggers a reset).

Note the asymmetry with max momentum, which the engine *does* get right:
[`state.py:91`](../../game/state.py#L91) computes `10 - len(debilities)`, matching SRD:232. Reset
does not scale linearly the same way — it is 2 / 1 / 0, not `2 - n`.

### B3. Negative momentum cancels the action die · **major**

SRD:222 — when momentum is below 0 and *equals* the action die's value, the action die is cancelled;
the score becomes stat + adds alone. Not implemented in
[`resolve_action`](../../game/mechanics.py#L60).

This also silently breaks `calculate_odds`: the exact 600-combination enumeration
([`mechanics.py:274`](../../game/mechanics.py#L274)) does not model the cancellation, so the odds
shown to the player at negative momentum are wrong. Since the odds engine is otherwise exact, this
is worth fixing carefully — it takes momentum as a new input.

### B4. Combat initiative · **critical**

Initiative decides which combat move is legal: Strike requires the player to *have* it (SRD:1365),
Clash is for when the foe has it (SRD:1387), and Turn the Tide *steals* it (SRD:1414).

There is no initiative state anywhere. The word appears only in narration strings
([`graph.py:524`](../../agent/graph.py#L524)) and in the classifier prompt
([`gm.py:283-284`](../../agent/gm.py#L283)) — the engine tells the player they have initiative and
then never tracks it. The LLM is asked to infer from context what should be a boolean on the
character.

Consequence: Strike and Clash are mechanically interchangeable today, and Enter the Fray's weak-hit
choice between momentum and initiative is meaningless. Combat is substantially not the book's game.

---

## Class C — Per-move divergences

| # | Move | Book (SRD) | Engine | Sev |
|---|---|---|---|---|
| C1 | Face Danger | Weak hit: player **chooses** −1 momentum / Endure Harm 1 / Endure Stress 1 / −1 supply (SRD:921) | No choice offered; nothing applied | major |
| C2 | Secure an Advantage | Strong hit: **choose** +1 to next move **or** +2 momentum (SRD:955) | Always +2 momentum | major |
| C3 | Secure an Advantage | Weak hit: +1 momentum (SRD:959) | 0 | minor |
| C4 | Gather Information | +1 when in a community or with a bonded person (SRD:967) | Not implemented | minor |
| C5 | Enter the Fray | Weak hit: **choose** +2 momentum **or** initiative (SRD:1354) | Auto-takes +2 momentum ([`graph.py:528`](../../agent/graph.py#L528)) | major |
| C6 | Strike / Clash | Harm is weapon-based: 2 deadly / 1 improvised, **+1 more** on a Strike strong hit (SRD:1371) | One rank-mark per hit, weapon ignored | major |
| C7 | Strike / Clash | Each **point** of harm marks progress at the foe's rank (SRD:300) — 2 harm on a dangerous foe = 4 boxes | Single `mark_progress()` call | major |
| C8 | Clash | Weak hit: inflict harm **then Pay the Price** (SRD:1395) | PtP only on a miss | major |
| C9 | Foe harm output | Foes inflict harm by rank: 1/2/3/4/5 (SRD:1336) | Flat 1, doubled on crit ([`graph.py:222`](../../agent/graph.py#L222)) | major |
| C10 | End the Fight | Requires a **strong hit on a prior decisive-action move** to trigger (SRD:1428) | Only a progress-score guard ([`graph.py:1106`](../../agent/graph.py#L1106)) | minor |
| C11 | Turn the Tide | +1 add **and** +1 momentum on a hit; steals initiative (SRD:1414) | +1 add only; momentum handled separately; no initiative | minor |

C6 and C7 compound: a deadly-weapon Strike strong hit against a dangerous foe should mark
**3 harm × 2 boxes = 6 boxes**. The engine marks 2. Fights therefore run roughly three times longer
than the book intends, which is likely a large part of why the anti-zombie guards in Class D were
needed at all.

---

## Class D — House rules, removed

These were deliberate departures from the book, added to make play work with an LLM at the table.
The decision has since been taken to **remove them all**; the canonical layer is the whole game.

| # | Rule | Location | Status |
|---|---|---|---|
| D1 | Pay the Price re-weighted "for TEETH" | [`graph.py:143`](../../agent/graph.py#L143) | canonical version authored in the IR; legacy path pending |
| D2 | Combat misses remapped into the harm range | `graph.py` | removed |
| D3 | Mercy bounce: +2 momentum after 3 straight misses | `graph.py` | removed |
| D4 | Vow cap | `graph.py` | removed |
| D5 | Prep cap on repeated Secure an Advantage | `graph.py` | removed |
| D6 | Tactical cooldown on a just-failed move | `graph.py` | removed |

Two reasons they existed, neither of which survives the Class A–C corrections.

D1–D3 were compensating for bugs. Misses were under-costed only because tier-based momentum (A1)
paid +2 on every strong hit, and fights ran roughly three times too long (C6/C7). D3 then softened
the death spiral the first two produced. Applied correctly, the book's own economy already has the
teeth these were reaching for.

D4–D6 were compensating for a weak model — an early LLM player that swore vows compulsively, farmed
Secure an Advantage, and retried moves that had just failed. That is a property of the agent, not of
Ironsworn, and it belongs to prompt engineering. Worth noting that with A1 fixed, prep farming is no
longer profitable anyway: Secure an Advantage now pays +1 on a weak hit rather than +2 plus tier
momentum, and a miss carries a real cost.

Removing the guards makes anti-looping an empirical question rather than a settled one, so the
[Phase 2 classification eval](03-phase-2-equivalence-harness.md#21-two-comparators-different-jobs)
gains explicit loop metrics: consecutive identical moves, vows opened per session, prep-to-action
ratio, retry-after-failure rate. If looping returns it shows up as a number, and the fix goes in the
prompt.

The `canonical` / `house` / `guards` layering stays in the schema and loader with nothing in the
latter two. It is still what keeps the canonical layer falsifiable, and it is the mechanism homebrew
and supplements will use.

**This resolves the contamination problem by deletion rather than separation** — the engine and the
golden IR now make the same claim about Ironsworn, so Phase 3 scores against an unambiguous target.

## Correct as written

Confirmed against the book, for the avoidance of doubt during refactoring:

- Action score = `min(10, 1d6 + stat + adds)`, cap at 10 (SRD:136) ✓
- Ties go to the challenge dice — strictly `>`, never `>=` (SRD:155) ✓
- Strong / weak / miss thresholds (SRD:146) ✓
- Progress score counts **fully filled** boxes only, `ticks // 4` (SRD:278) ✓
- Rank → ticks per mark: 12 / 8 / 4 / 2 / 1 (SRD:261) ✓
- Max momentum = `10 − debilities` (SRD:232) ✓
- Minimum momentum −6, triggering Face a Setback (SRD:226) ✓
- Momentum ignored on progress rolls (SRD:288) ✓
- Bonds always mark 1 tick, no rank (SRD:265) ✓
- Datasworn already encodes each move's legal stats under `trigger.conditions[].roll_options[]`

That last point is worth acting on: `move_mappings` in
[`gm.py:56-104`](../../agent/gm.py#L56) hand-types 35 moves' stat options that are already present
in `data/ironsworn.json`, and can silently drift from it. It should be derived, not duplicated.

---

## Recommended fix order

Dependency-ordered; each step is verifiable before the next.

1. **A1** — remove tier momentum. Largest behavioural correction; do it first so later fixes are measured against a sane economy.
2. **C1, C2, C3, C5** — per-move momentum and the `choose` prompts. Needs the HITL effect op.
3. **B4** — initiative as character state. Unblocks correct Strike/Clash/Turn the Tide.
4. **C6, C7, C9** — the harm model: weapon damage, per-point rank marking, rank-based foe output.
5. **A2** — demote matches to narrative cues.
6. **A3, D1, D2** — split canonical Pay the Price from the house overlay.
7. **B1, B2** — momentum burn and debility-scaled reset.
8. **B3** — negative-momentum die cancellation, including in `calculate_odds`.
9. **C4, C8, C10, C11** — remaining move-level details.
10. **D3–D6** — re-tune the guards against the corrected economy.

Every step lands as data in the Rule IR, with the SRD line reference as its `provenance`. The
existing test suite is updated alongside — and where a test asserted the old, wrong behaviour, the
change is recorded in `decisions.md` with its SRD citation, so Phase 3 can tell a deliberate
correction apart from an extraction error.
