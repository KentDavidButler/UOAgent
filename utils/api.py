"""
REST API Server
External HTTP interface for the UO agent. Runs alongside the dashboard
on a separate port (default 8766).

Endpoints:
  GET  /api/state          Full game state JSON
  GET  /api/player         Player stats only
  GET  /api/mobiles        Nearby mobiles
  GET  /api/backpack        Backpack contents
  GET  /api/equipment       Equipped items
  GET  /api/skills          Skills list
  GET  /api/spellbook       Known spells
  GET  /api/journal         Recent journal entries
  GET  /api/party           Party state
  GET  /api/goals           Current agent goals
  GET  /api/facts           Session facts
  GET  /api/macros          Available macros
  GET  /api/training        Training goal progress
  GET  /api/plugins         Loaded plugins
  GET  /api/health          Liveness check

  POST /api/cmd             Execute a command  {"action": "..."}
  POST /api/say             Say text           {"text": "..."}
  POST /api/goal/add        Add a goal         {"text": "...", "priority": 1}
  POST /api/goal/complete   Complete a goal    {"text": "..."}
  POST /api/fact/set        Set a session fact {"key": "...", "value": "..."}
  POST /api/macro/play      Play a macro       {"name": "..."}
  POST /api/macro/stop      Stop playing macro
  POST /api/training/start  Start training     {"plan": {"Magery": 80.0}}
  POST /api/training/stop   Stop training
  POST /api/agent/pause     Pause AI decisions
  POST /api/agent/resume    Resume AI decisions

All responses are JSON. Errors return {"error": "..."} with 4xx/5xx status.
"""

import asyncio
import json
import logging
import time
from typing import Any, Callable, Dict, Optional, TYPE_CHECKING

try:
    from aiohttp import web
    AIOHTTP_AVAILABLE = True
except ImportError:
    AIOHTTP_AVAILABLE = False

if TYPE_CHECKING:
    from game.state import GameState
    from client.executor import CommandExecutor

logger = logging.getLogger("uo.api")


def _json_response(data: Any, status: int = 200) -> "web.Response":
    return web.Response(
        text=json.dumps(data, default=str),
        content_type="application/json",
        status=status,
    )


def _error(msg: str, status: int = 400) -> "web.Response":
    return _json_response({"error": msg}, status)


class RestAPI:
    """
    Lightweight REST API for external monitoring and control.
    Designed to work alongside the Dashboard (different port).
    """

    def __init__(self,
                 state_getter:    Callable,
                 executor_getter: Callable,
                 console_getter:  Callable,
                 memory_getter:   Callable,
                 macro_lib_getter: Callable,
                 macro_player_getter: Callable,
                 trainer_getter:  Callable,
                 plugin_manager_getter: Callable,
                 host: str = "localhost",
                 port: int = 8766):
        self._get_state    = state_getter
        self._get_executor = executor_getter
        self._get_console  = console_getter
        self._get_memory   = memory_getter
        self._get_macro_lib = macro_lib_getter
        self._get_macro_player = macro_player_getter
        self._get_trainer  = trainer_getter
        self._get_plugins  = plugin_manager_getter
        self.host = host
        self.port = port
        self._app    = None
        self._runner = None
        self._start_time = time.time()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self):
        if not AIOHTTP_AVAILABLE:
            logger.warning("aiohttp not available — REST API disabled")
            return
        self._app = web.Application()
        self._register_routes()
        self._runner = web.AppRunner(self._app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        logger.info(f"REST API running at http://{self.host}:{self.port}/api/")

    async def stop(self):
        if self._runner:
            await self._runner.cleanup()

    def _register_routes(self):
        r = self._app.router
        # GET endpoints
        r.add_get("/api/health",    self._health)
        r.add_get("/api/state",     self._get_state_ep)
        r.add_get("/api/player",    self._get_player)
        r.add_get("/api/mobiles",   self._get_mobiles)
        r.add_get("/api/backpack",  self._get_backpack)
        r.add_get("/api/equipment", self._get_equipment)
        r.add_get("/api/skills",    self._get_skills)
        r.add_get("/api/spellbook", self._get_spellbook)
        r.add_get("/api/journal",   self._get_journal)
        r.add_get("/api/party",     self._get_party)
        r.add_get("/api/goals",     self._get_goals)
        r.add_get("/api/facts",     self._get_facts)
        r.add_get("/api/macros",    self._get_macros)
        r.add_get("/api/training",  self._get_training)
        r.add_get("/api/plugins",   self._get_plugins_ep)
        r.add_get("/api/map",       self._get_map_info)

        # POST endpoints
        r.add_post("/api/cmd",             self._post_cmd)
        r.add_post("/api/say",             self._post_say)
        r.add_post("/api/goal/add",        self._post_goal_add)
        r.add_post("/api/goal/complete",   self._post_goal_complete)
        r.add_post("/api/fact/set",        self._post_fact_set)
        r.add_post("/api/macro/play",      self._post_macro_play)
        r.add_post("/api/macro/stop",      self._post_macro_stop)
        r.add_post("/api/training/start",  self._post_training_start)
        r.add_post("/api/training/stop",   self._post_training_stop)
        r.add_post("/api/agent/pause",     self._post_agent_pause)
        r.add_post("/api/agent/resume",    self._post_agent_resume)

    # ------------------------------------------------------------------
    # GET handlers
    # ------------------------------------------------------------------

    async def _health(self, _):
        state = self._get_state()
        return _json_response({
            "status":    "ok",
            "uptime_s":  round(time.time() - self._start_time),
            "connected": state.connected if state else False,
            "logged_in": state.logged_in if state else False,
            "player":    state.player.name if state else None,
        })

    async def _get_state_ep(self, _):
        state = self._get_state()
        if not state:
            return _error("State not available", 503)
        return _json_response(state.to_context_dict())

    async def _get_player(self, _):
        state = self._get_state()
        if not state:
            return _error("Not connected", 503)
        return _json_response(state.player.to_dict())

    async def _get_mobiles(self, request):
        state = self._get_state()
        if not state:
            return _error("Not connected", 503)
        radius = int(request.rel_url.query.get("radius", 20))
        return _json_response([m.to_dict() for m in state.get_nearby_mobiles(radius)])

    async def _get_backpack(self, _):
        state = self._get_state()
        if not state:
            return _error("Not connected", 503)
        return _json_response([i.to_dict() for i in state.backpack_items()])

    async def _get_equipment(self, _):
        state = self._get_state()
        if not state:
            return _error("Not connected", 503)
        return _json_response([i.to_dict() for i in state.equipped_items()])

    async def _get_skills(self, _):
        state = self._get_state()
        if not state:
            return _error("Not connected", 503)
        return _json_response(state.skill_summary())

    async def _get_spellbook(self, _):
        state = self._get_state()
        if not state:
            return _error("Not connected", 503)
        sb = state.spellbook
        return _json_response(sb.to_dict() if sb else {"spells": []})

    async def _get_journal(self, request):
        state = self._get_state()
        if not state or not state.journal:
            return _json_response([])
        secs  = float(request.rel_url.query.get("seconds", 60))
        limit = int(request.rel_url.query.get("limit", 100))
        return _json_response(state.journal.for_agent_context(secs, limit))

    async def _get_party(self, _):
        state = self._get_state()
        if not state or not state.party:
            return _json_response({"has_party": False})
        return _json_response(state.party.to_dict())

    async def _get_goals(self, _):
        mem = self._get_memory()
        if not mem:
            return _json_response([])
        return _json_response(mem.goals.to_list())

    async def _get_facts(self, _):
        mem = self._get_memory()
        if not mem:
            return _json_response({})
        return _json_response(mem.facts.to_dict())

    async def _get_macros(self, _):
        lib = self._get_macro_lib()
        if not lib:
            return _json_response([])
        player = self._get_macro_player()
        return _json_response({
            "available": lib.list(),
            "playing":   player.status() if player else {},
        })

    async def _get_training(self, _):
        trainer = self._get_trainer()
        if not trainer:
            return _json_response({"goals": [], "running": False})
        return _json_response({
            "goals":   trainer.status(),
            "running": trainer._running,
            "paused":  trainer._paused,
        })

    async def _get_plugins_ep(self, _):
        pm = self._get_plugins()
        if not pm:
            return _json_response([])
        return _json_response(pm.list_plugins())

    async def _get_map_info(self, _):
        state = self._get_state()
        if not state:
            return _error("Not connected", 503)
        p = state.player
        return _json_response({
            "x": p.x, "y": p.y, "z": p.z, "map": p.map_id,
            "nearby_corpses": len(state.get_nearby_corpses()),
            "nearby_mobiles": len(state.get_nearby_mobiles()),
        })

    # ------------------------------------------------------------------
    # POST handlers
    # ------------------------------------------------------------------

    async def _post_cmd(self, request):
        executor = self._get_executor()
        if not executor:
            return _error("Executor not ready", 503)
        try:
            cmd = await request.json()
            result = await executor.execute(cmd)
            return _json_response({
                "success": result.success,
                "message": result.message,
            })
        except json.JSONDecodeError:
            return _error("Invalid JSON")
        except Exception as e:
            return _error(str(e), 500)

    async def _post_say(self, request):
        executor = self._get_executor()
        if not executor:
            return _error("Executor not ready", 503)
        try:
            body = await request.json()
            text = body.get("text", "")
            if not text:
                return _error("text is required")
            result = await executor.say(text)
            return _json_response({"success": result.success})
        except Exception as e:
            return _error(str(e), 500)

    async def _post_goal_add(self, request):
        mem = self._get_memory()
        if not mem:
            return _error("Memory system not available", 503)
        try:
            body = await request.json()
            text = body.get("text", "")
            if not text:
                return _error("text is required")
            priority = int(body.get("priority", 1))
            deadline = body.get("deadline_seconds")
            goal = mem.goals.add(text, priority=priority,
                                  deadline_seconds=float(deadline) if deadline else None)
            return _json_response(goal.to_dict())
        except Exception as e:
            return _error(str(e), 500)

    async def _post_goal_complete(self, request):
        mem = self._get_memory()
        if not mem:
            return _error("Memory system not available", 503)
        try:
            body = await request.json()
            mem.goals.complete(body.get("text", ""))
            return _json_response({"success": True})
        except Exception as e:
            return _error(str(e), 500)

    async def _post_fact_set(self, request):
        mem = self._get_memory()
        if not mem:
            return _error("Memory system not available", 503)
        try:
            body = await request.json()
            key   = body.get("key", "")
            value = body.get("value", "")
            if not key:
                return _error("key is required")
            mem.facts.set(key, value)
            return _json_response({"success": True, "key": key, "value": value})
        except Exception as e:
            return _error(str(e), 500)

    async def _post_macro_play(self, request):
        lib    = self._get_macro_lib()
        player = self._get_macro_player()
        if not lib or not player:
            return _error("Macro system not available", 503)
        try:
            body = await request.json()
            name = body.get("name", "")
            macro = lib.get(name)
            if not macro:
                return _error(f"Macro not found: {name!r}", 404)
            success = await player.play(macro)
            return _json_response({"success": success, "macro": name})
        except Exception as e:
            return _error(str(e), 500)

    async def _post_macro_stop(self, _):
        player = self._get_macro_player()
        if player:
            player.stop()
        return _json_response({"success": True})

    async def _post_training_start(self, request):
        trainer = self._get_trainer()
        if not trainer:
            return _error("Trainer not available", 503)
        try:
            body = await request.json()
            plan = body.get("plan", {})
            if not plan:
                return _error("plan is required (e.g. {\"Magery\": 80.0})")
            trainer._goals.clear()
            trainer.add_goals({k: float(v) for k, v in plan.items()})
            await trainer.start()
            return _json_response({"success": True, "goals": trainer.status()})
        except Exception as e:
            return _error(str(e), 500)

    async def _post_training_stop(self, _):
        trainer = self._get_trainer()
        if trainer:
            trainer.stop()
        return _json_response({"success": True})

    async def _post_agent_pause(self, _):
        console = self._get_console()
        if console:
            console.paused = True
        return _json_response({"success": True, "paused": True})

    async def _post_agent_resume(self, _):
        console = self._get_console()
        if console:
            console.paused = False
        return _json_response({"success": True, "paused": False})
