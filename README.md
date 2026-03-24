# UO Agent — Ultima Online Headless AI Client

A fully autonomous, AI-driven headless client for **Ultima Online** written in Python. Connects to any UO shard using the classic UO protocol, maintains a complete model of game state, and delegates every decision to a locally-running LLM.

---

## Quick start

```bash
pip install aiohttp
cp config.example.json config.json
# edit config.json
python main.py config.json
```

Dashboard: **http://localhost:8765** · REST API: **http://localhost:8766/api/**

---

## Project layout

```
uo_agent/
├── main.py                    # Entry, CLI, config, session manager
├── client/
│   ├── client.py              # UOClient: game loop, all systems wired
│   ├── packets.py             # UO protocol constants + packet builders
│   ├── parser.py              # TCP bytes → GameState (30+ packet types)
│   ├── executor.py            # Agent commands → UO packets (40+ actions)
│   └── crypto.py              # LoginCrypt, NullCrypt, seed generation
├── game/
│   ├── state.py               # GameState, Mobile, Item, Corpse, Spellbook
│   ├── journal.py             # Ring-buffer event log
│   ├── party.py               # Party tracking and packet builders
│   ├── vendor.py              # Vendor buy/sell lists
│   ├── gumps.py               # Gump parser and response builder
│   ├── gump_ai.py             # Rule-based gump responder
│   ├── tactics.py             # Auto-heal, cure, flee, war-mode engine
│   ├── training.py            # Async skill training loop
│   ├── crafting.py            # Crafting queue, recipe DB, gump nav
│   ├── items.py               # Item value DB, loot scoring
│   ├── mapdata.py             # UO .mul reader (map, statics, tiledata)
│   ├── spells_extended.py     # 6 additional spell schools (137 total)
│   └── skills.py              # 58 UO skill names
├── agent/
│   ├── bridge.py              # LLM client, prompt builder, JSON parser
│   └── memory.py              # Goals, facts, episode summariser
├── utils/
│   ├── session.py             # Exponential-backoff reconnect manager
│   ├── config.py              # Schema validator, docs, CLI integration
│   ├── api.py                 # REST API (20 endpoints)
│   ├── dashboard.py           # SSE web dashboard
│   ├── console.py             # Interactive operator terminal
│   ├── pathfinder.py          # A* pathfinder + PathWalker
│   ├── macros.py              # Macro record / play / library
│   ├── plugins.py             # Plugin architecture (12 hooks)
│   ├── minimap.py             # ASCII + SVG minimap renderer
│   └── speech.py              # NPC/player speech pattern responder
├── plugins/
│   ├── examples.py            # KillCounter, AutoBandage, ReagentMonitor
│   ├── combat_stats.py        # DPS, K/D, loot/hr tracking
│   └── auto_restock.py        # Vendor reagent auto-buy
└── tests/
    └── test_all.py            # 370+ tests, 22 suites, stdlib only
```

---

## LLM setup

| Server | URL | Command |
|--------|-----|---------|
| Ollama | `http://localhost:11434/v1` | `ollama run mistral` |
| LM Studio | `http://localhost:1234/v1` | GUI |
| llama.cpp | `http://localhost:8080/v1` | `./server -m model.gguf` |

Recommended: `mistral` (fast + reliable JSON), `llama3` (stronger reasoning).

---

## All available agent actions

```json
{"action": "move",           "direction": "north|ne|east|se|south|sw|west|nw"}
{"action": "navigate",       "x": 1234, "y": 5678}
{"action": "war_mode",       "enabled": true}
{"action": "attack",         "target_serial": "0x..."}
{"action": "attack_nearest"}
{"action": "cast_spell",     "spell": "greater heal", "target_serial": "0x..."}
{"action": "equip",          "item_serial": "0x..."}
{"action": "unequip",        "layer": "right hand"}
{"action": "loot_nearest"}
{"action": "open_corpse",    "corpse_serial": "0x..."}
{"action": "vendor_buy",     "items": [{"name": "Black Pearl", "qty": 100}]}
{"action": "vendor_sell",    "item": "Katana"}
{"action": "gump_response",  "serial": "0x...", "gump_id": "0x...", "button_id": 1}
{"action": "accept_party_invite"}
{"action": "party_say",      "text": "Follow me!"}
{"action": "say",            "text": "Hail!"}
{"action": "use_skill",      "skill": "Meditation"}
{"action": "use_item",       "item_serial": "0x..."}
{"action": "wait",           "seconds": 2.0}
```

Memory updates (embedded in LLM response):
```
// set_fact healer_location (1000, 1200) Britain
// add_goal Kill 10 orcs priority=2
// complete_goal Buy reagents
```

---

## REST API

```
GET  /api/health|state|player|mobiles|backpack|equipment
GET  /api/skills|spellbook|journal|party|goals|facts
GET  /api/macros|training|plugins

POST /api/cmd               {"action":"..."}
POST /api/say               {"text":"..."}
POST /api/goal/add          {"text":"...","priority":1}
POST /api/fact/set          {"key":"...","value":"..."}
POST /api/macro/play        {"name":"..."}
POST /api/training/start    {"plan":{"Magery":80}}
POST /api/agent/pause|resume
```

---

## Plugin hooks

```python
from utils.plugins import BasePlugin

class MyPlugin(BasePlugin):
    name = "My Plugin"
    version = "1.0"

    def on_load(self): ...
    def on_pre_action(self, state) -> Optional[dict]: ...  # override AI
    def on_game_state(self, state): ...
    def on_death(self, serial, name): ...
    def on_skill_gain(self, skill, old, new): ...
    def on_item_looted(self, item, corpse_name): ...
    def on_combat_start(self, serial, name): ...
    def on_speech(self, speaker, text, serial): ...
    def on_vendor_open(self, serial, name): ...
```

---

## Running tests

```bash
python tests/test_all.py
```

---

## Notes

- **Freeshards only** — do not use on live OSI servers
- **No encryption by default** — set `"encryption": true` if your shard requires it  
- **Decision interval** — 2–3s is safe; faster may trigger anti-macro detection
- **Protocol** — tested against pre-AOS/T2A packet layout (most common on freeshards)
