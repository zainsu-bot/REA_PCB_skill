# 实物台账契约、`subject` 作用域隔离规范

本页定义实物证据台账和对象隔离规则。通用手册分级、逐脚验证及供电树与时序审查按对应上游技能执行。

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
| `R-SUBJECT` | **待测板板级事实隔离**：凡 `subject == "target_board"` 且 `status == "verified"` 的板级断言（除纯封装定义 `ic_pinout_def` 与纯需求指标外），其 `evidence_ids` **至少须含 1 项本板实物 `photo` 或 `measurement`**；单凭 `reference_project:*` 或 `datasheet_generic:*` 标为 `verified` 一律拦截。 | `missing_target_board_physical_evidence` / `datasheet_only_board_claim` |
| `R-PIN-NET` | 本板 `pin_net` 标为 `verified` 须同时具备：① 对应元件 `status == "verified"`（型号明确）；② `pin1_status == "verified"`；③ 含本板 `photo` 或无并联歧义的 `measurement`（禁止单靠带 `parallel_or_low_ohm_check_required` 的蜂鸣导通记录）。 | `unverified_pin_net_prerequisite` / `continuity_only_parallel_check_unresolved` |
| `R-MM-CAL` | `board_meta.dimensions_mm` 非空数值或 `dimension_mm` / `board_dimension` 断言，必须绑定 `subject == "target_board"` 的实测证据或 `scale_mm_per_px > 0` 的已标定照片。 | `uncalibrated_mm_dimension` |

---

目标范围与签发条件见[电路还原](reconstruction.md)。
