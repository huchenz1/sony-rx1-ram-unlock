# sony-rx1-ram-unlock

**RAM-only `RAW+JPEG` feature unlocks, Sony α7 V-fitted `FL / FL2 / FL3` film color science, and live UI menu renaming for the original Sony DSC-RX1 (firmware `1.00`).**

[中文说明 (README_zh.md)](README_zh.md) · [Technical Architecture (docs/TECHNICAL.md)](docs/TECHNICAL.md)

---

## Hardware-Verified Capabilities (100% Volatile RAM, Zero Flash Writes)

Because Sony never released a public firmware update package for the original DSC-RX1 (no official recovery path exists for NAND flash modifications), **`sony-rx1-ram-unlock`** operates strictly in volatile RAM via `Sony-PMCA-RE` `senser` `MemoryDump`:

- **Zero flash writes** — NAND flash (`nflasha*`) is never modified.
- **Zero executable code patched** — modifies only pure-data tables, AV RAM color matrices/Hue-Sat tables, and optional UTF-8 UI strings.
- **100% reversible** — pull the battery for ~10 seconds (or run `--restore`) to return to 100% stock firmware.
- **Self-verifying without Sony binaries** — dynamically resolves every virtual address via `im.elf`'s live ARM L1/L2 page table and verifies exact masked SHA-256 fingerprints on every touched 4 KiB page and 1536-byte AV RAM color table before writing a single byte.

### 1. `RAW+JPEG` Pure-Data Unlocks (`--feature`, 35 words total)
- **`teleconverter`** (12 words): **Smart Teleconverter (`1.4×` / `2×`)** in `RAW+JPEG` with live-view zoom and untouched full-frame 24MP ARW.
- **`ciz`** (+6 words): **Clear Image Zoom (`1.0×–2.0×`, 35–70mm stepless)** & **Digital Zoom (`4×`)** in `RAW+JPEG`, including the custom **`Zoom`** button shortcut (`feat 0x402`).
- **`picture-effect`** (14 words): All **11 single-frame Picture Effects** in `RAW+JPEG` (Toy Camera, Pop Color, Posterization, Retro Photo, Soft High-key, Partial Color, High Contrast Mono, Soft Focus, Miniature, Watercolor, Illustration). Multi-frame **HDR Painting (`0x383`)** and **Rich-tone Mono (`0x384`)** remain safely locked; pure `RAW` (`0x643`) remains untouched. *(Use `picture-effect-core` for the 9 DMM-`0x01` single-frame effects only.)*
- **`soft-skin`** (3 words): **Soft Skin Effect** in `RAW+JPEG`.

### 2. Hardware ISP Film Color Science (`--color`, Live AV RAM `0x00030001` / `0x00030008`)
Replaces up to 3 completely isolated Creative Style slots (**Sunset / Autumn Leaves / Light**) without touching Standard, Vivid, Portrait, Neutral, Landscape, or B&W. Live View and JPEG capture update immediately on unplugging USB (zero cache on 3×3 matrix!):

- **`--color fl-trio`** — Quantitatively fitted to real Sony **α7 V** `ST / FL / FL2 / FL3` 64×64×64 LUTs from [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) (MAE `0.08/255` vs Sony Imaging Edge Edit 4.0) by jointly optimizing RX1's **3×3 Q10 color matrix** (strict row sum `= 1024`, zero gray cast) and **8-parameter 4-quadrant `ZcTaskRGB2YCC` shear + gain table** to minimize CIEDE2000:

| Creative Look | Isolated RX1 Slot | Stock ST ΔE2000 (CC24 / 1200-Gamut) | Fitted v2 ΔE2000 (CC24 / 1200-Gamut) | Recommended In-Slot Tweaks |
|---|---|---:|---:|---|
| **`FL` (`fl-v2`)** | Sunset (`黄昏`) | `5.89` / `9.33` | **`2.90` / `4.16`** | Contrast `+1..+2`, Sharpness `-1`, DRO `Lv2..Lv3` |
| **`FL2` (`fl2-v2`)** | Autumn Leaves (`红叶`) | `5.25` / `8.73` | **`2.84` / `3.27`** | Contrast `-1..0`, Sharpness `-1`, DRO `Lv3..Lv4` |
| **`FL3` (`fl3-v2`)** | Light (`轻淡`) | `6.54` / `8.87` | **`2.92` / `2.93`** | Contrast `-1..-2`, Sharpness `-1`, DRO `Lv4..Lv5` |

- Also includes **`smoke-test`** (0.1s RGB swap ISP verifier) and **`bw-red25a`** (Tri-X / Red 25A optical-filter monochrome: 75% R + 22% G + 3% B).

### 3. Live In-Camera Menu Renaming (`--rename-fl`)
On Simplified Chinese UI (`string_simplifiedchinese.uxc`), dynamically resolves pages `+0x2000` & `+0x3000` via `im.elf` PGD, verifies both 4 KiB masked SHA-256 hashes, and renames **`黄昏` → `FL`**, **`红叶` → `FL2`**, **`轻淡` → `FL3`** live on the camera LCD!

> **Disclaimer:** Strictly for **Sony DSC-RX1 firmware `1.00`**. The script aborts with zero writes if any ELF header, 4 KiB page SHA-256, or 1536B color table SHA-256 mismatches. Use at your own risk.

---

## Prerequisites

1. **Camera**: Sony DSC-RX1 on firmware **`1.00`**, **USB Connection = Mass Storage**, **Quality = `RAW & JPEG`**.
2. **Host PC** (macOS / Linux / Windows): Python 3.9+, `libusb`, `pyusb`.
3. **[Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE)**:
   ```bash
   git clone https://github.com/ma1co/Sony-PMCA-RE
   pip install -r requirements.txt
   ```

---

## Quick Start

```bash
# 1. All RAW+JPEG unlocks (Smart Teleconverter + CIZ/DZoom + Single-frame Picture Effects + Soft Skin)
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature all

# 2. All unlocks + α7 V-fitted FL / FL2 / FL3 trio + live Simplified Chinese menu rename (one USB session!)
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature all --color fl-trio --rename-fl

# 3. Custom color slot mapping (e.g. FL2 in Autumn Leaves + Red 25A B&W in Light)
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature none --color autumn=fl2-v2,light=bw-red25a

# 4. Read-only status inspection
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --status --feature all --color status --color-slot all --rename-fl

# 5. Restore everything to 100% stock (or simply remove battery for ~10s)
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --restore --feature all --color restore --color-slot all --rename-fl
```

> **macOS note**: `sudo` is required for `libusb`. Between consecutive runs, **unplug and replug the USB cable once while keeping the camera powered ON** so macOS releases the previous session cleanly.

---

## Framing Verification Tool

Verify that a single exposure produces an untouched **full-frame 35mm ARW** (`6018×4024` visible Bayer) alongside a **cropped JPEG**:

```bash
pip install rawpy Pillow numpy
python3 verify_framing.py --dir /path/to/DCIM/101MSDCF --control DSC00001 --targets DSC00002 DSC00003
```

---

## Credits & References

- [ma1co/Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE) — Sony USB service-mode (`senser`) protocol.
- [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) — Bit-exact Sony α7 V Creative Look (`ST`, `FL`, `FL2`, `FL3`) LUTs and `ZcTaskRGB2YCC` documentation used for quantitative CIEDE2000 fitting.

## License

[MIT](LICENSE)
