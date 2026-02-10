# Phase 1 – What’s Going Wrong & What to Test

## What the logs show (current issues)

1. **Narrative-only inputs**  
   Inputs like "Hello", "What beasts?", "I freeze" are correctly classified as `narrative_only`, but the loop only prints a placeholder: *"Narrative response not implemented in Phase 1 Loop yet"*. So pure chat/roleplay has no real GM reply.

2. **Narration ignores scene continuity**  
   The opening scene can describe one situation (e.g. bandits at ruins), but after a move like *Gather Information* the narration often invents a different situation (e.g. beasts in a forest). Cause: `narrate_outcome` only gets the last few `log_history` lines (e.g. "Action: … -> Partial Success") and the dice result—it never sees the opening scene or a "current scene" state, so it hallucinates setting details.

3. **API failures crash or block**  
   Missing `OPENAI_API_KEY` (401) or rate limit (429) made the game crash when calling the model (e.g. at first `perceive_intent` or at `deliver_opening_scene`). There was no graceful fallback.

4. **Opening scene on failure**  
   If the opening-scene LLM call fails, the game should still start (e.g. show a short fallback message and continue to the prompt). The core interface allows `deliver_opening_scene` to return `None`; the loop should handle that and not print "None" or crash.

---

## What to test for

| Area | What to test |
|------|----------------|
| **No API key** | Run with no `.env` or empty `OPENAI_API_KEY`. Game should start, show a fallback opening line if the scene fails, and either skip LLM calls or fail gracefully on first move (not crash at import or first `input`). |
| **Opening scene** | With a valid key: opening scene appears before `[Kara] >`. With no key / failure: you see the fallback line and still get the prompt. |
| **Move classification** | "I try to sneak and overhear" → `gather_information`. "I try to escape" → `face_danger`. "Hello" / "What beasts?" / "I freeze" → `narrative_only` and the placeholder message (no crash). |
| **Proposal & roll** | After a move, proposal shows correct stat (e.g. +WITS for gather_information). After [Y], dice roll and outcome (Strong/Weak Hit, Miss, Match) and mechanics line are printed. |
| **Narrative-only** | Narrative-only branch does not crash; placeholder is shown. (Implementing a real GM reply is a separate feature.) |
| **Narration consistency** | Manual: run an opening scene, then one move, and check if the narration matches the scene (bandits vs beasts, etc.). Known limitation: without passing scene/summary into `narrate_outcome`, consistency will be weak. |
| **Rulebook** | With `ironsworn.json` present, rulebook tests pass. With missing file, move/oracle lookups return placeholders and indexes are empty (test_phase1_rulebook.py). |
| **Quit** | Typing `quit` or `exit` exits the loop cleanly. |

---

## Quick run (with API key)

```bash
# From project root, with .env containing OPENAI_API_KEY
python main_rich.py
```

Then try: an action phrase (e.g. "I sneak closer"), then a narrative line (e.g. "What do they look like?"), then `quit`.
