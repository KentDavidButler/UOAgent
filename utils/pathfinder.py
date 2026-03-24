"""
Pathfinder
Lightweight A* pathfinder for Ultima Online's tile-based world.

UO's map is a 2D grid with Chebyshev (8-directional) movement.
We don't have the full static map loaded in memory, so we operate in two modes:

  1. REACTIVE mode (default): no static map — treats all tiles as walkable
     unless a mobile or known obstacle is blocking. The UO server will
     deny illegal walk requests and we'll correct position automatically.

  2. MAP-ASSISTED mode: if you provide a StaticMap instance (loaded from
     the map*.mul / statics*.mul files via a separate tool), A* avoids
     impassable tiles and elevation changes > 25.

The pathfinder produces a list of Direction values that the executor can
feed into consecutive walk commands.
"""

import heapq
from typing import List, Optional, Set, Tuple, Dict
from dataclasses import dataclass, field

from client.packets import Direction


# ---------------------------------------------------------------------------
# Coordinate helpers
# ---------------------------------------------------------------------------

Point = Tuple[int, int]   # (x, y)

def chebyshev(a: Point, b: Point) -> int:
    """8-directional distance."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))

def manhattan(a: Point, b: Point) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])

DIRECTIONS_8: List[Tuple[int, int, int]] = [
    # (dx, dy, Direction enum value)
    ( 0, -1, Direction.NORTH),
    ( 1, -1, Direction.NORTHEAST),
    ( 1,  0, Direction.EAST),
    ( 1,  1, Direction.SOUTHEAST),
    ( 0,  1, Direction.SOUTH),
    (-1,  1, Direction.SOUTHWEST),
    (-1,  0, Direction.WEST),
    (-1, -1, Direction.NORTHWEST),
]


# ---------------------------------------------------------------------------
# A* node
# ---------------------------------------------------------------------------

@dataclass(order=True)
class _Node:
    f: float
    g: float = field(compare=False)
    pos: Point = field(compare=False)
    parent: Optional["_Node"] = field(compare=False, default=None)


# ---------------------------------------------------------------------------
# Static map interface (stub — users can subclass / replace)
# ---------------------------------------------------------------------------

class StaticMap:
    """
    Abstract interface to the UO tile data.
    Subclass this and implement `is_passable` to use map-assisted pathfinding.

    Without a real map, all tiles are assumed walkable (reactive mode).
    """

    def is_passable(self, x: int, y: int, z: int) -> bool:
        """Return True if a character can walk onto this tile."""
        return True

    def get_z(self, x: int, y: int) -> int:
        """Return the surface Z of this tile (-128..127)."""
        return 0


# ---------------------------------------------------------------------------
# Pathfinder
# ---------------------------------------------------------------------------

class Pathfinder:
    """
    A* pathfinder for UO's 8-directional tile grid.

    Usage:
        pf = Pathfinder()
        steps = pf.find((100, 200), (115, 195), blocked={(105, 200)})
        # steps = [Direction.EAST, Direction.NORTHEAST, ...]

    Attributes:
        static_map: Optional StaticMap instance for tile passability checks.
        max_nodes:  Maximum A* nodes to expand before giving up (prevents hangs
                    on unreachable targets). Default 2000.
    """

    def __init__(self, static_map: Optional[StaticMap] = None, max_nodes: int = 2000):
        self.static_map = static_map or StaticMap()
        self.max_nodes = max_nodes

    def find(self,
             start: Point,
             goal: Point,
             blocked: Optional[Set[Point]] = None,
             z_start: int = 0) -> List[int]:
        """
        Find a path from start to goal.

        Returns a list of Direction int values (empty if no path found).
        blocked: additional (x,y) coordinates to treat as walls
                 (e.g. positions of known mobiles / obstacles).
        """
        if start == goal:
            return []

        blocked = blocked or set()
        open_heap: List[_Node] = []
        open_set: Dict[Point, _Node] = {}
        closed_set: Set[Point] = set()

        h = chebyshev(start, goal)
        start_node = _Node(f=h, g=0.0, pos=start)
        heapq.heappush(open_heap, start_node)
        open_set[start] = start_node

        expanded = 0

        while open_heap and expanded < self.max_nodes:
            current = heapq.heappop(open_heap)
            pos = current.pos

            if pos in closed_set:
                continue
            closed_set.add(pos)
            expanded += 1

            if pos == goal:
                return self._reconstruct(current)

            for dx, dy, direction in DIRECTIONS_8:
                nx, ny = pos[0] + dx, pos[1] + dy
                npos = (nx, ny)

                if npos in closed_set or npos in blocked:
                    continue
                if not self.static_map.is_passable(nx, ny, z_start):
                    continue

                # Diagonal movement costs √2, cardinal costs 1
                step_cost = 1.414 if (dx != 0 and dy != 0) else 1.0
                ng = current.g + step_cost
                h = chebyshev(npos, goal)
                nf = ng + h

                existing = open_set.get(npos)
                if existing and existing.g <= ng:
                    continue

                node = _Node(f=nf, g=ng, pos=npos, parent=current)
                heapq.heappush(open_heap, node)
                open_set[npos] = node

        return []   # no path found

    @staticmethod
    def _reconstruct(node: _Node) -> List[int]:
        """Walk back through parent pointers to reconstruct the direction list."""
        path: List[Tuple[Point, Optional[Point]]] = []
        current: Optional[_Node] = node
        while current and current.parent:
            path.append((current.parent.pos, current.pos))
            current = current.parent
        path.reverse()

        directions = []
        for (x0, y0), (x1, y1) in path:
            dx = x1 - x0
            dy = y1 - y0
            for ddx, ddy, d in DIRECTIONS_8:
                if ddx == dx and ddy == dy:
                    directions.append(int(d))
                    break
        return directions

    def find_to_mobile(self, player_pos: Point, mobile_pos: Point,
                       blocked: Optional[Set[Point]] = None,
                       stop_at_range: int = 1) -> List[int]:
        """
        Find a path to within stop_at_range tiles of a mobile.
        Useful for melee: stop 1 tile away, not on top of the target.
        """
        if chebyshev(player_pos, mobile_pos) <= stop_at_range:
            return []

        # Find the adjacent goal tile closest to the player
        best_goal = None
        best_dist = float("inf")
        for dx, dy, _ in DIRECTIONS_8:
            gx = mobile_pos[0] + dx
            gy = mobile_pos[1] + dy
            d = chebyshev(player_pos, (gx, gy))
            if d < best_dist:
                best_dist = d
                best_goal = (gx, gy)

        if best_goal is None:
            return []
        return self.find(player_pos, best_goal, blocked)


# ---------------------------------------------------------------------------
# Path executor helper (used by CommandExecutor)
# ---------------------------------------------------------------------------

class PathWalker:
    """
    Maintains state for walking a multi-step path.
    Call tick() each game loop to get the next direction to move.
    """

    def __init__(self):
        self._steps: List[int] = []
        self._goal: Optional[Point] = None

    def set_path(self, steps: List[int], goal: Point):
        self._steps = list(steps)
        self._goal = goal

    def clear(self):
        self._steps = []
        self._goal = None

    @property
    def has_path(self) -> bool:
        return len(self._steps) > 0

    @property
    def remaining(self) -> int:
        return len(self._steps)

    def next_step(self) -> Optional[int]:
        """Pop and return the next direction, or None if done."""
        if self._steps:
            return self._steps.pop(0)
        return None

    def goal_reached(self, pos: Point, tolerance: int = 0) -> bool:
        if self._goal is None:
            return True
        return chebyshev(pos, self._goal) <= tolerance
