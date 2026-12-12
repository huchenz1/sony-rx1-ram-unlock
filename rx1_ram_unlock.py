#!/usr/bin/env python3
"""Sony DSC-RX1 (Firmware 1.00) RAM-Only Feature Unlocker.

Pure-data, volatile RAM-only customization tool for Sony DSC-RX1 v1.00 via
Sony-PMCA-RE `senser` MemoryDump:
  - Zero executable code modified (100% pure-data tables)
  - Zero flash writes (100% volatile RAM only)
  - Pulling the battery (~10s) or running --restore restores 100% stock firmware
  - Pure RAW mode retains its stock inhibits

Supported RAW+JPEG pure-data features (--feature):
  - teleconverter       (12 words): Smart Teleconverter 1.4x / 2x in RAW+JPEG
  - picture-effect      (14 words): All 11 single-frame Picture Effects in RAW+JPEG
                                    (multi-frame HDR Painting & Rich-tone Mono stay locked)
  - picture-effect-core (12 words): 9 core DMM-0x01 single-frame Picture Effects only
  - ciz                 (12 words): Clear Image Zoom 2x & Digital Zoom 4x in RAW+JPEG (incl. Zoom key feat 0x402)
  - soft-skin           ( 3 words): Soft Skin Effect in RAW+JPEG
  - all                 (35 words): teleconverter + picture-effect + ciz + soft-skin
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
from typing import Dict, List, Optional, Sequence, Set, Tuple

PAGE_SIZE = 0x1000
DEFAULT_PGD_PHYS = 0x82BE2000

LIBOBJ_VA = 0x40044000
LIBMWF_VA = 0x411E0000
LIBSYSDEF_VA = 0x41BC8000
AV_SETTINGS_BASE = 0xC3A025A4


@dataclass(frozen=True)
class PatchWord:
    label: str
    features: Tuple[str, ...]
    module: str
    file_off: int
    va: int
    stock: int
    patched: int
    legacy_cleanup_only: bool = False


PAGE_FINGERPRINTS: Dict[Tuple[str, int], str] = {
    ("libObj.so",    0xCF3000): "1beffd1fbfb048a95b4d1173a4289b93955a597f91597ee1536520517d87b7eb",
    ("libObj.so",    0xCF6000): "8bedfb2e6062b4079533c95c9fbb160e8d972531acbf0babc8f04bf760c8a489",
    ("libSysDef.so", 0x029000): "5de73c954675a5d192b8fb949147c582fad1845ec572ce9f0bed73d864bd174e",
    ("libSysDef.so", 0x02A000): "859a56beab0e632156d41d4c2567816c9e478df220da74890d3e0fb24c46f936",
    ("libSysDef.so", 0x044000): "126797e7d0eb03c22a2a44cec844b2cd1fcbef6e66b47d04b2ce3f47851f483a",
    ("libSysDef.so", 0x045000): "68698b4daf02f7c16d96b06ecb127e32575af5b6da78783a2fbb303fdfc13c00",
    ("libSysDef.so", 0x04F000): "7e172cfac69b3ee598fcba297084d27ab3639b6163205feab871007f59b28df8",
    ("libSysDef.so", 0x050000): "0934ab37dff535b084500c99f24fc34f40c394347892a54c8eeb2fd3b89b73c9",
    ("libSysDef.so", 0x052000): "608d5e2ae90f50a4e8633358f70f5411729fce23c84fcd15f8f2bd215897b9a7",
    ("libSysDef.so", 0x057000): "3335bd57a9bda10c6757228630136ee1a6e9764086046a65965f42fcf1c69529",
    ("libSysDef.so", 0x058000): "afce7fa581a1bf48c0deca015c5ff4a6dca3285d346eb3964f795d53e670f5e0",
    ("libSysDef.so", 0x059000): "e3d4ba7c716b3f1abcafc04bcd3d052f3b14df4ce3009c4d8342878e2396317a",
    ("libSysDef.so", 0x05C000): "e93304fdfa1c69ef9d73c87723979a01c7d9b40b1d84fad62beece295bd8ea51",
}

ALL_PATCHES: List[PatchWord] = [
    # Smart Teleconverter (clean 12 words; removed misclassified feat 0x384 Rich-tone Mono)
    PatchWord("libSysDef feat 0x157 (EZoom gate)",       ("teleconverter", "ciz"), "libSysDef.so", 0x029E3C, LIBSYSDEF_VA + 0x031E3C, 0x00000038, 0x00000028),
    PatchWord("libSysDef feat 0x159 (CIZ 0x5b)",         ("teleconverter", "ciz"), "libSysDef.so", 0x02A074, LIBSYSDEF_VA + 0x032074, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x15a (DZoom 0x5c)",       ("teleconverter", "ciz"), "libSysDef.so", 0x02A190, LIBSYSDEF_VA + 0x032190, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x15b (SZoom 0x5d)",       ("teleconverter",), "libSysDef.so", 0x02A2AC, LIBSYSDEF_VA + 0x0322AC, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x2dd (EZoom UI)",         ("teleconverter", "ciz"), "libSysDef.so", 0x044EE4, LIBSYSDEF_VA + 0x04CEE4, 0x00009818, 0x00009808),
    PatchWord("libSysDef feat 0x38a (SmartTele)",        ("teleconverter",), "libSysDef.so", 0x050ED0, LIBSYSDEF_VA + 0x058ED0, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x432 (Smart 1.4x)",       ("teleconverter",), "libSysDef.so", 0x05C930, LIBSYSDEF_VA + 0x064930, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x433 (Smart 2.0x)",       ("teleconverter",), "libSysDef.so", 0x05CA4C, LIBSYSDEF_VA + 0x064A4C, 0x00800018, 0x00800008),
    PatchWord("libObj fn3(0x9798) parent 0x957b",        ("teleconverter",), "libObj.so",    0xCF6C5C, LIBOBJ_VA + 0xCF6C5C,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x9798",         ("teleconverter",), "libObj.so",    0xCF3B00, LIBOBJ_VA + 0xCF3B00,    0x00009798, 0x0000957A),
    PatchWord("libObj fn3(0x9533) parent 0x957b",        ("teleconverter", "ciz"), "libObj.so",    0xCF6CF8, LIBOBJ_VA + 0xCF6CF8,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x9533",         ("teleconverter", "ciz"), "libObj.so",    0xCF3B04, LIBOBJ_VA + 0xCF3B04,    0x00009533, 0x0000957A),

    # Picture Effect (12w core DMM-0x01 + 2w heavy single-frame DMM-0x11 = 14w; multi-frame 0x383/0x384 stay locked)
    PatchWord("libSysDef feat 0x379 (PE main gate)",     ("picture-effect", "picture-effect-core"), "libSysDef.so", 0x04FBF4, LIBSYSDEF_VA + 0x057BF4, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x37b (Toy Camera)",       ("picture-effect", "picture-effect-core"), "libSysDef.so", 0x04FE2C, LIBSYSDEF_VA + 0x057E2C, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x37c (Pop Color)",        ("picture-effect", "picture-effect-core"), "libSysDef.so", 0x04FF48, LIBSYSDEF_VA + 0x057F48, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x37d (Posterization)",    ("picture-effect", "picture-effect-core"), "libSysDef.so", 0x050064, LIBSYSDEF_VA + 0x058064, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x37e (Retro Photo)",      ("picture-effect", "picture-effect-core"), "libSysDef.so", 0x050180, LIBSYSDEF_VA + 0x058180, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x37f (Soft High-key)",    ("picture-effect", "picture-effect-core"), "libSysDef.so", 0x05029C, LIBSYSDEF_VA + 0x05829C, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x380 (Partial Color)",    ("picture-effect", "picture-effect-core"), "libSysDef.so", 0x0503B8, LIBSYSDEF_VA + 0x0583B8, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x381 (HighContrastMono)", ("picture-effect", "picture-effect-core"), "libSysDef.so", 0x0504D4, LIBSYSDEF_VA + 0x0584D4, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x382 (Soft Focus)",       ("picture-effect", "picture-effect-core"), "libSysDef.so", 0x0505F0, LIBSYSDEF_VA + 0x0585F0, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x385 (Miniature)",        ("picture-effect", "picture-effect-core"), "libSysDef.so", 0x050944, LIBSYSDEF_VA + 0x058944, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x3e8 (Watercolor)",       ("picture-effect",),                       "libSysDef.so", 0x057718, LIBSYSDEF_VA + 0x05F718, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x3e9 (Illustration)",     ("picture-effect",),                       "libSysDef.so", 0x057834, LIBSYSDEF_VA + 0x05F834, 0x00800018, 0x00800008),
    PatchWord("libObj fn3(0x9754) parent 0x957b",        ("picture-effect", "picture-effect-core"), "libObj.so",    0xCF6B1C, LIBOBJ_VA + 0xCF6B1C,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x9754",         ("picture-effect", "picture-effect-core"), "libObj.so",    0xCF3AF4, LIBOBJ_VA + 0xCF3AF4,    0x00009754, 0x0000957A),

    # Clear Image Zoom & Digital Zoom (+6w over teleconverter)
    PatchWord("libSysDef feat 0x39e (SuperRes gate)",    ("ciz",),       "libSysDef.so", 0x052500, LIBSYSDEF_VA + 0x05A500, 0x00000038, 0x00000028),
    PatchWord("libSysDef feat 0x3fd (Zoom key gate 1)",  ("ciz",),       "libSysDef.so", 0x058E64, LIBSYSDEF_VA + 0x060E64, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x3fe (Zoom key gate 2)",  ("ciz",),       "libSysDef.so", 0x058F80, LIBSYSDEF_VA + 0x060F80, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x402 (Zoom UI precheck)", ("ciz",),       "libSysDef.so", 0x0593F0, LIBSYSDEF_VA + 0x0613F0, 0x00000018, 0x00000008),
    PatchWord("libObj fn3(0x9789) parent 0x957b",        ("ciz",),       "libObj.so",    0xCF6D10, LIBOBJ_VA + 0xCF6D10,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x9789",         ("ciz",),       "libObj.so",    0xCF3B08, LIBOBJ_VA + 0xCF3B08,    0x00009789, 0x0000957A),
    # Soft Skin Effect (3w)
    PatchWord("libSysDef feat 0x2de (Soft Skin)",        ("soft-skin",), "libSysDef.so", 0x045000, LIBSYSDEF_VA + 0x04D000, 0x00009818, 0x00009808),
    PatchWord("libObj fn3(0x963c) parent 0x957b",        ("soft-skin",), "libObj.so",    0xCF6DD8, LIBOBJ_VA + 0xCF6DD8,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x963c",         ("soft-skin",), "libObj.so",    0xCF3B0C, LIBOBJ_VA + 0xCF3B0C,    0x0000963C, 0x0000957A),
    PatchWord("libSysDef feat 0x384 (RichToneMono guard)", (), "libSysDef.so", 0x050828, LIBSYSDEF_VA + 0x058828, 0x00800018, 0x00800008, legacy_cleanup_only=True),
]

VALID_FEATURES = ("teleconverter", "picture-effect", "picture-effect-core", "ciz", "soft-skin", "all")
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


def read_aligned(cam, addr: int, size: int) -> bytes:
    """Read memory using a 16-byte-aligned start and 16-byte-multiple size."""
    start = addr & ~0xF
    end = (addr + size + 0xF) & ~0xF
    buf = cam.readMemory(start, end - start)
    return buf[addr - start : addr - start + size]


def read_u32(cam, addr: int) -> int:
    return unpack_from("<I", read_aligned(cam, addr, 4), 0)[0]


def parse_features(raw_specs: Sequence[str]) -> Set[str]:
    out: Set[str] = set()
    for spec in raw_specs:
        for tok in spec.split(","):
            tok = tok.strip().lower()
            if not tok:
                continue
            if tok not in VALID_FEATURES:
                raise SystemExit(f"ERROR: unknown feature '{tok}'. Valid: {', '.join(VALID_FEATURES)}")
            if tok == "all":
                out.update(("teleconverter", "picture-effect", "ciz", "soft-skin"))
            else:
                out.add(tok)
    return out


def run_feature_patches(cam, mode: str, pgd_phys: int, selected_features: Set[str]) -> int:
    """Verify & apply/restore pure-data libSysDef.so / libObj.so feature words."""
    if not selected_features:
        print("Skipping libSysDef.so / libObj.so feature patches (--feature none).", flush=True)
        return 0

    selected_words = [pw for pw in ALL_PATCHES if not pw.legacy_cleanup_only and any(f in selected_features for f in pw.features)]
    selected_set = {(pw.module, pw.file_off) for pw in selected_words}
    touched_page_keys = {(pw.module, pw.file_off & ~(PAGE_SIZE - 1)) for pw in selected_words}

    # Include ALL known PatchWords that live on any touched 4 KiB page so masked SHA-256 is invariant
    # across any combination of enabled features (including legacy v1.0 feat 0x384 guard).
    page_all_words: Dict[Tuple[str, int], List[PatchWord]] = {}
    for pw in ALL_PATCHES:
        pk = (pw.module, pw.file_off & ~(PAGE_SIZE - 1))
        if pk in touched_page_keys:
            page_all_words.setdefault(pk, []).append(pw)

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

    # Resolve physical addresses for all words on touched pages
    word_pa: Dict[Tuple[str, int], int] = {}
    page_pa_map: Dict[Tuple[str, int], int] = {}
    for pk, words in sorted(page_all_words.items()):
        for pw in words:
            pa, pte = pgd.va2pa(pw.va)
            if pa is None:
                raise SystemExit(f"ABORT: {pw.label} VA {pw.va:#x} is unmapped (pte={pte:#x}). Nothing written.")
            if (pa & 0xFFF) != (pw.file_off & 0xFFF):
                raise SystemExit(
                    f"ABORT: page-offset mismatch for {pw.label}: PA {pa:#x} vs file_off {pw.file_off:#x}. Nothing written."
                )
            word_pa[(pw.module, pw.file_off)] = pa
            ppa = pa & ~(PAGE_SIZE - 1)
            if pk in page_pa_map and page_pa_map[pk] != ppa:
                raise SystemExit(f"ABORT: inconsistent PA mapping within page {pk}. Nothing written.")
            page_pa_map[pk] = ppa

    # Cryptographic 4 KiB masked SHA-256 verification for every touched page
    print(
        f"\nVerifying {len(touched_page_keys)} unique 4 KiB RAM pages against stock SHA-256 fingerprints "
        f"(features: {', '.join(sorted(selected_features))}) ...",
        flush=True,
    )
    cur_values: Dict[Tuple[str, int], int] = {}
    for pk in sorted(touched_page_keys):
        mod, file_page = pk
        page_pa = page_pa_map[pk]
        expected_sha = PAGE_FINGERPRINTS[pk]
        live = bytearray(cam.readMemory(page_pa, PAGE_SIZE))

        for pw in page_all_words[pk]:
            off = pw.file_off & 0xFFF
            cur = unpack_from("<I", live, off)[0]
            cur_values[(pw.module, pw.file_off)] = cur
            if cur not in (pw.stock, pw.patched):
                raise SystemExit(
                    f"ABORT: unexpected word {cur:#010x} at PA {word_pa[(pw.module, pw.file_off)]:#010x} ({pw.label}); "
                    f"expected stock {pw.stock:#010x} or patched {pw.patched:#010x}. Nothing written."
                )
            live[off:off + 4] = b"\x00\x00\x00\x00"

        actual_sha = hashlib.sha256(live).hexdigest()
        if actual_sha != expected_sha:
            raise SystemExit(
                f"ABORT: 4 KiB page SHA-256 mismatch at PA {page_pa:#010x} ({mod} +{file_page:#x})!\n"
                f"  expected: {expected_sha}\n"
                f"  actual:   {actual_sha}\n"
                "Refusing to write (firmware version or memory mapping differs). Nothing was written."
            )
        print(f"  OK  {mod:12s} page +{file_page:#08x} @ PA {page_pa:#010x} (sha256 {actual_sha[:16]}...)", flush=True)

    # Build write plan for selected words (+ auto-heal legacy v1.0 feat 0x384 back to stock if needed)
    print(f"\nSelected target words ({len(selected_words)} words):", flush=True)
    plan: List[Tuple[PatchWord, int, int]] = []
    verify_list: List[Tuple[PatchWord, int, int]] = []
    n_stock = 0
    n_patched = 0

    for pw in selected_words:
        key = (pw.module, pw.file_off)
        pa = word_pa[key]
        cur = cur_values[key]
        if cur == pw.stock:
            state = "STOCK"
            n_stock += 1
        else:
            state = "PATCHED"
            n_patched += 1
        print(f"  [{state:7s}] {pw.label:38s} PA={pa:#010x} cur={cur:#010x} (stock={pw.stock:#010x}, patched={pw.patched:#010x})", flush=True)
        want = pw.stock if mode == "restore" else pw.patched
        verify_list.append((pw, pa, want))
        if mode in ("apply", "dry-run") and cur != pw.patched:
            plan.append((pw, pa, pw.patched))
        elif mode == "restore" and cur != pw.stock:
            plan.append((pw, pa, pw.stock))

    # Check legacy v1.0 cleanup guard on page 0x050000 if that page was inspected
    for pw in ALL_PATCHES:
        if pw.legacy_cleanup_only and (pw.module, pw.file_off) in cur_values:
            key = (pw.module, pw.file_off)
            pa = word_pa[key]
            cur = cur_values[key]
            if cur != pw.stock:
                print(
                    f"  [LEGACY ] {pw.label:38s} PA={pa:#010x} cur={cur:#010x} -> will auto-restore to stock {pw.stock:#010x}",
                    flush=True,
                )
                verify_list.append((pw, pa, pw.stock))
                if mode in ("apply", "dry-run", "restore"):
                    plan.append((pw, pa, pw.stock))

    print(f"\nFeature summary: {n_patched}/{len(selected_words)} patched, {n_stock}/{len(selected_words)} stock.", flush=True)

    if mode == "status":
        return 0
    if mode == "dry-run":
        print(f"Dry run complete (features): would write {len(plan)} word(s). Nothing was modified.", flush=True)
        return 0
    if not plan:
        print(f"Features already in target state ({mode}); nothing to write.", flush=True)
        return 0

    print(f"\nWriting {len(plan)} pure-data word(s) to volatile RAM ({mode}) ...", flush=True)
    for pw, pa, val in plan:
        cam.writeMemory(pa, pack("<I", val))
        print(f"  wrote {val:#010x} @ PA {pa:#010x} ({pw.label})", flush=True)

    print("\nVerifying physical (0x8...) and kernel-virtual (0xC...) readback:", flush=True)
    mismatches = 0
    for pw, pa, want in verify_list:
        vp = read_u32(cam, pa)
        kv = pa - 0x80000000 + 0xC0000000
        vk = read_u32(cam, kv)
        ok = (vp == want) and (vk == want)
        if not ok:
            mismatches += 1
        print(
            f"  {'OK  ' if ok else 'FAIL'} {pw.label:38s} phys={vp:#010x} kvirt={vk:#010x} (want={want:#010x})",
            flush=True,
        )

    if mismatches:
        raise SystemExit(f"ERROR: {mismatches} feature readback mismatch(es)! Pull the camera battery to restore stock state.")
    print(f"\nSUCCESS (features): all {len(verify_list)} words verified ({mode}).", flush=True)
    return 0


def print_av_cam_summary(cam) -> None:
    """Read-only diagnostic printout of live av-cam.bin shooting parameters."""
    try:
        av = read_aligned(cam, AV_SETTINGS_BASE, 0x420)
        req_w, req_h = unpack_from("<HH", av, 0x28)
        size_sel = unpack_from("<I", av, 0x2C)[0]
        fmt = unpack_from("<I", av, 0x40)[0]
        pe = unpack_from("<I", av, 0x98)[0]
        ez_mode, ez_int, ez_frac = unpack_from("<IBB", av, 0x3BC)
        st_ratio = unpack_from("<I", av, 0x408)[0]
        st_cnt = av[0x40C]
        fmt_name = {0: "JPEG", 1: "RAW", 2: "RAW+JPEG"}.get(fmt, f"unknown({fmt})")
        size_name = {0: "L", 1: "M", 2: "S"}.get(size_sel, str(size_sel))
        pe_names = {
            0: "OFF", 1: "ToyCamera", 2: "PopColor", 3: "Posterization", 4: "RetroPhoto",
            5: "SoftHighKey", 6: "PartialColor", 7: "HighContrastMono", 8: "SoftFocus",
            9: "HDRPainting", 10: "RichToneMono", 11: "Miniature", 12: "Watercolor", 13: "Illustration",
        }
        pe_name = pe_names.get(pe, f"unknown({pe})")
        print(
            f"\nLive av-cam.bin state: format={fmt_name}, size={size_name} ({req_w}x{req_h}), "
            f"PictureEffect={pe_name}({pe}), 0x4015 EZoom=({ez_mode}, {ez_int}.{ez_frac:02d}x), "
            f"0x40b9 SmartTele={st_ratio}% (cnt={st_cnt})",
            flush=True,
        )
    except Exception as exc:
        print(f"\nNote: skipped av-cam.bin readout ({exc})", flush=True)


def verify_and_run(cam, mode: str, pgd_phys: int, selected_features: Set[str]) -> int:
    rc = run_feature_patches(cam, mode, pgd_phys, selected_features)
    print_av_cam_summary(cam)
    return rc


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
    parser = argparse.ArgumentParser(description="RAM-only RAW+JPEG feature unlocker for Sony DSC-RX1 (firmware 1.00).")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true", help="Apply selected RAM patch(es) (default).")
    action.add_argument("--restore", action="store_true", help="Restore selected RAM patch(es) to stock.")
    action.add_argument("--dry-run", action="store_true", help="Verify all SHA-256 fingerprints without writing.")
    action.add_argument("--status", action="store_true", help="Read-only inspection of patch & av-cam state.")
    parser.add_argument("--feature", action="append", help=f"Comma-separated or repeatable feature(s): {', '.join(VALID_FEATURES)}.")
    parser.add_argument("--pmca-dir", help="Path to Sony-PMCA-RE repository (or set PMCA_DIR env var).")
    parser.add_argument("--driver", default="libusb", choices=("libusb", "auto", "native"), help="PMCA USB driver (default: libusb).")
    parser.add_argument("--pgd", type=lambda x: int(x, 0), default=DEFAULT_PGD_PHYS, help="im.elf PGD physical address (default: 0x82be2000).")
    parser.add_argument("--offline", type=Path, help="Run --status or --dry-run offline against an 88 MB RAM dump.")
    args = parser.parse_args()

    mode = "restore" if args.restore else ("dry-run" if args.dry_run else ("status" if args.status else "apply"))
    selected_features = parse_features(args.feature if args.feature is not None else ["teleconverter"])
    if args.offline:
        if mode not in ("status", "dry-run"):
            raise SystemExit("ERROR: --offline only supports --status and --dry-run.")
        return verify_and_run(OfflineCam(args.offline), mode, args.pgd, selected_features)

    find_pmca(args.pmca_dir)
    try:
        drv_ctx, listDevices, (SonyMscExtCmdDevice, SonySenserAuthDevice, SonySenserCamera, SonySenserDevice) = open_live_camera(args.driver)
    except ImportError as exc:
        raise SystemExit(f"ERROR: could not import Sony-PMCA-RE ({exc}).")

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
            raise SystemExit("No Sony camera found.")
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
            rc = verify_and_run(SonySenserCamera(device), mode, args.pgd, selected_features)
        finally:
            auth.stop()
        print("Camera exited service mode. You may now unplug USB (keep power ON) and shoot.", flush=True)
        return rc


if __name__ == "__main__":
    raise SystemExit(main())
