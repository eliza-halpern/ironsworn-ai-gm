# Structural Simplifications

A sweep for redundancy the current design is hiding — places where one fact is stated many times,
where a missing abstraction forced a workaround, or where two subsystems solve the same problem
differently. Measured against the working tree, not guessed at.

Most of these are *consequences* of the Rule IR rather than separate projects: once behaviour is
data, a surprising amount of machinery turns out to have existed only to hold that behaviour.
Listing them matters because they change how much of the port is "write new code" versus "delete
code and point at the IR."

Ranked by value.

---

## 1. The classification prompt is a hand-written serialization of the IR

**The single biggest one.** `agent/gm.py`'s `perceive_intent` system prompt is a **42,893-character,
734-line string literal** that names 21 move ids in prose and hand-writes, for each, its trigger
conditions, its negative constraints ("face_danger is NOT for: attacking…"), and worked examples.

Every one of those facts is about to exist as structured data on a `Move`. The prompt should be
*generated* from the IR — move catalogue, stat options, disambiguation hints, examples — not
maintained beside it.

Three payoffs:

- **It cannot drift.** Today a move added to `move_mappings` is invisible to the classifier until
  someone remembers to edit the prose.
- **It is required for universality anyway.** A PbtA game cannot use a prompt that names Ironsworn
  moves. There is no version of the universal agent where this literal survives.
- **The Theory A–E scaffolding survives and improves.** The reasoning strategies (implicit
  objective, negative constraints, double-barrelled actions) are system-agnostic and genuinely
  good. They become a template applied *over* IR data rather than prose entangled with it.

Also note this is where the anti-looping burden now lands after the guards were deleted, so it is
the piece under the most pressure to be good.

## 2. Move metadata is stated in eleven places

One fact — "what is a move and how does it behave" — is currently spread across:

| Location | Structure |
|---|---|
| `gm.py:60` | `move_mappings` (35 moves → legal stats) |
| `gm.py:106` | `SUFFER_MOVES` |
| `gm.py:117` | `NO_ROLL_MOVES` |
| `gm.py:129` | `PROGRESS_ON_HIT` |
| `gm.py:137` | `PROGRESS_ROLL_MOVES` |
| `graph.py:51` | `SUFFER_MOVE_STATS` |
| `graph.py:43` | `XP_PER_RANK` |
| `graph.py:58` | `FORSAKE_VOW_SPIRIT_COST` |
| `graph.py:115` | `_JOURNEY_MOVES` |
| `data/ironsworn.json` | `trigger.conditions[].roll_options[]` |
| the prompt | 21 move ids in prose |

`SUFFER_MOVE_STATS` is **byte-identical duplication**: all four of its entries repeat
`move_mappings` exactly, in a different file. Nothing keeps them in step.

The IR states each of these once, on the `Move`. Ten of the eleven structures disappear.

## 3. Three serialization mechanisms for overlapping state

- `GameSnapshot` + `create_snapshot` / `load_snapshot` ([`state.py:230`](../../game/state.py#L230)) — undo
- `create_save_data` / `load_save_data` ([`app.py:248`](../../app.py#L248)) — save files
- `GraphState` — turn plumbing
- (and now `Sheet.to_dict` / `from_dict`)

All serialize overlapping slices of the same game. Once state lives in `GraphState`
([persistence track](05-parallel-track-persistence.md#1-move-game-state-into-graphstate)), **undo
becomes a checkpoint rewind and save becomes a checkpoint export.** Two of the three mechanisms
delete, along with the format-drift bugs between them — `load_snapshot` already carries a
legacy-format branch for progress tracks.

## 4. `_pending_oracle_events` is an untyped event stream

`graph.py:173` pokes an undeclared attribute onto the state object; `app.py:435` drains it with
`getattr`. Same pattern for `_turn_the_tide_bonus` (`graph.py:477`).

Both exist because there was no typed channel for "things that happened this turn." The effect
interpreter already returns exactly that: an ordered list of `EffectLog`, each with an op, target,
delta and message. The side channel is the missing abstraction, already built.

`_turn_the_tide_bonus` specifically is what `GrantOptionEffect` models — a scoped, expiring bonus.

## 5. Meta-commands are game moves living in the view layer

`handle_meta_command` ([`app.py:838`](../../app.py#L838)) intercepts four commands before the graph
sees them. Three of them **are moves in Datasworn's own list**, verified:

| Command | In the move list |
|---|---|
| `oracle` → `ask_the_oracle` | yes |
| `milestone` → `reach_a_milestone` | yes |
| `forsake` → `forsake_your_vow` | yes |

Implementing them in Streamlit means they bypass the graph entirely — no logging, no checkpoint, no
effect pipeline, no interrupt. `_do_forsake` even re-implements vow spirit cost against
`FORSAKE_VOW_SPIRIT_COST` rather than going through a move.

Under [D-021](decisions.md) they stop being buttons the app knows about and become moves the UI
discovers. `undo` is the only genuine meta-command, and it collapses into a checkpoint rewind (§3).

## 6. Four resolution methods are two profiles

`resolve_action` / `resolve_progress_roll` and `calculate_odds` / `calculate_progress_odds` are the
same logic written twice — the progress variants are the action variants with the action die
removed. 355 lines.

Already proven redundant: `ResolutionEngine.odds` reproduces the hand-written 600-combination
enumeration exactly, and the same engine runs both profiles plus a PbtA 2d6 and a d20 profile.

## 7. `pending_moves` re-implements effect chaining

`GraphState` carries `pending_moves` and `primary_resolved`, threaded through 18 sites, to queue
reactive moves after a primary one resolves. `InvokeMoveEffect` with depth already does this —
recursively, with a cycle guard, and expressible as data rather than as graph plumbing.

The suffer chain is the motivating case, and it is exactly `invoke_move`.

## 8. Four eagerly built rulebook indexes

`IronswornRulebook.__init__` builds `moves_index`, `outcomes_index`, `full_text_index` and
`oracles_index`, each keyed twice (by id and by lowercased name). This is a hand-rolled object
model over JSON.

The IR *is* that object model, typed and validated. `search_rules` — substring matching over move
names — is the retrieval layer Phase 3 replaces anyway.

## 9. `build_turn_graph` is a 1,120-line closure

Twelve nested functions (8 nodes, 4 routers) closing over `gm`, `state`, `mechanics`, `rulebook`,
`hero`, `logger`, `rng` plus mutable cells `_clarify_streak`, `_last_miss_context`,
`_last_outcome_was_miss`.

Consequences: no node can be unit-tested in isolation; per-session state has nowhere to live except
closure cells, which are shared across every thread built from one graph and silently reset on load;
and the file is hard to navigate.

Nodes become methods on a `TurnEngine`, and the mutable cells move into `GraphState` where
`forbidden_moves` already lived before it was deleted — there was never a principled reason some
turn state was in the TypedDict and some was in a closure.

## 10. Three consumers each drive the graph their own way

`app.py` and `scripts/simulate_game.py` both implement stream / interrupt / resume loops (six call
sites each), and the Phase 2 harness will need a third. One `SessionDriver` serves all three, and
the simulator stops drifting from the app it is meant to be testing.

## 11. The `subtype` string vocabulary is an untyped render protocol

`app.py` tags entries with `"narrative"`, `"pushback"`, `"pay_the_price"`, `"oracle_event"`,
`"roll_result"`, `"opening"`, `"system"` and dispatches on the string. These map almost
one-to-one onto `EffectLog.op` plus a few presentation kinds — the same information, re-derived at
the boundary. Worth unifying when the UI becomes schema-driven.

## 12. `OutcomeType` hardcodes a five-tier vocabulary

60 usages across the codebase branch on a fixed enum, while IR tiers are open — a system may have
two outcome bands or six. Since [D-002](decisions.md), `CRITICAL_SUCCESS` and `CRITICAL_FAILURE`
never differ mechanically from their base tiers in Ironsworn.

Not a deletion: it stays valuable as a **cross-system display vocabulary**, and its comments already
map Ironsworn / PbtA / d20 onto each other. But the engine should branch on IR tier ids, and
`OutcomeType` should be a presentation-layer mapping rather than the type the mechanics speak.

---

## What this adds up to

Measured, not estimated:

| Module | Lines | Fate |
|---|---:|---|
| `core/models.py` | 144 | replaced by `SheetSchema` + `Sheet` |
| `game/state.py` | 283 | 12 of 16 methods are `Sheet` plumbing |
| `game/mechanics.py` | 355 | replaced by `ResolutionEngine` (§6) |
| `game/rulebook.py` | 258 | replaced by the IR (§8) |
| `agent/graph.py` rule logic | 597 | replaced by effects (§7) |
| `agent/gm.py` tables + prompt | 274 | generated from the IR (§1, §2) |
| **Python deleted** | **1,911** | |

Against that:

| | Lines | Status |
|---|---:|---|
| `ruleir/` runtime | 1,791 | already written |
| `systems/ironsworn/*.json` | 460 today, ~2,000 with 35 moves | mostly still to author |

**The codebase gets bigger, not smaller.** Roughly 1,900 lines of Python out, roughly 3,800 lines of
Python-plus-JSON in.

That is the intended direction, and a line count is the wrong lens for it. Three things actually
change:

1. **One implementation instead of eleven descriptions.** The 1,791 lines of `ruleir/` are written
   once and serve every system; the 1,911 they replace describe Ironsworn specifically, eleven times
   over (§2).
2. **The Python stops encoding a game.** What remains is a runtime. Ironsworn becomes a data file,
   which is what "system-agnostic" has to mean in practice.
3. **The growth is in the extractable half.** This is the point that matters for the project's
   actual goal: a pipeline can emit `ironsworn.canonical.ruleir.json`. No pipeline will ever emit
   `handle_progress_effects`. Every rule that moves from Python into JSON moves from
   *unreachable by ingestion* to *reachable*, and simultaneously becomes something the Phase 2
   harness can diff. Lines of JSON are the deliverable, not the cost.

The earlier version of this section claimed a net saving of ~650 lines. That was wrong twice: it
overstated `gm.py` by ~530 lines (the classification prompt is ~43,000 characters but only 190
physical lines — very long concatenated lines, and characters were mistaken for lines), and it
omitted the JSON side of the ledger entirely.

## Sequencing

None of these are separate projects and none should be done speculatively.

- **§1, §2, §6, §7, §8** fall out of the 35 moves. They are the port, not extra work.
- **§3, §4, §9** belong with moving state into `GraphState` — the [persistence
  track](05-parallel-track-persistence.md), best done during Phase 1 since it touches the same code.
- **§5, §11, §12** belong with the schema-driven UI ([D-021](decisions.md)), scheduled alongside the
  second hand-authored system.
- **§10** is worth doing just before Phase 2, when the harness becomes the third consumer and the
  duplication would otherwise triple.

The one to resist doing early is §9. Restructuring `build_turn_graph` before the moves land means
restructuring it twice.
