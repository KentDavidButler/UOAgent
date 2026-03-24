"""
UO Map & Statics Reader
Reads the classic Ultima Online .mul binary files to build a passability
and elevation model used by the pathfinder.

Supported files:
  map0.mul / map0LegacyMUL.uop  – Felucca / Trammel land tiles
  map1.mul                       – Felucca duplicate (T2A)
  map2.mul                       – Ilshenar
  map3.mul                       – Malas
  map4.mul                       – Tokuno Islands
  statics0.mul + staidx0.mul     – Static objects on map0
  tiledata.mul                   – Tile flags (impassable, surface, etc.)

Format references:
  https://wiki.ultimacodex.com/wiki/Ultima_Online_Map_Formats
  UOFiddler source / ClassicUO MapLoader

This is a READER ONLY — we never write to UO data files.
"""

import os
import struct
import logging
from pathlib import Path
from typing import Dict, Optional, Tuple

logger = logging.getLogger("uo.map")

# ---------------------------------------------------------------------------
# Tile flags (from tiledata.mul)
# ---------------------------------------------------------------------------

class TileFlag:
    BACKGROUND   = 0x00000001
    WEAPON       = 0x00000002
    TRANSPARENT  = 0x00000004
    TRANSLUCENT  = 0x00000008
    WALL         = 0x00000010
    DAMAGING     = 0x00000020
    IMPASSABLE   = 0x00000040
    WET          = 0x00000080
    UNKNOWN1     = 0x00000100
    SURFACE      = 0x00000200
    BRIDGE       = 0x00000400
    GENERIC      = 0x00000800
    WINDOW       = 0x00001000
    NO_SHOOT     = 0x00002000
    ARTICLEA     = 0x00004000
    ARTICLEAN    = 0x00008000
    ARTICLETHE   = 0x00010000
    FOLIAGE      = 0x00020000
    PARTIAL_HUE  = 0x00040000
    UNKNOWN2     = 0x00080000
    MAP          = 0x00100000
    CONTAINER    = 0x00200000
    WEARABLE     = 0x00400000
    LIGHT_SOURCE = 0x00800000
    ANIMATION    = 0x01000000
    HOVER_OVER   = 0x02000000
    UNKNOWN3     = 0x04000000
    ARMOR        = 0x08000000
    ROOF         = 0x10000000
    DOOR         = 0x20000000
    STAIRS_BACK  = 0x40000000
    STAIRS_RIGHT = 0x80000000


# ---------------------------------------------------------------------------
# Land tile info
# ---------------------------------------------------------------------------

class LandTile:
    """Data for a single land (ground) tile type."""
    __slots__ = ("graphic", "flags", "texture_id", "name")

    def __init__(self, graphic: int, flags: int,
                 texture_id: int, name: str):
        self.graphic    = graphic
        self.flags      = flags
        self.texture_id = texture_id
        self.name       = name

    @property
    def is_impassable(self) -> bool:
        return bool(self.flags & TileFlag.IMPASSABLE)

    @property
    def is_wet(self) -> bool:
        return bool(self.flags & TileFlag.WET)


# ---------------------------------------------------------------------------
# Static tile info
# ---------------------------------------------------------------------------

class StaticTile:
    """Data for a single static object type."""
    __slots__ = ("graphic", "flags", "weight", "quality",
                 "anim_id", "height", "name")

    def __init__(self, graphic: int, flags: int, weight: int,
                 quality: int, anim_id: int, height: int, name: str):
        self.graphic  = graphic
        self.flags    = flags
        self.weight   = weight
        self.quality  = quality
        self.anim_id  = anim_id
        self.height   = height
        self.name     = name

    @property
    def is_impassable(self) -> bool:
        return bool(self.flags & TileFlag.IMPASSABLE)

    @property
    def is_surface(self) -> bool:
        return bool(self.flags & TileFlag.SURFACE)

    @property
    def is_bridge(self) -> bool:
        return bool(self.flags & TileFlag.BRIDGE)

    @property
    def calc_height(self) -> int:
        """Effective height for Z calculation."""
        if self.is_bridge:
            return self.height // 2
        if self.is_surface or self.is_impassable:
            return self.height
        return 0


# ---------------------------------------------------------------------------
# TileData reader
# ---------------------------------------------------------------------------

class TileDataReader:
    """
    Reads tiledata.mul and exposes land/static tile properties.
    File layout:
      - 512 groups of 32 land tiles (header + 32 × 26 bytes)
      - Groups of 32 static tiles  (header + 32 × 37 bytes)
    """

    LAND_GROUP_SIZE   = 4 + 32 * 26      # 4-byte header + 32 entries
    STATIC_GROUP_SIZE = 4 + 32 * 37

    def __init__(self):
        self._land:   Dict[int, LandTile]   = {}
        self._static: Dict[int, StaticTile] = {}
        self._loaded = False

    def load(self, tiledata_path: str) -> bool:
        path = Path(tiledata_path)
        if not path.exists():
            logger.warning(f"tiledata.mul not found: {path}")
            return False
        try:
            with open(path, "rb") as f:
                data = f.read()
            self._parse(data)
            self._loaded = True
            logger.info(f"TileData loaded: {len(self._land)} land, "
                        f"{len(self._static)} static tiles")
            return True
        except Exception as e:
            logger.error(f"TileData load error: {e}")
            return False

    def _parse(self, data: bytes):
        offset = 0
        # Land tiles: 512 groups × 32 entries
        for group in range(512):
            offset += 4  # skip header
            for i in range(32):
                graphic = group * 32 + i
                flags, texture_id = struct.unpack_from("<IH", data, offset)
                name = data[offset+6:offset+26].split(b"\x00")[0].decode("ascii","replace")
                self._land[graphic] = LandTile(graphic, flags, texture_id, name)
                offset += 26

        # Static tiles: groups of 32
        tile_id = 0
        while offset + self.STATIC_GROUP_SIZE <= len(data):
            offset += 4  # header
            for i in range(32):
                if offset + 37 > len(data):
                    break
                flags    = struct.unpack_from("<I", data, offset)[0]
                weight   = data[offset+4]
                quality  = data[offset+5]
                anim_id  = struct.unpack_from("<H", data, offset+7)[0]
                height   = data[offset+9]
                name     = data[offset+20:offset+37].split(b"\x00")[0].decode("ascii","replace")
                self._static[tile_id] = StaticTile(
                    graphic=tile_id, flags=flags, weight=weight,
                    quality=quality, anim_id=anim_id, height=height, name=name
                )
                tile_id += 1
                offset  += 37

    def get_land(self, graphic: int) -> Optional[LandTile]:
        return self._land.get(graphic)

    def get_static(self, graphic: int) -> Optional[StaticTile]:
        return self._static.get(graphic)

    @property
    def loaded(self) -> bool:
        return self._loaded


# ---------------------------------------------------------------------------
# Map block reader
# ---------------------------------------------------------------------------

# Each map block is 196 bytes: 4-byte header + 64 cells × 3 bytes (graphic+z)
BLOCK_SIZE   = 196
CELLS_PER_BLOCK = 64   # 8×8

class MapCell:
    __slots__ = ("graphic", "z")
    def __init__(self, graphic: int, z: int):
        self.graphic = graphic
        self.z       = z


class MapReader:
    """
    Reads a UO map*.mul file and provides tile lookup by (x, y) coordinate.
    Map dimensions:
      map0/1: 7168 × 4096
      map2:   2304 × 1600
      map3:   2560 × 2048
      map4:   1448 × 1448
    """

    MAP_DIMENSIONS = {
        0: (7168, 4096),
        1: (7168, 4096),
        2: (2304, 1600),
        3: (2560, 2048),
        4: (1448, 1448),
        5: (1280, 4096),
    }

    def __init__(self, map_id: int = 0):
        self.map_id = map_id
        self._data: Optional[bytes] = None
        width, height = self.MAP_DIMENSIONS.get(map_id, (7168, 4096))
        self.width  = width
        self.height = height
        self._blocks_x = width  // 8
        self._blocks_y = height // 8

    def load(self, map_path: str) -> bool:
        path = Path(map_path)
        if not path.exists():
            logger.warning(f"Map file not found: {path}")
            return False
        try:
            with open(path, "rb") as f:
                self._data = f.read()
            logger.info(f"Map {self.map_id} loaded: "
                        f"{len(self._data) // 1024}KB, "
                        f"{self.width}×{self.height} tiles")
            return True
        except Exception as e:
            logger.error(f"Map load error: {e}")
            return False

    def get_cell(self, x: int, y: int) -> Optional[MapCell]:
        if self._data is None:
            return None
        if not (0 <= x < self.width and 0 <= y < self.height):
            return None
        bx, by = x // 8, y // 8
        cx, cy = x % 8,  y % 8
        block_offset = (bx * self._blocks_y + by) * BLOCK_SIZE
        cell_offset  = block_offset + 4 + (cy * 8 + cx) * 3
        if cell_offset + 3 > len(self._data):
            return None
        graphic = struct.unpack_from("<H", self._data, cell_offset)[0]
        z       = struct.unpack_from("<b", self._data, cell_offset + 2)[0]
        return MapCell(graphic, z)

    @property
    def loaded(self) -> bool:
        return self._data is not None


# ---------------------------------------------------------------------------
# Statics reader
# ---------------------------------------------------------------------------

class StaticsEntry:
    """A single static object on the map."""
    __slots__ = ("graphic", "x_offset", "y_offset", "z", "hue")
    def __init__(self, graphic: int, x_offset: int,
                 y_offset: int, z: int, hue: int):
        self.graphic   = graphic
        self.x_offset  = x_offset
        self.y_offset  = y_offset
        self.z         = z
        self.hue       = hue


class StaticsReader:
    """
    Reads statics*.mul + staidx*.mul to get static objects per block.
    staidx gives (offset, length) per block; statics gives the actual data.
    """

    def __init__(self):
        self._idx:  Optional[bytes] = None
        self._data: Optional[bytes] = None

    def load(self, statics_path: str, staidx_path: str) -> bool:
        sp = Path(statics_path)
        ip = Path(staidx_path)
        if not sp.exists() or not ip.exists():
            logger.warning(f"Statics files not found: {sp} / {ip}")
            return False
        try:
            with open(ip, "rb") as f: self._idx  = f.read()
            with open(sp, "rb") as f: self._data = f.read()
            logger.info(f"Statics loaded: {len(self._data)//1024}KB")
            return True
        except Exception as e:
            logger.error(f"Statics load error: {e}")
            return False

    def get_statics_at_block(self, block_x: int,
                              block_y: int,
                              blocks_y: int) -> list:
        """Return all statics in a given 8×8 block."""
        if self._idx is None or self._data is None:
            return []
        idx_offset = (block_x * blocks_y + block_y) * 12
        if idx_offset + 12 > len(self._idx):
            return []
        lookup, length, extra = struct.unpack_from("<III", self._idx, idx_offset)
        if lookup == 0xFFFFFFFF or length == 0:
            return []
        results = []
        pos = lookup
        end = lookup + length
        while pos + 7 <= end and pos + 7 <= len(self._data):
            graphic   = struct.unpack_from("<H", self._data, pos)[0]
            x_off     = self._data[pos+2]
            y_off     = self._data[pos+3]
            z         = struct.unpack_from("<b", self._data, pos+4)[0]
            hue       = struct.unpack_from("<H", self._data, pos+5)[0]
            results.append(StaticsEntry(graphic, x_off, y_off, z, hue))
            pos += 7
        return results

    @property
    def loaded(self) -> bool:
        return self._data is not None


# ---------------------------------------------------------------------------
# UO Static Map (passability oracle) — integrates with Pathfinder
# ---------------------------------------------------------------------------

from utils.pathfinder import StaticMap as BaseStaticMap

class UOStaticMap(BaseStaticMap):
    """
    Full passability/elevation oracle built from UO .mul files.
    Used by the pathfinder instead of the stub StaticMap.

    Usage:
        uo_map = UOStaticMap()
        ok = uo_map.load(mul_dir="/path/to/uo/data", map_id=0)
        if ok:
            pathfinder = Pathfinder(static_map=uo_map)
    """

    MAX_Z_DIFF  = 25    # maximum climbable Z difference
    PLAYER_HEIGHT = 16  # character collision height

    def __init__(self):
        self._map     = MapReader()
        self._statics = StaticsReader()
        self._tiledata = TileDataReader()
        self._ready   = False
        # LRU-style cache for passability checks
        self._cache: Dict[Tuple[int,int], bool] = {}
        self._cache_z: Dict[Tuple[int,int], int] = {}
        self._MAX_CACHE = 50_000

    def load(self, mul_dir: str, map_id: int = 0) -> bool:
        d = Path(mul_dir)
        ok_map = self._map.load(str(d / f"map{map_id}.mul"))
        ok_idx = self._statics.load(
            str(d / f"statics{map_id}.mul"),
            str(d / f"staidx{map_id}.mul"),
        )
        ok_td  = self._tiledata.load(str(d / "tiledata.mul"))
        self._ready = ok_map   # map is the minimum requirement
        if self._ready:
            self._map.map_id = map_id
            logger.info(f"UOStaticMap ready (map={ok_map} "
                        f"statics={ok_idx} tiledata={ok_td})")
        return self._ready

    def is_passable(self, x: int, y: int, z: int) -> bool:
        key = (x, y)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        result = self._check_passable(x, y, z)
        if len(self._cache) > self._MAX_CACHE:
            self._cache.clear()
        self._cache[key] = result
        return result

    def get_z(self, x: int, y: int) -> int:
        key = (x, y)
        cached = self._cache_z.get(key)
        if cached is not None:
            return cached
        cell = self._map.get_cell(x, y)
        z = cell.z if cell else 0
        if len(self._cache_z) > self._MAX_CACHE:
            self._cache_z.clear()
        self._cache_z[key] = z
        return z

    def _check_passable(self, x: int, y: int, z: int) -> bool:
        if not self._ready:
            return True   # no map data → assume passable (reactive mode)

        cell = self._map.get_cell(x, y)
        if cell is None:
            return False

        # Check land tile passability
        land = self._tiledata.get_land(cell.graphic)
        if land and land.is_impassable:
            return False

        # Check Z compatibility
        dz = abs(cell.z - z)
        if dz > self.MAX_Z_DIFF:
            return False

        # Check statics for impassable objects
        bx, by = x // 8, y // 8
        cx, cy = x % 8,  y % 8
        for entry in self._statics.get_statics_at_block(bx, by, self._map._blocks_y):
            if entry.x_offset != cx or entry.y_offset != cy:
                continue
            st = self._tiledata.get_static(entry.graphic)
            if not st:
                continue
            if st.is_impassable:
                # Check if static is at a Z that blocks us
                top = entry.z + st.calc_height
                if entry.z <= z + self.PLAYER_HEIGHT and top > z:
                    return False

        return True

    def surface_z(self, x: int, y: int) -> int:
        """Best-guess walkable Z at (x,y)."""
        cell = self._map.get_cell(x, y)
        if not cell:
            return 0
        best_z = cell.z
        # Check statics for surfaces we can stand on
        bx, by = x // 8, y // 8
        cx, cy = x % 8,  y % 8
        for entry in self._statics.get_statics_at_block(bx, by, self._map._blocks_y):
            if entry.x_offset != cx or entry.y_offset != cy:
                continue
            st = self._tiledata.get_static(entry.graphic)
            if st and st.is_surface:
                surface = entry.z + st.calc_height
                if surface > best_z:
                    best_z = surface
        return best_z

    @property
    def ready(self) -> bool:
        return self._ready
