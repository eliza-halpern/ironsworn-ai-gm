# Move-by-move review against the SRD

One move at a time: full SRD text read against the full encoding. The SRD
verifier only compares explicit numeric deltas, so this pass exists to catch
what it cannot see — choices, conditionals, ordering, preconditions, and
anything stated in prose.

| # | Move | Verdict | Finding |
|---|---|---|---|
| 1 | face_danger | OK | |
| 2 | secure_an_advantage | OK | corrected earlier this session |
| 3 | gather_information | **GAP** | conditional +1 (community / bonded person) not encoded — audit C4, marked minor and never implemented |
| 4 | heal | **BUG** | roll method `player_choice` lets the player take the *higher* of wits/iron; SRD says *lower* when self-healing. `lowest` already exists in the IR and was not used. Also "up to +2 health" encoded as flat +2, and "you may clear it" encoded unconditional |
| 5 | resupply | OK | weak-hit enumeration already recorded as an accepted divergence |
| 6 | make_camp | **GAP** | `choose(2)` does not enforce "may not select a single option more than once" — an interpreter gap affecting every multi-select. Recuperate/Partake omit companions, which *are* modelled. grant_option here is correct (genuinely deferred) |
| 7 | undertake_a_journey | **MAJOR** | No move anywhere creates a progress track — there is no `create_track` op. enter_the_fray, undertake_a_journey and swear_an_iron_vow all fail to create theirs, so reach_your_destination / end_the_fight / fulfill_your_vow can never fire. Tests passed only because they call add_track() by hand. Also missing the conditional +1 for setting off from a bonded community |
| 8 | reach_your_destination | **GAP** | miss branch encoded as no-op. SRD: "clear all but one filled progress, and raise the journey's rank by one". No IR op exists for partial progress reduction or rank mutation. Recurs in fulfill_your_vow |
| 9 | compel | **BUG** | "make that move now and add +1" encoded as deferred grant_option. Same error as #2; missed because I searched for the phrase "make another move now" rather than for the meaning. Target is named (gather_information) and the invocation is optional, so it needs a two-option choose. Also missing "+1 if you share a bond" on the heart approach |
| 10 | sojourn | **MAJOR** | the focus/second-roll mechanic is entirely absent (roll +heart again on a chosen action: +2 strong, +1 weak, lose the benefit on a miss). Expressible as a sub-move, just not encoded. Also: conditional +1 and "choose one more" if bonded; Recuperate omits companions; choose(2) uniqueness |
| 11 | draw_the_circle | gap | conditional +1 absent; `bared` flag set but never read (foe harm not computed from the sheet); choose(3) uniqueness |
| 12 | forge_a_bond | **BUG** | bonds mark a FLAT 1 tick (SRD:265, "not given a challenge rank") but mark_progress is rank-driven and the bonds track has no rank. Weak hit encoded as no-op. No reroll op exists for the Fulfill-Your-Vow reroll |
| 13 | test_your_bond | **GAP** | "clear the bond" unencoded on both weak hit and miss; no op exists to reduce a progress track by ticks (mark_progress clamps negatives to zero) |
| 14 | aid_your_ally | **REGRESSION** | my own fix this session added an immediate invoke to option 1, but the book gives that move to the ALLY. Option 0 correctly no-ops, option 1 now hands the actor a free +1 move |
| 15 | write_your_epilogue | OK | correct, but always rolls progress 0 because the bonds track is never created (#7) or marked (#12) |
| 16 | enter_the_fray | **MAJOR** | correct except it never creates the foe track (#7) — so every later Strike marks progress on nothing |
| 17 | strike | OK | |
| 18 | clash | OK | |
| 19 | turn_the_tide | **GAP** | "Once per fight" not enforced; the old engine tracked turn_the_tide_available and the IR dropped it |
| 20 | end_the_fight | gap | the "strong hit on a prior decisive move" trigger is unmodelled (audit C10); strong hit also sets initiative=False, which the book does not state |
| 21 | battle | OK | |
| 22 | endure_harm | **GAP** | damage past 0 does not convert to momentum ("suffer -momentum equal to any remaining -health"); health has no underflow hook, and the hook passes the requested delta rather than the unabsorbed remainder. Miss offers only "wounded", not "wounded or maimed" |
| 23 | face_death | **BUG** | the bargain branch applies `cursed` BEFORE the vow resolves and never encodes "if you fail the vow, you are dead" — a failed bargain leaves the character alive and cursed |
| 24 | companion_endure_harm | **GAP** | overflow to momentum absent (#21 family); "cannot assist until +1 health" and "gravely wounded / out of action" unencoded; the "miss with a 1 on the action die = companion dies, take 1 XP per marked ability" rule is inexpressible — the raw action die is not exposed to outcome rules |
| 25 | endure_stress | gap | same spirit-to-momentum overflow gap as #21; otherwise correct |
| 26 | face_desolation | **BUG** | same defect as #23 — `tormented` applied before the vow resolves, and "if you fail the vow you are lost" unencoded |
| 27 | out_of_supply | **CRASH** | guard references `unprepared_overflow`, which is defined nowhere — any invocation raises ExpressionError (verified). Also nothing ever invokes the move: supply has no on_underflow_move. "Cannot increase supply while unprepared" unencoded |
| 28 | face_a_setback | **GAP** | "undermine your progress" option is a silent no-op — negative mark_progress clamps to zero (#17 family) |
| 29 | swear_an_iron_vow | **MAJOR** | never creates the vow track (#7), so fulfill_your_vow can never fire. Missing "+1 if bonded" |
| 30 | reach_a_milestone | OK | |
| 31 | fulfill_your_vow | **MAJOR** | XP is never awarded — no effect op writes it, xp fields absent from eval_context, and this is Ironsworn's ONLY XP source, so advancement is entirely non-functional. "You recommit" branch empty (#8) |
| 32 | forsake_your_vow | **CRASH** | `rank_value` undefined; raises. Reachable from swear_an_iron_vow miss, fulfill_your_vow miss, and the endure_stress miss table |
| 33 | advance | **CRASH** | guards test `xp_available`, undefined. Moot regardless since no XP is ever earned |
| 34 | pay_the_price | OK | |
| 35 | ask_the_oracle | OK | "spark an idea" is purely narrative, not encoded — acceptable |
