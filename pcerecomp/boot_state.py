"""Read the header of a boot state (runtime/src/boot_state.cpp, PCEBOOT1 v1).

The file binds the BIOS it was captured from, the card data that BIOS gives,
and the disc. The runtime checks the card data and disc again when it starts
from the file; this module lets the Python side read those bindings, for
example to give a card-data boot the save identity of its BIOS build.
"""
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re

MAGIC = b'PCEBOOT1'
VERSION = 1
_DIGEST = re.compile(rb'[0-9a-f]{64}')


@dataclass(frozen=True)
class BootStateHeader:
    bios_sha256: str
    card_data_sha256: str
    disc_sha256: str  # Empty when captured without a disc.
    pc: int
    mpr: tuple
    ticks: int


def read_header(path) -> BootStateHeader:
    data = Path(path).read_bytes()
    if len(data) < len(MAGIC) + 64 or not data.startswith(MAGIC):
        raise ValueError('not a boot state file')
    body, digest = data[:-64], data[-64:]
    if not _DIGEST.fullmatch(digest) or hashlib.sha256(body).hexdigest().encode() != digest:
        raise ValueError('boot state is damaged (digest mismatch)')
    at = len(MAGIC)

    def take(size):
        nonlocal at
        if len(body) - at < size:
            raise ValueError('boot state is truncated')
        at += size
        return body[at - size:at]

    def number(size):
        return int.from_bytes(take(size), 'little')

    def text():
        value = take(number(2))
        if value and not _DIGEST.fullmatch(value):
            raise ValueError('boot state has an invalid digest field')
        return value.decode('ascii')

    if number(4) != VERSION:
        raise ValueError('unsupported boot state version')
    bios, card_data, disc = text(), text(), text()
    if not bios or not card_data:
        raise ValueError('boot state has an invalid digest field')
    pc, mpr, ticks = number(2), tuple(take(8)), number(8)
    if number(8) != len(body) - at:
        raise ValueError('boot state core size is invalid')
    return BootStateHeader(bios, card_data, disc, pc, mpr, ticks)
