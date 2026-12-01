# 台账 Schema、二维证据判据与三档门禁规范

本文档定义 `hardware-dossier.json` 的标准结构、`rea_pcb.py report` 执行的确定性校验判据，以及三类目标档位的签发契约。

---

## 一、`hardware-dossier.json` 顶层结构契约

台账内所有文件路径字段（`rel_path`）必须为相对于 `--case-dir` 的 POSIX 相对路径（如 `originals/top.png`、`derived/VW-001_EV-001.png`），严禁出现盘符、`..` 或前导斜杠，确保案例目录整夹迁移后仍可原样复验。

```json
{
  "schema_version": "1.0",
  "board_meta": {
    "board_name": "DEMO-CTRL-V1",
    "revision_silkscreen": "REV 1.2",
    "layers": 4,
    "orientation_verified": false,
    "high_voltage_hazard": false,
    "safety_notes": "",
    "default_goal": "analysis_only",
    "recovery_scope": [],
    "inner_layer_evidence_ids": [],
    "calibration": {
      "calibrated": false,
      "evidence_ids": [],
      "note": ""
    },
    "dimensions_mm": {
      "width_mm": null,
      "height_mm": null,
      "thickness_mm": null,
      "evidence_ids": []
    }
  },
  "evidence": [],
  "derived_views": [],
  "measurements": [],
  "components": [],
  "claims": [],
  "unknowns": [],
  "coverage": {},
  "substitutions": []
}
```

### 关键集合字段定义

1. **`evidence`**（由 `intake` / `import` 登记锁定，或人工补充 `user_statement`）：
   - `evidence_id`：唯一稳定标识，如 `EV-001`
   - `kind`：`image | firmware | measurement_csv | datasheet | document | statement`
   - `source_type`：`photo | measurement | datasheet | firmware | user_statement`
   - `rel_path`：`originals/<filename>`（仅 `source_type == "user_statement"` 且 `kind == "statement"` 时允许为 `null`，其余类型必填并实时核验 `sha256`）
   - `sha256`：原件 64 位十六进制 SHA-256（防篡改核验依据）
   - `side`：`top | bottom | edge | oblique | n/a | unknown`
   - `width_px` / `height_px`：图像像素宽高（非图像为 `null`）
   - `scale_mm_per_px`：经标尺或已知物理基准标定的像素比例（正浮点数）；**未标定时必须为 `null`**
2. **`derived_views`**（由 `view` 生成并记录）：
   - `view_id`（如 `VW-001`）、`parent_evidence_id`、`rel_path`（`derived/...`）、`sha256`、`operations`（`crop`、`rotate_deg`、`mirror_h`、`contrast`、`grid`）、`output_size_px` 及 `coord_mapping`（记录派生视图任意像素与网格单元 `A1..Z99` 回溯至原图像素框的精确映射）。
3. **`measurements`**（由 `import` 从标准 CSV 生成）：
   - `meas_id`（如 `MS-001`）、`evidence_id`、`row_id`、`mode`（`voltage | resistance | diode | continuity`）、`probe_a`、`probe_b`、`value`（浮点数、`"OL"` 或 `"unknown"`）、`unit`、`condition`、`note`、`flags`。
4. **`components`**：
   - `comp_id`（位号或临时编号，如 `U1`、`IC_TOP_B3`）
   - `category`、`package`、`marking`、`part_number`（未确认为 `"unknown"`）、`candidates`（候选型号数组）
   - `side`（`top | bottom | unknown`）、`grid_loc`（如 `VW-001:B3`）
   - `pin1_status`：`verified | candidate | inferred | unknown`
   - `pin1_evidence_ids` / `identity_evidence_ids`：引用 `EV-xxx` 或 `MS-xxx`
   - `status`：`verified | candidate | inferred | conflicted`
   - `substitution_id`：若走正向替代选型，指向 `substitutions` 中的 `sub_id`（否则为 `null`）
5. **`claims`**：
   - `claim_id`（如 `CLM-001`）
   - `claim_type`：`pin_net | power_rail | module_role | interface_pinout | clock_boot | acceptance_criterion | dimension_mm | netlist | layer_copper | ic_pinout_def | general`
   - `domain`：`power_tree | core_ics | external_interfaces | clock_and_boot | acceptance_criteria | dimensions | netlist | layer_copper | general`
   - `subject`、`statement`
   - `status`：`verified | candidate | inferred | conflicted`
   - `evidence_ids`：支撑该断言的 `EV-xxx` / `MS-xxx` 列表
   - 当 `claim_type == "pin_net"` 时，还须提供 `component_id`、`pin`、`net` 字段。
6. **`unknowns`**：
   - `unknown_id`（如 `UNK-001`）、`title`、`detail`、`grid_loc`、`next_action`
   - `status`：`open | resolved`
   - `blocking_for`：受该未知项阻塞的目标档位列表（省略时默认为 `["functional_reproduction", "board_recovery"]`，防止遗漏标注导致带病过关）。
7. **`substitutions`**（显式正向替代选型）：
   - `sub_id`（如 `SUB-001`）、`target_ref`（如 `U1`）、`original_observation`、`replacement_part`、`rationale`、`verification_plan`、`approved_by_user`（布尔值）、`evidence_ids`。

---

## 二、二维证据解耦与强校验规则

校验器强制区分**证据来源类型（`source_type`）**与**断言状态（`status`）**：

| 规则编号 | 校验判据 | 违规后果 |
|---|---|---|
| `R-REF` | 台账中引用的所有 `EV-xxx`、`MS-xxx`、`VW-xxx`、`comp_id`、`claim_id`、`sub_id` 必须真实存在且无重复 ID；`originals/` 原件哈希必须与登记一致。 | 直接报 `dangling_reference` / `tampered_original`，退出码 `1`。 |
| `R-VER-MIN` | 任何 `status == "verified"` 的断言必须至少绑定 1 条有效证据；物理电路事实禁止单靠 `user_statement` 标为 `verified`（`acceptance_criterion` 验收工况定义除外）。 | 报 `unsubstantiated_verified_claim`，退出码 `1`。 |
| `R-DATASHEET` | 单靠 `datasheet`（或 `datasheet + user_statement`）仅允许将 `claim_type == "ic_pinout_def"`（芯片通用封装脚位定义）标为 `verified`；任何板级连接、供电、接口、时钟或尺寸断言若无 `photo` / `measurement` / `firmware` 板级证据，严禁标为 `verified`。 | 报 `datasheet_only_board_claim`，退出码 `1`。 |
| `R-PIN-NET` | `claim_type == "pin_net"` 要标为 `verified`，必须**同时满足三项前提**：① 对应元件 `status == "verified"` 且 `part_number != "unknown"`；② 对应元件 `pin1_status == "verified"` 且有 `pin1_evidence_ids`；③ 断言自身包含 `photo` 或 `measurement` 证据，且不能仅靠带 `parallel_or_low_ohm_check_required` 标记的单一蜂鸣导通记录。缺任一项只能标 `candidate` 或 `inferred`。 | 报 `unverified_pin_net_prerequisite` 或 `continuity_only_parallel_check_unresolved`，退出码 `1`。 |
| `R-MM-CAL` | `board_meta.dimensions_mm` 中任何非空毫米尺寸或 `claim_type == "dimension_mm"` 断言，必须绑定 `measurement` 实测证据或 `scale_mm_per_px > 0` 的已标定图像证据。 | 报 `uncalibrated_mm_dimension`，退出码 `1`。 |

---

## 三、三档门禁与必答覆盖度清单

### 1. `analysis_only`（默认档位）
- **目的**：输出当前已知电路拓扑、证据分级、未知冲突及下一步网格化补拍/补测指令。
- **放行条件**：台账通过结构闭环与二维诚实性校验（未实锤推断老实标为 `candidate` / `inferred`，未知缺口登记在 `unknowns`），哪怕仅有 1 张正面照也能以退出码 `0` 导出阶段版 `HARDWARE.md`。

### 2. `functional_reproduction`（功能等价复现门禁）
执行 `report --gate functional_reproduction` 时，必须同时满足：
1. 结构闭环与二维证据规则 0 错误；
2. 全表无 `status == "conflicted"` 的元件或断言；
3. 无 `status == "open"` 且 `blocking_for` 含 `"functional_reproduction"` 的未知项；
4. `coverage` 字典中以下 **5 个必答覆盖域**全部显式填写非空 `summary`，且各自至少绑定 1 条有效 `verified` 断言或 `approved_by_user == true` 的 `substitutions`（即使 `unknowns == []` 空数组，漏填任一域仍直接判为阻塞失败）：
   - `power_tree`：输入供电、各级稳压/转换轨、地参考与上电关系；
   - `core_ics`：主控/关键功能芯片明确型号，或显式批准的 `design_substitution` 正向替代型号及封装/外围兼容依据；
   - `external_interfaces`：对外接插件/焊盘物理脚位、信号方向与电平域；
   - `clock_and_boot`：主时钟/晶振频率、复位与启动模式配置（如 `BOOT0` 上下拉）；
   - `acceptance_criteria`：可量化、可复测的功能等价验收工况与指标。

### 3. `board_recovery`（原板恢复门禁）
执行 `report --gate board_recovery` 时，必须同时满足：
1. 结构闭环与二维证据规则 0 错误，0 冲突，0 个针对 `board_recovery` 的未决未知项；
2. 样板版本丝印明确（`revision_silkscreen != "unknown"`），正反面方向已核实（`orientation_verified == true`；双面及以上板须同时具备 `top` 与 `bottom` 图像证据）；
3. `board_meta.recovery_scope` 非空且仅取自 `["dimensions", "netlist", "layer_copper"]`（严禁填写 `"1:1"`、`"像素级 1:1"`、`"pixel_1_to_1"`）；
4. 按所声明的 `recovery_scope` 逐项强核：
   - **`dimensions`**：具备已标定比例尺（`scale_mm_per_px > 0`）或卡尺实测证据，`dimensions_mm` 宽高完整，且 `coverage.dimensions` 由 `verified` 断言支撑；
   - **`netlist`**：`layers` 必须为明确正整数（禁止 `"unknown"`）；原板全部登记器件均须确认原型号（禁止用正向 `substitutions` 冒充原板网表恢复）；**当 `layers >= 4` 时，必须具备非空 `inner_layer_evidence_ids` 内层证据且 `coverage.netlist.inner_layers_resolved == true` 加上 `verified` 断言支撑，否则直接硬性拦截（`multilayer_inner_coverage_missing`）**；
   - **`layer_copper`**：`layers` 为明确正整数、具备比例尺标定、`coverage.layer_copper` 已由 `verified` 断言支撑；`layers >= 4` 同样须具备覆盖内层的 `inner_layer_evidence_ids` 且 `inner_layers_resolved == true`，否则硬性拦截。

---

## 四、正向硬件设计松耦合交接契约

- 任何时候运行 `report` 生成 `HARDWARE.md` 均只落盘于当前 `--case-dir`，不修改任何外部 EDA 工程，也不自动启动下游建板流程。
- 仅当 `report --gate functional_reproduction` 返回退出码 `0`（报告头部印有 `GATE PASSED: functional_reproduction`）时，允许提取台账中已核实的 `external_interfaces`、`components`（含 `substitutions`）与 `power_tree` 作为下游正向硬件设计的主控选型与接口约束定案输入。
