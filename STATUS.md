# STATUS — motor-test-diagnostics

## 目标

开发可安装到「玻尔·科学空间（Bohrium / SciX）」的本地 Skill `motor-test-diagnostics`：
按公开工程方法计算电机故障特征频率，对电流/振动/转矩/电压 CSV 做频谱、Hilbert 包络与阶次/THD 分析，输出带证据引用的中文诊断报告草稿；建成公开 GitHub 仓库并安装到本机玻尔客户端。

## 当前状态

**已完成（本地验证 + 已推送 GitHub + 已安装到本机玻尔技能目录并读回验证）**。

- 工作副本：`D:\Claude\人工智能产品测试\projects\01-agent-tooling\motor-test-diagnostics`
- 公开仓库：<https://github.com/shen1950/motor-test-diagnostics>（public，默认分支 `main`）
- 远端：`origin = git@github.com:shen1950/motor-test-diagnostics.git`（SSH key `~/.ssh/id_ed25519_github`，已认证为 `shen1950`）
- 代码/文档/测试初始提交：`ffebb4b32c38b44449286166c9e41454a264038b`（`feat: add motor-test-diagnostics skill with traceable spectrum analysis`，28 files）
- 本 `STATUS.md` 在随后的 `docs: add STATUS` 提交中入库；`git log -1 --oneline` 可看最新提交。
- 安装位置：`C:\Users\LENOVO\.bohrium\skills\motor-test-diagnostics`（26 个文件，从工作副本复制，排除 `.git`/`_scratch`/工作区卫生文件/C 盘缓存；SKILL.md 读回 sha256 与工作副本一致）

> 玻尔客户端通常需要重启或开启下一轮会话才会重新扫描/发现新 Skill；本轮只完成了安装、读回与安装副本自检，尚未做“新会话被玻尔自动发现”的验证。

## 完成内容

- `SKILL.md`：YAML frontmatter 仅 `name` + `description`（361 字符，单行），包含触发词、非触发边界、工作流、规则、输入/输出格式与自检命令；正文 146 行（<500）。
- `scripts/fault_frequencies.py`：感应电机/PMSM 运行点、断条边频、偏心边频、BPFO/BPFI/BSF/2×BSF/FTF、槽通过、齿槽转矩、啮合、导条通过、6×/12× 电频率参考；每项带 ID、中文名、数值、单位、公式、备注；输出 JSON + Markdown；参数缺失/冲突返回非 0 并给出 `missing_inputs`/`conflicts`。
- `scripts/spectrum_analyze.py`：CSV 宽表/长表多通道；`--fs`/`--signal-type`/`--speed-rpm`/`--motor-json`/`--tolerance-hz`/`--top-k`/`--envelope-band-hz`/`--fft-backend` 等；去均值+线性去趋势、周期 Hann 窗、精确长度 FFT 幅度谱（无零填充）、抛物线峰位插值；电流基频/边带/零偏检查；振动 Hilbert 包络谱（修复并测试了正负频处理）；转矩相对电频率/机械转频阶次 + THD + 波动率 + 齿槽/啮合特殊分量；电压谐波/THD；证据加权候选排序、`not_evaluated`/`non_frequency_faults`、局限说明；输出 JSON + Markdown。
- `scripts/report_render.py`：结构化中文报告草稿（现象→数据→特征频率→各通道专项分析→候选故障/证据→补测项→边界与免责声明），每条结论/数值带 `[证据: JSON路径]`，渲染后校验引用路径可解析，失败非 0。
- `scripts/dsp_core.py`：纯标准库 radix-2 + Bluestein 任意长度 FFT、Hilbert 包络、Hann 窗、单频 DFT、线性去趋势；numpy 可选加速且与标准库后端一致。
- `references/diagnosis_playbook.md`：转子断条、气隙偏心、定子匝间短路、轴承外/内圈/滚动体/保持架、永磁体退磁、转矩脉动/齿槽转矩、电流传感器零偏及常见机械现象的症状—特征频率—易混淆项—误判提醒；采样/传感器/安全/数据脱敏注意事项。
- `README.md`（中文）、`LICENSE`（MIT）、`.gitignore`、`.wsproject`（`keep_in_root: ["SKILL.md"]`）、`.wsbaseline.json`。
- `tests/make_fixtures.py` + `tests/fixtures/`：确定性合成夹具（50 Hz 基频 + 46/54 Hz 断条边频电流；BPFO≈86.035 Hz 周期冲击调制 2 kHz 载波振动；10 N·m + 6×/12× 电频率 + 1× 机械转频转矩；缺参电机 JSON）。
- `tests/test_motor_diagnostics.py`：23 个 unittest 用例（见下）。
- `output/`：特征频率示例 JSON/MD、三组合成分析结果 JSON 与中文报告草稿（`example_current_*`、`example_vibration_*`、`example_torque_*`）。

## 验证结果

1. **单元测试（工作副本）**：`py -3 -m unittest discover -s tests -v` → **23 tests OK**（约 2.2 s）。
   - 电流夹具：`broken_rotor_bar` 排名第一，匹配分 **0.9169（强提示）**；下边频 46.0001 Hz（幅值 1.49947 A，占基频 15.0%，SNR≈3275），上边频 53.9999 Hz（0.799354 A，7.99%，SNR≈1746）；无偏心假候选。
   - 振动夹具：`bearing_outer_race` 排名第一，匹配分 **0.8029（强提示）**；包络谱首峰 86.026 Hz（理论 BPFO 86.0348 Hz，SNR≈680），2×/3×BPFO 同时命中；无内圈/滚动体假候选。
   - 转矩夹具：`torque_ripple_6x_electrical` 排名第一，匹配分 **0.7024（强提示）**；6× 电频率（300 Hz）0.9997 N·m、12×（600 Hz）0.2999 N·m，平均转矩 10.0002 N·m，波动率 7.517%；电频率 1× 未达可信阈值 → THD 返回 `null`（不硬算）；机械阶次 THD 522.02%；齿槽 1200 Hz 未命中。
   - 失败用例：感应电机仅给转速 → `fault_frequencies.py` 退出码 2，`status=error` 且 `missing_inputs` 列出 f1/slip；`spectrum_analyze.py` 配合 `missing_params_induction.json` → 退出码 2、不写结果文件；无 `motor-json` 时不生成依赖电机参数的候选。
   - 纯 Python 后端：`fft_complex` 与 numpy 对随机复数序列（含非 2 的幂长度）误差 <1e-9；`--fft-backend stdlib` 完整 CLI 生成 JSON+MD；stdlib 振动包络仍检出 BPFO。
   - 其它：宽表/长表多通道解析与峰值定位；Hilbert 调幅包络恢复；电流零偏检测（8% 直流偏置夹具检出 `current_sensor_zero_offset`）；报告章节与 `[证据: ...]` 校验，坏 JSON 返回 2。
2. **安装副本自检（从 `_scratch/2026-12-18` 作为 cwd 调用安装目录脚本，验证路径解析不依赖 cwd）**：
   - 安装副本 `python -B -m unittest discover -s C:/Users/LENOVO/.bohrium/skills/motor-test-diagnostics/tests` → **23 tests OK**（约 2.0 s）。
   - 安装副本 `spectrum_analyze.py` 电流夹具冒烟 → 退出 0，候选 `broken_rotor_bar` 0.9169，报告 12566 字节。
   - 读回 `SKILL.md` sha256 与工作副本一致（11826 字节）。
3. **Skill 格式自检**：目录名 = `name` = `motor-test-diagnostics`；frontmatter 仅 `name`/`description`；description 单行 361 字符（≤1024）；正文 146 行；无未解析 `TODO:`/`FIXME:`（`tests/test_motor_diagnostics.py` 仅有断言字符串 `"TODO"` 用于检查报告）；脚本/参考/测试文件引用齐全。
4. **工作区卫生门禁**：`py -3 tools/workspace-hygiene/wsweep.py sweep --project projects/01-agent-tooling/motor-test-diagnostics --apply` 通过；`check` 退出码 0（`.wsbaseline.json` 为空欠债基线；详见“已知坑”关于 `SKILL.md` keep_in_root）。
5. **触发/边界/非触发自检（基于 SKILL.md description 与已跑通流程）**：

| 类型 | 示例请求 | 预期/实测 |
|---|---|---|
| 代表性触发 | “分析这段电机电流数据”“算一下轴承故障特征频率”“转矩波动频谱分解”“写电机故障诊断报告” | 命中 description 触发词；对应脚本/夹具流程已跑通 |
| 边界 | 只给转速、缺 f1/slip；未提供 `motor-json`；单通道电流询问匝间短路 | 触发 Skill，但脚本退出 2 列出缺项 / 通用谱分析且候选为空 / 报告写明 `non_frequency_faults`，不硬下结论（已测） |
| 非触发 | 通用电路设计、控制器/驱动器硬件设计、与电机无关的音频降噪/泛化振动分析、不含参数的纯算法教学 | description 明确排除，不应触发 |

## 已知坑

- **`SKILL.md` 必须在项目根**（玻尔按技能根目录读它），但 wsweep 默认会把根目录非白名单文档收进 `output/`；已在 `.wsproject` 登记 `keep_in_root: ["SKILL.md"]`，不要删掉该登记，也不要把 SKILL.md 搬走。
- **安装副本是快照**：工作副本才是源；后续修改后重新复制并读回核对 `SKILL.md`，不要只改安装副本。安装副本不含 `.git` 与 `_scratch`。
- **不要重新引入“保留负频”的 Hilbert 错误**：解析信号必须把负频置 0、正频乘 2（Nyquist 特殊处理）；已用调幅信号单测锁定（均值 1.0、最小 0.5、最大 1.5）。
- **不要用零填充后的峰当独立谱线**：早先零填充会让强基频的 Hann 旁瓣出现在近 DC/远频位置造成假峰；现改为精确长度 FFT（stdlib 用 radix-2/Bluestein），峰位仅做抛物线插值。
- **转矩 THD 的语义**：以 1× 为基波；1× 未达命中阈值时返回 `null` 是正确行为（例如只有 6× 转矩脉动的 PMSM），应看 `ripple_rate_pct` 与各阶幅值。
- **单通道边界**：ITSC、退磁、三相不平衡/负序/零序无法由单通道电流频谱判定，报告已列 `non_frequency_faults` 与补测建议，不要越界下结论。
- **匹配容差/参考量**：电流/电压参考为基频幅值；振动原始谱参考 AC RMS、包络谱参考包络最大峰；转矩参考 `|mean torque|`（均值为 0 时回落为波动 RMS）。匹配分是加权排序值，不是概率。
- **Windows 控制台编码**：脚本入口已 `reconfigure(encoding="utf-8")`；直接 `python -c print(中文)` 仍可能按 GBK 显示乱码，读文件/报告为 UTF-8 正常。
- **Git 提交身份**：本机全局 `user.name` 为空，本次提交用 `git -c user.name="shen1950" -c user.email="Brilliantliare@163.com" commit ...`，未修改 git 配置。

## 下一步

1. 重启玻尔客户端或开启下一轮会话，确认新 Skill 被发现（可在会话中让其列出/调用 `motor-test-diagnostics`，并用真实测试 CSV 试跑一次）。
2. 若老师/课题组提供脱敏后的真实电机数据：按“核对参数→特征频率→频谱/包络/阶次→多工况复测”流程试用，记录误报/漏报案例再迭代（不改公式口径，只补夹具与判读规则）。
3. 可选增强（未实现，按需再做）：三相电流负序/零序与 Park 轨迹、变速阶次跟踪、导出 PDF 报告；实现后同步更新 README/SKILL 并重新安装到玻尔目录。
4. 后续修改流程：`git add ... && git -c user.name="shen1950" -c user.email="Brilliantliare@163.com" commit -m "..." && git push origin main`，再复制到 `C:\Users\LENOVO\.bohrium\skills\motor-test-diagnostics` 并读回 `SKILL.md` 核对。

## 2026-12-29 优化迭代（v1.1）

### 新增：三相电流对称分量与 Clarke/Park 矢量（`scripts/three_phase_analyze.py`）

- 输入三相电流宽表 `time,ia,ib,ic`（长表三通道或 `--columns` 指定；恰好 3 通道时按列顺序视作 ABC 并在 `warnings` 提醒）；支持 `--fs`、`--f1-hz`、`--motor-json`、`--speed-rpm`、`--unit`、`--max-harmonic`、`--fft-backend auto|numpy|stdlib`、`--out-json`、`--out-md`。
- 计算内容：
  - 各相 RMS、直流偏置、基波幅值/相位（整段记录在 f1 处 Hann 窗单频 DFT）、2..max_harmonic 次谐波与 THD；
  - 基波对称分量（峰值幅值）：`I1=(A+aB+a²C)/3`、`I2=(A+a²B+aC)/3`、`I0=(A+B+C)/3`，输出 `negative_sequence_pct=|I2|/|I1|`、`zero_sequence_pct=|I0|/|I1|`、三相基波幅值最大偏差；正序接近零时占比为 `null` 并告警；
  - Clarke αβ 静止坐标系矢端轨迹：半轴、椭圆度（理论 `(|I1|-|I2|)/(|I1|+|I2|)`，只含正/负序）；同步旋转 dq：`mean_d/mean_q/mean_magnitude`、`dq_ripple_rms_pct`、`dq_2f1_amplitude`（负序在 dq 的 2×f1 表现，≈|I2|）及折合负序占比；椭圆度实测与序分量推算差 >0.05 时告警；
  - f1 来源依次为 `--f1-hz` → `--motor-json` 的 `operating_point.f1_hz` → A 相频谱最大峰估计（估计时告警）；记录不足 5 个周期或 f1/Rayleigh < 3 时告警；
  - Markdown 报告含 `[证据: JSON路径]`，输出前逐条校验路径可解析；不内置负序/零序合格阈值，附 6 条局限说明（同步采样/相序/传感器增益、稳态、谐波上限、阈值随标准而异等）。
- 测试：新增 `tests/test_three_phase_analyze.py`（12 项，合成信号），覆盖：单频相量幅/相恢复；平衡三相（负/零序≈0、椭圆度 1、dq 2f1≈0、相位 0/−120/120°）；幅值不平衡 5/4/4.5 A（负序/零序占比与解析值一致、椭圆度与序分量推算一致、dq 2f1≈|I2|）；注入 20% 零序（I0/I1=20%、αβ 仍为圆）；正序 5 A + 负序 1 A（I2/I1=20%、椭圆度 4/6）；f1 频谱估计；f1 读自 motor-json；相序对调（正序≈0、占比 `null`、告警）；4 通道缺 `--columns` 报错与指定后正常；报告 MD 与证据路径校验；平坦信号缺 f1 报错；`--help`。
- 夹具与示例：`tests/fixtures/three_phase_unbalanced.csv`（正序 5.0 A + 负序 0.75 A + 零序 0.30 A，50 Hz、2000 Hz、1 s，由 `make_fixtures.py:make_three_phase` 生成）；`output/example_three_phase_result.json` / `output/example_three_phase_report.md` 实测：负序 15.0%、零序 6.0%、αβ 椭圆度 0.73913（= 4.25/5.75）、dq 2f1 幅值 0.75 A（折合 15.0%）。
- 测试总数：23 → **35**（`py -3 -B -m unittest discover -s tests` 全部通过，约 12.5 s）。
- 文档：`SKILL.md`（description 增加三相触发词、工作流新增第 4 步并顺延编号、脚本表/输入格式/判读规则/自检段落）、`README.md`（功能、目录、快速开始第 7 节、测试表、单通道边界改注）、`references/diagnosis_playbook.md`（新增 2.3.1 节）。
- 边界与未验证：未在真实台架三相电流上验证；`bohr` 云端仍为 v1.0.0（本次未重新发布）；瞬态/变速工况仍需分窗或阶次跟踪；未实现零序电压/负序阻抗等扩展。

### 验证

- `py -3 -B -m unittest discover -s tests` → Ran 35 tests OK。
- `scix-skill-lint`：0 error（warn 为 `.git`/`_scratch`/`output`/`STATUS.md` 绝对路径等仓库固有项；干净打包副本仍按原流程核对）。
- 示例 JSON/MD 已重新生成；安装副本与云端发布待同步。
