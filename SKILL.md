---
name: rea-pcb
description: >-
  PCB 与电子设备逆向分析及复现方案推导技能。根据硬件照片、丝印型号、固件与测量记录，
  建立二维证据台账、分析电路结构与工作原理，给出定点补拍/补测验证步骤，或按门禁签发功能等价复现与原板恢复方案。
---

# REA-PCB · 硬件逆向分析与复现推导

本技能用于从实物照片、器件丝印、固件镜像与实测记录出发，对未知或竞品 PCB 建立可溯源证据台账，推导硬件架构与电路原理，并输出阶段核验步骤或受控复现交接物。V1 仅由本规范与确定性 CLI（[scripts/rea_pcb.py](scripts/rea_pcb.py)）组成，不启用 MCP。

## 运行环境与物理边界

1. **固定解释器**：固定使用本机全局 Python `D:\Python\Python310\python.exe`（仅依赖标准库与 `Pillow >= 9`），不创建或调用任何外部虚拟环境。
2. **案例工作目录**：默认使用 `F:\REA_targets\<板名>\`，所有命令均须通过 `--case-dir` 显式传入案例根目录。标准目录结构固定为：
   - `originals/`：只读锁定的原始照片、测量 CSV、固件、手册或说明原件（登记后严禁覆盖或篡改）；
   - `derived/`：裁切、旋转、背面镜像、对比度增强及网格叠加派生图；
   - `hardware-dossier.json`：唯一结构化证据与断言真源（内部一律保存案例内 POSIX 相对路径，整夹迁移仍可复验）；
   - `HARDWARE.md`：由 `report` 子命令从 `hardware-dossier.json` 确定性渲染生成的硬件分析与门禁报告。
3. **写路径铁律**：CLI 对每次写入执行 `Path.resolve()` 校验，禁止写出 `--case-dir` 之外，禁止写入技能源码仓或全局技能挂载目录，禁止覆盖 `originals/` 下已登记原件。

## 三档目标模式（未指定一律走 `analysis_only`）

| 目标档位 | 适用场景 | 核心产出与门禁要求 |
|---|---|---|
| `analysis_only`（默认） | 初步研判、单张照片入库、原理梳理、制定补测计划 | 哪怕仅有 1 张正面照也可入库并导出阶段版 `HARDWARE.md`，诚实标记证据等级、未知项与网格化补拍/补测清单。 |
| `functional_reproduction` | 功能等价复现 / 正向替代重制（不强求还原原板内层铜皮） | `--gate functional_reproduction` 强核 **5 个必答覆盖域**（`power_tree`、`core_ics`、`external_interfaces`、`clock_and_boot`、`acceptance_criteria`）均非空且由 `verified` 断言或经确认的 `substitutions` 支撑，且阻塞未知项与冲突均为 `0`。 |
| `board_recovery` | 原板恢复（须显式声明 `recovery_scope` 子项） | `recovery_scope` 仅限 `dimensions`、`netlist`、`layer_copper` 组合（严禁使用“像素级 1:1”等伪概念）。无标定比例尺或实测尺寸禁报毫米值；`layers >= 4` 或 `layers == "unknown"` 缺内层证据与全网导通覆盖时，硬性阻断 `netlist` 与 `layer_copper` 签发。 |

完整 Schema、二维证据判据与门禁细则见 [references/evidence-and-gates.md](references/evidence-and-gates.md)；外部逆向软件、EDA 扩展插件与固件/测绘工具的 5 步协同及证据准入边界见 [references/re-tools.md](references/re-tools.md)。

## 二维证据与防抢跑规则

每条结论严格拆开**证据来源类型（`source_type`）**与**断言状态（`status`）**：
- `source_type`：`photo | measurement | datasheet | firmware | user_statement`
- `status`：`verified | candidate | inferred | conflicted`

强制约束：
1. **禁止拿手册单证冒充板级实锤**：单靠 `datasheet` 只能确认芯片通用封装引脚定义（`ic_pinout_def`）。要将“本板某位号某引脚连至某网络/电压”（`pin_net`）标为 `verified`，必须同时具备**已确认的芯片身份**、**已确认的 1 脚方向**以及**板级走线照片或万用表/示波器实测依据**；缺任一项只能标为 `candidate` 或 `inferred`。
2. **禁止 `unknowns: []` 空数组假通过**：门禁核验独立检查目标档位的必答覆盖清单，漏填或仅靠 `candidate`/`inferred` 填充必答域一律按阻塞缺口拦截。
3. **蜂鸣档防误并网**：导入 `continuity` 蜂鸣/低阻记录时自动打标 `parallel_or_low_ohm_check_required`，未排除小阻值采样电阻、电感绕组或低阻核电源并联通路前，禁止单凭蜂鸣直接将两端合并为 `verified` 同网。测量表规范见 [references/measurement-csv.md](references/measurement-csv.md)。

## 四条硬性暂停追问红线与高压安全规范

遇到以下任一情形，必须保留已有台账现场并暂停下游推导，向用户精确追问或给出安全补证动作：

1. **样本身份与朝向不明**：板号、硬件修订丝印、正反面对应关系，或固件镜像与实物样板的版本对应关系不明时，暂停跨材料拼接，先索要整板全景与版本丝印特征。
2. **丝印多候选分叉或证据冲突**：打磨/模糊丝印存在多候选型号且引脚定义不同，或照片走线与实测读数冲突时，在台账中完整保留 `candidates` 与 `conflicted` 状态，暂停下游电路定性，基于派生网格图（如 `VW-001:B3`）给出精确补拍或补测点位。
3. **多层板/遮挡区强求原板网表恢复**：对 `layers >= 4`、`layers == "unknown"` 或含 BGA/屏蔽罩/大面积铺铜遮挡的样板，在缺乏内层证据与完整导通覆盖时，若目标为 `board_recovery`（`netlist` / `layer_copper`），仅输出已证实局部子图与缺口清单，除非补齐内层证据或由用户明确确认改走 `functional_reproduction`。
4. **市电与高压储能安全红线**：凡板载或疑似涉及市电输入（AC 220V / 110V）、一次侧开关电源高压区、大储能高压电解电容或裸露危险带电导体，须在 `board_meta.high_voltage_hazard` 置 `true`，**严禁教唆用户盲目上电点测**；一律优先采用断电并确认电容安全放电后的静态测量（电阻/二极管/导通），或仅接收具备隔离防护条件的合格人员既有测量记录。

## 唯一确定性 CLI 入口

所有原件入库、视图派生、测量导入与报告签发均通过 `scripts/rea_pcb.py` 完成（禁止手写 `HARDWARE.md` 自由文本掩盖台账缺口）：

```powershell
D:\Python\Python310\python.exe E:\REA_PCB_skill\scripts\rea_pcb.py <subcommand> --case-dir F:\REA_targets\<board_name> ...
```

| 子命令 | 用途 | 关键行为 |
|---|---|---|
| `intake` | 初始化案例目录并登记原件 | 将照片/固件/手册/测量原件锁入 `originals/`（拒绝覆盖不同哈希同名文件），实算 `SHA-256` 与图像宽高，记录 `side` 与 `scale_mm_per_px`（无标定置 `null`），分配 `EV-xxx`。 |
| `view` | 生成对齐与定位派生视图 | 支持 `--crop x,y,w,h`、`--rotate <0\|90\|180\|270>`、`--mirror-h`（背面水平镜像对齐正面过孔坐标）、`--contrast <factor>`、`--grid <rows>x<cols>`，写入 `derived/` 并记录回溯原图像素映射；无标定时拒绝输出毫米标注（`--annotate-mm`）。 |
| `import` | 导入标准测量 CSV | 校验标准列，锁定原件哈希，空值保留 `unknown`，对 `continuity` 蜂鸣/低阻读数自动附加 `parallel_or_low_ohm_check_required` 标记并写入 `MS-xxx`。 |
| `report` | 强校验台账并渲染 `HARDWARE.md` | 核查 ID 闭环、二维证据规则、毫米标定依据与必答覆盖度，从 `hardware-dossier.json` 确定性生成 `HARDWARE.md`。支持 `--goal` 与 `--gate`；门禁未过时写出带醒目阻塞清单的阶段报告并返回退出码 `1`。 |

## 与下游正向硬件设计的交接边界

1. 渲染生成 `HARDWARE.md` 属于逆向归档与核验动作，**绝不自动触发正向建库、画原理图或画 PCB**。
2. 仅当执行 `report --gate functional_reproduction` 校验通过且进程退出码为 `0` 时，方可将该案例中已核实的外部接口定义、关键器件 BOM 及用户确认的 `substitutions` 替代决策，作为下游正向硬件设计流程的定案输入。
