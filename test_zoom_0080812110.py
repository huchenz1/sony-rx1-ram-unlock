"""Paired RAW+JPEG zoom tests. All pages are generated in memory; no USB or Sony files."""

import hashlib
import io
import struct
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import rx1_ram_unlock as rx


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Ram:
    """Small, discontiguous pages with physical and kernel-virtual views."""

    def __init__(self):
        self.data = {rx.PGD_0080812110: bytearray(0x4000)}
        self.tables = {}
        self.phys = {}
        self.writes = []

    def add(self, va, data):
        if va >> 20 not in self.tables:
            table = 0x85000000 + len(self.tables) * 4096
            self.tables[va >> 20] = table
            self.data[table] = bytearray(1024)
            struct.pack_into("<I", self.data[rx.PGD_0080812110], (va >> 20) * 4, table | 1)
        pa = 0x81000000 + len(self.phys) * 8192
        self.phys[va] = pa
        ptes = self.data[self.tables[va >> 20]]
        struct.pack_into("<I", ptes, ((va >> 12) & 255) * 4, pa | 2)
        self.data[pa] = bytearray(data)

    def readMemory(self, addr, size):
        if addr >= 0xC0000000:
            addr -= 0x40000000
        pos = addr & 4095
        return bytes(self.data[addr - pos][pos:pos + size])

    def writeMemory(self, addr, data):
        if addr % 4 or len(data) != 4:
            raise AssertionError("unexpected write extent")
        self.writes.append((addr, data))
        pos = addr & 4095
        self.data[addr - pos][pos:pos + 4] = data

    def snapshot(self):
        return {k: bytes(v) for k, v in self.data.items()}


class ZoomTests(unittest.TestCase):
    def setUp(self):
        self.cam = Ram()
        headers = {}
        for name, va in (("libObj.so", rx.LIBOBJ_VA), ("libMWF.so", rx.LIBMWF_VA), ("libSysDef.so", rx.LIBSYSDEF_VA)):
            header = (b"\x7fELF" + name.encode()).ljust(4096, b"\0")
            self.cam.add(va, header)
            headers[name] = digest(header)

        # Derive synthetic fingerprints independently in unshifted file coordinates.
        lib = bytearray(0xCF7000)
        fingerprints, tails = {}, {}
        for module, page in rx.PAGE_FINGERPRINTS:
            words = [w for w in rx.ALL_PATCHES if w.module == module and w.file_off & ~4095 == page]
            va = words[0].va & ~4095
            obj = module == "libObj.so"
            raw = bytearray(4096)
            masked = bytearray(4096)
            masked[0] = raw[0] = 17
            for w in words:
                struct.pack_into("<I", raw, w.file_off - page - (304 if obj else 0), w.stock)
            self.cam.add(va, raw)
            if obj:
                lib[page - 304:page] = b"P" * 304
                lib[page:page + 4096] = raw
                tails[page] = digest(masked[:3792])
                masked = b"P" * 304 + masked[:3792]
            fingerprints[module, page] = digest(masked)

        self.lib = bytes(lib)
        refs = patch.multiple(rx, OBJ_SHA256_0080812110=digest(self.lib), HEADER_SHA256_0080812110=headers,
                              PAGE_FINGERPRINTS=fingerprints, LIBOBJ_SHIFT_TAIL_FINGERPRINTS=tails)
        refs.start()
        self.addCleanup(refs.stop)
        self.layout = rx.ZoomLayout0080812110(self.lib)

    def zoom(self, mode):
        with redirect_stdout(io.StringIO()):
            rc = rx.run_feature_patches(self.cam, mode, rx.PGD_0080812110, {"teleconverter", "ciz"},
                                        zoom_layout=self.layout)
        self.assertEqual(rc, 0)

    def test_round_trip(self):
        before = self.cam.snapshot()
        self.zoom("dry-run")
        self.assertFalse(self.cam.writes)
        self.zoom("apply")
        self.zoom("status")
        self.zoom("apply")
        self.assertEqual(len(self.cam.writes), 18)
        self.assertEqual(len({pa & ~4095 for pa, _ in self.cam.writes}), 10)
        self.assertEqual(sum(a != b for pa, data in before.items() for a, b in zip(data, self.cam.data[pa])), 23)
        self.zoom("restore")
        self.assertEqual(self.cam.snapshot(), before)

    def test_wrong_reference(self):
        with self.assertRaisesRegex(SystemExit, "libObj.so"):
            rx.ZoomLayout0080812110(b"unrecognized")

    def test_plan_changed(self):
        with patch.object(rx, "ZOOM_PLAN_SHA256", "wrong"), self.assertRaisesRegex(SystemExit, "zoom plan"):
            self.zoom("apply")
        self.assertFalse(self.cam.writes)

    def test_truncated_table(self):
        self.cam.data[rx.PGD_0080812110].pop()
        with self.assertRaisesRegex(SystemExit, "first-level page table"):
            self.zoom("apply")
        self.assertFalse(self.cam.writes)

    def test_both_fingerprints_required_with_unmapped_prefix(self):
        for table, key in ((rx.LIBOBJ_SHIFT_TAIL_FINGERPRINTS, 0xCF3000),
                           (rx.PAGE_FINGERPRINTS, ("libObj.so", 0xCF3000))):
            with self.subTest(key=key), patch.dict(table, {key: "wrong"}):
                with self.assertRaisesRegex(SystemExit, "SHA-256 mismatch"):
                    self.zoom("apply")
                self.assertFalse(self.cam.writes)

    def test_reject_before_writing(self):
        for va, pos in ((rx.LIBMWF_VA, 200), (rx.LIBOBJ_VA + 0xCF6000, 4095),
                        (rx.LIBOBJ_VA + 0xCF3000, 0x9D0), (rx.LIBSYSDEF_VA + 0x64000, 32)):
            page = self.cam.data[self.cam.phys[va]]
            page[pos] ^= 1
            with self.subTest(va=hex(va)), self.assertRaises(SystemExit):
                self.zoom("apply")
            self.assertFalse(self.cam.writes)
            page[pos] ^= 1

    def test_mapped_prefix_must_agree(self):
        va = rx.LIBOBJ_VA + 0xCF2000
        self.cam.add(va, self.lib[0xCF2000:0xCF3000])
        self.zoom("dry-run")
        self.cam.data[self.cam.phys[va]][-1] ^= 1
        with self.assertRaisesRegex(SystemExit, "prefix"):
            self.zoom("apply")
        self.assertFalse(self.cam.writes)

    def test_no_extra_legacy_write(self):
        guard = next(w for w in rx.ALL_PATCHES if w.legacy_cleanup_only)
        page = self.cam.data[self.cam.phys[guard.va & ~4095]]
        struct.pack_into("<I", page, guard.va & 4095, guard.patched)
        with self.assertRaisesRegex(SystemExit, "legacy"):
            self.zoom("apply")
        self.assertFalse(self.cam.writes)

    def test_alias_mismatch_before_write(self):
        read = self.cam.readMemory

        def inconsistent(addr, size):
            return bytes(size) if addr >= 0xC0000000 else read(addr, size)

        self.cam.readMemory = inconsistent
        with self.assertRaisesRegex(SystemExit, "alias mismatch"):
            self.zoom("apply")
        self.assertFalse(self.cam.writes)

    def test_mapping_changed_before_write(self):
        va = rx.LIBOBJ_VA + 0xCF3000
        read = self.cam.readMemory

        def remap(addr, size):
            data = read(addr, size)
            if addr == self.cam.phys[va] and size == 4096:
                ptes = self.cam.data[self.cam.tables[va >> 20]]
                struct.pack_into("<I", ptes, ((va >> 12) & 255) * 4, 0)
            return data

        self.cam.readMemory = remap
        with self.assertRaisesRegex(SystemExit, "mapping changed"):
            self.zoom("apply")
        self.assertFalse(self.cam.writes)

    def test_unselected_byte_changed_during_writes(self):
        write = self.cam.writeMemory

        def corrupt(addr, data):
            write(addr, data)
            self.cam.data[addr & ~4095][-1] = 42

        self.cam.writeMemory = corrupt
        with self.assertRaisesRegex(SystemExit, "unstable RAM page"):
            self.zoom("apply")

    def test_upstream_auto_detection_without_reference(self):
        for pgd in rx.KNOWN_PGD_CANDIDATES[:2]:
            self.cam.data[pgd] = bytearray(0x4000)
        before = self.cam.snapshot()
        with redirect_stdout(io.StringIO()):
            for mode in ("apply", "restore"):
                rx.run_feature_patches(self.cam, mode, rx.DEFAULT_PGD_PHYS, {"teleconverter"})
        self.assertEqual(len(self.cam.writes), 24)
        self.assertEqual(self.cam.snapshot(), before)

    def test_upstream_unshifted_layout(self):
        self.cam.data[rx.DEFAULT_PGD_PHYS] = self.cam.data[rx.PGD_0080812110]
        for page in (0xCF3000, 0xCF6000):
            pa = self.cam.phys[rx.LIBOBJ_VA + page]
            self.cam.data[pa] = bytearray(self.lib[page - 304:page + 3792])
        before = self.cam.snapshot()
        with redirect_stdout(io.StringIO()):
            for mode in ("apply", "restore"):
                rx.run_feature_patches(self.cam, mode, rx.DEFAULT_PGD_PHYS, {"teleconverter", "ciz"})
        self.assertEqual(len(self.cam.writes), 36)
        self.assertEqual(self.cam.snapshot(), before)

    def test_stop_on_first_failed_write(self):
        self.cam.writeMemory = lambda addr, data: self.cam.writes.append((addr, data))
        with self.assertRaisesRegex(SystemExit, "word readback mismatch"):
            self.zoom("apply")
        self.assertEqual(len(self.cam.writes), 1)

    def test_cli_scope_before_usb(self):
        for flags in ("--feature teleconverter,ciz", "--apply --feature teleconverter",
                      "--restore --feature ciz", "--dry-run --feature all",
                      "--apply --feature teleconverter,ciz --rename-fl",
                      "--apply --feature teleconverter,ciz --pgd 0x82400000"):
            argv = ["rx1", "--layout-0080812110", "missing.so", *flags.split()]
            err = io.StringIO()
            with self.subTest(flags=flags), patch.object(sys, "argv", argv), redirect_stderr(err):
                with self.assertRaises(SystemExit):
                    rx.main()
                self.assertNotIn("expected the original", err.getvalue())
