"""Offline --rename-fl regression tests using synthetic pages only."""

import hashlib
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import rx1_ram_unlock as rx


class UxcMappingTests(unittest.TestCase):
    def setUp(self):
        self.mapping = {0x448C8000: 0x81000000, 0x448CA000: 0x81002000, 0x448CB000: 0x81003000}
        self.pgd = Mock()
        self.pgd.va2pa.side_effect = lambda va: (self.mapping.get(va), 0)
        self.cam = Mock()
        self.cam.readMemory.side_effect = self.read
        self.cam.writeMemory.side_effect = self.write
        self.pages = {0x81000000: b"uxc\x07", 0x82000000: b"data"}
        self.hashes = {}
        for offset in rx.UXC_ZH_PAGES:
            page = bytearray(rx.PAGE_SIZE)
            page[0] = offset >> 12
            self.hashes[offset] = hashlib.sha256(page).hexdigest()
            for _, entry_page, pos, stock, _ in rx.UXC_ZH_FL_RENAMES:
                if entry_page == offset:
                    page[pos:pos + len(stock)] = stock
            self.pages[0x81000000 + offset] = page

    def read(self, addr, size):
        if addr >= 0xC0000000:
            addr -= 0x40000000
        pos = addr % rx.PAGE_SIZE
        return bytes(self.pages[addr - pos][pos:pos + size])

    def write(self, addr, data):
        pos = addr % rx.PAGE_SIZE
        self.pages[addr - pos][pos:pos + len(data)] = data

    def rename(self, mode):
        resolver = patch.object(rx, "resolve_im_pgd", return_value=(self.pgd, rx.DEFAULT_PGD_PHYS))
        with resolver, patch.object(rx, "UXC_ZH_PAGES", self.hashes), redirect_stdout(io.StringIO()):
            result = rx.run_uxc_rename(self.cam, mode, rx.DEFAULT_PGD_PHYS, True)
        self.assertEqual(result, 0)

    def test_round_trip(self):
        for base, other in ((0x44498000, 0x448C8000), (0x448C8000, 0x44498000)):
            with self.subTest(base=hex(base)):
                self.mapping = {base + off: 0x81000000 + off for off in (0, 0x2000, 0x3000)}
                self.mapping[other] = 0x82000000  # mapped, but unrelated data
                original = {pa: bytes(page) for pa, page in self.pages.items()}
                self.cam.writeMemory.reset_mock()
                self.rename("dry-run")
                self.cam.writeMemory.assert_not_called()
                self.rename("apply")
                self.cam.writeMemory.reset_mock()
                self.rename("status")
                self.rename("apply")
                self.cam.writeMemory.assert_not_called()
                for _, off, pos, _, renamed in rx.UXC_ZH_FL_RENAMES:
                    self.assertEqual(self.read(self.mapping[base + off] + pos, len(renamed)), renamed)
                self.rename("restore")
                self.assertEqual(self.pages, original)

    def assert_rejected(self, reason):
        with self.assertRaisesRegex(SystemExit, reason):
            self.rename("apply")
        self.cam.writeMemory.assert_not_called()

    def test_missing_header(self):
        del self.mapping[0x448C8000]
        self.assert_rejected("no UXC header")

    def test_ambiguous_headers(self):
        self.mapping[0x44498000] = 0x81000000
        self.assert_rejected("ambiguous")

    def test_short_read_despite_valid_other_header(self):
        self.mapping[0x44498000] = 0x82000000
        self.pages[0x82000000] = b""
        self.assert_rejected("incomplete UXC header")

    def test_missing_second_page(self):
        del self.mapping[0x448CB000]
        self.assert_rejected("unmapped")

    def test_corrupt_second_page(self):
        self.pages[0x81003000][-1] ^= 1
        self.assert_rejected("SHA-256 mismatch")

    def test_unknown_label_inside_mask(self):
        self.pages[0x81003000][0x364] ^= 1
        self.assert_rejected("unexpected UXC string")
