# 电路还原与目标判定

先按[证据台账](evidence.md)核对断言所属对象和[测量记录](measurement.md)。按电源树、核心芯片、接口和时钟启动逐块梳理，未验证端点列入补测清单。输出范围由以下目标限定，转交前另核[网表交接](handoff.md)。

## 三档目标门禁与 `netlist` / `layer_copper` 独立判定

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
