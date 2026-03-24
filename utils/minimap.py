"""
Minimap Renderer
Produces an ASCII-art or SVG minimap of the area around the player.
Used in the console 'map' command and can be injected into AI context.

ASCII mode (console):
  ·  = empty tile
  @  = player
  M  = mobile (hostile: !, friendly: m, neutral: n)
  +  = corpse
  X  = known obstacle

SVG mode (dashboard embed):
  Generates an SVG string suitable for embedding in HTML.

The renderer works without map data (reactive mode) using only the
positions of known mobiles and corpses from GameState.
"""

import math
from typing import List, Optional, Tuple, TYPE_CHECKING

if TYPE_CHECKING:
    from game.state import GameState

# Notoriety → ASCII char
NOTORIETY_CHARS = {
    1: "m",   # innocent — friendly mobile
    2: "m",   # friend
    3: "n",   # natural/animal
    4: "!",   # criminal
    5: "!",   # enemy
    6: "!",   # murderer
    7: "G",   # invulnerable (GM/staff)
}

# Notoriety → SVG colour
NOTORIETY_SVG_COLORS = {
    1: "#42a5f5",   # innocent — blue
    2: "#66bb6a",   # friend — green
    3: "#9e9e9e",   # animal — grey
    4: "#bdbdbd",   # criminal — light grey
    5: "#ff7043",   # enemy — orange
    6: "#e53935",   # murderer — red
    7: "#fdd835",   # GM — yellow
}


# ---------------------------------------------------------------------------
# ASCII renderer
# ---------------------------------------------------------------------------

class ASCIIMap:
    """
    Renders a text-art minimap centred on the player.
    radius controls how many tiles to show in each direction.
    """

    EMPTY      = "·"
    PLAYER     = "@"
    CORPSE     = "+"
    UNKNOWN    = " "
    ATTACKER   = "X"

    def __init__(self, radius: int = 15):
        self.radius = radius

    def render(self, state: "GameState") -> str:
        px, py = state.player.x, state.player.y
        r = self.radius
        width  = r * 2 + 1
        height = r + 1            # show more width than height for terminals

        # Build grid
        grid = [[self.EMPTY] * width for _ in range(height)]

        # Mark corpses
        for corpse in state.corpses.values():
            dx = corpse.x - px
            dy = corpse.y - py
            gx = dx + r
            gy = dy + (height // 2)
            if 0 <= gx < width and 0 <= gy < height:
                grid[gy][gx] = self.CORPSE

        # Mark mobiles
        for mob in state.mobiles.values():
            if mob.serial == state.player.serial:
                continue
            dx = mob.x - px
            dy = mob.y - py
            gx = dx + r
            gy = dy + (height // 2)
            if 0 <= gx < width and 0 <= gy < height:
                if mob.is_attacking_player:
                    grid[gy][gx] = self.ATTACKER
                else:
                    grid[gy][gx] = NOTORIETY_CHARS.get(mob.notoriety, "m")

        # Mark player centre
        grid[height // 2][r] = self.PLAYER

        # Build border + rows
        border = "+" + "-" * width + "+"
        lines  = [border]
        for row in grid:
            lines.append("|" + "".join(row) + "|")
        lines.append(border)

        # Legend
        p = state.player
        lines.append(
            f"  Pos: ({px},{py},{p.z}) map={p.map_id}  "
            f"HP:{p.hits}/{p.max_hits}  "
            f"Mana:{p.mana}/{p.max_mana}"
        )

        nearby = state.get_nearby_mobiles(radius=r)
        attackers = state.get_attackers()
        if attackers:
            names = ", ".join(m.name for m in attackers[:3])
            lines.append(f"  ⚔ ATTACKERS: {names}")
        if nearby:
            lines.append(
                f"  Nearby: {len(nearby)} mobile(s)  "
                f"Corpses: {len(state.get_nearby_corpses())}"
            )

        return "\n".join(lines)


# ---------------------------------------------------------------------------
# SVG renderer
# ---------------------------------------------------------------------------

class SVGMap:
    """
    Produces an SVG minimap for embedding in the dashboard.
    Cell size in pixels, radius in tiles.
    """

    def __init__(self, radius: int = 20, cell_px: int = 8):
        self.radius  = radius
        self.cell_px = cell_px

    def render(self, state: "GameState") -> str:
        px, py = state.player.x, state.player.y
        r   = self.radius
        c   = self.cell_px
        dim = (r * 2 + 1) * c
        cx  = r * c + c // 2   # centre x
        cy  = r * c + c // 2   # centre y

        parts: List[str] = []
        parts.append(
            f'<svg viewBox="0 0 {dim} {dim}" '
            f'xmlns="http://www.w3.org/2000/svg" '
            f'style="background:#0a0c10;display:block;width:100%;max-width:{dim}px">'
        )

        # Grid lines (every 5 tiles)
        parts.append('<g stroke="#1a2030" stroke-width="0.5" opacity="0.4">')
        for i in range(0, r * 2 + 1, 5):
            xi = i * c
            parts.append(f'<line x1="{xi}" y1="0" x2="{xi}" y2="{dim}"/>')
            parts.append(f'<line x1="0" y1="{xi}" x2="{dim}" y2="{xi}"/>')
        parts.append("</g>")

        # Corpses
        for corpse in state.corpses.values():
            dx = (corpse.x - px) * c + cx
            dy = (corpse.y - py) * c + cy
            if 0 <= dx < dim and 0 <= dy < dim:
                parts.append(
                    f'<text x="{dx}" y="{dy+4}" font-size="{c}" '
                    f'text-anchor="middle" fill="#8d6e63">✝</text>'
                )

        # Mobiles
        for mob in state.mobiles.values():
            if mob.serial == state.player.serial:
                continue
            dx = (mob.x - px) * c + cx
            dy = (mob.y - py) * c + cy
            if not (0 <= dx < dim and 0 <= dy < dim):
                continue
            color = NOTORIETY_SVG_COLORS.get(mob.notoriety, "#888")
            if mob.is_attacking_player:
                color = "#ff1744"
            r_dot = c // 2 + (1 if mob.is_attacking_player else 0)
            parts.append(
                f'<circle cx="{dx}" cy="{dy}" r="{r_dot}" fill="{color}" opacity="0.9"/>'
            )
            # Name label on hover (title element)
            parts.append(
                f'<circle cx="{dx}" cy="{dy}" r="{r_dot+2}" fill="transparent">'
                f'<title>{mob.name} [{mob.notoriety_label}] {mob.hits_pct:.0f}%HP</title>'
                f'</circle>'
            )

        # Player dot
        parts.append(
            f'<circle cx="{cx}" cy="{cy}" r="{c//2+2}" '
            f'fill="#fdd835" stroke="#000" stroke-width="1"/>'
        )
        # Direction indicator
        direction_angles = {0: 270, 1: 315, 2: 0, 3: 45,
                             4: 90, 5: 135, 6: 180, 7: 225}
        angle = math.radians(direction_angles.get(state.player.direction & 0x07, 270))
        ex = cx + math.cos(angle) * (c // 2 + 4)
        ey = cy + math.sin(angle) * (c // 2 + 4)
        parts.append(
            f'<line x1="{cx}" y1="{cy}" x2="{ex:.1f}" y2="{ey:.1f}" '
            f'stroke="#fdd835" stroke-width="1.5"/>'
        )

        # Cardinal labels
        for label, lx, ly in [
            ("N", cx, 8), ("S", cx, dim-4),
            ("W", 6, cy), ("E", dim-6, cy)
        ]:
            parts.append(
                f'<text x="{lx}" y="{ly}" font-size="7" fill="#444" '
                f'text-anchor="middle">{label}</text>'
            )

        parts.append("</svg>")
        return "\n".join(parts)


# ---------------------------------------------------------------------------
# Map context for AI agent
# ---------------------------------------------------------------------------

def map_context_for_agent(state: "GameState", radius: int = 15) -> str:
    """
    Return a compact textual description of the surroundings for the AI.
    Not a full ASCII map — just a structured summary suitable for prompts.
    """
    px, py = state.player.x, state.player.y
    lines = [f"Location: ({px},{py},{state.player.z}) on map {state.player.map_id}"]

    # Bin mobiles by distance
    nearby = state.get_nearby_mobiles(radius=radius)
    if nearby:
        lines.append(f"Visible mobiles ({len(nearby)}):")
        for mob in nearby[:10]:
            dist = mob.distance_to(px, py)
            atk  = " [ATTACKING]" if mob.is_attacking_player else ""
            lines.append(
                f"  {mob.name} {mob.notoriety_label}/{mob.alignment} "
                f"HP:{mob.hits_pct:.0f}% dist:{dist}{atk}"
            )
        if len(nearby) > 10:
            lines.append(f"  ... and {len(nearby)-10} more")

    corpses = state.get_nearby_corpses(radius=5)
    if corpses:
        lines.append(f"Nearby corpses:")
        for c in corpses[:3]:
            dist = c.distance_to(px, py)
            lines.append(f"  {c.name} at ({c.x},{c.y}) dist:{dist} "
                         f"({len(c.contents)} items visible)")

    return "\n".join(lines)
