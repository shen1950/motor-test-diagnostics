# motor-test-diagnostics

面向电机测试与故障诊断的本地 Skill（适用于 **玻尔·科学空间 / SciX / Bohrium** 与本机 Agent 工作流）：把电机参数与测试 CSV 变成**可计算、可溯源、可复现**的特征频率、频谱/包络谱/阶次结果与中文诊断报告草稿。

> 仅用于科研与工程辅助分析，不替代标准试验、设备手册、解体检查与专家结论。

## 功能特性

- **故障特征频率计算**（`scripts/fault_frequencies.py`）
  - 感应电机 / 永磁同步电机（PMSM）运行点：`f1`、同步/转子转速、转差率、转差频率 `s·f1`、机械转频 `f_r`；
  - 转子断条边频 `f1·(1±2s)`（感应电机）；
  - 气隙偏心电流边频 `f1±k·f_r` 与 `2·f1` 振动参考；
  - 轴承 `BPFO`、`BPFI`、`BSF`、`2×BSF`、`FTF`（需 `n, D, d, contact_angle_deg`）；
  - 定子槽通过频率 `Q_s·f_r`、PMSM 齿槽转矩基频 `LCM(Q_s, 2p)·f_r`、齿轮啮合 `G·f_r`、导条通过 `R·f_r`、6×/12× 电频率参考；
  - 每个量都带 **ID、中文名、数值、单位、公式、说明**，输出 JSON + Markdown。
- **测试数据频谱分析**（`scripts/spectrum_analyze.py`）
  - 读取宽表（`time,signal` / `time,ch_a,ch_b`）或长表（`time,signal,channel`）CSV，自动多通道循环分析；
  - 去均值 + 线性去趋势、周期 Hann 窗、精确长度 FFT 幅度谱（`2·|FFT(x·w)|/Σw`）、Top-K 峰值与 SNR；
  - 电流：基频识别、边带检测（可配搜索宽度/容差）、去均值前零偏检查（`raw_mean`、均值显著性）、非频率类故障边界说明；
  - 振动：原始谱 1×/2×/3×转频、2×f1、啮合频率；**Hilbert 包络谱**检测 BPFO/BPFI/BSF/2×BSF/FTF 及边带（可选 `--envelope-band-hz` 带通）；
  - 转矩：相对电频率 `f1` 与机械转频 `f_r` 的阶次分解、THD（以 1× 为基波，1× 不可信时返回 `null`）、转矩波动率、齿槽/啮合等特殊分量；
  - 电压：基频谐波与窄带 THD；
  - 候选故障排序：按预期特征命中情况计算**证据加权匹配分（0–1，非故障概率）**，附命中峰频、幅值、占比、SNR、权重与证据路径。
- **三相电流序分量与 Park 矢量**（`scripts/three_phase_analyze.py`）
  - 输入三相电流宽表 `time,ia,ib,ic`（或长表三通道，或 `--columns` 指定），按 ABC 相序计算；
  - 各相基波幅值/相位（整段记录在 f1 处的 Hann 窗单频 DFT）、RMS、直流偏置与 THD；
  - 基波对称分量：正序 I1、负序 I2、零序 I0 及占比 `|I2|/|I1|`、`|I0|/|I1|`、三相幅值最大偏差；
  - Clarke αβ 静止坐标系矢端轨迹椭圆度（理论值 `(|I1|-|I2|)/(|I1|+|I2|)`），同步旋转 dq 平均幅值、残余波动与 2·f1 分量（负序的 dq 表现）；
  - 自动给出缺项/相序告警与局限说明；**不内置合格阈值**，阈值须按机型、负载与标准核对。
- **可溯源中文诊断报告草稿**（`scripts/report_render.py`）
  - 结构：现象 → 数据与分析前提 → 特征频率表 → 各通道专项分析 → 候选故障排序与证据 → 建议补测项 → 结论边界与免责声明；
  - 每条结论/数值标 `[证据: JSON路径]`，渲染后自动校验每个引用路径真实存在，校验失败返回非 0。
- **纯标准库可运行**
  - 仅用 Python 标准库即可运行全部核心功能（含自写 radix-2 + Bluestein FFT、Hilbert 包络、Hann 窗、单频 DFT）；
  - `numpy` 为可选加速：`--fft-backend auto`（默认，有 numpy 用 numpy，否则标准库）、`numpy`、`stdlib`；两种后端结果一致（合成夹具测试覆盖）。

## 目录结构

```text
motor-test-diagnostics/
├── SKILL.md                          # Skill 说明（YAML frontmatter 仅 name/description）
├── README.md                         # 本文件
├── LICENSE                           # MIT
├── .gitignore
├── STATUS.md                         # 项目状态/验证/下一步
├── scripts/
│   ├── fault_frequencies.py          # 特征频率计算
│   ├── spectrum_analyze.py           # 频谱/包络/阶次分析与候选排序
│   ├── three_phase_analyze.py        # 三相序分量 / Clarke αβ / Park dq 分析
│   ├── report_render.py              # 中文诊断报告草稿 + 证据引用校验
│   └── dsp_core.py                   # FFT/Hilbert/窗函数等 DSP 核心
├── references/
│   └── diagnosis_playbook.md         # 症状—特征频率—易混淆项—误判提醒；采样与安全
├── tests/
│   ├── make_fixtures.py              # 确定性合成夹具生成脚本
│   ├── fixtures/                     # 合成 CSV 与电机参数 JSON
│   ├── test_motor_diagnostics.py     # 23 个单通道 unittest 用例
│   └── test_three_phase_analyze.py   # 12 个三相序分量用例（共 35 个）
└── output/                           # 示例输出（JSON + Markdown 报告）
```

## 安装到玻尔（Bohrium / SciX）本地客户端

本地 Skill 通过出现在扫描根目录被客户端发现，没有额外的发布/注册 API。把技能目录复制到：

```text
~/.bohrium/skills/motor-test-diagnostics/
```

Windows 示例（在仓库根目录执行）：

```bash
mkdir -p "$HOME/.bohrium/skills/motor-test-diagnostics"
cp -r SKILL.md README.md LICENSE .gitignore scripts references tests output \
  "$HOME/.bohrium/skills/motor-test-diagnostics/"
```

或 PowerShell：

```powershell
$dest = Join-Path $HOME ".bohrium\skills\motor-test-diagnostics"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item SKILL.md, README.md, LICENSE, .gitignore, scripts, references, tests, output -Destination $dest -Recurse -Force
```

安装后：
1. 读回 `~/.bohrium/skills/motor-test-diagnostics/SKILL.md` 核对（目录名 = `name`，frontmatter 仅 `name`、`description`）；
2. 重启玻尔客户端或开启下一轮会话，让 Skill 被重新扫描/发现（当前对话不会自动重载新 Skill）；
3. 触发示例：“分析这段电机电流数据”“算一下轴承故障特征频率”“转矩波动频谱分解”“写电机故障诊断报告”。

> 注意：不要在对话中直接执行 `rm -rf ~/.bohrium` 等操作；不要修改 C 盘其他点目录。

## 依赖

- Python 3.9+（开发与验证环境：Python 3.14.5）；
- 核心功能仅用 Python 标准库，**无需安装任何第三方包**；
- `numpy` 可选：安装后默认自动使用 `numpy.fft` 加速；未安装时自动退回纯 Python FFT（radix-2 / Bluestein 任意长度），无需 SciPy。

Windows 下把下文命令中的 `python3` 换成 `py -3` 即可。

## 快速开始

以下命令默认在仓库根目录（即 Skill 目录）执行；脚本从自身目录解析依赖，不依赖当前工作目录。

### 1. 计算故障特征频率

```bash
python3 scripts/fault_frequencies.py \
  --motor-type induction --pole-pairs 2 --speed-rpm 1440 --f1-hz 50 \
  --rotor-bars 28 --stator-slots 36 --gear-teeth 40 \
  --bearing-n 9 --bearing-D 39.04 --bearing-d 7.94 --contact-angle-deg 0 \
  --out-json output/example_fault_frequencies_induction.json \
  --out-md output/example_fault_frequencies_induction.md
```

或使用 `--motor-json motor.json`（字段见下）。输出节选（`output/example_fault_frequencies_induction.json`）：

```json
{
  "operating_point": {
    "motor_type": "induction",
    "pole_pairs": 2,
    "f1_hz": 50.0,
    "sync_speed_rpm": 1500.0,
    "rotor_speed_rpm": 1440.0,
    "slip": 0.04,
    "rotor_mechanical_frequency_hz": 24.0,
    "slip_frequency_hz": 2.0
  },
  "characteristic_frequencies": [
    {"id": "broken_bar_lower_sideband_hz", "label_zh": "转子断条下边频（定子电流）",
     "value_hz": 46.0, "unit": "Hz", "formula": "f_LSB = f1·(1 - 2s)", "category": "broken_bar"}
  ]
}
```

示例中的关键结果：`f1=50 Hz`、`f_r=24 Hz`、`s·f1=2 Hz`、断条边频 `46/54 Hz`、`BPFO=86.034836 Hz`、`BPFI=129.965164 Hz`、`BSF=56.561945 Hz`、`2×BSF=113.123890 Hz`、`FTF=9.559426 Hz`、定子槽通过 `864 Hz`、啮合 `960 Hz`。完整表格见 `output/example_fault_frequencies_induction.md`。

### 2. 分析电流数据（断条边频示例）

```bash
python3 scripts/spectrum_analyze.py \
  --input tests/fixtures/current_broken_bar.csv --signal-type current \
  --motor-json tests/fixtures/current_broken_bar_motor.json \
  --symptom "合成测试：50 Hz 基频叠加 46/54 Hz 断条边频" \
  --out-json output/example_current_result.json \
  --out-md output/example_current_report.md
```

输出摘要：

```json
{"status": "ok", "out_json": "output/example_current_result.json", "out_md": "output/example_current_report.md", "n_channels": 1, "n_candidates_per_channel": [1]}
```

候选故障结果节选（实际值来自 `output/example_current_result.json`）：

- 通道 `signal`：fs = 4000 Hz，N = 8000，时长 2 s，Rayleigh 分辨率 0.5 Hz，匹配容差 ±1 Hz；
- 基频 50 Hz（幅值约 9.999 A），边带峰 46.0001 Hz（占基频 15.0%，SNR≈3275）与 53.9999 Hz（占基频 7.99%，SNR≈1746）；
- 候选排序：`broken_rotor_bar`（匹配分 0.9169，强提示）；未检出偏心候选；零偏检查未标记；完整报告见 `output/example_current_report.md`。

报告片段：

```text
#### 1. 转子断条（笼条/端环回路异常）（`broken_rotor_bar`）
- 结论：倾向 **转子断条（笼条/端环回路异常）**；匹配分 0.9169（强提示）。...
  - `broken_bar_lower_sideband` 断条下边频 (1-2s)·f1：理论 46 Hz，实测 46.0001 Hz...
    [证据: channels[0].candidates[0].evidence[0]]
```

### 3. 分析振动数据（BPFO 包络谱示例）

```bash
python3 scripts/spectrum_analyze.py \
  --input tests/fixtures/vibration_bpfo.csv --signal-type vibration \
  --motor-json tests/fixtures/vibration_bpfo_motor.json \
  --symptom "合成测试：BPFO 周期冲击调制 2 kHz 载波" \
  --out-json output/example_vibration_result.json \
  --out-md output/example_vibration_report.md
```

结果节选：包络谱首峰约 `86.026 Hz`（理论 BPFO 86.0348 Hz，SNR≈680，占包络谱最大峰 100%），2×/3×BPFO 同时命中；候选排序 `bearing_outer_race`（匹配分 0.8029，强提示）。完整报告见 `output/example_vibration_report.md`。

可选带通包络（围绕结构共振频带，单位 Hz）：

```bash
python3 scripts/spectrum_analyze.py --input data.csv --signal-type vibration \
  --motor-json motor.json --envelope-band-hz 1500,2500 --out-json result.json --out-md report.md
```

### 4. 分析转矩波动（6×/12× 阶次与 THD 示例）

```bash
python3 scripts/spectrum_analyze.py \
  --input tests/fixtures/torque_6x.csv --signal-type torque \
  --motor-json tests/fixtures/torque_6x_motor.json \
  --symptom "合成测试：平均转矩 10 N·m 叠加 6× 与 12× 电频率及 1× 机械转频波动" \
  --out-json output/example_torque_result.json \
  --out-md output/example_torque_report.md
```

结果节选（PMSM，p=2，1500 rpm → `f_r=25 Hz`、`f1=50 Hz`）：

- 平均转矩 10.0002 N·m，转矩波动 RMS 0.7517 N·m，波动率 **7.517%**；
- 相对电频率的阶次：6 阶（300 Hz）幅值 0.9997 N·m（占平均转矩 10.0%），12 阶（600 Hz）幅值 0.2999 N·m（3.0%）；1× 电频率分量未达可信阈值，故电频率 THD 为 `null`（报告会说明原因，不硬算）；
- 相对机械转频的阶次：1 阶（25 Hz）0.1999 N·m，12 阶（300 Hz，对应 6× 电频率）0.9997 N·m，24 阶（600 Hz）0.2999 N·m；机械阶次 THD 522.02%（因 1× 机械转频很小，仅作为相对指标，主要看波动率与各阶幅值）；
- 候选排序：`torque_ripple_6x_electrical`（0.7024）、`torque_ripple_12x_electrical`（0.5645）、`torque_ripple_mechanical_1x`（0.4860）；齿槽转矩（48×机械转频 = 1200 Hz）未命中。完整报告见 `output/example_torque_report.md`。

### 5. 单独渲染诊断报告草稿

```bash
python3 scripts/report_render.py \
  --analysis-json output/example_current_result.json \
  --out-md output/example_current_report_from_renderer.md \
  --symptom "现场补充现象：负载下电流摆动、轴承位温升..."
```

渲染器会检查所有 `[证据: JSON路径]` 是否可在 JSON 中解析；不合法时输出 `status=error` 并返回非 0。

### 6. 参数不足时的行为（失败用例）

```bash
python3 scripts/fault_frequencies.py --motor-type induction --pole-pairs 2 --speed-rpm 1440
# 退出码 2；stdout 输出 status=error，missing_inputs 列出 "f1_hz 或 slip（...）"
```

```bash
python3 scripts/spectrum_analyze.py --input tests/fixtures/current_broken_bar.csv \
  --signal-type current --motor-json tests/fixtures/missing_params_induction.json
# 退出码 2；不写结果文件；missing_inputs 列出缺失项
```

如果**不提供** `--motor-json`，`spectrum_analyze.py` 仍会完成通用谱峰/专项分析（有明确 `missing_inputs`），但**不生成依赖电机参数的故障候选**，并在报告中写明“不据此下故障结论”。

### 7. 三相电流序分量与 Park 矢量（示例）

```bash
python3 scripts/three_phase_analyze.py \
  --input tests/fixtures/three_phase_unbalanced.csv \
  --f1-hz 50 --columns ia,ib,ic \
  --out-json output/example_three_phase_result.json \
  --out-md output/example_three_phase_report.md
```

合成示例（正序 5.0 A、负序 0.75 A、零序 0.30 A）的实测输出：

- 正序/负序/零序幅值 5.0 / 0.75 / 0.30 A；负序占比 `|I2|/|I1|` = 15.0%，零序占比 `|I0|/|I1|` = 6.0%；
- αβ 矢端轨迹椭圆度 0.7391，与序分量推算 `(5−0.75)/(5+0.75)=0.7391` 一致；
- 同步旋转 dq 平均幅值 5.0 A，2·f1 分量 0.75 A（折合负序 15.0%），dq 残余波动 15.0%；
- 未指定 `--columns` 时报告会提醒“按列顺序假定 ABC，相序错误会使正/负序互换”。

完整报告见 `output/example_three_phase_report.md`。

## 输入格式

### CSV

- 宽表：`time,signal`（单通道）或 `time,ch_a,ch_b,...`（多通道）；
- 长表：`time,signal,channel`（列名也可用中文 `时间,信号,通道`）；
- 单列 `signal` 且没有 `time` 列时必须给 `--fs`；
- 所有数据必须是有限数值；`time` 必须严格递增且近似均匀（相邻间隔最大相对偏差 >5% 拒绝；1%–5% 仅提醒，因为 FFT 假设均匀采样）；
- 若 `--fs` 与 `time` 列推断采样率相对差 >2% 会拒绝，避免误读时间轴；
- 幅值单位默认：`current=A`、`voltage=V`、`torque=N·m`、`vibration=输入信号单位`，可用 `--unit` 覆盖。

### 电机 JSON（`--motor-json`）

`fault_frequencies.py` 的原始参数或输出 JSON（自动取其中 `inputs`）均可。原始示例：

```json
{
  "motor_type": "induction",
  "pole_pairs": 2,
  "speed_rpm": 1440,
  "f1_hz": 50,
  "slip": 0.04,
  "rotor_bars": 28,
  "stator_slots": 36,
  "gear_teeth": 40,
  "bearing": {"n": 9, "D": 39.04, "d": 7.94, "contact_angle_deg": 0}
}
```

- `motor_type`：`induction` / `感应电机` / `异步电机`，或 `pmsm` / `永磁同步` / `永磁同步电机`；
- `pole_pairs`（极对数，必填；或 `poles` 极数偶数换算）；
- 感应电机：`speed_rpm`、`f1_hz`、`slip` 至少两项；三项都给会做一致性校验（转差差 > max(0.002, 2%) 拒绝）；转差范围 `(-1, 1)`；
- PMSM：`speed_rpm` 或 `f1_hz` 至少一项；同时给出会校验一致性；`slip` 必须省略或为 0；
- `bearing` 若提供，`n`（滚动体数）、`D`（节径）、`d`（滚动体直径）、`contact_angle_deg`（度）必须齐全，`0 ≤ d < D`，`0 ≤ 接触角 < 90`；
- `rotor_bars`、`stator_slots`、`gear_teeth` 可选；未提供时不会失败，但在 `not_computed` 中说明“未计算项”；
- `spectrum_analyze.py --speed-rpm` 覆盖转速时：PMSM 丢弃旧 `f1_hz` 由转速重算；感应电机若同时有 `f1_hz` 和 `slip`，保留 `f1_hz` 并按新转速重算转差（只有 `slip` 时保留 `slip`、由转速反推 `f1_hz`）。

## 输出说明

### JSON 顶层字段（`spectrum_analyze.py`）

- `status`、`tool`、`schema_version`、`input_file`、`signal_type`、`unit`、`symptom`、`csv_format`、`channel_names`；
- `parameters`：本次运行参数（`fs_arg_hz`、`top_k`、`tolerance_hz_arg`、`min_snr`、`min_score`、`max_order`、`envelope_band_hz`、`fft_backend_requested` 等）；
- `motor_inputs`、`motor`（运行点、输入参数、`characteristic_frequencies`、`warnings`、`not_computed`）；
- `missing_inputs`、`warnings`、`limitations`；
- `channels[i]`：
  - `sampling`（`fs_hz`、`n_samples`、`duration_s`、`rayleigh_resolution_hz`、采样率来源）；
  - `raw_stats`（去均值前：`mean`、`std`、`rms`、`min`、`max`）；
  - `spectrum`（`fft_backend`、`fft_length`、`bin_spacing_hz`、`noise_floor_amplitude` 等）；
  - `tolerance_hz`、`top_peaks`；
  - `analysis`（按信号类型不同：`fundamental`/`sidebands`/`zero_offset_check`/`non_frequency_faults`；`raw_spectrum`/`envelope_analysis`；`torque_stats`/`electrical_orders`/`mechanical_orders`/`special_components`；`harmonics`）；
  - `candidates[]`（`rank`、`fault_id`、`fault_zh`、`score`、`level`、`summary_zh`、`evidence_count`、`evidence[]`、`caveats[]`、`json_path`）；
    每条 `evidence` 含 `feature_id`、`label_zh`、`expected_hz`、`peak_freq_hz`、`amplitude`、`amplitude_unit`、`ratio`、`ratio_reference`、`snr`、`frequency_error_hz`、`hit`、`weight`、`strength`、`evidence_id`（`channels[i].candidates[j].evidence[k]`）；
  - `observations[]`、`not_evaluated[]`、`limitations[]`。

### 匹配分与证据等级

- 每个预期特征分量：`hit` 需同时满足 `SNR ≥ --min-snr`（默认 5）且 `幅值占比 ≥ min_rel`（电流/电压 0.2%，振动原始谱 1%、包络谱 2%，转矩 0.5% 的参考量）；
- 分量强度 = `sqrt(snr_score × amp_score)`，其中 `snr_score`、`amp_score` 为对数标度的 0–1 值；
- 候选匹配分 = `Σ(weight × strength) / Σweight`（0–1），仅用于**排序与提示**，**不是故障概率**；
- 等级：`≥0.70 强提示`、`≥0.45 中等提示`、`≥0.25 弱提示`；低于 `--min-score`（默认 0.25）或无命中不输出该候选。

### 公式速查

| 量 | 公式 | 适用 |
|---|---|---|
| 基频 | `f1 = p·n_r/60`（PMSM）或同步转速 `n_s = 60 f1/p`（感应） | 两者 |
| 机械转频 | `f_r = n_r/60` | 两者 |
| 转差频率 | `s·f1 = f1 - p·f_r` | 感应 |
| 断条边频 | `f1·(1 - 2s)`、`f1·(1 + 2s)` | 笼型感应 |
| 偏心电流边频 | `f1 ± k·f_r`（k=1,2） | 两者 |
| 不平衡磁拉力参考 | `2·f1`（振动） | 两者 |
| BPFO | `(n/2)·f_r·(1 - (d/D)·cosα)` | 两者 |
| BPFI | `(n/2)·f_r·(1 + (d/D)·cosα)` | 两者 |
| BSF | `(D/(2d))·f_r·(1 - ((d/D)·cosα)^2)` | 两者 |
| FTF | `(1/2)·f_r·(1 - (d/D)·cosα)` | 两者 |
| 定子槽通过 | `Q_s·f_r` | 两者 |
| 齿槽转矩基频 | `LCM(Q_s, 2p)·f_r` | PMSM |
| 齿轮啮合 | `G·f_r` | 两者 |
| 6×/12× 电频率 | `6·f1`、`12·f1` | 转矩脉动参考 |

## 测试

```bash
python3 -m unittest discover -s tests -v
```

当前测试：**35 个用例全部通过**（`test_motor_diagnostics.py` 23 个 + `test_three_phase_analyze.py` 12 个，约 11 s）。测试夹具由 `tests/make_fixtures.py` 确定性生成（`random.Random(2026...)`），已随仓库提交在 `tests/fixtures/`：

| 夹具 | 内容 | 断言 |
|---|---|---|
| `current_broken_bar.csv` + `current_broken_bar_motor.json` | 感应电机 50 Hz 基频 + 46/54 Hz 边频（46 Hz 1.5 A、54 Hz 0.8 A、150 Hz 0.25 A、DC 0.05 A + 噪声） | 检出 `broken_rotor_bar`（0.9169，强提示），峰频 46.0001/53.9999 Hz，占比约 15.0%/7.99%，无偏心假候选 |
| `vibration_bpfo.csv` + `vibration_bpfo_motor.json` | 轴承 `n=9, D=39.04, d=7.94, α=0`，24 Hz 轴转频，BPFO≈86.035 Hz 周期冲击调制 2 kHz 衰减载波 + 噪声 | 包络谱检出 `bearing_outer_race`（0.8029，强提示），BPFO/2×/3× 命中，无内圈/滚动体假候选 |
| `torque_6x.csv` + `torque_6x_motor.json` | PMSM：平均转矩 10 N·m + 300 Hz（6×f1）1.0 N·m + 600 Hz（12×f1）0.3 N·m + 25 Hz（1×f_r）0.2 N·m + 噪声 | 检出 `torque_ripple_6x_electrical` 排名第一，6×/12× 电频率幅值与波动率断言，电频率 THD 为 `null`、机械阶次 THD 计算正常，齿槽未命中 |
| `three_phase_unbalanced.csv` | 三相电流：正序 5.0 A + 负序 0.75 A + 零序 0.30 A（50 Hz、2000 Hz 采样、1 s） | 负序占比 15.0%、零序占比 6.0%、αβ 椭圆度 0.7391 与序分量推算一致；另以合成夹具覆盖平衡、10% 零序、20% 负序、相序对调等情形 |
| `missing_params_induction.json` | 感应电机仅给转速、缺少 f1/slip | 脚本非 0 返回并列出缺项；不生成结果文件 |
| 其它单元测试 | 纯 Python FFT 与 numpy 一致、Hilbert 调幅包络恢复、宽表/长表多通道、零偏检测、报告引用校验与坏 JSON 失败 | 全部通过 |

测试同时覆盖 `--fft-backend stdlib` 的完整 CLI 路径（生成 JSON + Markdown）与振动包络检测；因此即使环境没有 numpy 也可运行全部核心功能。

重新生成夹具（一般不需要，仅在修改合成信号定义时）：

```bash
python3 tests/make_fixtures.py
```

## 局限与免责声明

- **辅助分析，不是确诊工具**：匹配分是证据加权排序，不是故障概率；任何候选结论都需结合工况、传感器、标准试验、解体和专家判断。
- **单通道边界**：单通道电流频谱不能评估三相不平衡/负序/零序，不能判定定子匝间短路（ITSC）、永磁体退磁；有三相电流数据时改用 `three_phase_analyze.py`，否则报告会明确列出 `non_frequency_faults` 与 `not_evaluated`。
- **三相序分量边界**：对称分量假设三相同步采样、通道增益/相位一致且为 ABC 相序；负序/零序占比无通用合格阈值（随机型/负载/标准而异），传感器变比或延时误差会直接表现为负序/零序，判读前先核对标定。
- **稳态假设**：FFT/包络/阶次分析假设采样均匀、分析窗内转速与负载近似恒定；变速、冲击、非平稳工况需阶次跟踪、分窗或时频分析。
- **分辨率与容差**：`Δf = fs/N`；相距小于约一个 Rayleigh 分辨率的频率分量难以分开；默认容差 `±max(1.0 Hz, 1.5×Rayleigh)`，过大容差会增加误匹配。零填充只改善峰位读数（本实现使用精确长度 FFT，峰位由抛物线插值改善，幅值仍有扇贝损失）。
- **参数敏感**：理论特征频率依赖极对数、真实转速、转差、轴承几何（n/D/d/α）、槽数、齿数；实际机组还存在轴承滑移、转速波动、结构共振、传递路径与传感器影响，实测峰可偏离理论值。
- **THD 定义**：转矩/电压 THD 以 1× 分量为基波；1× 分量未达可信阈值时返回 `null` 而不强行计算；PWM 电压的窄带 THD 受阶次上限与开关频率影响，不等同于供电质量结论。
- **电流零偏**：去均值/去趋势会隐藏直流偏置，本工具额外保留去均值前 `raw_mean` 与零偏检查；但非零均值也可能来自真实直流分量、窗口截断或调理链路，需断电/零电流复核与标准表比对。
- **安全与数据**：现场试验请遵守电气安全（停电、验电、放电、挂牌上锁、合格探头）与旋转机械防护规程；客户/项目数据请脱敏，涉密或受限数据不得上传外部服务或公开仓库。
- **不提供**：通用电路设计、控制器/驱动器硬件设计、标准条款判定、设备放行/安全认证结论。

## 许可证

MIT，见 [LICENSE](LICENSE)。
