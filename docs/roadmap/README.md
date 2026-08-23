# Roadmap: From a Hardcoded Ironsworn Engine to PDF-Reconstructed Systems

**Goal.** Given a rulebook PDF as the only input, agentically reconstruct a playable RPG system.

**Method.** Author Ironsworn by hand in a universal rule format, from the rulebook. Then have an
LLM extract the *same* book into the *same* format. Diff the two. If the pipeline reproduces what a
careful human encoding produced, it works — and then you point it at a book nobody has encoded.

**Rule IR** — *Intermediate Representation*, the compiler term. Source → IR → target, where the
middle form is the one built for analysis and comparison. Here: rulebook → Rule IR → playable
engine. A PDF cannot be diffed against Python, but two Rule IRs can be diffed against each other.

Both sides are instances of one schema, executed by one engine. That is what makes the comparison
meaningful: it is not "old implementation vs new implementation", it is two encodings of the same
rules in a form built to be compared.

```
                    ┌──────────────► hand-authored Rule IR ──┐
Ironsworn rulebook ─┤        (a person reads the book)       ├─► diff ─► score
                    └──────────────► extracted Rule IR ──────┘
                             (the pipeline reads the book)

                 both run on the same generic engine
```

The hardcoded Python engine that started this repo is **not** the control group. It was the source
material the hand-authored IR was drafted from — and reading the SRD against it found
[18 places where it was wrong](rules-conformance-audit.md), so it could never have served as ground
truth. The rulebook is the authority; the hand-authored IR is the record of what it says.

---

## The problem this roadmap solves

The differential test as currently imagined **cannot run**, for a reason that has nothing to do
with ingestion quality:

> Ironsworn's rules are not stored in a form anything can be compared against. They are expressed
> as Python control flow, spread across `agent/gm.py`, `agent/graph.py`, `game/mechanics.py`,
> `game/state.py`, and `core/models.py`. An ingestion pipeline emits *data*. You cannot diff
> a `for` loop against a JSON object.

So the pipeline could be perfect and the test would still return nothing meaningful.

Three further obstacles, all confirmed in the code (details in
[00-current-state.md](00-current-state.md)):

1. **The oracle is wrong about Ironsworn.** Checked line by line against the official SRD, the
   engine diverges from the book in **18 places**, including three that affect every single roll.
   Momentum is paid out by outcome tier rather than by move, which is not an Ironsworn rule at all;
   combat initiative is never tracked, so Strike and Clash are mechanically interchangeable; and
   momentum burn — which the book calls central to play — is absent. Full findings with SRD
   citations in **[rules-conformance-audit.md](rules-conformance-audit.md)**.
2. **The oracle is contaminated.** Six further departures are *deliberate* — a re-weighted Pay the
   Price table, a combat severity remap, a mercy bounce, vow caps, prep caps, tactical cooldowns.
   None are labelled as such, so they are indistinguishable from the bugs. Diffed naively, a
   *correct* extraction fails on every one.
3. **Nothing is replayable.** Dice come from module-global `random.*` in three files, unseeded and
   uninjectable. Two engines cannot be run over the same transcript and compared.

Obstacle 1 is the one that reframes the project. The control group cannot certify an extractor
while it is itself misreading the book — so the roadmap corrects it against the SRD *as part of*
lifting it into a comparable form, rather than faithfully preserving its behaviour.

The roadmap fixes these in dependency order, and only then builds the ingester.

---

## Phase map

| Phase | Name | Delivers | Critical path |
|---|---|---|---|
| — | [Conformance audit](rules-conformance-audit.md) | 18 rule bugs found against the SRD; the refactor spec | ✅ done |
| [0](01-phase-0-determinism.md) | Make the oracle replayable | Seeded RNG, decision record/replay, green suite, CI | ✅ |
| [1](02-phase-1-rule-ir.md) | Rule IR | A declarative rule format + Ironsworn lifted into it | ✅ |
| [2](03-phase-2-equivalence-harness.md) | Equivalence harness | Structural + behavioural comparators, scoring | ✅ |
| [3](04-phase-3-ingestion.md) | Ingestion | PDF → Rule IR, scored against the golden IR | ✅ |
| — | [Persistence](05-parallel-track-persistence.md) | Postgres JSONB, durable checkpoints | parallel |
| [4](06-phase-4-unknown-systems.md) | Unknown systems | Second system, then a book never hardcoded | ✅ |

Phases 0→3 are strictly sequential; each is a prerequisite for the next. Persistence is real work
the PDF calls for, but it is *not* on the critical path to the differential test — it is tracked
separately so it does not block the experiment.

---

## Exit criteria

Each phase is done when a specific, checkable claim becomes true.

| Phase | Exit criterion |
|---|---|
| 0 | The same seed replays the same 200-turn game twice, byte-identical. Suite green in CI. |
| 1 | `ironsworn.canonical.ruleir.json` drives the generic engine, every Class A–C audit finding is fixed with an SRD citation, and the test suite passes. |
| 2 | The harness replays a 3,000-turn corpus through both engines and reports a per-rule agreement score. Divergences map exactly to the recorded corrections. |
| 3 | The IR extracted from the Ironsworn PDF scores ≥95% behavioural agreement against the golden IR, with a reviewed provenance trail. |
| 4 | A system with no hardcoded implementation is ingested and played end to end, with divergences attributable to named, listed gaps. |

---

## Why this ordering, and not the PDF's

The source paper ("Architectural Frameworks for System-Agnostic Tabletop Roleplaying Game
Agents") proposes: Phase 1 Ironsworn baseline via Datasworn → Phase 2 universal via multimodal
ingestion. That ordering assumes the baseline's rules already live in data because Datasworn is
a JSON file.

They do not. Datasworn supplies **text** — trigger prose, outcome prose, oracle tables, the
Pay the Price d100 rows. Every question of *behaviour* — which stat a move rolls, what a miss
costs, how a suffer chain cascades, when momentum resets — is answered by Python in this repo.
That is the half ingestion has to reproduce, and it is the half with no schema.

So the paper's two phases get a phase inserted between them: **build the target format first,
prove it can hold Ironsworn, and only then aim a pipeline at it.** The ingester is the last
component, not the first — because until the format exists, there is nothing to ingest *into*
and nothing to score against.

---

## What each document is for

- **[rules-conformance-audit.md](rules-conformance-audit.md)** — the engine checked rule by rule
  against the official SRD. 18 bugs, 6 house rules, and the correct fix order. This is the
  specification the refactor works from, and the seed of the golden Rule IR. **Start here.**
- **[second-system-findings.md](second-system-findings.md)** — an attempt to encode *Blades in the
  Dark* in the format, run before building the ingester. Nine walls: two shape assumptions, one
  latent bug that breaks seeded replay, six additive gaps. The format survives with modifications.
- **[move-review.md](move-review.md)** — the slow pass: every move's full SRD text read against its
  full encoding, one at a time. 9 of 35 done, 10 findings, four of them serious — including three
  progress moves that can never fire because no move creates a track. Documents why three layers of
  automated checking all passed while these were present.
- **[simplifications.md](simplifications.md)** — twelve structural redundancies the current design
  hides, with measurements: one fact stated in eleven places, three overlapping serialization
  mechanisms, a 43KB prompt that is a hand-written serialization of the IR. Mostly consequences of
  the port rather than separate work, but they change what the port costs.
- **[decisions.md](decisions.md)** — the audit trail. Every deliberate departure from what the old
  engine did, with its SRD citation. Phase 3's score is unfalsifiable without it: when an extractor
  disagrees with the golden IR, this file is what says whether the IR or the extractor is wrong.
- **[00-current-state.md](00-current-state.md)** — audit of the ~10.7k LOC as it stands, the gap
  against the paper's target architecture, and why the oracle cannot currently be diffed.
- **[01-phase-0-determinism.md](01-phase-0-determinism.md)** — the small, unglamorous work that
  makes any comparison possible at all.
- **[02-phase-1-rule-ir.md](02-phase-1-rule-ir.md)** — the linchpin. Full draft schema, effect-op
  vocabulary, the canonical/house layering that decontaminates the oracle, and the port plan.
- **[03-phase-2-equivalence-harness.md](03-phase-2-equivalence-harness.md)** — how the two engines
  are compared, why behavioural agreement is the gate and structural diff is only the diagnostic,
  and why classification accuracy is measured separately.
- **[04-phase-3-ingestion.md](04-phase-3-ingestion.md)** — Marker/Surya, layout-aware chunking,
  constrained extraction with provenance, the human review loop, and the scoring run.
- **[05-parallel-track-persistence.md](05-parallel-track-persistence.md)** — Postgres JSONB, durable
  checkpointing, and the latent bug where game state lives outside the graph.
- **[06-phase-4-unknown-systems.md](06-phase-4-unknown-systems.md)** — generalisation, and an
  honest list of what will not survive extraction.
