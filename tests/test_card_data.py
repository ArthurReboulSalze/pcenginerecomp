"""Card-data extraction (#129) on an authored stand-in card; no card bytes."""
import hashlib
from pathlib import Path
import re
import tempfile
import unittest

from pcerecomp import card_data

ROOT = Path(__file__).resolve().parents[1]


def authored_card():
    """256 KiB whose every byte names its own bank, so bank order is visible."""
    return b''.join(bytes([bank]) * card_data.BANK_BYTES for bank in range(32))


class CardDataTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.card = authored_card()
        self.verified = {'super-3.0': hashlib.sha256(self.card).hexdigest()}

    def test_banks_match_the_runtime_list_and_come_out_in_order(self):
        header = (ROOT/'runtime/include/pce/firmware_services.hpp').read_text(encoding='utf-8')
        listed = re.search(r'card_data_banks\{([^}]*)\}', header).group(1)
        self.assertEqual(tuple(int(x) for x in re.findall(r'\d+', listed)), card_data.CARD_DATA_BANKS)
        data = card_data.card_data_bytes(self.card, verified=self.verified)
        self.assertEqual(len(data), card_data.CARD_DATA_SIZE)
        self.assertEqual([data[i*card_data.BANK_BYTES] for i in range(len(card_data.CARD_DATA_BANKS))],
                         list(card_data.CARD_DATA_BANKS))
        self.assertNotIn(1, data); self.assertNotIn(7, data)  # Code-only banks stay out.

    def test_only_the_verified_card_is_accepted(self):
        for bios, card in ((self.card[:-1], 'super-3.0'), (bytes(len(self.card)), 'super-3.0'), (self.card, 'standard-2.0')):
            with self.subTest(size=len(bios), card=card), self.assertRaises(ValueError):
                card_data.card_data_bytes(bios, card=card, verified=self.verified)
        # The real digest is fixed; the authored card is not that card.
        with self.assertRaises(ValueError):
            card_data.card_data_bytes(self.card)

    def test_extract_writes_a_new_file_and_never_replaces_one(self):
        bios, out = self.root/'card.pce', self.root/'card-data.bin'
        bios.write_bytes(self.card)
        original = card_data.VERIFIED_CARDS
        card_data.VERIFIED_CARDS = self.verified  # The authored card stands in for the real one.
        self.addCleanup(setattr, card_data, 'VERIFIED_CARDS', original)
        entry = card_data.extract(bios, out)
        data = card_data.card_data_bytes(self.card)
        self.assertEqual(out.read_bytes(), data)
        self.assertEqual(entry['sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual(entry['banks'], list(card_data.CARD_DATA_BANKS))
        self.assertEqual(card_data.main([str(bios), str(out)]), 1)  # Exists: refused, untouched.
        self.assertEqual(out.read_bytes(), data)
        self.assertEqual(card_data.main([str(bios)]), 2)

if __name__ == '__main__':
    unittest.main()
