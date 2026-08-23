# Second System: What Blades in the Dark Breaks

An attempt to express *Blades in the Dark* in the Rule IR, run **before** building the ingestion
pipeline. Nine walls found: two are shape assumptions baked into the format, one is a latent
correctness bug that affects Ironsworn too, and six are additive gaps.

> This work is based on *Blades in the Dark*, product of One Seven Design, developed and authored by
> John Harper, and licensed for our use under the Creative Commons Attribution 3.0 Unported license.

## Why this ran before Phase 3

[Phase 4 §4.1](06-phase-4-unknown-systems.md#41-do-the-second-system-early) recommended a second
system at the end of Phase 1, and the reason is sharper in hindsight than when it was written:

**An extractor's failures and a format's inadequacies look identical.** If the ingester had been
built first and produced unusable IR for a new system, there would be no way to tell whether the
model misread the book or the schema could not hold the rule. Hand-authoring separates them —
a person who has read the page and still cannot encode it has found a format problem.

The corollary is that scoring extraction against *Ironsworn* proves less than it appears. The format
was fitted to Ironsworn; a high score there is partly self-fulfilling.

## Why Blades

Chosen for maximum structural distance, not popularity:

| Ironsworn | Blades |
|---|---|
| 1d6 + stat vs 2d10 | pool of Nd6, read the single highest |
| outcome from score vs challenge | outcome from one die face |
| match = both challenge dice equal | critical = **two or more 6s in the pool** |
| three tiers, one axis | three tiers **× three positions** |
| tracks: uniformly 10 boxes × 4 ticks | clocks: 4, 6 or 8 segments, chosen per clock |
| resources drain toward 0 | stress **fills** toward 9, then triggers trauma |

---

## The two shape assumptions

These are not missing features. They are places where the format assumed something true of
Ironsworn and false in general.

### W1 · Outcomes are keyed by tier alone

`Move.outcomes` is `Dict[tier, Outcome]`, and the runner does `outcomes[tier]`. That encodes
**outcome = f(tier)**.

Blades is **outcome = f(tier, position)**. The same 4/5 result means something different at
controlled, risky and desperate — the tier decides *whether* you succeed, position decides *what it
costs*. Nine outcome cells, not three.

The format accepts a key like `"partial@risky"` only because the dict key is an unvalidated string;
nothing selects on it, so the runner would look up `outcomes["weak_hit"]` and find nothing.

This is the deepest finding, and it generalises past Blades — Fate resolves on a *shift count*, and
many systems have a degrees-of-success axis orthogonal to success itself.

**Fix:** outcome selection becomes a small ordered list of `when` rules over the full resolution
context rather than a dict lookup on one key. Ironsworn's three outcomes become three rules that
test `tier`; Blades' nine test `tier` and `position`. No change to any existing Ironsworn data.

### W2 · Dice are reduced to a scalar before anything can inspect them

`_substitute_dice` replaces `3d6L2` with its total before evaluation, so tier and modifier
expressions see only `score`. Individual die faces are recorded on the `Roll` object but never
reach the sandbox.

Blades' critical is "two or more 6s in the pool" — a predicate over the dice *multiset*, not over
their total. It cannot be written at all.

Ironsworn's match rule hid this: `c[0] == c[1]` works because the challenge dice happen to be
exposed as separate expressions. That was luck, not design.

**Fix:** expose the rolled dice to expressions as a list, plus a `count_matching(dice, face)`
helper. Ironsworn's match could then also be written as `count_matching(challenge, max(challenge)) >= 2`,
though there is no reason to change it.

---

## The latent bug

### W3 · Dice substitution is eager, so a conditional rolls every branch

```
"2d6H1 if pool <= 0 else 3d6L2"   with pool = 0
   → evaluates correctly, but rolls BOTH groups: ['2d6H1', '3d6L2']
```

Substitution happens before evaluation, so every dice token in the string is rolled whether its
branch is taken or not. The unused roll still consumes RNG.

This is not a Blades-specific problem. **It silently breaks seeded replay** — the harness's core
guarantee — for any system whose resolution branches on state. Ironsworn has no such expression
today, which is the only reason it has not bitten.

**Fix:** make substitution lazy, or evaluate the condition first and substitute only the taken
branch.

---

## The six additive gaps

Straightforward, no design tension:

| # | Gap | Needed for |
|---|---|---|
| W4 | Dice count cannot be a variable — `pool d6` is a syntax error | Blades pools sized by action rating |
| W5 | No keep-highest-N notation; only drop-N (`3d6L2` fakes it for fixed N) | any dice-pool system |
| W6 | Track size is a system constant (`TrackConfig.boxes`) | Blades clocks pick 4/6/8 per clock |
| W7 | Resources have `on_underflow_move` but no overflow hook | stress filling to 9 → trauma |
| W8 | No way to declare an axis like position/effect as sheet state | setting position before a roll |
| W9 | Zero-dice rule (roll 2, take lowest, crit suppressed) needs W3 + W4 | Blades' zero-pool case |

---

## Verdict

**The format survives, with modifications.** Two shape assumptions to relax, one bug to fix, six
gaps to fill. Nothing here suggests starting over — the effect vocabulary, the sheet schema, the
provenance model and the layering all hold up unchanged, and the Ironsworn IR needs no edits.

That is roughly the best realistic outcome for a first contact with a mechanically distant system.
Had it been twenty walls with the effect model among them, the answer would have been that the
format was over-fitted and needed rethinking.

**Doing this before the ingester was the right call.** W1 in particular would have been discovered
as "the extractor keeps producing outcomes we can't execute", which is a much more expensive thing
to diagnose than a person reading the page and finding they cannot write it down.

## Resolution — all nine closed

| # | Wall | Fix |
|---|---|---|
| W1 | outcomes keyed by tier alone | `Move.outcome_rules`: an ordered list of `when` rules over the full resolution context. Ironsworn's tier-keyed dict still works untouched. |
| W2 | dice invisible to expressions | `ResolutionProfile.pool` rolls once and binds `dice`; `count_matching`, `highest`, `lowest` added. |
| W3 | eager substitution rolled every branch | dice rewrite to lazy **function calls**, so only the taken branch rolls. |
| W4 | dice count could not be a variable | `pool(n, sides)` takes an expression. |
| W5 | no keep-highest notation | `highest(pool(n, 6))`. |
| W6 | track size a system constant | `TrackConfig.allowed_sizes`. |
| W7 | no overflow hook | `ResourceDef.on_overflow_move` and `overflow_reset`. |
| W8 | no way to declare an axis | `SheetSchema.axes`. |
| W9 | zero-dice case | falls out of W3 + W4. |

Blades now plays through the same `ResolutionEngine`, `EffectInterpreter` and `MoveRunner` that run
Ironsworn, with **zero Python changes** — the Phase 4 §4.1 exit criterion. 27 tests cover the pool,
the double-six critical, the zero-dice floor, the position axis and stress/trauma.

The Ironsworn IR required **no edits at all**, which is the useful part: every change was additive.

### What it cost, and what it caught

Roughly a day's work against a pipeline that would otherwise have been built on a format missing
two shape assumptions. W3 is the one that justifies the whole exercise on its own — a latent bug in
already-shipped code that silently breaks seeded replay, invisible under Ironsworn because it has
no branching dice expression, and directly undermining the harness's core guarantee.

---

## Third probe: Cairn

A second probe, run after the Blades fixes landed, deliberately aimed at axes neither Ironsworn nor
Blades touches. Both of those are narrative-forward d6 games with small numbers and tier-based
outcomes; they are less different from each other than they look.

> This work is based on Cairn by Yochai Gal, licensed under CC BY-SA 4.0.

Chosen because Cairn *inverts* several assumptions in a ~10-page SRD:

| Axis | Cairn | Result |
|---|---|---|
| Roll-under resolution | a save passes on d20 **≤** ability, and 1 always passes / 20 always fails | **works unchanged** — ordered tiers handle the special cases |
| No-roll resolution | attacks always land; you roll damage directly, then subtract Armor | **works unchanged** — a dice expression inside an effect value needs no profile at all |
| Discrete structured resources | 10 inventory slots, bulky items take two, Fatigue occupies one, a full inventory drops you to 0 HP | **gap** |

### The one gap: discrete structured resources

`ResourceDef` models scalars. A counter can track *how many* slots are used, but not *what is in
them* — so it cannot answer "do you still have the torch?", cannot make a bulky item cost two slots,
and cannot represent Fatigue as an item that occupies one. The same gap covers D&D spell slots and
any ammunition-as-items system.

**Now fixed**, driven by two real instances rather than one. Deferring it was the wrong call, and
for a reason worth recording: a format whose stated goal is universality cannot carry a known
"cannot express this system" and call the omission discipline. "Additive, so defer" is a schedule
decision, not a design principle, and describing it as avoiding bloat conflated the two.

The legitimate version of that concern is narrower: the risk is not *quantity* of features but
features designed with **no driving example**, because a wrong abstraction costs more than a missing
one — a missing one is visible, a wrong one gets built on. So the fix was designed from three real
inventory models side by side rather than from Cairn alone:

| System | Shape |
|---|---|
| Cairn | capacity 10, items sized 1–2, Fatigue is a non-item entry that still occupies a slot, full inventory → 0 HP |
| Blades | capacity chosen per score from load level (3/5/6, or 5/7/8 with Mule), items checked as used |
| D&D spell slots | counters keyed by level — **not contents**, and scalar resources already express them |

The first two share one shape: a **container with a capacity and sized entries**. The third does
not, and is deliberately excluded rather than forced in — that exclusion is the part that makes the
abstraction driven rather than speculative.

`ContainerDef` adds `capacity` (literal or expression, so Blades reads its load level) and
`on_full_move` (so Cairn drops you to 0 HP). Effects gain `add_item` / `remove_item`; expressions
gain `has(items, id)` and a `<container>_used` count, so a rule can ask *whether you still have the
torch* — the thing a counter cannot answer. 18 tests, both systems.

### Stopping rule

Set before the probe ran: **if it is additive-only, stop and start Phase 3; if it breaks another
shape assumption, the format needs more work first.**

It was additive-only. Two of three inverted axes needed no changes at all, which is meaningfully
different from Blades, where two of nine findings were shape assumptions.

That ratio is the honest measure of universality, and it is the number to keep reporting as systems
land — not "is the format universal yet", which is asymptotic and unanswerable, but **how much each
new system reshapes versus extends**:

| System | Findings | Shape reshapes | Additive |
|---|---|---:|---:|
| Blades in the Dark | 9 | 2 | 7 |
| Cairn | 1 | 0 | 1 |

Two distinct claims sit behind the word "universal" and are worth keeping apart. The **runtime** is
universal in a checkable sense: the engine contains no game vocabulary, and tests grep for it. The
**format** is universal-so-far, an empirical claim that strengthens with each port and is never
finished. Phase 3's reach is bounded by the second, not the first.

---

## Order of work

1. **W3** first — it is a correctness bug in the existing engine, independent of Blades.
2. **W2** — dice visibility. Unblocks Blades' critical rule and is small.
3. **W1** — outcome selection rules. The largest change; Ironsworn data unaffected.
4. **W4, W5** — variable pools and keep-highest. Mechanical.
5. **W6, W7, W8** — per-track sizing, overflow hooks, declared axes.
6. Then encode Blades properly and run it end to end with **zero Python changes**, which is the
   actual exit criterion from [Phase 4 §4.1](06-phase-4-unknown-systems.md#41-do-the-second-system-early).
