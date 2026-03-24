"""
UO Login Encryption
Implements the classic UO login seed/key XOR cipher used by most OSI-era
shards and many freeshards running ServUO / RunUO with encryption enabled.

Protocol flow:
  1. Client sends a 4-byte seed to the LOGIN server.
  2. From that seed, two 32-bit keys (k1, k2) are derived.
  3. Every subsequent byte sent to the login server is XOR'd through a
     rolling key cipher (LoginCrypt).
  4. After relay to the GAME server, a separate pair of keys derived from
     the client version + seed are used (GameCrypt / Blowfish on newer
     shards — not implemented here; most freeshards accept plaintext).

References:
  - UO Protocol Documentation (legacy, community-maintained)
  - ClassicUO source: ClassicUO/src/Network/Encryption
"""

import struct
import hashlib
from typing import Tuple


# ---------------------------------------------------------------------------
# Seed generation
# ---------------------------------------------------------------------------

def generate_seed(ip: str = "127.0.0.1") -> int:
    """
    Derive a 32-bit login seed from an IP address string.
    The seed is sent as the very first 4 bytes to the login server.
    """
    parts = ip.split(".")
    if len(parts) != 4:
        return 0xDEADBEEF
    a, b, c, d = (int(x) & 0xFF for x in parts)
    seed = ((a << 24) | (b << 16) | (c << 8) | d) ^ 0x1357BEEF
    return seed & 0xFFFFFFFF


# ---------------------------------------------------------------------------
# Login cipher (XOR stream cipher used on login server connection)
# ---------------------------------------------------------------------------

class LoginCrypt:
    """
    Classic UO login server XOR cipher.
    Derived from the 4-byte seed sent at connection start.

    Both encrypt() and decrypt() apply the same transformation
    (symmetric XOR stream cipher).
    """

    def __init__(self, seed: int):
        self._seed = seed & 0xFFFFFFFF
        self._k1, self._k2 = self._derive_keys(seed)

    @staticmethod
    def _derive_keys(seed: int) -> Tuple[int, int]:
        s = seed & 0xFFFFFFFF
        k1 = ((~s ^ 0x00001357) << 16) | ((s ^ 0xFFFFAAAA) & 0x0000FFFF)
        k2 = ((s ^ 0x43210000) >> 16) | ((~s ^ 0xABCDFFFF) & 0xFFFF0000)
        return k1 & 0xFFFFFFFF, k2 & 0xFFFFFFFF

    def _next_key(self) -> int:
        """Advance the rolling keys and return the XOR byte."""
        old_k1 = self._k1
        old_k2 = self._k2

        # Advance k1
        self._k1 = (
            ((old_k1 >> 1) | (old_k2 << 31)) ^ 0x00001357
        ) & 0xFFFFFFFF

        # Advance k2
        self._k2 = (
            ((old_k2 >> 1) | (old_k1 << 31)) ^ 0xFFFFAAAA
        ) & 0xFFFFFFFF

        # XOR byte comes from the lower byte of k1 mixed with k2
        return (old_k1 ^ old_k2) & 0xFF

    def process(self, data: bytes) -> bytes:
        """Encrypt or decrypt a block of bytes (in-place XOR stream)."""
        out = bytearray(len(data))
        for i, b in enumerate(data):
            out[i] = b ^ self._next_key()
        return bytes(out)

    # Aliases for clarity
    encrypt = process
    decrypt = process


# ---------------------------------------------------------------------------
# Game server cipher (2.0.3+ client key derivation — plaintext fallback)
# ---------------------------------------------------------------------------

class GameCrypt:
    """
    Game server encryption used by older clients (pre-KR).
    Many modern freeshards disable this and accept plaintext after relay.

    If your shard requires it, instantiate with the client version tuple
    and the original login seed.
    """

    def __init__(self, seed: int, client_version: Tuple[int, int, int, int] = (7, 0, 15, 1)):
        self._enabled = False
        self._k1 = 0
        self._k2 = 0
        self._setup(seed, client_version)

    def _setup(self, seed: int, ver: Tuple[int, int, int, int]):
        major, minor, rev, patch = ver
        # Key derivation per the UO protocol spec
        a = (((major << 23) | (minor << 14) | (rev << 4)) ^ (rev * rev << 9) ^
             (minor * minor) ^ (minor * 11) ^ (major * major * 0x0400) ^ 0x1357)
        b = (((major << 22) | (minor << 13) | (rev << 3)) ^ (rev * rev * 4 << 8) ^
             (rev * rev) ^ (minor * minor * 0x0100) ^ (rev * 0x1200) ^ 0xABCD)

        self._k1 = ((a ^ (seed >> 16)) ^ (b ^ (seed & 0xFFFF))) & 0xFFFFFFFF
        self._k2 = self._k1 & 0xFFFF
        self._enabled = True

    def _next_byte(self) -> int:
        b = self._k1 & 0xFF
        self._k1 = ((self._k1 >> 1) | (self._k2 << 31)) & 0xFFFFFFFF
        return b

    def process(self, data: bytes) -> bytes:
        if not self._enabled:
            return data
        out = bytearray(len(data))
        for i, byte in enumerate(data):
            out[i] = byte ^ self._next_byte()
        return bytes(out)

    encrypt = process
    decrypt = process


# ---------------------------------------------------------------------------
# No-op pass-through (for shards without encryption)
# ---------------------------------------------------------------------------

class NullCrypt:
    """Pass-through for shards that run without encryption."""

    def process(self, data: bytes) -> bytes:
        return data

    encrypt = process
    decrypt = process


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def make_login_crypt(seed: int, enabled: bool = True) -> "LoginCrypt | NullCrypt":
    if enabled:
        return LoginCrypt(seed)
    return NullCrypt()


def make_game_crypt(seed: int, enabled: bool = False,
                   client_version: Tuple[int, int, int, int] = (7, 0, 15, 1)) -> "GameCrypt | NullCrypt":
    if enabled:
        return GameCrypt(seed, client_version)
    return NullCrypt()
