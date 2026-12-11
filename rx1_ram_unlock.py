#!/usr/bin/env python3
"""Sony DSC-RX1 (Firmware 1.00) RAM-Only Smart Teleconverter RAW+JPEG Unlocker.

Enables Smart Teleconverter (1.4x / 2x) in RAW+JPEG mode on Sony DSC-RX1 v1.00
by patching 15 pure-data 32-bit words in live RAM via Sony-PMCA-RE senser MemoryDump:
  - Zero executable code modified
  - Zero flash writes (100% volatile RAM only)
  - Pulling the battery (~10s) or running --restore restores 100% stock firmware
  - Pure RAW mode retains its stock inhibit

Safety verification (no Sony firmware files required):
  1. Resolves every target virtual address dynamically through im.elf's live ARM L1/L2 page table.
  2. Verifies ELF magic headers at libSysDef.so, libMWF.so, and libObj.so.
  3. Reads all 7 target 4 KiB physical pages, masks only the target 32-bit words to zero,
     and verifies each full 4 KiB page against its exact stock SHA-256 fingerprint before
     writing a single byte.
  4. Verifies every target word matches either its exact stock or patched value, and reads
     back both physical (0x8...) and kernel-virtual (0xC...) views after writing.

Prerequisites:
  - Sony DSC-RX1 on firmware 1.00 (USB Connection set to Mass Storage)
  - Sony-PMCA-RE (https://github.com/ma1co/Sony-PMCA-RE) + pyusb / libusb
  - Root/sudo on macOS (or udev rules on Linux) for libusb access

Usage:
  sudo python3 rx1_ram_unlock.py --status
  sudo python3 rx1_ram_unlock.py --dry-run
  sudo python3 rx1_ram_unlock.py --apply
  sudo python3 rx1_ram_unlock.py --restore
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from struct import pack, unpack_from
from typing import Dict, List, Optional, Tuple

PAGE_SIZE = 0x1000
DEFAULT_PGD_PHYS = 0x82BE2000

# Fixed ELF load bases in im.elf on DSC-RX1 firmware 1.00
LIBOBJ_VA = 0x40044000
LIBMWF_VA = 0x411E0000
LIBSYSDEF_VA = 0x41BC8000

# Live av-cam.bin settings block (mapped in kernel virtual space)
AV_SETTINGS_BASE = 0xC3A025A4


@dataclass(frozen=True)
class PatchWord:
    label: str
    module: str
    file_off: int
    va: int
    stock: int
    patched: int


@dataclass(frozen=True)
class PageSpec:
    module: str
    file_page: int
    masked_sha256: str


# Exact 4 KiB page SHA-256 fingerprints for DSC-RX1 firmware 1.00
# (computed over the stock 4096-byte page with only the target patch words zeroed).
PAGE_FINGERPRINTS: Dict[Tuple[str, int], str] = {
    ("libSysDef.so", 0x029000): "5de73c954675a5d192b8fb949147c582fad1845ec572ce9f0bed73d864bd174e",
    ("libSysDef.so", 0x02A000): "859a56beab0e632156d41d4c2567816c9e478df220da74890d3e0fb24c46f936",
    ("libSysDef.so", 0x044000): "126797e7d0eb03c22a2a44cec844b2cd1fcbef6e66b47d04b2ce3f47851f483a",
    ("libSysDef.so", 0x050000): "1e9b20e202779a57cfb862a1698c8589cb98294252ea29ff9c18363f36ed745d",
    ("libSysDef.so", 0x05C000): "e93304fdfa1c69ef9d73c87723979a01c7d9b40b1d84fad62beece295bd8ea51",
    ("libObj.so",    0xCF3000): "76dc549412a99d7e574bd0a037be900a397b8aa2a05a97e549aaee63456c15d2",
    ("libObj.so",    0xCF6000): "d39d16f8b7d17b1fa1755048ad42abaafb3807a9ac01e3df899869819e6bb756",
}

# 15 pure-data 32-bit patch words:
#   - 9 words in libSysDef.so (.data DefInh::sm_refTbl, VA bias +0x8000):
#     Clears ONLY factor 0x644 (RAW+JPEG); RAW-only factor 0x643 stays intact.
#   - 6 words in libObj.so (.rodata ObjCamera parameter conflict tables):
#     Unlinks 0x957b (STILL_FILE_FORMAT) <-> 0x9798 (DIRECT_SMART_EZOOM_MODE),
#     0x9754 (EZOOM_MODE), and 0x9533 (EZOOM_TYPE -> ExeDirectZoom 0x4015).
PATCHES: List[PatchWord] = [
    PatchWord("libSysDef feat 0x157 (EZoom gate)", "libSysDef.so", 0x029E3C, LIBSYSDEF_VA + 0x031E3C, 0x00000038, 0x00000028),
    PatchWord("libSysDef feat 0x159 (CIZ 0x5b)",   "libSysDef.so", 0x02A074, LIBSYSDEF_VA + 0x032074, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x15a (DZoom 0x5c)", "libSysDef.so", 0x02A190, LIBSYSDEF_VA + 0x032190, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x15b (SZoom 0x5d)", "libSysDef.so", 0x02A2AC, LIBSYSDEF_VA + 0x0322AC, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x2dd (EZoom UI)",   "libSysDef.so", 0x044EE4, LIBSYSDEF_VA + 0x04CEE4, 0x00009818, 0x00009808),
    PatchWord("libSysDef feat 0x384 (EZoom mode)", "libSysDef.so", 0x050828, LIBSYSDEF_VA + 0x058828, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x38a (SmartTele)",  "libSysDef.so", 0x050ED0, LIBSYSDEF_VA + 0x058ED0, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x432 (Smart 1.4x)", "libSysDef.so", 0x05C930, LIBSYSDEF_VA + 0x064930, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x433 (Smart 2.0x)", "libSysDef.so", 0x05CA4C, LIBSYSDEF_VA + 0x064A4C, 0x00800018, 0x00800008),
    PatchWord("libObj fn3(0x9798) parent 0x957b",  "libObj.so",    0xCF6C5C, LIBOBJ_VA + 0xCF6C5C,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x9798",   "libObj.so",    0xCF3B00, LIBOBJ_VA + 0xCF3B00,    0x00009798, 0x0000957A),
    PatchWord("libObj fn3(0x9754) parent 0x957b",  "libObj.so",    0xCF6B1C, LIBOBJ_VA + 0xCF6B1C,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x9754",   "libObj.so",    0xCF3AF4, LIBOBJ_VA + 0xCF3AF4,    0x00009754, 0x0000957A),
    PatchWord("libObj fn3(0x9533) parent 0x957b",  "libObj.so",    0xCF6CF8, LIBOBJ_VA + 0xCF6CF8,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x9533",   "libObj.so",    0xCF3B04, LIBOBJ_VA + 0xCF3B04,    0x00009533, 0x0000957A),
]


class OfflineCam:
    """Read-only adapter over a flat RAM dump starting at physical 0x80000000."""

    def __init__(self, path: Path, base: int = 0x80000000):
        self.data = path.read_bytes()
        self.base = base

    def readMemory(self, addr: int, size: int) -> bytes:
        if addr >= 0xC0000000:
            addr = addr - 0xC0000000 + 0x80000000
        off = addr - self.base
        if off < 0 or off + size > len(self.data):
            raise ValueError(f"Out-of-bounds offline read {addr:#x}+{size:#x}")
        return self.data[off:off + size]

    def writeMemory(self, addr: int, data: bytes) -> None:
        raise RuntimeError("OfflineCam is read-only")


class ArmPgdWalker:
    """Walks a 32-bit ARMv6/v7 short-descriptor L1/L2 page table."""

    def __init__(self, cam, pgd_phys: int):
        self.cam = cam
        self.pgd_phys = pgd_phys
        self.pgd = cam.readMemory(pgd_phys, 0x4000)
        self.l2_cache: Dict[int, bytes] = {}

    def va2pa(self, va: int) -> Tuple[Optional[int], int]:
        l1 = unpack_from("<I", self.pgd, (va >> 20) * 4)[0]
        kind = l1 & 3
        if kind == 2:  # 1 MiB section
            return (l1 & 0xFFF00000) | (va & 0xFFFFF), l1
        if kind == 1:  # Coarse page table (1 KiB L2)
            l2_base = l1 & 0xFFFFFC00
            if l2_base not in self.l2_cache:
                self.l2_cache[l2_base] = self.cam.readMemory(l2_base, 0x400)
            pte = unpack_from("<I", self.l2_cache[l2_base], ((va >> 12) & 0xFF) * 4)[0]
            if pte & 2:  # 4 KiB small page
                return (pte & 0xFFFFF000) | (va & 0xFFF), pte
            return None, pte
        return None, l1

    def read_va(self, va: int, size: int) -> bytes:
        out = bytearray()
        cur, rem = va, size
        while rem > 0:
            pa, pte = self.va2pa(cur)
            if pa is None:
                raise RuntimeError(f"Unmapped VA {cur:#x} (pte={pte:#x})")
            chunk = min(rem, PAGE_SIZE - (cur & (PAGE_SIZE - 1)))
            out.extend(self.cam.readMemory(pa, chunk))
            cur += chunk
            rem -= chunk
        return bytes(out)


def find_pmca(explicit: Optional[str]) -> None:
    """Add Sony-PMCA-RE to sys.path if not already importable."""
    candidates: List[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    if "PMCA_DIR" in os.environ:
        candidates.append(Path(os.environ["PMCA_DIR"]))
    here = Path(__file__).resolve().parent
    for rel in ("Sony-PMCA-RE", "Sony-PMCA-RE-0.18", "../Sony-PMCA-RE", "../Sony-PMCA-RE-0.18"):
        candidates.append((here / rel).resolve())
    for c in candidates:
        if (c / "pmca").is_dir():
            sys.path.insert(0, str(c))
            return


def read_u32(cam, addr: int) -> int:
    aligned = addr & ~0xF
    buf = cam.readMemory(aligned, 0x10)
    return unpack_from("<I", buf, addr - aligned)[0]


def verify_and_run(cam, mode: str, pgd_phys: int) -> int:
    print(f"Checking im.elf ARM page table @ {pgd_phys:#010x} ...", flush=True)
    pgd = ArmPgdWalker(cam, pgd_phys)
    for name, va in (("libObj.so", LIBOBJ_VA), ("libMWF.so", LIBMWF_VA), ("libSysDef.so", LIBSYSDEF_VA)):
        hdr = pgd.read_va(va, 4)
        pa, _ = pgd.va2pa(va)
        if hdr != b"\x7fELF":
            raise SystemExit(
                f"ABORT: {name} @ {va:#010x} did not start with ELF header (got {hdr!r}).\n"
                "This tool is strictly for Sony DSC-RX1 firmware 1.00. Nothing was written."
            )
        print(f"  {name:14s} VA {va:#010x} -> PA {pa:#010x} (ELF OK)", flush=True)

    # Resolve all 15 target words and group by physical 4 KiB page
    resolved: List[Tuple[PatchWord, int]] = []
    pages_by_pa: Dict[int, List[Tuple[PatchWord, int]]] = {}
    for pw in PATCHES:
        pa, pte = pgd.va2pa(pw.va)
        if pa is None:
            raise SystemExit(f"ABORT: {pw.label} VA {pw.va:#x} is unmapped (pte={pte:#x}). Nothing written.")
        if (pa & 0xFFF) != (pw.file_off & 0xFFF):
            raise SystemExit(
                f"ABORT: page-offset mismatch for {pw.label}: PA {pa:#x} vs file_off {pw.file_off:#x}. Nothing written."
            )
        resolved.append((pw, pa))
        pages_by_pa.setdefault(pa & ~(PAGE_SIZE - 1), []).append((pw, pa))

    # Cryptographic 4 KiB masked SHA-256 verification for every touched page
    print(f"\nVerifying {len(pages_by_pa)} unique 4 KiB RAM pages against stock SHA-256 fingerprints ...", flush=True)
    cur_values: Dict[int, int] = {}
    for page_pa, items in sorted(pages_by_pa.items()):
        first = items[0][0]
        file_page = first.file_off & ~(PAGE_SIZE - 1)
        expected_sha = PAGE_FINGERPRINTS[(first.module, file_page)]

        live = bytearray(cam.readMemory(page_pa, PAGE_SIZE))
        for pw, pa in items:
            off = pa - page_pa
            cur_values[pa] = unpack_from("<I", live, off)[0]
            pack_into_zero = b"\x00\x00\x00\x00"
            live[off:off + 4] = pack_into_zero

        actual_sha = hashlib.sha256(live).hexdigest()
        if actual_sha != expected_sha:
            raise SystemExit(
                f"ABORT: 4 KiB page SHA-256 mismatch at PA {page_pa:#010x} ({first.module} +{file_page:#x})!\n"
                f"  expected: {expected_sha}\n"
                f"  actual:   {actual_sha}\n"
                "Refusing to write (firmware version or memory mapping differs). Nothing was written."
            )
        print(f"  OK  {first.module:12s} page +{file_page:#08x} @ PA {page_pa:#010x} (sha256 {actual_sha[:16]}...)", flush=True)

    # Report per-word state and build write plan
    print("\nTarget word states:", flush=True)
    plan: List[Tuple[PatchWord, int, int]] = []
    n_stock = 0
    n_patched = 0
    for pw, pa in resolved:
        cur = cur_values[pa]
        if cur == pw.stock:
            state = "STOCK"
            n_stock += 1
        elif cur == pw.patched:
            state = "PATCHED"
            n_patched += 1
        else:
            raise SystemExit(
                f"ABORT: unexpected word {cur:#010x} at PA {pa:#010x} ({pw.label}); "
                f"expected stock {pw.stock:#010x} or patched {pw.patched:#010x}. Nothing written."
            )
        print(f"  [{state:7s}] {pw.label:34s} PA={pa:#010x} cur={cur:#010x} (stock={pw.stock:#010x}, patched={pw.patched:#010x})", flush=True)

        if mode in ("apply", "dry-run") and cur != pw.patched:
            plan.append((pw, pa, pw.patched))
        elif mode == "restore" and cur != pw.stock:
            plan.append((pw, pa, pw.stock))

    # Optional read-only av-cam.bin state summary
    try:
        av = cam.readMemory(AV_SETTINGS_BASE, 0x420)
        req_w, req_h = unpack_from("<HH", av, 0x28)
        size_sel = unpack_from("<I", av, 0x2C)[0]
        fmt = unpack_from("<I", av, 0x40)[0]
        ez_mode, ez_int, ez_frac = unpack_from("<IBB", av, 0x3BC)
        st_ratio = unpack_from("<I", av, 0x408)[0]
        st_cnt = av[0x40C]
        fmt_name = {0: "JPEG", 1: "RAW", 2: "RAW+JPEG"}.get(fmt, f"unknown({fmt})")
        size_name = {0: "L", 1: "M", 2: "S"}.get(size_sel, str(size_sel))
        print(
            f"\nLive av-cam.bin state: format={fmt_name}, size={size_name} ({req_w}x{req_h}), "
            f"0x4015 EZoom=({ez_mode}, {ez_int}.{ez_frac:02d}x), 0x40b9 SmartTele={st_ratio}% (cnt={st_cnt})",
            flush=True,
        )
    except Exception as exc:
        print(f"\nNote: skipped av-cam.bin readout ({exc})", flush=True)

    print(f"\nSummary: {n_patched}/{len(PATCHES)} patched, {n_stock}/{len(PATCHES)} stock.", flush=True)

    if mode == "status":
        return 0
    if mode == "dry-run":
        print(f"Dry run complete: would write {len(plan)} word(s). Nothing was modified.", flush=True)
        return 0

    if not plan:
        print(f"Already in target state ({mode}); nothing to write.", flush=True)
        return 0

    print(f"\nWriting {len(plan)} word(s) to volatile RAM ({mode}) ...", flush=True)
    for pw, pa, val in plan:
        cam.writeMemory(pa, pack("<I", val))
        print(f"  wrote {val:#010x} @ PA {pa:#010x} ({pw.label})", flush=True)

    print("\nVerifying physical (0x8...) and kernel-virtual (0xC...) readback:", flush=True)
    mismatches = 0
    for pw, pa in resolved:
        want = pw.stock if mode == "restore" else pw.patched
        vp = read_u32(cam, pa)
        kv = pa - 0x80000000 + 0xC0000000
        vk = read_u32(cam, kv)
        ok = (vp == want) and (vk == want)
        if not ok:
            mismatches += 1
        print(
            f"  {'OK  ' if ok else 'FAIL'} {pw.label:34s} phys={vp:#010x} kvirt={vk:#010x} (want={want:#010x})",
            flush=True,
        )

    if mismatches:
        raise SystemExit(f"ERROR: {mismatches} readback mismatch(es)! Pull the camera battery to restore stock state.")
    print(f"\nSUCCESS: all {len(PATCHES)} words verified ({mode}).", flush=True)
    return 0


def open_live_camera(driver_name: str):
    from pmca.commands.usb import importDriver, listDevices
    from pmca.usb.sony import (
        SonyMscExtCmdDevice,
        SonySenserAuthDevice,
        SonySenserCamera,
        SonySenserDevice,
    )

    drv_arg = None if driver_name == "auto" else driver_name
    return importDriver(drv_arg), listDevices, (SonyMscExtCmdDevice, SonySenserAuthDevice, SonySenserCamera, SonySenserDevice)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="RAM-only Smart Teleconverter RAW+JPEG unlock for Sony DSC-RX1 (firmware 1.00)."
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true", help="Apply the 15-word RAM patch (default).")
    action.add_argument("--restore", action="store_true", help="Restore all 15 words back to stock.")
    action.add_argument("--dry-run", action="store_true", help="Verify all 4 KiB page SHA-256 hashes without writing.")
    action.add_argument("--status", action="store_true", help="Read-only inspection of patch & av-cam state.")
    parser.add_argument("--pmca-dir", help="Path to Sony-PMCA-RE repository (or set PMCA_DIR env var).")
    parser.add_argument("--driver", default="libusb", choices=("libusb", "auto", "native"), help="PMCA USB driver (default: libusb).")
    parser.add_argument("--pgd", type=lambda x: int(x, 0), default=DEFAULT_PGD_PHYS, help="im.elf PGD physical address (default: 0x82be2000).")
    parser.add_argument("--offline", type=Path, help="Run --status or --dry-run offline against an 88 MB RAM dump.")
    args = parser.parse_args()

    if args.restore:
        mode = "restore"
    elif args.dry_run:
        mode = "dry-run"
    elif args.status:
        mode = "status"
    else:
        mode = "apply"

    if args.offline:
        if mode not in ("status", "dry-run"):
            raise SystemExit("ERROR: --offline only supports --status and --dry-run.")
        return verify_and_run(OfflineCam(args.offline), mode, args.pgd)

    find_pmca(args.pmca_dir)
    try:
        drv_ctx, listDevices, (SonyMscExtCmdDevice, SonySenserAuthDevice, SonySenserCamera, SonySenserDevice) = open_live_camera(args.driver)
    except ImportError as exc:
        raise SystemExit(
            f"ERROR: could not import Sony-PMCA-RE ({exc}).\n"
            "Clone https://github.com/ma1co/Sony-PMCA-RE and pass --pmca-dir /path/to/Sony-PMCA-RE (or set PMCA_DIR)."
        )

    with drv_ctx as driver:
        device = None
        for _ in range(20):
            try:
                devs = list(listDevices(driver, True))
                if len(devs) == 1:
                    device = devs[0]
                    break
            except Exception:
                pass
            time.sleep(1)

        if device is None:
            raise SystemExit(
                "No Sony camera found.\n"
                "Check: 1) USB Connection = Mass Storage, 2) run with sudo on macOS, "
                "3) unplug/replug USB cable (keep camera on) between consecutive runs."
            )

        if isinstance(device, SonyMscExtCmdDevice):
            auth = SonySenserAuthDevice(device.driver)
            auth.start()
            auth.authenticate()
            device = None
            for _ in range(20):
                time.sleep(0.5)
                try:
                    devs = list(listDevices(driver, True))
                    if len(devs) == 1 and isinstance(devs[0], SonySenserDevice):
                        device = devs[0]
                        break
                except Exception:
                    pass

        if not isinstance(device, SonySenserDevice):
            raise SystemExit(f"Camera did not enter senser service mode (got {type(device).__name__}).")

        auth = SonySenserAuthDevice(device.driver)
        auth.start()
        auth.authenticate()
        try:
            rc = verify_and_run(SonySenserCamera(device), mode, args.pgd)
        finally:
            auth.stop()
        print("Camera exited service mode. You may now unplug USB (keep power ON) and shoot.", flush=True)
        return rc


if __name__ == "__main__":
    raise SystemExit(main())
