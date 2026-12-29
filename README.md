# sony-rx1-ram-unlock

**RAM-only & battery-pull-persistent `RAW+JPEG` feature unlocks, Sony α7 V-fitted `FL / FL2 / FL3` hardware film color science, and live UI menu renaming for the original Sony DSC-RX1 (firmware `1.00`).**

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
- Plus 4 additional isolated Creative Style slots (`--color extra-4` or `--color modern-7` for all 7 slots at once; also Route A persistable via `rx1_persist.py --extra-4`): **`Vivid` → `VV2`** (`vv2-v2`), **`Neutral` → `IN`** (`in-v2`), **`Clear` → `SH`** (`sh-v2`) — quantitatively fitted (`v2`) to real Sony **α7 V** `.cube` LUTs from [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) — plus **`Deep` → `GR+`** (`gr-pos-v2`, quantitatively fitted to `GR-II-Positive.xmp` 32³ LUT from [tokim25/gr2-positive-lightroom](https://github.com/tokim25/gr2-positive-lightroom)), with matching Simplified Chinese menu labels in `--rename-fl`!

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
| **`--zebra 70..100+ \| off`** | **Hardware-verified** | Real-time **Hardware Zebra Stripes** (CXD4132 `0xF5045120` bit 20) | Syncs `BK2 0x010701B8` (`ZEBRA`), `0x010701B9` (`ZEBRA_LEVEL`, `0..7` = `70..100+`), `0x01070354` (`ZEBRA_OUT_DISP`) + AV RAM `OtherFunctionOn[5]` / `PanelZebra` / `VPH_ZEBRA`. Real-time diagonal zebra stripes verified live on RX1 LCD (`100+` IRE) and cleanly toggleable via `--zebra off`. |
| **`--awb pro \| pro-warm \| white \| balanced \| ambience \| warm \| stock`** & **`--awb-tint m1 \| m15 \| m2 \| m3 \| m2-warm \| stock`** | **Hardware-verified** | **Modern Sony AWB + Base Green-Cast Calibration** (`pro` = **natural ambience**: `+3A` warm indoor via `B_lo=0x4b/B_min=0x40`, `0A` daylight + **Blue-Sky Guard `B_hi=0x60/B_max=0x66`** preventing purple skies, halved Face AWB, stock `R_max=0x50` tungsten guard; `pro-warm` = richer `+4.3A` ambience via `B_lo=0x4e/B_min=0x44`; pair with `--awb-tint m15` (`~M1.5`) for clean zero-green, zero-pink tint) | Volatile AV RAM (`0x00030001`/`0x00030008` `+0x3ee..+0x3ff` & `0x00030000` `+0x1b4/+0x1bc`, `+0x1ed/+0x1f9`, `+0x330..+0x337`, zero touch on per-unit `0x00030002`); affects Live View, JPEG, and ARW `AsShotNeutral`. Also Route A persistable via `rx1_persist.py`! |
| **`--nr-grain film \| subtle \| stock`** | **Hardware-verified** | **Luma / Chroma NR Split (Organic Film Grain)** (`film` = 0% Luma smearing + 100% hardware Chroma NR — clean monochrome grain, zero color blotches) | Volatile AV RAM (`0x0003001b`, `0x00030010 + 0x0C`, `0x00030013`); JPEG-only (never affects ARW). Route A persistable via `rx1_persist.py`! |
| **`--sharpness-pro clean \| soft \| stock`** | **Hardware-verified** | **Anti-Halo Aperture Overshoot & ISO Coring** (`clean` = ~42% lower white-halo overshoot + cleaner high-ISO coring; `soft` = ~58% lower) | Volatile AV RAM (`0x0003000e` overshoot clip curves + `0x00030111` 11-point ISO coring); JPEG-only. Route A persistable via `rx1_persist.py`! |
| **`--zoom-sharp neutral \| soft \| off \| stock`** | **Hardware-verified** | **Digital Zoom / CIZ / SPICA Sharpening Control** (`neutral` = 1.00× zero extra sharpening; `soft` = 0.69×–0.56× organic zoom; `off` = 0.25×–0.00×; 35mm 1.0× untouched) | Volatile AV RAM (`0x0003000f` `PA 0x83A0C5A4` SPICA & Normal `apgain_DigitalZOOM` multipliers); JPEG-only. Route A persistable via `rx1_persist.py`! |
| **`--high-iso-chroma vivid \| balanced \| stock`** | **Hardware-verified** | **High-ISO Night Color Retention** (`vivid` = 100%/93.75% saturation at high ISO instead of stock 12.5%–18.75% gray drop) | Volatile AV RAM (`0x00030001`/`0x00030008` `+0x3D6..+0x3D7` & `+0x3DC..+0x3DD`); Route A persistable via `rx1_persist.py`! |
| **`--skin-protect on \| stock`** | **Hardware-verified** | **Hardware Skin-Tone NR Protection** (`nr_sk` `sk_on=1`, smooths skin while keeping organic background film grain) | Volatile AV RAM (`0x0003001b` `+0xD3/+0xDB/+0xE3` & `0x00030013 +0x0B`, orthogonal to `--nr-grain film`); Route A persistable via `rx1_persist.py`! |
| **`--cnr-edge clean \| stock`** | **Hardware-verified** | **Edge-Preserving Chroma NR Split** (keeps flat-area `_cn` to kill color blotches while lowering edge `_eg` to ~55% at ISO 800–25600 so reds/skin/neon edges don't bleed) | Volatile AV RAM (`0x00030018/1a/4a` `NR_CNR` `_eg` tables, `attr=0x08`); Route A persistable via `rx1_persist.py`! |
| **`--lut3d rolloff \| modern \| modern-v2 \| stock`** | **Hardware-verified** | **Hardware `5×9×9` YCbCr 3D-LUT** (`rolloff` = S-Cinetone highlight roll-off; `modern` = roll-off + A7 IV rosy skin + filmic sky/foliage; `modern-v2` = `modern` + 35% `Y=0` deep-shadow chroma neutralization for pure blacks) | Volatile AV RAM (`0x00030004` `PA 0x83A0799C`, 1280B + instant dirty-flag trigger `PA 0x83AE6A98 = 1`); JPEG & Live View. Route A persistable via `rx1_persist.py`! |
| **`--tone-curve filmic`** | *Live-applied (visual tuning pending)* | **4 selectable 10-bit filmic hardware tone curves** on in-camera Contrast -2/-1/+1/+2 (Portra / Classic Neg / Leica / S-Cinetone) + FL3 Base Gamma calibration | Volatile AV RAM (`ToneTbl_Contrast` `PA 0x8395DF96..0x83961795`, FL3 gamma pair 7); Contrast 0 stays stock. Battery pull restores stock. |
| **`--portrait-lut classic-neg \| gr-neg \| classic-chrome \| stock`** | **Verified (`SCN → Portrait`)** | **2nd hardware `5×9×9` 3D-LUT** bound to **`SCN → Portrait`** (Fuji Classic Negative / GR Negative / Classic Chrome); for **P/A/S/M Creative Style `Portrait`**, use `--color portrait=classic-neg` (CC24 chroma-ΔE2000 `6.36 → 2.56`) | `0x00030006` (`PA 0x83A0839C`) + selector `+0x2F1 = 0x02` (`av-cam.bin:0xc35f4f22` reads `+0x2F1` on `SCN → Portrait` / iAuto Face); Route A persistable via `rx1_persist.py`. |
| **`--bw-leica on`** | *Live-applied (visual tuning pending)* | **Leica Monochrom-style S-curve** on the isolated B&W Base Gamma | Volatile AV RAM (B&W gamma pair 4); zero effect on color styles. |
| **`--iso-auto-min-ss 1/60..1/500 \| stock`** | *Offline-verified* | **A-Mode `ISO Auto Min. SS`** (RX1R II / A7 III / A7C II style: set `1/125s`, `1/250s`, etc. instead of stock `1/80s`) | 100% volatile AV RAM (`Psenzu` `table1[1]` `PA 0x8397E9EA`, 8B pure data); smoothly slows down after hitting Auto-ISO Max. |
| **`--p-line wide \| street \| stock`** | *Offline-verified* | **Modern Wide-Aperture P-Mode Program Line** (`wide` = `F/2.0 + 1/125s`; `street` = `F/2.0 + 1/250s` instead of stock stopping down to `F/4.0` before raising ISO) | 100% volatile AV RAM (`Psenzu` `table1[0]` `PA 0x8397E920`, 202B pure data); respects leaf-shutter speed caps (`F/2 ≤ 1/2000s`, `F/4 ≤ 1/3200s`, `F/5.6+ ≤ 1/4000s`). |
| **`--rec-limit off \| stock`** | **Hardware-verified** | **Remove 29m50s Movie Recording Limit** (`00:29:50` → `13:01:00`) | Live `BK2` RAM (`0x003c0373/74/75`, `attr=0x00`, exact OpenMemories-Tweak keys). Also Route A persistable via `rx1_persist.py`! |
| **`--video-bitrate boost \| high \| restore`** | **Hardware-verified** | **H.264 Video Bitrate Boost** (`boost`: AVCHD PS 36M / FX 32M / MP4 20M; `high`: PS 42M / FX 38M / MP4 26M) | Pure-data volatile AV RAM (`AVCHD PQ` `PA 0x838F3A2C`, `MP4 PQ` `PA 0x838F3B28`, `MP4 FR` `PA 0x838F3D68`) with matched HRD NAL/CPB scaling. |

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

# 4. Street photography combo: 1:1 square + High ISO NR OFF + Q98 JPEG boost + Hardware Zebra 100+ + Retro Date Stamp
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature none \
  --aspect 1:1 --high-iso-nr off --jpeg-quality boost --zebra 100+ --date-stamp ymd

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

## Battery-Pull Persistence (`rx1_persist.py` — Hardware-Verified!)

If you want your unlocks and `FL / FL2 / FL3` film colors to **survive power-off and battery removal** (zero computer needed after setup), **`rx1_persist.py`** offers two hardware-verified persistence tiers via `Sony-PMCA-RE` `UpdaterShell` (`nflasha1`):

### Route A — `Backup.bin` Only (Colors, AWB, & Rec Limit — Very Low Risk)
Writes to Sony's unprotected `Backup.bin` properties (`0x00030000`, `0x00030001`, `0x00030008`, `0x003c0373/74/75`) via Sony's official kernel `Backup_write` + `Backup_sync_all`. Never touches `nflasha8` or `WBI1`:
```bash
# Persist α7 V-fitted FL / FL2 / FL3 (v2) film colors:
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --driver auto --backup-colors-only --apply

# Persist Modern Sony AWB + Green-Cast Calibration + Unlimited Recording + Post-Color ISP Suite (preserves FL/FL2/FL3!):
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --driver auto \
  --awb ambience --awb-tint m2 --rec-limit off --nr-grain film --sharpness-pro clean --lut3d modern \
  --apply --backup-dir ./backup_orig

# Restore stock colors or stock AWB/rec-limit anytime:
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --driver auto --backup-colors-only --restore
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --driver auto --awb stock --awb-tint stock --rec-limit stock --restore
```

### Route C — Full Battery-Pull Persistence (`--stage` → `--verify-and-activate`, Hardware-Verified!)
Persists **all 39 menu-switchable `RAW+JPEG` unlock words** (Smart Teleconverter, Clear Image Zoom 2× / Digital Zoom 4× + Zoom key, 11 single-frame Picture Effects, Soft Skin, Auto Portrait Framing), **Simplified Chinese `FL / FL2 / FL3` menu labels**, and **`FL / FL2 / FL3 (v2)` colors** permanently across battery pulls using an **Append-Only Copy-on-Write (`CoW`) `TPZL` Two-Phase Zero-Blind-Flight** protocol:

- **Original 31.25 MiB of `nflasha8` data (`0x00002000..0x01DCCD60`) is NEVER modified or erased.**
- **Phase 1 (`--stage`)**: Appends only the 6 modified 64 KiB `TPZL` entries (`145.5 KiB`, padded to 2× 128 KiB erase blocks) into verified `0xFF` empty slack at `0x01E00000`, flips block 0 TOC (`128 KiB`) with MD5 readback, and touches `/setting/updater/mode` so `Loader2.bin` reboots **straight back into fresh `nflasha1` Updater Mode** (never blind-booting `nflasha8`!).
- **Phase 2 (`--verify-and-activate`)**: Fresh `nflasha1` kernel + real CXD4132 hardware LZ77 silicon (`meno_submit_ldec`) mounts `/dev/dnflasha8` read-only and verifies **14 / 14 exact MD5s** (all 3 patched files + all 9 neighbor files in the 6 touched `TPZL` entries + `im.elf` + `bootin.elf`). On ANY mismatch, it automatically restores the stock 128 KiB block 0 TOC while still safely in `nflasha1`. Only when 14/14 pass 100%, it drops `WBI1` (`512B` zeros on `/dev/nflasha5` sector 0) and exits into a clean cold boot!
- **Instant 1-block rollback (`--restore`)**: Writes back the original 128 KiB block 0 TOC + stock `Backup.bin` + drops `WBI1` to return to 100% bit-exact stock firmware.

```bash
# 0. Offline 62 MB TPZL + 14-file ext2 + rollback self-check (no USB)
python3 rx1_persist.py --offline-check --nflasha8 /path/to/your_backup/nflasha8

# 1. Read-only live probe (also optionally dumps OneNAND EXBL bootloader)
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --probe --nflasha8 /path/to/your_backup/nflasha8

# 2. Phase 1: Stage CoW blocks + TOC and reboot straight back into fresh nflasha1
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --stage --nflasha8 /path/to/your_backup/nflasha8 --i-understand-no-button-recovery

# 3. Phase 2: Live CXD4132 hardware mount/MD5 verify all 14 files, then drop WBI1 & cold boot
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --verify-and-activate --nflasha8 /path/to/your_backup/nflasha8 --i-understand-no-button-recovery

# 4. After cold boot: power OFF normally once with the power switch so RX1 rebuilds WBI1!
```

> **Important Bootloader Warning**: Decompilation of DSC-RX1 v1.00 `EXBL` `Loader2.bin` (`Ver 31.32.00`) proves there is **NO physical camera button combination** to force Updater Mode (`boot_is_updater` checks only motherboard strap register `0xF3060000` and `/setting/updater/mode`). Always ensure battery > 50% and stable USB before running `--stage` / `--verify-and-activate`.

---

## Framing Verification Tool

Verify that a single exposure produces an untouched **full-frame 35mm ARW** (`6018×4024` visible Bayer) alongside a **cropped JPEG**:

```bash
pip install rawpy Pillow numpy
python3 verify_framing.py --dir /path/to/DCIM/101MSDCF --control DSC00001 --targets DSC00002 DSC00003
```

---

## Color Science & Optimization Provenance

To be completely transparent about where each color and IQ preset comes from:

1. **Quantitatively fitted to real open-source community LUT data & published transfer functions**:
   - **`FL / FL2 / FL3 / VV2 / IN / SH` (`v2`)**: Fitted against real Sony **α7 V** `ST / FL / FL2 / FL3 / VV2 / IN / SH` 64×64×64 3D-LUTs from [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge). Disassembly of `av-cam.bin:0x3558cc` confirmed RX1 uses the exact same 4-quadrant `ZcTaskRGB2YCC` engine as α7 V; we inverted RX1's stock `Standard` chain and jointly optimized all 14 hardware parameters over 24 Macbeth ColorChecker patches + 1,200 gamut samples to minimize CIEDE2000 (using chroma-decoupled `kL=3.0` CIEDE2000 for `VV2 / IN / SH`).
   - **`GR+` (`gr-pos-v2`)**: Quantitatively fitted (`CC24 chroma-ΔE2000: 4.15 → 2.81`, `1200-gamut: 6.62 → 4.02`, strict row sums = `1024`) against the decoded 32³ RGB LUT in `GR-II-Positive.xmp` from [tokim25/gr2-positive-lightroom](https://github.com/tokim25/gr2-positive-lightroom) (derived from `ahonn/GRKit`'s GR II Positive Film).
   - **Portrait 2nd Hardware `5×9×9` 3D-LUT (`classic-neg` & `classic-chrome`, `v2`)**: Quantitatively fitted against `classic neg_sRGB.cube` and `classic chrome_sRGB.cube` from [abpy/FujifilmCameraProfiles](https://github.com/abpy/FujifilmCameraProfiles), differenced against `provia_sRGB.cube` via Provia's inverse neutral tone curve to strip the linear→sRGB base lift while preserving authentic Fujifilm S-curves (`classic-neg` neutral `ΔY = [0, -12, +12, +24, 0]`, `classic-chrome` `[0, -7, +3, +6, 0]`) and strict zero neutral-axis chroma cast (`ΔCb = ΔCr = 0`).
   - **Hardware 10-bit Filmic Tone Curves (`--tone-curve filmic`, 1024-entry `ToneTbl_Contrast`)**:
     - `Contrast -2`: **Sony S-Cinetone** 3-piece transfer function (Matt Roberts / [colour-science/colour#978](https://github.com/colour-science/colour/issues/978), normalized over 0–100% diffuse reflectance).
     - `Contrast -1`: **Fuji Classic Chrome** 1D neutral curve (`abpy/FujifilmCameraProfiles` vs Provia).
     - `Contrast +1`: **Fuji Classic Negative** 1D neutral curve (`abpy/FujifilmCameraProfiles` vs Provia).
     - `Contrast +2`: **Kodak Vision3 250D / 2383** 1D neutral print curve ([sjclijie/grmod-origin-luts](https://github.com/sjclijie/grmod-origin-luts)).
2. **Analytical color-science modeling & RX1-native CXD4132 ISP reverse engineering** *(not extracted from other cameras' binaries)*:
   - **Portrait `gr-neg` & `--bw-leica`**: Analytically constructed in RX1's `5×9×9` YCbCr 3D-LUT and 10-bit B&W gamma curve space, anchored to RX1's stock tables.
   - **Global `5×9×9` 3D-LUT (`rolloff / modern / modern-v2`)**: Modeled on Sony S-Cinetone highlight chroma roll-off (`Y=192/256`), modern Sony A7 IV / A7C II skin/sky/foliage direction, and `modern-v2`'s `Y=0` deep-shadow chroma neutralization.
   - **AWB (`--awb`, `--awb-tint`) & Post-Color ISP (`--nr-grain`, `--skin-protect`, `--sharpness-pro`, `--zoom-sharp`, `--high-iso-chroma`, `--cnr-edge`)**: 100% reverse-engineered directly from RX1's own `av-cam.bin` and `Backup.bin` (`0x0003xxxx`) tables, tuned against modern Sony / Leica / Ricoh JPEG rendering philosophies and live hardware visual calibration.

## Credits & References

- [ma1co/Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE) — Sony USB service-mode (`senser`) protocol.
- [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) — Bit-exact Sony α7 V Creative Look (`ST`, `FL`, `FL2`, `FL3`, `VV2`, `IN`, `SH`) LUTs and `ZcTaskRGB2YCC` documentation used for quantitative CIEDE2000 fitting.
- [abpy/FujifilmCameraProfiles](https://github.com/abpy/FujifilmCameraProfiles) — Community Fujifilm `.cube` LUTs (`Provia`, `Classic Negative`, `Classic Chrome`) used for Provia-differenced `5×9×9` 3D-LUT and 10-bit tone-curve fitting.
- [tokim25/gr2-positive-lightroom](https://github.com/tokim25/gr2-positive-lightroom) — GR II Positive Film 32³ RGB LUT (`GR-II-Positive.xmp`, based on `ahonn/GRKit`) used for `GR+` (`gr-pos-v2`) CIEDE2000 fitting.
- [sjclijie/grmod-origin-luts](https://github.com/sjclijie/grmod-origin-luts) & [colour-science/colour#978](https://github.com/colour-science/colour/issues/978) — Kodak Vision3 250D/2383 `.cube` LUT and Matt Roberts' Sony S-Cinetone transfer function used for `--tone-curve filmic`.

## License

[MIT](LICENSE)
