---
name: motor-test-diagnostics
description: "电机测试与故障诊断辅助 Skill：计算感应电机/PMSM 故障特征频率（断条边频、气隙偏心、BPFO/BPFI/BSF/FTF、槽通过、齿轮啮合、齿槽转矩），分析电流/振动/转矩/电压 CSV 的 FFT 谱、Hilbert 包络谱、阶次与 THD，对三相电流做对称分量（负序/零序占比）与 Clarke/Park 矢量分析，生成带证据引用的中文诊断报告草稿。当用户说“分析这段电机电流数据”“算一下轴承故障特征频率”“转矩波动频谱分解”“写电机故障诊断报告”“电机振动包络谱”“MCSA 边带”“断条边频”“BPFO/BPFI”“齿槽转矩”“电流传感器零偏”“三相电流不平衡/负序/零序占比”“Park 矢量/电流矢端轨迹”，或给出含 time/signal 列或三相电流列（ia/ib/ic）的电机测试 CSV 并询问故障/频谱时使用。非触发边界：不做通用电路设计、控制器/驱动器硬件设计、纯信号处理算法教学、与电机测试无关的泛化振动/音频分析，也不处理不含电机参数与测试数据的纯理论问答。"
---

# 电机测试与故障诊断（motor-test-diagnostics）

## 目标

把电机测试数据的频谱/包络谱/阶次分析变成**可重复、可溯源**的诊断辅助结果：

1. 理论特征频率由 `scripts/fault_frequencies.py` 用公式计算并给出公式与单位；
2. 实验数据的峰值、幅值占比、SNR、THD、候选故障由 `scripts/spectrum_analyze.py` 计算；
3. 三相电流的对称分量（I1/I2/I0、负序与零序占比）与 Clarke αβ / Park dq 轨迹由 `scripts/three_phase_analyze.py` 计算；
4. 中文报告草稿由 `scripts/report_render.py`（单通道）或 `three_phase_analyze.py --out-md`（三相）生成，每条结论带 `[证据: JSON路径]` 并校验路径真实存在。

**硬性原则：数值只能来自脚本输出，不得在回答或报告中编造、估算或改写脚本没有输出的数字；参数不足时列出缺项，不硬下结论。**

## 何时使用 / 非触发

使用场景：
- 用户给出电机类型、极对数、转速/基频、转差、轴承几何、槽数、齿数等，要求计算故障特征频率；
- 用户提供 `time, signal`（可多通道）CSV，信号类型为电流/振动/转矩/电压，要求做频谱、边带、包络谱、阶次/THD 分解或故障候选排序；
- 用户提供三相电流 CSV（如 `time,ia,ib,ic` / `time,signal,channel` 三通道），要求算负序/零序占比、三相不平衡、Park 矢量轨迹（椭圆度）或各相 THD；
- 用户要求根据上述分析写中文电机故障诊断报告草稿、列补测项；
- 触发词示例：分析这段电机电流数据、算一下轴承故障特征频率、转矩波动频谱分解、写电机故障诊断报告、电机振动包络谱、MCSA 边带、断条边频、BPFO/BPFI、齿槽转矩、电流传感器零偏。

不要用于：
- 通用电路设计、控制器/驱动器硬件设计、电力电子拓扑选型；
- 与电机测试无关的泛化振动、音频、通信信号处理；
- 纯算法教学或不含电机参数/测试数据的理论问答；
- 需要标准试验报告签发、设备放行或安全认证的场合（本 Skill 仅辅助分析）。

## 工作流（按顺序执行）

1. **核对输入参数**
   - 明确电机类型（`induction`/感应电机 或 `pmsm`/永磁同步）、极对数 `pole_pairs`、实测转速 `speed_rpm`、基频 `f1_hz`、转差 `slip`（感应电机至少提供 `speed_rpm`、`f1_hz`、`slip` 中两项；PMSM 转速或基频至少一项）。
   - 可选但影响特征频率计算的参数：`rotor_bars`、`stator_slots`、`gear_teeth`、`bearing: {n, D, d, contact_angle_deg}`。
   - 核对数据文件：CSV 至少包含 `time` 与 `signal` 列（或多通道宽表、或 `time,signal,channel` 长表）；确认信号类型、采样率 `--fs`（或由 time 列推断）、单位与工况稳定性；确认去均值前是否存在直流偏置。
   - 参数不完整时，先运行脚本获取结构化缺项清单，再把缺项原样告诉用户；不要自行假设极对数、转差、轴承几何或单位。

2. **计算理论特征频率**
   ```bash
   python3 scripts/fault_frequencies.py --motor-json motor.json --out-json freqs.json --out-md freqs.md
   ```
   或直接用命令行参数（`--motor-type induction --pole-pairs 2 --speed-rpm 1440 --f1-hz 50 --slip 0.04 --bearing-n 9 --bearing-D 39.04 --bearing-d 7.94 --contact-angle-deg 0` 等）。脚本失败返回非 0，并输出 `status=error` 与 `missing_inputs`。核对 `operating_point`、`warnings`、`not_computed`。

3. **分析测试数据**
   ```bash
   python3 scripts/spectrum_analyze.py --input data.csv --signal-type current --motor-json motor.json --out-json result.json --out-md analysis.md
   ```
   常用参数：`--fs`、`--speed-rpm`（覆盖 motor-json 转速）、`--unit`、`--top-k`、`--tolerance-hz`、`--min-snr`、`--min-score`、`--max-order`、`--sideband-span-hz`、`--envelope-band-hz LOW,HIGH`、`--envelope-max-freq-hz`、`--fft-backend auto|numpy|stdlib`、`--symptom "现象描述"`。
   - 不提供 `--motor-json` 时脚本只做通用峰值/谱分析，返回 `missing_inputs` 且不生成依赖电机参数的故障候选；不要把“无候选”解释为“设备正常”。
   - `--motor-json` 参数不足或冲突时脚本返回非 0 并列出缺项/冲突，不要绕过脚本自行补参数。

4. **三相电流序分量与 Park 矢量（可选分支）**
   输入为三相电流（CSV 恰有 3 个通道按列顺序视作 ABC，或用 `--columns ia,ib,ic` 显式指定）时：
   ```bash
   python3 scripts/three_phase_analyze.py --input three_phase.csv --f1-hz 50 --columns ia,ib,ic \
     --out-json three_phase.json --out-md three_phase.md
   ```
   输出各相基波幅值/相位/THD、基波对称分量（正序/负序/零序及 |I2|/|I1|、|I0|/|I1|）、Clarke αβ 矢端轨迹椭圆度与同步旋转 dq 的 2·f1 分量。未给 `--f1-hz` 时读取 `--motor-json` 的 `operating_point.f1_hz`，再没有则用 A 相频谱最大峰估计并在 `warnings` 说明。负序/零序占比不内置合格阈值，按机型、负载与标准核对。

5. **生成结构化中文报告草稿**
   ```bash
   python3 scripts/report_render.py --analysis-json result.json --out-md report.md --symptom "现场现象描述"
   ```
   `spectrum_analyze.py --out-md` 也会调用同一渲染器。报告包含：现象→数据→特征频率→各通道专项分析→候选故障排序与证据→建议补测项→局限与免责声明；渲染时自动校验所有 `[证据: JSON路径]` 可解析，校验失败返回非 0。

6. **只引用脚本输出并写清边界**
   - 回答中引用的频率、幅值、占比、SNR、THD、匹配分必须来自 `result.json`/报告字段，并注明证据路径；不要补造缺失数值。
   - 匹配分是证据加权排序（0–1），不是故障概率；结论用“倾向于/提示/需复核”等措辞，不写确诊。
   - 必须说明关键前提：采样率/时长/分辨率、容差、稳态假设、单通道不能评估三相不平衡/负序/零序（有三相电流时改用 `three_phase_analyze.py`）、理论频率随转差/转速/轴承滑移偏移、转矩 THD 在 1× 分量近零时无意义。
   - 参数缺项或 `not_evaluated` 非空时，逐项列出“缺什么、为什么算不了、建议补什么测”，而不是下结论。

## 脚本与文件（均相对本 Skill 目录）

| 路径 | 作用 |
|---|---|
| `scripts/fault_frequencies.py` | 计算 f1、f_r、s·f1、断条边频、偏心边频、BPFO/BPFI/BSF/2×BSF/FTF、槽通过/齿槽、啮合频率等，输出 JSON+Markdown（含公式/单位） |
| `scripts/spectrum_analyze.py` | 读 CSV（单/多通道，宽表/长表），去均值/线性去趋势、Hann 窗、FFT 幅度谱、Top-K 峰值；电流边带与零偏；振动 Hilbert 包络谱；转矩阶次/THD/波动率；电压谐波/THD；候选故障排序；输出 JSON+Markdown |
| `scripts/three_phase_analyze.py` | 三相电流对称分量（I1/I2/I0 与负序/零序占比）、各相基波/THD、Clarke αβ 轨迹椭圆度、Park dq 平均幅值与 2·f1 分量；输出 JSON+Markdown 并校验证据路径 |
| `scripts/report_render.py` | 从分析 JSON 渲染中文诊断报告草稿并校验证据引用 |
| `scripts/dsp_core.py` | 纯 Python radix-2 FFT 兜底、Hilbert 包络、窗函数等（numpy 可选加速） |
| `references/diagnosis_playbook.md` | 故障手册：症状—特征频率—易混淆项—误判提醒；采样与安全注意事项 |
| `tests/` | 合成夹具（50 Hz + 断条边频电流、BPFO 冲击振动、6× 电频率转矩、已知序分量的三相不平衡电流）与可重复 unittest |

## 输入格式

### CSV（`--input`）

- 宽表（单/多通道）：`time,signal` 或 `time,ch_a,ch_b,...`；每列一个通道。
- 三相电流宽表：`time,ia,ib,ic`（恰有 3 个通道时按列顺序视作 ABC，可用 `--columns ia,ib,ic` 明确指定并核对相序）。
- 长表（多通道）：`time,signal,channel`（列名也可为中文 `时间,信号,通道`）；三相时 channel 为 ia/ib/ic 各一段。
- 单列 `signal` 且无 time 列时必须提供 `--fs`。
- 数据必须为有限数值；`time` 必须严格递增且近似均匀采样（最大间隔偏差 ≤5%，≤1% 时仅提醒）；非均匀数据请先重采样。
- 振动包络默认全频带 Hilbert 包络；如已知结构共振频带，建议用 `--envelope-band-hz LOW,HIGH`（Hz）。

### 电机 JSON（`--motor-json`）

可以是原始参数对象，或 `fault_frequencies.py` 的输出（自动读取其中 `inputs`）。原始参数示例：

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

- 感应电机：`speed_rpm`、`f1_hz`、`slip` 至少两项；三项都给会做一致性校验。PMSM：`speed_rpm` 或 `f1_hz` 至少一项，`slip` 省略或 0。
- `bearing` 若提供，`n`、`D`、`d`、`contact_angle_deg` 必须齐全；`D`、`d` 同单位；`0 ≤ contact_angle_deg < 90`。
- `spectrum_analyze.py --speed-rpm` 覆盖 motor-json 转速时的规则：PMSM 丢弃旧 `f1_hz` 由转速重算；感应电机若同时有 `f1_hz` 与 `slip` 则保留 `f1_hz` 并按新转速重算转差（若只有 `slip` 则保留 `slip` 反推 `f1_hz`）。

## 关键判读规则（必须遵守）

- **电流**：断条边频 `f1·(1±2s)`（下边频通常更显著）；偏心电流边频 `f1±k·f_r`；零偏检查看去均值前的 `raw_mean`、`offset_ratio`、`dc_mean_snr`。单通道电流不能判定匝间短路/退磁/三相不平衡（报告会列 `non_frequency_faults`）。
- **振动**：原始谱看 1×/2×/3×f_r、2×f1（不平衡磁拉力参考）、啮合频率；包络谱看 BPFO、BPFI（±f_r 边带）、2×BSF、FTF。必须核对轴承几何与转速；滑移/传递路径会导致偏差。
- **转矩**：同时输出相对电频率 f1 与机械转频 f_r 的阶次表；6×/12× 电频率是三相电机常见转矩脉动阶次；齿槽转矩基频为 `LCM(Q_s, 2p)·f_r`；THD 以 1× 分量为基波，1× 分量未达可信阈值时返回 `null`，应看 `ripple_rate_pct` 与各阶次幅值。
- **电压**：输出基频谐波与窄带 THD；PWM 电压的 THD 受阶次上限/开关频率影响，需结合拓扑，不等同于供电质量结论。
- **三相电流（`three_phase_analyze.py`）**：基波对称分量 `I1=(A+aB+a²C)/3`、`I2=(A+a²B+aC)/3`、`I0=(A+B+C)/3`，占比为 `|I2|/|I1|`、`|I0|/|I1|`（峰值幅值比）。αβ 矢端轨迹椭圆度理论值 `(|I1|-|I2|)/(|I1|+|I2|)`，只含正/负序、不含零序；零序只在 I0 中体现（三相三线制无零序通路时 I0 应接近 0，四线制/单相负载时可能存在）。同步旋转 dq 中正序为直流、负序表现为 `2·f1` 分量。**不内置合格阈值**（限值随机型/负载/标准如 IEC 60034-26、NEMA MG 1 而异），必须先核对通道标定与相序，结论写“提示/需复核”。
- **容差**：默认 `±max(1.0 Hz, 1.5×Rayleigh)`；可用 `--tolerance-hz` 覆盖。容差过大易把邻近谐波误匹配为特征频率，结果中必须写明实际容差。
- **置信措辞**：匹配分不是概率；证据等级仅为“强提示/中等提示/弱提示”。最终结论需现场/标准试验/专家确认。
- **安全与脱敏**：提醒用户遵守电气与旋转机械安全规程；客户/项目数据先脱敏，涉密或受限数据不得上传到外部服务或公开仓库。

## 自检与测试

```bash
python3 -m unittest discover -s tests -v
```

测试使用 `tests/fixtures/` 的确定性合成信号，验证：
- 50 Hz 基频 + 46/54 Hz 断条边频 → 检出 `broken_rotor_bar`；
- BPFO 周期冲击调制 2 kHz 载波 → 包络谱检出 `bearing_outer_race`；
- 10 N·m 平均转矩 + 6×/12× 电频率 + 1× 机械转频 → 检出 `torque_ripple_6x_electrical` 等；
- 参数不足/缺失 → 非 0 返回并列出缺项，不硬下结论；
- 纯 Python FFT 后端与 numpy 后端结果一致；
- 三相电流：平衡三相 → 负序/零序≈0、椭圆度≈1；给定幅值不平衡 → 负序占比与解析值一致；注入 20% 零序 → `I0/I1≈20%`；正序 5 A + 负序 1 A → `I2/I1≈20%`、椭圆度≈4/6；`--columns` 缺省/错误与相序对调时的告警。

## 输出示例（节选）

```text
{"status": "ok", "out_json": "result.json", "out_md": "analysis.md", "n_channels": 1, "n_candidates_per_channel": [1]}
```

报告候选片段：

```text
#### 1. 转子断条（笼条/端环回路异常）（`broken_rotor_bar`）
- 结论：倾向 **转子断条（笼条/端环回路异常）**；匹配分 0.9169（强提示）。... [证据: channels[0].candidates[0]]
  - `broken_bar_lower_sideband` 断条下边频 (1-2s)·f1：理论 46 Hz，实测 46.0001 Hz... [证据: channels[0].candidates[0].evidence[0]]
```

## 依赖与平台

- Python 3.9+；核心脚本仅用标准库，**numpy 可选**（安装后 `--fft-backend auto` 自动加速；`--fft-backend stdlib` 强制纯 Python radix-2 FFT）。无 numpy 环境可直接运行。
- Python 路径从脚本自身目录解析（`scripts/` 内相互导入），不依赖当前工作目录；所有输入/输出用显式路径参数，失败返回非 0。
- 在 Windows 上可用 `py -3` 代替 `python3`。
