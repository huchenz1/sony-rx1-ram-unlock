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

### 1. `RAW+JPEG` Pure-Data Unlocks (`--feature`, up to 41 words total)
- **`teleconverter`** (12 words, **hardware-verified**): **Smart Teleconverter (`1.4×` / `2×`)** in `RAW+JPEG` with live-view zoom and untouched full-frame 24MP ARW.
- **`ciz`** (+6 words, **hardware-verified**): **Clear Image Zoom (`1.0×–2.0×`, 35–70mm stepless)** & **Digital Zoom (`4×`)** in `RAW+JPEG`, including the custom **`Zoom`** button shortcut (`feat 0x402`).
- **`picture-effect`** (14 words, **hardware-verified**): All **11 single-frame Picture Effects** in `RAW+JPEG` (Toy Camera, Pop Color, Posterization, Retro Photo, Soft High-key, Partial Color, High Contrast Mono, Soft Focus, Miniature, Watercolor, Illustration). Multi-frame **HDR Painting (`0x383`)** and **Rich-tone Mono (`0x384`)** remain safely locked; pure `RAW` (`0x643`) remains untouched. *(Use `picture-effect-core` for the 9 DMM-`0x01` single-frame effects only.)*
- **`soft-skin`** (3 words, **hardware-verified**): **Soft Skin Effect** in `RAW+JPEG`.
- **`auto-framing`** (+3 words, **hardware-verified**): **Auto Portrait Framing** in `RAW+JPEG`.
- **`date-stamp`** (+3 words, **hardware-verified**): Unlocks **Date Stamp** conflict gates in `RAW+JPEG` (pair with `--date-stamp ymd|mdy|dmy`).

### 2. Hardware ISP Film Color Science (`--color`, Live AV RAM `0x00030001` / `0x00030008`)
Replaces up to 3 completely isolated Creative Style slots (**Sunset / Autumn Leaves / Light**) without touching Standard, Vivid, Portrait, Neutral, Landscape, or B&W. Live View and JPEG capture update immediately on unplugging USB (zero cache on 3×3 matrix!):

- **`--color fl-trio`** — Quantitatively fitted to real Sony **α7 V** `ST / FL / FL2 / FL3` 64×64×64 LUTs from [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) (MAE `0.08/255` vs Sony Imaging Edge Edit 4.0) by jointly optimizing RX1's **3×3 Q10 color matrix** (strict row sum `= 1024`, zero gray cast) and **8-parameter 4-quadrant `ZcTaskRGB2YCC` shear + gain table** to minimize CIEDE2000:

| Creative Look | Isolated RX1 Slot | Stock ST ΔE2000 (CC24 / 1200-Gamut) | Fitted v2 ΔE2000 (CC24 / 1200-Gamut) | Recommended In-Slot Tweaks |
|---|---|---:|---:|---|
| **`FL` (`fl-v2`)** | Sunset (`黄昏`) | `5.89` / `9.33` | **`2.90` / `4.16`** | Contrast `+1..+2`, Sharpness `-1`, DRO `Lv2..Lv3` |
| **`FL2` (`fl2-v2`)** | Autumn Leaves (`红叶`) | `5.25` / `8.73` | **`2.84` / `3.27`** | Contrast `-1..0`, Sharpness `-1`, DRO `Lv3..Lv4` |
| **`FL3` (`fl3-v2`)** | Light (`轻淡`) | `6.54` / `8.87` | **`2.92` / `2.93`** | Contrast `-1..-2`, Sharpness `-1`, DRO `Lv4..Lv5` |

- Also includes **`smoke-test`** (0.1s RGB swap ISP verifier) and a full **Kodak Wratten Optical-Filter B&W Suite** using Sony's native zero-chroma Hue/Sat blocks:
  - **`bw-red25a`** *(hardware-verified)* — Red #25A (75.0% R / 21.9% G / 3.1% B, dramatic dark skies)
  - **`bw-orange21`** *(offline-verified)* — Orange #21 (57.5% R / 42.5% G / 0.0% B, classic street/portrait contrast)
  - **`bw-yellow8`** *(offline-verified)* — Yellow #8 K2 (34.9% R / 62.9% G / 2.2% B, natural everyday B&W)
  - **`bw-green11`** *(offline-verified)* — Green #11 X1 (17.7% R / 75.4% G / 6.9% B, foliage separation & glowing skin)

### 3. Live In-Camera Menu Renaming (`--rename-fl`, hardware-verified)
On Simplified Chinese UI (`string_simplifiedchinese.uxc`), dynamically resolves pages `+0x2000` & `+0x3000` via `im.elf` PGD, verifies both 4 KiB masked SHA-256 hashes, and renames **`黄昏` → `FL`**, **`红叶` → `FL2`**, **`轻淡` → `FL3`** live on the camera LCD!

### 4. Hidden Native Camera & ISP Features (Live-Tested on DSC-RX1 v1.00)

| Flag | Status | What It Unlocks | RAM Mechanism & Notes |
|---|---|---|---|
| **`--aspect 1:1 \| 4:3 \| 3:2 \| 16:9`** | **Hardware-verified** | Native **`1:1` square (`4000×4000`, 16MP)** & **`4:3` (`5344×4000`, 21.4MP)** JPEGs alongside full 24MP ARW | Dynamic live `BK2` RAM (`0x01070012`); toggle mode dial once (`P↔A`) after unplugging USB to refresh LCD. Return to `3:2` anytime in camera menu or via `--aspect 3:2`. |
| **`--high-iso-nr off \| low \| normal \| high`** | **Hardware-verified** | True **`High ISO NR = OFF`** JPEG ISP bypass (ARW RAW is never affected by High ISO NR) | Dynamic live `BK2` RAM (`0x01070107`) + volatile AV RAM `0x4019` sync (`0x83A029E8`). |
| **`--bracket 0.3ev5 \| 0.5ev5 \| 0.7ev5 \| 1.0ev3 \| ...`** & **`--bracket-order m0p \| 0mp`** | **Hardware-verified** | Hidden **5-shot AE bracketing** (`0.3/0.5/0.7 EV × 5`), **`1.0 EV × 3`**, and **`-/0/+`** order | Dynamic live `BK2` RAM (`0x01070141`, `0x010700FE`); note `libbackup` may save `0x0107xxxx` user settings across normal power-off (reversible in camera menu or via `--restore`). |
| **`--jpeg-quality boost \| restore`** | **Hardware-verified** | **Q98–99 Near-Lossless JPEG** (halves RX1's 188B SDF `QTBL_Y`/`QTBL_C` + refines `RetryQ` ladder) | 100% volatile AV RAM (`PA 0x83B2A454`, 188B, anchored on 3 trailing C++ vtables); persists across shooting until battery pull. |
| **`--date-stamp ymd \| mdy \| dmy \| off`** | **Hardware-verified** | Hidden **Retro Date Stamp** (`YYYY/MM/DD`, `MM/DD/YYYY`, `DD/MM/YYYY`) | Dual-synced `BK2` (`0x010701BC` / `0x01070040`) + AV RAM `0x406E`/`0x406F` (`PA 0x83A02A14`). No in-camera menu switch exists — disable via `--date-stamp off`. |
| **`--pp cine-depth \| film-portrait \| R,G,B,C,M,Y,Sat,Hue`** | *Offline-verified* | Hidden **Sony Picture Profile 6-axis Color Depth** + Hue/Sat (`-7..+7`) | 100% volatile AV RAM (`PA 0x83A026F0`, 8B, anchored on `av-cam.bin` C++ vtable quad) feeding BIONZ's live 3D-LUT engine. |
| **`--zebra 95 \| 100 \| 100+ \| off`** | *Experimental / WIP* | Real-time **Hardware Zebra Stripes** (`PanelZebra` + `EvfZebra`) | Writes cleanly to `PA 0x83B2C4F8` (64B), **not yet visible on LCD after USB exit** — `libObj.so`'s `ZebraStateMgr` / `OtherFunctionOn` likely resets the display overlay on USB exit. |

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

# 3. Custom color slot mapping (e.g. FL2 in Autumn Leaves + Wratten Orange #21 B&W in Light)
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature none --color autumn=fl2-v2,light=bw-orange21

# 4. Street photography combo: 1:1 square + High ISO NR OFF + Q98 JPEG boost + experimental Zebra 100% + Retro Date Stamp
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature none \
  --aspect 1:1 --high-iso-nr off --jpeg-quality boost --zebra 100 --date-stamp ymd

# 5. Read-only status inspection (all subsystems)
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --status --feature all \
  --color status --color-slot all --rename-fl --aspect status --high-iso-nr status \
  --bracket status --bracket-order status --jpeg-quality status --pp status --zebra status --date-stamp status

# 6. Restore everything to 100% stock (or remove battery for ~10s for volatile RAM; reset aspect/NR/bracket in menu if needed)
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --restore --feature all \
  --color restore --color-slot all --rename-fl --aspect 1:1 --high-iso-nr off \
  --bracket 0.7ev5 --bracket-order m0p --jpeg-quality restore --pp restore --zebra off --date-stamp off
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
