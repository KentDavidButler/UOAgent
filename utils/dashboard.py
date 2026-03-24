"""
Web Dashboard
Lightweight aiohttp web server that serves a real-time monitoring dashboard.
Opens on http://localhost:8765 by default.

Features:
  - Live player stats (HP/Mana/Stamina bars)
  - Mini-map of nearby mobiles with colour-coded notoriety
  - Equipment and backpack viewer
  - Agent decision log with action/result stream
  - Chat/speech log
  - Manual command injection via the UI
  - Server-Sent Events (SSE) for live updates — no websocket dependency
"""

import asyncio
import json
import logging
import time
from typing import List, AsyncGenerator, TYPE_CHECKING

try:
    from aiohttp import web
    AIOHTTP_AVAILABLE = True
except ImportError:
    AIOHTTP_AVAILABLE = False

if TYPE_CHECKING:
    from game.state import GameState
    from client.executor import CommandExecutor

logger = logging.getLogger("uo.dashboard")


# ---------------------------------------------------------------------------
# HTML — single-file dashboard (no external dependencies)
# ---------------------------------------------------------------------------

DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>UO Agent Dashboard</title>
<style>
  :root {
    --bg: #0a0c0f;
    --panel: #111418;
    --border: #1e2530;
    --accent: #c8a84b;
    --green: #4caf50;
    --red: #f44336;
    --blue: #2196f3;
    --orange: #ff9800;
    --purple: #9c27b0;
    --text: #cdd6e0;
    --muted: #5a6a7a;
    --hp-color: #e53935;
    --mana-color: #1565c0;
    --stam-color: #2e7d32;
    font-family: 'Courier New', monospace;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: var(--bg); color: var(--text); min-height: 100vh; }

  header {
    display: flex; align-items: center; gap: 1rem;
    padding: 0.6rem 1.2rem;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
  }
  header h1 { font-size: 1rem; letter-spacing: 3px; color: var(--accent); }
  .status-dot { width: 8px; height: 8px; border-radius: 50%;
    background: var(--green); animation: pulse 2s infinite; }
  .status-dot.dead { background: var(--red); }
  @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.4} }

  .grid {
    display: grid;
    grid-template-columns: 280px 1fr 300px;
    grid-template-rows: auto 1fr;
    gap: 1px;
    height: calc(100vh - 42px);
    background: var(--border);
  }
  .panel {
    background: var(--panel);
    overflow: hidden;
    display: flex;
    flex-direction: column;
  }
  .panel-title {
    padding: 0.4rem 0.8rem;
    font-size: 0.65rem;
    letter-spacing: 2px;
    color: var(--accent);
    border-bottom: 1px solid var(--border);
    text-transform: uppercase;
  }
  .panel-body { padding: 0.6rem; overflow-y: auto; flex: 1; }

  /* Stats */
  .stat-row { margin-bottom: 0.8rem; }
  .stat-label { font-size: 0.65rem; color: var(--muted); letter-spacing: 1px; }
  .stat-val { font-size: 1.1rem; font-weight: bold; }
  .bar-wrap { background: #1a1f28; border-radius: 2px; height: 8px; margin-top: 3px; }
  .bar { height: 8px; border-radius: 2px; transition: width 0.4s; }
  .bar.hp   { background: var(--hp-color); }
  .bar.mana { background: var(--mana-color); }
  .bar.stam { background: var(--stam-color); }

  .badge {
    display: inline-block; padding: 1px 6px; border-radius: 2px;
    font-size: 0.6rem; letter-spacing: 1px; margin: 2px;
  }
  .badge.dead    { background: #3e0000; color: var(--red); }
  .badge.poison  { background: #1a3300; color: #8bc34a; }
  .badge.war     { background: #3e2000; color: var(--orange); }
  .badge.ok      { background: #002200; color: var(--green); }

  /* Radar */
  #radar {
    width: 100%; aspect-ratio: 1;
    background: #060809;
    border-radius: 4px;
    position: relative;
    overflow: hidden;
  }
  #radar canvas { display: block; width: 100%; height: 100%; }

  /* Mobiles list */
  .mob-row {
    display: flex; align-items: center; gap: 0.4rem;
    padding: 3px 0; font-size: 0.7rem; border-bottom: 1px solid #151a20;
  }
  .mob-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
  .mob-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .mob-hp { color: var(--muted); }
  .atk-icon { color: var(--red); font-size: 0.7rem; }

  /* Equipment */
  .equip-row { display: flex; gap: 0.4rem; padding: 3px 0;
    font-size: 0.7rem; border-bottom: 1px solid #151a20; }
  .equip-slot { color: var(--muted); width: 90px; flex-shrink: 0; }

  /* Log */
  #log { font-size: 0.68rem; }
  .log-entry { padding: 3px 0; border-bottom: 1px solid #0e1216; display: flex; gap: 0.4rem; }
  .log-time { color: var(--muted); flex-shrink: 0; width: 48px; }
  .log-action { color: var(--accent); flex-shrink: 0; }
  .log-result { color: var(--text); }
  .log-result.fail { color: #ef5350; }
  .log-chat { color: #80cbc4; }

  /* Command box */
  .cmd-bar {
    display: flex; gap: 4px; padding: 0.4rem;
    border-top: 1px solid var(--border);
  }
  .cmd-bar input {
    flex: 1; background: #1a1f28; border: 1px solid var(--border);
    color: var(--text); padding: 4px 8px; font-family: inherit;
    font-size: 0.75rem; border-radius: 2px;
  }
  .cmd-bar button {
    background: var(--accent); color: #000; border: none;
    padding: 4px 10px; cursor: pointer; font-weight: bold;
    font-size: 0.7rem; border-radius: 2px;
  }
  .cmd-bar button:hover { opacity: 0.85; }

  /* Skills */
  .skill-row { display: flex; align-items: center; gap: 0.4rem;
    padding: 2px 0; font-size: 0.65rem; }
  .skill-name { width: 140px; flex-shrink: 0; overflow: hidden;
    text-overflow: ellipsis; white-space: nowrap; }
  .skill-bar-wrap { flex: 1; background: #1a1f28; height: 5px; border-radius: 1px; }
  .skill-bar { height: 5px; background: #2a5298; border-radius: 1px; }
  .skill-val { width: 36px; text-align: right; color: var(--muted); }
</style>
</head>
<body>
<header>
  <div class="status-dot" id="dot"></div>
  <h1>⚔ UO AGENT DASHBOARD</h1>
  <span id="hdr-name" style="color:#888;font-size:0.8rem"></span>
  <span id="hdr-pos"  style="color:#555;font-size:0.75rem;margin-left:auto"></span>
</header>

<div class="grid">

  <!-- LEFT: Player stats -->
  <div class="panel" style="grid-row:1/3">
    <div class="panel-title">Player</div>
    <div class="panel-body">
      <div id="badges" style="margin-bottom:0.6rem"></div>

      <div class="stat-row">
        <div class="stat-label">HEALTH</div>
        <div class="stat-val" id="hp-val">-- / --</div>
        <div class="bar-wrap"><div class="bar hp" id="hp-bar" style="width:0%"></div></div>
      </div>
      <div class="stat-row">
        <div class="stat-label">MANA</div>
        <div class="stat-val" id="mana-val">-- / --</div>
        <div class="bar-wrap"><div class="bar mana" id="mana-bar" style="width:0%"></div></div>
      </div>
      <div class="stat-row">
        <div class="stat-label">STAMINA</div>
        <div class="stat-val" id="stam-val">-- / --</div>
        <div class="bar-wrap"><div class="bar stam" id="stam-bar" style="width:0%"></div></div>
      </div>

      <div style="margin:0.8rem 0;display:grid;grid-template-columns:1fr 1fr;gap:0.4rem;font-size:0.72rem">
        <div>STR: <b id="str">--</b></div>
        <div>DEX: <b id="dex">--</b></div>
        <div>INT: <b id="int">--</b></div>
        <div>Gold: <b id="gold">--</b></div>
        <div>Fire: <b id="fr">--</b></div>
        <div>Cold: <b id="cr">--</b></div>
        <div>Poison: <b id="pr">--</b></div>
        <div>Energy: <b id="er">--</b></div>
      </div>

      <div class="panel-title" style="margin:0 -0.6rem 0.4rem;padding-left:0.6rem">Equipment</div>
      <div id="equip-list"></div>

      <div class="panel-title" style="margin:0.6rem -0.6rem 0.4rem;padding-left:0.6rem">Backpack</div>
      <div id="bp-list" style="font-size:0.68rem"></div>
    </div>
  </div>

  <!-- CENTER TOP: Radar -->
  <div class="panel">
    <div class="panel-title">Radar — Nearby Mobiles</div>
    <div class="panel-body" style="display:flex;flex-direction:column;gap:0.6rem">
      <div id="radar"><canvas id="radar-canvas"></canvas></div>
      <div id="mob-list"></div>
    </div>
  </div>

  <!-- RIGHT TOP: Skills -->
  <div class="panel">
    <div class="panel-title">Skills</div>
    <div class="panel-body" id="skill-list"></div>
  </div>

  <!-- CENTER BOTTOM: Decision log -->
  <div class="panel">
    <div class="panel-title">Agent Decision Log</div>
    <div class="panel-body" id="log"></div>
    <div class="cmd-bar">
      <input id="cmd-input" type="text"
        placeholder='JSON command e.g. {"action":"move","direction":"north"}' />
      <button onclick="sendCmd()">SEND</button>
    </div>
  </div>

  <!-- RIGHT BOTTOM: Spellbook -->
  <div class="panel">
    <div class="panel-title">Spellbook</div>
    <div class="panel-body" id="spell-list" style="font-size:0.68rem"></div>
  </div>

</div>

<script>
// ── SSE connection ─────────────────────────────────────────────────────────
const sse = new EventSource('/events');
sse.onmessage = (e) => {
  try { update(JSON.parse(e.data)); } catch(err) {}
};
sse.onerror = () => {
  document.getElementById('dot').style.background = '#f44336';
};

// ── State update ───────────────────────────────────────────────────────────
function update(d) {
  if (d.type === 'state')  applyState(d.payload);
  if (d.type === 'log')    appendLog(d);
  if (d.type === 'chat')   appendChat(d);
}

const NOTORIETY_COLORS = {
  innocent: '#42a5f5', friend: '#66bb6a', neutral: '#9e9e9e',
  criminal: '#bdbdbd', enemy: '#ff7043', murderer: '#e53935',
  invulnerable: '#fdd835'
};

function applyState(s) {
  if (!s) return;
  const p = s.player;
  if (!p) return;

  document.getElementById('dot').className = 'status-dot' + (p.status.is_dead ? ' dead' : '');
  document.getElementById('hdr-name').textContent = p.name;
  const loc = p.location;
  document.getElementById('hdr-pos').textContent =
    `(${loc.x}, ${loc.y}, ${loc.z})  Map ${loc.map}`;

  const st = p.stats;
  document.getElementById('hp-val').textContent   = `${st.hits} / ${st.max_hits}`;
  document.getElementById('mana-val').textContent = `${st.mana} / ${st.max_mana}`;
  document.getElementById('stam-val').textContent = `${st.stamina} / ${st.max_stamina}`;
  document.getElementById('hp-bar').style.width   = `${st.hits_pct}%`;
  document.getElementById('mana-bar').style.width = `${st.mana_pct || 0}%`;
  document.getElementById('stam-bar').style.width =
    `${Math.round(st.stamina / Math.max(st.max_stamina,1) * 100)}%`;

  document.getElementById('str').textContent  = st.str;
  document.getElementById('dex').textContent  = st.dex;
  document.getElementById('int').textContent  = st.int;
  document.getElementById('gold').textContent = st.gold;
  document.getElementById('fr').textContent   = st.fire_resist;
  document.getElementById('cr').textContent   = st.cold_resist;
  document.getElementById('pr').textContent   = st.poison_resist;
  document.getElementById('er').textContent   = st.energy_resist;

  // Badges
  let badges = '';
  if (p.status.is_dead)    badges += '<span class="badge dead">DEAD</span>';
  if (p.status.is_poisoned)badges += '<span class="badge poison">POISONED</span>';
  if (p.status.in_war_mode)badges += '<span class="badge war">WAR MODE</span>';
  if (!p.status.is_dead && !p.status.in_war_mode) badges += '<span class="badge ok">ALIVE</span>';
  document.getElementById('badges').innerHTML = badges;

  // Equipment
  const equip = s.equipment || [];
  document.getElementById('equip-list').innerHTML = equip.map(i =>
    `<div class="equip-row"><span class="equip-slot">${i.layer}</span>
     <span>${i.name || i.graphic}</span></div>`
  ).join('') || '<div style="color:#555;font-size:0.65rem">Nothing equipped</div>';

  // Backpack
  const bp = s.backpack || [];
  document.getElementById('bp-list').innerHTML = bp.slice(0,30).map(i =>
    `<div style="display:flex;justify-content:space-between;border-bottom:1px solid #151a20;padding:2px 0">
      <span>${i.name || i.graphic}</span>
      <span style="color:#556">x${i.amount}</span>
    </div>`
  ).join('') || '<div style="color:#555">Empty</div>';

  // Mobiles list
  const mobs = s.nearby_mobiles || [];
  document.getElementById('mob-list').innerHTML = mobs.slice(0,15).map(m => {
    const col = NOTORIETY_COLORS[m.notoriety] || '#888';
    const atk = m.is_attacking_player ? '<span class="atk-icon">⚔</span>' : '';
    return `<div class="mob-row">
      <div class="mob-dot" style="background:${col}"></div>
      <span class="mob-name">${m.name}</span>
      <span class="mob-hp">${m.hits_pct}%</span>
      ${atk}
    </div>`;
  }).join('');

  // Radar canvas
  drawRadar(p, mobs);

  // Skills
  const skills = s.skills || [];
  document.getElementById('skill-list').innerHTML = skills
    .filter(sk => sk.value > 0)
    .sort((a,b) => b.value - a.value)
    .map(sk => `<div class="skill-row">
      <span class="skill-name">${sk.name}</span>
      <div class="skill-bar-wrap">
        <div class="skill-bar" style="width:${Math.min(sk.value,100)}%"></div>
      </div>
      <span class="skill-val">${sk.value.toFixed(1)}</span>
    </div>`).join('');

  // Spellbook
  const sb = s.spellbook;
  if (sb) {
    const bySchool = {};
    (sb.spells || []).forEach(sp => {
      const k = sp.school || 'Magery';
      (bySchool[k] = bySchool[k] || []).push(sp);
    });
    document.getElementById('spell-list').innerHTML =
      Object.entries(bySchool).map(([school, spells]) =>
        `<div style="color:var(--accent);margin:4px 0 2px;font-size:0.6rem;letter-spacing:1px">${school.toUpperCase()}</div>` +
        spells.map(sp =>
          `<div style="padding:1px 0;border-bottom:1px solid #0e1216">
            Cir ${sp.circle}: ${sp.name}
          </div>`
        ).join('')
      ).join('');
  }
}

// ── Radar ──────────────────────────────────────────────────────────────────
function drawRadar(player, mobs) {
  const canvas = document.getElementById('radar-canvas');
  const container = document.getElementById('radar');
  const size = container.clientWidth;
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  const cx = size / 2, cy = size / 2;
  const radius = 18;  // tile radius shown

  ctx.fillStyle = '#060809';
  ctx.fillRect(0, 0, size, size);

  // Grid lines
  ctx.strokeStyle = '#0e1216';
  ctx.lineWidth = 0.5;
  for (let i = 0; i < size; i += size / 8) {
    ctx.beginPath(); ctx.moveTo(i, 0); ctx.lineTo(i, size); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(0, i); ctx.lineTo(size, i); ctx.stroke();
  }

  // Crosshair
  ctx.strokeStyle = '#1e2530';
  ctx.beginPath(); ctx.moveTo(cx, 0); ctx.lineTo(cx, size); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(0, cy); ctx.lineTo(size, cy); ctx.stroke();

  // Radar ring
  ctx.strokeStyle = '#1a2030';
  ctx.beginPath(); ctx.arc(cx, cy, size * 0.45, 0, Math.PI * 2); ctx.stroke();

  const scale = (size * 0.45) / radius;

  // Mobiles
  mobs.forEach(m => {
    const dx = m.x - player.location.x;
    const dy = m.y - player.location.y;
    if (Math.max(Math.abs(dx), Math.abs(dy)) > radius) return;
    const px = cx + dx * scale;
    const py = cy + dy * scale;
    const col = NOTORIETY_COLORS[m.notoriety] || '#888';
    ctx.fillStyle = m.is_attacking_player ? '#ff1744' : col;
    ctx.beginPath();
    ctx.arc(px, py, m.is_attacking_player ? 4 : 3, 0, Math.PI * 2);
    ctx.fill();
  });

  // Player dot
  ctx.fillStyle = '#fdd835';
  ctx.beginPath();
  ctx.arc(cx, cy, 5, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = '#000';
  ctx.beginPath();
  ctx.arc(cx, cy, 2, 0, Math.PI * 2);
  ctx.fill();
}

// ── Log ────────────────────────────────────────────────────────────────────
function appendLog(d) {
  const log = document.getElementById('log');
  const row = document.createElement('div');
  row.className = 'log-entry';
  const t = new Date().toTimeString().slice(0, 8);
  const ok = d.success !== false;
  row.innerHTML = `<span class="log-time">${t}</span>
    <span class="log-action">${(d.action||'').toUpperCase().slice(0,12)}</span>
    <span class="log-result${ok ? '' : ' fail'}">${d.message||''}</span>`;
  log.prepend(row);
  while (log.children.length > 200) log.removeChild(log.lastChild);
}

function appendChat(d) {
  const log = document.getElementById('log');
  const row = document.createElement('div');
  row.className = 'log-entry';
  const t = new Date().toTimeString().slice(0, 8);
  row.innerHTML = `<span class="log-time">${t}</span>
    <span class="log-action" style="color:#80cbc4">CHAT</span>
    <span class="log-chat">${d.name}: ${d.text}</span>`;
  log.prepend(row);
}

// ── Command send ───────────────────────────────────────────────────────────
async function sendCmd() {
  const inp = document.getElementById('cmd-input');
  const raw = inp.value.trim();
  if (!raw) return;
  try {
    const cmd = JSON.parse(raw);
    const resp = await fetch('/cmd', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(cmd)
    });
    const result = await resp.json();
    appendLog({action: cmd.action, message: result.message, success: result.success});
  } catch(e) {
    appendLog({action: 'error', message: String(e), success: false});
  }
  inp.value = '';
}
document.getElementById('cmd-input').addEventListener('keydown', e => {
  if (e.key === 'Enter') sendCmd();
});
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Dashboard server
# ---------------------------------------------------------------------------

class Dashboard:
    """
    Async web dashboard. Start with `await dashboard.start()`.
    """

    def __init__(self,
                 state: "GameState",
                 executor_getter,
                 host: str = "localhost",
                 port: int = 8765):
        self.state = state
        self._executor_getter = executor_getter
        self.host = host
        self.port = port
        self._app: Optional[web.Application] = None
        self._runner = None
        self._sse_clients: List[asyncio.Queue] = []
        self._decision_log = []

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def start(self):
        if not AIOHTTP_AVAILABLE:
            logger.warning("aiohttp not installed — dashboard disabled")
            return
        self._app = web.Application()
        self._app.router.add_get("/",        self._handle_index)
        self._app.router.add_get("/events",  self._handle_sse)
        self._app.router.add_get("/state",   self._handle_state)
        self._app.router.add_post("/cmd",    self._handle_cmd)

        self._runner = web.AppRunner(self._app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        logger.info(f"Dashboard running at http://{self.host}:{self.port}")

    async def stop(self):
        if self._runner:
            await self._runner.cleanup()

    def push_state(self):
        """Push current game state to all SSE clients."""
        data = json.dumps({"type": "state",
                           "payload": self.state.to_context_dict()})
        self._broadcast(data)

    def push_decision(self, action: dict, message: str, success: bool = True):
        """Push an agent decision event to all SSE clients."""
        entry = {
            "type": "log",
            "action": action.get("action", ""),
            "message": message,
            "success": success,
        }
        self._decision_log.append(entry)
        if len(self._decision_log) > 500:
            self._decision_log.pop(0)
        self._broadcast(json.dumps(entry))

    def push_chat(self, name: str, text: str):
        """Push an in-game chat message to SSE clients."""
        self._broadcast(json.dumps({"type": "chat", "name": name, "text": text}))

    def _broadcast(self, data: str):
        dead = []
        for q in self._sse_clients:
            try:
                q.put_nowait(data)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._sse_clients.remove(q)

    # ------------------------------------------------------------------
    # Route handlers
    # ------------------------------------------------------------------

    async def _handle_index(self, request):
        return web.Response(text=DASHBOARD_HTML, content_type="text/html")

    async def _handle_state(self, request):
        return web.json_response(self.state.to_context_dict())

    async def _handle_sse(self, request):
        resp = web.StreamResponse(headers={
            "Content-Type":  "text/event-stream",
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        })
        await resp.prepare(request)

        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._sse_clients.append(q)

        # Send current state immediately on connect
        try:
            init = json.dumps({"type": "state",
                               "payload": self.state.to_context_dict()})
            await resp.write(f"data: {init}\n\n".encode())

            while True:
                try:
                    data = await asyncio.wait_for(q.get(), timeout=15.0)
                    await resp.write(f"data: {data}\n\n".encode())
                except asyncio.TimeoutError:
                    # Keepalive comment
                    await resp.write(b": keepalive\n\n")
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            if q in self._sse_clients:
                self._sse_clients.remove(q)
        return resp

    async def _handle_cmd(self, request):
        executor = self._executor_getter()
        if not executor:
            return web.json_response({"success": False,
                                      "message": "Executor not ready"}, status=503)
        try:
            cmd = await request.json()
            result = await executor.execute(cmd)
            self.push_decision(cmd, result.message, result.success)
            return web.json_response({
                "success": result.success,
                "message": result.message,
            })
        except Exception as e:
            return web.json_response({"success": False, "message": str(e)}, status=400)
