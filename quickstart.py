#!/usr/bin/env python3
"""
UO Agent — Interactive Quickstart
Guides new users through configuration and launches the agent.

Run:  python quickstart.py
"""

import json
import os
import subprocess
import sys
from pathlib import Path


def clear():
    os.system("cls" if os.name == "nt" else "clear")


def hr(char="═", n=60):
    print(char * n)


def ask(prompt: str, default: str = "", secret: bool = False) -> str:
    if default:
        display = f"{prompt} [{default}]: "
    else:
        display = f"{prompt}: "
    if secret:
        import getpass
        val = getpass.getpass(display)
    else:
        val = input(display).strip()
    return val if val else default


def ask_int(prompt: str, default: int, min_val: int = 0, max_val: int = 9999) -> int:
    while True:
        raw = ask(prompt, str(default))
        try:
            val = int(raw)
            if min_val <= val <= max_val:
                return val
            print(f"  Please enter a number between {min_val} and {max_val}")
        except ValueError:
            print("  Please enter a number")


def ask_bool(prompt: str, default: bool = True) -> bool:
    default_str = "Y/n" if default else "y/N"
    while True:
        raw = ask(f"{prompt} ({default_str})", "").lower()
        if not raw:
            return default
        if raw in ("y", "yes", "true", "1"):
            return True
        if raw in ("n", "no", "false", "0"):
            return False
        print("  Please enter y or n")


def check_python():
    if sys.version_info < (3, 11):
        print(f"❌  Python 3.11+ required (you have {sys.version})")
        sys.exit(1)
    print(f"✓  Python {sys.version.split()[0]}")


def check_aiohttp():
    try:
        import aiohttp
        print(f"✓  aiohttp {aiohttp.__version__}")
        return True
    except ImportError:
        print("⚠  aiohttp not installed")
        return False


def check_llm(api_base: str, model: str) -> bool:
    """Try to reach the LLM endpoint."""
    try:
        import urllib.request, urllib.error, json as j_
        url = api_base.rstrip("/") + "/models"
        req = urllib.request.Request(url, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = j_.loads(resp.read())
            models = [m.get("id","") for m in data.get("data", [])]
            if model in models:
                print(f"✓  LLM reachable, model '{model}' found")
            else:
                print(f"✓  LLM reachable (model '{model}' not listed but may still work)")
            return True
    except Exception as e:
        print(f"⚠  Cannot reach LLM at {api_base}: {e}")
        return False


def main():
    clear()
    hr()
    print("  ⚔  UO AGENT — Interactive Quickstart")
    hr()
    print("""
  This wizard will guide you through creating a config file
  and launching the UO Agent for the first time.

  Prerequisites:
    • A UO freeshard account (OSI-compatible, e.g. UO Forever,
      UO Second Age, POL-based server, or your own RunUO/ServUO)
    • A local LLM running via Ollama or LM Studio
      (recommended: ollama run mistral)

  Press Ctrl+C at any time to exit.
""")
    input("Press Enter to continue…")

    # ── Step 1: Dependencies ─────────────────────────────────────────
    clear()
    hr()
    print("  Step 1 of 5 — Checking Dependencies")
    hr()
    check_python()
    has_aiohttp = check_aiohttp()
    if not has_aiohttp:
        print()
        install = ask_bool("Install aiohttp now?", default=True)
        if install:
            subprocess.check_call([sys.executable, "-m", "pip", "install", "aiohttp"])
            print("✓  aiohttp installed")
        else:
            print("⚠  aiohttp required — install with: pip install aiohttp")
    print()
    input("Press Enter to continue…")

    # ── Step 2: LLM Setup ────────────────────────────────────────────
    clear()
    hr()
    print("  Step 2 of 5 — LLM Configuration")
    hr()
    print("""
  The agent needs a locally running LLM to make decisions.
  Supported setups:

    Ollama (recommended):
      1. Install from https://ollama.com
      2. Run: ollama run mistral

    LM Studio:
      1. Install from https://lmstudio.ai
      2. Load a model and start the local server

    llama.cpp server:
      Run with: ./llama-server --port 8080 -m model.gguf
""")
    api_base = ask("LLM API base URL", "http://localhost:11434/v1")
    model    = ask("Model name", "mistral")
    print()
    print("Checking LLM connection…")
    llm_ok = check_llm(api_base, model)
    if not llm_ok:
        print()
        cont = ask_bool("LLM unreachable. Continue anyway?", default=False)
        if not cont:
            print("Please start your LLM server and re-run quickstart.py")
            sys.exit(0)
    print()
    input("Press Enter to continue…")

    # ── Step 3: UO Server ────────────────────────────────────────────
    clear()
    hr()
    print("  Step 3 of 5 — UO Server Configuration")
    hr()
    print("""
  Enter your UO shard connection details.
  Popular freeshards:
    • UO Forever:     login.uoforever.com   port 2593
    • UO Second Age:  login.uosecondage.com port 2593
    • UO Renaissance: login.uorenaissance.com port 2593

  ⚠  DO NOT use this on live OSI shards — it violates their ToS.
""")
    host     = ask("Login server hostname", "login.uoforever.com")
    port     = ask_int("Login server port", 2593, 1, 65535)
    account  = ask("Account name")
    password = ask("Password", secret=True)
    char_slot = ask_int("Character slot (0=first)", 0, 0, 5)
    char_name = ask("Character name (for display only)", "")
    encrypt  = ask_bool("Enable login encryption?", default=False)
    print()
    input("Press Enter to continue…")

    # ── Step 4: Options ──────────────────────────────────────────────
    clear()
    hr()
    print("  Step 4 of 5 — Feature Configuration")
    hr()
    interval   = float(ask("AI decision interval (seconds)", "2.5"))
    dashboard  = ask_bool("Enable web dashboard (http://localhost:8765)?", True)
    api        = ask_bool("Enable REST API (http://localhost:8766/api/)?", True)
    reconnect  = ask_bool("Auto-reconnect on disconnect?", True)
    log_level  = ask("Log level", "INFO")
    log_file   = ask("Log file (leave blank for stdout only)", "")

    print()
    print("Optional: Skill training plan")
    do_train   = ask_bool("Set up a skill training plan?", False)
    train_plan = {}
    if do_train:
        print("Enter skill targets (blank skill name to finish):")
        while True:
            skill = ask("  Skill name", "")
            if not skill:
                break
            target = float(ask(f"  Target value for {skill}", "100.0"))
            train_plan[skill] = target

    print()
    input("Press Enter to continue…")

    # ── Step 5: Write config ─────────────────────────────────────────
    clear()
    hr()
    print("  Step 5 of 5 — Writing Configuration")
    hr()

    config = {
        "login_host":     host,
        "login_port":     port,
        "account":        account,
        "password":       password,
        "character_slot": char_slot,
        "character_name": char_name,
        "encryption":     encrypt,
        "agent_api_base": api_base,
        "agent_model":    model,
        "agent_max_tokens": 256,
        "agent_temperature": 0.2,
        "decision_interval": interval,
        "dashboard":      dashboard,
        "dashboard_host": "localhost",
        "dashboard_port": 8765,
        "api":            api,
        "api_host":       "localhost",
        "api_port":       8766,
        "console":        True,
        "auto_reconnect": reconnect,
        "reconnect_delay": 3.0,
        "reconnect_max_delay": 120.0,
        "max_reconnect_attempts": 0,
        "log_level":      log_level,
        "log_file":       log_file,
        "training_plan":  train_plan,
        "auto_train":     bool(train_plan),
        "loot_min_priority": 5,
        "loot_max_weight":   100,
        "plugin_dir":     "plugins",
        "macro_dir":      "macros",
        "mul_dir":        "",
        "memory_summarise_every": 20,
        "journal_max_entries": 500,
        "tactics_critical_hp": 20.0,
        "tactics_low_hp": 40.0,
        "tactics_flee_hp": 15.0,
        "tactics_auto_cure": True,
        "tactics_auto_war":  True,
        "tactics_auto_party": False,
    }

    config_path = "config.json"
    if Path(config_path).exists():
        overwrite = ask_bool(f"config.json already exists. Overwrite?", False)
        if not overwrite:
            config_path = ask("Save as", "config_new.json")

    with open(config_path, "w") as f:
        json.dump(config, f, indent=2)
    print(f"✓  Configuration saved to {config_path}")

    # ── Summary ──────────────────────────────────────────────────────
    print()
    hr()
    print("  Setup Complete!")
    hr()
    print(f"""
  Configuration:  {config_path}
  Server:         {host}:{port}
  Account:        {account}
  Character:      slot {char_slot}{f" ({char_name})" if char_name else ""}
  AI Model:       {model} @ {api_base}
  Decision rate:  {interval}s
  Dashboard:      {'http://localhost:8765' if dashboard else 'disabled'}
  REST API:       {'http://localhost:8766/api/' if api else 'disabled'}

  To launch:
    python main.py {config_path}

  To see all options:
    python main.py --help
    python main.py --docs
""")

    launch = ask_bool("Launch the agent now?", default=True)
    if launch:
        print()
        print("Starting UO Agent…")
        print("Press Ctrl+C to stop.\n")
        os.execv(sys.executable, [sys.executable, "main.py", config_path])


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\nSetup cancelled.")
