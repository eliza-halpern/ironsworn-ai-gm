# Current State: What Exists, and What Blocks the Differential Test

Audit performed against `27e42d7` (master). ~10.7k lines of Python, 334 tests.

---

## 1. What is built

The repo is a mature, working Ironsworn engine — considerably further along than the paper's
"Phase 1" description of a baseline. It is not a prototype.

| Layer | Module | LOC | State |
|---|---|---|---|
| Interfaces | [`core/architecture.py`](../../core/architecture.py) | 247 | 4 ABCs + system-neutral result types |
| Schema | [`core/models.py`](../../core/models.py) | 144 | Pydantic, Ironsworn-typed |
| Rulebook | [`game/rulebook.py`](../../game/rulebook.py) | 258 | Datasworn `classic` v0.1.0, 4 indexes |
| Mechanics | [`game/mechanics.py`](../../game/mechanics.py) | 349 | Exact 600-outcome enumeration |
| State | [`game/state.py`](../../game/state.py) | 283 | In-memory, snapshot/restore |
| GM agent | [`agent/gm.py`](../../agent/gm.py) | 999 | 4-stage LLM pipeline |
| Orchestration | [`agent/graph.py`](../../agent/graph.py) | 1,967 | 8-node LangGraph, HITL interrupts |
| UI | [`app.py`](../../app.py) | 1,440 | Streamlit, save/load |
| Simulator | [`scripts/simulate_game.py`](../../scripts/simulate_game.py) | 940 | LLM "chaotic playtester" |
| Tests | `tests/` | 3,204 | 324 pass, 5 fail, 5 skip |

Three things here are more valuable than they may look, and the roadmap is built around them:

**The interface layer already is the paper's "swappable interface strategy."**
`IGameState` / `IRulebook` / `IMechanics` / `IGameMaster` ([`core/architecture.py:76-210`](../../core/architecture.py#L76))
are exactly the seam the paper argues for, and `OutcomeType`, `ResolutionResult`, `ActionProposal`
and `GameSnapshot` are already system-neutral. `OutcomeType` even carries cross-system mappings in
its comments (Ironsworn strong hit ≡ D&D DC met ≡ PbtA 10+). A second ruleset can be introduced
without touching these.

**The exact-probability engine is a genuine asset.** `calculate_odds`
([`game/mechanics.py:274-311`](../../game/mechanics.py#L274)) enumerates all 600 d6×d10×d10
combinations rather than sampling. Because it is exact, it is a *deterministic* function of
(stat, adds) — which makes it directly comparable between two engines with no statistical
tolerance. It becomes a free, high-signal equivalence check in Phase 2.

**The test suite is the specification.** 334 tests over moves, mechanics, rulebook parsing, and
state transitions. This is the artefact that will prove a re-implementation is faithful — provided
it is first made to pass (see §3.2).

---

## 2. Gap against the paper's target architecture

| Paper's layer | Paper's technology | Repo today | Gap |
|---|---|---|---|
| Narrative Engine | GPT-4o / Gemini 2.0 Pro | `agent/gm.py`, OpenAI `gpt-4o` | Prompt hardcodes Ironsworn move names |
| Mechanical Middleware | Datasworn, Pydantic | `game/mechanics.py` + `move_mappings` | Resolution is Python branching, not data |
| Execution Sandbox | simpleeval, xdice | inline `random.randint` | Absent |
| State Manager | PostgreSQL JSONB, Redis | in-memory Pydantic + Streamlit session | Absent |
| Ingestion Pipeline | Marker (Surya), Gemini Flash | pre-built Datasworn JSON | Absent |
| Orchestration / HITL | LangGraph + Postgres checkpointer | LangGraph + `MemorySaver` | Checkpoints are not durable |

The two rows that matter for the differential test are **Mechanical Middleware** and **Ingestion**.
Sandbox and Postgres are real work but they do not gate the experiment.

---

## 3. What blocks the differential test

Four findings. Each is a hard blocker, in the order they must be cleared.

### 3.1 The rules are not in a comparable form

The intended test is "does the pipeline produce the same structures as the prerecorded engine?"
But the prerecorded engine does not hold structures. It holds control flow.

Ironsworn's actual rules are currently distributed across:

| Location | What lives there |
|---|---|
| [`agent/gm.py:56-141`](../../agent/gm.py#L56) | `move_mappings` (35 moves → legal stats), `SUFFER_MOVES`, `NO_ROLL_MOVES`, `PROGRESS_ON_HIT`, `PROGRESS_ROLL_MOVES` |
| [`agent/gm.py:151-414`](../../agent/gm.py#L151) | Classification prompt naming every move in prose |
| [`agent/graph.py:28-58`](../../agent/graph.py#L28) | `XP_PER_RANK`, `HARM_ON_MISS`, `STRESS_ON_MISS`, `SUFFER_MOVE_STATS`, `FORSAKE_VOW_SPIRIT_COST` |
| [`agent/graph.py:137-306`](../../agent/graph.py#L137) | `apply_pay_the_price` — 170 lines of miss consequences |
| [`agent/graph.py:307-462`](../../agent/graph.py#L307) | `trigger_suffer_move` — per-move Python branches |
| [`agent/graph.py:498-789`](../../agent/graph.py#L498) | `handle_progress_effects`, `apply_critical_progress_effects` |
| [`game/mechanics.py:60-160`](../../game/mechanics.py#L60) | `1d6 + stat + adds` vs `2d10`, cap at 10 |
| [`game/state.py:91-192`](../../game/state.py#L91) | Clamps: `0..5` tracks, `-6..10` momentum, `10 - len(debilities)` |
| [`core/models.py:7-98`](../../core/models.py#L7) | `StatName` enum, track bounds, `ticks_per_rank` |

Roughly 800 lines of rule semantics with no schema. An extractor emitting JSON has nothing to be
diffed against. **This is what Phase 1 exists to fix** — not for tidiness, but to make the oracle
*readable by a comparator*.

### 3.2 The oracle has drifted from its own tests

`HARM_ON_MISS` and `STRESS_ON_MISS` are empty dicts
([`agent/graph.py:37-38`](../../agent/graph.py#L37)):

```python
HARM_ON_MISS = {}
STRESS_ON_MISS = {}
```

So `add_miss_consequences` ([`agent/graph.py:108`](../../agent/graph.py#L108)) is a no-op, and
`_MOVES_WITH_MISS_CONSEQUENCES` is the empty set. Four tests still assert the behaviour those
tables used to drive:

```
FAILED test_all_moves.py::TestAddMissConsequences::test_strike_miss_adds_health_damage
    self.assertEqual(result.resource_updates["health"], -2)  →  KeyError: 'health'
```

A fifth test fails on a stale patch target (`phase1_graph`) left by the rename in `27e42d7`;
four test files still carry `phase1_*` module names in their docstrings.

This matters beyond hygiene: **the tests and the code disagree about what Ironsworn says.** Before
either can serve as ground truth, that disagreement has to be resolved deliberately — is harm-on-miss
part of the rules or not? Whichever answer is chosen becomes part of the golden IR.

### 3.3 The oracle is contaminated with house rules

The engine intentionally departs from the book in at least six places. None are marked as
departures — they sit in the same functions as canonical rules.

| # | Departure | Location |
|---|---|---|
| 1 | Pay the Price effects re-weighted "for TEETH" (40% harm / 20% stress / 40% other) | [`graph.py:143-165`](../../agent/graph.py#L143) |
| 2 | Combat misses rolling 63–82 are **re-rolled** into 3–42 | [`graph.py:216-219`](../../agent/graph.py#L216) |
| 3 | "Mercy bounce": +2 momentum after 3 consecutive misses | [`graph.py:1675-1687`](../../agent/graph.py#L1675) |
| 4 | Vow cap — refuse a new vow while others are open | [`graph.py:1163`](../../agent/graph.py#L1163) |
| 5 | Prep cap — refuse consecutive `secure_an_advantage` | [`graph.py:1208`](../../agent/graph.py#L1208) |
| 6 | Tactical cooldown — forbid a move that just failed | [`graph.py:1246-1284`](../../agent/graph.py#L1246) |

Finding #1 has a second-order consequence worth stating on its own. The *text* shown to the player
comes from Datasworn's canonical table via `resolve_pay_the_price`
([`mechanics.py:329-341`](../../game/mechanics.py#L329)), but the *effect* applied comes from the
house partition in `apply_pay_the_price`. The two use the same d100 roll and disagree about what it
means. On a roll of 30 the player is told *"Something of value is lost or destroyed"* (canonical
row 24–32) while the engine applies Health −1 and Momentum −1 (house row 23–42). Finding #2
compounds it: the roll is narrated, then silently replaced.

For the differential test, this is decisive. **Diffed against the engine as it stands, a perfectly
correct extraction of the Ironsworn rulebook would be scored as wrong six times over.** Phase 1
therefore splits the IR into a `canonical` layer (the book — the only thing the diff sees) and a
`house` overlay (table-feel tuning and agent guardrails — applied at runtime, excluded from scoring).

### 3.4 Nothing is replayable

Dice are drawn from the module-global `random` in three files, unseeded and uninjectable:

```
game/mechanics.py:74,75,76,174,175,327,345
agent/graph.py:219,825,1006,1013,1014,1739,1826
agent/gm.py:799
```

Two engines cannot be run over the same inputs and compared while each rolls its own dice. There
is also no seam to pin the LLM classifier, which is independently nondeterministic. Phase 0 adds
both.

---

## 4. One further finding, off the critical path

Game state is not in the graph. `build_turn_graph`
([`agent/graph.py:847`](../../agent/graph.py#L847)) closes over a live `IronswornGameState` object
and mutates it in place; `GraphState` ([`graph.py:64-101`](../../agent/graph.py#L64)) carries only
turn plumbing. `app.py` allocates a **new `thread_id` per turn**
([`app.py:539-542`](../../app.py#L539)), so `MemorySaver` functions purely as interrupt plumbing
within a single turn, never as durable history. Durability is provided instead by
`create_save_data()` / `load_save_data()` JSON blobs.

Two consequences: the paper's idempotency concern does not currently bite (no interrupt sits
upstream of a state mutation within one node), but the checkpointer also cannot deliver what the
paper wants from it. And `_ptp_streak` ([`graph.py:868`](../../agent/graph.py#L868)) is
closure-level mutable state shared by every thread built from one graph, silently reset whenever a
save is loaded.

Tracked in [05-parallel-track-persistence.md](05-parallel-track-persistence.md).

---

## 5. Summary of blockers, in clearing order

1. **Replayability** — seeded dice, pinned classifier. Without it, no comparison runs. → Phase 0
2. **Test/code disagreement** — decide what the oracle actually claims. → Phase 0
3. **No comparable representation** — lift rules out of Python into a diffable format. → Phase 1
4. **Contamination** — separate book from house rules so the diff measures the right thing. → Phase 1
5. **No comparator** — structural and behavioural agreement scoring. → Phase 2
6. **No ingester** — the part the project is actually about. → Phase 3
