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
