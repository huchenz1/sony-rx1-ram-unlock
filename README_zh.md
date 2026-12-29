# sony-rx1-ram-unlock

**初代 Sony DSC-RX1（固件 `1.00`）纯 RAM 解锁 + 拔电池永久持久化（两阶段零盲飞 CoW `TPZL` & `Backup.bin`）、α7 V 实测拟合 `FL / FL2 / FL3` 硬件胶片色彩与机内菜单改名工具。**

[English README (README.md)](README.md) · [技术原理与地址表 (docs/TECHNICAL.md)](docs/TECHNICAL.md)

---

## 真机实测已验证功能（100% 纯易失 RAM，零闪存写入）

由于索尼从未发布初代 DSC-RX1 的官方固件升级/救砖包，直接改写 NAND 闪存存在极高硬砖风险。本工具全程仅通过 `Sony-PMCA-RE` `senser` `MemoryDump` 修改易失 RAM：

- **零闪存写入**：全程不触碰任何 NAND 分区。
- **零可执行代码修改**：仅修改纯数据配置表、AV RAM 色彩矩阵/色相饱和度表与可选 UTF-8 界面字符串。
- **100% 可逆**：拔掉电池约 10 秒（或运行 `--restore`）即完全复原为原厂固件。
- **免索尼固件文件自校验**：通过 `im.elf` 实时 ARM L1/L2 页表动态解析物理地址，并在写入前对每个涉及的 4 KiB 物理页与 1536 字节 AV RAM 色彩表做精确掩码 SHA-256 校验，任何字节不符即零写入中止。

### 1. `RAW+JPEG` 纯数据功能解锁（`--feature`，最多 41 字）
- **`teleconverter`**（12 字，**真机已验证**）：`RAW+JPEG` 下解锁 **智能远摄变焦（`1.4×` / `2×`）**，实时取景同步放大，ARW 保持全画幅 24MP。
- **`ciz`**（+6 字，**真机已验证**）：`RAW+JPEG` 下解锁 **清晰影像缩放（`1.0×–2.0×` 35–70mm 无级）** 与 **数码变焦（`4×`）**，并打通机身自定义 **`变焦（Zoom）`** 快捷键（含 `feat 0x402` 预检门禁）。
- **`picture-effect`**（14 字，**真机已验证**）：`RAW+JPEG` 下解锁全部 **11 种单帧照片效果**（玩具相机、流行色彩、色调分离、复古照片、柔和高调、局部彩色、高反差黑白、柔焦、微缩景观、水彩画、插画）；多帧合成的 **HDR 绘画（`0x383`）** 与 **丰富色调黑白（`0x384`）** 保持安全锁定，纯 `RAW`（`0x643`）保持原厂行为。*（`picture-effect-core` 仅开启 9 种 DMM-`0x01` 核心单帧效果。）*
- **`soft-skin`**（3 字，**真机已验证**）：`RAW+JPEG` 下解锁 **美肤效果**。
- **`auto-framing`**（+3 字，**真机已验证**）：`RAW+JPEG` 下解锁 **自动人像构图**。
- **`date-stamp`**（+3 字，**真机已验证**）：解除 `RAW+JPEG` 对机内 **日期打印** 的冲突锁定（配合 `--date-stamp ymd|mdy|dmy` 使用）。

### 2. 硬件 ISP 胶片色彩管线（`--color`，AV RAM `0x00030001` / `0x00030008`）
替换最多 3 个 100% 独占隔离的冷门创意风格槽位（**黄昏 / 红叶 / 轻淡**），绝不波及标准、生动、肖像、中性、风景、黑白等常用风格；3×3 色彩矩阵无缓存，拔掉 USB 实时取景与直出 JPEG 立刻生效：

- **`--color fl-trio`**：基于 [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) 逐位复现的真实索尼 **α7 V** `ST / FL / FL2 / FL3` 64×64×64 3D-LUT（相对 Imaging Edge Edit 4.0 全图 MAE 仅 `0.08/255`），联合优化 RX1 硬件全部 14 个自由度（**3×3 Q10 色彩矩阵**，每行和严格 `=1024` 零灰阶偏色 + **8 参数四象限 `ZcTaskRGB2YCC` 色相剪切与饱和度增益**），最小化 CIEDE2000 感知色差：

| 创意外观 | 独占 RX1 槽位 | 原厂 ST vs 真 α7 V（24色卡 / 1200色域 ΔE2000） | 实测拟合 v2（24色卡 / 1200色域 ΔE2000） | 推荐机内槽位微调 |
|---|---|---:|---:|---|
| **`FL`（`fl-v2`）** | 黄昏（Sunset） | `5.89` / `9.33` | **`2.90` / `4.16`** | 对比度 `+1..+2`、锐度 `-1`、DRO `Lv2..Lv3` |
| **`FL2`（`fl2-v2`）** | 红叶（Autumn） | `5.25` / `8.73` | **`2.84` / `3.27`** | 对比度 `-1..0`、锐度 `-1`、DRO `Lv3..Lv4` |
| **`FL3`（`fl3-v2`）** | 轻淡（Light） | `6.54` / `8.87` | **`2.92` / `2.93`** | 对比度 `-1..-2`、锐度 `-1`、DRO `Lv4..Lv5` |

- 另内置 **`smoke-test`**（0.1 秒 RGB 置换验证）与完整 **Kodak Wratten 光学滤镜黑白通道混合器套装**（复用索尼原厂零色度块）：
  - **`bw-red25a`** *（真机已验证）* — 红镜 #25A（75.0% R / 21.9% G / 3.1% B，深暗天空戏剧反差）
  - **`bw-orange21`** *（离线已验证）* — 橙镜 #21（57.5% R / 42.5% G / 0.0% B，经典街头/人像反差）
  - **`bw-yellow8`** *（离线已验证）* — 黄镜 #8 K2（34.9% R / 62.9% G / 2.2% B，日常自然黑白影调）
  - **`bw-green11`** *（离线已验证）* — 绿镜 #11 X1（17.7% R / 75.4% G / 6.9% B，植被层次与通透肤色）
- 另新增 **4 个独占隔离创意风格槽位**（`--color extra-4` 或 `--color modern-7` 一次写满 7 个槽位，且支持 `rx1_persist.py --extra-4` 路线 A 永久固化）：**`生动` → `VV2`**（`vv2-v2`）、**`中性` → `IN`**（`in-v2`）、**`清澈` → `SH`**（`sh-v2`，均基于 [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) 索尼 **α7 V** 真实 `.cube` LUT 量化拟合），以及 **`深色` → `GR+`**（`gr-pos-v2`，基于 [tokim25/gr2-positive-lightroom](https://github.com/tokim25/gr2-positive-lightroom) `GR-II-Positive.xmp` 32³ LUT 量化拟合），并在 `--rename-fl` 中同步支持对应简体中文菜单改名！

### 3. 机内简体中文菜单实时改名（`--rename-fl`，真机已验证）
通过 `im.elf` 页表动态定位 `string_simplifiedchinese.uxc` 的 `+0x2000` 与 `+0x3000` 页并校验 4 KiB 掩码 SHA-256，在 RAM 中原地将菜单文字 **`黄昏` → `FL`**、**`红叶` → `FL2`**、**`轻淡` → `FL3`**！

### 4. 隐藏原厂功能与硬件 ISP 增强（DSC-RX1 1.00 实机实测状态）

| 参数 | 状态 | 解锁功能 | 实现机制与注意事项 |
|---|---|---|---|
| **`--aspect 1:1 \| 4:3 \| 3:2 \| 16:9`** | **真机已验证** | 原生机内 **`1:1` 方画幅（`4000×4000`, 16MP）** 与 **`4:3`（`5344×4000`, 21.4MP）**，同时保留完整 24MP ARW | 动态定位 `BK2` 内存镜像（`0x01070012`）；拔掉 USB 后轻拧一次模式拨盘（如 `P↔A`）刷新取景框，随时可在菜单或 `--aspect 3:2` 切回。 |
| **`--high-iso-nr off \| low \| normal \| high`** | **真机已验证** | 真正关闭 **`High ISO NR = OFF`**（仅作用于 JPEG，不影响 ARW RAW） | 动态 `BK2` 内存（`0x01070107`）+ AV RAM `0x4019` 同步（`0x83A029E8`）。 |
| **`--bracket 0.3ev5 \| 0.5ev5 \| 0.7ev5 \| 1.0ev3 \| ...`** 与 **`--bracket-order m0p \| 0mp`** | **真机已验证** | 隐藏 **5 张 AE 包围曝光**（`0.3/0.5/0.7 EV × 5`）、**`1.0 EV × 3`** 与 **`-/0/+`** 顺序 | 动态 `BK2` 内存（`0x01070141`、`0x010700FE`）；正常关机时 `libbackup` 可能保存 `0x0107xxxx` 用户设置（可随时在菜单或 `--restore` 恢复）。 |
| **`--jpeg-quality boost \| restore`** | **真机已验证** | **直出 JPEG 画质解封（Q98–99 准无损）**，将 188B SDF 量化表减半并优化 `RetryQ` 阶梯 | 100% 易失 AV RAM（`PA 0x83B2A454`, 188B，锚定尾部 3 个 C++ 虚表）；实机确认跨拍摄常驻至拔电池。 |
| **`--date-stamp ymd \| mdy \| dmy \| off`** | **真机已验证** | 隐藏 **复古日期打印**（`YYYY/MM/DD`、`MM/DD/YYYY`、`DD/MM/YYYY`） | `BK2`（`0x010701BC` / `0x01070040`）+ AV RAM `0x406E`/`0x406F`（`PA 0x83A02A14`）双写同步；机内无菜单开关，关闭请用 `--date-stamp off`。 |
| **`--pp cine-depth \| film-portrait \| R,G,B,C,M,Y,Sat,Hue`** | *离线已验证* | 隐藏 **专业 Picture Profile 6 轴色彩深度** + 饱和度/色相（`-7..+7`） | 100% 易失 AV RAM（`PA 0x83A026F0`, 8B，锚定 `av-cam.bin` 四虚表）直驱 BIONZ 3D-LUT。 |
| **`--zebra 70..100+ \| off`** | **真机已验证** | 实时 **硬件斑马纹**（CXD4132 `0xF5045120` bit 20 硅片硬件） | 同步写入 `BK2 0x010701B8` (`ZEBRA`)、`0x010701B9` (`ZEBRA_LEVEL`, `0..7` = `70..100+`)、`0x01070354` (`ZEBRA_OUT_DISP`) + AV RAM `OtherFunctionOn[5]` / `PanelZebra` / `VPH_ZEBRA`。真机 LCD 已成功点亮实时斜向硬件斑马纹（`100+` IRE），随时可通过 `--zebra off` 关闭。 |
| **`--awb pro \| pro-warm \| white \| balanced \| ambience \| warm \| stock`** 与 **`--awb-tint m1 \| m15 \| m2 \| m3 \| m2-warm \| stock`** | **真机已验证** | **现代索尼自动白平衡 + 底层去绿标定**（**`pro`** = 自然氛围：`B_lo=0x4b/B_min=0x40` 保留约 `+3A` 暖光氛围、晴天 `0A` 准色 + **蓝天防紫保护 `B_hi=0x60/B_max=0x66`**、减半人脸 AWB、保留原厂 `R_max=0x50` 极暖防偏绿；**`pro-warm`** = 更浓郁 `+4.3A` 暖光氛围；推荐搭配 `--awb-tint m15`（`~M1.5`）去绿且暖光墙面不发粉） | 易失 AV RAM（`0x00030001`/`0x00030008` `+0x3ee..+0x3ff` + `0x00030000` `+0x1b4/+0x1bc`、`+0x1ed/+0x1f9`、`+0x330..+0x337`，不动单机标定 `0x00030002`），对取景、JPEG 与 ARW 同时生效；支持 Route A 永久固化。 |
| **`--nr-grain film \| subtle \| stock`** | **真机已验证** | **亮度/色度降噪分离（有机胶片颗粒）**（`film` = 0% 亮度油画涂抹 + 100% 硬件色度降噪，高感呈细腻黑白胶片颗粒、零红绿彩噪） | 易失 AV RAM（`0x0003001b`、`0x00030010 + 0x0C`、`0x00030013`），仅作用于 JPEG（绝不影响 ARW）；支持 Route A 永久固化。 |
| **`--sharpness-pro clean \| soft \| stock`** | **真机已验证** | **精细锐化去白边 & 高感 Coring**（`clean` 亮/暗边过冲限幅降约 42% + 11 档高 ISO Coring；`soft` 降约 58%） | 易失 AV RAM（`0x0003000e` 过冲限幅曲线 + `0x00030111` 11 档 ISO Coring），仅作用于 JPEG；支持 Route A 永久固化。 |
| **`--zoom-sharp neutral \| soft \| off \| stock`** | **真机已验证** | **数码变焦 / 清晰影像缩放 / SPICA 额外锐化控制**（`neutral` 1.00× 零额外加锐；`soft` 0.69×–0.56× 柔化去硬边；`off` 0.25×–0.00×；原生 35mm 完全不动） | 易失 AV RAM（`0x0003000f` `PA 0x83A0C5A4` SPICA 与普通变焦 `apgain_DigitalZOOM` 乘数），仅作用于 JPEG；支持 Route A 永久固化。 |
| **`--high-iso-chroma vivid \| balanced \| stock`** | **真机已验证** | **高 ISO 夜景色彩保持**（`vivid` = 高感保持 100%/93.75% 饱和度，告别原厂夜景砍 12.5%–18.75% 饱和度发灰） | 易失 AV RAM（`0x00030001`/`0x00030008` `+0x3D6..+0x3D7` & `+0x3DC..+0x3DD`）；支持 Route A 永久固化。 |
| **`--skin-protect on \| stock`** | **真机已验证** | **硬件肤色区域独立保护**（开启 `nr_sk` `sk_on=1`，背景保持胶片颗粒的同时柔和细腻肤色） | 易失 AV RAM（`0x0003001b` `+0xD3/+0xDB/+0xE3` 与 `0x00030013 +0x0B`，与 `--nr-grain film` 完全正交）；支持 Route A 永久固化。 |
| **`--cnr-edge clean \| stock`** | **真机已验证** | **色度降噪边缘保真分离**（平涂区 `_cn` 保持原厂强力去彩噪，高感边缘 `_eg` 降至 ~55%，避免高感红/肤色/霓虹灯边缘溢色发糊） | 易失 AV RAM（`0x00030018/1a/4a` `NR_CNR` `_eg` 曲线表，`attr=0x08`）；支持 Route A 永久固化。 |
| **`--lut3d rolloff \| modern \| modern-v2 \| stock`** | **真机已验证** | **硬件 `5×9×9` YCbCr 3D-LUT**（`rolloff` = S-Cinetone 高光色度滚落；`modern` = 高光滚落 + A7 IV 红润肤色 + 胶片天空/绿叶；`modern-v2` = `modern` + 35% `Y=0` 极暗部去偏色纯黑净化） | 易失 AV RAM（`0x00030004` `PA 0x83A0799C` 1280B + 脏标志 `PA 0x83AE6A98 = 1` 实时重建），对实时取景与直出 JPEG 生效；支持 Route A 永久固化。 |
| **`--tone-curve filmic`** | *已写入真机（观感待调）* | **4 条可选 10-bit 硬件胶片影调曲线**，对应机内对比度 -2/-1/+1/+2（Portra / Classic Neg / 徕卡 / S-Cinetone）+ FL3 基础伽马校准 | 易失 AV RAM（`ToneTbl_Contrast` `PA 0x8395DF96..0x83961795`、FL3 伽马 pair 7）；对比度 0 保持原厂，拔电池恢复。 |
| **`--portrait-lut classic-neg \| gr-neg \| classic-chrome \| stock`** | *已验证（`SCN → 人像`生效）* | **SCN 人像模式独占第二张硬件 5x9x9 3D-LUT**（富士 Classic Negative / 理光 GR Negative / Classic Chrome）；若需在 P/A/S/M 创意风格「肖像」下使用富士 Classic Negative，请用 `--color portrait=classic-neg`（CC24 色度 ΔE2000 `6.36 → 2.56`） | `0x00030006`（`PA 0x83A0839C`）+ 选择字节 `+0x2F1 = 0x02`（`av-cam.bin:0xc35f4f22` 仅在 `SCN → 人像` / 智能自动人脸模式读取）；支持路线 A 固化。 |
| **`--bw-leica on`** | *已写入真机（观感待调）* | **徕卡 Monochrom 风格黑白 S 曲线**，作用于独立的黑白基础伽马 | 易失 AV RAM（黑白伽马 pair 4）；不影响彩色风格。 |
| **`--iso-auto-min-ss 1/60..1/500 \| stock`** | *离线已验证* | **`A` 档 `ISO Auto 最低快门速度`**（RX1R II / A7 III / A7C II 同款：可选 `1/125s`、`1/250s` 等替代原厂 `1/80s`） | 100% 纯数据易失 AV RAM（`Psenzu` `table1[1]` `PA 0x8397E9EA` 仅 8B）；ISO 顶到上限后自动平滑降快门保曝光。 |
| **`--p-line wide \| street \| stock`** | *离线已验证* | **`P` 档现代大光圈扫街程序线**（`wide` = `f/2.0 + 1/125s`；`street` = `f/2.0 + 1/250s`，告别原厂死守 `f/4.0` 飙高感） | 100% 纯数据易失 AV RAM（`Psenzu` `table1[0]` `PA 0x8397E920`, 202B）；严格遵守镜间快门安全上限（`f/2 ≤ 1/2000s`、`f/4 ≤ 1/3200s`、`f/5.6+ ≤ 1/4000s`）。 |
| **`--rec-limit off \| stock`** | **真机已验证** | **解除 29 分 50 秒单段录像限制**（`00:29:50` → `13:01:00`） | 动态 `BK2` 内存（`0x003c0373/74/75`, `attr=0x00`，与 OpenMemories-Tweak 键位一致）；支持 `rx1_persist.py` 路线 A 永久固化。 |
| **`--video-bitrate boost \| high \| restore`** | **真机已验证** | **H.264 视频码率解锁**（`boost`：AVCHD PS 36M / FX 32M / MP4 20M；`high`：PS 42M / FX 38M / MP4 26M） | 100% 纯数据易失 AV RAM（`AVCHD PQ` `PA 0x838F3A2C`、`MP4 PQ` `PA 0x838F3B28`、`MP4 FR` `PA 0x838F3D68`），同步匹配 HRD NAL/CPB 缓冲区参数。 |

> **免责声明**：本工具仅适用于 **Sony DSC-RX1 固件 1.00**。任何页表、ELF 头或 SHA-256 校验不匹配都会立即零写入中止。使用风险自负。

---

## 快速上手

前提：相机设为 **USB 连接 = 大容量存储（Mass Storage）**、**影像质量 = `RAW & JPEG`**，电脑已安装 Python 3.9+、`libusb`、`pyusb` 并下载 [Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE)。

```bash
# 1. 一键开启全部 RAW+JPEG 功能解锁（智能远摄 + 清晰影像缩放/数码变焦 + 单帧照片效果 + 美肤）
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature all

# 2. 一次插线全套到位：35 字功能解锁 + α7 V 拟合 FL/FL2/FL3 三件套 + 机内中文菜单改名
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature all --color fl-trio --rename-fl

# 3. 自由组合色彩槽位（如红叶=FL2、轻淡=Wratten #21 橙镜黑白）
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature none --color autumn=fl2-v2,light=bw-orange21

# 4. 扫街增强组合：1:1 方画幅 + 高感降噪真关 + Q98 直出画质 + 硬件 100+ 斑马纹 + 复古日期打印
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --apply --feature none \
  --aspect 1:1 --high-iso-nr off --jpeg-quality boost --zebra 100+ --date-stamp ymd

# 5. 全模块只读状态检查
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --status --feature all \
  --color status --color-slot all --rename-fl --aspect status --high-iso-nr status \
  --bracket status --bracket-order status --jpeg-quality status --pp status --zebra status --date-stamp status

# 6. 一键软件恢复原厂（易失 RAM 也可拔电池约 10 秒复原；画幅/降噪/包围可在菜单或本命令重置）
sudo python3 rx1_ram_unlock.py --pmca-dir ./Sony-PMCA-RE --restore --feature all \
  --color restore --color-slot all --rename-fl --aspect 1:1 --high-iso-nr off \
  --bracket 0.7ev5 --bracket-order m0p --jpeg-quality restore --pp restore --zebra off --date-stamp off
```

> **macOS 提示**：`libusb` 需要 `sudo`；每次退出服务模式后如需运行下一条命令，请**保持相机开机并拔插一次 USB 线**。

---

## 拔电池永久持久化（`rx1_persist.py` — 已真机实测拔电池不复原！）

如果你希望解锁功能与 `FL / FL2 / FL3` 色彩**脱离电脑、关机换电池永久保留**，`rx1_persist.py` 提供两套已真机验证的持久化路线（基于 `Sony-PMCA-RE` `UpdaterShell`）：

### 路线 A — 仅写 `Backup.bin`（胶片色彩 / AWB 白平衡 / 录像无限制，极低风险）
通过索尼官方内核 `Backup_write` + `Backup_sync_all` 写入未保护的 `Backup.bin`（`0x00030000`、`0x00030001`、`0x00030008`、`0x003c0373/74/75`），**全程不触碰 `nflasha8` 或 `WBI1`**：
```bash
# 永久固化 α7 V 拟合 FL / FL2 / FL3 (v2) 胶片色彩：
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --driver auto --backup-colors-only --apply

# 永久固化现代索尼 AWB 氛围优先 + M2 去绿 + 13 小时无录像限制 + 胶片颗粒/去白边锐化/3D-LUT（完整保留 FL/FL2/FL3 色彩，写入前自动备份原表）：
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --driver auto \
  --awb ambience --awb-tint m2 --rec-limit off --nr-grain film --sharpness-pro clean --lut3d modern \
  --apply --backup-dir ./backup_orig

# 随时一键还原原厂色彩或原厂 AWB/录像限制：
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --driver auto --backup-colors-only --restore
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --driver auto --awb stock --awb-tint stock --rec-limit stock --restore
```

### 路线 C — 全套拔电池永久化（`--stage` → `--verify-and-activate`，已真机实测通过！）
将 **全部 39 字机内带开关的 `RAW+JPEG` 解锁**（智能远摄、清晰影像缩放 2× / 数码变焦 4× 含变焦快捷键、11 种单帧照片效果、美肤、自动人像构图）、**简体中文 `FL / FL2 / FL3` 菜单改名** 与 **`FL / FL2 / FL3 (v2)` 色彩** 彻底永久固化，采用 **「Append-Only CoW `TPZL` 两阶段零盲飞」** 架构：

- **原厂 31.25 MB `nflasha8` 数据（`0x00002000..0x01DCCD60`）一字节不动！**
- **阶段 1（`--stage`）**：只把改动的 6 个 64 KiB `TPZL` 块（145.5 KiB，补齐 2×128 KiB 擦除块）追加到 `0x01E00000` 空白 `0xFF` 区，翻转第 0 块（128 KiB）TOC 并 MD5 回读校验，然后置位 `/setting/updater/mode` 让 `Loader2.bin` **直接重启回全新 `nflasha1` 升级模式（绝不盲启主系统）**。
- **阶段 2（`--verify-and-activate`）**：全新 `nflasha1` 内核调用 **CXD4132 真机硬件 LZ77 引擎**现场只读挂载 `/dev/dnflasha8`，对 **全部 14 个文件**（3 个改动文件 + 6 个同块邻接文件 + `im.elf` + `bootin.elf`）逐一核验 MD5；任何一项不符立刻自动写回第 0 块原厂 TOC（0 变砖）；只有 14/14 全部命中后，才按索尼原厂 `__wbi_drop()` 清零 `/dev/nflasha5` 第 0 扇区 512 字节并退出冷启动。
- **0.2 秒一键还原原厂（`--restore`）**：写回原厂第 0 块 128 KiB TOC + 恢复原厂 `Backup.bin` + 清 `WBI1`，逐字节回到出厂固件。

```bash
# 0. 离线 62 MB TPZL 全解码 + 14 文件 MD5 + 秒级回滚自检（无需插相机）
python3 rx1_persist.py --offline-check --nflasha8 /path/to/your_backup/nflasha8

# 1. 纯只读真机体检（可选 --dump-bootloader 导出 EXBL 引导程序）
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --probe --nflasha8 /path/to/your_backup/nflasha8

# 2. 阶段 1：写入 CoW 块与第 0 块 TOC，并直接重启回全新 nflasha1
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --stage --nflasha8 /path/to/your_backup/nflasha8 --i-understand-no-button-recovery

# 3. 阶段 2：在全新 nflasha1 里真机硬件挂载校验全部 14 文件 MD5，通过后清 WBI1 放行冷启动
sudo python3 rx1_persist.py --pmca-dir ./Sony-PMCA-RE --verify-and-activate --nflasha8 /path/to/your_backup/nflasha8 --i-understand-no-button-recovery

# 4. 冷启动进取景画面后，用电源拨杆正常关机一次（等卡灯灭后多等 5 秒），让相机重建新 WBI1；之后拔电池永不复原！
```

> **Bootloader 安全警示**：反编译 DSC-RX1 v1.00 `EXBL` `Loader2.bin`（Ver 31.32.00）已证实初代 RX1 **没有任何物理按键组合可强进升级模式**（`boot_is_updater` 只认主板硬件引脚寄存器 `0xF3060000` 和 `/setting/updater/mode`）。执行 `--stage` / `--verify-and-activate` 前务必保证电量 > 50%、USB 连接稳固，风险自负。

---

## 色彩与画质优化参考来源说明

为了完全透明地说明本项目各项色彩与画质调优的依据：

1. **基于真实开源社区 LUT 数据与公开传递函数做量化拟合的**：
   - **`FL / FL2 / FL3 / VV2 / IN / SH`（`v2`）**：参考 GitHub 开源项目 [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) 里的索尼 **α7 V** 原厂 `ST / FL / FL2 / FL3 / VV2 / IN / SH` 64×64×64 3D-LUT。经反编译 `av-cam.bin:0x3558cc` 确认 RX1 使用与 α7 V 相同的 4 象限 `ZcTaskRGB2YCC` 引擎后，以 RX1 原厂 `Standard` 为基准反演，在 24 色 Macbeth 色卡 + 1200 色域采样点上做 CIEDE2000 最小化联合优化（其中 `VV2 / IN / SH` 采用色度解耦 `kL=3.0` CIEDE2000 拟合）。
   - **`GR+`（`gr-pos-v2`）**：解码 [tokim25/gr2-positive-lightroom](https://github.com/tokim25/gr2-positive-lightroom) 的 `GR-II-Positive.xmp`（源自 `ahonn/GRKit` 的理光 GR II 正片 32³ RGB LUT），以 RX1 原厂 `Standard` 为基准做 CIEDE2000 量化拟合（CC24 色度 ΔE2000 `4.15 → 2.81`，1200 色域 `6.62 → 4.02`，矩阵行和严格 `= 1024`）。
   - **肖像独立第二张硬件 `5×9×9` 3D-LUT（`classic-neg` 与 `classic-chrome`，`v2`）**：基于 [abpy/FujifilmCameraProfiles](https://github.com/abpy/FujifilmCameraProfiles) 的 `classic neg_sRGB.cube` 与 `classic chrome_sRGB.cube` 做相对 `provia_sRGB.cube` 的差分映射（经 Provia 逆灰阶曲线消除线性→sRGB 基础提亮），在严格保持灰阶零偏色（`ΔCb = ΔCr = 0`）的同时保留真实富士 S 曲线（`classic-neg` 灰阶 `ΔY = [0, -12, +12, +24, 0]`，`classic-chrome` `[0, -7, +3, +6, 0]`）。
   - **硬件 10-bit 电影感影调曲线（`--tone-curve filmic`，1024 点 `ToneTbl_Contrast`）**：
     - `Contrast -2`：**Sony S-Cinetone** 官方白皮书三段式传递函数（Matt Roberts / [colour-science/colour#978](https://github.com/colour-science/colour/issues/978)，0–100% 漫反射率归一化）。
     - `Contrast -1`：**Fuji Classic Chrome** 实测 1D 灰阶曲线（`abpy/FujifilmCameraProfiles` 相对 Provia）。
     - `Contrast +1`：**Fuji Classic Negative** 实测 1D 灰阶曲线（`abpy/FujifilmCameraProfiles` 相对 Provia）。
     - `Contrast +2`：**Kodak Vision3 250D / 2383** 电影印片 1D 曲线（[sjclijie/grmod-origin-luts](https://github.com/sjclijie/grmod-origin-luts)）。
2. **基于 RX1 自身固件逆向 + 现代色彩科学工程建模的** *（并非从其他相机固件二进制提取）*：
   - **肖像 `gr-neg` 与 `--bw-leica`**：锚定 RX1 原厂色彩表与黑白 Gamma 曲线，在 RX1 `5×9×9` YCbCr 3D-LUT 与 10-bit 曲线空间中数学解析构建。
   - **全局 `5×9×9` 3D-LUT（`rolloff / modern / modern-v2`）**：参考索尼 S-Cinetone 高光色度滚落原理（`Y=192/256` 平滑退饱和）、现代索尼 A7 IV / A7C II 肤色/天空/植被色彩方向，以及 `modern-v2` 的 `Y=0` 极暗部去偏色纯黑净化。
   - **自动白平衡（`--awb`、`--awb-tint`）与底层画质 ISP（`--nr-grain`、`--skin-protect`、`--sharpness-pro`、`--zoom-sharp`、`--high-iso-chroma`、`--cnr-edge`）**：100% 逆向自 RX1 自身的 `av-cam.bin` 与 `Backup.bin` (`0x0003xxxx`) 硬件参数表，对照现代索尼 / 徕卡 / 理光的直出画质理念并结合真机实拍目视校准调优。

## 致谢与许可

- 感谢 [ma1co/Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE) 提供索尼 `senser` 服务模式协议。
- 感谢 [751K/sony-look-bridge](https://github.com/751K/sony-look-bridge) 开源逐位复现的索尼 α7 V `ST / FL / FL2 / FL3 / VV2 / IN / SH` 创意外观 LUT 与 `ZcTaskRGB2YCC` 管线文档。
- 感谢 [abpy/FujifilmCameraProfiles](https://github.com/abpy/FujifilmCameraProfiles) 开源的富士 `Provia / Classic Negative / Classic Chrome` `.cube` LUT，用于肖像槽位独立 `5×9×9` 3D-LUT（`0x00030006`）与 10-bit 影调曲线量化拟合。
- 感谢 [tokim25/gr2-positive-lightroom](https://github.com/tokim25/gr2-positive-lightroom)（源自 `ahonn/GRKit`）开源的 GR II 正片 32³ LUT，用于 `GR+`（`gr-pos-v2`）量化拟合。
- 感谢 [sjclijie/grmod-origin-luts](https://github.com/sjclijie/grmod-origin-luts) 与 [colour-science/colour#978](https://github.com/colour-science/colour/issues/978)（Matt Roberts），提供 Kodak Vision3 250D/2383 `.cube` LUT 与 Sony S-Cinetone 传递函数公式。
- 本项目采用 [MIT License](LICENSE) 开源。
