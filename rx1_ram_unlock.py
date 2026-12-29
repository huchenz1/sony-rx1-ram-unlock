#!/usr/bin/env python3
"""Sony DSC-RX1 (Firmware 1.00) RAM-Only Feature & Color Pipeline Unlocker.

Pure-data, volatile RAM-only customization tool for Sony DSC-RX1 v1.00 via
Sony-PMCA-RE `senser` MemoryDump:
  - Zero executable code modified (100% pure-data tables & AV RAM parameters)
  - Zero flash writes (100% volatile RAM only)
  - Pulling the battery (~10s) or running --restore restores 100% stock firmware
  - Pure RAW mode retains its stock inhibits

Supported RAW+JPEG pure-data features (--feature):
  - teleconverter       (12 words): Smart Teleconverter 1.4x / 2x in RAW+JPEG
  - picture-effect      (14 words): All 11 single-frame Picture Effects in RAW+JPEG
                                    (multi-frame HDR Painting & Rich-tone Mono stay locked)
  - picture-effect-core (12 words): 9 core DMM-0x01 single-frame Picture Effects only
                                    (excludes heavy DMM-0x11 Watercolor & Illustration)
  - ciz                 (12 words): Clear Image Zoom 2x & Digital Zoom 4x in RAW+JPEG
                                    (+6 words on top of teleconverter)
  - soft-skin           ( 3 words): Soft Skin Effect in RAW+JPEG
  - all                 (35 words): teleconverter + picture-effect + ciz + soft-skin
  - none                ( 0 words): Skip libSysDef/libObj patches (for --color only)

Supported AV RAM Creative Style color presets (--color, --color-slot autumn|light):
  - smoke-test : RGB cyclic hue swap (row sum == 1024, neutral gray preserved) for
                 instant 0.1-second hardware ISP verification
  - fl2-v1     : FL2-inspired subdued rich film look (softened reds/skin, deeper olive
                 greens, filmic cyan-slate blues, neutral gray preserved)
  - bw-red25a  : Tri-X / Red 25A optical-filter monochrome (75% R + 22% G + 3% B,
                 strictly neutral zero-saturation monochrome)
  - restore    : Restore the target Creative Style slot(s) to exact verified stock
  - status     : Read-only verification and inspection of AV RAM color tables

Safety verification (only --layout-0080812110 requires a private stock libObj.so):
  1. Resolves every libSysDef.so / libObj.so VA dynamically through im.elf's ARM L1/L2 page table.
  2. Verifies ELF magic headers at libSysDef.so, libMWF.so, and libObj.so.
  3. Verifies every touched 4 KiB physical page against its exact masked stock SHA-256
     fingerprint before writing a single byte.
  4. Verifies both 1536-byte AV RAM Creative Style tables (0x00030001 / 0x00030008) against
     their exact masked stock SHA-256 before writing any color preset.
  5. Uses strictly 4-byte-aligned MemoryDump writes and verifies both physical (0x8...) and
     kernel-virtual (0xC...) readback after writing.

Usage examples:
  sudo python3 rx1_ram_unlock.py --status --feature all --color status
  sudo python3 rx1_ram_unlock.py --apply --feature teleconverter,picture-effect
  sudo python3 rx1_ram_unlock.py --apply --feature none --color smoke-test --color-slot autumn
  sudo python3 rx1_ram_unlock.py --apply --feature teleconverter,picture-effect --color fl2-v1 --color-slot autumn
  sudo python3 rx1_ram_unlock.py --restore --feature all --color restore --color-slot both
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import math
import os
import sys
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from struct import pack, unpack_from
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

PAGE_SIZE = 0x1000
DEFAULT_PGD_PHYS = 0x82BE2000
# Verified im.elf ARM PGD physical addresses across DSC-RX1 Ver.1.00 regional builds:
# 0x82BE2000 (CN2 2013-08-28), 0x82BEC000 (J1 2012-12-18), 0x82400000 (E38 / 0080812110 2012-12-18)
PGD_0080812110 = 0x82400000
LIBOBJ_2012_SHIFT = -0x130
KNOWN_PGD_CANDIDATES: Tuple[int, ...] = (0x82BE2000, 0x82BEC000, PGD_0080812110)

# Pinned to the paired RAW+JPEG zoom install on an original DSC-RX1 1.00.
OBJ_SHA256_0080812110 = "a64ba12e3305094a021c20eb11c74148442abbd9f863511c5ffb3f1216ddeb11"
HEADER_SHA256_0080812110 = {
    "libObj.so": "cc8433a9e6a78f33c16796930d31b2ea6b9835f73229eec08269d62543122b30",
    "libMWF.so": "bf87a45d52474d1c7dc3cc9f3ca1f575cdab684a2ddcee018dc972f3eb237f17",
    "libSysDef.so": "f545d6afd1e3b2b5ef1021df82467f9fb7f8f4eba46c78f5f784c8de0e439737",
}
ZOOM_FEATURES = frozenset(("teleconverter", "ciz"))
# SHA-256 over the 18 little-endian (effective VA, stock word, patched word) triples.
ZOOM_PLAN_SHA256 = "43e3315bcb4879feb5a93683d7ef975e55fe790370d018873715f028e1241d2f"

# Masked SHA-256 of bytes [0x130:0x1000] (3,792B) of the two libObj.so pages for verified -0x130 2012-build layout
# when the preceding virtual page (0xCF2000 / 0xCF5000) is unmapped in live RAM (e.g., E38 / 0080812110).
LIBOBJ_SHIFT_TAIL_FINGERPRINTS: Dict[int, str] = {
    0xCF3000: "f288be54448999cf43d19a4c3ced91efece29c1b6b854ef53e37a86e6477d573",
    0xCF6000: "02b64c1342ffd248d480de649ba123a38e511076fcd8666748c3e1d917c456ee",
}

# Fixed ELF load bases in im.elf on DSC-RX1 firmware 1.00
LIBOBJ_VA = 0x40044000
LIBMWF_VA = 0x411E0000
LIBSYSDEF_VA = 0x41BC8000

# Live av-cam.bin settings & ISP color tables (VA = PA + 0x40000000)
AV_SETTINGS_BASE = 0xC3A025A4
AV_ACTIVE_TBL_FLAG_VA = 0xC3BEE68F  # *(0xc3bee68c + 3): !=1 -> tbl0, ==1 -> tbl1

COLOR_TABLE_SIZE = 1536
COLOR_TABLES: Tuple[Tuple[str, int, int], ...] = (
    ("0x00030001", 0xC3A0709C, 0x83A0709C),
    ("0x00030008", 0xC3A08D9C, 0x83A08D9C),
)

# Exact masked 1536-byte SHA-256 of stock 0x00030001 & 0x00030008 (all 8 isolated CS slots incl. Portrait + AWB 0x3ee..0x3ff + Portrait LUT 0x2f1 + High-ISO Chroma 0x3d6..0x3d7/0x3dc..0x3dd zeroed)
COLOR_TABLE_MASKED_SHA256: Dict[str, str] = {
    "0x00030001": "8fba5a043b8ec94863877758746729986dd1491fbb0446c6566a9d3324c63b81",
    "0x00030008": "8fba5a043b8ec94863877758746729986dd1491fbb0446c6566a9d3324c63b81",
}

# High-ISO global chroma retention (0x00030001/08 +0x3D6..+0x3D7 Still, +0x3DC..+0x3DD Live View; 0x10 = 1.00x)
HIGH_ISO_CHROMA_PRESETS: Dict[str, Tuple[bytes, bytes, str]] = {
    "stock":    (bytes([0x0E, 0x0D]), bytes([0x0F, 0x0D]), "Factory RX1 (cuts saturation 12.5%-18.75% at high ISO)"),
    "balanced": (bytes([0x0F, 0x0E]), bytes([0x0F, 0x0E]), "Balanced Retention (93.75%/87.5% saturation at high ISO)"),
    "vivid":    (bytes([0x10, 0x0F]), bytes([0x10, 0x0F]), "Modern BIONZ XR Night Color (100%/93.75% saturation — prevents gray high-ISO night shots)"),
}

# Master AWB parameter table 0x00030000 (1536B @ PA 0x83A06A9C):
# Masked regions: Poly 0/1 upper (+0x40/+0x60/+0x80), Face AWB (+0x1b4/+0x1bc), final clamps (+0x1ed/+0x1f9), 5500K/2856K refs (+0x330).
AWB_T0_PA = 0x83A06A9C
AWB_T0_VA = 0xC3A06A9C
AWB_T0_MASKED_SHA256 = "47588e6f518b005206c0f944b636aae9f799f7835cb4bdee3d5bf796c38fd15d"
AWB_T0_STOCK_CLAMPS = (0x50, 0x30)  # (R_max, B_min) @ +0x1ed/+0x1ee and +0x1f9/+0x1fa
AWB_T0_STOCK_FACE = (bytes.fromhex("000d2d33"), bytes.fromhex("00061619"))
AWB_T0_STOCK_POLY01 = ((0x3400, 0x4200), (0x3400, 0x4200), (0x2F00, 0x3400))  # R_max, U1_R, U2_R
AWB_T0_PRO_CLAMPS = (0x50, 0x40)      # R_max=0x50 (stock tungsten guard), B_min=0x40 (warm floor -> natural +3A ambience)
AWB_T0_PRO_WARM_CLAMPS = (0x50, 0x44) # R_max=0x50 (stock tungsten guard), B_min=0x44 (richer warm floor -> ~+4.3A ambience)
AWB_T0_PRO_FACE = (bytes.fromhex("00061619"), bytes.fromhex("00030b0d"))  # Halved Face AWB blend (keeps indoor ambience on skin)
AWB_T0_PRO_POLY01 = AWB_T0_STOCK_POLY01  # Keep Poly 0/1 stock (trimming only upper/magenta edge shifts centroid green)


def awb_mask_t0(t0: bytes) -> bytes:
    m = bytearray(t0)
    for s, ln in ((0x40, 4), (0x60, 4), (0x80, 4), (0x1B4, 4), (0x1BC, 4), (0x1ED, 3), (0x1F9, 3), (0x330, 8)):
        m[s : s + ln] = b"\x00" * ln
    return bytes(m)


def awb_t0_extras_for(preset_key: str) -> Tuple[Tuple[int, int], Tuple[bytes, bytes], Tuple[Tuple[int, int], Tuple[int, int], Tuple[int, int]]]:
    if preset_key == "pro":
        return AWB_T0_PRO_CLAMPS, AWB_T0_PRO_FACE, AWB_T0_PRO_POLY01
    if preset_key == "pro-warm":
        return AWB_T0_PRO_WARM_CLAMPS, AWB_T0_PRO_FACE, AWB_T0_PRO_POLY01
    return AWB_T0_STOCK_CLAMPS, AWB_T0_STOCK_FACE, AWB_T0_STOCK_POLY01

# AWB base G-M (Green-Magenta) zero-point calibration in 0x00030000 +0x330..+0x337 (R55_nom, B55_nom, R28_nom, B28_nom).
# Scaling all 4 nominal reference points uniformly by k linearly boosts R_gain & B_gain by ~k relative to G_gain in
# 0xc3789894 -> 0xc378db78 across all color temperatures (<0.5% R/B color-temp drift) without touching per-unit 0x00030002!
AWB_TINT_PRESETS: Dict[str, Tuple[Tuple[int, int, int, int], str]] = {
    "stock": ((18040, 14492, 11120, 24960), "Factory RX1 G-M zero-point (0% shift)"),
    "m1":    ((18762, 15072, 11565, 25958), "Gentle Magenta (~M1, +3.8% R/B vs G)"),
    "m15":   ((18960, 15231, 11687, 26233), "Balanced Magenta (~M1.5, +4.9% R/B vs G — exact midpoint between m1 and m2)"),
    "m2":    ((19158, 15391, 11809, 26508), "Modern Sony Clean (~M2, +6.0% R/B vs G — cancels Gen-1 BIONZ green cast)"),
    "m3":    ((19483, 15651, 12010, 26957), "Strong Magenta (~M2.5-M3, +9.4% R/B vs G)"),
    "m2-warm": ((20500, 14100, 11565, 25958), "M1 Clean + Tungsten Warmth (5500K daylight 0 shift + M1, 3000K ~+3A warm)"),
}

# AWB tuning presets: (movie_9b @ +0x3ee..+0x3f6, still_9b @ +0x3f7..+0x3ff, t0_bmax @ +0x1ef/+0x1fb, description)
AWB_PRESETS: Dict[str, Tuple[bytes, bytes, int, str]] = {
    "stock": (
        bytes.fromhex("01b033404aff103171"),
        bytes.fromhex("01b0d0404a64103d7e"),
        0x72,
        "Factory RX1 AWB (68.8% indoor pull-in, 5020K cool clamp, asymmetric green attenuation, 2610K B_max)",
    ),
    "white": (
        bytes.fromhex("01ffff0031ff10317e"),
        bytes.fromhex("01ffff0031ff10317e"),
        0x7E,
        "White Priority (A7 III / RX1R III style: 100% neutralization 2430K-7900K, zero green attenuation)",
    ),
    "balanced": (
        bytes.fromhex("01e0331835ff08317e"),
        bytes.fromhex("01e0e818356e08317e"),
        0x7E,
        "Balanced Modern Sony (87.5% indoor pull-in, 2680K-6500K neutral deadband, >60% less green cast, 7900K cool floor)",
    ),
    "ambience": (
        bytes.fromhex("019833004a7e003d7e"),
        bytes.fromhex("0198c0004a7e003d7e"),
        0x7E,
        "Ambience Priority (B_lo=0x4a/B_min=0x3d warm retention + B_hi=B_max=0x7e full daylight/shade + 100% green-cast removal)",
    ),
    "warm": (
        bytes.fromhex("007070004b7e00407e"),
        bytes.fromhex("007070004b7e00407e"),
        0x7E,
        "Warm-Ambience AWB (true B-polarity: B_lo=0x4b/B_min=0x40 keeps natural indoor warmth, B_hi=B_max=0x7e 100% exact daylight/shade)",
    ),
    "pro": (
        bytes.fromhex("007070004b60004066"),
        bytes.fromhex("007070004b60004066"),
        0x66,
        "Pro Modern AWB — Natural Ambience (+3A warm indoor via B_lo=0x4b/B_min=0x40, 0A daylight + Blue-Sky Guard B_hi=0x60/B_max=0x66, halved Face AWB)",
    ),
    "pro-warm": (
        bytes.fromhex("005050004e60004466"),
        bytes.fromhex("005050004e60004466"),
        0x66,
        "Pro Modern AWB — Rich Ambience (+4.3A warm indoor via B_lo=0x4e/B_min=0x44, 0A daylight + Blue-Sky Guard B_hi=0x60/B_max=0x66, halved Face AWB)",
    ),
}

# Video H.264 / AVCHD / MP4 bitrate tables in volatile AV RAM (SetInitializeMovieParam @ 0xC349B228)
VIDEO_AVCHD_PQ_PA = 0x838F3A2C  # 7 x 36B = 252B (idx 4=17M FH, 5=24M FX, 6=28M PS)
VIDEO_MP4_PQ_PA = 0x838F3B28    # 7 x 36B = 252B (idx 2=1440x1080 12M)
VIDEO_MP4_FR_PA = 0x838F3D68    # 7 x 36B = 252B (HRD NAL/CPB for MP4 idx 0,1,3,4,5)
VIDEO_TBL_SIZE = 252
VIDEO_AVCHD_PQ_MASKED_SHA256 = "5dba91a564144d1548b595922a0ad808c9fb50c5d14f0627f16497c17beeb34b"
VIDEO_MP4_PQ_MASKED_SHA256 = "03af785cb71de161aea2de81bfa1b87a876c112a009d27117dd43da0cb1e1c9f"
VIDEO_MP4_FR_MASKED_SHA256 = "bd3fe72b2b642b95f93f268c0217fa13b1dd96bbb302c17198834035d95194c8"

# Video bitrate presets:
#   avchd: {row_idx: (target_br, nal_s, cpb_s, nal_v1, cpb_v1)}
#   mp4_br: target_br for MP4 PQ idx 2
#   mp4_hrd: (nal_s, cpb_s, nal_v1, cpb_v1) for MP4 FR idx 0,1,3,4,5
VIDEO_BITRATE_PRESETS: Dict[str, Dict[str, object]] = {
    "stock": {
        "desc": "Factory (AVCHD PS 25M / FX 21.1M / FH 15.3M; MP4 12M)",
        "avchd": {
            4: (15_309_952, 4, 3, 0x3D08, 0x22550),
            5: (21_099_968, 5, 3, 0x29F5, 0x2DC6B),
            6: (25_000_000, 5, 3, 0x3196, 0x3567D),
        },
        "mp4_br": 12_000_000,
        "mp4_hrd": (4, 3, 0x3D08, 0x22550),
    },
    "boost": {
        "desc": "Safe Daily Boost (AVCHD PS 36M / FX 32M / FH 24M; MP4 20M)",
        "avchd": {
            4: (24_000_000, 5, 3, 0x2FAE, 0x337F8),
            5: (32_000_000, 5, 3, 0x3FE4, 0x44AA1),
            6: (36_000_000, 5, 3, 0x4785, 0x4C4B3),
        },
        "mp4_br": 20_000_000,
        "mp4_hrd": (5, 3, 0x29F5, 0x2DC6B),
    },
    "high": {
        "desc": "High Bitrate (AVCHD PS 42M / FX 38M / FH 28M; MP4 26M — UHS-I card recommended)",
        "avchd": {
            4: (28_000_000, 5, 3, 0x3843, 0x3D08F),
            5: (38_000_000, 5, 3, 0x4C4A, 0x501BC),
            6: (42_000_000, 5, 3, 0x53EB, 0x57BCE),
        },
        "mp4_br": 26_000_000,
        "mp4_hrd": (5, 3, 0x3566, 0x39386),
    },
}

# Post-color ISP: Luma/Chroma NR Separation (0x0003001b still, 0x00030010 gate, 0x00030013 LV/movie)
NR_001B_PA = 0x83A0D0A4  # 256B, +0xCE..+0xE5 (3x 8B ISO bands: High/Mid/Low)
NR_0010_PA = 0x83A0C6A4  # 256B, +0x0C (Still cap_mode force ghnr/glnr gate)
NR_0013_PA = 0x83A0C9A4  # 256B, +0x06..+0x0B (LV/Movie [nr,gnr,ghnr,glnr,cnr,sk])
NR_001B_MSHA = "95a65cdcfbe6b750d6031642a0ffec33c7ebee18d5c557e65b416d3dcc11c341"
NR_0010_MSHA = "374edbe58c1751dd20a5c5823dae59315453d9a7882df1b478e0acad3e7f89e5"
NR_0013_MSHA = "75cbf79914b744c8ae476e3762b84899dedbc7e154cab05934ec102c7f37f6cf"
NR_GRAIN_PRESETS: Dict[str, Tuple[bytes, int, bytes, str]] = {
    "stock": (
        bytes([1, 1, 1, 1, 1, 0, 2, 1,  1, 1, 0, 0, 1, 0, 2, 1,  1, 1, 0, 0, 1, 0, 3, 1]),
        1,
        bytes([1, 1, 1, 1, 1, 0]),
        "Factory RX1 NR (full Luma + Chroma NR)",
    ),
    "subtle": (
        bytes([1, 1, 0, 0, 1, 0, 2, 1,  1, 1, 0, 0, 1, 0, 2, 1,  1, 1, 0, 0, 1, 0, 3, 1]),
        0,
        bytes([1, 1, 0, 0, 1, 0]),
        "Subtle Grain (disables heavy high-ISO ghnr/glnr smearing, keeps light gnr + 100% Chroma NR)",
    ),
    "film": (
        bytes([1, 0, 0, 0, 1, 0, 2, 1,  1, 0, 0, 0, 1, 0, 2, 1,  1, 0, 0, 0, 1, 0, 3, 1]),
        0,
        bytes([1, 0, 0, 0, 1, 0]),
        "Organic Film Grain (0% Luma NR smearing + 100% hardware Chroma NR — clean monochrome grain, zero color blotches)",
    ),
}

# Post-color ISP: Anti-Halo Aperture Overshoot & ISO Coring (0x0003000e clippers + 0x00030111 11-point ISO coring)
SHARP_000E_PA = 0x83A0C4A4  # 256B (+0x84/+0xB0/+0xDC 11x u16 clip curves + +0xF8..+0xFB 4B)
SHARP_0111_PA = 0x83A11FA4  # 256B (+0x16..+0x2B vcoring_p0, +0x64..+0x79 hcoring_p0)
SHARP_000E_MSHA = "f9cdb84cb1aedef7a8cf336d92e9da88cdee8170fb41d0728dbee015ec87a7d0"
SHARP_0111_MSHA = "c9d7ce3f3eccbbc01b3a58c5d6e38afa04b7f15a035ed3cc4d5342f213711f73"
SHARP_PRO_PRESETS: Dict[str, Tuple[Tuple[int, int, int], bytes, Tuple[int, ...], str]] = {
    "stock": (
        (64, 96, 128),
        bytes([0x40, 0x60, 0x80, 0xC0]),
        (4, 4, 4, 4, 4, 5, 8, 8, 10, 8, 8),
        "Factory RX1 Aperture (64/96/128 overshoot clips, stock ISO coring)",
    ),
    "clean": (
        (36, 56, 76),
        bytes([0x28, 0x3C, 0x50, 0x70]),
        (5, 5, 5, 5, 6, 8, 12, 14, 16, 16, 16),
        "Modern Zero-Halo Detail (~42% lower white-halo overshoot + cleaner high-ISO coring)",
    ),
    "soft": (
        (24, 40, 56),
        bytes([0x1C, 0x2C, 0x3C, 0x54]),
        (6, 6, 6, 7, 8, 10, 14, 16, 20, 20, 20),
        "Leica/Film Organic Micro-Contrast (~58% lower overshoot, ultra-gentle edges)",
    ),
}

# Post-color ISP: Digital Zoom / CIZ / SPICA extra sharpening multiplier (0x0003000f @ PA 0x83A0C5A4, 256B, attr=0x08)
# SPICA Y-axis @ +0x62..+0x69 (1.0x/2.0x/2.8x/4.0x); Normal DZoom Y-axis @ +0xE8..+0xED (1.0x/2.0x/4.0x); 0x80 = 1.00x
ZOOM_SHARP_000F_PA = 0x83A0C5A4
ZOOM_SHARP_000F_MSHA = "d315757df9f900eb8e9e2d7c8e5b8506bc120fd1c623059ce6788d73977d4f37"
ZOOM_SHARP_PRESETS: Dict[str, Tuple[Tuple[int, int, int, int], Tuple[int, int, int], str]] = {
    "stock":   ((0x80, 0x70, 0xA0, 0xA0), (0x80, 0xA0, 0xA0), "Factory RX1 (+25% extra sharpening at 2x-4x digital/CIZ zoom)"),
    "neutral": ((0x80, 0x70, 0x80, 0x80), (0x80, 0x80, 0x80), "Zero Extra Zoom Sharpening (caps 2x-4x multiplier at 1.00x = same as 35mm native)"),
    "soft":    ((0x80, 0x58, 0x50, 0x48), (0x80, 0x58, 0x48), "Organic Soft Zoom (reduces sharpening to 0.69x-0.56x during 2x-4x digital/CIZ crop)"),
    "off":     ((0x80, 0x20, 0x10, 0x00), (0x80, 0x20, 0x00), "Near-Zero Zoom Sharpening (0.25x @ 2x, 0.00x @ 4x; 1.0x native untouched)"),
}

# Post-color ISP: Hardware 5x9x9 YCbCr 3D-LUT (0x00030004 @ PA 0x83A0799C, 1280B; dirty flag @ PA 0x83AE6A98)
# Stores only compact zlib-compressed XOR diffs against stock (zero Sony proprietary bytes), 100% bit-exact reversible.
LUT3D_PA = 0x83A0799C
LUT3D_DIRTY_PA = 0x83AE6A98  # VA 0xC3AE6A7C + 0x1C; write 0x01 to force immediate Create3DLUT rebuild
LUT3D_SIZE = 1280
LUT3D_STOCK_SHA256 = "df84f482bd2f0bd26f1f7fa3fb5e96556020ff340eecddc4a41ae010ca04ddcf"
LUT3D_PRESETS: Dict[str, Tuple[str, Optional[str], str]] = {
    "stock": (
        LUT3D_STOCK_SHA256,
        None,
        "Factory RX1 5x9x9 YCbCr 3D-LUT",
    ),
    "rolloff": (
        "f68fa9a0e9b47c6842fb39a558f567ecc9c35314d212dacb12920672987814aa",
        "eNrt0bsOgjAYBeCjoIHSNpiU0HBHTQggcXBxMb7/szga42pLwZiYuDg4yDed3v6hB5hMfm81kMzgcA3+6dXdoKDcIZ4CIZMs11qj3ha9codAEwlANPY6R60dSlUQgZ9KKRdII+Fzxe2q4/mk/WMpzNWffJVD4OOONwb7LTyPXPhcfyn3stA28/K2CAhul3xrghAwQZXSB112UwrS327K0AFdAvXap2CSYF/lFuYRP2y6eAYr9r4v5QGs0iMr",
        "S-Cinetone Highlight Chroma Roll-off (smooth Y=192/256 highlight desaturation, untouched midtones/neutral)",
    ),
    "modern": (
        "a13e4122972ac36ac213fc9f3bc39e8c40717503e7bee0e08a86ae3e78e3681e",
        "eNrtk8sKwjAQRa9plTZNQ4UUQ33UqlB84cKNG/H/v8WlSDcqJo21UlCogrjwrE5mkruYIcA3uJTSeNY61wk8l8/Js9YJf15hFUJKvVeqUjOwWTewfUP6Bg7XwF+9ywwMjDvUU0DI3iDWzA3TyTAnWSDUiB5ANf5jjjo7jCkRYdCXUjbRj0TAFe4y3ey2GvzMT7m8GUjqBrZ9Vw/5IG/Ci4pnhGR2UbErLWQuAq5Hyr1BxzZ58XwYUhz38cSIEDCilpKLXvYsETS/PUs6DlgLmI4CBl9SrNLYAon4erzsNmB1vc+XcgVIWDMq",
        "Modern Sony 3D-LUT (S-Cinetone highlight roll-off + A7 IV rosy skin tones + deeper filmic skies & organic foliage)",
    ),
    "modern-v2": (
        "81d3c0c325c4b8704be26d5895d8c53d28df54c69b2d74ae8fea5d2b6ace2604",
        "eNrVk01rgzAYx5+qHb7EoDTS0BetrlDaTjwMcQfLLh799v0Gve5UxvCylhmT1FLaMTsY7Hf6+TzJP5jwAPwFx1Z6t1qHLoGHdrtyq/UJ/5VcUMacLPMFkSs5Ld4LXH/HiZJ4y0hSEVOUV09RpSitniqX8hPOAvtdA+VvUZuDweDg7/ZVHAQI66ZVA4RO/ICx5izns4bwCTwGmQCYDPs8p/7WEaqFeM6UUtqH6Yg4uMaIFy+vG0Ye+y7sd3EpJC2EbHMpxRVJuMhdSVGk0QDcKCvvnpTjnaOndA10bYNd8jsVgmXF4qJUmqxoFy2oDHAwu1Js+UON5wXrmWfCx1sw50IIcKkfpRH22KuQmM3qVTjUAT0ALCMHgU1NSBaBCsoIPz/G4x6oY2vz61H7Aox4aVo=",
        "Modern Sony 3D-LUT v2 (modern + 35% Y=0 deep-shadow chroma neutralization for clean blacks)",
    ),
}

# Post-color ISP: Chroma NR (NR_CNR) edge-preservation split (0x00030018/1a/4a, attr=0x08, Route A persistable)
# Keeps flat-area _cn untouched to kill color blotches while lowering edge _eg to ~55% at ISO 800-25600 so reds/skin/neon edges don't bleed.
CNR_0018_PA = 0x83A0CEA4  # +0x62..+0x77: rg_eg[11] (u16), +0xFA..+0xFF: bg_eg[0..2] (u16)
CNR_001A_PA = 0x83A0CFA4  # +0x00..+0x0F: bg_eg[3..10] (u16)
CNR_004A_PA = 0x83A105A4  # High-ISO NR Low path: +0x2C..+0x41: rg_eg[11], +0x58..+0x6D: bg_eg[11]
CNR_0018_MSHA = "b0491fe41e17738e99f0d4ed0174fc4a21a7bb6df88bbc006d00cdaa5f24e55c"
CNR_001A_MSHA = "d2dd86f1cc10525f339fefc352a8d3aea0fc20e594c6ee1957d3daee3d22e2fc"
CNR_004A_MSHA = "b22bc04a4a606248cd69aa20754ebce2df251c8e1900fc9147ee2a1c376a584c"
CNR_EDGE_PRESETS: Dict[str, Tuple[Tuple[int, ...], Tuple[int, ...], str]] = {
    "stock": (
        (6, 10, 16, 32, 48, 64, 72, 112, 144, 144, 144),
        (6, 6, 4, 4, 6, 13, 28, 40, 80, 192, 256),
        "Factory RX1 Chroma NR edge thresholds (identical to flat-area _cn)",
    ),
    "clean": (
        (6, 10, 14, 22, 28, 36, 40, 62, 79, 79, 79),
        (6, 6, 4, 4, 5, 8, 16, 22, 44, 106, 140),
        "Edge-preserving Chroma NR (~55% edge _eg at ISO 800-25600, flat-area _cn untouched)",
    ),
}


def lut3d_transform(cur: bytes, target_key: str) -> Tuple[str, bytes]:
    """Identify current 3D-LUT state by SHA-256 and build exact 1280B target via reversible XOR diff."""
    if len(cur) != LUT3D_SIZE:
        raise SystemExit(f"ABORT: 3D-LUT size {len(cur)} != {LUT3D_SIZE}.")
    cur_sha = hashlib.sha256(cur).hexdigest()
    cur_key = next((k for k, (sha, _, _) in LUT3D_PRESETS.items() if sha == cur_sha), None)
    if cur_key is None:
        raise SystemExit(f"ABORT: 0x00030004 3D-LUT SHA-256 {cur_sha[:16]}... does not match any known preset! Nothing written.")
    # Reconstruct bit-exact stock first
    cur_xor_b64 = LUT3D_PRESETS[cur_key][1]
    if cur_xor_b64 is None:
        stock = cur
    else:
        dx = zlib.decompress(base64.b64decode(cur_xor_b64))
        stock = bytes(a ^ b for a, b in zip(cur, dx))
    if hashlib.sha256(stock).hexdigest() != LUT3D_STOCK_SHA256:
        raise SystemExit("ABORT: internal 3D-LUT stock reconstruction mismatch!")
    want_sha, want_xor_b64, _ = LUT3D_PRESETS[target_key]
    if want_xor_b64 is None:
        out = stock
    else:
        dx = zlib.decompress(base64.b64decode(want_xor_b64))
        out = bytes(a ^ b for a, b in zip(stock, dx))
    if hashlib.sha256(out).hexdigest() != want_sha:
        raise SystemExit("ABORT: internal 3D-LUT target SHA-256 mismatch!")
    return cur_key, out


# Portrait-exclusive second hardware 5x9x9 YCbCr 3D-LUT (0x00030006 @ PA 0x83A0839C, 1280B; selected via 0x00030001/08 +0x2F1 = 0x02)
PORTRAIT_LUT_PA = 0x83A0839C
PORTRAIT_LUT_STOCK_SHA256 = "d29a66c4aeb00311ecf1957c4b07530da6ecb4bcd4df628627c59e70ba73ddd2"
PORTRAIT_LUT_PRESETS: Dict[str, Tuple[str, Optional[str], int, str]] = {
    "stock": (
        PORTRAIT_LUT_STOCK_SHA256,
        None,
        0x00,
        "Factory Portrait (shares 0x00030004 LUT #0, +0x2F1=0x00)",
    ),
    "classic-neg-v1": (
        "66e5a318233db957508d8a38d1fc89948e6a9e7222a2aa5c08d75dacb8185be5",
        "eNq9k11LwzAUhs/M0vUjDR2kLGzduulgzDm88Mab4f//F4KX3hRU6ke6muykdhSK7EMfKH16Ql6SnBTgP1C1bNuHjgsszxK4R+fcgX8HPWWyU0lACQohVY3YSnFUoFN3mTZy2gL7FhkiHDyEm9GytPOK4h3lszCVPM9f9cOAcdcPNCBkMkkNK2Q5n+6Y3UBsEAmAbwj3V6i/Xca0iDgaSykpjIci4hpvvbh/2Bh+3X5m349Zs3IAP7f5S9npSiUoH0plhzelrIU2VlhUK2xtSuiZQ36RVnhVCYxQ4vS6KE8oW0J6uyEdmHsQcXOkPJgMupiXrqaxD2/P6RxFCEDRTdmJafb1TPjQj40MXGD6Ui0vIwah9OF2kRK4GPK7q/WoA2QUbE7+g74BqZ1Tjw==",
        0x02,
        "Fuji Classic Negative v1 (legacy analytic model)",
    ),
    "classic-neg": (
        "de6c50f352ae40ccef829bf2bd5af3bfa318bf638f743e94ea1c9e0eca62b2fe",
        "eNqlVNtW20YUnatmdJcs37kkkOC2pKTmofz/I32DlYeupgXaBaYOTrCNZEuy5tIj8gndL3PWjPbW2XPOGWutRQjh1BoIrBWZMRBZgzEEBhmN+WugFfbbT4hSyMMIO5Jg6mEsosST3MXx4vHxce7Tlmu0NYk1WjUNqhKj6qoskRVGlcVLbhE2ui6LEukYW00aLFFB/SiKe32niMbDFgMq9x5bDIjRoEZ0Y9VO2YZUW6JqZRXN81AbTIioilBb6geRbXzE+8B26Xb4HelL9/vqr/Kimu0qleeQlnJcB8k2v27s0MNmV5phwLy39XbTHUayvN0WejhMvPVN1LKzQH8eRGkae+7qsSxWSq3X6y+qnC+/PT0tnsAywxjpJaTKCCbra62sQ8nur0ulqEvN/O7SdT0PqeXtZeG7dW03N79Vjd2s16un66rJn+fzxeJ+++3h71vAP4Rg0EPYY7QNEX+hjNF2TxHOOULUaEoZRYJYC4WqlnmRS6Srr7PF89Kjzvr+9mHe8R3ZfX+yP+4JTzqcEhBMIl86DLGXKMsiTyCsg2y01/OrXR1AIdH27mbuOGS7vr/+s2d2L/PPV1e/78v05gowOfSSg6MPv/w0OTzcH/QSISifTk/f7/sep1PAz71YsvPz8x96ttnZo4/HMVo859v+kG3+vbmbZ6vZ3R+frj/dJvlyMZ/dzxYJD0ImHLD5I9A/vHvbiaavmHSyM1hODlOUnoFgEnCen07PAjBZNwau7cvTyg3yalvkRRFJ5uDX+/G5F4UBwO/uHx2Mx3Ess9H+aG+QsqPOYNQbdeibSdrJoiTIOosGgIzShnOKGInCjFIuwyjujCn34zRJsq4IO70BoI9bfRgA97U21vAAmg8h3Sj8GjSihLGAo6FTwVUTypSnHUQoYdAOkiI4hU4WzBFcaMVlq4OhfhLoBGsjXEy5QPWu9DF1pMrls4cI7AzDTQj/iIxeVY6RgSAU1SXzfZ/jOsCI+owCO27TaJDGNQU7Fd5hqA/FJd4gl2CYSuqQkmAj0ANUGOnAdyk35fHJOBP1okBJGrqkKSoahuDDob5HKPTfpjJbMMP514os2gTlsqkeuJADufLdmXBJF3Vcf+/jdNJnuaDDaT+VuK7RYCBDeFo4C3AQcSRgQsEyrWtFYnDM6h11T0HZ3Snv3QWlQaCc4eSi2+sl6CCaXPT7mbQsOf61EwXYOmH3NMCxZ2WUjoIo8JEbdwfo/+I/sE2+LA==",
        0x02,
        "Fuji Classic Negative v2 (fitted to abpy/FujifilmCameraProfiles classic_neg vs Provia sRGB .cube, zero gray-axis chroma cast)",
    ),
    "gr-neg": (
        "e1519af7d4f123befabc0264cc7e3bea2848ede6d56c3ce80ab39e673ace23c8",
        "eNrVk09rwjAYh19Tu6ZJGlpIMfin1U0Q52SHXXaRff9v4X0XYYydjEt8k81VRNQh+FzyJPT9kTdJAa7Bek9+MHtyYmDrXwJvk/iSYhqEEZ9DSOJzCUGJzgqkv3VxI+dQYOHRGSIhRWSj7k/LX4gAISnjFlC6X9WOGTIdD7eMnqB0qL7t15HtBto5FcKKKvOB1jqGQVfl0pLOJ69vC8fR9ld+XK6aKydAdt4xlhtToayNQdmcFUiANHa4CTs8FFhkqTvkD+1FhhWOQpI2yjIIJDx8k0Iu3ZFKXnXamFfPhiWDz/d6jKIUoNhL2Yq77MeRYlCUTjoUxB3A9D4XkGkGz5M6AtKVLw/zXguiHl9c/Ad9A2UAPPY=",
        0x02,
        "Ricoh GR Negative Film (cool-neutral shadows + muted olive foliage + crisp cool skies + soft warm skin)",
    ),
    "classic-chrome-v1": (
        "fae3de1a098cd4af0ed3ad040136f4bfe59c6f38dcaa303f00dac3dbff844da6",
        "eNrdk89rgzAYhl+rrkZjUIg09JftVihtV3bYZZey//+/2M67dIyR0RW3fImOYQ+DFTz0geCTT3zRvAh0QXUiP3yeyGUEdkJ4zsP9Rhh6rcBDsz90FZjXqNQhwBjLzBI2uaprqaq6hA870Vq/msXBRRQnBkg1npbExrFazCzzWxSEHAMxkf5+Q7OPODcii2yilAoxGcpMGNh2+fC4I/78/H19fdq3J/9pNETVCjw2gceuAvOU0SG/qVoETUygTkgCz+sHJL737OTLTOwtE6gZMkFHKpLpIHB55WZWxHh/KRdOpIQTU4oVKns9lzHygmQQgV8Bq+uMI1Ux7palj95Q3N9sRx78UbI7+w/6BmLPTGM=",
        0x02,
        "Fuji Classic Chrome v1 (legacy analytic model)",
    ),
    "classic-chrome": (
        "354f2ea99027d7936c0a16de7779c40c81ac91f238d769727dffdd2d3aeaabab",
        "eNqlVMty4zYQHLwJkBRFWba0sXcP2Up5yznlEP//OXvz0Zt4H0nFjuW1KVGkiHdGzieki2R1gcBgZrqBnF9B5jmlhEQtcorxyFlOwUcfskwpBLA+FylF71wiZcrB25DAxOTt5BMt/aTKkhKBc1KCDGQRQog5g2qDsy5GyDz6aXSRkDrjkA2EqhzddCS4xTjYSDkk/9Q5ooT0w6Kk2dYyOx8oAFduP1qKAfPQ7UbGWJP95ChjvMEkvGRczmPwCZhQ8+htJELP2p4AEK5MfUii2B+23W6XQiSSCH7A7EIpjbtHstbC9Lcp2VMlkWDyWiq9u00NZVwX/ac5oRQjp3sXp/146LqHafd987DZPD4CkZoxmp4ATMEZ2d1kaJFMf3zM3CgWnu8+SiE4OCRW8uhs//tvPtrDbrvd3CTbPT0gvgzf//r6+e7u7itgzsfXkP8gaoK7IwEGQCkwBvQ4ApIe5yW3syFS7N2+GybPCTs8b7aDxCV81hjO9DEI4DNQBEZQPVbFKOc041cWpZKJY+bgvRsB5ZnGftTUTdunh7+7gvKw377siipOQ0IxaKVwdQaWrFCCZ6KCl7qQenmiptXFqi60CpOpVAYXraPJjkPf74wf90e8NGgvNJW3lIqp0EVpsG/lWdmUdGyXbz+8/3Bartqzdyfnq5It6nYtm5qKXmoNmGGIobPOOwtFf7RqDKrhWIWSUs54Uc0axEyVdTOfG2OUlnXbGH0pFOimnq1/YkBECYvF0mMw8Oh6IRhIZZoFY0JXVdWeM152z23bnql68XhUZ/XaQnS2fiU5ieroCBJjlASdQZ1x2BlG0Uoed6BAXOnRuHh4MNsqJHcYRovd6rebf5qSNSgP6pkpegdNDIlUjAuBfkfluJQi8sfjDw4X4rEBykmY6DPKPQwoxksz9befvnx7WDTdt5vPf65Pz/D0caqJj5wXildk9KyojKzC96HmktfCvR1mXLAW3pwPM8Zp8sP5fhaGYfeyud+TbPf9tns51C7lOFWzqsZqyBKPC5YMoj1Ygk2AX8xg2RqV+1n0ulozpuew1OWaXmliB8PXF4pm77xcGSJ8JFxUvDBTUmU1A5AatQckc7wpoLwCuMDbpPjxmhSLAvgPl9emKCS8ay6va2NkVifvfzWciKyq0yvghYZi1r4xVWNg7JYr+L/4F/A08Ds=",
        0x02,
        "Fuji Classic Chrome v2 (fitted to abpy/FujifilmCameraProfiles classic_chrome vs Provia sRGB .cube, zero gray-axis chroma cast)",
    ),
}


def portrait_lut_transform(cur: bytes, target_key: str) -> Tuple[str, bytes]:
    """Identify current 0x00030006 state by SHA-256 and build exact 1280B target via reversible XOR diff."""
    if len(cur) != LUT3D_SIZE:
        raise SystemExit(f"ABORT: Portrait 3D-LUT size {len(cur)} != {LUT3D_SIZE}.")
    cur_sha = hashlib.sha256(cur).hexdigest()
    cur_key = next((k for k, (sha, _, _, _) in PORTRAIT_LUT_PRESETS.items() if sha == cur_sha), None)
    if cur_key is None:
        raise SystemExit(f"ABORT: 0x00030006 Portrait 3D-LUT SHA-256 {cur_sha[:16]}... unknown! Nothing written.")
    cur_xor_b64 = PORTRAIT_LUT_PRESETS[cur_key][1]
    stock = cur if cur_xor_b64 is None else bytes(a ^ b for a, b in zip(cur, zlib.decompress(base64.b64decode(cur_xor_b64))))
    if hashlib.sha256(stock).hexdigest() != PORTRAIT_LUT_STOCK_SHA256:
        raise SystemExit("ABORT: internal Portrait 3D-LUT stock reconstruction mismatch!")
    want_sha, want_xor_b64, _, _ = PORTRAIT_LUT_PRESETS[target_key]
    out = stock if want_xor_b64 is None else bytes(a ^ b for a, b in zip(stock, zlib.decompress(base64.b64decode(want_xor_b64))))
    if hashlib.sha256(out).hexdigest() != want_sha:
        raise SystemExit("ABORT: internal Portrait 3D-LUT target SHA-256 mismatch!")
    return cur_key, out


# Hardware 10-bit Filmic Tone Curves (ToneTbl_Contrast @ PA 0x8395DF96..0x83961795, FL3 pair7, B&W pair4)
TONE_CONTRAST_SLOTS: Tuple[Tuple[str, int, str, str], ...] = (
    ("scinetone",      0x8395E796, "3097b814823c0fe2a5cb9da9445bcff9dc513bd333811e564f02e00ee16a6598", "Contrast -2: Sony S-Cinetone (whitepaper 3-piece log highlight roll-off, colour-science#978)"),
    ("classic-chrome", 0x8395EF96, "b8985922f1f4607961f62dfebeddc474ba3f06559365c0d5fb36a128692f9fb3", "Contrast -1: Fuji Classic Chrome (vs Provia sRGB .cube, abpy/FujifilmCameraProfiles)"),
    ("classic-neg",    0x8395FF96, "821f98743232dceee379bd5a6ad339d5b7b28708b452f2c7da18500926607ded", "Contrast +1: Fuji Classic Negative (vs Provia sRGB .cube, abpy/FujifilmCameraProfiles)"),
    ("vision3-250d",   0x83960796, "14979fff0ba59f137ec41d3bfa518fb48995613df1df6970b3fb19b4a6a36bb5", "Contrast +2: Kodak Vision3 250D / 2383 print (sjclijie/grmod-origin-luts)"),
)
# 33-knot 10-bit (0..1023) neutral 1D transfer curves extracted from open-source community .cube LUTs
TONE_CURVE_KNOTS_33: Dict[str, Tuple[int, ...]] = {
    "classic-chrome": (
        0, 14, 40, 71, 103, 135, 168, 201, 235, 270, 305, 339, 373, 409, 444, 480,
        517, 554, 590, 625, 659, 691, 723, 754, 784, 815, 845, 875, 905, 935, 964, 993, 1023,
    ),
    "classic-neg": (
        10, 29, 51, 79, 107, 134, 161, 190, 219, 252, 286, 324, 363, 407, 452, 498,
        546, 593, 638, 682, 724, 762, 797, 829, 859, 885, 910, 931, 952, 971, 989, 1002, 1023,
    ),
    "vision3-250d": (
        4, 11, 26, 57, 100, 140, 186, 228, 276, 312, 353, 394, 432, 476, 510, 550,
        592, 626, 668, 701, 738, 772, 804, 840, 864, 894, 913, 940, 957, 976, 994, 1009, 1023,
    ),
}
GAMMA_FL3_PAIRS: Tuple[Tuple[int, int, str], ...] = (
    (0x8394BDC2, 0x83945D26, "643b8d224f8fa60cd470b96c738800c523cc0fa773c896a257e961f96768430d"),
    (0x83953E92, 0x8394DDF6, "521bdbdd0bce5ff157bbb92f27922ba281735f9a79ff2c9de811d6733caacb82"),
    (0x8395BF62, 0x83955EC6, "582463f79b0f90acb2948ad84291a89d76f0b2cecf90cfb2543284a6ca6f3ea8"),
)
GAMMA_BW_PAIRS: Tuple[Tuple[int, str], ...] = (
    (0x83948D74, "1925e5dd03c979d8cd5113999fe59c89c31cb098be69e63d7ba31904b4252c68"),
    (0x83950E44, "6c443dc5f6f1768662a04f9b3dd2138ef84194773c9656903648ab554c445702"),
    (0x83958F14, "e75f87e7ba2a09e8042df72fc8df196dfaf1981b1b39bb932ecbffa6d0a66b7f"),
)


def make_filmic_tone_curve(mode: str) -> bytes:
    """Generate a smooth, strictly monotonic 1024-entry 10-bit (0..1023) hardware tone curve."""
    out = []
    if mode == "scinetone":
        # Sony S-Cinetone official whitepaper 3-piece transfer function (Matt Roberts / colour-science#978),
        # normalized over 0..100% diffuse reflectance (L_wp = srgb_to_lin(x) * 100/211).
        def _scine_raw(L: float) -> float:
            if L >= 0.24962451:
                return math.log10(max(L - 0.15158968, 1e-9)) * 0.31147377 + 1.01719286
            if L >= 0.01762172:
                return (L ** 0.37808537) * 1.53954886 - 0.20796195
            return L * 7.17441439
        white_norm = _scine_raw(100.0 / 211.0)
        for i in range(1024):
            x = i / 1023.0
            lin = x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
            y = _scine_raw(lin * (100.0 / 211.0)) / white_norm
            v = max(0, min(1023, int(round(y * 1023.0))))
            if out and v < out[-1]:
                v = out[-1]
            out.append(v)
    elif mode in TONE_CURVE_KNOTS_33:
        knots = TONE_CURVE_KNOTS_33[mode]
        n_seg = len(knots) - 1
        for i in range(1024):
            pos = (i / 1023.0) * n_seg
            k0 = min(int(pos), n_seg - 1)
            frac = pos - k0
            v = max(0, min(1023, int(round(knots[k0] * (1.0 - frac) + knots[k0 + 1] * frac))))
            if out and v < out[-1]:
                v = out[-1]
            out.append(v)
    else:
        raise ValueError(mode)
    out[-1] = 1023
    return pack("<1024H", *out)


def make_leica_bw_gamma(stock_bytes: bytes) -> bytes:
    """Apply a Leica Monochrom crisp S-curve onto RX1's isolated B&W Base Gamma (2048 x uint16)."""
    vals = unpack_from("<2048H", stock_bytes, 0)
    out = []
    for v in vals:
        y = v / 1023.0
        y2 = y - 0.042 * math.sin(2.0 * math.pi * y) * (1.0 - 0.35 * y)
        nv = max(0, min(1023, int(round(y2 * 1023.0))))
        if out and nv < out[-1]:
            nv = out[-1]
        out.append(nv)
    out[-1] = 1023
    return pack("<2048H", *out)


# Auto-Exposure / Program Line tables in volatile av-cam.bin .rodata (Psenzu engine @ 0xC368F800)
PLINE_P_PA = 0x8397E920  # table1[0] (202B, P-mode Still Capture Program Line)
PLINE_A_PA = 0x8397E9EA  # table1[1] (202B, A-mode Still Capture Program Line)
PLINE_SIZE = 202
PLINE_A_MASKED_SHA256 = "4053a34336aaf041d840345b12beea6ecec6dda3e667afde3f32090d4c41bf35"
PLINE_P_STOCK_SHA256 = "7ed136f6649b7cbd4a9f1e43c0f5d80bf85ec81d0001e601333385897e04fd5f"

ISO_AUTO_MIN_SS_TV: Dict[str, int] = {
    "1/60":  0x1600,
    "1/80":  0x1655,  # Factory stock
    "1/100": 0x16AB,
    "1/125": 0x1700,  # Recommended (~A7 III / RX1R II 'FAST')
    "1/160": 0x1755,
    "1/200": 0x17AB,
    "1/250": 0x1800,  # Action / Street (~A7 III / RX1R II 'FASTER')
    "1/500": 0x1900,
}

PLINE_P_PRESETS: Dict[str, Tuple[Tuple[Tuple[int, int, int], ...], str]] = {
    "stock": (
        (
            (0x1215, 0x0B00, 0x0600), (0x1215, 0x1300, 0x0600), (0x1215, 0x1300, 0x0800),
            (0x1215, 0x1655, 0x0800), (0x1400, 0x1655, 0x0800), (0x1400, 0x1655, 0x1000),
            (0x1500, 0x1655, 0x1000), (0x1500, 0x1700, 0x1000), (0x1600, 0x1700, 0x1000),
            (0x1600, 0x1B00, 0x1000), (0x1700, 0x1B00, 0x1000), (0x1700, 0x1C00, 0x1000),
            (0x1900, 0x1C00, 0x1000),
        ),
        "Factory RX1 P-mode (stops down to F/4.0 before raising ISO, F/5.6-F/8.0 @ 1/80-1/125s)",
    ),
    "wide": (
        (
            (0x1215, 0x0B00, 0x0600), (0x1215, 0x1300, 0x0600), (0x1215, 0x1300, 0x0800),
            (0x1215, 0x1700, 0x0800), (0x1215, 0x1700, 0x1000), (0x1215, 0x1A00, 0x1000),
            (0x1215, 0x1B00, 0x1000), (0x1300, 0x1B00, 0x1000), (0x1400, 0x1B00, 0x1000),
            (0x1400, 0x1BAA, 0x1000), (0x1500, 0x1C00, 0x1000), (0x1700, 0x1C00, 0x1000),
            (0x1900, 0x1C00, 0x1000),
        ),
        "Modern Wide-Aperture P-mode (holds F/2.0 + 1/125s through Auto-ISO down to ISO 100, then shutter up to 1/2000s before stopping down)",
    ),
    "street": (
        (
            (0x1215, 0x0B00, 0x0600), (0x1215, 0x1300, 0x0600), (0x1215, 0x1300, 0x0800),
            (0x1215, 0x1800, 0x0800), (0x1215, 0x1800, 0x1000), (0x1215, 0x1B00, 0x1000),
            (0x1300, 0x1B00, 0x1000), (0x1400, 0x1B00, 0x1000), (0x1400, 0x1BAA, 0x1000),
            (0x1500, 0x1C00, 0x1000), (0x1700, 0x1C00, 0x1000), (0x1900, 0x1C00, 0x1000),
        ),
        "Fast Street P-mode (holds F/2.0 + 1/250s through Auto-ISO to freeze motion)",
    ),
}


def build_pline_bytes(pts: Tuple[Tuple[int, int, int], ...]) -> bytes:
    """Pack a 202-byte Psenzu Program Line table with 0xFFFF unused tail slots & safety checks."""
    av = [0xFFFF] * 20
    nd = [0xFFFF] * 20
    tv = [0xFFFF] * 20
    agc = [0xFFFF] * 20
    sm = [0xFFFF] * 20
    prev_s = -1
    for i, (a, t, g) in enumerate(pts):
        s = (a + 0x1000 + t + g) & 0xFFFF
        if s < prev_s:
            raise ValueError(f"Non-monotonic Program Line at pt{i}")
        prev_s = s
        av[i], nd[i], tv[i], agc[i], sm[i] = a, 0x1000, t, g, s
    return pack("<H20H20H20H20H20H", len(pts), *av, *nd, *tv, *agc, *sm)

# Live Simplified Chinese UI string resource (string_simplifiedchinese.uxc mapped in im.elf)
UXC_ZH_VA_CANDIDATES: Tuple[int, ...] = (0x44498000, 0x448C8000)  # CN2, 0080812110
UXC_ZH_PAGES: Dict[int, str] = {
    0x2000: "426919d23dfc2865186b0a127c4b78ffb1a4e02a9ae3cff6912bf604ea03e231",
    0x3000: "9c511838964b94b0cdb0f39d2c459b0ff87c2829dc0765aa60d0ef190f4d7943",
}
# (label, page_offset, offset_within_page, stock_utf8, patched_utf8)
UXC_ZH_FL_RENAMES: Tuple[Tuple[str, int, int, bytes, bytes], ...] = (
    ("Vivid(1) -> VV2",   0x2000, 0x910, "生动".encode("utf-8"), b"VV2\x00\x00\x00"),
    ("Neutral -> IN",     0x2000, 0x91C, "中性".encode("utf-8"), b"IN\x00\x00\x00\x00"),
    ("Clear -> SH",       0x2000, 0x928, "清澈".encode("utf-8"), b"SH\x00\x00\x00\x00"),
    ("Deep -> GR+",       0x2000, 0x934, "深色".encode("utf-8"), b"GR+\x00\x00\x00"),
    ("Light -> FL3",      0x2000, 0x940, "轻淡".encode("utf-8"), b"FL3\x00\x00\x00"),
    ("Sunset(1) -> FL",   0x2000, 0x964, "黄昏".encode("utf-8"), b"FL\x00\x00\x00\x00"),
    ("Autumn(1) -> FL2",  0x2000, 0x970, "红叶".encode("utf-8"), b"FL2\x00\x00\x00"),
    ("Autumn(2) -> FL2",  0x2000, 0x9A4, "红叶".encode("utf-8"), b"FL2\x00\x00\x00"),
    ("Vivid(CS) -> VV2",  0x3000, 0x340, "生动".encode("utf-8"), b"VV2\x00\x00\x00"),
    ("Sunset(CS) -> FL",  0x3000, 0x364, "黄昏".encode("utf-8"), b"FL\x00\x00\x00\x00"),
)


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


@dataclass(frozen=True)
class ColorSlotSpec:
    key: str
    display_name: str
    enum_id: int
    mtx_off: int
    hs_still_off: int
    hs_movie_off: int
    stock_mtx: bytes
    stock_hs_still: bytes
    stock_hs_movie: bytes


@dataclass(frozen=True)
class ColorPresetSpec:
    key: str
    description: str
    mtx: bytes
    hs_still: bytes
    hs_movie: bytes
    camera_tips: str


# Exact 4 KiB page SHA-256 fingerprints for DSC-RX1 firmware 1.00
# (computed over each stock 4096-byte page with ALL known PatchWord offsets on that page zeroed).
PAGE_FINGERPRINTS: Dict[Tuple[str, int], str] = {
    ("libObj.so",    0xCF3000): "783e29fb80a71ae006770aa52090ef08c8f1ca0e16ff5b30dbf25303e808cd8d",
    ("libObj.so",    0xCF6000): "9498613159cf35c6ac47ae823bf29e33dae7ff3b883105946f7692e964e1033f",
    ("libSysDef.so", 0x029000): "5de73c954675a5d192b8fb949147c582fad1845ec572ce9f0bed73d864bd174e",
    ("libSysDef.so", 0x02A000): "859a56beab0e632156d41d4c2567816c9e478df220da74890d3e0fb24c46f936",
    ("libSysDef.so", 0x044000): "126797e7d0eb03c22a2a44cec844b2cd1fcbef6e66b47d04b2ce3f47851f483a",
    ("libSysDef.so", 0x045000): "68698b4daf02f7c16d96b06ecb127e32575af5b6da78783a2fbb303fdfc13c00",
    ("libSysDef.so", 0x04F000): "7e172cfac69b3ee598fcba297084d27ab3639b6163205feab871007f59b28df8",
    ("libSysDef.so", 0x050000): "0934ab37dff535b084500c99f24fc34f40c394347892a54c8eeb2fd3b89b73c9",
    ("libSysDef.so", 0x052000): "608d5e2ae90f50a4e8633358f70f5411729fce23c84fcd15f8f2bd215897b9a7",
    ("libSysDef.so", 0x057000): "3335bd57a9bda10c6757228630136ee1a6e9764086046a65965f42fcf1c69529",
    ("libSysDef.so", 0x058000): "0b953c9d3488179ae49c4ab6fa6e37d7545baa5478e3c05a5ac82718d49b1b5b",
    ("libSysDef.so", 0x059000): "e3d4ba7c716b3f1abcafc04bcd3d052f3b14df4ce3009c4d8342878e2396317a",
    ("libSysDef.so", 0x05C000): "e93304fdfa1c69ef9d73c87723979a01c7d9b40b1d84fad62beece295bd8ea51",
}

# All verified pure-data 32-bit patch words (32 active + 1 legacy v1.0 cleanup guard):
#   - libSysDef.so (.data DefInh::sm_refTbl, VA bias +0x8000):
#     Clears ONLY factor 0x644 (bit 4 = 0x10, RAW+JPEG); RAW-only factor 0x643 (bit 3 = 0x08) stays intact.
#   - libObj.so (.rodata ObjCamera conflict tables fn3/fn4):
#     Unlinks 0x957b (STILL_FILE_FORMAT) <-> selected feature parameter IDs by duplicating slot 0.
ALL_PATCHES: List[PatchWord] = [
    # Smart Teleconverter (clean 12 words) & shared EZoom gates
    PatchWord("libSysDef feat 0x157 (EZoom gate)",       ("teleconverter", "ciz"), "libSysDef.so", 0x029E3C, LIBSYSDEF_VA + 0x031E3C, 0x00000038, 0x00000028),
    PatchWord("libSysDef feat 0x159 (CIZ 0x5b)",         ("teleconverter", "ciz"), "libSysDef.so", 0x02A074, LIBSYSDEF_VA + 0x032074, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x15a (DZoom 0x5c)",       ("teleconverter", "ciz"), "libSysDef.so", 0x02A190, LIBSYSDEF_VA + 0x032190, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x15b (SZoom 0x5d)",       ("teleconverter",),       "libSysDef.so", 0x02A2AC, LIBSYSDEF_VA + 0x0322AC, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x2dd (EZoom UI)",         ("teleconverter", "ciz"), "libSysDef.so", 0x044EE4, LIBSYSDEF_VA + 0x04CEE4, 0x00009818, 0x00009808),
    PatchWord("libSysDef feat 0x38a (SmartTele)",        ("teleconverter",),       "libSysDef.so", 0x050ED0, LIBSYSDEF_VA + 0x058ED0, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x432 (Smart 1.4x)",       ("teleconverter",),       "libSysDef.so", 0x05C930, LIBSYSDEF_VA + 0x064930, 0x00800018, 0x00800008),
    PatchWord("libSysDef feat 0x433 (Smart 2.0x)",       ("teleconverter",),       "libSysDef.so", 0x05CA4C, LIBSYSDEF_VA + 0x064A4C, 0x00800018, 0x00800008),
    PatchWord("libObj fn3(0x9798) parent 0x957b",        ("teleconverter",),       "libObj.so",    0xCF6C5C, LIBOBJ_VA + 0xCF6C5C,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x9798",         ("teleconverter",),       "libObj.so",    0xCF3B00, LIBOBJ_VA + 0xCF3B00,    0x00009798, 0x0000957A),
    PatchWord("libObj fn3(0x9533) parent 0x957b",        ("teleconverter", "ciz"), "libObj.so",    0xCF6CF8, LIBOBJ_VA + 0xCF6CF8,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x9533",         ("teleconverter", "ciz"), "libObj.so",    0xCF3B04, LIBOBJ_VA + 0xCF3B04,    0x00009533, 0x0000957A),

    # Clear Image Zoom & Digital Zoom extra (+6 words over teleconverter)
    PatchWord("libSysDef feat 0x39e (SuperRes gate)",    ("ciz",),                 "libSysDef.so", 0x052500, LIBSYSDEF_VA + 0x05A500, 0x00000038, 0x00000028),
    PatchWord("libSysDef feat 0x3fd (Zoom key gate 1)",  ("ciz",),                 "libSysDef.so", 0x058E64, LIBSYSDEF_VA + 0x060E64, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x3fe (Zoom key gate 2)",  ("ciz",),                 "libSysDef.so", 0x058F80, LIBSYSDEF_VA + 0x060F80, 0x00000018, 0x00000008),
    PatchWord("libSysDef feat 0x402 (Zoom UI precheck)", ("ciz",),                 "libSysDef.so", 0x0593F0, LIBSYSDEF_VA + 0x0613F0, 0x00000018, 0x00000008),
    PatchWord("libObj fn3(0x9789) parent 0x957b",        ("ciz",),                 "libObj.so",    0xCF6D10, LIBOBJ_VA + 0xCF6D10,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x9789",         ("ciz",),                 "libObj.so",    0xCF3B08, LIBOBJ_VA + 0xCF3B08,    0x00009789, 0x0000957A),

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

    # Soft Skin Effect (3 words)
    PatchWord("libSysDef feat 0x2de (Soft Skin)",        ("soft-skin",),           "libSysDef.so", 0x045000, LIBSYSDEF_VA + 0x04D000, 0x00009818, 0x00009808),
    PatchWord("libObj fn3(0x963c) parent 0x957b",        ("soft-skin",),           "libObj.so",    0xCF6DD8, LIBOBJ_VA + 0xCF6DD8,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x963c",         ("soft-skin",),           "libObj.so",    0xCF3B0C, LIBOBJ_VA + 0xCF3B0C,    0x0000963C, 0x0000957A),

    # Auto Portrait Framing in RAW+JPEG (4 words; serial DMM buffer verified)
    PatchWord("libSysDef feat 0x3f6 (AutoFraming 1)",    ("auto-framing",),        "libSysDef.so", 0x0586A0, LIBSYSDEF_VA + 0x0606A0, 0x00C09EB8, 0x00C09EA8),
    PatchWord("libSysDef feat 0x3f8 (AutoFraming 2)",    ("auto-framing",),        "libSysDef.so", 0x0588D8, LIBSYSDEF_VA + 0x0608D8, 0x00C09EB8, 0x00C09EA8),
    PatchWord("libObj fn3(0x9868) parent 0x957b",        ("auto-framing",),        "libObj.so",    0xCF6E68, LIBOBJ_VA + 0xCF6E68,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x9868",         ("auto-framing",),        "libObj.so",    0xCF3B14, LIBOBJ_VA + 0xCF3B14,    0x00009868, 0x0000957A),

    # Retro Date Stamp RAW+JPEG conflict unlink (2 words; pair with --date-stamp)
    PatchWord("libObj fn3(0x970a) parent 0x957b",        ("date-stamp",),          "libObj.so",    0xCF6E54, LIBOBJ_VA + 0xCF6E54,    0x0000957B, 0x0000A00D),
    PatchWord("libObj fn4(0x957b) child 0x970a",         ("date-stamp",),          "libObj.so",    0xCF3B10, LIBOBJ_VA + 0xCF3B10,    0x0000970A, 0x0000957A),

    # Legacy v1.0 cleanup guard: feat 0x384 is multi-frame Rich-tone Monochrome; never unlocked,
    # and automatically restored to stock 0x00800018 if previously patched by the v1.0 15-word script.
    PatchWord(
        "libSysDef feat 0x384 (RichToneMono guard)",
        (),
        "libSysDef.so",
        0x050828,
        LIBSYSDEF_VA + 0x058828,
        0x00800018,
        0x00800008,
        legacy_cleanup_only=True,
    ),
]

VALID_FEATURES = ("teleconverter", "picture-effect", "picture-effect-core", "ciz", "soft-skin", "auto-framing", "date-stamp", "all", "none")

# Hidden Retro Date Stamp live AV RAM (AV 0x406E Mode @ 0x83A02A14, AV 0x406F Style @ 0x83A02A18)
AV_DATE_STAMP_ANCHOR_PA = 0x83A02A10
AV_DATE_STAMP_MASKED_SHA256 = "4cbbd8ca5215b8d161aec181a74b694f4e24b001d5b081dc0030ed797a8973e0"
DATE_STAMP_MODES: Dict[str, Tuple[int, int]] = {
    "off": (0, 0),
    "ymd": (1, 0),  # YYYY/MM/DD
    "mdy": (1, 1),  # MM/DD/YYYY
    "dmy": (1, 2),  # DD/MM/YYYY
}

# Isolated Creative Style slots in AV RAM tables 0x00030001 (0xc3a0709c) & 0x00030008 (0xc3a08d9c)
COLOR_SLOTS: Dict[str, ColorSlotSpec] = {
    "sunset": ColorSlotSpec(
        key="sunset",
        display_name="Sunset / 黄昏 (Enum 9, isolated)",
        enum_id=9,
        mtx_off=0x090,
        hs_still_off=0x178,
        hs_movie_off=0x220,
        stock_mtx=bytes.fromhex("6a058dfe0900feff6005a2fe6600dbfebf04"),
        stock_hs_still=bytes.fromhex("c0cee2b0dceee0dc101dd436fef309fa0d15cf120fea14f8"),
        stock_hs_movie=bytes.fromhex("d6e3ffc1dbece1d9141cd94405fb0f02190fd60d10ea13f7"),
    ),
    "autumn": ColorSlotSpec(
        key="autumn",
        display_name="Autumn Leaves / 红叶 (Enum 11, isolated)",
        enum_id=11,
        mtx_off=0x45A,
        hs_still_off=0x4E0,
        hs_movie_off=0x558,
        stock_mtx=bytes.fromhex("ba053dfe0900d6ff8805a2fe3e00effed304"),
        stock_hs_still=bytes.fromhex("bdd7cbd7e1e4e5d0021bd62402fa0b040406dafa09ef08f7"),
        stock_hs_movie=bytes.fromhex("d7e9eee5e0e2e5ce061bd82403fb0a050d02e0f70aef08f6"),
    ),
    "light": ColorSlotSpec(
        key="light",
        display_name="Light / 轻淡 (Enum 8, isolated)",
        enum_id=8,
        mtx_off=0x448,
        hs_still_off=0x4C8,
        hs_movie_off=0x540,
        stock_mtx=bytes.fromhex("920565fe0900eaff3805defe2a00b7ff1f04"),
        stock_hs_still=bytes.fromhex("dac0f1b4d6f4d4d80221d63a02f612060806cf0509ee1bf9"),
        stock_hs_movie=bytes.fromhex("eed80cc7d6f2d5d50520da3802f711080f01d9fe09ee1af8"),
    ),
    "vivid": ColorSlotSpec(
        key="vivid",
        display_name="Vivid / 生动 (Enum 1, isolated)",
        enum_id=1,
        mtx_off=0x05A,
        hs_still_off=0x118,
        hs_movie_off=0x1C0,
        stock_mtx=bytes.fromhex("2e05c9fe0900eaff4c05cafe3e002bff9704"),
        stock_hs_still=bytes.fromhex("d0d8eddddcf2e8da081ad41e04f708030d04d4f60bed08f2"),
        stock_hs_movie=bytes.fromhex("e6ef0feddbf1e9d80c18d41e05f8070516fedbf20cec07f1"),
    ),
    "neutral": ColorSlotSpec(
        key="neutral",
        display_name="Neutral / 中性 (Enum 2, isolated)",
        enum_id=2,
        mtx_off=0x0EA,
        hs_still_off=0x480,
        hs_movie_off=0x4F8,
        stock_mtx=bytes.fromhex("9402250147006f00310360005500f000bb02"),
        stock_hs_still=bytes.fromhex("e4c9fed8c9dbd0c80220d61c02fa08040606d6f806f30cf5"),
        stock_hs_movie=bytes.fromhex("fbe01fe9c9dad1c6041ed61b02fa07050c01e0f307f20cf5"),
    ),
    "clear": ColorSlotSpec(
        key="clear",
        display_name="Clear / 清澈 (Enum 6, isolated)",
        enum_id=6,
        mtx_off=0x424,
        hs_still_off=0x498,
        hs_movie_off=0x510,
        stock_mtx=bytes.fromhex("560579fe3100c2ff380506ff46009bff1f04"),
        stock_hs_still=bytes.fromhex("ccbed9b7c6dbc9cefd25d63702fa07ff0306d50208f406f4"),
        stock_hs_movie=bytes.fromhex("e1d5f3cac5d9c9cc0024d93602fb06000901dafd09f406f3"),
    ),
    "deep": ColorSlotSpec(
        key="deep",
        display_name="Deep / 深色 (Enum 7, isolated)",
        enum_id=7,
        mtx_off=0x436,
        hs_still_off=0x4B0,
        hs_movie_off=0x528,
        stock_mtx=bytes.fromhex("ba05d9fd6d00eaff4c05cafe3600abff1f04"),
        stock_hs_still=bytes.fromhex("ddb4f4b0d3efd6dc0228d63a02fa0d01060cd10008f117f5"),
        stock_hs_movie=bytes.fromhex("f1cc0fc4d3edd7d90527d93702fb0c030d07daf908f116f4"),
    ),
    "portrait": ColorSlotSpec(
        key="portrait",
        display_name="Portrait / 肖像 (Enum 4, isolated)",
        enum_id=4,
        mtx_off=0x07E,
        hs_still_off=0x148,
        hs_movie_off=0x1F0,
        stock_mtx=pack("<9h", 1386, -371, 9, -2, 1376, -350, 102, -293, 1215),
        stock_hs_still=bytes.fromhex("c0cee2b0dceee0dc101dd436fef309fa0d15cf120fea14f8"),
        stock_hs_movie=bytes.fromhex("d6e3ffc1dbece1d9141cd94405fb0f02190fd60d10ea13f7"),
    ),
}

COLOR_PRESETS: Dict[str, ColorPresetSpec] = {
    "smoke-test": ColorPresetSpec(
        key="smoke-test",
        description="0.1s ISP verification: strong RGB cyclic hue swap (R->G->B->R), neutral gray strictly preserved (row sum == 1024).",
        mtx=bytes.fromhex("cd006600cd02cd020001330066009a020001"),
        hs_still=bytes.fromhex("d5c9eaccddeee2dd021bd61402fa0b040406dafa09f108f3"),
        hs_movie=bytes.fromhex("ebe008ddddece3db041ad82302fb0a050b01e1f609f107f2"),
        camera_tips="Switch Creative Style to the target slot: colorful objects swap R/G/B immediately while gray/white stays neutral.",
    ),
    "fl-v2": ColorPresetSpec(
        key="fl-v2",
        description="Sony A7M5 FL fitted via 751K/sony-look-bridge 64^3 LUT (CC24 ΔE2000: 5.89->2.90, 1200-gamut: 9.33->4.16, neutral gray preserved).",
        mtx=bytes.fromhex("3d0568ff5bffdcff6e05b6fe0fff71028002"),
        hs_still=bytes.fromhex("afc2f9cbb5c5b6c6021bd61402fa0b040406dafa09f108f3"),
        hs_movie=bytes.fromhex("c5d917dcb5c3b7c4041ad82302fb0a050b01e1f609f107f2"),
        camera_tips="Recommended in-slot tweaks (matched to A7M5 FL tone curve): Contrast +1 or +2, Saturation 0, Sharpness -1, DRO Lv2..Lv3.",
    ),
    "fl2-v2": ColorPresetSpec(
        key="fl2-v2",
        description="Sony A7M5 FL2 fitted via 751K/sony-look-bridge 64^3 LUT (CC24 ΔE2000: 5.25->2.84, 1200-gamut: 8.73->3.27, neutral gray preserved).",
        mtx=bytes.fromhex("c70420ff190047001705a2fe8bffa101d402"),
        hs_still=bytes.fromhex("dfaad5dca6cdb8bc021bd61402fa0b040406dafa09f108f3"),
        hs_movie=bytes.fromhex("f5c1f3eda6cbb9ba041ad82302fb0a050b01e1f609f107f2"),
        camera_tips="Recommended in-slot tweaks (matched to A7M5 FL2 lifted-black curve): Contrast -1 or 0, Saturation 0, Sharpness -1, DRO Lv3..Lv4.",
    ),
    "fl3-v2": ColorPresetSpec(
        key="fl3-v2",
        description="Sony A7M5 FL3 fitted via 751K/sony-look-bridge 64^3 LUT (CC24 ΔE2000: 6.54->2.92, 1200-gamut: 8.87->2.93, neutral gray preserved).",
        mtx=bytes.fromhex("d404e6fe46000300a80455ff1fffdd010403"),
        hs_still=bytes.fromhex("adcdfec2afd3b6c6021bd61402fa0b040406dafa09f108f3"),
        hs_movie=bytes.fromhex("c3e41cd3afd1b7c4041ad82302fb0a050b01e1f609f107f2"),
        camera_tips="Recommended in-slot tweaks (matched to A7M5 FL3 airy curve): Contrast -1 or -2, Saturation 0, Sharpness -1, DRO Lv4..Lv5.",
    ),
    "fl-v1": ColorPresetSpec(
        key="fl-v1",
        description="[Legacy v1] Hand-tuned FL approximation.",
        mtx=bytes.fromhex("2e05a6fe2c00d4ff4005ecfee4ff2000fc03"),
        hs_still=bytes.fromhex("d8c0ecc4ccecdcd6021bd61402fa0b040406dafa09f108f3"),
        hs_movie=bytes.fromhex("eed80ad4cceaddd4041ad82302fb0a050b01e1f609f107f2"),
        camera_tips="Legacy v1 preset.",
    ),
    "fl2-v1": ColorPresetSpec(
        key="fl2-v1",
        description="[Legacy v1] Hand-tuned FL2 approximation.",
        mtx=bytes.fromhex("2605b0fe2a00f2ffe4042afff2ff2e00e003"),
        hs_still=bytes.fromhex("dac2f0c0cee0d2cf021cd62202fa0a040506d9fb09f10af5"),
        hs_movie=bytes.fromhex("f0d90ed1ceded3cd041bd82202fb09050c01e0f709f109f4"),
        camera_tips="Legacy v1 preset.",
    ),
    "fl3-v1": ColorPresetSpec(
        key="fl3-v1",
        description="[Legacy v1] Hand-tuned FL3 approximation.",
        mtx=bytes.fromhex("4c058efe2600eeff1405fefe08000c00ec03"),
        hs_still=bytes.fromhex("dec6f4c6d2e8d6d4021bd61402fa0b040406dafa09f108f3"),
        hs_movie=bytes.fromhex("f4de12d6d2e6d7d2041ad82302fb0a050b01e1f609f107f2"),
        camera_tips="Legacy v1 preset.",
    ),
    "bw-red25a": ColorPresetSpec(
        key="bw-red25a",
        description="Tri-X / Red 25A optical-filter monochrome (75% R + 22% G + 3% B luminance, dark skies, luminous skin, zero chroma).",
        mtx=bytes.fromhex("0003e00020000003e00020000003e0002000"),
        hs_still=bytes.fromhex("d5c9eacc80808080021bd624000000000406dafa00000000"),
        hs_movie=bytes.fromhex("eff70bf680808080050bd70e00000000f902e1f700000000"),
        camera_tips="Recommended in-slot tweaks: Contrast +1 or +2, Sharpness 0 or -1, DRO Lv1..Lv2.",
    ),
    "bw-orange21": ColorPresetSpec(
        key="bw-orange21",
        description="Wratten #21 Orange optical-filter monochrome (57.5% R + 42.5% G + 0% B, smooth skin, classic street B&W).",
        mtx=bytes.fromhex("4d02b30100004d02b30100004d02b3010000"),
        hs_still=bytes.fromhex("d5c9eacc80808080021bd624000000000406dafa00000000"),
        hs_movie=bytes.fromhex("eff70bf680808080050bd70e00000000f902e1f700000000"),
        camera_tips="Recommended in-slot tweaks: Contrast +1, Sharpness 0, DRO Lv1..Lv2.",
    ),
    "bw-yellow8": ColorPresetSpec(
        key="bw-yellow8",
        description="Wratten #8 K2 Yellow optical-filter monochrome (34.9% R + 62.9% G + 2.2% B, natural sky & cloud separation).",
        mtx=bytes.fromhex("650184021700650184021700650184021700"),
        hs_still=bytes.fromhex("d5c9eacc80808080021bd624000000000406dafa00000000"),
        hs_movie=bytes.fromhex("eff70bf680808080050bd70e00000000f902e1f700000000"),
        camera_tips="Recommended in-slot tweaks: Contrast 0 or +1, Sharpness 0, DRO Lv2.",
    ),
    "bw-green11": ColorPresetSpec(
        key="bw-green11",
        description="Wratten #11 X1 Green optical-filter monochrome (17.7% R + 75.4% G + 6.9% B, sculpted portraits & luminous foliage).",
        mtx=bytes.fromhex("b50004034700b50004034700b50004034700"),
        hs_still=bytes.fromhex("d5c9eacc80808080021bd624000000000406dafa00000000"),
        hs_movie=bytes.fromhex("eff70bf680808080050bd70e00000000f902e1f700000000"),
        camera_tips="Recommended in-slot tweaks: Contrast +1, Sharpness 0, DRO Lv2.",
    ),
    "in-v1": ColorPresetSpec(
        key="in-v1",
        description="Sony IN (Instant) film look: gentle matte low saturation, cool-tinted shadows, warm nostalgic skin (row sums = 1024).",
        mtx=pack("<9h", 1240, -240, 24, -16, 1210, -170, 40, -148, 1132),
        hs_still=bytes.fromhex("d4c4e2c2c0d4c6c40414d21800000000f806d8f600000000"),
        hs_movie=bytes.fromhex("d4c4e2c2c0d4c6c40414d21800000000f806d8f600000000"),
        camera_tips="Recommended in-slot tweaks: Contrast -1 (Classic Neg curve), Sharpness -1, DRO Lv3.",
    ),
    "sh-v1": ColorPresetSpec(
        key="sh-v1",
        description="Sony SH (Soft Highkey) airy Japanese pastel look: clean desaturated tones & luminous soft highlights (row sums = 1024).",
        mtx=pack("<9h", 1180, -172, 16, -12, 1176, -140, 28, -96, 1092),
        hs_still=bytes.fromhex("d8cce6cabcd2c0c20010d614000000000004dcf800000000"),
        hs_movie=bytes.fromhex("d8cce6cabcd2c0c20010d614000000000004dcf800000000"),
        camera_tips="Recommended in-slot tweaks: Exposure Comp +0.7 EV, Contrast -2 (Portra curve), DRO Lv4.",
    ),
    "vv2-v1": ColorPresetSpec(
        key="vv2-v1",
        description="Sony VV2 (Vivid 2) modern punchy yet clean color: vibrant skies & warm reds without 2012 oversaturation (row sums = 1024).",
        mtx=pack("<9h", 1460, -424, -12, -48, 1412, -340, 16, -216, 1224),
        hs_still=bytes.fromhex("d5c9eaccdeeeece2021bd624000000000406dafa00000000"),
        hs_movie=bytes.fromhex("d5c9eaccdeeeece2021bd624000000000406dafa00000000"),
        camera_tips="Recommended in-slot tweaks: Contrast +1 (Leica curve), Sharpness 0, DRO Lv2.",
    ),
    "in-v2": ColorPresetSpec(
        key="in-v2",
        description="Sony a7 V IN (Instant) v2 — quantitatively fitted via CIEDE2000 to 751K/sony-look-bridge IN.cube (CC24 chroma-ΔE2000 11.67->5.77, row sums = 1024).",
        mtx=pack("<9h", 1587, -562, -1, 58, 998, -32, -10, 61, 973),
        hs_still=bytes.fromhex("1408cca1dfe3b3b8021bd61402fa0b040406dafa09f108f3"),
        hs_movie=bytes.fromhex("1408cca1dfe3b3b8021bd61402fa0b040406dafa09f108f3"),
        camera_tips="Recommended in-slot tweaks: Contrast -1 (Classic Neg curve), Sharpness -1, DRO Lv3.",
    ),
    "sh-v2": ColorPresetSpec(
        key="sh-v2",
        description="Sony a7 V SH (Soft Highkey) v2 — quantitatively fitted via CIEDE2000 to 751K/sony-look-bridge SH.cube (CC24 chroma-ΔE2000 9.22->5.79, row sums = 1024).",
        mtx=pack("<9h", 1578, -547, -7, 43, 1210, -229, 22, 45, 957),
        hs_still=bytes.fromhex("dcf6afa1d9dad4c1021bd61402fa0b040406dafa09f108f3"),
        hs_movie=bytes.fromhex("dcf6afa1d9dad4c1021bd61402fa0b040406dafa09f108f3"),
        camera_tips="Recommended in-slot tweaks: Exposure Comp +0.7 EV, Contrast -2 (Portra curve), DRO Lv4.",
    ),
    "vv2-v2": ColorPresetSpec(
        key="vv2-v2",
        description="Sony a7 V VV2 (Vivid 2) v2 — quantitatively fitted via CIEDE2000 to 751K/sony-look-bridge VV2.cube (CC24 chroma-ΔE2000 6.72->4.35, row sums = 1024).",
        mtx=pack("<9h", 1519, -374, -121, -72, 1325, -229, -4, -2, 1030),
        hs_still=bytes.fromhex("effcfcc5e7e1ccc6021bd61402fa0b040406dafa09f108f3"),
        hs_movie=bytes.fromhex("effcfcc5e7e1ccc6021bd61402fa0b040406dafa09f108f3"),
        camera_tips="Recommended in-slot tweaks: Contrast +1 (Leica curve), Sharpness 0, DRO Lv2.",
    ),
    "gr-pos": ColorPresetSpec(
        key="gr-pos",
        description="Ricoh GR Positive Film v1 (legacy analytic model, row sums = 1024).",
        mtx=pack("<9h", 1492, -456, -12, -56, 1424, -344, 44, -264, 1244),
        hs_still=bytes.fromhex("d2c6e6c4daf0e0e6061ed02800000000fc08d4f400000000"),
        hs_movie=bytes.fromhex("d2c6e6c4daf0e0e6061ed02800000000fc08d4f400000000"),
        camera_tips="Recommended in-slot tweaks: Contrast +1 or +2, Sharpness 0, DRO Lv1..Lv2.",
    ),
    "gr-pos-v2": ColorPresetSpec(
        key="gr-pos-v2",
        description="Ricoh GR II Positive Film v2 — quantitatively fitted via CIEDE2000 to tokim25/gr2-positive-lightroom GR-II-Positive.xmp 32^3 LUT (CC24 chroma-ΔE2000 4.15->2.81, 1200-gamut 6.62->4.02, row sums = 1024).",
        mtx=pack("<9h", 1448, -204, -220, 19, 1320, -315, -33, 392, 665),
        hs_still=bytes.fromhex("d3ceedc3d9e5d3cf021bd61402fa0b040406dafa09f108f3"),
        hs_movie=bytes.fromhex("d3ceedc3d9e5d3cf021bd61402fa0b040406dafa09f108f3"),
        camera_tips="Recommended in-slot tweaks: Contrast +1 or +2, Sharpness 0, DRO Lv1..Lv2.",
    ),
    "classic-neg": ColorPresetSpec(
        key="classic-neg",
        description="Fuji Classic Negative v2 (P/A/S/M Creative Style slot, e.g. Portrait) — quantitatively fitted via CIEDE2000 to abpy/FujifilmCameraProfiles classic_neg vs Provia .cube (CC24 chroma-ΔE2000 6.36->2.56, 1200-gamut 9.34->3.12, row sums = 1024).",
        mtx=pack("<9h", 1525, -896, 395, 75, 886, 63, -145, 282, 887),
        hs_still=bytes.fromhex("d6c3e8c7d9efd7d3021bd61402fa0b040406dafa09f108f3"),
        hs_movie=bytes.fromhex("d6c3e8c7d9efd7d3021bd61402fa0b040406dafa09f108f3"),
        camera_tips="Recommended in-slot tweaks: Contrast +1 (Classic Neg curve), Sharpness -1, DRO Lv2..Lv3.",
    ),
}

# Hidden Picture Profile live color engine (AV 0x4066 @ 0x83A026E0..0x83A02707):
# 6-axis Color Depth (R,G,B,C,M,Y @ +0x10..+0x15), PP Sat (+0x16), Color Phase/Hue (+0x17)
AV_PP_BASE_PA = 0x83A026E0
AV_PP_BLOCK_SIZE = 0x28
# Masked [0x04:0x18]: ignores live ColorMode/WB-shift (+0x04..+0x0F) and 6-axis target (+0x10..+0x17)
AV_PP_MASKED_SHA256 = "faf6297e82a7b7eafcf32c064c93615521710a656a32add41af00ed277e7577f"
PP_PRESETS: Dict[str, Tuple[int, int, int, int, int, int, int, int]] = {
    "restore":       (0, 0, 0, 0, 0, 0, 0, 0),
    "cine-depth":    (2, -2, -4, -3, 0, 2, 0, 1),
    "film-portrait": (3, -1, -3, -2, 1, 2, -1, -1),
}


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

    def __init__(self, cam, pgd_phys: int, *, check_tables: bool = False):
        self.cam = cam
        self.pgd_phys = pgd_phys
        self.check_tables = check_tables
        self.pgd = cam.readMemory(pgd_phys, 0x4000)
        if check_tables and len(self.pgd) != 0x4000:
            raise SystemExit("ABORT: incomplete first-level page table.")
        self.l2_cache: Dict[int, bytes] = {}

    def va2pa(self, va: int) -> Tuple[Optional[int], int]:
        l1 = unpack_from("<I", self.pgd, (va >> 20) * 4)[0]
        kind = l1 & 3
        if kind == 2:  # 1 MiB section
            return (l1 & 0xFFF00000) | (va & 0xFFFFF), l1
        if kind == 1:  # Coarse page table (1 KiB L2)
            l2_base = l1 & 0xFFFFFC00
            if l2_base not in self.l2_cache:
                if self.check_tables and not 0x80000000 <= l2_base < 0x88000000:
                    raise SystemExit(f"ABORT: invalid second-level table address {l2_base:#x}.")
                self.l2_cache[l2_base] = self.cam.readMemory(l2_base, 0x400)
                if self.check_tables and len(self.l2_cache[l2_base]) != 0x400:
                    raise SystemExit("ABORT: incomplete second-level page table.")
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
            if tok == "none":
                continue
            if tok == "all":
                out.update(("teleconverter", "picture-effect", "ciz", "soft-skin"))
            else:
                out.add(tok)
    return out


def identify_color_slot(mtx: bytes, hs_still: bytes, hs_movie: bytes, slot: ColorSlotSpec) -> str:
    if mtx == slot.stock_mtx and hs_still == slot.stock_hs_still and hs_movie == slot.stock_hs_movie:
        return "STOCK"
    for key, preset in COLOR_PRESETS.items():
        if mtx == preset.mtx and hs_still == preset.hs_still and hs_movie == preset.hs_movie:
            return key.upper()
    return "CUSTOM"


@dataclass(frozen=True)
class ZoomLayout0080812110:
    """Extra checks for the measured 0080812110 layout, independent of PGD auto-detection."""

    libobj: bytes = field(repr=False)

    def __post_init__(self):
        if hashlib.sha256(self.libobj).hexdigest() != OBJ_SHA256_0080812110:
            raise SystemExit("ABORT: unexpected stock libObj.so for layout 0080812110.")

    def check_aligned_page(self, page: int, raw: bytes, words: Sequence[PatchWord], shift: int) -> bytes:
        """Check all 4096 live bytes, including the 304 beyond the shifted window."""
        normalized = bytearray(raw)
        for pw in words:
            off = pw.file_off - page + shift
            if not 0 <= off <= PAGE_SIZE - 4 or off % 4:
                raise SystemExit(f"ABORT: unexpected page offset for {pw.label}.")
            # The caller has already checked every live word against stock/patched.
            normalized[off:off + 4] = pack("<I", pw.stock)
        if normalized != self.libobj[page:page + PAGE_SIZE]:
            raise SystemExit(f"ABORT: aligned libObj.so page +{page:#x} differs from the pinned file.")
        return self.libobj[page + shift:page]


def check_rx1_0080812110(device) -> None:
    from pmca.usb.sony import SonyExtCmdCamera, SonyUpdaterCamera

    info = SonyExtCmdCamera(device).getCameraInfo()
    if (info.modelName, info.modelCode) != ("DSC-RX1", "0080812110"):
        raise SystemExit("ABORT: expected a DSC-RX1, product 0080812110.")
    updater = SonyUpdaterCamera(device)
    updater.init()
    if updater.getFirmwareVersion()[0] != "1.00":
        raise SystemExit("ABORT: expected firmware 1.00.")
    print("DSC-RX1 0080812110 firmware 1.00 verified.", flush=True)


def verify_zoom_pages(cam, pages: Dict[int, Tuple[int, bytearray]]) -> None:
    """Re-walk the page table and compare both aliases against the expected full pages."""
    fresh = ArmPgdWalker(cam, PGD_0080812110, check_tables=True)
    for va, (pa, expected) in pages.items():
        if fresh.va2pa(va)[0] != pa:
            raise SystemExit(f"ABORT: mapping changed for VA {va:#x}.")
        if any(cam.readMemory(addr, PAGE_SIZE) != expected for addr in (pa, pa + 0x40000000)):
            raise SystemExit(f"ABORT: unstable RAM page or alias mismatch at PA {pa:#x}.")


def resolve_im_pgd(cam, pgd_phys: int, *, header_hashes: Optional[Dict[str, str]] = None) -> Tuple[ArmPgdWalker, int]:
    """Resolve and verify im.elf's ARM PGD across DSC-RX1 v1.00 regional builds (CN2/J1/E38/0080812110)."""
    candidates = [pgd_phys]
    if pgd_phys == DEFAULT_PGD_PHYS:
        for cand in KNOWN_PGD_CANDIDATES:
            if cand not in candidates:
                candidates.append(cand)
    last_err = ""
    for cand in candidates:
        print(f"Checking im.elf ARM page table @ {cand:#010x} ...", flush=True)
        pgd = ArmPgdWalker(cam, cand, check_tables=header_hashes is not None)
        ok = True
        resolved: List[Tuple[str, int, int]] = []
        for name, va in (("libObj.so", LIBOBJ_VA), ("libMWF.so", LIBMWF_VA), ("libSysDef.so", LIBSYSDEF_VA)):
            try:
                pa, pte = pgd.va2pa(va)
                if pa is None:
                    last_err = f"Unmapped VA {va:#010x} ({name}, pte={pte:#x})"
                    ok = False
                    break
                if header_hashes is not None and not 0x80000000 <= pa < 0x88000000:
                    raise SystemExit(f"ABORT: invalid {name} header mapping at PA {pa:#x}.")
                hdr = cam.readMemory(pa, PAGE_SIZE if header_hashes is not None else 4)
                if hdr[:4] != b"\x7fELF":
                    last_err = f"{name} @ {va:#010x} -> PA {pa:#010x} did not start with ELF header (got {hdr[:4]!r})"
                    ok = False
                    break
                if header_hashes is not None and hashlib.sha256(hdr).hexdigest() != header_hashes[name]:
                    raise SystemExit(f"ABORT: {name} header page SHA-256 mismatch @ PA {pa:#010x}.")
                resolved.append((name, va, pa))
            except Exception as exc:
                last_err = f"{name} @ {va:#010x}: {exc}"
                ok = False
                break
        if ok:
            for name, va, pa in resolved:
                print(f"  {name:14s} VA {va:#010x} -> PA {pa:#010x} (ELF OK)", flush=True)
            return pgd, cand
        print(f"  -> not a match ({last_err})", flush=True)
    raise SystemExit(
        f"ABORT: could not verify im.elf ARM page table across candidates {[hex(c) for c in candidates]} ({last_err}).\n"
        "This tool is strictly for Sony DSC-RX1 firmware 1.00. Nothing was written."
    )


def run_feature_patches(cam, mode: str, pgd_phys: int, selected_features: Set[str], *,
                        zoom_layout: Optional[ZoomLayout0080812110] = None) -> int:
    """Verify & apply/restore pure-data libSysDef.so / libObj.so feature words."""
    if zoom_layout is not None and (selected_features != ZOOM_FEATURES or pgd_phys != PGD_0080812110):
        raise SystemExit("ABORT: layout 0080812110 requires paired teleconverter,ciz and its verified PGD.")
    if not selected_features:
        print("Skipping libSysDef.so / libObj.so feature patches (--feature none).", flush=True)
        return 0

    selected_words = [pw for pw in ALL_PATCHES if not pw.legacy_cleanup_only and any(f in selected_features for f in pw.features)]
    touched_page_keys = {(pw.module, pw.file_off & ~(PAGE_SIZE - 1)) for pw in selected_words}

    # Include ALL known PatchWords that live on any touched 4 KiB page so masked SHA-256 is invariant
    # across any combination of enabled features (including legacy v1.0 feat 0x384 guard).
    page_all_words: Dict[Tuple[str, int], List[PatchWord]] = {}
    for pw in ALL_PATCHES:
        pk = (pw.module, pw.file_off & ~(PAGE_SIZE - 1))
        if pk in touched_page_keys:
            page_all_words.setdefault(pk, []).append(pw)

    hashes = HEADER_SHA256_0080812110 if zoom_layout is not None else None
    pgd, _pgd_used = resolve_im_pgd(cam, pgd_phys, header_hashes=hashes)

    # Detect verified libObj.so layout: 0 (CN2 2013-08-28) or -0x130 (J1/E38/0080812110 2012-12-18).
    # libSysDef.so is always unshifted (0).
    obj_shift = 0
    if zoom_layout is not None:
        obj_shift = LIBOBJ_2012_SHIFT
        triples = b"".join(
            pack("<III", pw.va + (obj_shift if pw.module == "libObj.so" else 0), pw.stock, pw.patched)
            for pw in selected_words
        )
        if len(touched_page_keys) != 10 or hashlib.sha256(triples).hexdigest() != ZOOM_PLAN_SHA256:
            raise SystemExit("ABORT: layout 0080812110 zoom plan differs from the verified 18 words.")
        print("  Using verified 0080812110 zoom layout (libObj.so -0x130; libSysDef.so unshifted).", flush=True)
    elif any(pk[0] == "libObj.so" for pk in touched_page_keys):
        probe_pw = next(pw for pw in ALL_PATCHES if pw.module == "libObj.so")
        pa0, _ = pgd.va2pa(probe_pw.va)
        cur0 = unpack_from("<I", cam.readMemory(pa0, 4), 0)[0] if pa0 is not None else None
        if cur0 not in (probe_pw.stock, probe_pw.patched):
            pa_sh, _ = pgd.va2pa(probe_pw.va + LIBOBJ_2012_SHIFT)
            cur_sh = unpack_from("<I", cam.readMemory(pa_sh, 4), 0)[0] if pa_sh is not None else None
            if cur_sh in (probe_pw.stock, probe_pw.patched):
                obj_shift = LIBOBJ_2012_SHIFT
                print("  Detected 2012-build libObj.so layout (-0x130 shift; libSysDef.so unshifted).", flush=True)

    # Resolve physical addresses for all words on touched pages
    word_pa: Dict[Tuple[str, int], int] = {}
    page_pa_map: Dict[Tuple[str, int], int] = {}
    for pk, words in sorted(page_all_words.items()):
        shift = obj_shift if pk[0] == "libObj.so" else 0
        for pw in words:
            eff_va = pw.va + shift
            eff_off = pw.file_off + shift
            pa, pte = pgd.va2pa(eff_va)
            if pa is None:
                raise SystemExit(f"ABORT: {pw.label} VA {eff_va:#x} is unmapped (pte={pte:#x}). Nothing written.")
            if (pa & 0xFFF) != (eff_off & 0xFFF):
                raise SystemExit(
                    f"ABORT: page-offset mismatch for {pw.label}: PA {pa:#x} vs file_off {eff_off:#x}. Nothing written."
                )
            word_pa[(pw.module, pw.file_off)] = pa
            ppa = pa & ~(PAGE_SIZE - 1)
            if pk in page_pa_map and page_pa_map[pk] != ppa:
                raise SystemExit(f"ABORT: inconsistent PA mapping within page {pk}. Nothing written.")
            page_pa_map[pk] = ppa

    snapshots: Dict[int, Tuple[int, bytearray]] = {}
    if zoom_layout is not None:
        headers = {pgd.va2pa(va)[0] for va in (LIBOBJ_VA, LIBMWF_VA, LIBSYSDEF_VA)}
        targets = set(page_pa_map.values())
        if len(headers) != 3 or len(targets) != 10 or headers & targets:
            raise SystemExit("ABORT: duplicate zoom page mapping.")
        if any(not 0x80000000 <= pa < 0x88000000 for pa in targets):
            raise SystemExit("ABORT: invalid zoom page mapping.")

    # Cryptographic 4 KiB masked SHA-256 verification for every touched page
    print(
        f"\nVerifying {len(touched_page_keys)} unique 4 KiB RAM pages against stock SHA-256 fingerprints "
        f"(features: {', '.join(sorted(selected_features))}) ...",
        flush=True,
    )
    cur_values: Dict[Tuple[str, int], int] = {}
    for pk in sorted(touched_page_keys):
        mod, file_page = pk
        shift = obj_shift if mod == "libObj.so" else 0
        page_pa = page_pa_map[pk]
        expected_sha = PAGE_FINGERPRINTS[pk]
        raw = cam.readMemory(page_pa, PAGE_SIZE)
        live = bytearray(raw)
        if zoom_layout is not None:
            if len(raw) != PAGE_SIZE:
                raise SystemExit(f"ABORT: short feature page at {page_pa:#x}.")
            page_va = (page_all_words[pk][0].va + shift) & ~(PAGE_SIZE - 1)
            snapshots[page_va] = (page_pa, bytearray(raw))

        if shift == 0:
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
        else:
            # Verified -0x130 shifted libObj.so window: check all target words on live page,
            # then verify full 4 KiB window (if preceding page is mapped) or full 3,792B mapped tail [0x000:0xED0].
            for pw in page_all_words[pk]:
                off = (pw.file_off + shift) & 0xFFF
                cur = unpack_from("<I", live, off)[0]
                cur_values[(pw.module, pw.file_off)] = cur
                if cur not in (pw.stock, pw.patched):
                    raise SystemExit(
                        f"ABORT: unexpected shifted word {cur:#010x} at PA {word_pa[(pw.module, pw.file_off)]:#010x} ({pw.label}); "
                        f"expected stock {pw.stock:#010x} or patched {pw.patched:#010x}. Nothing written."
                    )
                live[off:off + 4] = b"\x00\x00\x00\x00"
            prefix = zoom_layout.check_aligned_page(file_page, raw, page_all_words[pk], shift) if zoom_layout else None
            prev_pa, _ = pgd.va2pa(LIBOBJ_VA + file_page - PAGE_SIZE)
            if prev_pa is not None:
                if zoom_layout is not None and not 0x80000000 <= prev_pa < 0x88000000:
                    raise SystemExit("ABORT: invalid libObj.so prefix mapping.")
                prev_page = cam.readMemory(prev_pa, PAGE_SIZE)
                live_prefix = prev_page[PAGE_SIZE + shift:]
                if prefix is not None and live_prefix != prefix:
                    raise SystemExit(f"ABORT: live libObj.so prefix mismatch at +{file_page + shift:#x}.")
                prefix = live_prefix
            else:
                tail_sha = hashlib.sha256(live[:PAGE_SIZE + shift]).hexdigest()
                want_tail = LIBOBJ_SHIFT_TAIL_FINGERPRINTS[file_page]
                if tail_sha != want_tail:
                    raise SystemExit(
                        f"ABORT: shifted 3792B page-tail SHA-256 mismatch at PA {page_pa:#010x} ({mod} +{file_page:#x})!\n"
                        f"  expected: {want_tail}\n"
                        f"  actual:   {tail_sha}\n"
                        "Nothing was written."
                    )
                print(f"  OK  {mod:12s} shifted +{file_page:#08x} @ PA {page_pa:#010x} (3792B tail sha256 {tail_sha[:16]}...)", flush=True)
                if prefix is not None:
                    print(f"  libObj.so +{file_page + shift:#x}: 304-byte prefix from pinned file (unmapped).", flush=True)
            if prefix is not None:
                win = prefix + bytes(live[:PAGE_SIZE + shift])
                actual_sha = hashlib.sha256(win).hexdigest()
                if actual_sha != expected_sha:
                    raise SystemExit(
                        f"ABORT: shifted 4 KiB window SHA-256 mismatch at PA {page_pa:#010x} ({mod} +{file_page + shift:#x})!\n"
                        f"  expected: {expected_sha}\n"
                        f"  actual:   {actual_sha}\n"
                        "Nothing was written."
                    )
                print(f"  OK  {mod:12s} shifted +{file_page + shift:#08x} @ PA {page_pa:#010x} (full 4KiB sha256 {actual_sha[:16]}...)", flush=True)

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
                if zoom_layout is not None:
                    raise SystemExit("ABORT: unexpected legacy patch; no automatic changes outside zoom.")
                print(
                    f"  [LEGACY ] {pw.label:38s} PA={pa:#010x} cur={cur:#010x} -> will auto-restore to stock {pw.stock:#010x}",
                    flush=True,
                )
                verify_list.append((pw, pa, pw.stock))
                if mode in ("apply", "dry-run", "restore"):
                    plan.append((pw, pa, pw.stock))

    print(f"\nFeature summary: {n_patched}/{len(selected_words)} patched, {n_stock}/{len(selected_words)} stock.", flush=True)

    if zoom_layout is not None:
        verify_zoom_pages(cam, snapshots)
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
        if zoom_layout is not None:
            va = pw.va + (obj_shift if pw.module == "libObj.so" else 0)
            if ArmPgdWalker(cam, pgd_phys, check_tables=True).va2pa(va)[0] != pa:
                raise SystemExit(f"ABORT: mapping changed for VA {va:#x}.")
            old = cur_values[(pw.module, pw.file_off)]
            if any(read_u32(cam, addr) != old for addr in (pa, pa + 0x40000000)):
                raise SystemExit(f"ABORT: original zoom word changed at PA {pa:#x}.")
        cam.writeMemory(pa, pack("<I", val))
        if zoom_layout is not None:
            if any(read_u32(cam, addr) != val for addr in (pa, pa + 0x40000000)):
                raise SystemExit(f"ERROR: zoom word readback mismatch at PA {pa:#x}.")
            off = va & (PAGE_SIZE - 1)
            snapshots[va - off][1][off:off + 4] = pack("<I", val)
        print(f"  wrote {val:#010x} @ PA {pa:#010x} ({pw.label})", flush=True)

    if zoom_layout is not None:
        verify_zoom_pages(cam, snapshots)
        print(f"  Verified all {len(snapshots)} complete zoom pages via both aliases.", flush=True)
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


def parse_color_spec(color_action: Optional[str], slot_arg: str) -> Tuple[Optional[str], Dict[str, str]]:
    """Parse --color into (special_mode, {slot_key: preset_or_restore}).

    Supports:
      - Simple mode:  --color fl2-v1 --color-slot autumn
      - Mapping mode: --color autumn=fl2-v1,light=bw-red25a
      - Status/restore: --color status / --color restore --color-slot both
    """
    if not color_action:
        return None, {}
    if color_action.strip().lower() == "fl-trio":
        return "map", {"sunset": "fl-v2", "autumn": "fl2-v2", "light": "fl3-v2"}
    if color_action.strip().lower() == "extra-4":
        return "map", {"vivid": "vv2-v2", "neutral": "in-v2", "clear": "sh-v2", "deep": "gr-pos-v2"}
    if color_action.strip().lower() == "modern-7":
        return "map", {
            "sunset": "fl-v2", "autumn": "fl2-v2", "light": "fl3-v2",
            "vivid": "vv2-v2", "neutral": "in-v2", "clear": "sh-v2", "deep": "gr-pos-v2",
        }
    valid_presets = set(COLOR_PRESETS.keys()) | {"restore", "status", "fl-trio", "extra-4", "modern-7"}
    if "=" in color_action:
        slot_map: Dict[str, str] = {}
        for part in color_action.split(","):
            part = part.strip().lower()
            if not part:
                continue
            if "=" not in part:
                raise SystemExit(f"ERROR: invalid --color mapping token '{part}'. Use slot=preset (e.g. sunset=fl-v1,autumn=fl2-v1,light=fl3-v1).")
            skey, pname = (x.strip() for x in part.split("=", 1))
            if skey not in COLOR_SLOTS:
                raise SystemExit(f"ERROR: unknown color slot '{skey}'. Valid: {', '.join(COLOR_SLOTS)}.")
            if pname not in COLOR_PRESETS and pname != "restore":
                raise SystemExit(f"ERROR: unknown color preset '{pname}'. Valid: {', '.join(COLOR_PRESETS)}, restore.")
            slot_map[skey] = pname
        if not slot_map:
            raise SystemExit("ERROR: empty --color mapping.")
        return "map", slot_map

    tok = color_action.strip().lower()
    if tok not in valid_presets:
        raise SystemExit(f"ERROR: unknown --color '{tok}'. Valid: {', '.join(sorted(valid_presets))} or slot=preset pairs.")
    target_slots = list(COLOR_SLOTS.keys()) if slot_arg in ("all", "both") else [slot_arg]
    if tok in COLOR_PRESETS and slot_arg in ("all", "both"):
        raise SystemExit("ERROR: --color-slot all/both is only supported with --color status or --color restore (or use fl-trio / slot=preset pairs).")
    if tok == "status":
        return "status", {s: "status" for s in target_slots}
    return tok, {s: tok for s in target_slots}


def run_color_pipeline(cam, mode: str, color_action: Optional[str], slot_arg: str) -> int:
    """Verify & apply/restore AV RAM Creative Style 3x3 matrix + 24B Hue/Sat tables."""
    kind, slot_map = parse_color_spec(color_action, slot_arg)
    if not kind:
        return 0

    effective_mode = mode
    if kind == "status":
        effective_mode = "status"
    elif kind == "restore" and mode == "apply":
        effective_mode = "restore"

    print("\nVerifying AV RAM Creative Style color tables (0x00030001 & 0x00030008, 1536B each) ...", flush=True)
    live_tables: Dict[str, bytearray] = {}
    for tbl_name, tbl_va, tbl_pa in COLOR_TABLES:
        raw = bytearray(read_aligned(cam, tbl_pa, COLOR_TABLE_SIZE))
        masked = bytearray(raw)
        for sl in COLOR_SLOTS.values():
            masked[sl.mtx_off : sl.mtx_off + 18] = b"\x00" * 18
            masked[sl.hs_still_off : sl.hs_still_off + 24] = b"\x00" * 24
            masked[sl.hs_movie_off : sl.hs_movie_off + 24] = b"\x00" * 24
        masked[0x3EE:0x400] = b"\x00" * 18
        masked[0x2F1] = 0
        masked[0x3D6:0x3D8] = b"\x00" * 2
        masked[0x3DC:0x3DE] = b"\x00" * 2
        actual_sha = hashlib.sha256(masked).hexdigest()
        expected_sha = COLOR_TABLE_MASKED_SHA256[tbl_name]
        if actual_sha != expected_sha:
            raise SystemExit(
                f"ABORT: AV RAM color table {tbl_name} @ PA {tbl_pa:#010x} masked SHA-256 mismatch!\n"
                f"  expected: {expected_sha}\n"
                f"  actual:   {actual_sha}\n"
                "Refusing to write AV RAM color tables. Nothing was written."
            )
        live_tables[tbl_name] = raw
        print(f"  OK  {tbl_name} VA={tbl_va:#010x} PA={tbl_pa:#010x} (masked sha256 {actual_sha[:16]}...)", flush=True)

    # Read active table flag *(0xc3bee68c + 3)
    try:
        active_flag = read_aligned(cam, AV_ACTIVE_TBL_FLAG_VA, 1)[0]
        active_tbl = "0x00030008 (0xc3a08d9c)" if active_flag == 1 else "0x00030001 (0xc3a0709c)"
        print(f"  Active runtime table selector *(0xc3bee68c+3) = {active_flag:#04x} -> {active_tbl}", flush=True)
    except Exception as exc:
        print(f"  Note: skipped active table flag readout ({exc})", flush=True)

    # Inspect current slot states and build merged 4-byte-aligned dirty ranges per table
    print("\nCreative Style slot states:", flush=True)
    updated_tables: Dict[str, bytearray] = {k: bytearray(v) for k, v in live_tables.items()}
    dirty_desc: Dict[str, List[str]] = {k: [] for k in live_tables}
    applied_presets: List[Tuple[str, ColorPresetSpec]] = []

    for skey, pname in slot_map.items():
        slot = COLOR_SLOTS[skey]
        states = []
        for tbl_name, tbl_va, tbl_pa in COLOR_TABLES:
            buf = live_tables[tbl_name]
            cur_m = bytes(buf[slot.mtx_off : slot.mtx_off + 18])
            cur_s = bytes(buf[slot.hs_still_off : slot.hs_still_off + 24])
            cur_v = bytes(buf[slot.hs_movie_off : slot.hs_movie_off + 24])
            states.append(f"{tbl_name}={identify_color_slot(cur_m, cur_s, cur_v, slot)}")
        print(f"  [{slot.key:6s}] {slot.display_name:34s} | {', '.join(states)}", flush=True)

        if effective_mode == "status":
            continue

        if pname == "restore" or effective_mode == "restore":
            want_m, want_s, want_v = slot.stock_mtx, slot.stock_hs_still, slot.stock_hs_movie
            action_tag = "restore(stock)"
        else:
            preset = COLOR_PRESETS[pname]
            want_m, want_s, want_v = preset.mtx, preset.hs_still, preset.hs_movie
            action_tag = preset.key
            applied_presets.append((slot.display_name, preset))

        for tbl_name, _tbl_va, _tbl_pa in COLOR_TABLES:
            ubuf = updated_tables[tbl_name]
            segments = (
                ("matrix_3x3_q10", slot.mtx_off, want_m),
                ("huesat_still_24b", slot.hs_still_off, want_s),
                ("huesat_movie_24b", slot.hs_movie_off, want_v),
            )
            for fname, rel_off, target_bytes in segments:
                if bytes(ubuf[rel_off : rel_off + len(target_bytes)]) != target_bytes:
                    ubuf[rel_off : rel_off + len(target_bytes)] = target_bytes
                    dirty_desc[tbl_name].append(f"{slot.key}.{fname}->{action_tag}")

    # Coalesce changed 4-byte words into non-overlapping 4-byte-aligned write segments
    aligned_writes: List[Tuple[str, int, int, bytes, str]] = []  # (tbl, pa_aligned, va_aligned, data, desc)
    if effective_mode != "status":
        for tbl_name, tbl_va, tbl_pa in COLOR_TABLES:
            orig = live_tables[tbl_name]
            upd = updated_tables[tbl_name]
            i = 0
            while i < COLOR_TABLE_SIZE:
                if orig[i : i + 4] != upd[i : i + 4]:
                    start = i
                    while i < COLOR_TABLE_SIZE and orig[i : i + 4] != upd[i : i + 4]:
                        i += 4
                    aligned_writes.append(
                        (
                            tbl_name,
                            tbl_pa + start,
                            tbl_va + start,
                            bytes(upd[start:i]),
                            f"{tbl_name}+0x{start:03x}..0x{i:03x} ({len(upd[start:i])}B)",
                        )
                    )
                else:
                    i += 4

    if effective_mode == "status":
        return 0

    if effective_mode == "dry-run":
        total_b = sum(len(w[3]) for w in aligned_writes)
        print(
            f"Dry run complete (color): would perform {len(aligned_writes)} 4B-aligned write(s) "
            f"({total_b} bytes total) to AV RAM. Nothing was modified.",
            flush=True,
        )
        return 0

    if not aligned_writes:
        print(f"AV RAM color slot(s) already match target ({color_action}); nothing to write.", flush=True)
        return 0

    print(f"\nWriting {len(aligned_writes)} 4B-aligned segment(s) to volatile AV RAM ({color_action}) ...", flush=True)
    for tbl_name, pa_al, va_al, data, desc in aligned_writes:
        cam.writeMemory(pa_al, data)
        print(f"  wrote {len(data):2d}B @ PA {pa_al:#010x} (VA {va_al:#010x}) [{desc}]", flush=True)

    print("\nVerifying AV RAM physical (0x8...) and kernel-virtual (0xC...) readback:", flush=True)
    mismatches = 0
    for tbl_name, pa_al, va_al, want_data, desc in aligned_writes:
        got_p = read_aligned(cam, pa_al, len(want_data))
        got_k = read_aligned(cam, va_al, len(want_data))
        ok = (got_p == want_data) and (got_k == want_data)
        if not ok:
            mismatches += 1
        print(f"  {'OK  ' if ok else 'FAIL'} {desc:44s} ({len(want_data)}B @ {pa_al:#010x})", flush=True)

    if mismatches:
        raise SystemExit(f"ERROR: {mismatches} AV RAM color readback mismatch(es)! Pull battery to restore stock.")

    print(f"\nSUCCESS (color): all {len(aligned_writes)} AV RAM segment(s) verified ({color_action}).", flush=True)
    for sname, pr in applied_presets:
        print(f"Tip [{sname} -> {pr.key}]: {pr.camera_tips}", flush=True)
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


def run_uxc_rename(cam, mode: str, pgd_phys: int, rename_fl: bool) -> int:
    """Optionally rename Simplified Chinese menu strings (黄昏/红叶/轻淡 -> FL/FL2/FL3) in live RAM."""
    if not rename_fl:
        return 0

    print("\nVerifying Simplified Chinese UXC string resource in live RAM ...", flush=True)
    pgd, _ = resolve_im_pgd(cam, pgd_phys)
    # PGD alone does not identify the language mapping. Require a unique
    # UXC header, then validate both pages relative to that same base.
    matches = []
    for va in UXC_ZH_VA_CANDIDATES:
        hdr_pa, _ = pgd.va2pa(va)
        if hdr_pa is None:
            print(f"  UXC candidate VA {va:#010x} is unmapped.", flush=True)
            continue
        hdr = cam.readMemory(hdr_pa, 4)
        if len(hdr) != 4:
            raise SystemExit(f"ABORT: incomplete UXC header read at VA {va:#010x}. No labels written.")
        if hdr == b"uxc\x07":
            matches.append(va)
        else:
            print(f"  UXC candidate VA {va:#010x} -> PA {hdr_pa:#010x}: header mismatch ({hdr!r}).", flush=True)
    if not matches:
        raise SystemExit(
            "ABORT: no UXC header at any known address "
            "(is the camera UI language set to Simplified Chinese?). No labels written."
        )
    if len(matches) > 1:
        raise SystemExit(f"ABORT: ambiguous UXC headers at {[hex(va) for va in matches]}. No labels written.")
    uxc_va = matches[0]
    print(f"  UXC header at VA {uxc_va:#010x}", flush=True)

    # Verify all target UXC pages BEFORE writing a single byte
    page_live: Dict[int, Tuple[int, bytearray, bytearray]] = {}
    for page_off, expected_sha in sorted(UXC_ZH_PAGES.items()):
        page_va = uxc_va + page_off
        page_pa, _ = pgd.va2pa(page_va)
        if page_pa is None:
            raise SystemExit(f"ABORT: UXC page +{page_off:#x} (VA {page_va:#x}) is unmapped. Nothing written.")
        live = bytearray(cam.readMemory(page_pa, PAGE_SIZE))
        masked = bytearray(live)
        entries = [e for e in UXC_ZH_FL_RENAMES if e[1] == page_off]
        for label, _po, off, stock_b, patched_b in entries:
            cur = bytes(live[off : off + len(stock_b)])
            if cur not in (stock_b, patched_b):
                raise SystemExit(
                    f"ABORT: unexpected UXC string bytes {cur!r} at PA {page_pa + off:#010x} ({label}); "
                    "camera language may not be Simplified Chinese. Nothing written."
                )
            masked[off : off + len(stock_b)] = b"\x00" * len(stock_b)
        actual_sha = hashlib.sha256(masked).hexdigest()
        if actual_sha != expected_sha:
            raise SystemExit(
                f"ABORT: UXC page +{page_off:#x} @ PA {page_pa:#010x} SHA-256 mismatch!\n"
                f"  expected: {expected_sha}\n"
                f"  actual:   {actual_sha}\n"
                "Refusing to rename UI strings (camera UI language must be Simplified Chinese). Nothing written."
            )
        print(f"  OK  string_simplifiedchinese.uxc +{page_off:#06x} @ PA {page_pa:#010x} (sha256 {actual_sha[:16]}...)", flush=True)
        upd = bytearray(live)
        for label, _po, off, stock_b, patched_b in entries:
            cur = bytes(live[off : off + len(stock_b)])
            state = "STOCK" if cur == stock_b else "RENAMED"
            shown = cur.split(b"\x00", 1)[0].decode("utf-8", "replace")
            print(f"  [{state:7s}] {label:18s} PA={page_pa + off:#010x} cur={shown!r}", flush=True)
            want = stock_b if mode == "restore" else patched_b
            upd[off : off + len(want)] = want
        page_live[page_off] = (page_pa, live, upd)

    if mode == "status":
        return 0

    writes: List[Tuple[int, int, bytes]] = []
    for page_off, (page_pa, live, upd) in sorted(page_live.items()):
        i = 0
        while i < PAGE_SIZE:
            if live[i : i + 4] != upd[i : i + 4]:
                start = i
                while i < PAGE_SIZE and live[i : i + 4] != upd[i : i + 4]:
                    i += 4
                writes.append((page_pa + start, page_pa - 0x80000000 + 0xC0000000 + start, bytes(upd[start:i])))
            else:
                i += 4

    if mode == "dry-run":
        print(f"Dry run complete (uxc rename): would perform {len(writes)} 4B-aligned write(s). Nothing was modified.", flush=True)
        return 0
    if not writes:
        print(f"UXC menu labels already in target state ({mode}); nothing to write.", flush=True)
        return 0

    print(f"\nWriting {len(writes)} 4B-aligned UXC label segment(s) to volatile RAM ({mode}) ...", flush=True)
    mismatches = 0
    for pa_al, kv_al, data in writes:
        cam.writeMemory(pa_al, data)
        gp = read_aligned(cam, pa_al, len(data))
        gk = read_aligned(cam, kv_al, len(data))
        ok = (gp == data) and (gk == data)
        if not ok:
            mismatches += 1
        print(f"  {'OK  ' if ok else 'FAIL'} wrote {len(data):2d}B @ PA {pa_al:#010x}", flush=True)
    if mismatches:
        raise SystemExit(f"ERROR: {mismatches} UXC rename readback mismatch(es)!")
    print(f"SUCCESS (uxc rename): Creative Style labels updated ({mode}).", flush=True)
    return 0


def run_date_stamp(cam, mode: str, date_stamp: Optional[str]) -> int:
    """Enable/disable hidden Retro Date Stamp directly in volatile AV RAM (0x406E / 0x406F)."""
    if not date_stamp:
        return 0

    eff_mode = "status" if date_stamp == "status" else mode
    anchor = bytearray(read_aligned(cam, AV_DATE_STAMP_ANCHOR_PA, 16))
    cur_en, cur_style = unpack_from("<II", anchor, 4)
    masked = bytearray(anchor)
    masked[4:12] = b"\x00" * 8
    actual_sha = hashlib.sha256(masked).hexdigest()
    if actual_sha != AV_DATE_STAMP_MASKED_SHA256:
        # Note: +0x00 is AutoFraming live flag (0 or 1); accept either 0 or 1 in first word
        alt = bytearray(masked)
        alt[0:4] = pack("<I", 1)
        if hashlib.sha256(alt).hexdigest() != AV_DATE_STAMP_MASKED_SHA256:
            raise SystemExit(
                f"ABORT: AV RAM date-stamp anchor @ {AV_DATE_STAMP_ANCHOR_PA:#010x} SHA-256 mismatch! Nothing written."
            )
    style_names = {0: "YYYY/MM/DD", 1: "MM/DD/YYYY", 2: "DD/MM/YYYY"}
    bk_en_pa, bk_en_cur = bk2_verify_and_locate(cam, 0x010701BC, 0x68, 0x00)
    bk_st_pa, bk_st_cur = bk2_verify_and_locate(cam, 0x01070040, 0x40, 0x03)
    print(
        f"\nDate Stamp: BK2(0x010701bc={bk_en_cur}, 0x01070040={bk_st_cur}) | "
        f"AV RAM @ PA {AV_DATE_STAMP_ANCHOR_PA + 4:#010x}: "
        f"mode={'ON' if cur_en else 'OFF'}({cur_en}), style={style_names.get(cur_style, cur_style)}({cur_style})",
        flush=True,
    )
    if eff_mode == "status":
        return 0
    want_en, want_style = (0, 0) if (eff_mode == "restore" or date_stamp == "off") else DATE_STAMP_MODES[date_stamp]
    if eff_mode == "dry-run":
        print(f"Dry run complete (date-stamp): would set mode={want_en}, style={want_style} (BK2 + AV RAM). Nothing written.", flush=True)
        return 0
    bk2_write_byte_aligned(cam, bk_en_pa, want_en)
    bk2_write_byte_aligned(cam, bk_st_pa, want_style)
    payload = pack("<II", want_en, want_style)
    pa = AV_DATE_STAMP_ANCHOR_PA + 4
    kv = pa - 0x80000000 + 0xC0000000
    cam.writeMemory(pa, payload)
    gp = read_aligned(cam, pa, 8)
    gk = read_aligned(cam, kv, 8)
    if gp != payload or gk != payload:
        raise SystemExit("ERROR: AV RAM date-stamp readback mismatch!")
    print(
        f"SUCCESS (date-stamp): wrote mode={want_en}, style={style_names.get(want_style, want_style)} "
        f"(BK2 PA {bk_en_pa:#010x}/{bk_st_pa:#010x} + AV PA {pa:#010x}).",
        flush=True,
    )
    return 0


# Live Backup.bin (BK2) RAM mirror at PA 0x82EC0000 (cross-camera-safe dynamic BK2 directory lookup)
BK2_RAM_PA = 0x82EC0000
BK2_HDR_SHA256 = "12c0aa7de19c3703589fea043dd6d3aab24ec68a98a32bf35e2edc36d8fcc43b"
AV_HIGH_ISO_NR_PA = 0x83A029E8  # AV 0x4019 live High ISO NR level (0=OFF, 1=LOW, 2=NORM, 3=HIGH)

ASPECT_MAP: Dict[str, int] = {"4:3": 0x00, "3:2": 0x01, "16:9": 0x02, "1:1": 0x03}
HIGH_ISO_NR_MAP: Dict[str, int] = {"off": 0x00, "low": 0x01, "normal": 0x02, "high": 0x03}
BRACKET_STEP_MAP: Dict[str, int] = {
    "0.3ev3": 0x00, "0.3ev5": 0x01, "0.5ev3": 0x02, "0.5ev5": 0x03,
    "0.7ev3": 0x04, "0.7ev5": 0x05, "1.0ev3": 0x06, "2.0ev3": 0x07, "3.0ev3": 0x08,
}
BRACKET_ORDER_MAP: Dict[str, int] = {"m0p": 0x00, "0mp": 0x01}


def bk2_verify_and_locate(cam, bkid: int, expected_attr: int, expected_def: int) -> Tuple[int, int]:
    """Verify DSC-RX1 v1.00 BK2 header and dynamically resolve (byte_pa, cur_val) for a 1-byte BKID."""
    hdr = read_aligned(cam, BK2_RAM_PA, 0x20)
    if hdr[0x0C:0x10] != b"BK2\x00" or hashlib.sha256(hdr).hexdigest() != BK2_HDR_SHA256:
        raise SystemExit(f"ABORT: live BK2 header @ PA {BK2_RAM_PA:#010x} mismatch! Nothing written.")
    reg, sub = bkid >> 16, bkid & 0xFFFF
    reg_bytes = read_aligned(cam, BK2_RAM_PA + 0x100 + reg * 6, 6)
    cnt, base_idx = unpack_from("<HI", reg_bytes, 0)
    if sub >= cnt:
        raise SystemExit(f"ABORT: BKID {bkid:#010x} out of range (cnt={cnt}). Nothing written.")
    ent = read_aligned(cam, BK2_RAM_PA + 0xA06 + (base_idx + sub) * 5, 5)
    attr = ent[0]
    off = ent[1] | (ent[2] << 8) | (ent[3] << 16)
    sz = ent[4]
    if attr != expected_attr or sz != 1:
        raise SystemExit(
            f"ABORT: BKID {bkid:#010x} unexpected descriptor (attr={attr:#x} want {expected_attr:#x}, sz={sz}). Nothing written."
        )
    pair = read_aligned(cam, BK2_RAM_PA + off, 2)
    cur_val, def_val = pair[0], pair[1]
    if def_val != expected_def:
        raise SystemExit(
            f"ABORT: BKID {bkid:#010x} factory_default={def_val:#x} != expected {expected_def:#x}. Nothing written."
        )
    return BK2_RAM_PA + off, cur_val


def bk2_write_byte_aligned(cam, byte_pa: int, new_val: int) -> None:
    """Safely update 1 byte inside BK2 live RAM using a 4-byte-aligned read-modify-write."""
    w_pa = byte_pa & ~3
    shift = byte_pa - w_pa
    w_bytes = bytearray(read_aligned(cam, w_pa, 4))
    w_bytes[shift] = new_val & 0xFF
    payload = bytes(w_bytes)
    kv = w_pa - 0x80000000 + 0xC0000000
    cam.writeMemory(w_pa, payload)
    if read_aligned(cam, w_pa, 4) != payload or read_aligned(cam, kv, 4) != payload:
        raise SystemExit(f"ERROR: BK2 live RAM readback mismatch @ PA {w_pa:#010x}!")


def run_bk2_settings(
    cam,
    mode: str,
    aspect: Optional[str],
    high_iso_nr: Optional[str],
    bracket: Optional[str],
    bracket_order: Optional[str],
) -> int:
    """Apply/inspect native hidden user settings via live BK2 RAM mirror (0x82EC0000)."""
    if not any((aspect, high_iso_nr, bracket, bracket_order)):
        return 0

    print("\nInspecting live Backup.bin (BK2) RAM settings @ PA 0x82EC0000 ...", flush=True)
    # (cli_val, label, bkid, attr, factory_def, name_to_val, av_sync_pa)
    items = [
        (aspect,        "Aspect Ratio (0x01070012)",   0x01070012, 0x60, 0x01, ASPECT_MAP,        None),
        (high_iso_nr,   "High ISO NR  (0x01070107)",   0x01070107, 0x60, 0x02, HIGH_ISO_NR_MAP,   AV_HIGH_ISO_NR_PA),
        (bracket,       "Bracket Step (0x01070141)",   0x01070141, 0x60, 0x00, BRACKET_STEP_MAP,  None),
        (bracket_order, "BracketOrder (0x010700FE)",   0x010700FE, 0x50, 0x01, BRACKET_ORDER_MAP, None),
    ]
    wrote_any = False
    for arg, label, bkid, attr, fdef, vmap, av_pa in items:
        if not arg:
            continue
        inv_map = {v: k for k, v in vmap.items()}
        byte_pa, cur = bk2_verify_and_locate(cam, bkid, attr, fdef)
        eff_mode = "status" if arg == "status" else mode
        cur_name = inv_map.get(cur, f"raw({cur:#x})")
        extra = ""
        if av_pa is not None:
            av_cur = read_u32(cam, av_pa)
            extra = f" | AV RAM {av_pa:#010x}={av_cur}"
        print(f"  {label:28s} PA={byte_pa:#010x} cur={cur_name}({cur:#04x}, def={fdef:#04x}){extra}", flush=True)
        if eff_mode == "status":
            continue
        want = fdef if eff_mode == "restore" else vmap[arg]
        if eff_mode == "dry-run":
            print(f"    -> dry-run: would set {inv_map.get(want, want)}({want:#04x})", flush=True)
            continue
        bk2_write_byte_aligned(cam, byte_pa, want)
        if av_pa is not None:
            av_payload = pack("<I", want)
            av_kv = av_pa - 0x80000000 + 0xC0000000
            cam.writeMemory(av_pa, av_payload)
            if read_aligned(cam, av_pa, 4) != av_payload or read_aligned(cam, av_kv, 4) != av_payload:
                raise SystemExit(f"ERROR: AV RAM sync readback mismatch @ PA {av_pa:#010x}!")
        wrote_any = True
        print(f"  OK  wrote {inv_map.get(want, want)}({want:#04x}) @ PA {byte_pa:#010x}", flush=True)

    if wrote_any:
        print(
            "SUCCESS (bk2-settings): live settings updated. Tip: toggle the mode dial (e.g. P<->A) once "
            "after unplugging USB if the LCD does not immediately refresh.",
            flush=True,
        )
    return 0


def parse_pp_spec(pp_arg: Optional[str]) -> Tuple[Optional[str], Optional[Tuple[int, ...]]]:
    if not pp_arg:
        return None, None
    tok = pp_arg.strip().lower()
    if tok == "status":
        return "status", None
    if tok in PP_PRESETS:
        return tok, PP_PRESETS[tok]
    parts = [p.strip() for p in tok.split(",")]
    if len(parts) == 8:
        try:
            vals = tuple(int(x) for x in parts)
        except ValueError:
            raise SystemExit("ERROR: --pp custom values must be 8 signed integers: R,G,B,C,M,Y,Sat,Hue (each in -7..+7).")
        if not all(-7 <= v <= 7 for v in vals):
            raise SystemExit("ERROR: --pp values out of safe range [-7, +7].")
        return "custom", vals
    raise SystemExit(f"ERROR: invalid --pp '{pp_arg}'. Use: {', '.join(PP_PRESETS)}, status, or 8 ints R,G,B,C,M,Y,Sat,Hue.")


def run_picture_profile(cam, mode: str, pp_arg: Optional[str]) -> int:
    """Configure hidden Picture Profile 6-axis Color Depth + Hue/Sat in volatile AV RAM."""
    kind, vals = parse_pp_spec(pp_arg)
    if not kind:
        return 0

    eff_mode = "status" if kind == "status" else ("restore" if kind == "restore" and mode == "apply" else mode)
    # Verify DSC-RX1 v1.00 av-cam.bin singleton vtable + PP Gamma==0 & BlackLevel header
    vdf_vt = read_u32(cam, VDF_DISPLAY_DATA_PA)
    sdf_vt = unpack_from("<3I", read_aligned(cam, SDF_JPEG_TAIL_VTABLES_PA, 12), 0)
    blk = bytearray(read_aligned(cam, AV_PP_BASE_PA, AV_PP_BLOCK_SIZE))
    gamma_val = unpack_from("<I", blk, 0)[0]
    anchor_ok = (vdf_vt == VDF_VTABLE_VA) and (sdf_vt == SDF_JPEG_TAIL_VTABLES) and (gamma_val == 0)
    cur = unpack_from("<8b", blk, 0x10)
    print(
        f"\nAV RAM Picture Profile 6-axis @ PA {AV_PP_BASE_PA + 0x10:#010x} (anchor={'OK' if anchor_ok else 'DIFF'}): "
        f"R={cur[0]:+d} G={cur[1]:+d} B={cur[2]:+d} C={cur[3]:+d} M={cur[4]:+d} Y={cur[5]:+d} "
        f"Sat={cur[6]:+d} Hue={cur[7]:+d}",
        flush=True,
    )
    if not anchor_ok:
        print(f"  vdf_vt={vdf_vt:#010x} sdf_vt={[hex(x) for x in sdf_vt]} gamma={gamma_val}", flush=True)
    if eff_mode == "status":
        return 0
    if not anchor_ok:
        raise SystemExit(
            f"ABORT: AV RAM Picture Profile vtable/gamma anchor mismatch @ PA {AV_PP_BASE_PA:#010x}! Nothing written."
        )
    want = (0, 0, 0, 0, 0, 0, 0, 0) if eff_mode == "restore" else vals
    assert want is not None
    if eff_mode == "dry-run":
        print(f"Dry run complete (pp): would write {want} to PA {AV_PP_BASE_PA + 0x10:#010x}. Nothing written.", flush=True)
        return 0
    payload = pack("<8b", *want)
    pa = AV_PP_BASE_PA + 0x10
    kv = pa - 0x80000000 + 0xC0000000
    cam.writeMemory(pa, payload)
    if read_aligned(cam, pa, 8) != payload or read_aligned(cam, kv, 8) != payload:
        raise SystemExit("ERROR: AV RAM Picture Profile readback mismatch!")
    print(f"SUCCESS (pp): wrote {kind} {want} @ PA {pa:#010x} (live 3D-LUT Color Depth + Hue).", flush=True)
    return 0


# Volatile AV RAM SDF JPEG Q-Table & Retry-Q Ladder (0x83B2A454..0x83B2A50F, 188B = 47 u32)
SDF_JPEG_AV_PA = 0x83B2A454
SDF_JPEG_BLOCK_SIZE = 188
SDF_JPEG_TAIL_VTABLES_PA = 0x83B2A510
SDF_JPEG_TAIL_VTABLES = (0xC39AAC70, 0xC39AC9C0, 0xC39AC990)
SDF_USE_STD_QTBL_PA = 0x83BF2EA0

STOCK_QTBL_C = bytes([
    2, 2, 2, 2, 2, 2, 3, 2, 2, 3, 6, 3, 2, 3, 6, 12,
    6, 4, 4, 6, 12, 15, 12, 7, 5, 7, 12, 15, 15, 15, 13, 9,
    9, 13, 15, 15, 15, 15, 15, 14, 15, 15, 15, 15, 15, 15, 15, 15,
    15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15,
])
STOCK_QTBL_Y = bytes([
    1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2, 2, 2, 2, 2, 4,
    3, 2, 2, 3, 4, 5, 4, 3, 3, 3, 4, 5, 7, 5, 4, 3,
    3, 4, 5, 7, 7, 6, 5, 4, 5, 6, 7, 8, 6, 5, 5, 6,
    8, 8, 7, 7, 7, 8, 9, 8, 8, 9, 10, 10, 10, 12, 12, 14,
])
STOCK_RETRY_Q01 = bytes([50, 33, 22, 14, 9, 6, 4, 2, 1, 1, 1, 1])
STOCK_RETRY_Q02 = bytes([100, 66, 44, 30, 20, 13, 9, 6, 4, 3, 2, 1])
STOCK_RETRY_Q03 = bytes([50, 33, 22, 14, 9, 6, 4, 2, 1, 1, 1, 1])
STOCK_RETRY_Q04 = bytes([100, 66, 44, 30, 20, 13, 9, 6, 4, 3, 2, 1])
STOCK_RETRY_Q05 = bytes([190, 170, 150, 130, 110, 80, 66, 30, 13, 6, 3, 1])
STOCK_SDF_JPEG_BLOCK = (
    STOCK_QTBL_C + STOCK_QTBL_Y + STOCK_RETRY_Q01 + STOCK_RETRY_Q02 + STOCK_RETRY_Q03 + STOCK_RETRY_Q04 + STOCK_RETRY_Q05
)

PATCHED_QTBL_C_Q98 = bytes(max(1, (v + 1) // 2) for v in STOCK_QTBL_C)
PATCHED_QTBL_Y_Q98 = bytes(max(1, (v + 1) // 2) for v in STOCK_QTBL_Y)
PATCHED_RETRY_Q02_Q98 = bytes([140, 110, 85, 66, 44, 30, 20, 13, 9, 6, 4, 2])
PATCHED_RETRY_Q04_Q98 = bytes([140, 110, 85, 66, 44, 30, 20, 13, 9, 6, 4, 2])
PATCHED_RETRY_Q05_Q98 = bytes([196, 184, 174, 164, 150, 130, 110, 80, 50, 25, 10, 2])
PATCHED_SDF_JPEG_BLOCK = (
    PATCHED_QTBL_C_Q98
    + PATCHED_QTBL_Y_Q98
    + STOCK_RETRY_Q01
    + PATCHED_RETRY_Q02_Q98
    + STOCK_RETRY_Q03
    + PATCHED_RETRY_Q04_Q98
    + PATCHED_RETRY_Q05_Q98
)


def run_jpeg_quality(cam, mode: str, jpeg_quality: Optional[str]) -> int:
    """Boost/restore main still JPEG SDF Q-table & RetryQ ladder in volatile AV RAM."""
    if not jpeg_quality:
        return 0
    eff_mode = (
        "status"
        if jpeg_quality == "status"
        else ("restore" if jpeg_quality == "restore" and mode == "apply" else mode)
    )
    raw_200 = read_aligned(cam, SDF_JPEG_AV_PA, SDF_JPEG_BLOCK_SIZE + 12)
    cur_blk = raw_200[:SDF_JPEG_BLOCK_SIZE]
    tail_vt = unpack_from("<3I", raw_200, SDF_JPEG_BLOCK_SIZE)
    if tail_vt != SDF_JPEG_TAIL_VTABLES:
        raise SystemExit(
            f"ABORT: AV RAM SDF JPEG tail vtables @ PA {SDF_JPEG_TAIL_VTABLES_PA:#010x} mismatch!\n"
            f"  expected: {[hex(x) for x in SDF_JPEG_TAIL_VTABLES]}\n"
            f"  actual:   {[hex(x) for x in tail_vt]}\nNothing written."
        )
    use_std = read_u32(cam, SDF_USE_STD_QTBL_PA)
    if use_std != 0:
        raise SystemExit(
            f"ABORT: BKID_SDF_USE_STD_QTBL @ PA {SDF_USE_STD_QTBL_PA:#010x} = {use_std} (expected 0). Nothing written."
        )
    if cur_blk == STOCK_SDF_JPEG_BLOCK:
        state = "STOCK (Extra Fine ~Q95)"
    elif cur_blk == PATCHED_SDF_JPEG_BLOCK:
        state = "BOOSTED (Q98-99 Near-Lossless)"
    else:
        raise SystemExit(
            f"ABORT: unexpected 188B SDF JPEG block @ PA {SDF_JPEG_AV_PA:#010x} "
            f"(sha256={hashlib.sha256(cur_blk).hexdigest()[:16]}). Nothing written."
        )
    print(f"\nAV RAM SDF JPEG Q-Table @ PA {SDF_JPEG_AV_PA:#010x} (188B): state={state}", flush=True)
    if eff_mode == "status":
        return 0
    want_blk = STOCK_SDF_JPEG_BLOCK if eff_mode == "restore" else PATCHED_SDF_JPEG_BLOCK
    if eff_mode == "dry-run":
        lbl = "STOCK" if want_blk == STOCK_SDF_JPEG_BLOCK else "BOOST (Q98-99)"
        print(f"Dry run complete (jpeg-quality): would write {lbl} 188B to PA {SDF_JPEG_AV_PA:#010x}. Nothing written.", flush=True)
        return 0
    kv = SDF_JPEG_AV_PA - 0x80000000 + 0xC0000000
    cam.writeMemory(SDF_JPEG_AV_PA, want_blk)
    if read_aligned(cam, SDF_JPEG_AV_PA, SDF_JPEG_BLOCK_SIZE) != want_blk or read_aligned(cam, kv, SDF_JPEG_BLOCK_SIZE) != want_blk:
        raise SystemExit("ERROR: AV RAM SDF JPEG Q-table readback mismatch!")
    lbl = "STOCK" if want_blk == STOCK_SDF_JPEG_BLOCK else "BOOST (Q98-99 Near-Lossless)"
    print(f"SUCCESS (jpeg-quality): wrote {lbl} (188B) @ PA {SDF_JPEG_AV_PA:#010x}.", flush=True)
    return 0


# Real-Time Hardware Zebra Stripes (BK2 0x010701B8/B9/0354 + VdfDisplayData/VPH AV RAM)
# Verified in libObj.so (0x40a092..0x40a0d8) + av-cam.bin (0xC34ADB4C -> 0xC34AD99A -> CXD4132 MMIO 0xF5045120 bit 20)
VDF_DISPLAY_DATA_PA = 0x83B2B700
VDF_VTABLE_VA = 0xC39AAD5C
VDF_OTHER_FUNC_ON_PA = 0x83B2BCCC  # byte [5] @ 0x83B2BCD1 is Zebra suppress flag
VDF_PANEL_ZEBRA_PA = 0x83B2C4F8  # 32B PanelZebra + 32B EvfZebra + 32B HdmiZebra (96B)
VPH_ZEBRA_DIRTY_PA = 0x83B8CEA8  # 4B dirty flag + 32B VPH ZebraParam @ 0x83B8CEAC (36B)
ZEBRA_LEVEL_MAP: Dict[str, Tuple[int, int]] = {
    # cli_name: (bk2_level_enum 0..7, ire_center)
    "70":   (0, 70),
    "75":   (1, 75),
    "80":   (2, 80),
    "85":   (3, 85),
    "90":   (4, 90),
    "95":   (5, 95),
    "100":  (6, 100),
    "100+": (7, 104),
}


def build_zebra_struct(ire_level: int, output_sel: int = 1, enable: int = 1, grey_level: int = 0x20) -> bytes:
    """Build exact 32-byte Sony VdfDisplayData / VPH ZebraParam struct."""
    upper = ire_level + 5
    lower = ire_level - 5
    return pack(
        "<IIBBBB4HBBB9x",
        enable, output_sel, grey_level, upper, lower, 0,
        0, 0, 0, 0,
        grey_level, upper, lower,
    )


def run_zebra(cam, mode: str, zebra: Optional[str]) -> int:
    """Enable/disable real-time hardware Zebra Stripes via BK2 (0x010701B8/B9/0354) + AV RAM."""
    if not zebra:
        return 0
    eff_mode = "status" if zebra == "status" else mode
    vtable = read_u32(cam, VDF_DISPLAY_DATA_PA)
    sdf_vt = unpack_from("<3I", read_aligned(cam, SDF_JPEG_TAIL_VTABLES_PA, 12), 0)
    if vtable != VDF_VTABLE_VA or sdf_vt != SDF_JPEG_TAIL_VTABLES:
        raise SystemExit(
            f"ABORT: VdfDisplayData vtable anchor mismatch! "
            f"vdf={vtable:#010x} (want {VDF_VTABLE_VA:#010x}), sdf={[hex(x) for x in sdf_vt]}. Nothing written."
        )
    bk_en_pa, bk_en_cur = bk2_verify_and_locate(cam, 0x010701B8, 0x50, 0x00)
    bk_lv_pa, bk_lv_cur = bk2_verify_and_locate(cam, 0x010701B9, 0x50, 0x00)
    bk_out_pa, bk_out_cur = bk2_verify_and_locate(cam, 0x01070354, 0x50, 0x01)

    cur_64 = read_aligned(cam, VDF_PANEL_ZEBRA_PA, 64)
    p_en, p_out, p_grey, p_hi, p_lo = unpack_from("<IIBBB", cur_64, 0)
    e_en, e_out, e_grey, e_hi, e_lo = unpack_from("<IIBBB", cur_64, 32)
    ofo_word = read_aligned(cam, VDF_OTHER_FUNC_ON_PA + 4, 4)
    if p_en not in (0, 1) or e_en not in (0, 1):
        raise SystemExit(
            f"ABORT: unexpected PanelZebra/EvfZebra enable flags ({p_en}, {e_en}) @ PA {VDF_PANEL_ZEBRA_PA:#010x}. Nothing written."
        )
    print(
        f"\nHardware Zebra: BK2(0x010701b8={bk_en_cur}, 0x010701b9={bk_lv_cur}, 0x01070354={bk_out_cur:#x}) | "
        f"suppress={ofo_word[1]} | AV RAM @ PA {VDF_PANEL_ZEBRA_PA:#010x}: "
        f"Panel={'ON' if p_en else 'OFF'}(lo={p_lo},hi={p_hi}) EVF={'ON' if e_en else 'OFF'}(lo={e_lo},hi={e_hi})",
        flush=True,
    )
    if eff_mode == "status":
        return 0
    if eff_mode == "restore" or zebra == "off":
        want_en, want_lv, want_out = 0, 0, 0x01  # factory default ZEBRA_OUT_DISP = 0x01 (Panel)
        z_panel = build_zebra_struct(70, output_sel=1, enable=0)
        z_hdmi = build_zebra_struct(70, output_sel=0, enable=0)
        payload_96 = z_panel + z_panel + z_hdmi
        want_ofo = bytes([ofo_word[0], 1, ofo_word[2], ofo_word[3]])
        lbl = "OFF"
    else:
        want_lv, ire_c = ZEBRA_LEVEL_MAP[zebra]
        want_en, want_out = 1, 0x03  # Panel(bit0) | EVF(bit1)
        z_panel = build_zebra_struct(ire_c, output_sel=1, enable=1)
        z_hdmi = build_zebra_struct(ire_c, output_sel=0, enable=1)
        payload_96 = z_panel + z_panel + z_hdmi
        want_ofo = bytes([ofo_word[0], 0, ofo_word[2], ofo_word[3]])
        lbl = f"{zebra}% IRE (Panel+EVF)"
    if eff_mode == "dry-run":
        print(
            f"Dry run complete (zebra): would set BK2(0x010701b8={want_en}, 0x010701b9={want_lv}, 0x01070354={want_out:#x}) "
            f"+ AV RAM {lbl} @ PA {VDF_PANEL_ZEBRA_PA:#010x} & VPH PA {VPH_ZEBRA_DIRTY_PA:#010x}. Nothing written.",
            flush=True,
        )
        return 0
    bk2_write_byte_aligned(cam, bk_en_pa, want_en)
    bk2_write_byte_aligned(cam, bk_lv_pa, want_lv)
    bk2_write_byte_aligned(cam, bk_out_pa, want_out)
    cam.writeMemory(VDF_OTHER_FUNC_ON_PA + 4, want_ofo)
    if read_aligned(cam, VDF_OTHER_FUNC_ON_PA + 4, 4) != want_ofo:
        raise SystemExit("ERROR: OtherFunctionOn[5] readback mismatch!")
    kv = VDF_PANEL_ZEBRA_PA - 0x80000000 + 0xC0000000
    cam.writeMemory(VDF_PANEL_ZEBRA_PA, payload_96)
    if read_aligned(cam, VDF_PANEL_ZEBRA_PA, 96) != payload_96 or read_aligned(cam, kv, 96) != payload_96:
        raise SystemExit("ERROR: AV RAM Hardware Zebra readback mismatch!")
    cam.writeMemory(VPH_ZEBRA_DIRTY_PA, pack("<I", 1) + z_panel)
    print(
        f"SUCCESS (zebra): wrote {lbl} (BK2 0x010701B8={want_en}/B9={want_lv}/0354={want_out:#x} + AV PA {VDF_PANEL_ZEBRA_PA:#010x}).\n"
        f"  Tip: toggle the mode dial (e.g. P<->A) or press Playback->Shutter once after unplugging USB to refresh live view.",
        flush=True,
    )
    return 0


def bk2_locate_raw_byte(cam, bkid: int, expected_attr: int) -> Tuple[int, int]:
    """Locate a 1-byte BK2 key (including attr=0x00 keys without an adjacent factory default byte)."""
    hdr = read_aligned(cam, BK2_RAM_PA, 0x20)
    if hdr[0x0C:0x10] != b"BK2\x00" or hashlib.sha256(hdr).hexdigest() != BK2_HDR_SHA256:
        raise SystemExit(f"ABORT: live BK2 header @ PA {BK2_RAM_PA:#010x} mismatch! Nothing written.")
    reg, sub = bkid >> 16, bkid & 0xFFFF
    reg_bytes = read_aligned(cam, BK2_RAM_PA + 0x100 + reg * 6, 6)
    cnt, base_idx = unpack_from("<HI", reg_bytes, 0)
    if sub >= cnt:
        raise SystemExit(f"ABORT: BKID {bkid:#010x} out of range (cnt={cnt}). Nothing written.")
    ent = read_aligned(cam, BK2_RAM_PA + 0xA06 + (base_idx + sub) * 5, 5)
    attr = ent[0]
    off = ent[1] | (ent[2] << 8) | (ent[3] << 16)
    sz = ent[4]
    if attr != expected_attr or sz != 1:
        raise SystemExit(
            f"ABORT: BKID {bkid:#010x} unexpected descriptor (attr={attr:#x} want {expected_attr:#x}, sz={sz}). Nothing written."
        )
    pa = BK2_RAM_PA + off
    return pa, read_aligned(cam, pa, 1)[0]


def run_awb(cam, mode: str, awb: Optional[str], awb_tint: Optional[str] = None) -> int:
    """Tune RX1 Auto White Balance pull-in (0x00030001/08) and/or base G-M zero-point tint (0x00030000 +0x330)."""
    if not awb and not awb_tint:
        return 0
    eff_mode = "status" if (awb == "status" and not awb_tint) or (awb_tint == "status" and not awb) or (awb == "status" and awb_tint == "status") else mode

    # Verify 0x00030001 & 0x00030008 masked SHA-256
    t1_tables: Dict[str, bytearray] = {}
    for tbl_name, _tbl_va, tbl_pa in COLOR_TABLES:
        raw = bytearray(read_aligned(cam, tbl_pa, COLOR_TABLE_SIZE))
        masked = bytearray(raw)
        for sl in COLOR_SLOTS.values():
            masked[sl.mtx_off : sl.mtx_off + 18] = b"\x00" * 18
            masked[sl.hs_still_off : sl.hs_still_off + 24] = b"\x00" * 24
            masked[sl.hs_movie_off : sl.hs_movie_off + 24] = b"\x00" * 24
        masked[0x3EE:0x400] = b"\x00" * 18
        masked[0x2F1] = 0
        masked[0x3D6:0x3D8] = b"\x00" * 2
        masked[0x3DC:0x3DE] = b"\x00" * 2
        if hashlib.sha256(masked).hexdigest() != COLOR_TABLE_MASKED_SHA256[tbl_name]:
            raise SystemExit(f"ABORT: AV RAM {tbl_name} @ PA {tbl_pa:#010x} masked SHA-256 mismatch! Nothing written.")
        t1_tables[tbl_name] = raw

    # Verify 0x00030000 masked SHA-256
    t0 = bytearray(read_aligned(cam, AWB_T0_PA, COLOR_TABLE_SIZE))
    if hashlib.sha256(awb_mask_t0(t0)).hexdigest() != AWB_T0_MASKED_SHA256:
        raise SystemExit(f"ABORT: AV RAM 0x00030000 @ PA {AWB_T0_PA:#010x} masked SHA-256 mismatch! Nothing written.")

    cur_mov = bytes(t1_tables["0x00030001"][0x3EE:0x3F7])
    cur_stl = bytes(t1_tables["0x00030001"][0x3F7:0x400])
    cur_bmax = t0[0x1FB]
    cur_rmax, cur_bmin = t0[0x1F9], t0[0x1FA]
    cur_name = "custom"
    for k, (pm, ps, pb, _desc) in AWB_PRESETS.items():
        (er, eb), _, _ = awb_t0_extras_for(k)
        if cur_mov == pm and cur_stl == ps and cur_bmax == pb and cur_rmax == er and cur_bmin == eb:
            cur_name = k
            break

    cur_nom = unpack_from("<4H", t0, 0x330)
    cur_tint = "custom"
    for tk, (tnom, _tdesc) in AWB_TINT_PRESETS.items():
        if cur_nom == tnom:
            cur_tint = tk
            break

    print(
        f"\nAuto White Balance (AWB): pullin={cur_name} | "
        f"still(+0x3f7)={cur_stl.hex()} R_max={cur_rmax:#04x} B_min={cur_bmin:#04x} B_max={cur_bmax:#04x}\n"
        f"  Base G-M tint (0x00030000 +0x330): current={cur_tint} | nom55/28={cur_nom}",
        flush=True,
    )
    if eff_mode == "status":
        return 0

    do_pullin = bool(awb and awb != "status")
    do_tint = bool(awb_tint and awb_tint != "status")
    target_key = "stock" if (eff_mode == "restore" or awb == "stock") else awb
    target_tint = "stock" if (eff_mode == "restore" or awb_tint == "stock") else awb_tint

    if eff_mode == "dry-run":
        if do_pullin:
            want_mov, want_stl, want_bmax, want_desc = AWB_PRESETS[target_key]
            print(
                f"Dry run complete (awb): would apply '{target_key}' ({want_desc})\n"
                f"  0x00030001/08 +0x3ee..+0x3ff = {(want_mov + want_stl).hex()} | 0x00030000 +0x1ef/+0x1fb = {want_bmax:#04x}. Nothing written.",
                flush=True,
            )
        if do_tint:
            want_nom, want_tdesc = AWB_TINT_PRESETS[target_tint]
            print(
                f"Dry run complete (awb-tint): would apply '{target_tint}' ({want_tdesc})\n"
                f"  0x00030000 +0x330..+0x337 = {want_nom}. Nothing written.",
                flush=True,
            )
        return 0

    if do_pullin:
        want_mov, want_stl, want_bmax, want_desc = AWB_PRESETS[target_key]
        for tbl_name, tbl_va, tbl_pa in COLOR_TABLES:
            raw = t1_tables[tbl_name]
            raw[0x3EE:0x3F7] = want_mov
            raw[0x3F7:0x400] = want_stl
            chunk = bytes(raw[0x3EC:0x400])
            cam.writeMemory(tbl_pa + 0x3EC, chunk)
            if read_aligned(cam, tbl_pa + 0x3EC, len(chunk)) != chunk or read_aligned(cam, tbl_va + 0x3EC, len(chunk)) != chunk:
                raise SystemExit(f"ERROR: AWB readback mismatch in {tbl_name}!")

        (want_rmax, want_bmin), (want_face1, want_face2), (want_p_rmax, want_p_u1, want_p_u2) = awb_t0_extras_for(target_key)
        t0[0x40:0x44] = pack("<2H", *want_p_rmax)
        t0[0x60:0x64] = pack("<2H", *want_p_u1)
        t0[0x80:0x84] = pack("<2H", *want_p_u2)
        t0[0x1B4:0x1B8] = want_face1
        t0[0x1BC:0x1C0] = want_face2
        t0[0x1ED:0x1F0] = bytes([want_rmax, want_bmin, want_bmax])
        t0[0x1F9:0x1FC] = bytes([want_rmax, want_bmin, want_bmax])
        for w_off in (0x40, 0x60, 0x80, 0x1B4, 0x1BC, 0x1EC, 0x1F8):
            w = bytes(t0[w_off : w_off + 4])
            cam.writeMemory(AWB_T0_PA + w_off, w)
            if read_aligned(cam, AWB_T0_PA + w_off, 4) != w or read_aligned(cam, AWB_T0_VA + w_off, 4) != w:
                raise SystemExit(f"ERROR: AWB T0 readback mismatch @ +{w_off:#x}!")

        print(
            f"SUCCESS (awb): applied '{target_key}' ({want_desc}).\n"
            f"  Affects live view, JPEG, and ARW AsShotNeutral immediately in Auto WB mode!",
            flush=True,
        )

    if do_tint:
        want_nom, want_tdesc = AWB_TINT_PRESETS[target_tint]
        nom_bytes = pack("<4H", *want_nom)
        cam.writeMemory(AWB_T0_PA + 0x330, nom_bytes)
        if read_aligned(cam, AWB_T0_PA + 0x330, 8) != nom_bytes or read_aligned(cam, AWB_T0_VA + 0x330, 8) != nom_bytes:
            raise SystemExit("ERROR: AWB tint readback mismatch @ 0x00030000 +0x330!")
        print(
            f"SUCCESS (awb-tint): applied '{target_tint}' ({want_tdesc}) — nom={want_nom}.\n"
            f"  Reset in-menu WB Shift back to center (0, 0). Affects live view, JPEG, and ARW AsShotNeutral!",
            flush=True,
        )
    return 0


def run_rec_limit(cam, mode: str, rec_limit: Optional[str]) -> int:
    """Remove or restore the 29m50s movie recording time limit via BK2 0x003c0373/74/75."""
    if not rec_limit:
        return 0
    eff_mode = "status" if rec_limit == "status" else mode
    h_pa, h_cur = bk2_locate_raw_byte(cam, 0x003C0373, 0x00)
    m_pa, m_cur = bk2_locate_raw_byte(cam, 0x003C0374, 0x00)
    s_pa, s_cur = bk2_locate_raw_byte(cam, 0x003C0375, 0x00)
    print(
        f"\nMovie Recording Time Limit (BK2 0x003c0373/74/75): "
        f"current={h_cur:02d}:{m_cur:02d}:{s_cur:02d} (PA {h_pa:#010x}/{m_pa:#010x}/{s_pa:#010x})",
        flush=True,
    )
    if eff_mode == "status":
        return 0
    if eff_mode == "restore" or rec_limit == "stock":
        wh, wm, ws, lbl = 0x00, 0x1D, 0x32, "00:29:50 (stock)"
    else:
        wh, wm, ws, lbl = 0x0D, 0x01, 0x00, "13:01:00 (unlimited)"
    if eff_mode == "dry-run":
        print(f"Dry run complete (rec-limit): would set {lbl}. Nothing written.", flush=True)
        return 0
    bk2_write_byte_aligned(cam, h_pa, wh)
    bk2_write_byte_aligned(cam, m_pa, wm)
    bk2_write_byte_aligned(cam, s_pa, ws)
    print(f"SUCCESS (rec-limit): set movie recording limit to {lbl}.", flush=True)
    return 0


def _mask_video_tables(avchd_pq: bytes, mp4_pq: bytes, mp4_fr: bytes) -> Tuple[str, str, str]:
    b1 = bytearray(avchd_pq)
    for idx in (4, 5, 6):
        off = idx * 36
        b1[off + 4 : off + 8] = b"\x00" * 4
        b1[off + 20 : off + 36] = b"\x00" * 16
    b2 = bytearray(mp4_pq)
    b2[2 * 36 + 4 : 2 * 36 + 8] = b"\x00" * 4
    b3 = bytearray(mp4_fr)
    for idx in (0, 1, 3, 4, 5):
        off = idx * 36
        b3[off + 20 : off + 36] = b"\x00" * 16
    return (
        hashlib.sha256(b1).hexdigest(),
        hashlib.sha256(b2).hexdigest(),
        hashlib.sha256(b3).hexdigest(),
    )


def run_video_bitrate(cam, mode: str, video_bitrate: Optional[str]) -> int:
    """Boost or restore H.264 AVCHD/MP4 video bitrate & HRD tables in volatile AV RAM."""
    if not video_bitrate:
        return 0
    eff_mode = "status" if video_bitrate == "status" else mode
    target_key = "stock" if (eff_mode == "restore" or video_bitrate == "restore") else video_bitrate

    vid_shift = None
    for cand_shift in (0, 0x18):
        avchd_pq = bytearray(read_aligned(cam, VIDEO_AVCHD_PQ_PA + cand_shift, VIDEO_TBL_SIZE))
        mp4_pq = bytearray(read_aligned(cam, VIDEO_MP4_PQ_PA + cand_shift, VIDEO_TBL_SIZE))
        mp4_fr = bytearray(read_aligned(cam, VIDEO_MP4_FR_PA + cand_shift, VIDEO_TBL_SIZE))
        s1, s2, s3 = _mask_video_tables(avchd_pq, mp4_pq, mp4_fr)
        if (
            s1 == VIDEO_AVCHD_PQ_MASKED_SHA256
            and s2 == VIDEO_MP4_PQ_MASKED_SHA256
            and s3 == VIDEO_MP4_FR_MASKED_SHA256
        ):
            vid_shift = cand_shift
            if cand_shift != 0:
                print(f"  Detected 2012-build video bitrate table offset (+{cand_shift:#x}).", flush=True)
            break
    if vid_shift is None:
        raise SystemExit(
            f"ABORT: AV RAM video bitrate table SHA-256 mismatch (checked +0x0 and +0x18)!\n"
            f"  AVCHD_PQ={s1[:16]} MP4_PQ={s2[:16]} MP4_FR={s3[:16]}. Nothing written."
        )

    fh_br = unpack_from("<I", avchd_pq, 4 * 36 + 4)[0]
    fx_br = unpack_from("<I", avchd_pq, 5 * 36 + 4)[0]
    ps_br = unpack_from("<I", avchd_pq, 6 * 36 + 4)[0]
    mp4_br = unpack_from("<I", mp4_pq, 2 * 36 + 4)[0]
    print(
        f"\nVideo Bitrate (AV RAM): AVCHD PS(60p)={ps_br/1e6:.1f}M, FX(24p/60i)={fx_br/1e6:.1f}M, "
        f"FH={fh_br/1e6:.1f}M | MP4(1440x1080)={mp4_br/1e6:.1f}M",
        flush=True,
    )
    if eff_mode == "status":
        return 0

    pr = VIDEO_BITRATE_PRESETS[target_key]
    if eff_mode == "dry-run":
        print(f"Dry run complete (video-bitrate): would apply '{target_key}' — {pr['desc']}. Nothing written.", flush=True)
        return 0

    for idx, (br, ns, cs, nv, cv) in pr["avchd"].items():
        off = idx * 36
        avchd_pq[off + 4 : off + 8] = pack("<I", br)
        avchd_pq[off + 20 : off + 36] = pack("<4I", ns, cs, nv, cv)
    mp4_pq[2 * 36 + 4 : 2 * 36 + 8] = pack("<I", pr["mp4_br"])
    ns, cs, nv, cv = pr["mp4_hrd"]
    hrd_bytes = pack("<4I", ns, cs, nv, cv)
    for idx in (0, 1, 3, 4, 5):
        off = idx * 36
        mp4_fr[off + 20 : off + 36] = hrd_bytes

    for label, pa, buf in (
        ("AVCHD_PQ", VIDEO_AVCHD_PQ_PA + vid_shift, bytes(avchd_pq)),
        ("MP4_PQ", VIDEO_MP4_PQ_PA + vid_shift, bytes(mp4_pq)),
        ("MP4_FR", VIDEO_MP4_FR_PA + vid_shift, bytes(mp4_fr)),
    ):
        kv = pa - 0x80000000 + 0xC0000000
        cam.writeMemory(pa, buf)
        if read_aligned(cam, pa, VIDEO_TBL_SIZE) != buf or read_aligned(cam, kv, VIDEO_TBL_SIZE) != buf:
            raise SystemExit(f"ERROR: {label} video bitrate readback mismatch!")

    print(f"SUCCESS (video-bitrate): applied '{target_key}' — {pr['desc']}.", flush=True)
    return 0


def run_nr_grain(cam, mode: str, nr_grain: Optional[str]) -> int:
    """Separate Luma NR from Chroma NR in volatile AV RAM (0x0003001b, 0x00030010, 0x00030013)."""
    if not nr_grain:
        return 0
    eff_mode = "status" if nr_grain == "status" else mode
    target_key = "stock" if (eff_mode == "restore" or nr_grain == "stock") else nr_grain

    b1b = bytearray(read_aligned(cam, NR_001B_PA, 256))
    b10 = bytearray(read_aligned(cam, NR_0010_PA, 256))
    b13 = bytearray(read_aligned(cam, NR_0013_PA, 256))

    m1b = bytearray(b1b); m1b[0xCE:0xE6] = b"\x00" * 24
    m10 = bytearray(b10); m10[0x0C] = 0
    m13 = bytearray(b13); m13[0x06:0x0C] = b"\x00" * 6
    if (
        hashlib.sha256(m1b).hexdigest() != NR_001B_MSHA
        or hashlib.sha256(m10).hexdigest() != NR_0010_MSHA
        or hashlib.sha256(m13).hexdigest() != NR_0013_MSHA
    ):
        raise SystemExit("ABORT: AV RAM NR table (0x0003001b/10/13) masked SHA-256 mismatch! Nothing written.")

    cur_1b, cur_10, cur_13 = bytes(b1b[0xCE:0xE6]), b10[0x0C], bytes(b13[0x06:0x0C])
    # Mask out sk_on (byte +5 of each 8B band & byte +5 of lv) so --nr-grain and --skin-protect are orthogonal
    def _strip_sk_1b(buf24: bytes) -> bytes:
        b = bytearray(buf24)
        b[5] = b[13] = b[21] = 0
        return bytes(b)
    def _strip_sk_13(buf6: bytes) -> bytes:
        b = bytearray(buf6)
        b[5] = 0
        return bytes(b)
    cur_name = next((k for k, (p1b, p10, p13, _) in NR_GRAIN_PRESETS.items() if _strip_sk_1b(cur_1b) == p1b and cur_10 == p10 and _strip_sk_13(cur_13) == p13), "custom")
    print(
        f"\nLuma/Chroma NR Split (0x0003001b/10/13): current={cur_name} | "
        f"still_hi={list(cur_1b[:6])} gate={cur_10} lv={list(cur_13)}",
        flush=True,
    )
    if eff_mode == "status":
        return 0
    w1b, w10, w13, wdesc = NR_GRAIN_PRESETS[target_key]
    if eff_mode == "dry-run":
        print(f"Dry run complete (nr-grain): would apply '{target_key}' — {wdesc}. Nothing written.", flush=True)
        return 0

    # Preserve existing sk_on bytes unless explicitly restoring
    nb1b = bytearray(w1b)
    nb13 = bytearray(w13)
    if eff_mode != "restore":
        nb1b[5], nb1b[13], nb1b[21] = cur_1b[5], cur_1b[13], cur_1b[21]
        nb13[5] = cur_13[5]
    b1b[0xCE:0xE6] = nb1b
    b10[0x0C] = w10
    b13[0x06:0x0C] = nb13
    for label, pa, buf, start, length in (
        ("0x0003001b", NR_001B_PA, b1b, 0xCC, 28),
        ("0x00030010", NR_0010_PA, b10, 0x0C, 4),
        ("0x00030013", NR_0013_PA, b13, 0x04, 8),
    ):
        chunk = bytes(buf[start : start + length])
        kv = pa - 0x80000000 + 0xC0000000
        cam.writeMemory(pa + start, chunk)
        if read_aligned(cam, pa + start, length) != chunk or read_aligned(cam, kv + start, length) != chunk:
            raise SystemExit(f"ERROR: NR readback mismatch in {label}!")
    print(f"SUCCESS (nr-grain): applied '{target_key}' — {wdesc}.", flush=True)
    return 0


# RX1 fw 1.00 only. Experimental directional APC adjustment, no flash writes.
APC_MENU_PA = 0x83A0C664
APC_MENU_STOCK = bytes.fromhex("00100006000000000010000602000200" + "0204060802040608"*2)
APC_BASE = bytes.fromhex("80008000800007040600000704060000")
APC_CODE_SHA = "89b61acec2fead43a08203f997a8b6d3a005b4825d06c5fc80be9ab47fc4cf39"


APC_BASE_PA = 0x83a0c324
APC_LEVELS = {"off": 0, "organic": 1, "natural": 2, "stock": 7}


def apc_candidate(name):
    table = bytearray(APC_BASE)
    table[6] = table[11] = APC_LEVELS[name]
    return bytes(table)


def run_apc_base(cam, mode, name):
    def read_both(pa, size):
        data = read_aligned(cam, pa, size)
        if len(data) != size or data != read_aligned(cam, pa + 0x40000000, size):
            raise RuntimeError("APC RAM aliases disagree")
        return data

    if hashlib.sha256(read_both(0x834ee57c, 800)).hexdigest() != APC_CODE_SHA:
        raise RuntimeError("Unknown APC firmware")
    if read_both(APC_MENU_PA, 32) != APC_MENU_STOCK or read_both(0x83a110a4, 1) != b'\0':
        raise RuntimeError("Unexpected menu or active shared gain table")
    original = read_both(APC_BASE_PA, 16)
    current = next((k for k in APC_LEVELS if apc_candidate(k) == original), None)
    if current is None:
        raise RuntimeError("Unknown APC base table")
    print(f"APC directional base: {current}, original={original.hex()}", flush=True)
    if mode == "status":
        return 0
    target = apc_candidate("stock" if mode == "restore" else name)
    print(f"{mode}: changed offsets {[hex(i) for i in range(16) if original[i]!=target[i]]}", flush=True)
    if original == target or mode == "dry-run":
        return 0
    if mode not in ("apply", "restore") or read_both(APC_BASE_PA, 16) != original:
        raise RuntimeError("Unexpected action or concurrent table change")
    try:
        # One aligned 8-byte transfer. Preserve all intervening bytes.
        cam.writeMemory(APC_BASE_PA + 4, target[4:12])
        if read_both(APC_BASE_PA, 16) != target:
            raise RuntimeError("APC readback mismatch")
    except BaseException:
        cam.writeMemory(APC_BASE_PA + 4, original[4:12])
        if read_both(APC_BASE_PA, 16) != original:
            raise RuntimeError("APC rollback unverified; power cycle before use")
        raise
    print("APC table RAM readback verified. Image effect untested.", flush=True)
    return 0


def run_sharpness_pro(cam, mode: str, sharp: Optional[str]) -> int:
    """Tune Aperture white-halo overshoot clips (0x0003000e) & 11-point ISO coring (0x00030111)."""
    if not sharp:
        return 0
    eff_mode = "status" if sharp == "status" else mode
    target_key = "stock" if (eff_mode == "restore" or sharp == "stock") else sharp

    b0e = bytearray(read_aligned(cam, SHARP_000E_PA, 256))
    b11 = bytearray(read_aligned(cam, SHARP_0111_PA, 256))

    m0e = bytearray(b0e)
    for s, ln in ((0x84, 22), (0xB0, 22), (0xDC, 22), (0xF8, 4)):
        m0e[s : s + ln] = b"\x00" * ln
    m11 = bytearray(b11)
    m11[0x16:0x2C] = b"\x00" * 22
    m11[0x64:0x7A] = b"\x00" * 22
    if hashlib.sha256(m0e).hexdigest() != SHARP_000E_MSHA or hashlib.sha256(m11).hexdigest() != SHARP_0111_MSHA:
        raise SystemExit("ABORT: AV RAM Aperture table (0x0003000e/0111) masked SHA-256 mismatch! Nothing written.")

    cur_clips = (unpack_from("<H", b0e, 0x84)[0], unpack_from("<H", b0e, 0xB0)[0], unpack_from("<H", b0e, 0xDC)[0])
    cur_f8 = bytes(b0e[0xF8:0xFC])
    cur_cor = unpack_from("<11H", b11, 0x16)
    cur_name = next((k for k, (cl, f8, cor, _) in SHARP_PRO_PRESETS.items() if cur_clips == cl and cur_f8 == f8 and cur_cor == cor), "custom")
    print(
        f"\nAperture Anti-Halo & Coring (0x0003000e/0111): current={cur_name} | "
        f"clips={cur_clips} f8={cur_f8.hex()} coring={list(cur_cor)}",
        flush=True,
    )
    if eff_mode == "status":
        return 0
    wcl, wf8, wcor, wdesc = SHARP_PRO_PRESETS[target_key]
    if eff_mode == "dry-run":
        print(f"Dry run complete (sharpness-pro): would apply '{target_key}' — {wdesc}. Nothing written.", flush=True)
        return 0

    for off, val in ((0x84, wcl[0]), (0xB0, wcl[1]), (0xDC, wcl[2])):
        b0e[off : off + 22] = pack("<11H", *([val] * 11))
    b0e[0xF8:0xFC] = wf8
    cor_bytes = pack("<11H", *wcor)
    b11[0x16:0x2C] = cor_bytes
    b11[0x64:0x7A] = cor_bytes

    for label, pa, buf, start, length in (
        ("0x0003000e", SHARP_000E_PA, b0e, 0x84, 0x78),
        ("0x00030111(v)", SHARP_0111_PA, b11, 0x14, 24),
        ("0x00030111(h)", SHARP_0111_PA, b11, 0x64, 24),
    ):
        chunk = bytes(buf[start : start + length])
        kv = pa - 0x80000000 + 0xC0000000
        cam.writeMemory(pa + start, chunk)
        if read_aligned(cam, pa + start, length) != chunk or read_aligned(cam, kv + start, length) != chunk:
            raise SystemExit(f"ERROR: Sharpness readback mismatch in {label}!")
    print(f"SUCCESS (sharpness-pro): applied '{target_key}' — {wdesc}.", flush=True)
    return 0


def run_zoom_sharp(cam, mode: str, zoom_sharp: Optional[str]) -> int:
    """Tune Digital Zoom / CIZ / SPICA apgain_DigitalZOOM multiplier in 0x0003000f (PA 0x83A0C5A4)."""
    if not zoom_sharp:
        return 0
    eff_mode = "status" if zoom_sharp == "status" else mode
    target_key = "stock" if (eff_mode == "restore" or zoom_sharp == "stock") else zoom_sharp

    raw = bytearray(read_aligned(cam, ZOOM_SHARP_000F_PA, 256))
    m = bytearray(raw)
    m[0x62:0x6A] = b"\x00" * 8
    m[0xE8:0xEE] = b"\x00" * 6
    if hashlib.sha256(m).hexdigest() != ZOOM_SHARP_000F_MSHA:
        raise SystemExit("ABORT: AV RAM 0x0003000f masked SHA-256 mismatch! Nothing written.")

    cur_spica = unpack_from("<4H", raw, 0x62)
    cur_norm = unpack_from("<3H", raw, 0xE8)
    cur_name = next((k for k, (sp, nm, _) in ZOOM_SHARP_PRESETS.items() if cur_spica == sp and cur_norm == nm), "custom")
    print(
        f"\nDigital Zoom / SPICA Sharpening (0x0003000f @ PA {ZOOM_SHARP_000F_PA:#010x}): current={cur_name} | "
        f"SPICA={[hex(x) for x in cur_spica]} Normal={[hex(x) for x in cur_norm]}",
        flush=True,
    )
    if eff_mode == "status":
        return 0
    wsp, wnm, wdesc = ZOOM_SHARP_PRESETS[target_key]
    if eff_mode == "dry-run":
        print(f"Dry run complete (zoom-sharp): would apply '{target_key}' — {wdesc}. Nothing written.", flush=True)
        return 0

    raw[0x62:0x6A] = pack("<4H", *wsp)
    raw[0xE8:0xEE] = pack("<3H", *wnm)
    for label, start, length in (("0x0003000f(SPICA)", 0x60, 12), ("0x0003000f(Norm)", 0xE8, 8)):
        chunk = bytes(raw[start : start + length])
        kv = ZOOM_SHARP_000F_PA - 0x80000000 + 0xC0000000
        cam.writeMemory(ZOOM_SHARP_000F_PA + start, chunk)
        if read_aligned(cam, ZOOM_SHARP_000F_PA + start, length) != chunk or read_aligned(cam, kv + start, length) != chunk:
            raise SystemExit(f"ERROR: {label} readback mismatch!")
    print(f"SUCCESS (zoom-sharp): applied '{target_key}' — {wdesc}.", flush=True)
    return 0


def run_cnr_edge(cam, mode: str, cnr_edge: Optional[str]) -> int:
    """Tune Chroma NR (NR_CNR) edge-preservation thresholds (_eg) in 0x00030018/1a/4a while keeping flat-area _cn untouched."""
    if not cnr_edge:
        return 0
    eff_mode = "status" if cnr_edge == "status" else mode
    target_key = "stock" if (eff_mode == "restore" or cnr_edge == "stock") else cnr_edge

    r18 = bytearray(read_aligned(cam, CNR_0018_PA, 256))
    r1a = bytearray(read_aligned(cam, CNR_001A_PA, 256))
    r4a = bytearray(read_aligned(cam, CNR_004A_PA, 256))

    m18 = bytearray(r18)
    m18[0x62:0x78] = b"\x00" * 22
    m18[0xFA:0x100] = b"\x00" * 6
    m1a = bytearray(r1a)
    m1a[0x00:0x10] = b"\x00" * 16
    m4a = bytearray(r4a)
    m4a[0x2C:0x42] = b"\x00" * 22
    m4a[0x58:0x6E] = b"\x00" * 22

    if hashlib.sha256(m18).hexdigest() != CNR_0018_MSHA:
        raise SystemExit("ABORT: AV RAM 0x00030018 masked SHA-256 mismatch! Nothing written.")
    if hashlib.sha256(m1a).hexdigest() != CNR_001A_MSHA:
        raise SystemExit("ABORT: AV RAM 0x0003001a masked SHA-256 mismatch! Nothing written.")
    if hashlib.sha256(m4a).hexdigest() != CNR_004A_MSHA:
        raise SystemExit("ABORT: AV RAM 0x0003004a masked SHA-256 mismatch! Nothing written.")

    cur_rg18 = unpack_from("<11H", r18, 0x62)
    cur_bg18 = unpack_from("<3H", r18, 0xFA) + unpack_from("<8H", r1a, 0x00)
    cur_rg4a = unpack_from("<11H", r4a, 0x2C)
    cur_bg4a = unpack_from("<11H", r4a, 0x58)
    cur_name = next(
        (k for k, (n_eg, l_eg, _) in CNR_EDGE_PRESETS.items() if cur_rg18 == n_eg and cur_bg18 == n_eg and cur_rg4a == l_eg and cur_bg4a == l_eg),
        "custom",
    )
    print(
        f"\nChroma NR Edge-Preservation (0x00030018/1a/4a): current={cur_name} | "
        f"norm_eg[ISO3200..25600]={list(cur_rg18[5:])} low_eg[ISO3200..25600]={list(cur_rg4a[5:])}",
        flush=True,
    )
    if eff_mode == "status":
        return 0
    wn_eg, wl_eg, wdesc = CNR_EDGE_PRESETS[target_key]
    if eff_mode == "dry-run":
        print(f"Dry run complete (cnr-edge): would apply '{target_key}' — {wdesc}. Nothing written.", flush=True)
        return 0

    r18[0x62:0x78] = pack("<11H", *wn_eg)
    r18[0xFA:0x100] = pack("<3H", *wn_eg[:3])
    r1a[0x00:0x10] = pack("<8H", *wn_eg[3:])
    r4a[0x2C:0x42] = pack("<11H", *wl_eg)
    r4a[0x58:0x6E] = pack("<11H", *wl_eg)

    writes = (
        ("0x00030018(rg_eg)", CNR_0018_PA, r18, 0x60, 24),
        ("0x00030018(bg_eg)", CNR_0018_PA, r18, 0xF8, 8),
        ("0x0003001a(bg_eg)", CNR_001A_PA, r1a, 0x00, 16),
        ("0x0003004a(rg_eg)", CNR_004A_PA, r4a, 0x2C, 24),
        ("0x0003004a(bg_eg)", CNR_004A_PA, r4a, 0x58, 24),
    )
    for label, base_pa, buf, start, length in writes:
        chunk = bytes(buf[start : start + length])
        kv = base_pa - 0x80000000 + 0xC0000000
        cam.writeMemory(base_pa + start, chunk)
        if read_aligned(cam, base_pa + start, length) != chunk or read_aligned(cam, kv + start, length) != chunk:
            raise SystemExit(f"ERROR: {label} readback mismatch!")
    print(f"SUCCESS (cnr-edge): applied '{target_key}' — {wdesc}.", flush=True)
    return 0


def run_lut3d(cam, mode: str, lut3d: Optional[str]) -> int:
    """Apply or restore CXD4132 hardware 5x9x9 YCbCr 3D-LUT (0x00030004 @ PA 0x83A0799C) & poke dirty flag."""
    if not lut3d:
        return 0
    eff_mode = "status" if lut3d == "status" else mode
    target_key = "stock" if (eff_mode == "restore" or lut3d == "stock") else lut3d

    cur = read_aligned(cam, LUT3D_PA, LUT3D_SIZE)
    cur_key, want = lut3d_transform(cur, "stock" if eff_mode == "status" else target_key)
    print(f"\nHardware 5x9x9 3D-LUT (0x00030004 @ PA {LUT3D_PA:#010x}): current={cur_key}", flush=True)
    if eff_mode == "status":
        return 0
    wdesc = LUT3D_PRESETS[target_key][2]
    if eff_mode == "dry-run":
        print(f"Dry run complete (lut3d): would apply '{target_key}' — {wdesc}. Nothing written.", flush=True)
        return 0

    kv = LUT3D_PA - 0x80000000 + 0xC0000000
    cam.writeMemory(LUT3D_PA, want)
    if read_aligned(cam, LUT3D_PA, LUT3D_SIZE) != want or read_aligned(cam, kv, LUT3D_SIZE) != want:
        raise SystemExit("ERROR: 3D-LUT 0x00030004 readback mismatch!")
    # Poke 0xC3AE6A7C+0x1C (PA 0x83AE6A98) = 1 so Create3DLUT rebuilds immediately on next LV/Still frame
    dirty_w = bytearray(read_aligned(cam, LUT3D_DIRTY_PA, 4))
    dirty_w[0] = 1
    cam.writeMemory(LUT3D_DIRTY_PA, bytes(dirty_w))
    print(
        f"SUCCESS (lut3d): applied '{target_key}' — {wdesc}.\n"
        f"  Triggered Create3DLUT dirty flag @ PA {LUT3D_DIRTY_PA:#010x} (active immediately in Live View & Still JPEG)!",
        flush=True,
    )
    return 0


def run_iso_auto_min_ss(cam, mode: str, min_ss: Optional[str]) -> int:
    """Set A-mode ISO Auto Minimum Shutter Speed in volatile AV RAM (table1[1] @ PA 0x8397E9EA)."""
    if not min_ss:
        return 0
    eff_mode = "status" if min_ss == "status" else mode
    target_key = "1/80" if (eff_mode == "restore" or min_ss == "stock") else min_ss

    raw_blk = bytearray(read_aligned(cam, PLINE_A_PA - 2, PLINE_SIZE + 2))
    tbl = bytearray(raw_blk[2 : 2 + PLINE_SIZE])
    masked = bytearray(tbl)
    masked[0x58:0x5C] = b"\x00" * 4
    masked[0xA8:0xAC] = b"\x00" * 4
    if hashlib.sha256(masked).hexdigest() != PLINE_A_MASKED_SHA256:
        raise SystemExit("ABORT: A-mode Program Line table1[1] masked SHA-256 mismatch! Nothing written.")

    cur_tv = unpack_from("<H", tbl, 0x58)[0]
    cur_name = next((k for k, v in ISO_AUTO_MIN_SS_TV.items() if v == cur_tv), f"custom({cur_tv:#06x})")
    print(f"\nA-Mode ISO Auto Min. SS (table1[1] @ PA {PLINE_A_PA:#010x}): current={cur_name} (Tv={cur_tv:#06x})", flush=True)
    if eff_mode == "status":
        return 0
    want_tv = ISO_AUTO_MIN_SS_TV[target_key]
    if eff_mode == "dry-run":
        print(f"Dry run complete (iso-auto-min-ss): would set {target_key}s (Tv={want_tv:#06x}). Nothing written.", flush=True)
        return 0

    tbl[0x58:0x5C] = pack("<HH", want_tv, want_tv)
    tbl[0xA8:0xAC] = pack("<HH", (0x2800 + want_tv) & 0xFFFF, (0x3000 + want_tv) & 0xFFFF)
    raw_blk[2 : 2 + PLINE_SIZE] = tbl
    # Write only the two 8-byte 4B-aligned spans covering +0x58..+0x5b and +0xa8..+0xab
    for off in (0x58, 0xA8):
        # raw_blk offset = 2 + off -> align down to 4B boundary
        a_off = (2 + off) & ~3
        chunk = bytes(raw_blk[a_off : a_off + 8])
        pa = (PLINE_A_PA - 2) + a_off
        kv = pa - 0x80000000 + 0xC0000000
        cam.writeMemory(pa, chunk)
        if read_aligned(cam, pa, 8) != chunk or read_aligned(cam, kv, 8) != chunk:
            raise SystemExit(f"ERROR: ISO Auto Min. SS readback mismatch @ PA {pa:#010x}!")
    print(f"SUCCESS (iso-auto-min-ss): set A-mode Auto-ISO floor to {target_key}s (Tv={want_tv:#06x}).", flush=True)
    return 0


def run_p_line(cam, mode: str, p_line: Optional[str]) -> int:
    """Replace P-mode Still Capture Program Line in volatile AV RAM (table1[0] @ PA 0x8397E920)."""
    if not p_line:
        return 0
    eff_mode = "status" if p_line == "status" else mode
    target_key = "stock" if (eff_mode == "restore" or p_line == "stock") else p_line

    raw_blk = bytearray(read_aligned(cam, PLINE_P_PA, PLINE_SIZE + 2))
    cur_tbl = bytes(raw_blk[:PLINE_SIZE])
    cur_sha = hashlib.sha256(cur_tbl).hexdigest()
    built = {k: build_pline_bytes(pts) for k, (pts, _) in PLINE_P_PRESETS.items()}
    if hashlib.sha256(built["stock"]).hexdigest() != PLINE_P_STOCK_SHA256:
        raise SystemExit("ABORT: internal stock P-line SHA-256 mismatch!")
    cur_name = next((k for k, b in built.items() if hashlib.sha256(b).hexdigest() == cur_sha), None)
    if cur_name is None:
        raise SystemExit(f"ABORT: P-mode Program Line SHA-256 {cur_sha[:16]}... does not match any known preset! Nothing written.")
    print(f"\nP-Mode Program Line (table1[0] @ PA {PLINE_P_PA:#010x}): current={cur_name}", flush=True)
    if eff_mode == "status":
        return 0
    want_tbl = built[target_key]
    wdesc = PLINE_P_PRESETS[target_key][1]
    if eff_mode == "dry-run":
        print(f"Dry run complete (p-line): would apply '{target_key}' — {wdesc}. Nothing written.", flush=True)
        return 0

    raw_blk[:PLINE_SIZE] = want_tbl
    chunk = bytes(raw_blk)
    kv = PLINE_P_PA - 0x80000000 + 0xC0000000
    cam.writeMemory(PLINE_P_PA, chunk)
    if read_aligned(cam, PLINE_P_PA, len(chunk)) != chunk or read_aligned(cam, kv, len(chunk)) != chunk:
        raise SystemExit("ERROR: P-mode Program Line readback mismatch!")
    print(f"SUCCESS (p-line): applied '{target_key}' — {wdesc}.", flush=True)
    return 0


def write_2b_aligned(cam, pa: int, payload: bytes, label: str) -> None:
    """Write an even-length payload at a 2-byte-aligned physical address via 4-byte-aligned RMW + PA/VA verify."""
    pad_head = pa & 3
    a_pa = pa - pad_head
    a_len = ((pad_head + len(payload) + 3) // 4) * 4
    buf = bytearray(read_aligned(cam, a_pa, a_len))
    buf[pad_head : pad_head + len(payload)] = payload
    chunk = bytes(buf)
    kv = a_pa - 0x80000000 + 0xC0000000
    cam.writeMemory(a_pa, chunk)
    if read_aligned(cam, a_pa, a_len) != chunk or read_aligned(cam, kv, a_len) != chunk:
        raise SystemExit(f"ERROR: {label} readback mismatch @ PA {pa:#010x}!")


def run_portrait_lut(cam, mode: str, portrait_lut: Optional[str]) -> int:
    """Bind & apply Portrait-exclusive 2nd hardware 5x9x9 3D-LUT (0x00030006 + 0x00030001/08 +0x2F1)."""
    if not portrait_lut:
        return 0
    eff_mode = "status" if portrait_lut == "status" else mode
    target_key = "stock" if (eff_mode == "restore" or portrait_lut == "stock") else portrait_lut

    t1_tables: Dict[str, bytearray] = {}
    for tbl_name, _tbl_va, tbl_pa in COLOR_TABLES:
        raw = bytearray(read_aligned(cam, tbl_pa, COLOR_TABLE_SIZE))
        masked = bytearray(raw)
        for sl in COLOR_SLOTS.values():
            masked[sl.mtx_off : sl.mtx_off + 18] = b"\x00" * 18
            masked[sl.hs_still_off : sl.hs_still_off + 24] = b"\x00" * 24
            masked[sl.hs_movie_off : sl.hs_movie_off + 24] = b"\x00" * 24
        masked[0x3EE:0x400] = b"\x00" * 18
        masked[0x2F1] = 0
        masked[0x3D6:0x3D8] = b"\x00" * 2
        masked[0x3DC:0x3DE] = b"\x00" * 2
        if hashlib.sha256(masked).hexdigest() != COLOR_TABLE_MASKED_SHA256[tbl_name]:
            raise SystemExit(f"ABORT: AV RAM {tbl_name} masked SHA-256 mismatch! Nothing written.")
        t1_tables[tbl_name] = raw

    cur_lut = read_aligned(cam, PORTRAIT_LUT_PA, LUT3D_SIZE)
    cur_key, want_lut = portrait_lut_transform(cur_lut, "stock" if eff_mode == "status" else target_key)
    cur_sel = t1_tables["0x00030001"][0x2F1]
    print(
        f"\nPortrait-Exclusive 2nd 3D-LUT (0x00030006 @ PA {PORTRAIT_LUT_PA:#010x}): "
        f"current={cur_key} (+0x2F1={cur_sel:#04x})",
        flush=True,
    )
    if eff_mode == "status":
        return 0
    _, _, want_sel, wdesc = PORTRAIT_LUT_PRESETS[target_key]
    if eff_mode == "dry-run":
        print(f"Dry run complete (portrait-lut): would apply '{target_key}' (+0x2F1={want_sel:#04x}) — {wdesc}. Nothing written.", flush=True)
        return 0

    kv = PORTRAIT_LUT_PA - 0x80000000 + 0xC0000000
    cam.writeMemory(PORTRAIT_LUT_PA, want_lut)
    if read_aligned(cam, PORTRAIT_LUT_PA, LUT3D_SIZE) != want_lut or read_aligned(cam, kv, LUT3D_SIZE) != want_lut:
        raise SystemExit("ERROR: Portrait 3D-LUT 0x00030006 readback mismatch!")

    for tbl_name, tbl_va, tbl_pa in COLOR_TABLES:
        raw = t1_tables[tbl_name]
        raw[0x2F1] = want_sel
        w = bytes(raw[0x2F0:0x2F4])
        cam.writeMemory(tbl_pa + 0x2F0, w)
        if read_aligned(cam, tbl_pa + 0x2F0, 4) != w or read_aligned(cam, tbl_va + 0x2F0, 4) != w:
            raise SystemExit(f"ERROR: Portrait LUT selector +0x2F1 readback mismatch in {tbl_name}!")

    dirty_w = bytearray(read_aligned(cam, LUT3D_DIRTY_PA, 4))
    dirty_w[0] = 1
    cam.writeMemory(LUT3D_DIRTY_PA, bytes(dirty_w))
    print(
        f"SUCCESS (portrait-lut): applied '{target_key}' (+0x2F1={want_sel:#04x}) — {wdesc}.\n"
        f"  Turn the Mode Dial to SCN -> Portrait (场景选择: 人像) to activate this 5x9x9 3D-LUT!\n"
        f"  (In P/A/S/M Creative Style 'Portrait', RX1 shares 3D-LUT #0; use --color portrait=classic-neg for P/A/S/M.)",
        flush=True,
    )
    return 0


def run_tone_curve(cam, mode: str, tone_curve: Optional[str]) -> int:
    """Install 4 selectable 10-bit filmic hardware S-curves on Contrast -2/-1/+1/+2 + fix FL3 Base Gamma."""
    if not tone_curve:
        return 0
    eff_mode = "status" if tone_curve == "status" else mode

    # Inspect Contrast -2/-1/+1/+2 curves (2048B each)
    states = []
    targets: List[Tuple[str, int, bytes]] = []
    for cname, pa, stock_sha, desc in TONE_CONTRAST_SLOTS:
        cur = read_aligned(cam, pa - 2, 2052)[2 : 2 + 2048]
        want = make_filmic_tone_curve(cname)
        cur_sha = hashlib.sha256(cur).hexdigest()
        want_sha = hashlib.sha256(want).hexdigest()
        if cur_sha == stock_sha:
            st = "stock"
        elif cur_sha == want_sha:
            st = "filmic"
        else:
            raise SystemExit(f"ABORT: ToneTbl_Contrast ({cname}) @ PA {pa:#010x} unexpected SHA-256 {cur_sha[:16]}...!")
        states.append(f"{cname}={st}")
        targets.append((desc, pa, want))

    # Inspect Light/FL3 pair 7 Base Gamma (blend 70% Standard + 30% Light to fix over-bright highlights)
    fl3_targets: List[Tuple[int, bytes]] = []
    fl3_states = []
    for fl3_pa, std_pa, stock_sha in GAMMA_FL3_PAIRS:
        cur = read_aligned(cam, fl3_pa - 2, 4100)[2 : 2 + 4096]
        std = read_aligned(cam, std_pa - 2, 4100)[2 : 2 + 4096]
        cur_sha = hashlib.sha256(cur).hexdigest()
        std_vals = unpack_from("<2048H", std, 0)
        if cur_sha == stock_sha:
            cur_vals = unpack_from("<2048H", cur, 0)
            blended = pack("<2048H", *[min(1023, int(round(0.70 * s + 0.30 * c))) for s, c in zip(std_vals, cur_vals)])
            fl3_states.append("stock")
            fl3_targets.append((fl3_pa, blended))
        else:
            fl3_states.append("calibrated")

    print(f"\nHardware 10-bit Filmic Tone Curves: {', '.join(states)} | FL3_Gamma={fl3_states[0]}", flush=True)
    if eff_mode == "status":
        return 0
    if eff_mode == "restore" or tone_curve == "stock":
        print("Note: ToneTbl_Contrast & FL3 Base Gamma live in volatile AV RAM — pull battery (~10s) to restore 100% stock.", flush=True)
        return 0
    if eff_mode == "dry-run":
        print("Dry run complete (tone-curve): would write 4 filmic S-curves (Contrast -2/-1/+1/+2) + calibrated FL3 Base Gamma. Nothing written.", flush=True)
        return 0

    for desc, pa, want in targets:
        write_2b_aligned(cam, pa, want, desc)
    for fl3_pa, blended in fl3_targets:
        write_2b_aligned(cam, fl3_pa, blended, f"FL3 Gamma {fl3_pa:#010x}")
    print(
        "SUCCESS (tone-curve): installed 4 selectable 10-bit filmic curves + calibrated FL3 Base Gamma!\n"
        "  Dial Contrast in-camera (0 = stock linear):\n"
        "    Contrast -2 = Sony S-Cinetone (whitepaper 3-piece log highlight roll-off)\n"
        "    Contrast -1 = Fuji Classic Chrome (abpy/FujifilmCameraProfiles vs Provia)\n"
        "    Contrast +1 = Fuji Classic Negative (abpy/FujifilmCameraProfiles vs Provia)\n"
        "    Contrast +2 = Kodak Vision3 250D / 2383 print (sjclijie/grmod-origin-luts)",
        flush=True,
    )
    return 0


def run_bw_leica(cam, mode: str, bw_leica: Optional[str]) -> int:
    """Apply Leica Monochrom S-curve onto RX1's isolated B&W Base Gamma (pair 4, volatile AV RAM)."""
    if not bw_leica:
        return 0
    eff_mode = "status" if bw_leica == "status" else mode

    targets: List[Tuple[int, bytes]] = []
    st_list = []
    for pa, stock_sha in GAMMA_BW_PAIRS:
        cur = read_aligned(cam, pa, 4096)
        cur_sha = hashlib.sha256(cur).hexdigest()
        if cur_sha == stock_sha:
            st_list.append("stock")
            targets.append((pa, make_leica_bw_gamma(cur)))
        else:
            st_list.append("leica")
    print(f"\nLeica Monochrom B&W Base Gamma (pair 4 isolated): current={st_list[0]}", flush=True)
    if eff_mode == "status":
        return 0
    if eff_mode == "restore" or bw_leica == "stock":
        print("Note: B&W Base Gamma lives in volatile AV RAM — pull battery (~10s) to restore 100% stock.", flush=True)
        return 0
    if eff_mode == "dry-run":
        print("Dry run complete (bw-leica): would apply Leica Monochrom S-curve to isolated B&W pair 4 Gamma. Nothing written.", flush=True)
        return 0
    for pa, want in targets:
        write_2b_aligned(cam, pa, want, f"B&W Gamma {pa:#010x}")
    print("SUCCESS (bw-leica): applied Leica Monochrom S-curve to isolated B&W slot (zero effect on color styles)!", flush=True)
    return 0


def run_high_iso_chroma(cam, mode: str, hi_chroma: Optional[str]) -> int:
    """Tune high-ISO global chroma retention (0x00030001/08 +0x3D6..+0x3D7 Still & +0x3DC..+0x3DD LV)."""
    if not hi_chroma:
        return 0
    eff_mode = "status" if hi_chroma == "status" else mode
    target_key = "stock" if (eff_mode == "restore" or hi_chroma == "stock") else hi_chroma

    t1_tables: Dict[str, bytearray] = {}
    for tbl_name, _tbl_va, tbl_pa in COLOR_TABLES:
        raw = bytearray(read_aligned(cam, tbl_pa, COLOR_TABLE_SIZE))
        masked = bytearray(raw)
        for sl in COLOR_SLOTS.values():
            masked[sl.mtx_off : sl.mtx_off + 18] = b"\x00" * 18
            masked[sl.hs_still_off : sl.hs_still_off + 24] = b"\x00" * 24
            masked[sl.hs_movie_off : sl.hs_movie_off + 24] = b"\x00" * 24
        masked[0x3EE:0x400] = b"\x00" * 18
        masked[0x2F1] = 0
        masked[0x3D6:0x3D8] = b"\x00" * 2
        masked[0x3DC:0x3DE] = b"\x00" * 2
        if hashlib.sha256(masked).hexdigest() != COLOR_TABLE_MASKED_SHA256[tbl_name]:
            raise SystemExit(f"ABORT: AV RAM {tbl_name} masked SHA-256 mismatch! Nothing written.")
        t1_tables[tbl_name] = raw

    cur_stl = bytes(t1_tables["0x00030001"][0x3D6:0x3D8])
    cur_lv = bytes(t1_tables["0x00030001"][0x3DC:0x3DE])
    cur_name = next((k for k, (ps, pl, _) in HIGH_ISO_CHROMA_PRESETS.items() if cur_stl == ps and cur_lv == pl), "custom")
    print(f"\nHigh-ISO Night Chroma Retention (0x00030001/08 +0x3D6/+0x3DC): current={cur_name} | still={cur_stl.hex()} lv={cur_lv.hex()}", flush=True)
    if eff_mode == "status":
        return 0
    ws, wl, wdesc = HIGH_ISO_CHROMA_PRESETS[target_key]
    if eff_mode == "dry-run":
        print(f"Dry run complete (high-iso-chroma): would apply '{target_key}' — {wdesc}. Nothing written.", flush=True)
        return 0

    for tbl_name, tbl_va, tbl_pa in COLOR_TABLES:
        raw = t1_tables[tbl_name]
        raw[0x3D6:0x3D8] = ws
        raw[0x3DC:0x3DE] = wl
        chunk = bytes(raw[0x3D4:0x3E0])  # 12B 4-byte aligned
        cam.writeMemory(tbl_pa + 0x3D4, chunk)
        if read_aligned(cam, tbl_pa + 0x3D4, 12) != chunk or read_aligned(cam, tbl_va + 0x3D4, 12) != chunk:
            raise SystemExit(f"ERROR: High-ISO chroma readback mismatch in {tbl_name}!")
    print(f"SUCCESS (high-iso-chroma): applied '{target_key}' — {wdesc}.", flush=True)
    return 0


def run_skin_protect(cam, mode: str, skin_protect: Optional[str]) -> int:
    """Toggle hardware skin-tone NR protection (nr_sk sk_on in 0x0003001b & 0x00030013, orthogonal to --nr-grain)."""
    if not skin_protect:
        return 0
    eff_mode = "status" if skin_protect == "status" else mode
    want_val = 0 if (eff_mode == "restore" or skin_protect == "stock") else 1

    b1b = bytearray(read_aligned(cam, NR_001B_PA, 256))
    b13 = bytearray(read_aligned(cam, NR_0013_PA, 256))
    m1b = bytearray(b1b); m1b[0xCE:0xE6] = b"\x00" * 24
    m13 = bytearray(b13); m13[0x06:0x0C] = b"\x00" * 6
    if hashlib.sha256(m1b).hexdigest() != NR_001B_MSHA or hashlib.sha256(m13).hexdigest() != NR_0013_MSHA:
        raise SystemExit("ABORT: AV RAM NR table (0x0003001b/13) masked SHA-256 mismatch! Nothing written.")

    cur_sk = (b1b[0xD3], b1b[0xDB], b1b[0xE3], b13[0x0B])
    cur_state = "on" if all(v == 1 for v in cur_sk) else ("stock" if all(v == 0 for v in cur_sk) else f"custom{cur_sk}")
    print(f"\nHardware Skin-Tone Protection (nr_sk sk_on in 0x0003001b/13): current={cur_state} | sk_on={list(cur_sk)}", flush=True)
    if eff_mode == "status":
        return 0
    if eff_mode == "dry-run":
        print(f"Dry run complete (skin-protect): would set sk_on={want_val} (preserving existing --nr-grain). Nothing written.", flush=True)
        return 0

    b1b[0xD3] = b1b[0xDB] = b1b[0xE3] = want_val
    b13[0x0B] = want_val
    for label, pa, buf, start, length in (
        ("0x0003001b", NR_001B_PA, b1b, 0xCC, 28),
        ("0x00030013", NR_0013_PA, b13, 0x04, 8),
    ):
        chunk = bytes(buf[start : start + length])
        kv = pa - 0x80000000 + 0xC0000000
        cam.writeMemory(pa + start, chunk)
        if read_aligned(cam, pa + start, length) != chunk or read_aligned(cam, kv + start, length) != chunk:
            raise SystemExit(f"ERROR: Skin-protect readback mismatch in {label}!")
    print(f"SUCCESS (skin-protect): set hardware nr_sk sk_on={want_val} (orthogonal to --nr-grain film).", flush=True)
    return 0


def verify_and_run(
    cam,
    mode: str,
    pgd_phys: int,
    selected_features: Set[str],
    color_action: Optional[str],
    color_slot: str,
    rename_fl: bool = False,
    date_stamp: Optional[str] = None,
    pp_arg: Optional[str] = None,
    aspect: Optional[str] = None,
    high_iso_nr: Optional[str] = None,
    bracket: Optional[str] = None,
    bracket_order: Optional[str] = None,
    jpeg_quality: Optional[str] = None,
    zebra: Optional[str] = None,
    awb: Optional[str] = None,
    awb_tint: Optional[str] = None,
    rec_limit: Optional[str] = None,
    video_bitrate: Optional[str] = None,
    nr_grain: Optional[str] = None,
    sharpness_pro: Optional[str] = None,
    lut3d: Optional[str] = None,
    iso_auto_min_ss: Optional[str] = None,
    p_line: Optional[str] = None,
    portrait_lut: Optional[str] = None,
    tone_curve: Optional[str] = None,
    bw_leica: Optional[str] = None,
    zoom_sharp: Optional[str] = None,
    high_iso_chroma: Optional[str] = None,
    skin_protect: Optional[str] = None,
    cnr_edge: Optional[str] = None,
    *,
    zoom_layout: Optional[ZoomLayout0080812110] = None,
) -> int:
    rc1 = run_feature_patches(cam, mode, pgd_phys, selected_features, zoom_layout=zoom_layout)
    rc2 = run_color_pipeline(cam, mode, color_action, color_slot)
    rc3 = run_uxc_rename(cam, mode, pgd_phys, rename_fl)
    rc4 = run_date_stamp(cam, mode, date_stamp)
    rc5 = run_picture_profile(cam, mode, pp_arg)
    rc6 = run_bk2_settings(cam, mode, aspect, high_iso_nr, bracket, bracket_order)
    rc7 = run_jpeg_quality(cam, mode, jpeg_quality)
    rc8 = run_zebra(cam, mode, zebra)
    rc9 = run_awb(cam, mode, awb, awb_tint)
    rc10 = run_rec_limit(cam, mode, rec_limit)
    rc11 = run_video_bitrate(cam, mode, video_bitrate)
    rc12 = run_nr_grain(cam, mode, nr_grain)
    rc13 = run_sharpness_pro(cam, mode, sharpness_pro)
    rc14 = run_lut3d(cam, mode, lut3d)
    rc15 = run_iso_auto_min_ss(cam, mode, iso_auto_min_ss)
    rc16 = run_p_line(cam, mode, p_line)
    rc17 = run_portrait_lut(cam, mode, portrait_lut)
    rc18 = run_tone_curve(cam, mode, tone_curve)
    rc19 = run_bw_leica(cam, mode, bw_leica)
    rc20 = run_zoom_sharp(cam, mode, zoom_sharp)
    rc21 = run_high_iso_chroma(cam, mode, high_iso_chroma)
    rc22 = run_skin_protect(cam, mode, skin_protect)
    rc23 = run_cnr_edge(cam, mode, cnr_edge)
    print_av_cam_summary(cam)
    return (
        rc1 or rc2 or rc3 or rc4 or rc5 or rc6 or rc7 or rc8 or rc9 or rc10
        or rc11 or rc12 or rc13 or rc14 or rc15 or rc16 or rc17 or rc18 or rc19 or rc20 or rc21 or rc22 or rc23
    )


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
        description="RAM-only RAW+JPEG feature & Creative Style color unlocker for Sony DSC-RX1 (firmware 1.00)."
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true", help="Apply selected RAM patch(es) / color preset (default).")
    action.add_argument("--restore", action="store_true", help="Restore selected RAM patch(es) / color slot(s) to stock.")
    action.add_argument("--dry-run", action="store_true", help="Verify all SHA-256 fingerprints without writing.")
    action.add_argument("--status", action="store_true", help="Read-only inspection of patch, color, & av-cam state.")

    parser.add_argument(
        "--feature",
        action="append",
        help=(
            "Comma-separated or repeatable RAW+JPEG feature(s): "
            "teleconverter (default), picture-effect, picture-effect-core, ciz, soft-skin, auto-framing, date-stamp, all, none."
        ),
    )
    parser.add_argument(
        "--color",
        help="Optional AV RAM Creative Style preset (smoke-test, fl-v1, fl2-v1, fl3-v1, bw-red25a, bw-orange21, bw-yellow8, bw-green11, fl-trio, restore, status) or slot=preset mapping.",
    )
    parser.add_argument(
        "--color-slot",
        default="autumn",
        choices=("sunset", "autumn", "light", "vivid", "neutral", "clear", "deep", "both", "all"),
        help="Target isolated Creative Style slot for --color (default: autumn; 'all' for status/restore).",
    )
    parser.add_argument(
        "--rename-fl",
        action="store_true",
        help="Rename Simplified Chinese Creative Style UI labels in live RAM (黄昏->FL, 红叶->FL2, 轻淡->FL3).",
    )
    parser.add_argument(
        "--date-stamp",
        choices=("ymd", "mdy", "dmy", "off", "status"),
        help="Enable/disable hidden Retro Date Stamp in volatile AV RAM (0x406E/0x406F).",
    )
    parser.add_argument(
        "--pp",
        help="Hidden Picture Profile 6-axis Color Depth + Hue/Sat in AV RAM (cine-depth, film-portrait, restore, status, or R,G,B,C,M,Y,Sat,Hue).",
    )
    parser.add_argument(
        "--aspect",
        choices=("1:1", "4:3", "3:2", "16:9", "status"),
        help="Set native hidden aspect ratio via live BK2 RAM (1:1=4000x4000, 4:3=5344x4000, 3:2, 16:9).",
    )
    parser.add_argument(
        "--high-iso-nr",
        choices=("off", "low", "normal", "high", "status"),
        help="Set true High ISO NR level including hidden OFF bypass via live BK2 + AV RAM.",
    )
    parser.add_argument(
        "--bracket",
        choices=("0.3ev3", "0.3ev5", "0.5ev3", "0.5ev5", "0.7ev3", "0.7ev5", "1.0ev3", "2.0ev3", "3.0ev3", "status"),
        help="Set hidden 5-shot AE bracketing or 0.5/1.0EV step via live BK2 RAM.",
    )
    parser.add_argument(
        "--bracket-order",
        choices=("0mp", "m0p", "status"),
        help="Set AE bracket order via live BK2 RAM (0mp = 0/-/+, m0p = -/0/+).",
    )
    parser.add_argument(
        "--jpeg-quality",
        choices=("boost", "restore", "status"),
        help="Boost main still JPEG SDF Q-table & RetryQ ladder to Q98-99 near-lossless in volatile AV RAM.",
    )
    parser.add_argument(
        "--zebra",
        choices=("70", "75", "80", "85", "90", "95", "100", "100+", "off", "status"),
        help="Enable/disable real-time Hardware Zebra Stripes (70..100+ IRE) via BK2 (0x010701B8/B9/0354) + AV RAM.",
    )
    parser.add_argument(
        "--awb",
        choices=("white", "balanced", "ambience", "warm", "pro", "pro-warm", "stock", "status"),
        help="Tune Auto White Balance pull-in, clamps, Face AWB & warm polygons in AV RAM (pro, pro-warm, white, balanced, ambience, warm, stock).",
    )
    parser.add_argument(
        "--awb-tint",
        choices=("m1", "m15", "m2", "m3", "m2-warm", "stock", "status"),
        help="Calibrate base G-M/warmth WB zero-point in 0x00030000 +0x330 (m1, m15=~M1.5, m2, m3, m2-warm, stock).",
    )
    parser.add_argument(
        "--rec-limit",
        choices=("off", "stock", "status"),
        help="Remove (13:01:00) or restore (00:29:50) the movie recording time limit via BK2 0x003c0373/74/75.",
    )
    parser.add_argument(
        "--video-bitrate",
        choices=("boost", "high", "restore", "status"),
        help="Boost H.264 AVCHD/MP4 video bitrate in volatile AV RAM (boost=36M PS/32M FX/20M MP4, high=42M PS/38M FX/26M MP4).",
    )
    parser.add_argument(
        "--nr-grain",
        choices=("film", "subtle", "stock", "status"),
        help="Separate Luma NR from Chroma NR in AV RAM (film=0%% Luma smearing + 100%% Chroma NR, subtle, stock).",
    )
    parser.add_argument(
        "--sharpness-pro",
        choices=("clean", "soft", "stock", "status"),
        help="Reduce digital white-halo overshoot & tune 11-point ISO coring in AV RAM (clean, soft, stock).",
    )
    parser.add_argument(
        "--lut3d",
        choices=("rolloff", "modern", "modern-v2", "stock", "status"),
        help="Apply hardware 5x9x9 YCbCr 3D-LUT in AV RAM (rolloff, modern, modern-v2=+35%% Y=0 deep-shadow chroma neutralization, stock).",
    )
    parser.add_argument(
        "--iso-auto-min-ss",
        choices=("1/60", "1/80", "1/100", "1/125", "1/160", "1/200", "1/250", "1/500", "stock", "status"),
        help="Set A-mode ISO Auto Minimum Shutter Speed in volatile AV RAM (stock=1/80, recommended 1/125 or 1/250).",
    )
    parser.add_argument(
        "--p-line",
        choices=("wide", "street", "stock", "status"),
        help="Set P-mode Still Capture Program Line in volatile AV RAM (wide=F/2.0+1/125s, street=F/2.0+1/250s, stock).",
    )
    parser.add_argument(
        "--portrait-lut",
        choices=("classic-neg", "gr-neg", "classic-chrome", "stock", "status"),
        help="Bind SCN -> Portrait mode to 2nd hardware 5x9x9 3D-LUT 0x00030006 (+0x2F1=0x02; for P/A/S/M Portrait CS use --color portrait=classic-neg).",
    )
    parser.add_argument(
        "--tone-curve",
        choices=("filmic", "stock", "status"),
        help="Install 4 selectable 10-bit filmic hardware S-curves on Contrast -2/-1/+1/+2 + calibrate FL3 Base Gamma in AV RAM.",
    )
    parser.add_argument(
        "--bw-leica",
        choices=("on", "stock", "status"),
        help="Apply Leica Monochrom S-curve onto RX1's isolated B&W Base Gamma (pair 4) in volatile AV RAM.",
    )
    parser.add_argument(
        "--zoom-sharp",
        choices=("neutral", "soft", "off", "stock", "status"),
        help="Reduce/remove extra SPICA & Digital Zoom sharpening (0x0003000f) during 2x-4x crop/CIZ without affecting 1.0x native.",
    )
    parser.add_argument(
        "--high-iso-chroma",
        choices=("vivid", "balanced", "stock", "status"),
        help="Retain vibrant night/high-ISO color saturation in 0x00030001/08 (+0x3D6/+0x3DC) instead of stock 12.5-18.75%% drop.",
    )
    parser.add_argument(
        "--skin-protect",
        choices=("on", "stock", "status"),
        help="Enable hardware skin-tone NR protection (nr_sk sk_on in 0x0003001b/13; orthogonal to --nr-grain film).",
    )
    parser.add_argument(
        "--cnr-edge",
        choices=("clean", "stock", "status"),
        help="Edge-preserving Chroma NR split (0x00030018/1a/4a: keeps flat _cn, lowers edge _eg to ~55%% at ISO 800-25600).",
    )
    parser.add_argument("--pmca-dir", help="Path to Sony-PMCA-RE repository (or set PMCA_DIR env var).")
    parser.add_argument("--driver", default="libusb", choices=("libusb", "auto", "native"), help="PMCA USB driver (default: libusb).")
    mapping = parser.add_mutually_exclusive_group()
    mapping.add_argument("--pgd", type=lambda x: int(x, 0), default=DEFAULT_PGD_PHYS, help="im.elf PGD physical address (default: 0x82be2000).")
    mapping.add_argument("--layout-0080812110", dest="layout_obj", type=Path, metavar="LIBOBJ",
                         help="Verify paired teleconverter,ciz against a private stock libObj.so from "
                              "DSC-RX1 1.00 product 0080812110. Requires an explicit action.")
    parser.add_argument("--offline", type=Path, help="Run --status or --dry-run offline against an 88 MB RAM dump.")
    parser.add_argument("--apc-base", choices=tuple(APC_LEVELS),
                        help="Experimental RAM-only directional gain. base V/H at neutral: off 0, organic 1, natural 2, stock 7.")
    args = parser.parse_args()
    if args.apc_base:
        if not any((args.apply, args.restore, args.status, args.dry_run)):
            parser.error("--apc-base requires an explicit action")
        allowed = {"apply","restore","status","dry_run","apc_base","driver","pmca_dir","offline"}
        if any(v != parser.get_default(k) for k,v in vars(args).items() if k not in allowed):
            parser.error("Run --apc-base alone; other features are automatically disabled")

    if args.restore:
        mode = "restore"
    elif args.dry_run:
        mode = "dry-run"
    elif args.status:
        mode = "status"
    else:
        mode = "apply"

    raw_features = args.feature if args.feature is not None else ["teleconverter"]
    selected_features = parse_features(raw_features)
    zoom_layout = None
    if args.layout_obj is not None:
        allowed = {"apply", "restore", "status", "dry_run", "layout_obj", "driver", "pmca_dir", "offline", "feature"}
        if not any((args.apply, args.restore, args.status, args.dry_run)):
            parser.error("--layout-0080812110 requires an explicit action")
        if selected_features != ZOOM_FEATURES or any(
            v != parser.get_default(k) for k, v in vars(args).items() if k not in allowed
        ):
            parser.error("--layout-0080812110 requires --feature teleconverter,ciz alone")
        if not args.layout_obj.is_file() or args.layout_obj.stat().st_size != 16468000:
            parser.error("expected the original 0080812110 libObj.so")
        zoom_layout = ZoomLayout0080812110(args.layout_obj.read_bytes())
        args.pgd = PGD_0080812110

    # If user explicitly runs `--restore --color-slot ...` without `--color`, don't touch color unless `--color` is given
    color_action = args.color
    has_any = any((
        selected_features, color_action, args.rename_fl, args.date_stamp, args.pp,
        args.aspect, args.high_iso_nr, args.bracket, args.bracket_order, args.jpeg_quality, args.zebra,
        args.awb, args.awb_tint, args.rec_limit, args.video_bitrate, args.nr_grain, args.sharpness_pro, args.lut3d,
        args.iso_auto_min_ss, args.p_line, args.portrait_lut, args.tone_curve, args.bw_leica, args.zoom_sharp,
        args.high_iso_chroma, args.skin_protect, args.cnr_edge,
    ))
    if not has_any and not args.apc_base:
        raise SystemExit("ERROR: nothing selected.")

    if args.offline:
        if mode not in ("status", "dry-run"):
            raise SystemExit("ERROR: --offline only supports --status and --dry-run.")
        if args.apc_base:
            return run_apc_base(OfflineCam(args.offline), mode, args.apc_base)
        return verify_and_run(
            OfflineCam(args.offline), mode, args.pgd, selected_features, color_action, args.color_slot,
            args.rename_fl, args.date_stamp, args.pp, args.aspect, args.high_iso_nr,
            args.bracket, args.bracket_order, args.jpeg_quality, args.zebra,
            args.awb, args.awb_tint, args.rec_limit, args.video_bitrate, args.nr_grain, args.sharpness_pro, args.lut3d,
            args.iso_auto_min_ss, args.p_line, args.portrait_lut, args.tone_curve, args.bw_leica, args.zoom_sharp,
            args.high_iso_chroma, args.skin_protect, args.cnr_edge,
            zoom_layout=zoom_layout,
        )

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

        if zoom_layout is not None:
            if not isinstance(device, SonyMscExtCmdDevice):
                raise SystemExit("ABORT: start in mass storage mode to verify the camera identity.")
            check_rx1_0080812110(device)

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
            if args.apc_base:
                return run_apc_base(SonySenserCamera(device), mode, args.apc_base)
            rc = verify_and_run(
                SonySenserCamera(device), mode, args.pgd, selected_features, color_action, args.color_slot,
                args.rename_fl, args.date_stamp, args.pp, args.aspect, args.high_iso_nr,
                args.bracket, args.bracket_order, args.jpeg_quality, args.zebra,
                args.awb, args.awb_tint, args.rec_limit, args.video_bitrate, args.nr_grain, args.sharpness_pro, args.lut3d,
                args.iso_auto_min_ss, args.p_line, args.portrait_lut, args.tone_curve, args.bw_leica, args.zoom_sharp,
                args.high_iso_chroma, args.skin_protect, args.cnr_edge,
                zoom_layout=zoom_layout,
            )
        finally:
            auth.stop()
        print("Camera exited service mode. You may now unplug USB (keep power ON) and shoot.", flush=True)
        return rc


if __name__ == "__main__":
    raise SystemExit(main())
