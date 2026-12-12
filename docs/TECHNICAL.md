# Technical Architecture — DSC-RX1 (Firmware 1.00) RAM-Only Unlocks & Color Pipeline

## 1. Memory Architecture & Safety Model

The original Sony DSC-RX1 runs a dual-domain architecture on CXD4132 (BIONZ):
- **Linux application domain (`im.elf`)**: Loads `libObj.so` (`0x40044000`), `libMWF.so` (`0x411e0000`), `libSysDef.so` (`0x41bc8000`), and the active UI language resource (`string_simplifiedchinese.uxc` at `0x44498000`). Its ARM L1/L2 page table (PGD) resides at physical `0x82be2000` (stable across WARMBOOT cycles).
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

### Feature Breakdown (35 Words across 13 4 KiB Pages)

| Feature | Words | `libSysDef.so` Features | `libObj.so` Conflict Pairs | Notes |
|---|---:|---|---|---|
| **`teleconverter`** | 12 | `0x157, 0x159, 0x15a, 0x15b, 0x2dd, 0x38a, 0x432, 0x433` | `0x9798`, `0x9533` | `av-cam.bin` (`0xc3799ca2`) clamps `0x40b9` to `0x4015` with no `still_format` check |
| **`ciz`** | +6 | `0x39e` (SuperRes), `0x3fd`, `0x3fe`, **`0x402`** (`viewUnified4.so:0x51468` Zoom shortcut precheck!) | `0x9789` | Unlocks Clear Image Zoom `1.0×–2.0×`, Digital Zoom `4×`, and the custom `Zoom` key |
| **`picture-effect`** | 14 | `0x379` (gate), `0x37b..0x382`, `0x385` (DMM `0x01`), `0x3e8..0x3e9` (DMM `0x11`) | `0x9754` | Multi-frame 3-shot `0x383` (HDR Painting) & `0x384` (Rich-tone Mono) remain strictly stock |
| **`soft-skin`** | 3 | `0x2de` | `0x963c` | Single-frame JPEG portrait post-processing |
| **`auto-framing`** | 3 | `0x329` | `0x978b` | Auto Portrait Framing in `RAW+JPEG` |
| **`date-stamp`** | 3 | `0x3ec` | `0x97ea` | Removes `RAW+JPEG` conflict gate on Retro Date Stamp |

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

### Quantitative `FL / FL2 / FL3` CIEDE2000 Fitting (`v2`)
Using the bit-exact Sony α7 V `ST`, `FL`, `FL2`, `FL3` 64×64×64 LUTs from [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) (converted from DxO ProPhoto γ1.8 to true sRGB), we invert RX1's stock Standard forward chain (`M_std` + `HS_std`) and jointly optimize all 14 RX1 hardware parameters (6 free row-sum-1024 matrix entries + 8 `RGB2YCC` quadrant shears/gains) over the 24 Macbeth ColorChecker patches + 1,200 interior gamut samples:
- **`FL` (`fl-v2`)**: CC24 mean ΔE2000 `5.89 → 2.90`, 1200-gamut `9.33 → 4.16`
- **`FL2` (`fl2-v2`)**: CC24 mean ΔE2000 `5.25 → 2.84`, 1200-gamut `8.73 → 3.27`
- **`FL3` (`fl3-v2`)**: CC24 mean ΔE2000 `6.54 → 2.92`, 1200-gamut `8.87 → 2.93`

All writes to `0x00030001` and `0x00030008` are coalesced into non-overlapping **4-byte-aligned** ranges preserving adjacent verified bytes, and read back on both physical (`0x8...`) and kernel-virtual (`0xC...`) addresses.

---

## 4. Live Simplified Chinese UI String Renaming (`--rename-fl`)

`string_simplifiedchinese.uxc` is mapped into `im.elf` at `VA 0x44498000` (magic `b"uxc\x07"`). Because each 2-character Chinese Creative Style name occupies 6 UTF-8 bytes + null terminator, `"FL"`, `"FL2"`, and `"FL3"` fit in place with zero structural shifts:
- Page `+0x2000` (`VA 0x4449a000`): `0xe066` `轻淡` (`+0x940`) → `FL3`, `0xe069` `黄昏` (`+0x964`) → `FL`, `0xe06a`/`0xe06e` `红叶` (`+0x970`, `+0x9a4`) → `FL2`.
- Page `+0x3000` (`VA 0x4449b000`): `0xe149` `黄昏` (`+0x364`, active Creative Style menu entry) → `FL`.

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

### 5.3 Volatile AV RAM Picture Profile 6-Axis Color Depth (`PA 0x83A026F0`, 8B) & Experimental Hardware Zebra (`PA 0x83B2C4F8`, 64B)
- **Picture Profile 6-Axis**: Anchored on the `av-cam.bin` C++ vtable quad (`[0x83B2B700] == 0xC39AAD5C` + `[0x83B2A510..+12]`) and `PP_GAMMA_TYPE == 0` (live testing showed `+0x1C..+0x27` BlackGamma/Knee/Detail bytes mutate at runtime). Writes 8 signed `int8` fields (`R, G, B, C, M, Y` Color Depth + `Sat` + `Hue`, range `-7..+7`) at `PA 0x83A026F0..0x83A026F7`.
- **Hardware Zebra Stripes (Experimental / WIP)**: Anchored on the same C++ vtable quad; populates the 32-byte `PanelZebra` (`PA 0x83B2C4F8`) and `EvfZebra` (`PA 0x83B2C518`) structs. Live testing revealed that RX1's firmware initializes `lo=65, hi=75` (70% IRE, `enable=0`) in shooting mode, but writing `enable=1` during USB mode does **not yet show Zebra stripes on the LCD after USB exit** — `libObj.so`'s `ZebraStateMgr` / `VdfDisplayData::OtherFunctionOn` (`PA 0x83B2BCCC`) likely re-suppresses Zebra when leaving USB mode (tracked as WIP).
