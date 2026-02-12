# Ironsworn AI Game Master

> A full-stack agentic AI system that runs the Ironsworn tabletop RPG — classifying player intent, orchestrating game mechanics through a LangGraph state machine, and generating immersive narrative in real time.

[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://python.org)
[![LangGraph](https://img.shields.io/badge/LangGraph-0.2+-1C3C3C?logo=langchain&logoColor=white)](https://github.com/langchain-ai/langgraph)
[![OpenAI](https://img.shields.io/badge/OpenAI-GPT--4o--mini-412991?logo=openai&logoColor=white)](https://openai.com)
[![Streamlit](https://img.shields.io/badge/Streamlit-1.30+-FF4B4B?logo=streamlit&logoColor=white)](https://streamlit.io)

**[Live Portfolio & Technical Docs](https://eliza-halpern.github.io/ironsworn-ai-gm/)** · **[Try the Live App](https://ironsworn-ai-gm.streamlit.app)**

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

| Component | Role | Module |
|-----------|------|--------|
| **IGameMaster** | LLM agent — intent classification, proposal generation, narration | [`agent/gm.py`](agent/gm.py) |
| **IMechanics** | Deterministic dice engine — exact probability over 600 outcomes | [`game/mechanics.py`](game/mechanics.py) |
| **IGameState** | Character memory — stats, tracks, conditions, bonds | [`game/state.py`](game/state.py) |
| **IRulebook** | Datasworn JSON — move text, oracle tables, resolution rules | [`game/rulebook.py`](game/rulebook.py) |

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
├── app.py                        # Streamlit web UI entry point
│
├── core/                         # Interfaces & shared data models
│   ├── architecture.py           #   Abstract base classes (IGameMaster, IMechanics, etc.)
│   └── models.py                 #   Pydantic character models (IronswornCharacter, Asset, etc.)
│
├── game/                         # Game engine
│   ├── state.py                  #   Game state management (IronswornGameState)
│   ├── mechanics.py              #   Deterministic dice engine (IronswornMechanics)
│   └── rulebook.py               #   Datasworn JSON loader (IronswornRulebook)
│
├── agent/                        # AI agent & orchestration
│   ├── gm.py                     #   LLM Game Master agent (IronswornGMAgent)
│   ├── graph.py                  #   LangGraph state machine (build_turn_graph)
│   └── logger.py                 #   JSONL interaction logger
│
├── tests/                        # Test suite
│   ├── test_core_architecture.py #   Core interface tests
│   ├── test_models.py            #   Game state tests
│   ├── test_mechanics.py         #   Dice engine tests
│   ├── test_rulebook.py          #   Rulebook loader tests
│   ├── test_logger.py            #   Logger tests
│   ├── test_all_moves.py         #   Comprehensive move tests
│   ├── test_new_features.py      #   Feature integration tests
│   └── test_wire_utilities.py    #   Utility feature tests
│
├── data/                         # Game data
│   └── ironsworn.json            #   Datasworn ruleset (moves, oracles, tables)
│
├── scripts/                      # Utility scripts
│   └── simulate_game.py          #   Headless stress-test harness
│
├── docs/                         # Portfolio site (GitHub Pages)
│   ├── index.html
│   ├── script.js
│   ├── style.css
│   └── TESTING.md
│
├── .streamlit/config.toml        # Streamlit theme config
├── requirements.txt              # Python dependencies
└── .env.example                  # Environment variable template
```

## Run Locally

```bash
# Clone the repo
git clone https://github.com/eliza-halpern/ironsworn-ai-gm.git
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
streamlit run app.py
```

### Running Tests

```bash
# Run all tests
python -m pytest tests/

# Run a specific test file
python -m pytest tests/test_mechanics.py -v
```

### Running the Stress-Test Simulator

```bash
python -m scripts.simulate_game
python -m scripts.simulate_game --turns 100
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
