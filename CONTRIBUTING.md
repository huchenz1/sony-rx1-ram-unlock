# Contributing to `sony-rx1-ram-unlock`

Thank you for helping improve `sony-rx1-ram-unlock`! Pull requests, cross-region compatibility reports, color-science improvements, and documentation fixes are all welcome.

---

## How to Submit a Pull Request

1. **Fork** this repository on GitHub and create a new feature branch from `main`.
2. Make your changes and verify them (see **Verification Requirements** below).
3. Open a **Pull Request** against `main` with a clear summary of:
   - What camera model / firmware / BK2 region (`CN2`, `J1`, `E38`, etc.) was tested;
   - Exact command(s) run and `--dry-run` / readback verification output;
   - Any hardware visual test results (if applicable).

## Safety & Legal Ground Rules (Required)

1. **No proprietary Sony binaries**: Never commit Sony firmware images, NAND dumps, `Backup.bin` dumps, `.so` libraries, `av-cam.bin`, or raw copyrighted LUT tables. Store only minimal XOR diffs, fitted hardware parameters, or SHA-256 verification hashes.
2. **No personal data**: Strip camera serial numbers, local paths, and credentials before committing or posting logs.
3. **Never weaken cryptographic preflight checks**:
   - Every memory or `Backup.bin` write **must** keep full masked SHA-256 (or verified tail SHA-256 + ELF header) validation.
   - Alternate regional/build layouts (such as `im.elf` PGD candidates, `libObj.so -0x130`, or `+0x18` video table offsets) must preserve all existing reference fingerprints and abort with zero writes on any unexplained mismatch.
4. **Pure-data & reversibility first**:
   - Keep `rx1_ram_unlock.py` volatile RAM-only (battery pull = 100% stock).
   - Keep all presets reversible (`stock` / `restore`) and keep legacy preset signatures so existing cameras upgrade cleanly.

## Verification Requirements

Before opening a PR, please verify:
- `python3 -m py_compile rx1_ram_unlock.py rx1_persist.py` passes cleanly.
- Any new RAM patch or preset passes a round-trip (`stock -> apply -> status -> restore`) with **0-diff** against stock memory (offline RAM dump or live `--dry-run`).
- If adding a new color preset or tone curve, cite the exact open-source LUT / transfer function provenance in `README.md`, `README_zh.md`, and `docs/TECHNICAL.md`, and keep 3×3 Q10 matrix row sums strictly equal to `1024` (zero neutral-gray cast).

---

# 参与贡献（简体中文）

非常欢迎提交 Pull Request、跨批次/跨区域兼容报告、色彩科学优化与文档完善！

## 提交 PR 流程

1. 在 GitHub 上 **Fork** 本仓库，从 `main` 创建新的开发分支。
2. 完成修改并按下方要求通过安全校验。
3. 向 `main` 提交 **Pull Request**，并在描述中注明：
   - 测试机身型号、固件版本与 BK2 区域/构建信息（如 `CN2`、`J1`、`E38` 等，**请勿包含机身序列号**）；
   - 运行的具体命令及 `--dry-run` / 回读校验输出；
   - 真机实拍观感反馈（如有）。

## 安全与合规底线（必须遵守）

1. **严禁提交索尼专有二进制**：禁止上传固件镜像、NAND dump、`Backup.bin` 原文件、`.so` 动态库、`av-cam.bin` 或未经授权的受版权保护原表。仓库中仅保留最小 XOR 差分、量化拟合参数与 SHA-256 校验指纹。
2. **严禁泄露隐私信息**：提交代码或日志前请清理机身序列号、本地绝对路径及个人凭证。
3. **严禁弱化加密前置校验**：
   - 所有内存或 `Backup.bin` 写入必须保留完整的掩码 SHA-256（或 ELF 头 + 尾部 SHA-256）校验；
   - 新增跨批次/跨区域偏移适配（如 PGD 候选、`libObj.so -0x130`、视频码率表 `+0x18`）时，必须保留原有基准指纹，遇到任何未解释的不匹配一律中止且零写入。
4. **纯数据与可逆性优先**：
   - `rx1_ram_unlock.py` 严格保持纯内存写入（拔电池 100% 还原）；
   - 新增预设需支持 `stock` / `restore` 无损还原，并保留旧版预设签名以确保已刷机用户可平滑升级。

## 提交前验证要求

- `python3 -m py_compile rx1_ram_unlock.py rx1_persist.py` 语法检查通过；
- 新增补丁或预设通过 `stock → apply → status → restore` 往返 **0-diff** 离线验证或真机 `--dry-run` 校验；
- 新增色彩/影调预设请严守 3×3 Q10 矩阵行和 `= 1024`（灰阶零偏色），并在 `README.md`、`README_zh.md` 与 `docs/TECHNICAL.md` 中如实注明开源参考来源。
