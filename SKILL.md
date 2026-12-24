---
name: rea-pcb
description: >-
  PCB 与电子设备逆向分析及复现方案推导技能。采用“薄纪律路由 + 上游完整性核验与版本记录 + 实物补丁门禁”架构，
  协同照片、丝印、参考工程、固件与万用表实测记录输出原理分析、补证计划或门禁签发方案。
---

# REA-PCB · 薄纪律总控路由

本技能作为硬件逆向总控层：通用手册核查、电路功能与时序梳理、固件/信号分析直接路由至 `<UPSTREAM_DIR>` 下按实际版本核验的 4 个只读开源技能；实物证据锁存、跨对象隔离与复现门禁由本地核验脚本执行。使用 `python` 运行 [scripts/rea_pcb.py](scripts/rea_pcb.py)，不启用 MCP。

## 分工与按需加载

主 Agent 管理实物、案卷和最终判定。需要外查公开资料时，按[独立检索任务](agents/research.md)派一个不继承主对话的检索 Agent，主 Agent 只收摘要和来源，按需核对原文。已是检索 Agent 时只做检索，不再派发。纯本地分析或已核实资料足够时不分派。
识别查[芯片与接口](references/identification.md)，记录查[证据](references/evidence.md)和[测量](references/measurement.md)，还原时查[三档判定](references/reconstruction.md)，准备转正向时查[交接规则](references/handoff.md)。

## 一、按材料路由上游技能与本地工具

首次使用运行 `python <SKILL_DIR>/scripts/sync_upstream.py`。<UPSTREAM_DIR> 默认为技能目录同级的 .rea-pcb-upstream，可用 REA_PCB_UPSTREAM_DIR 或 --upstream-dir 指定。开工前先运行 `verify-upstream` 核对来源和文件与当前提交是否一致，保留输出到案卷作为本次版本记录，再按手头材料选用对应模块（**分析期间只读，升级使用同步脚本 --update**）。
若需在本机既有目录中寻源参考资料包，先列顶层候选目录，按主控/关键芯片型号词根及 EDA 工程扩展名（`.PrjPcb/.SchDoc/.PcbDoc/.dsn/.epro2/.eprj3/.kicad_pro`）定向定位，严禁拿宽泛功能词做全盘递归内容扫描：

| 输入材料 / 当前任务 | 调用目标 | 职责边界 |
|---|---|---|
| 候选芯片型号、原厂手册、相似参考 `.epro2` 工程、固件 `DTS/Kconfig/寄存器` | `<UPSTREAM_DIR>/hw-review/SKILL.md` 及 `<UPSTREAM_DIR>/hw-review/parse_epro2.py` | 复用 Level 1–4 手册获取分级、逐 IC 全引脚核查、分压/限流/晶振负载电容验算、`.epro2` 离线拆解及软硬件引脚对齐。 |
| 局部连线或实测数据已就位，需组织原理、供电树、时序与约束 | `<UPSTREAM_DIR>/pcba-design-skills/.agents/skills/design-and-review-circuit/SKILL.md` | 复用工作原理叙述、元件功能表、供电树、电压域、复位/启动/总线归属序列，以及 `[SPEC] / [TARGET] / [TBD-MEASURE]` 约束分级。 |
| 固件镜像（`.bin/.elf`）、`sigrok` 录制波形、逆向证据链组织 | `<UPSTREAM_DIR>/rea/.agents/skills/reverse-engineer-anything/SKILL.md` | 复用固件分区/符号线索提取、录制信号解码规程及 `evidence_id / unknowns` 账本纪律（V1 无 MCP/本地解码器时接收离线结果并诚实登记缺口）。 |
| 光绘反导、公版对照、冷门丝印联查、双面透视描板外部插件 | [外部工具](references/tools.md) | 指导 `G2PCB`、`PCB转原理图`、`原理图助手`、`EasyEDA AI Assistant`、`SchemCP`、`Sprint-Layout` 等工具离线产出经 `intake` 入账。 |
| 实物原件锁存、背面镜像网格、万用表 CSV、对象隔离与门禁签发 | [证据台账](references/evidence.md) · [测量 CSV](references/measurement.md) | 执行 `subject` 作用域隔离、`continuity` 蜂鸣防误并网、三档目标门禁及 `HARDWARE.md` 唯一确定性渲染。 |

## 二、核心上游仲裁准则（公开可查 vs 实物盲区）

调用任何 `<UPSTREAM_DIR>` 技能前，必须先明确待判定断言、所属对象（`subject`）及成立所需证据类型：

1. **公开资料与既有文件可回答的问题**（如候选芯片封装脚定义、原厂 `Typical Application` 典型接法、相似参考 `.epro2` 内部网表、固件镜像内符号/设备树定义）：严格遵循上游 `hw-review`、`design-and-review-circuit`、`rea` 方法查清，不得偷懒跳过。
2. **必须依赖本块实物才能回答的问题**（如打磨/无字芯片真身、多层板内层走线、未拆测无丝印阻容值、正反面被遮挡焊点）：**覆盖上游“关键电路不准留待确认”的纯正向假设**——严禁按一般经验硬猜，一律诚实记入 `unknowns` 留在阶段报告中，仅暂停依赖该未知项的下游推断并给出网格化补拍/补测动作（如 `VW-001:B3`），其余子电路照常输出。
3. **跨对象作用域硬隔离（`subject`）**：相似参考工程（`subject: "reference_project:<name>"`）或通用手册（`subject: "datasheet_generic:<part>"`）提取出的连接，在本待测板（`subject: "target_board"`）上最高只能记为 `candidate` 或 `inferred`；升级本板板级事实为 `verified` 必须至少具备一项 `subject == "target_board"` 的实物照片或实测证据。正式签发统一由 `scripts/rea_pcb.py report --gate` 把守。

## 三、四条暂停追问红线与高压安全规范

1. **样本身份与朝向不明**：板号、修订丝印、正反面对应关系，或固件与样板对应关系不明 → 暂停跨材料拼接，先索要全景与版本特征。
2. **丝印多候选分叉或证据冲突**：模糊丝印多候选导致引脚定义不同，或走线照片与实测冲突 → 保留 `candidates` 与 `conflicted`，暂停下游定性并给出精确网格补拍/补测点位。
3. **多层板/遮挡区强求原板恢复**：`layers >= 4` 或 `layers == "unknown"` 缺完整端点导通覆盖时阻断 `netlist` 恢复；缺内层几何证据时，即使导通测全也硬性阻断 `layer_copper` 逐层铜皮恢复，除非用户确认改走 `functional_reproduction`。
4. **市电与高压储能安全红线**：涉及市电（AC 220V/110V）、一次侧高压区或大储能高压电容（`high_voltage_hazard: true`），**严禁教唆盲目上电点测**；仅采用断电安全放电后的静态测量，或接收具备隔离防护的合格人员既有记录。

## 四、案例边界、唯一 CLI 与正向交接

案例置于 `<CASE_DIR>`（`--case-dir` 显式指定，固定含 `originals/`、`derived/`、`hardware-dossier.json`、`HARDWARE.md`，内部全用相对路径；严禁写出 `--case-dir` 外、严禁写技能仓、严禁覆盖 `originals/`）。

```powershell
python <SKILL_DIR>/scripts/rea_pcb.py <verify-upstream|intake|view|import|report> ...
```

- 默认档位为 `analysis_only`；生成 `HARDWARE.md` **绝不自动触发正向建板**。
- 仅当 `report --gate functional_reproduction` 退出码为 `0` 时，允许将已核实的外部接口、BOM 与批准的 `substitutions` 作为下游正向硬件设计的定案输入。

普通个人无法获取多层板内层。层数 ≥4 或未知时严禁臆造内层铜皮走线，默认采用 `analysis_only`，或测清关键端点后按 `functional_reproduction` 正向等价重画。
丝印或排针不明时查[桌面排查手册](references/identification.md)与`<UPSTREAM_DIR>/reverse-skill/skills/hardware-security/SKILL.md`。替代选型按`<UPSTREAM_DIR>/pcba-design-skills/.agents/skills/qualify-pcba-sourcing/references/substitution-gate.md`记录。
