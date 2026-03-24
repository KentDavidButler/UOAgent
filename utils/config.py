"""
Configuration Schema & Validator
Validates the config.json file against a schema, fills in defaults,
and provides documentation of every setting.

Usage:
    from utils.config import load_and_validate, print_docs
    config = load_and_validate("config.json")  # raises ConfigError on bad input
    print_docs()                               # print all settings
"""

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

logger = logging.getLogger("uo.config")


class ConfigError(Exception):
    """Raised when configuration validation fails."""


# ---------------------------------------------------------------------------
# Field descriptor
# ---------------------------------------------------------------------------

@dataclass
class ConfigField:
    key:          str
    type_:        type
    default:      Any
    description:  str
    required:     bool  = False
    min_val:      Optional[float] = None
    max_val:      Optional[float] = None
    choices:      Optional[List] = None
    example:      Any   = None

    def validate(self, value: Any) -> Any:
        """Validate and coerce a value. Returns coerced value or raises ConfigError."""
        if value is None:
            if self.required:
                raise ConfigError(f"Required field missing: {self.key!r}")
            return self.default

        # Type coercion
        try:
            if self.type_ == bool:
                if isinstance(value, str):
                    value = value.lower() in ("true", "1", "yes")
                else:
                    value = bool(value)
            elif self.type_ == int:
                value = int(value)
            elif self.type_ == float:
                value = float(value)
            elif self.type_ == str:
                value = str(value)
            elif self.type_ == list:
                if not isinstance(value, list):
                    raise ConfigError(f"{self.key}: expected list, got {type(value).__name__}")
            elif self.type_ == dict:
                if not isinstance(value, dict):
                    raise ConfigError(f"{self.key}: expected dict, got {type(value).__name__}")
        except (ValueError, TypeError) as e:
            raise ConfigError(f"{self.key}: cannot convert {value!r} to "
                              f"{self.type_.__name__}: {e}")

        # Range check
        if self.min_val is not None and value < self.min_val:
            raise ConfigError(f"{self.key}: {value} < minimum {self.min_val}")
        if self.max_val is not None and value > self.max_val:
            raise ConfigError(f"{self.key}: {value} > maximum {self.max_val}")

        # Choices check
        if self.choices is not None and value not in self.choices:
            raise ConfigError(f"{self.key}: {value!r} not in {self.choices}")

        return value


# ---------------------------------------------------------------------------
# Full schema
# ---------------------------------------------------------------------------

SCHEMA: List[ConfigField] = [
    # ── Connection ────────────────────────────────────────────────────
    ConfigField("login_host",    str,   "localhost",
                "Login server hostname or IP address",
                required=True,
                example="play.uosecondage.com"),
    ConfigField("login_port",    int,   2593,
                "Login server TCP port",
                min_val=1, max_val=65535),
    ConfigField("account",       str,   "",
                "UO account name",
                required=True,
                example="YourAccount"),
    ConfigField("password",      str,   "",
                "UO account password",
                required=True,
                example="s3cur3p4ss"),
    ConfigField("character_slot",int,   0,
                "Character slot to select (0-indexed)",
                min_val=0, max_val=5),
    ConfigField("character_name",str,   "",
                "Character name (for display; slot is used for selection)"),
    ConfigField("encryption",    bool,  False,
                "Enable login-server XOR encryption (required by some shards)"),
    ConfigField("server_slot",   int,   0,
                "Server index to select from the server list",
                min_val=0, max_val=99),

    # ── AI Agent ──────────────────────────────────────────────────────
    ConfigField("agent_api_base", str,  "http://localhost:11434/v1",
                "Base URL of the OpenAI-compatible LLM API",
                example="http://localhost:1234/v1"),
    ConfigField("agent_model",   str,   "mistral",
                "LLM model name",
                example="llama3"),
    ConfigField("agent_max_tokens", int, 256,
                "Maximum tokens in each LLM response",
                min_val=64, max_val=4096),
    ConfigField("agent_temperature", float, 0.2,
                "LLM sampling temperature (0=deterministic, 1=creative)",
                min_val=0.0, max_val=2.0),
    ConfigField("decision_interval", float, 2.5,
                "Seconds between AI agent decisions",
                min_val=0.5, max_val=60.0),

    # ── Memory ────────────────────────────────────────────────────────
    ConfigField("memory_summarise_every", int, 20,
                "Summarise episode history every N ticks (0=disabled)",
                min_val=0, max_val=500),
    ConfigField("journal_max_entries",    int, 500,
                "Maximum journal entries to keep in memory",
                min_val=50, max_val=5000),

    # ── Tactics ───────────────────────────────────────────────────────
    ConfigField("tactics_critical_hp",  float, 20.0,
                "HP% at which tactics engine forces a heal",
                min_val=5.0, max_val=50.0),
    ConfigField("tactics_low_hp",       float, 40.0,
                "HP% at which agent prefers healing over attacking",
                min_val=10.0, max_val=80.0),
    ConfigField("tactics_flee_hp",      float, 15.0,
                "HP% at which the agent attempts to flee when outnumbered",
                min_val=1.0, max_val=30.0),
    ConfigField("tactics_auto_cure",    bool,  True,
                "Automatically cast Cure when poisoned"),
    ConfigField("tactics_auto_war",     bool,  True,
                "Automatically enable war mode when attacked"),
    ConfigField("tactics_auto_party",   bool,  False,
                "Automatically accept party invites"),

    # ── Training ──────────────────────────────────────────────────────
    ConfigField("training_plan",  dict,  {},
                "Skill training targets e.g. {\"Magery\": 80.0}",
                example={"Magery": 80.0, "Hiding": 100.0}),
    ConfigField("auto_train",     bool,  False,
                "Start skill training loop automatically on login"),

    # ── Map / Pathfinding ─────────────────────────────────────────────
    ConfigField("mul_dir",        str,   "",
                "Path to UO data directory containing map*.mul files "
                "(enables true passability pathfinding; leave blank for reactive mode)",
                example="/opt/uo/data"),

    # ── Dashboard & API ───────────────────────────────────────────────
    ConfigField("dashboard",      bool,  True,
                "Enable web dashboard"),
    ConfigField("dashboard_host", str,   "localhost",
                "Dashboard bind host"),
    ConfigField("dashboard_port", int,   8765,
                "Dashboard HTTP port",
                min_val=1024, max_val=65535),
    ConfigField("api",            bool,  True,
                "Enable REST API"),
    ConfigField("api_host",       str,   "localhost",
                "REST API bind host"),
    ConfigField("api_port",       int,   8766,
                "REST API HTTP port",
                min_val=1024, max_val=65535),

    # ── Console ───────────────────────────────────────────────────────
    ConfigField("console",        bool,  True,
                "Enable interactive operator console (stdin)"),

    # ── Reconnection ──────────────────────────────────────────────────
    ConfigField("auto_reconnect",       bool,  True,
                "Automatically reconnect on disconnect"),
    ConfigField("reconnect_delay",      float, 3.0,
                "Initial reconnect delay in seconds",
                min_val=1.0, max_val=60.0),
    ConfigField("reconnect_max_delay",  float, 120.0,
                "Maximum reconnect delay (exponential backoff cap)",
                min_val=10.0, max_val=3600.0),
    ConfigField("max_reconnect_attempts", int, 0,
                "Maximum reconnect attempts (0 = infinite)",
                min_val=0, max_val=9999),

    # ── Plugins & Macros ──────────────────────────────────────────────
    ConfigField("plugin_dir",     str,   "plugins",
                "Directory containing plugin .py files"),
    ConfigField("macro_dir",      str,   "macros",
                "Directory for saved macro JSON files"),

    # ── Loot ──────────────────────────────────────────────────────────
    ConfigField("loot_min_priority", int, 5,
                "Minimum item priority score to loot (0-10)",
                min_val=0, max_val=10),
    ConfigField("loot_max_weight",   int, 100,
                "Maximum total weight of items to loot per corpse",
                min_val=1, max_val=9999),
    ConfigField("item_prices_file",  str, "",
                "Path to custom item prices JSON (overrides built-in values)"),

    # ── Restock ───────────────────────────────────────────────────────
    ConfigField("restock",        dict,  {},
                "Auto-restock configuration (see docs)",
                example={"enabled": False, "min_reagents": 50}),

    # ── Logging ───────────────────────────────────────────────────────
    ConfigField("log_level",      str,   "INFO",
                "Logging level",
                choices=["DEBUG", "INFO", "WARNING", "ERROR"]),
    ConfigField("log_file",       str,   "",
                "Log file path (empty = stdout only)"),
]

# Build a quick lookup dict
SCHEMA_MAP: Dict[str, ConfigField] = {f.key: f for f in SCHEMA}


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------

def validate(raw: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate a raw config dict against the schema.
    Returns a complete config dict with all defaults filled in.
    Raises ConfigError on validation failure.
    """
    result = {}
    errors = []

    for field in SCHEMA:
        raw_val = raw.get(field.key)
        try:
            result[field.key] = field.validate(raw_val)
        except ConfigError as e:
            errors.append(str(e))

    # Pass through unknown keys (custom plugin settings, etc.)
    for key, val in raw.items():
        if key not in SCHEMA_MAP and not key.startswith("_"):
            result[key] = val

    if errors:
        msg = "\n  ".join(errors)
        raise ConfigError(f"Configuration errors:\n  {msg}")

    return result


def load_and_validate(path: str) -> Dict[str, Any]:
    """
    Load a JSON config file and validate it.
    Raises ConfigError on validation failure, FileNotFoundError if missing.
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    with open(p) as f:
        try:
            raw = json.load(f)
        except json.JSONDecodeError as e:
            raise ConfigError(f"Invalid JSON in {path}: {e}")
    return validate(raw)


def defaults() -> Dict[str, Any]:
    """Return a dict of all default values."""
    return {f.key: f.default for f in SCHEMA}


def generate_example_config() -> str:
    """Generate a fully-commented example config.json."""
    lines = ["{"]
    fields = list(SCHEMA)
    for i, f in enumerate(fields):
        if f.key.startswith("_"):
            continue
        comma = "," if i < len(fields) - 1 else ""

        # Value to show
        val = f.example if f.example is not None else f.default
        json_val = json.dumps(val)

        # Description comment
        lines.append(f"")
        lines.append(f"  // {f.description}")
        if f.required:
            lines.append(f"  // *** REQUIRED ***")
        if f.choices:
            lines.append(f"  // Options: {f.choices}")
        if f.min_val is not None or f.max_val is not None:
            range_str = f"[{f.min_val or ''}..{f.max_val or ''}]"
            lines.append(f"  // Range: {range_str}")
        lines.append(f'  "{f.key}": {json_val}{comma}')

    lines.append("}")
    return "\n".join(lines)


def print_docs():
    """Print human-readable documentation of all config options."""
    print("\n" + "═"*70)
    print("  UO Agent — Configuration Reference")
    print("═"*70)

    current_section = ""
    section_map = {
        "login_host": "Connection",
        "agent_api_base": "AI Agent",
        "memory_summarise_every": "Memory",
        "tactics_critical_hp": "Tactics",
        "training_plan": "Skill Training",
        "mul_dir": "Map / Pathfinding",
        "dashboard": "Dashboard & API",
        "console": "Console",
        "auto_reconnect": "Reconnection",
        "plugin_dir": "Plugins & Macros",
        "loot_min_priority": "Loot Settings",
        "restock": "Auto-Restock",
        "log_level": "Logging",
    }

    for f in SCHEMA:
        section = section_map.get(f.key, current_section)
        if section != current_section:
            current_section = section
            print(f"\n  ── {section} " + "─"*(60-len(section)))

        req_tag = " [REQUIRED]" if f.required else ""
        default_str = f" (default: {json.dumps(f.default)})" if not f.required else ""
        print(f"\n  {f.key}{req_tag}")
        print(f"    {f.description}{default_str}")
        if f.choices:
            print(f"    Options: {', '.join(str(c) for c in f.choices)}")
        if f.min_val is not None or f.max_val is not None:
            print(f"    Range: [{f.min_val or '∞'} .. {f.max_val or '∞'}]")
        if f.example is not None and f.example != f.default:
            print(f"    Example: {json.dumps(f.example)}")

    print("\n" + "═"*70 + "\n")
