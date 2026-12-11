# sony-rx1-ram-unlock

**RAM-only Smart Teleconverter (`1.4×` / `2×`) unlock in `RAW+JPEG` mode for the original Sony DSC-RX1 (firmware `1.00`).**

[中文说明 (README_zh.md)](README_zh.md) · [Technical Architecture (docs/TECHNICAL.md)](docs/TECHNICAL.md)

---

## Why?

On stock Sony DSC-RX1 firmware (`1.00`), the built-in **Smart Teleconverter** (`1.4×` ~50mm / `2×` ~70mm digital crop with live-view zoom) is disabled whenever **Quality** is set to `RAW` or `RAW+JPEG`.

Because Sony never released a public firmware update package for the original DSC-RX1 (no official recovery path exists for flash modifications), modifying NAND flash carries unacceptable brick risk.

**`sony-rx1-ram-unlock` solves this completely in volatile RAM:**
- **Zero flash writes** — NAND flash is never touched.
- **Zero executable code patched** — modifies only **15 pure-data 32-bit words** across `libSysDef.so` (`.data`) and `libObj.so` (`.rodata`).
- **100% reversible** — pull the battery for ~10 seconds (or run `--restore`) to return to 100% stock behavior.
- **Self-verifying without Sony binaries** — walks `im.elf`'s live ARM L1/L2 page table and validates all 7 touched 4 KiB physical pages against exact masked SHA-256 fingerprints before writing a single byte.
- **Pure `RAW` mode stays stock** — only the `RAW+JPEG` inhibit factor (`0x644`) and conflict links are cleared; pure `RAW` (`0x643`) remains untouched.

> **Disclaimer:** Use at your own risk. Tested on Sony DSC-RX1 firmware `1.00` only. The script will automatically abort without writing if your camera's ELF headers or any of the 7 target 4 KiB RAM pages do not match DSC-RX1 v1.00 byte-for-byte.

---

## Prerequisites

1. **Camera**: Sony DSC-RX1 running firmware **`1.00`**.
   - Set **Menu → Setup → USB Connection** to **Mass Storage**.
   - Assign **Smart Teleconverter** to a custom button (e.g. `C` button or `AEL`) in the camera menu.
   - Set **Quality** to **`RAW & JPEG`**.
2. **Host PC** (macOS / Linux / Windows) with Python 3.9+, `libusb`, and `pyusb`.
3. **[Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE)** (for `senser` `MemoryDump` USB protocol):
   ```bash
   git clone https://github.com/ma1co/Sony-PMCA-RE
   pip install -r requirements.txt
   ```

---

## Quick Start

1. Power on the RX1 in **`RAW & JPEG`** mode and connect it via USB (Mass Storage).
2. **(Optional) Read-only status / dry-run check**:
   ```bash
   sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --dry-run
   ```
   *(On macOS, `sudo` is required for `libusb`. After a dry-run exits service mode, unplug and replug the USB cable once without powering off the camera before running `--apply`.)*
3. **Apply the RAM patch**:
   ```bash
   sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply
   ```
4. Once `SUCCESS: all 15 words verified (apply)` prints, **unplug the USB cable (keep the camera powered ON)**.
5. Press your Smart Teleconverter shortcut button in `RAW+JPEG` mode — the LCD indicator cycles `1.4×` / `2×` / Off with live-view zoom!

### Restoring Stock State
- **Hardware**: Remove the battery for ~10 seconds.
- **Software**: Reconnect USB and run:
  ```bash
  sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --restore
  ```

### Notes on Persistence
The RX1 uses Linux WARMBOOT/RAM retention when switched off briefly, so the RAM patch may persist across normal power-switch cycles until the battery is removed or fully drained. Removing the battery always restores 100% stock firmware.

---

## How It Works (Summary)

Enabling Smart Teleconverter in `RAW+JPEG` required bypassing **two application-side data gates** so that `libObj.so` emits both AV commands (`0x40b9` and `0x4015`) needed by `av-cam.bin`:

1. **`libSysDef.so` (`DefInh::sm_refTbl`, 9 words)**:
   Clears ONLY bit `0x644` (`RAW+JPEG`) on the UI/command inhibit features for Smart Teleconverter (`0x38a`, `0x432`, `0x433`) and EZoom (`0x157`, `0x159`, `0x15a`, `0x15b`, `0x2dd`, `0x384`). Pure `RAW` (`0x643`) stays set.
2. **`libObj.so` (`ObjCamera` conflict tables `fn3`/`fn4`, 6 words)**:
   Unlinks `0x957b` (`STILL_FILE_FORMAT`) from `0x9798` (`DIRECT_SMART_EZOOM_MODE`), `0x9754` (`EZOOM_MODE`), and `0x9533` (`EZOOM_TYPE`). Without unlinking `0x9754`/`0x9533`, `libObj.so` sends `0x40b9` (showing `1.4×`/`2×` on the LCD) while silently forcing `0x4015` (EZoom) to OFF `(0, 1, 0)`.
3. **`av-cam.bin` (`0xc3799ca2` zoom engine, 0 words needed!)**:
   `av-cam.bin` clamps the `0x40b9` target zoom against the maximum zoom derived from `0x4015` (`mode == 3`, `1.40×` / `2.00×`). Crucially, `av-cam.bin`'s zoom engine contains **no** `still_format` restriction — once `ExeDirectZoom` (`0x751a` → `0x4015`) is unblocked in `libObj.so`, live-view zoom and capture crop activate natively!

See [docs/TECHNICAL.md](docs/TECHNICAL.md) for the complete 15-word address table and reverse-engineering details.

---

## Framing Verification Tool

To verify that a single exposure produces a **full-frame 35mm ARW** (`6018×4024` visible Bayer) alongside a **centered cropped JPEG**:

```bash
pip install rawpy Pillow numpy
python3 verify_framing.py --dir /path/to/DCIM/101MSDCF --control DSC00001 --targets DSC00002 DSC00003
```

---

## Roadmap

Future RAM-only research targets identified on DSC-RX1 v1.00:
- **RAW+JPEG single-frame Picture Effects** (High Contrast Mono, Retro Photo, Toy Camera, Pop Color, Partial Color, Soft High-key) via the same `DefInh::sm_refTbl` + `libObj.so` mechanism.
- **Custom Film-Look Color Science (FL2 / Classic Chrome style)** via RX1's table-driven ISP color pipeline already resident in AV RAM:
  - 17× 3×3 Q10 RGB linear color matrices (`0xc3a0709c` / `0xc3a08d9c`)
  - 4× 1280-byte hardware 3D-LUT slots (`0xc3a0799c` – `0xc3a0889c`)
  - 10-bit tone/gamma curve (`0xc3a0a564`)
- **Custom Focus Peaking YCbCr highlight colors**.

---

## Credits & References

- [ma1co/Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE) for the Sony USB service-mode (`senser`) protocol.
- Sony camera reverse-engineering community (`OpenMemories`, `bionz-x-research`, `ArcaneLantern`).

## License

[MIT](LICENSE)
