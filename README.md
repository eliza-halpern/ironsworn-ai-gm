# Ironsworn AI Game Master

> A full-stack agentic AI system that runs the Ironsworn tabletop RPG — classifying player intent, orchestrating game mechanics through a LangGraph state machine, and generating immersive narrative in real time.

[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://python.org)
[![LangGraph](https://img.shields.io/badge/LangGraph-0.2+-1C3C3C?logo=langchain&logoColor=white)](https://github.com/langchain-ai/langgraph)
[![OpenAI](https://img.shields.io/badge/OpenAI-GPT--4o--mini-412991?logo=openai&logoColor=white)](https://openai.com)
[![Streamlit](https://img.shields.io/badge/Streamlit-1.30+-FF4B4B?logo=streamlit&logoColor=white)](https://streamlit.io)

**[Live Portfolio & Technical Docs](https://YOUR_GITHUB_USERNAME.github.io/ironsworn-ai-gm/)** · **[Try the Live App](https://YOUR_GITHUB_USERNAME-ironsworn-ai-gm.streamlit.app)**

---

## What It Does

This project implements a fully autonomous **AI Game Master** for [Ironsworn](https://www.ironswornrpg.com/), a dark-fantasy tabletop RPG. The AI interprets free-form natural language, maps it to 30+ formal game moves, resolves dice mechanics, manages resource chains, and narrates results — all without human intervention.

Unlike simple chatbot wrappers, this system separates **reasoning** from **execution**: an LLM classifies and proposes actions; a deterministic mechanics engine resolves them; and a LangGraph state machine orchestrates the entire pipeline with interrupts, checkpoints, and reactive branching.

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                     Streamlit Web UI                        │
│              "The Psyche"  ·  "The World"                   │
└──────────────────────┬──────────────────────────────────────┘
                       │
┌──────────────────────▼──────────────────────────────────────┐
│               LangGraph State Machine                       │
│  START → check_vitality → parse → [clarify | propose]       │
│       → execute → [narrate | gm_move | game_over] → END    │
└──┬──────────────┬──────────────┬──────────────┬─────────────┘
   │              │              │              │
┌──▼───┐    ┌────▼────┐   ┌────▼────┐   ┌────▼─────┐
│  GM  │    │Mechanics│   │  State  │   │ Rulebook │
│Agent │    │ Engine  │   │ Memory  │   │  (JSON)  │
└──────┘    └─────────┘   └─────────┘   └──────────┘
```

**Four interface-driven components:**

| Component | Role | File |
|-----------|------|------|
| **IGameMaster** | LLM agent — intent classification, proposal generation, narration | `phase1_agent.py` |
| **IMechanics** | Deterministic dice engine — exact probability over 600 outcomes | `phase1_mechanics.py` |
| **IGameState** | Character memory — stats, tracks, conditions, bonds | `phase1_models.py` |
| **IRulebook** | Datasworn JSON — move text, oracle tables, resolution rules | `phase1_rulebook.py` |

## Key Technical Features

- **Multi-stage agent pipeline** — perceive_intent (temp=0.0) → propose_action (temp=0.3) → execute_turn (deterministic) → narrate_outcome (temp=0.7)
- **Theory of Mind classification** — 5 cognitive theories disambiguate player intent across 30+ moves
- **LangGraph orchestration** — 8-node state machine with conditional routing, interrupts, and MemorySaver checkpointing
- **Human-in-the-loop** — graph pauses for player confirmation with exact odds before committing actions
- **Exact probability engine** — enumerates all 600 d6×d10×d10 combinations (no Monte Carlo approximation)
- **Reactive suffer chains** — automatic cascading: health loss → Endure Harm → Face Death
- **Anti-exploitation defenses** — vow caps, prep cooldowns, tactical cooldowns, escalating pushback
- **LLM trust boundary** — LLMs classify and narrate; they never roll dice or modify state directly

## Project Structure

```
├── main_web.py              # Streamlit web UI (1,441 lines)
├── phase1_graph.py          # LangGraph state machine (1,968 lines)
├── phase1_agent.py          # LLM Game Master agent (1,000 lines)
├── phase1_mechanics.py      # Deterministic dice engine (350 lines)
├── phase1_models.py         # Game state management (284 lines)
├── phase1_rulebook.py       # Datasworn JSON loader (252 lines)
├── core_architecture.py     # Interface definitions / ABCs (245 lines)
├── ironsworn_models.py      # Pydantic character models (145 lines)
├── phase1_logger.py         # JSONL interaction logger (80 lines)
├── ironsworn.json           # Datasworn ruleset data
├── requirements.txt         # Python dependencies
├── .streamlit/config.toml   # Streamlit theme config
└── docs/                    # Portfolio site (GitHub Pages)
```

## Run Locally

```bash
# Clone the repo
git clone https://github.com/YOUR_GITHUB_USERNAME/ironsworn-ai-gm.git
cd ironsworn-ai-gm

# Create a virtual environment
python -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Set up environment variables
cp .env.example .env
# Edit .env with your OpenAI and Langfuse API keys

# Run the app
streamlit run main_web.py
```

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Orchestration | LangGraph (state machine, checkpointing, interrupts) |
| AI / LLM | OpenAI GPT-4o-mini, Langfuse (observability) |
| Backend | Python, Pydantic (validation & serialization) |
| Frontend | Streamlit (reactive UI with session state) |
| Data | Datasworn JSON (Ironsworn ruleset), JSONL structured logging |

## License

This project is for portfolio and educational purposes.
