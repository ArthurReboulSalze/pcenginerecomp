"""Card data: the System Card banks the firmware replacements still read (#129).

Every System Card routine a consumer calls can be replaced, but the
replacements read some card data through the bus: the interrupt vectors, a few
small tables, the PSG driver's tables and the font that ``ex_getfnt`` copies.
This module extracts exactly those banks from the player's own hashed BIOS at
build time into a private asset, so a run needs the BIOS file only to build.
No card byte is part of the toolkit: this file lists bank numbers and the
digest of the card the replacements were verified against, nothing else.

Command line::

    python -m pcerecomp.card_data BIOS NEW_CARD_DATA

writes the asset (refusing an existing file) and prints its ``[card_data]``
descriptor entry as JSON.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

# Kept equal to card_data_banks in runtime/include/pce/firmware_services.hpp.
# Bank 0: interrupt vectors, pad masks ($E51D), the ex_getfnt row table ($F297),
# ex_colorcmd's read stub ($E5F0), version bytes ($FEDB). Bank 2: the PSG
# driver's tables. Banks 8-31: the 16x16 (from bank 8) and 12x12 (from bank 24)
# fonts. The highest glyphs run past the card into its mirror at $20-$26, which
# reads banks 0-6, so those are included; only bank 7 is never read as data.
CARD_DATA_BANKS = tuple(range(0, 7)) + tuple(range(8, 32))
BANK_BYTES = 8192
CARD_DATA_SIZE = len(CARD_DATA_BANKS) * BANK_BYTES
BIOS_SIZE = 262144
# The card the replacements were verified against, call by call: the USA Super
# System Card 3.0. Another card's bank layout is not assumed.
VERIFIED_CARDS = {
    "super-3.0": "cadac2725711b3c442bcf237b02f5a5210c96f17625c35fa58f009e0ed39e4db",
}


def card_data_bytes(bios: bytes, *, card: str = "super-3.0", verified=None) -> bytes:
    """The card-data banks of ``bios`` in asset order, after checking its identity."""
    verified = VERIFIED_CARDS if verified is None else verified
    if card not in verified:
        raise ValueError(f"no verified card named {card!r}")
    if len(bios) != BIOS_SIZE:
        raise ValueError("System Card ROM must be a raw 256 KiB image")
    digest = hashlib.sha256(bios).hexdigest()
    if digest != verified[card]:
        raise ValueError(f"System Card ROM {digest} is not the {card} card the replacements were verified against")
    return b"".join(bios[bank * BANK_BYTES:(bank + 1) * BANK_BYTES] for bank in CARD_DATA_BANKS)


def extract(bios_path, out_path, *, card: str = "super-3.0") -> dict:
    """Write the asset to the new file ``out_path``; return its descriptor entry."""
    data = card_data_bytes(Path(bios_path).read_bytes(), card=card)
    with Path(out_path).open("xb") as out:  # Never replace an existing asset.
        out.write(data)
    return {"path": str(out_path), "sha256": hashlib.sha256(data).hexdigest(), "card": card,
            "banks": list(CARD_DATA_BANKS)}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print("usage: python -m pcerecomp.card_data BIOS NEW_CARD_DATA", file=sys.stderr)
        return 2
    try:
        print(json.dumps(extract(argv[0], argv[1]), indent=1))
    except (OSError, ValueError) as error:
        print(f"card data: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
