#!/usr/bin/env python3
"""Verify DSC-RX1 RAW+JPEG Smart Teleconverter framing on fixed-camera captures.

Compares a control shot (Smart Teleconverter OFF, 35mm) against target shots (1.4x / 2x)
to confirm:
  1. The ARW raw mosaic preserves full-frame sensor dimensions (6018x4024 visible Bayer)
     and matches the control ARW field of view (~1.00x, NOT cropped).
  2. The companion JPEG is centered cropped at ~1.4x (~3936x2624 or scaled) / ~2.0x (~2640x1760).

Usage:
  python3 verify_framing.py --control DSC00001 --targets DSC00002 DSC00003 --dir /Volumes/Untitled/DCIM/101MSDCF
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Tuple

import numpy as np
from PIL import Image
import rawpy


def load_arw_gray(path: Path, max_w: int = 1200) -> Tuple[np.ndarray, Tuple[int, int], Tuple[int, int]]:
    with rawpy.imread(str(path)) as raw:
        raw_shape = (raw.sizes.raw_width, raw.sizes.raw_height)
        vis_shape = (raw.sizes.width, raw.sizes.height)
        rgb = raw.postprocess(use_camera_wb=True, half_size=True, no_auto_bright=True)
    im = Image.fromarray(rgb).convert("L")
    w, h = im.size
    scale = max_w / float(w)
    im = im.resize((max_w, int(round(h * scale))), Image.Resampling.BILINEAR)
    arr = np.asarray(im, dtype=np.float32)
    arr = (arr - arr.mean()) / (arr.std() + 1e-6)
    return arr, raw_shape, vis_shape


def load_jpg_gray(path: Path, max_w: int = 1200) -> Tuple[np.ndarray, Tuple[int, int]]:
    im = Image.open(path)
    orig_size = im.size
    im = im.convert("L")
    w, h = im.size
    scale = max_w / float(w)
    im = im.resize((max_w, int(round(h * scale))), Image.Resampling.BILINEAR)
    arr = np.asarray(im, dtype=np.float32)
    arr = (arr - arr.mean()) / (arr.std() + 1e-6)
    return arr, orig_size


def estimate_center_crop_ratio(full_img: np.ndarray, test_img: np.ndarray, candidates=None) -> Tuple[float, float]:
    """Compare test_img against center crops of full_img across zoom ratios."""
    if candidates is None:
        candidates = np.linspace(1.0, 2.2, 61)
    fh, fw = full_img.shape
    th, tw = test_img.shape
    best_r, best_corr = 1.0, -1.0
    t_im = Image.fromarray(((test_img - test_img.min()) / (test_img.ptp() + 1e-6) * 255).astype(np.uint8))
    t_small = np.asarray(t_im.resize((300, 200), Image.Resampling.BILINEAR), dtype=np.float32)
    t_small = (t_small - t_small.mean()) / (t_small.std() + 1e-6)

    for r in candidates:
        cw = int(round(fw / r))
        ch = int(round(fh / r))
        x0 = (fw - cw) // 2
        y0 = (fh - ch) // 2
        crop = full_img[y0:y0 + ch, x0:x0 + cw]
        c_im = Image.fromarray(((crop - crop.min()) / (crop.ptp() + 1e-6) * 255).astype(np.uint8))
        c_small = np.asarray(c_im.resize((300, 200), Image.Resampling.BILINEAR), dtype=np.float32)
        c_small = (c_small - c_small.mean()) / (c_small.std() + 1e-6)
        corr = float(np.mean(c_small * t_small))
        if corr > best_corr:
            best_corr = corr
            best_r = float(r)
    return best_r, best_corr


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify RX1 RAW+JPEG Smart Teleconverter framing.")
    ap.add_argument("--dir", type=Path, required=True, help="Directory containing ARW and JPG pairs.")
    ap.add_argument("--control", required=True, help="Control stem (e.g., DSC05739, Smart Teleconverter OFF).")
    ap.add_argument("--targets", nargs="+", required=True, help="Target stems (e.g., DSC05740 DSC05741).")
    args = ap.parse_args()

    ctrl_arw = args.dir / f"{args.control}.ARW"
    ctrl_jpg = args.dir / f"{args.control}.JPG"
    ctrl_raw_g, ctrl_raw_sz, ctrl_vis_sz = load_arw_gray(ctrl_arw)
    ctrl_jpg_g, ctrl_jpg_sz = load_jpg_gray(ctrl_jpg)
    print(f"CONTROL {args.control}:")
    print(f"  ARW: raw={ctrl_raw_sz[0]}x{ctrl_raw_sz[1]}, visible={ctrl_vis_sz[0]}x{ctrl_vis_sz[1]}")
    print(f"  JPG: {ctrl_jpg_sz[0]}x{ctrl_jpg_sz[1]}")

    for stem in args.targets:
        arw_p = args.dir / f"{stem}.ARW"
        jpg_p = args.dir / f"{stem}.JPG"
        raw_g, raw_sz, vis_sz = load_arw_gray(arw_p)
        jpg_g, jpg_sz = load_jpg_gray(jpg_p)
        arw_ratio, arw_corr = estimate_center_crop_ratio(ctrl_raw_g, raw_g)
        jpg_ratio, jpg_corr = estimate_center_crop_ratio(ctrl_jpg_g, jpg_g)
        arw_ok = (vis_sz == ctrl_vis_sz) and (abs(arw_ratio - 1.0) <= 0.06)
        print(f"\nTARGET {stem}:")
        print(f"  ARW: raw={raw_sz[0]}x{raw_sz[1]}, visible={vis_sz[0]}x{vis_sz[1]}, estimated_crop={arw_ratio:.2f}x (corr={arw_corr:.3f}) -> {'FULL-FRAME OK' if arw_ok else 'CHECK!'}")
        print(f"  JPG: {jpg_sz[0]}x{jpg_sz[1]}, estimated_crop={jpg_ratio:.2f}x (corr={jpg_corr:.3f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
