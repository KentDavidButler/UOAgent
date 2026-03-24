#!/usr/bin/env python3
"""
uo_agent — Ultima Online Headless AI Client
Usage:
    python main.py [config.json] [options]
    python main.py --help
    python main.py --docs
    python main.py --generate-config > my_config.json
"""

import asyncio
import json
import logging
import os
import sys
import argparse
from pathlib import Path


def setup_logging(level: str = "INFO", log_file: str = ""):
    handlers = [logging.StreamHandler(sys.stdout)]
    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
    )
    logging.getLogger("aiohttp").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)


def parse_args():
    p = argparse.ArgumentParser(
        description="UO Headless AI Agent Client",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py config.json
  python main.py config.json --model llama3 --interval 3.0
  python main.py config.json --log-level DEBUG --log-file uo.log
  python main.py --generate-config > config.json
  python main.py --docs
        """
    )
    p.add_argument("config", nargs="?", help="Path to JSON config file")
    p.add_argument("--host",     help="Login server host")
    p.add_argument("--port",     type=int, help="Login server port")
    p.add_argument("--account",  help="Account name")
    p.add_argument("--password", help="Account password")
    p.add_argument("--char",     help="Character name")
    p.add_argument("--slot",     type=int, help="Character slot (0-indexed)")
    p.add_argument("--api-base", help="LLM API base URL")
    p.add_argument("--model",    help="LLM model name")
    p.add_argument("--interval", type=float, help="Decision interval (seconds)")
    p.add_argument("--temperature", type=float, help="LLM temperature")
    p.add_argument("--no-dashboard", action="store_true")
    p.add_argument("--no-api",       action="store_true")
    p.add_argument("--no-console",   action="store_true")
    p.add_argument("--no-reconnect", action="store_true")
    p.add_argument("--mul-dir",      help="UO data directory")
    p.add_argument("--log-level", default=None, choices=["DEBUG","INFO","WARNING","ERROR"])
    p.add_argument("--log-file",  help="Log file path")
    p.add_argument("--generate-config", action="store_true")
    p.add_argument("--docs",     action="store_true")
    p.add_argument("--validate", action="store_true")
    return p.parse_args()


def build_config(args) -> dict:
    from utils.config import load_and_validate, defaults, ConfigError
    if args.config:
        try:
            config = load_and_validate(args.config)
        except ConfigError as e:
            print(f"Config error:\n{e}", file=sys.stderr)
            sys.exit(1)
        except FileNotFoundError as e:
            print(str(e), file=sys.stderr)
            sys.exit(1)
    else:
        config = defaults()

    if args.host:              config["login_host"]       = args.host
    if args.port:              config["login_port"]       = args.port
    if args.account:           config["account"]          = args.account
    if args.password:          config["password"]         = args.password
    if args.char:              config["character_name"]   = args.char
    if args.slot is not None:  config["character_slot"]   = args.slot
    if args.api_base:          config["agent_api_base"]   = args.api_base
    if args.model:             config["agent_model"]      = args.model
    if args.interval:          config["decision_interval"]= args.interval
    if args.temperature:       config["agent_temperature"]= args.temperature
    if args.log_level:         config["log_level"]        = args.log_level
    if args.log_file:          config["log_file"]         = args.log_file
    if args.mul_dir:           config["mul_dir"]          = args.mul_dir
    if args.no_dashboard:      config["dashboard"]        = False
    if args.no_api:            config["api"]              = False
    if args.no_console:        config["console"]          = False
    if args.no_reconnect:      config["auto_reconnect"]   = False
    return config


def make_client(config: dict):
    from client.client import UOClient
    return UOClient(config)


def print_banner(config: dict):
    log = logging.getLogger("uo.main")
    log.info("═" * 62)
    log.info("  ⚔  UO Headless AI Agent Client")
    log.info("═" * 62)
    log.info(f"  Server:    {config['login_host']}:{config['login_port']}")
    log.info(f"  Account:   {config['account']}")
    log.info(f"  Character: slot {config['character_slot']}"
             + (f" ({config['character_name']})" if config.get('character_name') else ""))
    log.info(f"  AI Model:  {config['agent_model']} @ {config['agent_api_base']}")
    log.info(f"  Interval:  {config['decision_interval']}s")
    log.info(f"  Dashboard: {'✓' if config.get('dashboard') else '✗'} "
             f"http://{config.get('dashboard_host','localhost')}:"
             f"{config.get('dashboard_port',8765)}")
    log.info(f"  REST API:  {'✓' if config.get('api') else '✗'} "
             f"http://{config.get('api_host','localhost')}:"
             f"{config.get('api_port',8766)}/api/")
    if config.get("mul_dir"):
        log.info(f"  Map data:  {config['mul_dir']}")
    if config.get("training_plan"):
        skills = ", ".join(f"{k}→{v}" for k, v in config["training_plan"].items())
        log.info(f"  Training:  {skills}")
    log.info("═" * 62)


def main():
    args = parse_args()

    if args.generate_config:
        from utils.config import generate_example_config
        print(generate_example_config())
        return

    if args.docs:
        from utils.config import print_docs
        print_docs()
        return

    config = build_config(args)

    if args.validate:
        print(f"Config OK — {len(config)} settings loaded.")
        return

    setup_logging(config.get("log_level", "INFO"), config.get("log_file", ""))
    print_banner(config)

    if config.get("auto_reconnect", True):
        from utils.session import SessionManager
        log = logging.getLogger("uo.main")
        max_attempts = config.get("max_reconnect_attempts", 0) or None
        manager = SessionManager(
            config=config,
            client_factory=make_client,
            max_retries=max_attempts,
            on_connect=lambda a: log.info(f"Reconnected (attempt #{a})"),
            on_disconnect=lambda: log.info("Disconnected"),
            on_give_up=lambda: log.error("Max reconnects reached"),
        )
        try:
            asyncio.run(manager.run())
        except KeyboardInterrupt:
            log.info("Interrupted — goodbye")
    else:
        client = make_client(config)
        try:
            asyncio.run(client.run())
        except KeyboardInterrupt:
            logging.getLogger("uo.main").info("Interrupted — goodbye")


if __name__ == "__main__":
    main()
