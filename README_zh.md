# sony-rx1-ram-unlock

**初代 Sony DSC-RX1（固件 `1.00`）纯 RAM 功能解锁、α7 V 实测拟合 `FL / FL2 / FL3` 硬件胶片色彩管线与机内菜单改名工具。**

[English README (README.md)](README.md) · [技术原理与地址表 (docs/TECHNICAL.md)](docs/TECHNICAL.md)

---

## 真机实测已验证功能（100% 纯易失 RAM，零闪存写入）

由于索尼从未发布初代 DSC-RX1 的官方固件升级/救砖包，直接改写 NAND 闪存存在极高硬砖风险。本工具全程仅通过 `Sony-PMCA-RE` `senser` `MemoryDump` 修改易失 RAM：

- **零闪存写入**：全程不触碰任何 NAND 分区。
- **零可执行代码修改**：仅修改纯数据配置表、AV RAM 色彩矩阵/色相饱和度表与可选 UTF-8 界面字符串。
- **100% 可逆**：拔掉电池约 10 秒（或运行 `--restore`）即完全复原为原厂固件。
- **免索尼固件文件自校验**：通过 `im.elf` 实时 ARM L1/L2 页表动态解析物理地址，并在写入前对每个涉及的 4 KiB 物理页与 1536 字节 AV RAM 色彩表做精确掩码 SHA-256 校验，任何字节不符即零写入中止。

### 1. `RAW+JPEG` 纯数据功能解锁（`--feature`，共 35 字）
- **`teleconverter`**（12 字）：`RAW+JPEG` 下解锁 **智能远摄变焦（`1.4×` / `2×`）**，实时取景同步放大，ARW 保持全画幅 24MP。
- **`ciz`**（+6 字）：`RAW+JPEG` 下解锁 **清晰影像缩放（`1.0×–2.0×` 35–70mm 无级）** 与 **数码变焦（`4×`）**，并打通机身自定义 **`变焦（Zoom）`** 快捷键（含 `feat 0x402` 预检门禁）。
- **`picture-effect`**（14 字）：`RAW+JPEG` 下解锁全部 **11 种单帧照片效果**（玩具相机、流行色彩、色调分离、复古照片、柔和高调、局部彩色、高反差黑白、柔焦、微缩景观、水彩画、插画）；多帧合成的 **HDR 绘画（`0x383`）** 与 **丰富色调黑白（`0x384`）** 保持安全锁定，纯 `RAW`（`0x643`）保持原厂行为。*（`picture-effect-core` 仅开启 9 种 DMM-`0x01` 核心单帧效果。）*
- **`soft-skin`**（3 字）：`RAW+JPEG` 下解锁 **美肤效果**。

### 2. 硬件 ISP 胶片色彩管线（`--color`，AV RAM `0x00030001` / `0x00030008`）
替换最多 3 个 100% 独占隔离的冷门创意风格槽位（**黄昏 / 红叶 / 轻淡**），绝不波及标准、生动、肖像、中性、风景、黑白等常用风格；3×3 色彩矩阵无缓存，拔掉 USB 实时取景与直出 JPEG 立刻生效：

- **`--color fl-trio`**：基于 [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) 逐位复现的真实索尼 **α7 V** `ST / FL / FL2 / FL3` 64×64×64 3D-LUT（相对 Imaging Edge Edit 4.0 全图 MAE 仅 `0.08/255`），联合优化 RX1 硬件全部 14 个自由度（**3×3 Q10 色彩矩阵**，每行和严格 `=1024` 零灰阶偏色 + **8 参数四象限 `ZcTaskRGB2YCC` 色相剪切与饱和度增益**），最小化 CIEDE2000 感知色差：

| 创意外观 | 独占 RX1 槽位 | 原厂 ST vs 真 α7 V（24色卡 / 1200色域 ΔE2000） | 实测拟合 v2（24色卡 / 1200色域 ΔE2000） | 推荐机内槽位微调 |
|---|---|---:|---:|---|
| **`FL`（`fl-v2`）** | 黄昏（Sunset） | `5.89` / `9.33` | **`2.90` / `4.16`** | 对比度 `+1..+2`、锐度 `-1`、DRO `Lv2..Lv3` |
| **`FL2`（`fl2-v2`）** | 红叶（Autumn） | `5.25` / `8.73` | **`2.84` / `3.27`** | 对比度 `-1..0`、锐度 `-1`、DRO `Lv3..Lv4` |
| **`FL3`（`fl3-v2`）** | 轻淡（Light） | `6.54` / `8.87` | **`2.92` / `2.93`** | 对比度 `-1..-2`、锐度 `-1`、DRO `Lv4..Lv5` |

- 另内置 **`smoke-test`**（0.1 秒 RGB 置换验证）与 **`bw-red25a`**（Tri-X / Red 25A 光学红镜黑白：75% R + 22% G + 3% B）。

### 3. 机内简体中文菜单实时改名（`--rename-fl`）
通过 `im.elf` 页表动态定位 `string_simplifiedchinese.uxc` 的 `+0x2000` 与 `+0x3000` 页并校验 4 KiB 掩码 SHA-256，在 RAM 中原地将菜单文字 **`黄昏` → `FL`**、**`红叶` → `FL2`**、**`轻淡` → `FL3`**！

> **免责声明**：本工具仅适用于 **Sony DSC-RX1 固件 1.00**。任何页表、ELF 头或 SHA-256 校验不匹配都会立即零写入中止。使用风险自负。

---

## 快速上手

前提：相机设为 **USB 连接 = 大容量存储（Mass Storage）**、**影像质量 = `RAW & JPEG`**，电脑已安装 Python 3.9+、`libusb`、`pyusb` 并下载 [Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE)。

```bash
# 1. 一键开启全部 RAW+JPEG 功能解锁（智能远摄 + 清晰影像缩放/数码变焦 + 单帧照片效果 + 美肤）
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature all

# 2. 一次插线全套到位：35 字功能解锁 + α7 V 拟合 FL/FL2/FL3 三件套 + 机内中文菜单改名
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature all --color fl-trio --rename-fl

# 3. 自由组合色彩槽位（如红叶=FL2、轻淡=红镜黑白）
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature none --color autumn=fl2-v2,light=bw-red25a

# 4. 只读状态检查
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --status --feature all --color status --color-slot all --rename-fl

# 5. 一键软件恢复原厂（或直接拔电池约 10 秒）
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --restore --feature all --color restore --color-slot all --rename-fl
```

> **macOS 提示**：`libusb` 需要 `sudo`；每次退出服务模式后如需运行下一条命令，请**保持相机开机并拔插一次 USB 线**。

---

## 致谢与许可

- 感谢 [ma1co/Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE) 提供索尼 `senser` 服务模式协议。
- 感谢 [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) 开源逐位复现的索尼 α7 V `ST / FL / FL2 / FL3` 创意外观 LUT 与 `ZcTaskRGB2YCC` 管线文档。
- 本项目采用 [MIT License](LICENSE) 开源。
