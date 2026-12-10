# 实物台账契约、`subject` 作用域隔离与三档门禁规范

通用手册分级、逐脚验证、供电树/时序审查及固件分析直接遵循 `<UPSTREAM_DIR>` 对应技能规范；本文档仅定义 `ours/` 补丁层新增的**实物证据台账 Schema、跨对象作用域隔离规则，以及 `functional_reproduction` / `board_recovery` 确定性门禁判据**。

---

## 一、`hardware-dossier.json` 结构与相对路径契约

台账内所有文件路径（`rel_path`）一律存储相对于 `--case-dir` 的 POSIX 路径（如 `originals/top.png`、`derived/VW-001_EV-001.png`），严禁含盘符、`..` 或前导斜杠，确保案例整目录迁移后原样可复验。

### 核心字段增量契约

1. **`evidence`**（原件证据）：
   - `evidence_id`（`EV-001`）、`kind`（`image | firmware | measurement_csv | datasheet | schematic | document | statement`）
   - `source_type`：`photo | measurement | datasheet | firmware | schematic | reference_project | user_statement`（`.SchDoc/.esch2/.dsn` 默认推导 `kind=schematic, source_type=schematic`，`.epro2/.PrjPcb/.PcbDoc` 默认推导 `source_type=reference_project`）
   - **`subject`（证据所属对象，必填，默认 `"target_board"`）**：
     - `"target_board"`：采自当前这块待测实物样板的照片、实测或提取固件；
     - `"reference_project:<name>"`：相似开源板/参考工程（如 `.epro2` 及 `parse_epro2.py` 解析产物）；
     - `"datasheet_generic:<part>"`：芯片通用原厂手册或公版应用笔记；
     - `"firmware_build:<ver>"`：未确认与当前样板修订版 100% 绑定的外部固件包。
   - `rel_path`、`sha256`、`side`（`top | bottom | edge | oblique | n/a | unknown`）、`scale_mm_per_px`（未标定必为 `null`）。
2. **`measurements`**（`MS-001`）：继承所属 CSV 证据的 `subject`，保存 `mode`、`probe_a`、`probe_b`、`value`（浮点数、`"OL"` 或 `"unknown"`）及 `flags`。
3. **`claims`**（断言）：
   - `claim_id`（`CLM-001`）
   - `claim_type`：`pin_net | power_rail | rail_value | module_role | interface_pinout | clock_boot | acceptance_criterion | dimension_mm | board_dimension | netlist | layer_copper | ic_pinout_def | general`
   - `domain`：`power_tree | core_ics | external_interfaces | clock_and_boot | acceptance_criteria | dimensions | netlist | layer_copper | general`
   - **`subject`**：断言归属对象（默认 `"target_board"`；若记录参考板自身拓扑则标 `"reference_project:<name>"`）
   - `topic`（简短对象说明，兼容旧字段描述）与 `statement`（具体结论）
   - `status`：`verified | candidate | inferred | conflicted`
   - `evidence_ids`：引用的 `EV-xxx` / `MS-xxx` 列表（`pin_net` 另须提供 `component_id`、`pin`、`net`）。

---

## 二、二维证据与 `subject` 作用域隔离硬规则

| 规则代号 | 确定性判据 | 拦截错误码 |
|---|---|---|
| `R-REF` | 所有被引用的 `EV-xxx`、`MS-xxx`、`VW-xxx`、`comp_id`、`claim_id`、`sub_id` 必须存在且无重复；`originals/` 文件哈希须与登记一致。 | `dangling_reference` / `tampered_original` |
| `R-SUBJECT` | **待测板板级事实隔离**：凡 `claim.subject == "target_board"` 且 `status == "verified"` 的板级断言（`pin_net`、`power_rail`、`rail_value`、`interface_pinout`、`clock_boot`、`dimension_mm`、`board_dimension`、`netlist`、`layer_copper` 等，不含纯芯片封装定义 `ic_pinout_def` 與纯需求指标），其 `evidence_ids` 中**至少须包含 1 项 `subject == "target_board"` 且 `source_type in {"photo", "measurement"}` 的本板实物证据**。单凭 `reference_project:*`（相似 `.epro2`）或 `datasheet_generic:*` 强标为本板 `verified` 一律报错拦截！ | `missing_target_board_physical_evidence` / `datasheet_only_board_claim` |
| `R-PIN-NET` | 本板 `pin_net` 标为 `verified` 须同时具备：① 对应元件 `status == "verified"`（型号明确）；② `pin1_status == "verified"`；③ 含本板 `photo` 或无并联歧义的 `measurement`（禁止单靠带 `parallel_or_low_ohm_check_required` 的蜂鸣导通记录）。 | `unverified_pin_net_prerequisite` / `continuity_only_parallel_check_unresolved` |
| `R-MM-CAL` | `board_meta.dimensions_mm` 非空数值或 `dimension_mm` / `board_dimension` 断言，必须绑定 `subject == "target_board"` 的实测证据或 `scale_mm_per_px > 0` 的已标定照片。 | `uncalibrated_mm_dimension` |

---

## 三、三档目标门禁与 `netlist` / `layer_copper` 独立判定

### 1. `analysis_only`（默认档位）
只要通过结构闭环与二维证据诚实性核验（参考板对照与公版推测老实记为 `candidate` / `inferred`，实物盲区记入 `unknowns`），即以退出码 `0` 确定性生成带网格定位补拍/补测步骤的阶段版 `HARDWARE.md`。

### 2. `functional_reproduction`（功能等价复现门禁）
`report --gate functional_reproduction` 要求：0 结构/隔离错误、0 `conflicted`、0 个针对 `functional_reproduction` 的未决未知项，且 `coverage` 中 **5 个必答域**（`power_tree`、`core_ics`、`external_interfaces`、`clock_and_boot`、`acceptance_criteria`）均非空并由 **`subject == "target_board"` 的 `verified` 断言**或 **`approved_by_user == true` 的 `substitutions`** 支撑（防 `unknowns: []` 空数组假通过）。

### 3. `board_recovery`（原板恢复门禁：独立区分 `netlist` 与 `layer_copper`）
`report --gate board_recovery` 除核查 0 冲突、0 阻塞未知项、`revision_silkscreen != "unknown"`、`orientation_verified == true`（双面及以上板须含本板 `top` 与 `bottom` 照片）及非空合法 `recovery_scope`（仅限 `dimensions`、`netlist`、`layer_copper`，禁填 `"像素级 1:1"`）外，对多层板（`layers >= 4` 或 `layers == "unknown"`）执行严格分层判定：

| `recovery_scope` 子项 | 放行条件 | 多层板（`layers >= 4`）独立判定边界 |
|---|---|---|
| `dimensions` | 本板标定比例尺（`scale_mm_per_px > 0`）或卡尺实测证据 + 完整 `dimensions_mm` + 本板 `verified` 尺寸断言 | 与层数无关，只认本板标定/实测证据 |
| `netlist`（端点连接网表） | 明确正整数 `layers` + 全部原板元件 `verified`（禁拿正向 `substitutions` 冒充）+ 本板 `verified` 网表断言 | **允许由完整端点导通实测覆盖放行**：当 `coverage.netlist.full_continuity_coverage == true` 且绑定了 `subject == "target_board"` 的实测证据（或已具备内层几何证据）时，可放行 `netlist`；否则报 `multilayer_netlist_coverage_missing` 拦截。 |
| `layer_copper`（逐层铜皮几何） | 明确正整数 `layers` + 本板 `scale_mm_per_px > 0` 标定 + 本板 `verified` 铜层断言 | **单靠导通表测通断绝不放行 `layer_copper`**！必须同时具备 `coverage.layer_copper.inner_layer_geometry_covered == true` 且 `board_meta.inner_layer_evidence_ids` 绑定至少 1 项 `subject == "target_board"` 的内层几何图像证据，否则报 `multilayer_inner_geometry_missing` 硬性拦截！ |

普通个人无法获取多层板内层。层数 ≥4 或未知时严禁臆造内层铜皮走线，默认采用 `analysis_only`，或测清关键端点后按 `functional_reproduction` 正向等价重画。

两种复现门禁都要求本板照片或测量。每条用于功能域覆盖的断言须属于该域并关联本板实物证据，通用芯片脚位定义不能支撑功能域。器件身份与一脚方向分别核验各自引用的本板实物证据。
