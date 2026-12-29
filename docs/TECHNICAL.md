# Technical Architecture — DSC-RX1 (Firmware 1.00) RAM-Only Unlocks & Color Pipeline

## 1. Memory Architecture & Safety Model

The original Sony DSC-RX1 runs a dual-domain architecture on CXD4132 (BIONZ):
- **Linux application domain (`im.elf`)**: Loads `libObj.so` (`0x40044000`), `libMWF.so` (`0x411e0000`), `libSysDef.so` (`0x41bc8000`), and the active UI language resource. The physical ARM page table (PGD) and the virtual address of the language resource vary across builds (see sections 3 and 4).
- **AV / RTOS domain (`av-cam.bin`)**: Direct 1:1 mapped at `VA 0xc3431000` (`PA 0x83431000`), with live AV settings at `0xc3a025a4` and `Backup.bin` ISP color tables at `0xc3a0709c` (`0x00030001`) and `0xc3a08d9c` (`0x00030008`).

Sony-PMCA-RE's `senser` USB service mode (`054c:0336`, entered from Mass Storage `054c:052c`) exposes `MemoryDump` read/write primitives over physical (`0x8...`) and kernel-virtual (`0xC...`) RAM without touching NAND flash.

### Why Entering USB Mass Storage Solves Active-Table Staleness
`libMWF.so` maintains a live active inhibit bitmap built from `DefInh::sm_refTbl`. Entering USB Mass Storage automatically deactivates shooting-mode factor `0x644` (`RAW+JPEG`). Upon unplugging USB and returning to shooting mode, `libMWF.so` re-evaluates `0x644` against the patched `sm_refTbl` immediately.

---

## 2. The `RAW+JPEG` Two-Layer Application Gate (35 Pure-Data Words)

### Layer 1: `libSysDef.so` (`DefInh::sm_refTbl`)
- Table base: file offset `0x120f0` (`.data` VA bias `+0x8000`), `0x441` features × `0x47` 32-bit words.
- Factor mapper (`libObj.so:0x9298b1`): `JPEG` (`0xbd`) → `0`, `RAW` (`0xbe`) → `0x643` (word `0x32` bit 3 = `0x08`), `RAW+JPEG` (`0xbf`) → `0x644` (word `0x32` bit 4 = `0x10`).
- Clearing ONLY bit 4 (`0x10`) unlocks `RAW+JPEG` while leaving pure `RAW` (`0x08`) stock.

### Layer 2: `libObj.so` `ObjCamera` Parameter Conflict Engine (`fn3` / `fn4` / `fn5`)
- `fn3` (`0x93a719`, parents), `fn4` (`0x93074d`, children), `fn5` (`0x98c9d1`, forced-value action).
- Under `0x957b` (`PARAMID_STILL_FILE_FORMAT`) = `0xbf` (`RAW+JPEG`), `fn4(0x957b)` lists children including:
  - `0x9798` (`PARAMID_DIRECT_SMART_EZOOM_MODE`) — Smart Teleconverter
  - `0x9533` (`PARAMID_EZOOM_TYPE`) — EZoom (`ExeDirectZoom` → AV `0x4015`)
  - `0x9789` (`PARAMID_SUPER_RESOLUTION_MODE`) — Clear Image Zoom (`AV 0x40a0`)
  - `0x9754` (`PARAMID_PICTURE_EFFECT`) — Picture Effect (`AV 0x409a`) *(note: v1.0 initially mislabeled `0x9754` and `feat 0x384` as EZoom; `feat 0x384` is actually multi-frame Rich-tone Monochrome and is now strictly excluded and auto-restored if found patched)*
  - `0x963c` (`PARAMID_SOFT_SKIN_EFFECT_LEVEL`) — Soft Skin (`AV 0x4057`/`0x406f`)
- Replacing the `0x957b`/child word in the `.rodata` arrays with a duplicate of slot 0 (`0xa00d` in `fn3`, `0x957a` in `fn4`) removes the conflict edge with zero code changes.

### Feature Breakdown (41 Words across 13 4 KiB Pages)

| Feature | Words | `libSysDef.so` Features | `libObj.so` Conflict Pairs | Notes |
|---|---:|---|---|---|
| **`teleconverter`** | 12 | `0x157, 0x159, 0x15a, 0x15b, 0x2dd, 0x38a, 0x432, 0x433` | `0x9798`, `0x9533` | `av-cam.bin` (`0xc3799ca2`) clamps `0x40b9` to `0x4015` with no `still_format` check |
| **`ciz`** | +6 | `0x39e` (SuperRes), `0x3fd`, `0x3fe`, **`0x402`** (`viewUnified4.so:0x51468` Zoom shortcut precheck!) | `0x9789` | Unlocks Clear Image Zoom `1.0×–2.0×`, Digital Zoom `4×`, and the custom `Zoom` key |
| **`picture-effect`** | 14 | `0x379` (gate), `0x37b..0x382`, `0x385` (DMM `0x01`), `0x3e8..0x3e9` (DMM `0x11`) | `0x9754` | Multi-frame 3-shot `0x383` (HDR Painting) & `0x384` (Rich-tone Mono) remain strictly stock |
| **`soft-skin`** | 3 | `0x2de` | `0x963c` | Single-frame JPEG portrait post-processing |
| **`auto-framing`** | 4 | `0x3f6`, `0x3f8` | `0x9868` | Auto Portrait Framing in `RAW+JPEG` |
| **`date-stamp`** | 2 | *(none)* | `0x970a` | Removes `RAW+JPEG` conflict gate on Retro Date Stamp |

### Optional verification for paired zoom on product `0080812110`

To reproduce the checks for this DSC-RX1 1.00 layout, use your own unmodified `libObj.so` and start in USB Mass Storage mode. Keep the library and all captures private.

```sh
python3 rx1_ram_unlock.py --layout-0080812110 "$LIBOBJ" --feature teleconverter,ciz --dry-run
```

The option requires an explicit action and the zoom pair alone. Each feature selects 12 words; six overlap, giving 18 distinct words on ten pages. `--status` and `--dry-run` are read-only. Use the same pair for `--apply` and `--restore`. The latter targets stock values. Back up the original state separately; an interrupted write can leave a partial change.

- Live sessions verify model, product code and firmware before service mode. The library digest, PGD `0x82400000`, three ELF header pages and the ordered list of 18 address/value triples must match the measured layout.
- Each `libObj.so` target page is compared with the verified file after normalizing known stock/patched words. If the preceding page is unmapped, the live 3,792-byte digest must pass and the file supplies the missing 304-byte prefix for the full shifted digest. A mapped prefix must match the file. Every target word comes from live memory.
- Before writing, the tool rechecks all ten mappings and both RAM aliases. A legacy `0x384` change stops this operation. Each write is checked immediately, then all ten pages are compared with the expected result. Without `--layout-0080812110`, the existing cross-build detection and feature selection apply.

An earlier implementation on one body produced the expected JPEG crops at 2× Smart Teleconverter and 1.6×, 1.7× and 2× CIZ. All six decoded ARWs retained the wider field. This port was checked against the recorded writes and full-page readback offline. RAW-only behavior is unchanged.

---

## 3. AV RAM Hardware ISP Color Pipeline (`0x00030001` / `0x00030008`)

`av-cam.bin` loads two identical 1536-byte Creative Style tables from `Backup.bin` (`0x00030001` → `0xc3a0709c` / `PA 0x83a0709c`; `0x00030008` → `0xc3a08d9c` / `PA 0x83a08d9c`, stock SHA-256 `7962f1e74acd1e52814c8daa9667a9afffa19a95f777f73a3ee6cd2a2e920fe5`), selected at runtime by `*(0xc3bee68c + 3)`.

- **Live refresh**: The **3×3 Q10 color matrix** (`0x3560a0`, 18B, signed `int16[9]`, strict row sum `= 1024`) has **zero cache** and takes effect on the very next Live View frame and still capture. The **24-byte 4-quadrant Hue/Saturation table** (`0x3552ee` / `0x3558cc`, 8 daylight + 8 low-CCT delta + 8 high-CCT delta `int8`s added to `base = [-32,-32,-32,-32, 128,128,128,128]`) takes effect immediately in still capture and ramps smoothly (`±1`/frame) in Live View.
- **Same 4-quadrant `ZcTaskRGB2YCC` engine as modern Sony α7 V**: Disassembly of `av-cam.bin:0x3558cc` confirms RX1 uses the exact same 8-parameter 4-quadrant shear (`/256`, clamped `[-255,255]`) + gain (`/64`, clamped `[0,255]`) RGB2YCC chroma stage documented in `751K/sony-look-bridge`.

### Isolated Creative Style Slots Targeted

| Slot | Enum | 3×3 Matrix Offset | Still HS Offset | Movie HS Offset | Shared with other styles? |
|---|---:|---:|---:|---:|---|
| **Sunset (`黄昏`)** | `9` | `+0x090` | `+0x178` | `+0x220` | No (isolated; 3D-LUT0 off) |
| **Autumn Leaves (`红叶`)** | `11` | `+0x45a` | `+0x4e0` | `+0x558` | No (isolated; 3D-LUT0 on) |
| **Light (`轻淡`)** | `8` | `+0x448` | `+0x4c8` | `+0x540` | No (isolated; 3D-LUT0 on) |

*(Note: `Sepia` [enum 13] is hardcoded monochrome `mono=1` in `av-cam.bin:0x1c4150` and shares its matrix with `B&W` and Hue/Sat with `Standard`, so it is intentionally not used for color presets.)*

### Quantitative `FL / FL2 / FL3 / VV2 / IN / SH` CIEDE2000 Fitting (`v2`) & Portrait 3D-LUT (`v2`)
Using the bit-exact Sony α7 V `ST`, `FL`, `FL2`, `FL3`, `VV2`, `IN`, `SH` 64×64×64 LUTs from [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) (converted from DxO ProPhoto γ1.8 to true sRGB), we invert RX1's stock Standard forward chain (`M_std` + `HS_std`) and jointly optimize all 14 RX1 hardware parameters (6 free row-sum-1024 matrix entries + 8 `RGB2YCC` quadrant shears/gains) over the 24 Macbeth ColorChecker patches + 1,200 interior gamut samples:
- **`FL` (`fl-v2`)**: CC24 mean ΔE2000 `5.89 → 2.90`, 1200-gamut `9.33 → 4.16`
- **`FL2` (`fl2-v2`)**: CC24 mean ΔE2000 `5.25 → 2.84`, 1200-gamut `8.73 → 3.27`
- **`FL3` (`fl3-v2`)**: CC24 mean ΔE2000 `6.54 → 2.92`, 1200-gamut `8.87 → 2.93`
- **`VV2` (`vv2-v2`)**: CC24 chroma-ΔE2000 (`kL=3.0`) `6.72 → 4.35`, 1200-gamut `5.64 → 4.04`
- **`IN` (`in-v2`)**: CC24 chroma-ΔE2000 (`kL=3.0`) `11.67 → 5.77`, 1200-gamut `10.33 → 6.26`
- **`SH` (`sh-v2`)**: CC24 chroma-ΔE2000 (`kL=3.0`) `9.22 → 5.79`, 1200-gamut `8.15 → 6.22`
- **`GR+` (`gr-pos-v2`)**: Fitted against the decoded 32³ RGB LUT in `GR-II-Positive.xmp` ([tokim25/gr2-positive-lightroom](https://github.com/tokim25/gr2-positive-lightroom)): CC24 chroma-ΔE2000 (`kL=3.0`) `4.15 → 2.81`, 1200-gamut `6.62 → 4.02`
- **P/A/S/M Portrait `Classic Negative` (`--color portrait=classic-neg`)**: Fitted against `classic neg_sRGB.cube` vs `provia_sRGB.cube` ([abpy/FujifilmCameraProfiles](https://github.com/abpy/FujifilmCameraProfiles)) directly into Portrait's isolated 3×3 matrix (`+0x07E`) + HS24 (`+0x148`/`+0x1F0`): CC24 chroma-ΔE2000 (`kL=3.0`) `6.36 → 2.56`, 1200-gamut `9.34 → 3.12`.

For RX1's 2nd hardware `5×9×9` 3D-LUT (`0x00030006`, `PA 0x83A0839C`), **`classic-neg` (`v2`)** and **`classic-chrome` (`v2`)** are fitted directly against `classic neg_sRGB.cube` and `classic chrome_sRGB.cube` from [abpy/FujifilmCameraProfiles](https://github.com/abpy/FujifilmCameraProfiles) differenced against `provia_sRGB.cube` via Provia's inverse neutral curve (removing the linear→sRGB base lift, preserving strict `ΔCb = ΔCr = 0` on the neutral axis, with neutral `ΔY = [0, -12, +12, +24, 0]` for Classic Negative and `[0, -7, +3, +6, 0]` for Classic Chrome). Disassembly of `av-cam.bin:0xc35f54b8` and `0xc35f4f22` confirms that `+0x2F1` is read **only in `SCN → Portrait` (`case 9`) and Intelligent Auto face/soft-skin (`case 21`)**, while all P/A/S/M Creative Styles share 3D-LUT #0 (`0x00030004` via `+0x2F0`).

### Cross-Build Compatibility (Original DSC-RX1 Ver. 1.00)
Sony shipped silent internal revisions of Ver. 1.00 across regions (`2012-12-18` on J1 / E38 / `0080812110` vs `2013-08-28` on CN2):
- **`im.elf` PGD**: Auto-resolved across verified candidates (`0x82BE2000`, `0x82BEC000`, `0x82400000`) by checking all three ELF headers (`libObj.so`, `libMWF.so`, `libSysDef.so`).
- **`libObj.so` `-0x130` layout**: On 2012-12-18 builds, all 14 `libObj.so` target words shift by `-0x130` while `libSysDef.so` remains unshifted; verified cryptographically via either the full shifted 4 KiB window or the 3,792-byte mapped tail SHA-256 (`0xCF3000` / `0xCF6000`).
- **Video bitrate tables (`+0x18`)**: `run_video_bitrate` checks both `+0x0` and `+0x18` against the same three upstream masked SHA-256 hashes.

For RX1's 1024-entry 10-bit `ToneTbl_Contrast` (`--tone-curve filmic`, `PA 0x8395E796..0x83960F95`), the four selectable slots use:
- **`Contrast -2` (`scinetone`)**: Sony S-Cinetone 3-piece transfer function (Matt Roberts / [colour-science/colour#978](https://github.com/colour-science/colour/issues/978), normalized over 0–100% diffuse reflectance).
- **`Contrast -1` (`classic-chrome`)**: Fuji Classic Chrome 1D neutral curve (`abpy/FujifilmCameraProfiles` vs Provia).
- **`Contrast +1` (`classic-neg`)**: Fuji Classic Negative 1D neutral curve (`abpy/FujifilmCameraProfiles` vs Provia).
- **`Contrast +2` (`vision3-250d`)**: Kodak Vision3 250D / 2383 1D neutral print curve ([sjclijie/grmod-origin-luts](https://github.com/sjclijie/grmod-origin-luts)).

All writes to `0x00030001` and `0x00030008` are coalesced into non-overlapping **4-byte-aligned** ranges preserving adjacent verified bytes, and read back on both physical (`0x8...`) and kernel-virtual (`0xC...`) addresses.

---

## 4. Live Simplified Chinese UI String Renaming (`--rename-fl`)

After resolving the `im.elf` PGD, `--rename-fl` checks two known virtual addresses for `string_simplifiedchinese.uxc`: `0x44498000` (CN2) and `0x448C8000` (observed on `0080812110`, PGD `0x82400000`). Exactly one must start with `b"uxc\x07"`. Both pages at that base must pass the existing masked 4 KiB SHA-256 checks, and all ten strings must match their stock or renamed bytes before any label write.

The `0080812110` mapping was verified by replaying captured pages offline. On-camera label display is still unconfirmed for this build. To check the mapping alone, select Simplified Chinese and run with `--feature none --rename-fl --dry-run`.

Each two-character name occupies six UTF-8 bytes plus a null terminator. The new labels fit in place. Examples relative to the detected base:
- Page `+0x2000`: `0xe066` `轻淡` (`+0x940`) → `FL3`, `0xe069` `黄昏` (`+0x964`) → `FL`, `0xe06a`/`0xe06e` `红叶` (`+0x970`, `+0x9a4`) → `FL2`.
- Page `+0x3000`: `0xe149` `黄昏` (`+0x364`, active Creative Style menu entry) → `FL`.

---

## 5. Additional Tier-1 & Tier-2 Pure-Data RAM Mechanisms (Live-Tested)

### 5.1 Dynamic Live `BK2\0` User Settings (`PA 0x82EC0000`)
Demand-loaded UI libraries (`wrapperImageAspect.so`, `wrapperDriveMode.so`, `viewUnified4.so`) are not mapped in `im.elf`'s PGD during USB mode, and `libObj.so` enum converters live in `.text` (unsafe to modify without ARM I-cache flush). Instead, `rx1_ram_unlock.py` verifies the 32-byte `BK2\0` header SHA-256 (`12c0aa7d...`), dynamically walks the `BK2` region `0x0107` directory (where 24-bit `data_off` is an absolute offset from `0x82EC0000`), validates each property's `attr`, `size=1`, and `factory_default` byte (ensuring 100% cross-camera safety regardless of other user settings on the same 4 KiB page), and performs a 4-byte-aligned RMW:
- **`0x01070012`** (`PA 0x82F35F49`, `attr=0x60`, `def=0x01`): Aspect Ratio — `0x00=4:3` (`5344×4000`, `23,035 KB` XFine cap), `0x01=3:2`, `0x02=16:9`, `0x03=1:1` (`4000×4000`, `17,242 KB` XFine cap). **Live-verified**: `av-cam.bin` confirmed `format=RAW+JPEG, size=L (4000x4000)` on hardware.
- **`0x01070107`** (`PA 0x82F364F0`, `attr=0x60`, `def=0x02`) + AV RAM `0x4019` (`PA 0x83A029E8`): High ISO NR — `0x00=OFF` hits explicit `cmp/beq` bypass branches in all three BIONZ NR routines (`0xC34F17B8`, `0xC34E4DC2`, `0xC34E4E14`). Affects JPEG only (ARW RAW is unaffected). **Live-verified** across USB exit.
- **`0x01070141`** (`PA 0x82F365D9`, `attr=0x60`, `def=0x00`) & **`0x010700FE`** (`PA 0x82F364CC`, `attr=0x50`, `def=0x01`): Extended 5-shot AE bracketing (`0.3/0.5/0.7 EV × 5`), `1.0 EV × 3`, and bracket order (`0x00 = -/0/+`, `0x01 = 0/-/+`).
- **`0x010701BC`** (`PA 0x82F367CE`, `attr=0x68`, `def=0x00`) & **`0x01070040`** (`PA 0x82F3605E`, `attr=0x40`, `def=0x03`) + AV RAM `0x406E`/`0x406F` (`PA 0x83A02A14`): Retro Date Stamp (`STILL_DATE_ADD` & `STILL_DATE_TIME_STAMP_STYLE`). Live testing showed writing AV RAM alone gets reset by `ObjCamera` on USB exit; dual-syncing `BK2` + `AV RAM` keeps Date Stamp persistent until `--date-stamp off`.

### 5.2 Volatile AV RAM SDF JPEG Q-Table Boost (`PA 0x83B2A454`, 188B)
Because `BKID_SDF_USE_STD_QTBL` (`PA 0x83BF2EA0`) is `0`, `ModuleEncodeJpegBase.cpp` uses the 188-byte RX1 SDF table at `PA 0x83B2A454..0x83B2A50F` (64B `QTBL_C` + 64B `QTBL_Y` + 5×12B `RETRY_Q01..Q05`), anchored on the 3 trailing constant C++ vtables at `PA 0x83B2A510` (`0xC39AAC70`, `0xC39AC9C0`, `0xC39AC990`) plus byte-exact 188B stock/patched verification. **Live-verified** persistent (`state=BOOSTED`) across shooting until battery pull.

### 5.3 Volatile AV RAM Picture Profile 6-Axis Color Depth (`PA 0x83A026F0`, 8B) & Real-Time Hardware Zebra (`BK2 0x010701B8/B9/0354` + `PA 0x83B2C4F8`)
- **Picture Profile 6-Axis**: Anchored on the `av-cam.bin` C++ vtable quad (`[0x83B2B700] == 0xC39AAD5C` + `[0x83B2A510..+12]`) and `PP_GAMMA_TYPE == 0` (live testing showed `+0x1C..+0x27` BlackGamma/Knee/Detail bytes mutate at runtime). Writes 8 signed `int8` fields (`R, G, B, C, M, Y` Color Depth + `Sat` + `Hue`, range `-7..+7`) at `PA 0x83A026F0..0x83A026F7`.
- **Hardware Zebra Stripes (Hardware-Verified)**: Disassembly of `libObj.so` (`0x40a07c..0x40a0d8`) revealed the exact `BK2` mapping (`0x010701B6` is `ND_FILTER_MODE`, whereas **`0x010701B8` = `ZEBRA`**, **`0x010701B9` = `ZEBRA_LEVEL`** `0..7` = `70..100+`, and **`0x01070354` = `ZEBRA_OUT_DISP`**, factory default `0x01`), and disassembly of `av-cam.bin` (`0xC3454DFC` → `0xC34ADB4C` → `0xC34AD99A` → `0xC361D1A8/BC/D0` + `0xC361D47C`) confirmed real CXD4132 hardware Zebra silicon registers at MMIO `0xF5045120` (`bit 20` Panel Zebra enable, `bits 15:8` upper Y, `bits 7:0` lower Y), `0xF5045150` (`bits 23:16` grey level), and `0xF5045158..64` (full-screen display window). Syncing `BK2 0x010701B8/B9/0354` together with clearing `VdfDisplayData::OtherFunctionOn[5]` (`PA 0x83B2BCD1`), writing `PanelZebra/EvfZebra/HdmiZebra` (`PA 0x83B2C4F8`, 96B), and triggering `VPH_ZEBRA` (`PA 0x83B8CEA8`, 36B) activates real-time diagonal hardware Zebra stripes on the RX1 LCD (`--zebra 100+` verified live; `--zebra off` cleanly restores factory state).

### 5.4 Auto White Balance Tuning (`--awb` & `--awb-tint`), Recording Limit Removal (`--rec-limit`), & H.264 Video Bitrate Boost (`--video-bitrate`)
- **Auto White Balance Pull-In (`0x00030001`/`0x00030008` `+0x3ee..+0x3ff` & `0x00030000` `+0x1ef/+0x1fb`)**: Disassembly of `av-cam.bin` (`0xC3783608` → `0xC3783450` / `0xC378373C`) showed why stock RX1 AWB skews warm/green indoors: `+0x3f8 = 0xB0` discards 31.25% of indoor WB correction outside `[2870 K, 3850 K]`, `+0x3fe = 0x3D` clamps Still cool color temperature at ~5020 K (vs 7900 K in Movie), `+0x3fa = 0x40` / `+0x3fd = 0x10` asymmetrically attenuates green-light correction (`-duv`), and `0x00030000 + 0x1fb = 0x72` hard-clamps tungsten `B_max` at ~2610 K. Only `mode 0` (`Auto WB` in `0xC378D5FC`) runs dynamic AWB (all other WB presets & Custom WB return static `(R, B)` gains), so `--awb white` (100% pull-in 2430–7900 K) and `--awb balanced` (87.5% pull-in, 2680–6500 K neutral deadband, >60% less green cast) patch `Auto WB` directly for Live View, JPEG, and ARW `AsShotNeutral`.
- **Base G-M Zero-Point Calibration (`--awb-tint`, `0x00030000` `+0x330..+0x337`, Hardware-Verified)**: Disassembly of `0xC3789554` → `0xC3789894` → `0xC378DB78` proved that RX1 maps normalized `(R, B)` onto per-unit factory calibration (`0x00030002`) via 4 global nominal reference points at `0x00030000 + 0x330..+0x337` (`R55=18040, B55=14492, R28=11120, B28=24960`) before inverting into 4-channel `(R, G, B)` hardware gains (`G = 256`, `R,B = C / cal`). Scaling all 4 nominal references uniformly by `k = 1.062` (`--awb-tint m2`: `19158, 15391, 11809, 26508`) linearly lifts `R_gain` and `B_gain` by `+7.2%` relative to `G_gain` across `2856 K – 7000 K` (`< 0.5%` color-temp drift), eliminating Gen-1 BIONZ's systematic green tint at WB Shift `(0, 0)` without touching per-unit `0x00030002`. Both `--awb` and `--awb-tint` are Route A persistable in `Backup.bin` via `rx1_persist.py` while preserving `FL/FL2/FL3` color slots.
- **Movie Recording Time Limit (`BK2 0x003c0373/74/75`, `attr=0x00`)**: `libmpr.so` (`0x59d708..0x59d7a2`) reads 3 unprotected 1-byte keys (`PA 0x82EECDB0/B3/B6`, stock `00:29:50`) and multiplies by `90000` into a `uint32` (`max 13h15m21s`). `--rec-limit off` writes `13:01:00` (`0x0D, 0x01, 0x00`), also Route A persistable via `rx1_persist.py`.
- **H.264 Video Bitrate Boost (`PA 0x838F3A2C`, `0x838F3B28`, `0x838F3D68`)**: `SetInitializeMovieParam` (`0xC349B228..0xC349B3BE`) loads 36-byte entries (`target_br` at `+0x04`; `nal_s, cpb_s, nal_v1, cpb_v1` at `+0x14..+0x23`) with no 28 Mbps software cap in `ZIMA SetBitrate` (`0xC37FAFF0`). `--video-bitrate boost` raises AVCHD PS/FX/FH to `36M/32M/24M` & MP4 to `20M` (`high`: `42M/38M/28M` & `26M`) with matched HRD NAL/CPB scaling (`nal = (nal_v1+1)<<(6+nal_s)`, `cpb = (cpb_v1+1)<<(4+cpb_s)`).

### 5.5 Post-Color Hardware ISP Upgrades (`--nr-grain`, `--sharpness-pro`, `--lut3d`, All `attr=0x08` Route A Persistable)
- **Luma / Chroma NR Separation (`--nr-grain`, `0x0003001b`, `0x00030010 + 0x0C`, `0x00030013`)**: Disassembly of `NR_Main_A` (`0xC34EA474`, Still) and `NR_Main_B` (`0xC34EA608`, LV/Movie) proved CXD4132 hardware NR exposes independent switches `[nr, gnr, ghnr, glnr, cnr, sk]`. Setting `gnr=ghnr=glnr=0` while keeping `nr=cnr=1` (and clearing the Still override gate `0x00030010 + 0x0C = 0`) eliminates luminance smearing while retaining 100% hardware Chroma NR (organic monochrome film grain, zero color blotches).
- **Anti-Halo Aperture Overshoot & ISO Coring (`--sharpness-pro`, `0x0003000e` & `0x00030111`)**: `YAP(stl)` (`0xC34ECBA0..0xC34ECFD6`) reads 11-ISO overshoot/undershoot clip curves (`+0x84/+0xB0/+0xDC`, stock `64/96/128`, `+0xF8..+0xFB` `40 60 80 C0`) and 11-point vertical/horizontal coring (`0x00030111 + 0x16/+0x64`, stock `[4,4,4,4,4,5,8,8,10,8,8]`). Lowering overshoot clips (`36/56/76`) and raising high-ISO coring removes harsh 2012 digital white halos.
- **Digital Zoom / SPICA Extra Sharpening (`--zoom-sharp`, `0x0003000f` @ `PA 0x83A0C5A4`)**: Disassembly of `0xC34EE080..0xC34EE0CE` (`SPICA on`) and `0xC34EE3B0` (Normal DZoom) proved both branches read `apgain_DigitalZOOM` multipliers from `0x0003000f` (`+0x62..+0x69` for SPICA `1.0x/2.0x/2.8x/4.0x`, stock `0x80/0x70/0xA0/0xA0`; `+0xE8..+0xED` for Normal `1.0x/2.0x/4.0x`, stock `0x80/0xA0/0xA0`, where `0x80 = 1.00x` and `0xA0 = 1.25x`). `--zoom-sharp neutral|soft|off` eliminates the harsh +25% digital-crop oversharpening while keeping native 35mm (`1.0x`) completely untouched; Route A persistable via `rx1_persist.py`.
- **High-ISO Night Chroma Retention (`--high-iso-chroma`, `0x00030001/08` `+0x3D6/+0x3DC`), Hardware Skin-Tone Protection (`--skin-protect`, `nr_sk` `sk_on` in `0x0003001b/13`), & Edge-Preserving Chroma NR (`--cnr-edge`, `0x00030018/1a/4a`)**: `0xC35F49AC` scales global Cb/Cr saturation down to `0x0E/0x0D` (`0.875x/0.8125x`) at high ISO; `--high-iso-chroma vivid` raises this to `0x10/0x0F` (`1.00x/0.9375x`). `NR_Main_A` (`0xC34EA474`) feeds `sk_on` independently of `gnr`, allowing `--skin-protect on` to smooth skin tones while keeping `--nr-grain film` background grain intact. `NR_CNR` (`0xC34E76E0..0xC34E7E78`) defaults edge thresholds `_eg` equal to flat-area `_cn`; `--cnr-edge clean` lowers `_eg` in `0x00030018` (`+0x62..+0x77`, `+0xFA..+0xFF`), `0x0003001a` (`+0x00..+0x0F`), and `0x0003004a` (`+0x2C..+0x41`, `+0x58..+0x6D`) to ~55% at ISO 800–25600 while keeping flat-area `_cn` untouched. All three are Route A persistable.
- **Hardware `5×9×9` YCbCr 3D-LUT (`--lut3d`, `0x00030004` @ `PA 0x83A0799C`, 1280B)**: Disassembly of `Create3DLUT` (`0xC3784984`) & selector (`0xC37855D8`) decoded the exact 3-plane `405× int8` layout (`ΔY` `+0x000`, `ΔCb` `+0x195`, `ΔCr` `+0x32A`; `Y ∈ [0,64,128,192,256]`, `Cb/Cr ∈ [-128..+128] step 32`; active in ALL Still Creative Styles + Live View) and instant rebuild dirty flag **`PA 0x83AE6A98 = 0x01`** (`0xC3AE6A7C + 0x1C`). `--lut3d rolloff` / `modern` / `modern-v2` apply S-Cinetone per-pixel highlight chroma roll-off (`Y=192/256`), A7 IV rosy skin tones, filmic sky/foliage, and (`modern-v2`) 35% `Y=0` deep-shadow chroma neutralization for pure blacks while preserving `(0,0,0)` on the neutral axis; stored as compact reversible zlib-XOR diffs with zero Sony proprietary bytes.

### 5.6 Auto-Exposure Program Lines (`--iso-auto-min-ss` & `--p-line`, Volatile AV RAM `.rodata`)
- **`Psenzu` Program Line Engine (`0xC368F800`)**: Still Capture uses 202-byte Q8-APEX vertex tables (`table1[0]` @ `PA 0x8397E920` for `P`-mode, `table1[1]` @ `PA 0x8397E9EA` for `A`-mode).
  - **`--iso-auto-min-ss`**: Patches `pt3/pt4` `Tv` and `Sum` (8 bytes) in `table1[1]` (`stock = 0x1655` = `1/80s` → `1/60s..1/500s`), matching RX1R II / A7 III / A7C II Auto-ISO floor behavior with smooth shutter fallback once Auto-ISO Max is reached.
  - **`--p-line`**: Replaces `table1[0]` with `wide` (`F/2.0 + 1/125s`) or `street` (`F/2.0 + 1/250s`) curves that hold `F/2.0` through the entire Auto-ISO ramp before stopping down in bright daylight while respecting leaf-shutter mechanical limits (`F/2 ≤ 1/2000s`, `F/4 ≤ 1/3200s`, `F/5.6+ ≤ 1/4000s`).

---

## 6. Battery-Pull Persistence Architecture (`rx1_persist.py`, Hardware-Verified)

### 6.1 `EXBL` Bootloader (`Loader2.bin` Ver `31.32.00`) Decompilation Findings
Dumping the 128 KiB OneNAND `EXBL` bootloader via `UpdaterShell` (`dumpBootloader`) and disassembling `Loader2.bin` (`loadaddr 0xA01ED800`, built Oct 4 2012) establishes two critical facts:
1. **No physical button combo forces Updater Mode**: `boot_init_mode` enters `BOOTMODE = 3 (<UPDATER>)` via a single function `boot_is_updater()` (`0xA01EFCFC..0xA01EFD34`), which checks only:
   - `0xA01EFCE0`: Hardware motherboard strapping register `(*(0xF3060000) >> 8) & 0xF == 2` AND BootROM SRAM handover `*(0xA0010024) == 4` (factory test jig, not any user button).
   - `0xA01EFD0E..0xA01EFD2C`: Mounting `/dev/nflasha2` (FAT12) and checking whether `\updater\mode` exists.
2. **`/setting/updater/mode` Zero-Blind-Flight Re-Entry**: `UpdaterShell`'s `libupdaterbody.so` `EXIT` command cleanly unmounts `/setting` without deleting `/setting/updater/mode`, while `nflasha1`'s `execute_ufp.sh` removes `/setting/updater/mode` on boot (since `/setting/updater/comp` exists). Therefore, touching `/setting/updater/mode` at the end of Phase 1 causes `Loader2.bin` to reboot **straight back into a fresh `nflasha1` kernel** (never touching `nflasha8` during boot!) without risking an infinite Updater loop.

### 6.2 Append-Only Copy-on-Write (`CoW`) `TPZL` Design (`unidrv1.ko` Disassembly)
Disassembling `nflasha3/kmod/unidrv1.ko` (`0x4660..0x4730`, `0x4AB4..0x4B64`) and `nflasha1/kmod/unidrv1.ko` (`write_sectors_autoerase` @ `0x6F10`) proves:
- `/dev/dnflasha8` (`TPZL`, `blog=16`, `toff=0x18`, `tlen=0x1D90`, 946 × 64 KiB entries) has **zero RSA/CRC/SHA verification** and **zero contiguity requirement** between TOC entries: block reads simply look up `(offset, length) = TOC[idx]` and feed `mms_map_blks` → hardware LZ77 decoder `meno_submit_ldec`.
- Stock `nflasha8` uses `31,247,712` bytes (`0x00000000..0x01DCCD60`) out of `99,614,720` bytes (`95 MiB`), leaving **`68.36 MiB` of pure `0xFF` slack** and already containing 643 uncompressed `0x0F 00 00 10` 4 KiB chunks.
- All 39 hardware-verified `libSysDef.so`/`libObj.so` words + 5 Simplified Chinese `string_simplifiedchinese.uxc` renames modify only **80 bytes** across **6 `TPZL` entries** (`[182, 236, 237, 238, 239, 323]`, `148,944` bytes total).
- **Phase 1 (`--stage`)** appends those 6 entries into verified `0xFF` slack at `0x01E00000` (2× 128 KiB erase blocks, leaving all 31.25 MiB of stock data untouched), updates block 0 TOC (128 KiB), verifies MD5 readback, and reboots straight back into fresh `nflasha1`.
- **Phase 2 (`--verify-and-activate`)** mounts `/dev/dnflasha8` read-only through RX1's live CXD4132 hardware LZ77 engine and verifies **14 / 14 exact MD5s** (all 3 patched files + all 9 neighbor files in the 6 touched `TPZL` entries + `/bin/im.elf` + `/bin/bootin.elf`) BEFORE dropping `WBI1` (auto-rolling back block 0 TOC on any error).

### 6.3 Exact `WBI1` Drop (`__wbi_drop` @ `vmlinux.bin:0xC003DAD4`) & `Backup.bin` Colors
- Disassembly of `nflasha3/vmlinux.bin` (`base 0xC0018000`, `__wbi_drop` @ `0xC003DAD4`, `wbi_drop` @ `0xC003DC74`) confirms Sony invalidates `nflasha5` (`WBI1`) by writing **512 bytes of zeros** to sector 0 of `/dev/nflasha5` (`dd if=/dev/zero of=/dev/nflasha5 bs=512 count=1`). `Loader2.bin` detects `WBI: [WRN]SIG Invl`, executes a clean cold boot from `nflasha3` + `nflasha8`, and automatically rebuilds `WBI1` on the next normal power-off.
- `FL / FL2 / FL3 (v2)` color tables live in unprotected `Backup.bin` (`0x00030001` & `0x00030008`, `attr=0x08`, bit 0 clear), committed via Sony's official `Backup_write` + `Backup_sync_all` (`Backup.bin` + `Backup.bak` dual-copy checksummed).

### 5.7 Tone Curves, Portrait 3D-LUT & Leica B&W (`--tone-curve`, `--portrait-lut`, `--bw-leica`)
- `0xC35DD4B2` composes Still/LV tone as BaseGamma (per Creative Style, 2048-entry) → Brightness → Contrast (7 x 1024-entry 10-bit curves, `PA 0x8395DF96`). Contrast -2/-1/+1/+2 are replaced with smooth monotonic filmic curves; Contrast 0 is untouched. `0x00030109` is the Miniature blur profile and `0x00030072` a debug flag mask — neither is touched.
- Portrait (enum 4) reads its own 3D-LUT selector `0x00030001/08 +0x2F1`; setting it to `0x02` binds the otherwise unused `0x00030006` LUT to Portrait only. Presets are stored as zlib-XOR diffs against the stock table (no Sony bytes).
- Curve shapes are analytic approximations of the target looks and are pending visual tuning on hardware.
