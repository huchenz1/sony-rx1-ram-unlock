# sony-rx1-ram-unlock

**初代 Sony DSC-RX1（固件 `1.00`）纯 RAM 解锁 `RAW+JPEG` 模式下的智能远摄（`1.4×` / `2×`）。**

[English README (README.md)](README.md) · [技术原理与地址表 (docs/TECHNICAL.md)](docs/TECHNICAL.md)

---

## 项目简介

原厂 Sony DSC-RX1（固件 `1.00`）在拍摄画质设为 `RAW` 或 `RAW+JPEG` 时，会禁用机身自带的**智能远摄变焦（Smart Teleconverter，`1.4×` ≈50mm / `2×` ≈70mm）**。

由于索尼从未公开发布初代 RX1 的官方固件升级包（没有刷坏后的救砖渠道），直接改写 NAND 闪存存在极高变砖风险。本工具采用**100% 纯易失 RAM 补丁方案**：

- **零闪存写入**：全程不触碰任何闪存分区。
- **零可执行代码修改**：仅修改 `libSysDef.so`（`.data`）与 `libObj.so`（`.rodata`）中的 **15 个纯数据 32-bit 字**。
- **100% 可逆**：拔掉电池约 10 秒（或运行 `--restore`）即可完全恢复原厂状态。
- **免固件文件自校验**：通过 `im.elf` 实时 ARM L1/L2 页表动态解析物理地址，并在写入前对全部 7 个涉及的 4 KiB 物理内存页进行**全页掩码 SHA-256 校验**——任何字节不匹配都会立即中止，零误写风险。
- **保留纯 RAW 原厂限制**：仅清除 `RAW+JPEG` 抑制位（`0x644`），纯 `RAW`（`0x643`）保持原厂行为。

> **免责声明**：本工具仅适用于 **Sony DSC-RX1 固件 1.00**。如果机身固件版本或内存布局不匹配，脚本会在校验阶段自动终止且不写入任何字节。使用风险自负。

---

## 环境准备

1. **相机设置**（Sony DSC-RX1，固件 `1.00`）：
   - **菜单 → 设置 → USB 连接** 设为 **大容量存储（Mass Storage）**。
   - 在快捷键设置中将某个自定义按键（如 `C` 键或 `AEL`）设为**智能远摄变焦**。
   - 将影像质量设为 **`RAW & JPEG`**。
2. **电脑环境**（macOS / Linux / Windows）：Python 3.9+、`libusb`、`pyusb`。
3. 下载 **[Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE)**：
   ```bash
   git clone https://github.com/ma1co/Sony-PMCA-RE
   pip install -r requirements.txt
   ```

---

## 快速上手

1. 相机设为 **`RAW & JPEG`** 并保持开机，通过 USB 连接到电脑。
2. **（可选）干跑校验（只读，不写入任何数据）**：
   ```bash
   sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --dry-run
   ```
   > **提示（macOS）**：使用 `libusb` 需要 `sudo`。每次退出服务模式后若要执行下一次命令，需**保持相机开机并拔插一次 USB 线**让 macOS 重新枚举设备。
3. **写入纯 RAM 补丁**：
   ```bash
   sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply
   ```
4. 看到 `SUCCESS: all 15 words verified (apply)` 后，**保持相机开机直接拔掉 USB 线**。
5. 在 `RAW+JPEG` 模式下按智能远摄快捷键，左下角即可切换 `1.4×` / `2×` 且实时取景画面同步放大！

### 恢复原厂状态
- **物理恢复**：关闭相机并**拔掉电池约 10 秒**。
- **软件恢复**：插上 USB 运行：
  ```bash
  sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --restore
  ```

---

## 实现原理（简述）

在初代 RX1 上，想在 `RAW+JPEG` 下真正触发实时取景缩放与 JPEG 裁切，需要同时解开应用层的两道纯数据封锁，让 `libObj.so` 同时发出 `av-cam.bin` 所需的 `0x40b9` 与 `0x4015` 两条命令：

1. **`libSysDef.so`（`DefInh::sm_refTbl`，9 个字）**：清除智能远摄（`0x38a`/`0x432`/`0x433`）及电子变焦 EZoom（`0x157`/`0x159`/`0x15a`/`0x15b`/`0x2dd`/`0x384`）上的 `0x644`（`RAW+JPEG`）抑制位。
2. **`libObj.so`（`ObjCamera` 参数冲突表 `fn3`/`fn4`，6 个字）**：解除 `0x957b`（`STILL_FILE_FORMAT`）对 `0x9798`（`DIRECT_SMART_EZOOM_MODE`）、`0x9754`（`EZOOM_MODE`）和 `0x9533`（`EZOOM_TYPE`）的强制覆写。
3. **`av-cam.bin`（`0xc3799ca2` 缩放引擎，0 修改）**：`av-cam.bin` 会用 `0x4015`（`mode=3`, `1.40×`/`2.00×`）计算允许的最大缩放上限，再对 `0x40b9` 的目标倍率进行钳位；其内部本身并无 `still_format` 限制，因此只要 `ExeDirectZoom`（`0x751a` → `0x4015`）不再被 `libObj.so` 拦截，实时取景与拍摄裁切即原生生效。

详细逆向分析与完整 15 字偏移表见 [docs/TECHNICAL.md](docs/TECHNICAL.md)。

---

## 实拍画幅验证脚本

用固定机位连拍 3 张 `RAW+JPEG`（关 / `1.4×` / `2×`）后，可运行 `verify_framing.py` 验证 **ARW 是否保持 35mm 全画幅（`6018×4024` 可见 Bayer）** 以及 **JPEG 是否为精确中心裁切**：

```bash
pip install rawpy Pillow numpy
python3 verify_framing.py --dir /Volumes/Untitled/DCIM/101MSDCF --control DSC00001 --targets DSC00002 DSC00003
```

---

## 后续路线图（Roadmap）

基于对 RX1 1.00 本地固件的进一步调研，后续可基于同样安全的纯 RAM 方式探索：
- **RAW+JPEG 单帧照片效果解锁**（高反差黑白、复古照片、玩具相机、流行色彩等）。
- **自定义胶片色彩科学（类 FL2 / 经典负片风格）**：直接读写常驻在 AV RAM 中的 17 组 3×3 Q10 色彩矩阵（`0xc3a0709c` / `0xc3a08d9c`）、4 组 1280B 硬件 3D-LUT 槽位（`0xc3a0799c`–`0xc3a0889c`）与 10-bit 伽马曲线（`0xc3a0a564`）。
- **自定义对焦峰值（Peaking）高亮颜色**。

## 致谢与许可

感谢 [Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE) 与索尼相机逆向社区。本项目采用 [MIT License](LICENSE) 开源。
