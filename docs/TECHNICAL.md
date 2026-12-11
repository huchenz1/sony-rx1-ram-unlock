# Technical Architecture — DSC-RX1 (Firmware 1.00) Smart Teleconverter Unlock

## 1. Memory Architecture & Safety Model

The original Sony DSC-RX1 runs a dual-domain architecture on CXD4132 (BIONZ):
- **Linux application domain (`im.elf`)**: Loads `libObj.so` (`0x40044000`), `libMWF.so` (`0x411e0000`), and `libSysDef.so` (`0x41bc8000`). Its ARM L1/L2 page table (PGD) resides at physical `0x82be2000` (stable across WARMBOOT cycles).
- **AV / RTOS domain (`av-cam.bin`)**: Mapped at `0xc3431000`, with its live AV settings struct at `0xc3a025a4` (copied into `0xc3a03e34` and translated into the zoom parameter block `0xc3b64e74`).

Sony-PMCA-RE's `senser` USB service mode (`054c:0336`, entered from Mass Storage `054c:052c`) exposes `MemoryDump` read/write primitives over physical (`0x8...`) and kernel-virtual (`0xC...`) RAM without touching NAND flash.

Because `im.elf` maps the `.data` / `.rodata` pages of `libSysDef.so` and `libObj.so` directly (read-only/shared pages are not CoW-duplicated except GOT/dynamic pages), writing to the resolved physical page frames takes effect immediately in the running `im.elf` process.

### Why Entering USB Mass Storage Automatically Solves Active-Table Staleness
`libMWF.so` maintains a live active inhibit bitmap (`DefInh::sm_refTbl` is the static reference table; `libMWF.so` ORs/rebuilds the active table whenever shooting factors toggle). Entering USB Mass Storage mode automatically deactivates shooting-mode factor `0x644` (`RAW+JPEG`). When USB is unplugged and the camera returns to shooting mode, `libMWF.so` re-activates `0x644` against the patched `sm_refTbl`, so the cleared bits take effect cleanly on the first unplug.

---

## 2. The Three-Layer Gate

### Layer 1: `libSysDef.so` Static Inhibit Table (`DefInh::sm_refTbl`)
- Table base: file offset `0x120f0` (`.data` VA bias `+0x8000`).
- Layout: `0x441` features × `0x47` 32-bit words per feature (`feature_id * 0x47 + factor_id // 32`).
- Still-camera factor mapper (`libObj.so:0x9298b1`, Thumb):
  - `JPEG` (`0xbd`) → factor `0`
  - `RAW` (`0xbe`) → factor `0x643` (word index `0x32`, bit `3` = `0x08`)
  - `RAW+JPEG` (`0xbf`) → factor `0x644` (word index `0x32`, bit `4` = `0x10`)

Clearing ONLY bit `4` (`0x10`) in word `0x32` removes the `RAW+JPEG` gate while keeping pure `RAW` (`0x08`) and all other unrelated factors intact.

### Layer 2: `libObj.so` `ObjCamera` Parameter Conflict Engine (`fn3` / `fn4` / `fn5`)
`libObj.so:0x922b54` installs five helper functions, including:
- `fn3` (`0x93a719`): returns parent parameter list for a parameter ID.
- `fn4` (`0x93074d`): returns child parameter list for a parameter ID.
- `fn5` (`0x98c9d1`): evaluates `(parent_id, parent_val, child_id, child_val)` conflict actions.

For `parent = 0x957b` (`STILL_FILE_FORMAT`) = `0xbf` (`RAW+JPEG`):
- `fn5(0x957b, 0xbf, 0x9798 [DIRECT_SMART_EZOOM_MODE], 0x2d9/0x2da)` → forces `0x2db` (OFF).
- `fn5(0x957b, 0xbf, 0x9754 [EZOOM_MODE], ...)` → forces `0x279` (OFF).
- `fn5(0x957b, 0xbf, 0x9533 [EZOOM_TYPE], ...)` → forces `0x5a` (OFF).

Replacing the `0x957b` / child entries in the `.rodata` arrays returned by `fn3` and `fn4` with a duplicate of slot 0 (`0xa00d` for `fn3`, `0x957a` for `fn4`) removes these 3 edges without changing array lengths or executable code.

### Layer 3: `av-cam.bin` Live-View & Capture Zoom Engine (`0xc3799ca2`)
- Pressing the Smart Teleconverter button triggers:
  1. `0x7612` (`SequenceSetDirectSmartEzoomMode` @ `0x9c26fc`) → AV command **`0x40b9`** (writes ratio `100` / `140` / `200` to `0xc3a029ac`, increments counter `0xc3a029b0`).
  2. `ExeDirectZoom` (`0x411f80`) → `0x751a` (`SequenceSetEZoom` @ `0x9c3d10`) with `0x9533 = 0x5d` (Smart Zoom) and `0x9534 = 140/200` → AV command **`0x4015`** (writes `(3, 1, 40)` or `(3, 2, 0)` to `0xc3a02960` / `0xc3a02964` / `0xc3a02965`).
- Inside `av-cam.bin`:
  - `0xc35ff8d8` copies `0x4015` (`+0x3bc/+0x3c0`) and `0x40b9` (`+0x408/+0x40c`) from `0xc3a03e34` into `0xc3b64e74` (`+0x18/+0x1c/+0x1d` and `+0x7c/+0x80`).
  - `0xc3799ca2` computes the target zoom from `0x40b9` (`0xc379afc8`), and computes the **maximum allowed zoom** (`[r4 + 0x4c]`) from `0x4015` (`0xc368d664` + `0xc368d6ee` + `0xc3799e88`).
  - When `0x4015` was still blocked at `(0, 1, 0)`, max zoom was clamped to `0x10000` (`1.0×`), so `0x40b9` displayed `1.4×`/`2×` on the OSD without zooming live view or capture.
  - Once `0x9754` / `0x9533` and `libSysDef.so` `0x157..0x15b` / `0x2dd` / `0x384` are unblocked, `ExeDirectZoom` sends `0x4015 (3, 1, 40)` / `(3, 2, 0)`, lifting the clamp to `1.4×` / `2.0×`. No patches to `av-cam.bin` are required.

---

## 3. Complete 15-Word Pure-Data Patch Table

| # | Module | File Offset | Virtual Address | Stock | Patched | Role |
|---:|---|---:|---:|---:|---:|---|
| 1 | `libSysDef.so` | `0x029E3C` | `0x41BF9E3C` | `0x00000038` | `0x00000028` | `feat 0x157` EZoom common gate (clear `0x644`) |
| 2 | `libSysDef.so` | `0x02A074` | `0x41BFA074` | `0x00000018` | `0x00000008` | `feat 0x159` Clear Image Zoom `0x5b` (clear `0x644`) |
| 3 | `libSysDef.so` | `0x02A190` | `0x41BFA190` | `0x00000018` | `0x00000008` | `feat 0x15a` Digital Zoom `0x5c` (clear `0x644`) |
| 4 | `libSysDef.so` | `0x02A2AC` | `0x41BFA2AC` | `0x00000018` | `0x00000008` | `feat 0x15b` Smart Zoom `0x5d` (clear `0x644`) |
| 5 | `libSysDef.so` | `0x044EE4` | `0x41C14EE4` | `0x00009818` | `0x00009808` | `feat 0x2dd` EZoom UI gate (clear `0x644`) |
| 6 | `libSysDef.so` | `0x050828` | `0x41C20828` | `0x00800018` | `0x00800008` | `feat 0x384` EZoom mode `0x9754` (clear `0x644`) |
| 7 | `libSysDef.so` | `0x050ED0` | `0x41C20ED0` | `0x00800018` | `0x00800008` | `feat 0x38a` Smart Teleconverter gate (clear `0x644`) |
| 8 | `libSysDef.so` | `0x05C930` | `0x41C2C930` | `0x00800018` | `0x00800008` | `feat 0x432` Smart Teleconverter `1.4×` (clear `0x644`) |
| 9 | `libSysDef.so` | `0x05CA4C` | `0x41C2CA4C` | `0x00800018` | `0x00800008` | `feat 0x433` Smart Teleconverter `2.0×` (clear `0x644`) |
| 10 | `libObj.so` | `0xCF6C5C` | `0x40D3AC5C` | `0x0000957B` | `0x0000A00D` | `fn3(0x9798)` unlink parent `0x957b` |
| 11 | `libObj.so` | `0xCF3B00` | `0x40D37B00` | `0x00009798` | `0x0000957A` | `fn4(0x957b)` unlink child `0x9798` |
| 12 | `libObj.so` | `0xCF6B1C` | `0x40D3AB1C` | `0x0000957B` | `0x0000A00D` | `fn3(0x9754)` unlink parent `0x957b` |
| 13 | `libObj.so` | `0xCF3AF4` | `0x40D37AF4` | `0x00009754` | `0x0000957A` | `fn4(0x957b)` unlink child `0x9754` |
| 14 | `libObj.so` | `0xCF6CF8` | `0x40D3ACF8` | `0x0000957B` | `0x0000A00D` | `fn3(0x9533)` unlink parent `0x957b` |
| 15 | `libObj.so` | `0xCF3B04` | `0x40D37B04` | `0x00009533` | `0x0000957A` | `fn4(0x957b)` unlink child `0x9533` |
