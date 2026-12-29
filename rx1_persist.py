#!/usr/bin/env python3
"""Battery-pull persistent unlock & color tool for Sony DSC-RX1 (firmware 1.00).

Hardware-verified Two-Phase Zero-Blind-Flight Append-Only Copy-on-Write (CoW) TPZL
and Backup.bin (bkup) persistence via Sony-PMCA-RE UpdaterShell (nflasha1):

  Route A (Very Low Risk — Color Science Only):
    --backup-colors-only --apply|--restore|--status
    Writes A7M5-fitted FL / FL2 / FL3 (v2) to unprotected Backup.bin properties
    0x00030001 & 0x00030008 via Sony's official kernel Backup_write + Backup_sync_all.
    Never modifies nflasha8, nflasha3, bootloader, or WBI1 directly.

  Route C (Full Persistence — 39-Word RAW+JPEG Unlocks + FL/FL2/FL3 Menu Rename + Colors):
    1. --offline-check --nflasha8 /path/to/nflasha8
       Builds & verifies the full 62 MB TPZL decode + all 14 ext2 file MD5s offline.
    2. --probe --nflasha8 /path/to/nflasha8 [--dump-bootloader ./bootloader]
       100% read-only live UpdaterShell verification of /dev/nflasha8, /dev/nflasha5,
       /dev/dnflasha8 mount, and Backup.bin.
    3. --stage --nflasha8 /path/to/nflasha8 --i-understand-no-button-recovery
       Phase 1: Appends ONLY the 6 modified 64 KiB TPZL entries (145.5 KiB, padded to
       256 KiB = 2x 128 KiB erase blocks) into verified 0xFF slack @ 0x01E00000 (leaving
       all 31.25 MiB of original stock nflasha8 untouched), flips ONLY block 0 (128 KiB)
       TOC with MD5 readback, and touches /setting/updater/mode so Loader2.bin reboots
       STRAIGHT BACK into fresh nflasha1 Updater Mode (never blind-booting nflasha8!).
    4. --verify-and-activate --nflasha8 /path/to/nflasha8 --i-understand-no-button-recovery
       Phase 2: Fresh nflasha1 kernel mounts /dev/dnflasha8 read-only through RX1's real
       CXD4132 hardware LZ77 engine (meno_submit_ldec) and verifies EXACT MD5 on ALL 14
       files (3 patched + all 9 neighbor files in the 6 touched TPZL entries + im.elf +
       bootin.elf). On ANY mismatch, automatically rolls back block 0 stock TOC while
       still safely inside nflasha1. Only when 14/14 pass 100%, confirms Backup.bin
       FL/FL2/FL3 v2 and drops WBI1 (512B zeros @ /dev/nflasha5 sector 0, exact Sony
       __wbi_drop()) to trigger a clean cold boot and automatic WBI1 rebuild.
    5. --restore --nflasha8 /path/to/nflasha8
       Restores 100% bit-exact stock block 0 TOC (128 KiB) + stock Backup.bin + drops WBI1.

WARNING:
  Decompilation of DSC-RX1 v1.00 EXBL Loader2.bin (Ver 31.32.00) proves that RX1 has NO
  physical button combination to force Updater Mode (boot_is_updater checks only motherboard
  strap register 0xF3060000 and /setting/updater/mode). Ensure battery > 50% and stable USB
  before running --stage or --verify-and-activate. Use at your own risk.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import socket
import sys
import threading
import time
from itertools import islice
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from struct import pack, pack_into, unpack_from
from typing import Dict, List, Optional, Tuple

import rx1_ram_unlock as ram_tool

ERASE_BLK = 131072        # 128 KiB OneNAND erase block
APPEND_BASE = 0x01E00000  # 240 * 128 KiB (verified 0xFF slack inside 95 MiB nflasha8)
APPEND_BLKS = 2           # 256 KiB = 262,144 B (actual payload = 148,944 B)
APPEND_SIZE = APPEND_BLKS * ERASE_BLK
TOC_SIZE = ERASE_BLK      # 128 KiB block 0

STOCK_N8_TOC_MD5 = "ebfb7462db400536045d68a675c1dbd7"
STOCK_N8_SLACK_MD5 = "09a1d434dbd7197e7c3af8a7c28ca38b"
BK_STOCK_SHA256 = "7962f1e74acd1e52814c8daa9667a9afffa19a95f777f73a3ee6cd2a2e920fe5"
BK_TARGET_IDS = (0x00030001, 0x00030008)

# All 9 neighbor files sharing TPZL entries [182, 236, 237, 238, 239, 323] + core boot ELFs
NEIGHBOR_AND_CORE_FILES = [
    "/bin/im.elf",
    "/bin/bootin.elf",
    "/lib/wrapperMeteringMode.so",
    "/lib/CmnViewIroiroConDataMgr.so",
    "/lib/libInfraKikiLogSender.so",
    "/lib/wrapperImageSize.so",
    "/lib/wrapperPanorama3DSize.so",
    "/lib/libInfraMDnsControl.so",
    "/share/app/string_hungarian.uxc",
    "/share/app/viewZoomPb.uxc",
    "/share/app/viewLensRing.uxc",
]


def md5_hex(b: bytes) -> str:
    return hashlib.md5(b).hexdigest()


def sha256_hex(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def add_import_dir(cli_path: Optional[str], env_name: str, defaults: Tuple[str, ...]) -> None:
    candidates = []
    if cli_path:
        candidates.append(Path(cli_path))
    env = os.environ.get(env_name)
    if env:
        candidates.append(Path(env))
    here = Path(__file__).resolve().parent
    for name in defaults:
        candidates.append(here / name)
        candidates.append(here.parent / name)
    for c in candidates:
        if c.is_dir():
            s = str(c)
            if s not in sys.path:
                sys.path.insert(0, s)
            return


def inflate_lz77_4k(stream: io.BytesIO) -> bytes:
    """Self-contained Sony TPZL LZ77 4 KiB chunk decoder (0x0F raw / 0xF0 LZ77)."""
    t_b = stream.read(1)
    if not t_b:
        raise ValueError("Unexpected EOF in TPZL chunk")
    kind = t_b[0]
    if kind == 0x0F:
        stream.read(1)
        ln = unpack_from("<H", stream.read(2), 0)[0]
        return stream.read(ln)
    if kind == 0xF0:
        lengths = (3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 32, 64)
        out = bytearray()
        while True:
            fb = stream.read(1)
            if not fb:
                raise ValueError("Unexpected EOF in LZ77 flags")
            flags = fb[0]
            if flags == 0:
                out.extend(stream.read(8))
                continue
            for i in range(8):
                if (flags >> i) & 1:
                    pair = stream.read(2)
                    l = lengths[pair[0] >> 4]
                    bd = ((pair[0] & 0xF) << 8) | pair[1]
                    if bd == 0:
                        return bytes(out)
                    start = len(out) - bd
                    for k in range(l):
                        out.append(out[start + k])
                else:
                    out.extend(stream.read(1))
    raise ValueError(f"Unknown TPZL chunk type {kind:#x}")


def decode_tpzl_image(n8: bytes) -> bytes:
    """Decode full TPZL partition into raw ext2 image bytes."""
    magic, blog, toff, tlen = unpack_from("<4sIII", n8, 0)
    if magic != b"TPZL" or blog != 16 or toff != 0x18 or tlen != 0x1D90:
        raise SystemExit(f"ABORT: unexpected TPZL header (magic={magic!r}, blog={blog}, toff={toff:#x}, tlen={tlen:#x}).")
    entry_size = 1 << blog
    n_entries = tlen // 8
    out = bytearray(n_entries * entry_size)
    for i in range(n_entries):
        off, ln = unpack_from("<II", n8, toff + i * 8)
        s = io.BytesIO(n8[off : off + ln])
        pos = i * entry_size
        for _ in range(entry_size // 4096):
            dec = inflate_lz77_4k(s)
            if len(dec) != 4096:
                raise SystemExit(f"ABORT: TPZL entry {i} decoded chunk size {len(dec)} != 4096.")
            out[pos : pos + 4096] = dec
            pos += 4096
        rem = s.read()
        if len(rem) > 3 or rem != bytes(len(rem)):
            raise SystemExit(f"ABORT: TPZL entry {i} invalid trailing padding ({rem.hex()}).")
    return bytes(out)


def ext2_locate_file(ext2: bytes, path: str) -> Tuple[List[int], int, bytes]:
    """Read an ext2 regular file and return (data_block_numbers, block_size, file_bytes)."""
    if ext2[0x438:0x43A] != b"\x53\xef":
        raise SystemExit("ABORT: decoded nflasha8 is not a valid ext2 filesystem!")
    block_size = 1024 << unpack_from("<I", ext2, 0x418)[0]
    inodes_per_group = unpack_from("<I", ext2, 0x428)[0]
    inode_size = unpack_from("<H", ext2, 0x458)[0]
    group_desc = max(block_size, 2048)

    def inode_off(num: int) -> int:
        g, idx = divmod(num - 1, inodes_per_group)
        tbl = unpack_from("<I", ext2, group_desc + g * 32 + 8)[0]
        return tbl * block_size + idx * inode_size

    def read_inode(off: int) -> Tuple[List[int], bytes]:
        sz = unpack_from("<I", ext2, off + 4)[0]
        ptrs = unpack_from("<15I", ext2, off + 40)
        needed = (sz + block_size - 1) // block_size

        def walk(ps, depth: int):
            for p in ps:
                if depth == 0:
                    yield p
                elif p:
                    words = unpack_from(f"<{block_size // 4}I", ext2, p * block_size)
                    yield from walk(words, depth - 1)
                else:
                    yield from (0 for _ in range((block_size // 4) ** depth))

        blks = list(ptrs[:12])
        for depth, p in enumerate(ptrs[12:], start=1):
            if len(blks) < needed:
                blks.extend(islice(walk((p,), depth), needed - len(blks)))
        blks = blks[:needed]
        raw = b"".join(ext2[b * block_size : (b + 1) * block_size] if b else bytes(block_size) for b in blks)
        return blks, raw[:sz]

    num = 2
    for comp in path.encode("ascii").strip(b"/").split(b"/"):
        off = inode_off(num)
        if not S_ISDIR(unpack_from("<H", ext2, off)[0]):
            raise SystemExit(f"ABORT: ext2 path component not a directory: {path}")
        _, dir_data = read_inode(off)
        pos = 0
        while pos < len(dir_data):
            ent, rlen, nlen = unpack_from("<IHB", dir_data, pos)
            if ent and dir_data[pos + 8 : pos + 8 + nlen] == comp:
                num = ent
                break
            pos += rlen
        else:
            raise SystemExit(f"ABORT: ext2 file not found: {path}")

    off = inode_off(num)
    if not S_ISREG(unpack_from("<H", ext2, off)[0]):
        raise SystemExit(f"ABORT: ext2 path not a regular file: {path}")
    blks, content = read_inode(off)
    return blks, block_size, content


def build_cow_payloads(nflasha8_path: Path, rename_fl: bool = True) -> dict:
    """Build exact 128 KiB stock/CoW TOC and 256 KiB CoW append payload from user's nflasha8 dump."""
    n8 = nflasha8_path.read_bytes()
    stock_toc_128k = n8[0:TOC_SIZE]
    stock_slack_256k = n8[APPEND_BASE : APPEND_BASE + APPEND_SIZE]
    if md5_hex(stock_toc_128k) != STOCK_N8_TOC_MD5:
        raise SystemExit(
            f"ABORT: input {nflasha8_path} block 0 MD5 mismatch!\n"
            f"  expected DSC-RX1 v1.00 stock: {STOCK_N8_TOC_MD5}\n"
            f"  actual:                       {md5_hex(stock_toc_128k)}"
        )
    if md5_hex(stock_slack_256k) != STOCK_N8_SLACK_MD5 or stock_slack_256k != b"\xff" * APPEND_SIZE:
        raise SystemExit(f"ABORT: input {nflasha8_path} slack @ {APPEND_BASE:#010x} is not clean 0xFF!")

    print(f"Decoding stock TPZL from {nflasha8_path.name} ({len(n8):,} B) ...", flush=True)
    ext2 = decode_tpzl_image(n8)
    _, blog, toff, tlen = unpack_from("<4sIII", n8, 0)
    entry_size = 1 << blog
    n_entries = tlen // 8

    all_feats = ram_tool.parse_features(["all", "auto-framing"])
    words = [pw for pw in ram_tool.ALL_PATCHES if set(pw.features) & all_feats]
    assert len(words) == 39

    target_paths = {
        "libSysDef.so": "/lib/libSysDef.so",
        "libObj.so": "/lib/libObj.so",
        "uxc": "/share/app/string_simplifiedchinese.uxc",
    }
    orig_files: Dict[str, Tuple[List[int], int, bytes]] = {}
    file_changes: Dict[str, bytearray] = {}
    for key, epath in target_paths.items():
        blks, bsz, raw = ext2_locate_file(ext2, epath)
        orig_files[key] = (blks, bsz, raw)
        file_changes[key] = bytearray(raw)

    for pw in words:
        cur = unpack_from("<I", file_changes[pw.module], pw.file_off)[0]
        if cur != pw.stock:
            raise SystemExit(f"ABORT: stock word mismatch for {pw.label} ({cur:#x} != {pw.stock:#x}).")
        file_changes[pw.module][pw.file_off : pw.file_off + 4] = pack("<I", pw.patched)

    if rename_fl:
        uxc_buf = file_changes["uxc"]
        for label, page_off, in_page_off, stock, patched in ram_tool.UXC_ZH_FL_RENAMES:
            foff = page_off + in_page_off
            if bytes(uxc_buf[foff : foff + len(stock)]) != stock:
                raise SystemExit(f"ABORT: stock UXC mismatch for {label}.")
            uxc_buf[foff : foff + len(patched)] = patched

    ext2_changes: Dict[int, int] = {}
    for key, (blks, bsz, orig_bytes) in orig_files.items():
        new_bytes = bytes(file_changes[key])
        for off, (a, b) in enumerate(zip(orig_bytes, new_bytes)):
            if a != b:
                lb, within = divmod(off, bsz)
                img_off = blks[lb] * bsz + within
                assert ext2[img_off] == a
                ext2_changes[img_off] = b

    cow_toc_128k = bytearray(stock_toc_128k)
    cow_append_256k = bytearray(b"\xff" * APPEND_SIZE)
    cursor = 0
    affected = sorted({o // entry_size for o in ext2_changes})

    for idx in affected:
        orig_off, orig_len = unpack_from("<II", n8, toff + idx * 8)
        encoded = n8[orig_off : orig_off + orig_len]
        s = io.BytesIO(encoded)
        new_ent = bytearray()
        start = idx * entry_size
        for bstart in range(start, start + entry_size, 4096):
            c0 = s.tell()
            dec = inflate_lz77_4k(s)
            c1 = s.tell()
            bchg = {o: b for o, b in ext2_changes.items() if bstart <= o < bstart + 4096}
            if bchg:
                ed = bytearray(dec)
                for o, b in bchg.items():
                    ed[o - bstart] = b
                new_ent.extend(pack("<BBH", 0x0F, 0, 4096))
                new_ent.extend(ed)
            else:
                new_ent.extend(encoded[c0:c1])
        new_ent.extend(bytes((-len(new_ent)) % 4))
        if cursor + len(new_ent) > APPEND_SIZE:
            raise SystemExit(f"ABORT: appended CoW payload exceeded {APPEND_SIZE} B!")
        cow_append_256k[cursor : cursor + len(new_ent)] = new_ent
        pack_into("<II", cow_toc_128k, toff + idx * 8, APPEND_BASE + cursor, len(new_ent))
        cursor += len(new_ent)

    expected_md5s: Dict[str, str] = {
        "/lib/libSysDef.so": md5_hex(bytes(file_changes["libSysDef.so"])),
        "/lib/libObj.so": md5_hex(bytes(file_changes["libObj.so"])),
        "/share/app/string_simplifiedchinese.uxc": md5_hex(bytes(file_changes["uxc"])),
    }
    for rel in NEIGHBOR_AND_CORE_FILES:
        _, _, raw = ext2_locate_file(ext2, rel)
        expected_md5s[rel] = md5_hex(raw)

    return {
        "n8": n8,
        "ext2": ext2,
        "ext2_changes": ext2_changes,
        "expected_md5s": expected_md5s,
        "stock_toc_128k": stock_toc_128k,
        "cow_toc_128k": bytes(cow_toc_128k),
        "stock_slack_256k": stock_slack_256k,
        "cow_append_256k": bytes(cow_append_256k),
        "append_used": cursor,
        "affected": affected,
        "n_entries": n_entries,
    }


def build_fl_backup_table(base_tbl: bytes, mode: str) -> bytes:
    if len(base_tbl) != 1536:
        raise SystemExit(f"ABORT: expected 1536B Backup.bin table, got {len(base_tbl)}B.")
    masked = bytearray(base_tbl)
    for sl in ram_tool.COLOR_SLOTS.values():
        masked[sl.mtx_off : sl.mtx_off + 18] = b"\x00" * 18
        masked[sl.hs_still_off : sl.hs_still_off + 24] = b"\x00" * 24
        masked[sl.hs_movie_off : sl.hs_movie_off + 24] = b"\x00" * 24
    masked[0x3EE:0x400] = b"\x00" * 18
    masked[0x2F1] = 0
    masked[0x3D6:0x3D8] = b"\x00" * 2
    masked[0x3DC:0x3DE] = b"\x00" * 2
    want_msha = ram_tool.COLOR_TABLE_MASKED_SHA256["0x00030001"]
    if sha256_hex(bytes(masked)) != want_msha:
        raise SystemExit("ABORT: Backup.bin color table masked SHA-256 mismatch! Nothing written.")
    out = bytearray(base_tbl)
    for skey, pkey in (("sunset", "fl-v2"), ("autumn", "fl2-v2"), ("light", "fl3-v2")):
        sl = ram_tool.COLOR_SLOTS[skey]
        if mode == "restore":
            out[sl.mtx_off : sl.mtx_off + 18] = sl.stock_mtx
            out[sl.hs_still_off : sl.hs_still_off + 24] = sl.stock_hs_still
            out[sl.hs_movie_off : sl.hs_movie_off + 24] = sl.stock_hs_movie
        else:
            pr = ram_tool.COLOR_PRESETS[pkey]
            out[sl.mtx_off : sl.mtx_off + 18] = pr.mtx
            out[sl.hs_still_off : sl.hs_still_off + 24] = pr.hs_still
            out[sl.hs_movie_off : sl.hs_movie_off + 24] = pr.hs_movie
    res = bytes(out)
    stock_awb = ram_tool.AWB_PRESETS["stock"][0] + ram_tool.AWB_PRESETS["stock"][1]
    if mode == "restore" and res[0x3EE:0x400] == stock_awb and res[0x2F1] == 0 and res[0x3D6:0x3D8] == bytes([0x0E, 0x0D]) and sha256_hex(res) != BK_STOCK_SHA256:
        raise SystemExit("ABORT: restored Backup.bin table SHA-256 != stock!")
    return res


def describe_bk_table(buf: bytes) -> str:
    parts = []
    for skey, sl in ram_tool.COLOR_SLOTS.items():
        m_b = buf[sl.mtx_off : sl.mtx_off + 18]
        s_b = buf[sl.hs_still_off : sl.hs_still_off + 24]
        v_b = buf[sl.hs_movie_off : sl.hs_movie_off + 24]
        parts.append(f"{skey}={ram_tool.identify_color_slot(m_b, s_b, v_b, sl)}")
    return ", ".join(parts)


def exec_shell(backend, cmd: str) -> str:
    s1, s2 = socket.socketpair()
    out = bytearray()

    def reader():
        try:
            while True:
                chunk = s2.recv(4096)
                if not chunk:
                    break
                out.extend(chunk)
        finally:
            s2.close()

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    try:
        runner = backend.execCommand(cmd)
        runner(s1)
    finally:
        s1.close()
        t.join(timeout=10)
    return out.decode("utf-8", errors="replace")


def run_offline_check(nflasha8_path: Path, rename_fl: bool) -> int:
    p = build_cow_payloads(nflasha8_path, rename_fl=rename_fl)
    print("=== OFFLINE CO-W TPZL SELF-CHECK ===")
    print(f"  Changed ext2 bytes : {len(p['ext2_changes'])} B (39 words + {len(ram_tool.UXC_ZH_FL_RENAMES) if rename_fl else 0} UXC strings)")
    print(f"  Affected TPZL      : {p['affected']} ({len(p['affected'])} / {p['n_entries']} entries)")
    print(f"  Appended payload   : {p['append_used']:,} B padded to {APPEND_SIZE:,} B @ {APPEND_BASE:#010x}")
    print(f"  stock_toc_128k     : md5={md5_hex(p['stock_toc_128k'])}")
    print(f"  cow_toc_128k       : md5={md5_hex(p['cow_toc_128k'])}")
    print(f"  stock_slack_256k   : md5={md5_hex(p['stock_slack_256k'])}")
    print(f"  cow_append_256k    : md5={md5_hex(p['cow_append_256k'])}")

    cow_n8 = bytearray(p["n8"])
    cow_n8[0:TOC_SIZE] = p["cow_toc_128k"]
    cow_n8[APPEND_BASE : APPEND_BASE + APPEND_SIZE] = p["cow_append_256k"]

    decoded = decode_tpzl_image(bytes(cow_n8))
    expected_ext2 = bytearray(p["ext2"])
    for o, b in p["ext2_changes"].items():
        expected_ext2[o] = b
    if decoded != bytes(expected_ext2):
        raise SystemExit("FAIL: full 62 MB TPZL decode mismatch!")

    for rel, want in sorted(p["expected_md5s"].items()):
        _, _, content = ext2_locate_file(decoded, rel)
        got = md5_hex(content)
        if got != want:
            raise SystemExit(f"FAIL: ext2 MD5 mismatch for {rel}: {got} != {want}")
        print(f"    OK {rel:44s} md5={got}")

    # Verify instant 128 KiB TOC rollback restores 100% original ext2
    cow_n8[0:TOC_SIZE] = p["stock_toc_128k"]
    if decode_tpzl_image(bytes(cow_n8)) != p["ext2"]:
        raise SystemExit("FAIL: 128 KiB TOC rollback mismatch!")
    print("OFFLINE SELF-CHECK PASSED 100% (62 MB TPZL + 14 ext2 files + 128 KiB rollback)!")
    return 0


def run_backup_colors_only(mode: str, driver_name: str, backup_dir: Optional[Path]) -> int:
    from pmca.commands.usb import updaterShellCommand
    from pmca.usb.usbshell import UpdaterShellBackend

    def on_ready(device):
        backend = UpdaterShellBackend(device)
        backend.waitReady()
        try:
            live: Dict[int, bytes] = {}
            for bkid in BK_TARGET_IDS:
                raw = backend.readBackup(bkid)
                _ = build_fl_backup_table(raw, "restore")
                live[bkid] = raw
                print(
                    f"  Backup.bin {bkid:#010x}: {len(raw)}B sha256={sha256_hex(raw)[:16]}... [{describe_bk_table(raw)}]",
                    flush=True,
                )
            if mode == "status":
                print("Status complete (read-only). Nothing written.", flush=True)
                return
            if backup_dir:
                backup_dir.mkdir(parents=True, exist_ok=True)
                ts = time.strftime("%Y%m%d-%H%M%S")
                for bkid, raw in live.items():
                    (backup_dir / f"pre_{mode}_{ts}_{bkid:08x}.bin").write_bytes(raw)
            wrote = False
            targets: Dict[int, bytes] = {}
            for bkid, raw in live.items():
                tgt = build_fl_backup_table(raw, mode)
                targets[bkid] = tgt
                if tgt != raw:
                    backend.writeBackup(bkid, tgt)
                    wrote = True
            if wrote:
                backend.syncBackup()
            for bkid, want in targets.items():
                got = backend.readBackup(bkid)
                if got != want:
                    raise SystemExit(f"ERROR: Backup.bin {bkid:#010x} readback mismatch!")
                print(f"  OK {bkid:#010x}: sha256={sha256_hex(got)[:16]}... [{describe_bk_table(got)}]", flush=True)
            print(f"SUCCESS (Route A Backup.bin {mode}).", flush=True)
        finally:
            backend.exit()

    drv_arg = None if driver_name == "auto" else driver_name
    updaterShellCommand(model="DSC-RX1", driverName=drv_arg, complete=on_ready)
    return 0


def run_backup_tune(
    mode: str,
    driver_name: str,
    backup_dir: Optional[Path],
    awb: Optional[str],
    awb_tint: Optional[str],
    rec_limit: Optional[str],
    nr_grain: Optional[str] = None,
    sharpness_pro: Optional[str] = None,
    lut3d: Optional[str] = None,
    portrait_lut: Optional[str] = None,
    apc_base: Optional[str] = None,
    zoom_sharp: Optional[str] = None,
    high_iso_chroma: Optional[str] = None,
    skin_protect: Optional[str] = None,
    extra_4: bool = False,
    cnr_edge: Optional[str] = None,
    portrait_color: Optional[str] = None,
) -> int:
    """Route A (Backup.bin only, zero nflasha8 touch): persist/restore AWB, tint, rec-limit, NR grain, sharpness, 3D-LUT, & Portrait 2nd 3D-LUT."""
    from pmca.commands.usb import updaterShellCommand
    from pmca.usb.usbshell import UpdaterShellBackend

    def on_ready(device):
        backend = UpdaterShellBackend(device)
        backend.waitReady()
        try:
            print(f"=== Route A Backup.bin Tuning (UpdaterShell nflasha1, mode={mode}) ===", flush=True)
            live: Dict[int, bytes] = {}
            targets: Dict[int, bytes] = {}

            any_explicit = any((awb, awb_tint, rec_limit, nr_grain, sharpness_pro, lut3d, portrait_lut, apc_base, zoom_sharp, high_iso_chroma, skin_protect, extra_4, cnr_edge, portrait_color))
            need_t1 = bool(awb or portrait_lut or high_iso_chroma or extra_4 or portrait_color) or (mode in ("status", "restore") and not any_explicit)
            need_t0 = bool(awb or awb_tint) or (mode in ("status", "restore") and not any_explicit)
            need_rec = bool(rec_limit) or (mode in ("status", "restore") and not any_explicit)
            need_nr = bool(nr_grain or skin_protect) or (mode in ("status", "restore") and not any_explicit)
            need_sharp = bool(sharpness_pro) or (mode in ("status", "restore") and not any_explicit)
            need_lut = bool(lut3d) or (mode in ("status", "restore") and not any_explicit)
            need_plut = bool(portrait_lut) or (mode in ("status", "restore") and not any_explicit)
            need_apc = bool(apc_base) or (mode in ("status", "restore") and not any_explicit)
            need_zsharp = bool(zoom_sharp) or (mode in ("status", "restore") and not any_explicit)
            need_cnr = bool(cnr_edge) or (mode in ("status", "restore") and not any_explicit)

            if need_t1:
                for bkid in BK_TARGET_IDS:
                    raw = backend.readBackup(bkid)
                    if len(raw) != 1536:
                        raise SystemExit(f"ABORT: Backup.bin {bkid:#010x} size {len(raw)} != 1536.")
                    masked = bytearray(raw)
                    for sl in ram_tool.COLOR_SLOTS.values():
                        masked[sl.mtx_off : sl.mtx_off + 18] = b"\x00" * 18
                        masked[sl.hs_still_off : sl.hs_still_off + 24] = b"\x00" * 24
                        masked[sl.hs_movie_off : sl.hs_movie_off + 24] = b"\x00" * 24
                    masked[0x3EE:0x400] = b"\x00" * 18
                    masked[0x2F1] = 0
                    masked[0x3D6:0x3D8] = b"\x00" * 2
                    masked[0x3DC:0x3DE] = b"\x00" * 2
                    if sha256_hex(bytes(masked)) != ram_tool.COLOR_TABLE_MASKED_SHA256["0x00030001"]:
                        raise SystemExit(f"ABORT: Backup.bin {bkid:#010x} masked SHA-256 mismatch! Nothing written.")
                    live[bkid] = raw

            if need_t0:
                raw0 = backend.readBackup(0x00030000)
                if len(raw0) != 1536:
                    raise SystemExit(f"ABORT: Backup.bin 0x00030000 size {len(raw0)} != 1536.")
                if sha256_hex(ram_tool.awb_mask_t0(raw0)) != ram_tool.AWB_T0_MASKED_SHA256:
                    raise SystemExit("ABORT: Backup.bin 0x00030000 masked SHA-256 mismatch! Nothing written.")
                live[0x00030000] = raw0

            if need_rec:
                for bkid in (0x003C0373, 0x003C0374, 0x003C0375):
                    rb = backend.readBackup(bkid)
                    if len(rb) != 1:
                        raise SystemExit(f"ABORT: Backup.bin {bkid:#010x} size {len(rb)} != 1.")
                    live[bkid] = rb

            if need_nr:
                for bkid, masks, msha in (
                    (0x0003001B, ((0xCE, 24),), ram_tool.NR_001B_MSHA),
                    (0x00030010, ((0x0C, 1),), ram_tool.NR_0010_MSHA),
                    (0x00030013, ((0x06, 6),), ram_tool.NR_0013_MSHA),
                ):
                    rb = backend.readBackup(bkid)
                    if len(rb) != 256:
                        raise SystemExit(f"ABORT: Backup.bin {bkid:#010x} size {len(rb)} != 256.")
                    mb = bytearray(rb)
                    for s, ln in masks:
                        mb[s : s + ln] = b"\x00" * ln
                    if sha256_hex(bytes(mb)) != msha:
                        raise SystemExit(f"ABORT: Backup.bin {bkid:#010x} masked SHA-256 mismatch! Nothing written.")
                    live[bkid] = rb

            if need_sharp:
                for bkid, masks, msha in (
                    (0x0003000E, ((0x84, 22), (0xB0, 22), (0xDC, 22), (0xF8, 4)), ram_tool.SHARP_000E_MSHA),
                    (0x00030111, ((0x16, 22), (0x64, 22)), ram_tool.SHARP_0111_MSHA),
                ):
                    rb = backend.readBackup(bkid)
                    if len(rb) != 256:
                        raise SystemExit(f"ABORT: Backup.bin {bkid:#010x} size {len(rb)} != 256.")
                    mb = bytearray(rb)
                    for s, ln in masks:
                        mb[s : s + ln] = b"\x00" * ln
                    if sha256_hex(bytes(mb)) != msha:
                        raise SystemExit(f"ABORT: Backup.bin {bkid:#010x} masked SHA-256 mismatch! Nothing written.")
                    live[bkid] = rb

            if need_lut:
                rb = backend.readBackup(0x00030004)
                cur_lut_key, _ = ram_tool.lut3d_transform(rb, "stock")
                live[0x00030004] = rb
                print(f"  Backup.bin 3D-LUT   : {cur_lut_key}", flush=True)

            if need_apc:
                rb = backend.readBackup(0x0003000C)
                if len(rb) != 256:
                    raise SystemExit(f"ABORT: Backup.bin 0x0003000c size {len(rb)} != 256.")
                mb = bytearray(rb)
                mb[0x86] = 0
                mb[0x8B] = 0
                if sha256_hex(bytes(mb)) != "824a16108d1a3c9bb994db03fe40cb2aed60d857cb8d6ec74bb63eb948a6c9f0":
                    raise SystemExit("ABORT: Backup.bin 0x0003000c masked SHA-256 mismatch! Nothing written.")
                live[0x0003000C] = rb
                print(f"  Backup.bin APC base : V={rb[0x86]} H={rb[0x8B]} (stock=7/7)", flush=True)

            if need_zsharp:
                rb = backend.readBackup(0x0003000F)
                if len(rb) != 256:
                    raise SystemExit(f"ABORT: Backup.bin 0x0003000f size {len(rb)} != 256.")
                mb = bytearray(rb)
                mb[0x62:0x6A] = b"\x00" * 8
                mb[0xE8:0xEE] = b"\x00" * 6
                if sha256_hex(bytes(mb)) != ram_tool.ZOOM_SHARP_000F_MSHA:
                    raise SystemExit("ABORT: Backup.bin 0x0003000f masked SHA-256 mismatch! Nothing written.")
                live[0x0003000F] = rb
                print(f"  Backup.bin ZoomShrp : SPICA={[hex(x) for x in unpack_from('<4H', rb, 0x62)]} Norm={[hex(x) for x in unpack_from('<3H', rb, 0xE8)]}", flush=True)

            if need_plut:
                rb = backend.readBackup(0x00030006)
                cur_plut_key, _ = ram_tool.portrait_lut_transform(rb, "stock")
                live[0x00030006] = rb
                psel = live[0x00030001][0x2F1] if 0x00030001 in live else -1
                print(f"  Backup.bin PortLUT  : {cur_plut_key} (+0x2F1={psel:#04x})", flush=True)

            if need_cnr:
                for bkid, masks, msha in (
                    (0x00030018, ((0x62, 22), (0xFA, 6)), ram_tool.CNR_0018_MSHA),
                    (0x0003001A, ((0x00, 16),), ram_tool.CNR_001A_MSHA),
                    (0x0003004A, ((0x2C, 22), (0x58, 22)), ram_tool.CNR_004A_MSHA),
                ):
                    rb = backend.readBackup(bkid)
                    if len(rb) != 256:
                        raise SystemExit(f"ABORT: Backup.bin {bkid:#010x} size {len(rb)} != 256.")
                    mb = bytearray(rb)
                    for s, ln in masks:
                        mb[s : s + ln] = b"\x00" * ln
                    if sha256_hex(bytes(mb)) != msha:
                        raise SystemExit(f"ABORT: Backup.bin {bkid:#010x} masked SHA-256 mismatch! Nothing written.")
                    live[bkid] = rb
                cur_rg18 = unpack_from("<11H", live[0x00030018], 0x62)
                cur_rg4a = unpack_from("<11H", live[0x0003004A], 0x2C)
                cur_cnr = next((k for k, (ne, le, _) in ram_tool.CNR_EDGE_PRESETS.items() if cur_rg18 == ne and cur_rg4a == le), "custom")
                print(f"  Backup.bin CNR Edge : {cur_cnr} (norm[3200+]={list(cur_rg18[5:])})", flush=True)

            # Report current Backup.bin state
            if 0x00030001 in live and 0x00030000 in live:
                cur_mov = live[0x00030001][0x3EE:0x3F7]
                cur_stl = live[0x00030001][0x3F7:0x400]
                cur_bmax = live[0x00030000][0x1FB]
                cur_awb = next(
                    (k for k, (pm, ps, pb, _) in ram_tool.AWB_PRESETS.items() if cur_mov == pm and cur_stl == ps and cur_bmax == pb),
                    "custom",
                )
                cur_nom = unpack_from("<4H", live[0x00030000], 0x330)
                cur_tint = next(
                    (k for k, (tn, _) in ram_tool.AWB_TINT_PRESETS.items() if cur_nom == tn),
                    "custom",
                )
                print(
                    f"  Backup.bin AWB      : pullin={cur_awb} (B_max={cur_bmax:#04x}), tint={cur_tint} (nom={cur_nom})\n"
                    f"  Backup.bin Colors   : [{describe_bk_table(live[0x00030001])}]",
                    flush=True,
                )
            if 0x003C0373 in live:
                h, m, s = live[0x003C0373][0], live[0x003C0374][0], live[0x003C0375][0]
                print(f"  Backup.bin RecLimit : {h:02d}:{m:02d}:{s:02d}", flush=True)

            if mode == "status":
                print("Status complete (read-only). Nothing written.", flush=True)
                return

            if backup_dir:
                backup_dir.mkdir(parents=True, exist_ok=True)
                ts = time.strftime("%Y%m%d-%H%M%S")
                for bkid, raw in live.items():
                    bp = backup_dir / f"pre_{mode}_{ts}_{bkid:08x}.bin"
                    bp.write_bytes(raw)
                print(f"  Saved {len(live)} pre-write Backup.bin snapshots to {backup_dir}", flush=True)

            # Build targets (strict read-modify-write: preserves FL/FL2/FL3 color slots!)
            eff_awb = "stock" if (mode == "restore" and (awb or not any_explicit)) else awb
            eff_tint = "stock" if (mode == "restore" and (awb_tint or not any_explicit)) else awb_tint
            eff_rec = "stock" if (mode == "restore" and (rec_limit or not any_explicit)) else rec_limit
            eff_nr = "stock" if (mode == "restore" and (nr_grain or not any_explicit)) else nr_grain
            eff_sharp = "stock" if (mode == "restore" and (sharpness_pro or not any_explicit)) else sharpness_pro
            eff_lut = "stock" if (mode == "restore" and (lut3d or not any_explicit)) else lut3d
            eff_plut = "stock" if (mode == "restore" and (portrait_lut or not any_explicit)) else portrait_lut
            eff_apc = "stock" if (mode == "restore" and (apc_base or not any_explicit)) else apc_base
            eff_zsharp = "stock" if (mode == "restore" and (zoom_sharp or not any_explicit)) else zoom_sharp
            eff_hichroma = "stock" if (mode == "restore" and (high_iso_chroma or not any_explicit)) else high_iso_chroma
            eff_skin = "stock" if (mode == "restore" and (skin_protect or not any_explicit)) else skin_protect
            eff_extra4 = extra_4 or (mode == "restore" and not any_explicit)
            eff_cnr = "stock" if (mode == "restore" and (cnr_edge or not any_explicit)) else cnr_edge
            eff_pcolor = "stock" if (mode == "restore" and (portrait_color or not any_explicit)) else portrait_color

            if eff_zsharp:
                wsp, wnm, _ = ram_tool.ZOOM_SHARP_PRESETS[eff_zsharp]
                oz = bytearray(live[0x0003000F])
                oz[0x62:0x6A] = pack("<4H", *wsp)
                oz[0xE8:0xEE] = pack("<3H", *wnm)
                targets[0x0003000F] = bytes(oz)

            if eff_apc:
                oa = bytearray(live[0x0003000C])
                oa[0x86] = oa[0x8B] = ram_tool.APC_LEVELS[eff_apc]
                targets[0x0003000C] = bytes(oa)

            if eff_awb or eff_plut or eff_hichroma or eff_extra4 or eff_pcolor:
                for bkid in BK_TARGET_IDS:
                    out = bytearray(live[bkid])
                    if eff_awb:
                        want_mov, want_stl, _want_bmax, _ = ram_tool.AWB_PRESETS[eff_awb]
                        out[0x3EE:0x3F7] = want_mov
                        out[0x3F7:0x400] = want_stl
                    if eff_plut:
                        out[0x2F1] = ram_tool.PORTRAIT_LUT_PRESETS[eff_plut][2]
                    if eff_hichroma:
                        ws, wl, _ = ram_tool.HIGH_ISO_CHROMA_PRESETS[eff_hichroma]
                        out[0x3D6:0x3D8] = ws
                        out[0x3DC:0x3DE] = wl
                    if eff_extra4:
                        for skey, pkey in (("vivid", "vv2-v2"), ("neutral", "in-v2"), ("clear", "sh-v2"), ("deep", "gr-pos-v2")):
                            sl = ram_tool.COLOR_SLOTS[skey]
                            if mode == "restore":
                                out[sl.mtx_off : sl.mtx_off + 18] = sl.stock_mtx
                                out[sl.hs_still_off : sl.hs_still_off + 24] = sl.stock_hs_still
                                out[sl.hs_movie_off : sl.hs_movie_off + 24] = sl.stock_hs_movie
                            else:
                                pr = ram_tool.COLOR_PRESETS[pkey]
                                out[sl.mtx_off : sl.mtx_off + 18] = pr.mtx
                                out[sl.hs_still_off : sl.hs_still_off + 24] = pr.hs_still
                                out[sl.hs_movie_off : sl.hs_movie_off + 24] = pr.hs_movie
                    if eff_pcolor:
                        sl = ram_tool.COLOR_SLOTS["portrait"]
                        if eff_pcolor == "stock":
                            out[sl.mtx_off : sl.mtx_off + 18] = sl.stock_mtx
                            out[sl.hs_still_off : sl.hs_still_off + 24] = sl.stock_hs_still
                            out[sl.hs_movie_off : sl.hs_movie_off + 24] = sl.stock_hs_movie
                        else:
                            pr = ram_tool.COLOR_PRESETS[eff_pcolor]
                            out[sl.mtx_off : sl.mtx_off + 18] = pr.mtx
                            out[sl.hs_still_off : sl.hs_still_off + 24] = pr.hs_still
                            out[sl.hs_movie_off : sl.hs_movie_off + 24] = pr.hs_movie
                    targets[bkid] = bytes(out)

            if eff_awb or eff_tint:
                out0 = bytearray(live[0x00030000])
                if eff_awb:
                    want_bmax = ram_tool.AWB_PRESETS[eff_awb][2]
                    (want_rmax, want_bmin), (want_f1, want_f2), (want_pr, want_pu1, want_pu2) = ram_tool.awb_t0_extras_for(eff_awb)
                    out0[0x40:0x44] = pack("<2H", *want_pr)
                    out0[0x60:0x64] = pack("<2H", *want_pu1)
                    out0[0x80:0x84] = pack("<2H", *want_pu2)
                    out0[0x1B4:0x1B8] = want_f1
                    out0[0x1BC:0x1C0] = want_f2
                    out0[0x1ED:0x1F0] = bytes([want_rmax, want_bmin, want_bmax])
                    out0[0x1F9:0x1FC] = bytes([want_rmax, want_bmin, want_bmax])
                if eff_tint:
                    want_nom = ram_tool.AWB_TINT_PRESETS[eff_tint][0]
                    pack_into("<4H", out0, 0x330, *want_nom)
                targets[0x00030000] = bytes(out0)

            if eff_rec:
                vals = (0x00, 0x1D, 0x32) if eff_rec == "stock" else (0x0D, 0x01, 0x00)
                for bkid, v in zip((0x003C0373, 0x003C0374, 0x003C0375), vals):
                    targets[bkid] = bytes([v])

            if eff_nr or eff_skin:
                o1b = bytearray(live[0x0003001B])
                o10 = bytearray(live[0x00030010])
                o13 = bytearray(live[0x00030013])
                if eff_nr:
                    w1b, w10, w13, _ = ram_tool.NR_GRAIN_PRESETS[eff_nr]
                    cur_sk = (o1b[0xD3], o1b[0xDB], o1b[0xE3], o13[0x0B])
                    o1b[0xCE:0xE6] = w1b
                    o10[0x0C] = w10
                    o13[0x06:0x0C] = w13
                    if mode != "restore" and not eff_skin:
                        o1b[0xD3], o1b[0xDB], o1b[0xE3], o13[0x0B] = cur_sk
                if eff_skin:
                    sk = 0 if eff_skin == "stock" else 1
                    o1b[0xD3] = o1b[0xDB] = o1b[0xE3] = sk
                    o13[0x0B] = sk
                targets[0x0003001B] = bytes(o1b)
                targets[0x00030010] = bytes(o10)
                targets[0x00030013] = bytes(o13)

            if eff_sharp:
                wcl, wf8, wcor, _ = ram_tool.SHARP_PRO_PRESETS[eff_sharp]
                o0e = bytearray(live[0x0003000E])
                for off, val in ((0x84, wcl[0]), (0xB0, wcl[1]), (0xDC, wcl[2])):
                    o0e[off : off + 22] = pack("<11H", *([val] * 11))
                o0e[0xF8:0xFC] = wf8
                targets[0x0003000E] = bytes(o0e)
                o11 = bytearray(live[0x00030111])
                cb = pack("<11H", *wcor)
                o11[0x16:0x2C] = cb
                o11[0x64:0x7A] = cb
                targets[0x00030111] = bytes(o11)

            if eff_lut:
                _, want_lut = ram_tool.lut3d_transform(live[0x00030004], eff_lut)
                targets[0x00030004] = want_lut

            if eff_plut:
                _, want_plut = ram_tool.portrait_lut_transform(live[0x00030006], eff_plut)
                targets[0x00030006] = want_plut

            if eff_cnr:
                wn_eg, wl_eg, _ = ram_tool.CNR_EDGE_PRESETS[eff_cnr]
                o18 = bytearray(live[0x00030018])
                o1a = bytearray(live[0x0003001A])
                o4a = bytearray(live[0x0003004A])
                o18[0x62:0x78] = pack("<11H", *wn_eg)
                o18[0xFA:0x100] = pack("<3H", *wn_eg[:3])
                o1a[0x00:0x10] = pack("<8H", *wn_eg[3:])
                o4a[0x2C:0x42] = pack("<11H", *wl_eg)
                o4a[0x58:0x6E] = pack("<11H", *wl_eg)
                targets[0x00030018] = bytes(o18)
                targets[0x0003001A] = bytes(o1a)
                targets[0x0003004A] = bytes(o4a)

            wrote = False
            for bkid, tgt in targets.items():
                if tgt != live[bkid]:
                    backend.writeBackup(bkid, tgt)
                    wrote = True
            if wrote:
                backend.syncBackup()

            for bkid, want in targets.items():
                got = backend.readBackup(bkid)
                if got != want:
                    raise SystemExit(f"ERROR: Backup.bin {bkid:#010x} readback mismatch!")
                print(f"  OK {bkid:#010x} ({len(got)}B): sha256={sha256_hex(got)[:16]}...", flush=True)
            print(
                f"SUCCESS (Route A Backup.bin {mode}: awb={eff_awb or 'unchanged'}, "
                f"awb_tint={eff_tint or 'unchanged'}, rec_limit={eff_rec or 'unchanged'}, "
                f"nr_grain={eff_nr or 'unchanged'}, sharpness={eff_sharp or 'unchanged'}, "
                f"lut3d={eff_lut or 'unchanged'}, portrait_lut={eff_plut or 'unchanged'}, cnr_edge={eff_cnr or 'unchanged'}).\n"
                f"  Note: FL/FL2/FL3 color tables in 0x00030001/08 were preserved intact.\n"
                f"  Pull & re-insert battery once (cold boot) if WBI1 warm-boot snapshot cached previous values.",
                flush=True,
            )
        finally:
            backend.exit()

    drv_arg = None if driver_name == "auto" else driver_name
    updaterShellCommand(model="DSC-RX1", driverName=drv_arg, complete=on_ready)
    return 0


def run_route_c_live(
    mode: str,
    nflasha8_path: Path,
    rename_fl: bool,
    driver_name: str,
    dump_bootloader_dir: Optional[Path],
) -> int:
    p = build_cow_payloads(nflasha8_path, rename_fl=rename_fl)
    from pmca.commands.usb import updaterShellCommand
    from pmca.usb.usbshell import UpdaterShellBackend

    stock_toc_md5 = md5_hex(p["stock_toc_128k"])
    cow_toc_md5 = md5_hex(p["cow_toc_128k"])
    stock_slack_md5 = md5_hex(p["stock_slack_256k"])
    cow_append_md5 = md5_hex(p["cow_append_256k"])
    zero_512_md5 = md5_hex(b"\x00" * 512)

    def on_ready(device):
        backend = UpdaterShellBackend(device)
        backend.waitReady()
        try:
            print(f"=== UpdaterShell connected (nflasha1, mode={mode}) ===", flush=True)
            for _k, name, val in backend.getProperties():
                print(f"  {name:16s}: {val}", flush=True)

            toc_out = exec_shell(backend, "dd if=/dev/nflasha8 bs=131072 count=1 2>/dev/null | md5sum").strip()
            slack_out = exec_shell(backend, "dd if=/dev/nflasha8 bs=131072 skip=240 count=2 2>/dev/null | md5sum").strip()
            wbi_out = exec_shell(backend, "dd if=/dev/nflasha5 bs=512 count=1 2>/dev/null | md5sum").strip()
            live_toc_md5 = toc_out.split()[0] if toc_out else ""
            live_slack_md5 = slack_out.split()[0] if slack_out else ""
            live_wbi_md5 = wbi_out.split()[0] if wbi_out else ""

            prev_cow_append_md5s = {"d6184f20b721ea610d6b0a6a87f81e9f"}
            toc_state = "STOCK" if live_toc_md5 == stock_toc_md5 else ("COW_PATCHED" if live_toc_md5 == cow_toc_md5 else "UNKNOWN")
            slack_state = (
                "EMPTY_FF" if live_slack_md5 == stock_slack_md5
                else ("COW_APPENDED" if live_slack_md5 == cow_append_md5
                      else ("PREV_COW_APPENDED" if live_slack_md5 in prev_cow_append_md5s else "UNKNOWN"))
            )
            wbi_state = "DROPPED_ZERO" if live_wbi_md5 == zero_512_md5 else "ACTIVE_WBI1"
            print(f"  /dev/nflasha8 blk 0 (128K TOC)  : {live_toc_md5} [{toc_state}]", flush=True)
            print(f"  /dev/nflasha8 blk 240..241      : {live_slack_md5} [{slack_state}]", flush=True)
            print(f"  /dev/nflasha5 sec 0 (512B WBI1) : {live_wbi_md5} [{wbi_state}]", flush=True)

            for bkid in BK_TARGET_IDS:
                raw = backend.readBackup(bkid)
                _ = build_fl_backup_table(raw, "restore")
                print(f"  Backup.bin {bkid:#010x}           : sha256={sha256_hex(raw)[:16]}... [{describe_bk_table(raw)}]", flush=True)

            if mode == "probe":
                mnt = exec_shell(
                    backend,
                    "mkdir -p /ramdsk/chk && mount -t ext2 -o ro /dev/dnflasha8 /ramdsk/chk 2>&1 && "
                    "md5sum /ramdsk/chk/lib/libSysDef.so /ramdsk/chk/lib/libObj.so /ramdsk/chk/share/app/string_simplifiedchinese.uxc 2>&1; "
                    "umount /ramdsk/chk 2>&1",
                )
                print("--- Read-only /dev/dnflasha8 mount probe ---\n" + mnt.strip(), flush=True)
                if dump_bootloader_dir:
                    dump_bootloader_dir.mkdir(parents=True, exist_ok=True)
                    for idx, blob in enumerate(backend.dumpBootloader()):
                        bp = dump_bootloader_dir / f"bootloader_{idx}.bin"
                        bp.write_bytes(blob)
                        print(f"  Dumped {bp} ({len(blob):,} B, magic={blob[:4]!r})", flush=True)
                print("PROBE COMPLETE (read-only). Nothing written.", flush=True)
                return

            if toc_state == "UNKNOWN" or slack_state == "UNKNOWN":
                raise SystemExit(f"ABORT: unexpected live state (toc={toc_state}, slack={slack_state}). Nothing written.")

            if mode == "stage":
                if live_slack_md5 != cow_append_md5:
                    if live_toc_md5 != stock_toc_md5:
                        print("\n[Phase 1 / Step 0] Temporarily restoring stock TOC @ block 0 before upgrading CoW blocks 240..241 ...", flush=True)
                        backend.writeFile("/ramdsk/stock_toc.bin", io.BytesIO(p["stock_toc_128k"]))
                        out0 = exec_shell(
                            backend,
                            "dd if=/ramdsk/stock_toc.bin of=/dev/nflasha8 bs=131072 seek=0 count=1 2>&1 && sync && "
                            "dd if=/dev/nflasha8 bs=131072 skip=0 count=1 2>/dev/null | md5sum",
                        )
                        print(out0.strip(), flush=True)
                        if out0.strip().splitlines()[-1].split()[0] != stock_toc_md5:
                            raise SystemExit("ABORT: temporary stock TOC write failed! Nothing else touched.")
                        live_toc_md5 = stock_toc_md5
                    print("\n[Phase 1 / Step 1] Writing 256 KiB CoW append payload @ 0x01E00000 ...", flush=True)
                    backend.writeFile("/ramdsk/cow_append.bin", io.BytesIO(p["cow_append_256k"]))
                    out = exec_shell(
                        backend,
                        "dd if=/ramdsk/cow_append.bin of=/dev/nflasha8 bs=131072 seek=240 count=2 2>&1 && sync && "
                        "dd if=/dev/nflasha8 bs=131072 skip=240 count=2 2>/dev/null | md5sum",
                    )
                    print(out.strip(), flush=True)
                    if out.strip().splitlines()[-1].split()[0] != cow_append_md5:
                        raise SystemExit("ABORT: append readback MD5 mismatch! TOC was NOT touched.")
                if live_toc_md5 != cow_toc_md5:
                    print("\n[Phase 1 / Step 2] Writing 128 KiB CoW TOC @ block 0 ...", flush=True)
                    backend.writeFile("/ramdsk/stock_toc.bin", io.BytesIO(p["stock_toc_128k"]))
                    backend.writeFile("/ramdsk/cow_toc.bin", io.BytesIO(p["cow_toc_128k"]))
                    out = exec_shell(
                        backend,
                        "dd if=/ramdsk/cow_toc.bin of=/dev/nflasha8 bs=131072 seek=0 count=1 2>&1 && sync && "
                        "dd if=/dev/nflasha8 bs=131072 skip=0 count=1 2>/dev/null | md5sum",
                    )
                    print(out.strip(), flush=True)
                    if out.strip().splitlines()[-1].split()[0] != cow_toc_md5:
                        exec_shell(backend, "dd if=/ramdsk/stock_toc.bin of=/dev/nflasha8 bs=131072 seek=0 count=1 && sync")
                        raise SystemExit("ABORTED & ROLLED BACK TO STOCK TOC!")
                print("\n[Phase 1 / Step 3] Creating /setting/updater/mode to reboot straight back into fresh nflasha1 ...", flush=True)
                flag_out = exec_shell(backend, "touch /setting/updater/mode && sync && ls -l /setting/updater/mode 2>&1")
                print(flag_out.strip(), flush=True)
                if "/setting/updater/mode" not in flag_out:
                    backend.writeFile("/ramdsk/stock_toc.bin", io.BytesIO(p["stock_toc_128k"]))
                    exec_shell(backend, "dd if=/ramdsk/stock_toc.bin of=/dev/nflasha8 bs=131072 seek=0 count=1 && sync")
                    raise SystemExit("ABORT: could not set /setting/updater/mode; rolled back to stock TOC!")
                print("\nPHASE 1 COMPLETE. Wait ~5s for camera to re-enumerate in Updater Mode (054c:03e2), then run --verify-and-activate.", flush=True)

            elif mode == "verify-and-activate":
                if toc_state != "COW_PATCHED" or slack_state != "COW_APPENDED":
                    raise SystemExit(f"ABORT: expected COW_PATCHED + COW_APPENDED (got {toc_state}, {slack_state}).")
                print("\n[Phase 2 / Step 1] LIVE HARDWARE MOUNT of /dev/dnflasha8 via fresh RX1 kernel + LZ77 silicon ...", flush=True)
                files_arg = " ".join(f"/ramdsk/chk{rel}" for rel in sorted(p["expected_md5s"]))
                out = exec_shell(
                    backend,
                    "mkdir -p /ramdsk/chk && mount -t ext2 -o ro /dev/dnflasha8 /ramdsk/chk 2>&1 && "
                    f"md5sum {files_arg} 2>&1; RC=$?; umount /ramdsk/chk 2>&1; echo MOUNT_VERIFY_RC=$RC",
                )
                print(out.strip(), flush=True)
                got_map = {}
                for line in out.splitlines():
                    toks = line.strip().split()
                    if len(toks) == 2 and toks[1].startswith("/ramdsk/chk/"):
                        got_map[toks[1][len("/ramdsk/chk"):]] = toks[0]
                mismatches = [(r, w, got_map.get(r)) for r, w in sorted(p["expected_md5s"].items()) if got_map.get(r) != w]
                if mismatches:
                    print("!!! LIVE HARDWARE MD5 CHECK FAILED — rolling back stock TOC immediately!", flush=True)
                    backend.writeFile("/ramdsk/stock_toc.bin", io.BytesIO(p["stock_toc_128k"]))
                    exec_shell(backend, "dd if=/ramdsk/stock_toc.bin of=/dev/nflasha8 bs=131072 seek=0 count=1 && sync")
                    raise SystemExit(f"ROLLED BACK TO STOCK TOC SAFELY (mismatches={mismatches})!")
                print(f"  ALL {len(p['expected_md5s'])}/{len(p['expected_md5s'])} FILES PASSED LIVE HARDWARE MD5 VERIFICATION!", flush=True)

                print("\n[Phase 2 / Step 2] Confirming Backup.bin 0x00030001 & 0x00030008 FL/FL2/FL3 v2 ...", flush=True)
                wrote_bk = False
                for bkid in BK_TARGET_IDS:
                    raw = backend.readBackup(bkid)
                    tgt = build_fl_backup_table(raw, "apply")
                    if tgt != raw:
                        backend.writeBackup(bkid, tgt)
                        wrote_bk = True
                if wrote_bk:
                    backend.syncBackup()

                print("\n[Phase 2 / Step 3] Dropping WBI1 (512B zeros @ /dev/nflasha5 sector 0) ...", flush=True)
                wout = exec_shell(
                    backend,
                    "dd if=/dev/zero of=/dev/nflasha5 bs=512 count=1 2>&1 && sync && "
                    "dd if=/dev/nflasha5 bs=512 count=1 2>/dev/null | md5sum",
                )
                print(wout.strip(), flush=True)
                if wout.strip().splitlines()[-1].split()[0] != zero_512_md5:
                    raise SystemExit("ERROR: WBI1 drop readback mismatch!")
                print("\nPHASE 2 COMPLETE! Camera is cold-booting into permanent unlocks. Power OFF normally once after boot to rebuild WBI1.", flush=True)

            elif mode == "restore":
                print("\n[Restore 1/3] Restoring stock 128 KiB TOC @ block 0 ...", flush=True)
                backend.writeFile("/ramdsk/stock_toc.bin", io.BytesIO(p["stock_toc_128k"]))
                out = exec_shell(
                    backend,
                    "dd if=/ramdsk/stock_toc.bin of=/dev/nflasha8 bs=131072 seek=0 count=1 2>&1 && sync && "
                    "dd if=/dev/nflasha8 bs=131072 skip=0 count=1 2>/dev/null | md5sum",
                )
                print(out.strip(), flush=True)
                if out.strip().splitlines()[-1].split()[0] != stock_toc_md5:
                    raise SystemExit("ERROR: stock TOC restore readback mismatch!")
                print("[Restore 2/3] Restoring stock Backup.bin 0x00030001 & 0x00030008 ...", flush=True)
                wrote_bk = False
                for bkid in BK_TARGET_IDS:
                    raw = backend.readBackup(bkid)
                    tgt = build_fl_backup_table(raw, "restore")
                    if tgt != raw:
                        backend.writeBackup(bkid, tgt)
                        wrote_bk = True
                if wrote_bk:
                    backend.syncBackup()
                print("[Restore 3/3] Dropping WBI1 ...", flush=True)
                exec_shell(backend, "dd if=/dev/zero of=/dev/nflasha5 bs=512 count=1 && sync")
                print("100% STOCK RESTORE COMPLETE!", flush=True)
        finally:
            backend.exit()

    drv_arg = None if driver_name == "auto" else driver_name
    updaterShellCommand(model="DSC-RX1", driverName=drv_arg, complete=on_ready)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Battery-pull persistent unlock & FL/FL2/FL3 tool for Sony DSC-RX1 v1.00.")
    ap.add_argument("--pmca-dir", help="Path to Sony-PMCA-RE repository (or set PMCA_DIR).")
    ap.add_argument("--driver", default="libusb", choices=("libusb", "auto", "native"), help="PMCA USB driver (default: libusb).")
    ap.add_argument("--nflasha8", type=Path, help="Path to your backed-up stock DSC-RX1 v1.00 nflasha8 partition.")
    ap.add_argument("--no-rename-fl", action="store_true", help="Do not patch Simplified Chinese FL/FL2/FL3 menu labels in nflasha8.")
    ap.add_argument("--dump-bootloader", type=Path, help="Optional directory to dump OneNAND EXBL bootloader during --probe.")
    ap.add_argument("--backup-dir", type=Path, help="Optional directory to save pre-write Backup.bin copies (Route A).")
    ap.add_argument("--backup-colors-only", action="store_true", help="Route A only: persist/restore FL/FL2/FL3 v2 in Backup.bin without touching nflasha8.")
    ap.add_argument("--awb", choices=("white", "balanced", "ambience", "warm", "pro", "pro-warm", "stock"), help="Route A: persist AWB preset (incl. pro/pro-warm clamps, Face AWB & warm polygons) to Backup.bin.")
    ap.add_argument("--awb-tint", choices=("m1", "m15", "m2", "m3", "m2-warm", "stock"), help="Route A: persist base G-M/warmth zero-point tint to Backup.bin (0x00030000 +0x330).")
    ap.add_argument("--rec-limit", choices=("off", "stock"), help="Route A: persist movie recording time limit (off=13:01:00, stock=00:29:50) to Backup.bin.")
    ap.add_argument("--nr-grain", choices=("film", "subtle", "stock"), help="Route A: persist Luma/Chroma NR split (0x0003001b/10/13) to Backup.bin.")
    ap.add_argument("--sharpness-pro", choices=("clean", "soft", "stock"), help="Route A: persist Anti-Halo Aperture overshoot & ISO coring (0x0003000e/0111) to Backup.bin.")
    ap.add_argument("--lut3d", choices=("rolloff", "modern", "modern-v2", "stock"), help="Route A: persist hardware 5x9x9 YCbCr 3D-LUT (0x00030004) to Backup.bin.")
    ap.add_argument("--cnr-edge", choices=("clean", "stock"), help="Route A: persist edge-preserving Chroma NR split (0x00030018/1a/4a) to Backup.bin.")
    ap.add_argument("--apc-base", choices=("off", "organic", "natural", "stock"), help="Route A: persist static-JPEG APC V/H base gain (0x0003000c +0x86/+0x8B; stock 7) to Backup.bin. Hardware effect untested.")
    ap.add_argument("--zoom-sharp", choices=("neutral", "soft", "off", "stock"), help="Route A: persist Digital Zoom / SPICA sharpening multiplier (0x0003000f) to Backup.bin.")
    ap.add_argument("--high-iso-chroma", choices=("vivid", "balanced", "stock"), help="Route A: persist High-ISO Night Chroma Retention (0x00030001/08 +0x3D6/+0x3DC) to Backup.bin.")
    ap.add_argument("--skin-protect", choices=("on", "stock"), help="Route A: persist hardware skin-tone NR protection (nr_sk sk_on in 0x0003001b/13) to Backup.bin.")
    ap.add_argument("--extra-4", action="store_true", help="Route A: persist 4 extra modern Creative Looks (Vivid->VV2, Neutral->IN, Clear->SH, Deep->GR+) to Backup.bin.")
    ap.add_argument("--portrait-lut", choices=("classic-neg", "gr-neg", "classic-chrome", "stock"), help="Route A: persist SCN -> Portrait 2nd 3D-LUT (0x00030006 + +0x2F1=0x02) to Backup.bin.")
    ap.add_argument("--portrait-color", choices=("classic-neg", "stock"), help="Route A: persist P/A/S/M Portrait Creative Style color (classic-neg or stock) to Backup.bin.")
    ap.add_argument("--i-understand-no-button-recovery", action="store_true", help="Required safety acknowledgment for Route C NAND writes.")

    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--offline-check", action="store_true", help="Offline 62 MB TPZL + 14-file ext2 MD5 self-check (no USB).")
    g.add_argument("--probe", action="store_true", help="Read-only UpdaterShell inspection (zero writes).")
    g.add_argument("--status", action="store_true", help="Route A read-only Backup.bin color status.")
    g.add_argument("--apply", action="store_true", help="Route A apply FL/FL2/FL3 v2 to Backup.bin.")
    g.add_argument("--stage", action="store_true", help="Route C Phase 1: write CoW blocks + TOC and reboot straight back to nflasha1.")
    g.add_argument("--verify-and-activate", action="store_true", help="Route C Phase 2: live hardware mount/MD5 verify all 14 files, then drop WBI1.")
    g.add_argument("--restore", action="store_true", help="Restore 100% stock nflasha8 TOC (Route C) or stock Backup.bin (Route A).")
    args = ap.parse_args()

    rename_fl = not args.no_rename_fl
    if args.offline_check:
        if not args.nflasha8:
            raise SystemExit("ERROR: --offline-check requires --nflasha8 /path/to/nflasha8.")
        return run_offline_check(args.nflasha8, rename_fl)

    add_import_dir(args.pmca_dir, "PMCA_DIR", ("Sony-PMCA-RE", "Sony-PMCA-RE-0.18"))

    if args.backup_colors_only:
        mode = "status" if args.status else ("restore" if args.restore else "apply")
        return run_backup_colors_only(mode, args.driver, args.backup_dir)

    if args.awb or args.awb_tint or args.rec_limit or args.nr_grain or args.sharpness_pro or args.lut3d or args.portrait_lut or args.apc_base or args.zoom_sharp or args.high_iso_chroma or args.skin_protect or args.extra_4 or args.cnr_edge or args.portrait_color:
        if args.probe or args.stage or args.verify_and_activate:
            raise SystemExit("ERROR: --awb/--awb-tint/--rec-limit/--nr-grain/--sharpness-pro/--lut3d/--portrait-lut/--portrait-color/--cnr-edge are Route A (Backup.bin only); use --apply, --restore, or --status.")
        mode = "status" if args.status else ("restore" if args.restore else "apply")
        return run_backup_tune(
            mode, args.driver, args.backup_dir, args.awb, args.awb_tint, args.rec_limit,
            args.nr_grain, args.sharpness_pro, args.lut3d, args.portrait_lut, args.apc_base, args.zoom_sharp, args.high_iso_chroma, args.skin_protect, args.extra_4, args.cnr_edge, args.portrait_color,
        )

    if args.status or args.apply:
        raise SystemExit("ERROR: --status/--apply are for Route A (--backup-colors-only or --awb/--awb-tint/--rec-limit). For Route C use --probe, --stage, --verify-and-activate, or --restore.")
    if not args.nflasha8:
        raise SystemExit("ERROR: Route C requires --nflasha8 /path/to/nflasha8.")
    if (args.stage or args.verify_and_activate) and not args.i_understand_no_button_recovery:
        raise SystemExit(
            "REFUSING TO WRITE FLASH without --i-understand-no-button-recovery.\n"
            "DSC-RX1 has NO physical button combo to force Updater Mode. Ensure battery > 50% and stable USB."
        )

    mode = "probe" if args.probe else ("stage" if args.stage else ("verify-and-activate" if args.verify_and_activate else "restore"))
    return run_route_c_live(mode, args.nflasha8, rename_fl, args.driver, args.dump_bootloader)


if __name__ == "__main__":
    raise SystemExit(main())
