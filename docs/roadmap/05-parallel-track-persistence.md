# Parallel Track: Persistence

**Status.** Real work the source paper calls for, and genuinely needed for multiplayer or resumable
campaigns. **Not on the critical path** to the differential test — tracked separately so it does not
block the experiment.

Worth doing during Phase 1, because the refactor that fixes the underlying problem is the same
refactor that Phase 1 performs anyway.

---

## The actual problem

The paper asks for a Postgres checkpointer and worries about idempotency on resume. Neither concern
lands correctly here, because of a structural issue underneath both:

**Game state is not in the graph.**

`build_turn_graph` ([`agent/graph.py:847`](../../agent/graph.py#L847)) closes over a live
`IronswornGameState` and mutates it in place. `GraphState`
([`graph.py:64-101`](../../agent/graph.py#L64)) carries only turn plumbing — `move_id`, `proposal`,
`logs`, `pending_moves`. Health, momentum, tracks, and conditions live outside it.

Three consequences follow:

1. **Checkpoints are nearly empty.** `MemorySaver` persists turn plumbing against a game state it
   cannot see. `app.py` allocates a **new `thread_id` every turn**
   ([`app.py:539-542`](../../app.py#L539)), which is the natural workaround — the checkpointer is
   being used purely as interrupt plumbing within a single turn.
2. **Durability is bolted on beside it.** `create_save_data()` / `load_save_data()`
   ([`app.py:248-392`](../../app.py#L248)) hand-serialise the whole session to JSON, duplicating
   what a checkpointer exists to do.
3. **Some state has nowhere to live at all.** `_ptp_streak`, `_clarify_streak` and
   `_last_miss_context` ([`graph.py:861-877`](../../agent/graph.py#L861)) are mutable closure cells
   on the graph object — shared by every thread built from it, invisible to snapshots, and silently
   reset whenever a save is loaded. `forbidden_moves` made it into `GraphState`; these did not, for
   no principled reason.

The paper's idempotency concern does not currently bite: `interrupt()` sits in `node_propose`
([`graph.py:1571`](../../agent/graph.py#L1571)), upstream of every state mutation in `node_execute`,
so a resume re-runs an LLM call but does not double-apply damage. That is luck, not design — it
holds only while no interrupt is introduced downstream. The `choose` effect op from
[Phase 1](02-phase-1-rule-ir.md) does exactly that, so this becomes live the moment Face Danger's
weak-hit choice is implemented.

---

## The fix, in order

### 1. Move game state into `GraphState`

The prerequisite for everything else. `GraphState` gains a `character` field holding the serialised
sheet; nodes take state in and return state out rather than mutating a closed-over object.

This is not extra work — Phase 1 is already replacing `IronswornCharacter` with a schema-driven
`Character` that is a plain dict plus a `SheetSchema`. A dict is exactly what a `TypedDict` field
and a JSONB column both want. Doing the two together costs almost nothing; doing them separately
means migrating twice.

Payoffs beyond persistence: nodes become pure functions of `(state, input) → state`, so they are
unit-testable in isolation — which the 1,120-line closure in `build_turn_graph` currently prevents —
and undo becomes a checkpoint rewind rather than the bespoke snapshot machinery in
[`state.py:230-283`](../../game/state.py#L230).

### 2. One thread per campaign

With state in the graph, `thread_id` becomes the campaign identifier rather than a per-turn
throwaway. Turn history, undo, and branching all follow from the checkpointer.

### 3. Postgres checkpointer

`langgraph-checkpoint-postgres` in place of `MemorySaver`. A config change once steps 1 and 2 land;
a rewrite before then. Docker is available on this machine, so a compose file for local Postgres is
the natural setup.

### 4. JSONB for the sheet

The paper's `jsonb_set` argument is sound and the reasoning is worth keeping: every system has
different attributes, so a fixed relational schema cannot work. Ironsworn has momentum and supply;
D&D has armour class and spell slots.

One correction to the paper's framing, though — `jsonb_set` is presented there as the mechanism for
partial updates, motivated by not rewriting the whole document per change. At the scale of one
character sheet (a few KB), that optimisation is immaterial, and LangGraph will be writing whole
checkpoints regardless. The real reason to use JSONB is **schema flexibility**, and the real reason
to reach for `jsonb_set` is *concurrency* — two players in one campaign updating different fields
without clobbering each other. Worth being precise about, because the concurrency case suggests a
different design (per-field writes, optimistic locking) than the size case would.

### 5. Idempotency

Once `choose` interrupts sit downstream of state mutations, resume-safety becomes real. Two options:

- **Split the node.** Mutations happen after the interrupt, never before. Cleanest, and it fits the
  effect-interpreter design: the `choose` op resolves to a branch, *then* effects apply.
- **Idempotency keys.** Each effect application carries a turn-scoped id; re-application is a no-op.
  More robust, more machinery.

Start with the split; add keys only if a case appears that the split cannot express.

---

## Exit criteria

- [ ] `GraphState` carries the full character sheet; no node mutates a closed-over object.
- [ ] No mutable closure state on the graph — `_ptp_streak` and siblings live in `GraphState`.
- [ ] One `thread_id` per campaign; turn history recoverable from the checkpointer.
- [ ] Postgres checkpointer behind a config flag, `MemorySaver` still the default for tests.
- [ ] A campaign survives a process restart with no bespoke save/load path.
- [ ] Resuming from a `choose` interrupt applies effects exactly once, with a test that proves it.

## Deliberately out of scope

Redis, multi-user sessions, and auth. The paper mentions Redis for state caching; there is no
measured performance problem here, and adding a second store before there is one is speed for its
own sake.
