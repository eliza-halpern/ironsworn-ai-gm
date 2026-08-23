# Phase 2: The Equivalence Harness

**Goal.** A tool that takes two rule representations and reports, per rule, whether they agree —
with a score meaningful enough to gate Phase 3.

**Why it is its own phase.** The comparator is the instrument the entire project is measured with.
Building it while also building the ingester means debugging two unknowns at once. Built now, it
has a known-good input pair to calibrate against: hardcoded Ironsworn versus IR Ironsworn. With the
audit's corrections held aside, that pair must score 100%; with them applied, it must diverge at
exactly the corrected rules and nowhere else. A harness that cannot account for its own reference
implementation to the turn is broken, and that is worth discovering before an extractor is in the
picture.

---

## 2.1 Two comparators, different jobs

The intuitive test is "diff the JSON." That is necessary but insufficient, and used alone it will
mislead.

### Structural comparator — the diagnostic

Normalises both IRs (canonical key order, resolved `@refs`, sorted option lists, expressions parsed
to canonical AST form) and diffs node by node. Every rule node gets a verdict:

| Verdict | Meaning |
|---|---|
| `exact` | Identical after normalisation |
| `equivalent` | Different encoding, same semantics (see below) |
| `divergent` | Both present, they disagree |
| `missing` | In golden, absent from candidate |
| `extra` | In candidate, absent from golden — possible hallucination |

**Structural exact-match will underreport, and that is expected.** Ironsworn's Face Danger weak hit
— *"suffer −1 momentum, −1 health, or −1 supply"* — is correctly encodable as a `choose` with three
`adjust` effects, or as three alternative outcome branches, or as a `choose` whose options invoke
`endure_harm` rather than adjusting health directly. All three play identically. A comparator that
demands one spelling will fail correct extractions.

Hence `equivalent`: a small set of normalisation rules (unwrap single-option `choose`, inline
`invoke_move` into a move with no roll, canonicalise commutative effect order). Keep the set small
and explicit — every rule added is an assumption about what "the same" means, and an over-eager
normaliser silently converts real divergences into false agreement.

Structural output is a **diagnostic**: it says *which rule* diverged and *how*. It is not the gate.

### Behavioural comparator — the gate

Replays the Phase 0 corpus through both engines and diffs the state trajectory.

```
for each recorded turn:
    seed both RNGs identically
    pin both classifiers to the recorded move_id
    step engine A (hardcoded)  → state_A, rolls_A, effects_A
    step engine B (IR-driven)  → state_B, rolls_B, effects_B
    assert state_A == state_B
```

Compared after every turn: all resources, conditions, every progress track's tick count, momentum,
XP, companion health, and the ordered list of effects applied. Divergence is reported with the turn
index, the move, and the first field that differs.

This tolerates encoding differences and catches semantic errors the structural diff cannot — a rule
that looks right in JSON but plays wrong. It is the pass/fail criterion.

**Pinning the classifier is the point.** The corpus records which move was chosen each turn; replay
forces both engines to that move. This isolates *mechanical* equivalence from *classification*
variance, which are separate questions with separate failure modes.

### Classification eval — measured separately

Whether the agent maps *"I vault over the pit"* to `face_danger` is a different question from
whether `face_danger` resolves correctly. Conflating them produces a number that moves for two
unrelated reasons.

Build a fixed labelled set — ~300 player utterances with expected move ids, drawn from the corpus
and hand-labelled — and score classification accuracy against it independently. The current
prompt's Theory A–E scaffolding ([`gm.py:151-414`](../../agent/gm.py#L151)) is a real asset here,
and this set is what will show whether it survives being generated from IR data in Phase 3 rather
than hand-written.

---

## 2.2 Scoring

```
=== Rule IR Equivalence Report ===
golden:     ironsworn.canonical.ruleir.json  (hand, 35 moves, 6 tables)
candidate:  ironsworn.extracted.ruleir.json  (marker+llm, 2026-08-23)

STRUCTURAL                                      BEHAVIOURAL
  exact          124 / 147   84.4%                turns replayed     3,000
  equivalent      14 / 147    9.5%                turns agreeing     2,847   94.9%
  divergent        6 / 147    4.1%                first divergence   turn 38
  missing          3 / 147    2.0%                moves w/ divergence    4
  extra            2                              exact-odds parity   PASS

DIVERGENT
  moves.endure_harm.outcomes.miss
    golden:     invoke_move(face_death)
    candidate:  adjust(health, -1)
    → 61 turns affected.  page 71, span [402,890], confidence 0.62
```

Two headline numbers, deliberately: structural agreement says *how much of the book was read
correctly*, behavioural agreement says *how much of the game plays correctly*. They fail
differently and both are worth knowing.

Turn-count attribution per divergent rule is what makes the report actionable — it separates a
misread footnote from a misread core loop.

---

## 2.3 Calibration

Before the harness is trusted, run it on inputs whose answer is known:

| Run | Expected |
|---|---|
| hardcoded vs IR Ironsworn, corrections excluded | 100% both comparators. Anything less is a harness or port bug. |
| hardcoded vs IR Ironsworn, corrections included | Divergence at exactly the audit's Class A–C entries, each attributable to one SRD citation. |
| canonical vs canonical + house overlay | Divergence at exactly the 6 known house rules, nowhere else. |
| canonical vs deliberately corrupted IR | Mutation testing — see below. |

The second run is the one that validates the decontamination from
[Phase 1](02-phase-1-rule-ir.md#12-layering-how-the-oracle-gets-decontaminated). If it reports
divergences beyond the six, house rules are still leaking into the canonical layer.

**Mutation testing** is how the harness earns trust. Programmatically corrupt the golden IR —
flip a tier boundary, change an effect's sign, drop a `choose` option, swap two stats — and confirm
the harness catches each one. A mutation that survives is a blind spot, and it is far better to
find it here than to have Phase 3 report a falsely clean 98%.

---

## Exit criteria

- [ ] Hardcoded vs IR Ironsworn: 100% structural and behavioural over 3,000 turns, once the audit's recorded corrections are excluded.
- [ ] Every divergence that remains maps to a Class A–C finding and its SRD line.
- [ ] House-overlay run flags exactly the six known deviations.
- [ ] ≥95% of injected mutations detected; survivors documented as known blind spots.
- [ ] Report attributes each divergence to a rule node, a provenance span, and a turn count.
- [ ] Classification eval set built and baselined against the current hand-written prompt.
- [ ] `python -m harness.compare golden.json candidate.json --corpus tapes/` runs in CI.

## Note on what this harness is really for

It is written to score an extractor, but it outlives that use. It is also the regression gate for
every future change to the engine, the acceptance test for community-contributed system definitions,
and the tool that answers "did that homebrew supplement break anything?"

Worth building at that quality now, since Phase 3 will lean on it entirely.
