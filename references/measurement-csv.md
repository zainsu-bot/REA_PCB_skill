# 标准测量 CSV 格式与蜂鸣导通防误判规范

`rea_pcb.py import` 接收标准 UTF-8（兼容 UTF-8 BOM）CSV 测量表，将原件只读锁入 `originals/` 后解析为结构化 `MS-xxx` 记录写入 `hardware-dossier.json`。

---

## 一、固定表头与字段定义

CSV 首行必须包含以下 8 列（列名精确匹配）：

```csv
row_id,mode,probe_a,probe_b,value,unit,condition,note
```

| 列名 | 必填 | 取值规范 | 说明 |
|---|---|---|---|
| `row_id` | 是 | 文件内唯一非空字符串（如 `R01`、`M-001`） | 原始行追踪标识 |
| `mode` | 是 | `voltage \| resistance \| diode \| continuity` | 测量档位（大小写不敏感，入库统一转小写） |
| `probe_a` | 是 | 红表笔 / 测试点标识（如 `J1.1`、`U2.2`、`VW-001:B3:P1`） | 被测端点 A（`diode` 与 `voltage` 档代表正表笔端） |
| `probe_b` | 是 | 黑表笔 / 参考点标识（如 `J1.4(GND)`、`U1.24`） | 被测端点 B / 参考地 |
| `value` | 否 | 数值、`OL`、`beep`，或留空 | **留空、`unknown`、`n/a` 一律原样记为 `"unknown"`，严禁自动转成 `0`** |
| `unit` | 否 | 如 `V`、`mV`、`ohm`、`kohm`、`V_drop` | 物理单位说明 |
| `condition` | 否 | 如 `power_off_discharged`、`powered_5v0_idle` | 测量时样板供电与放电状态 |
| `note` | 否 | 自由备注 | 量程、表笔极性或现场现象补充 |

### 标准示例

```csv
row_id,mode,probe_a,probe_b,value,unit,condition,note
R01,voltage,J1.1,J1.4,5.02,V,powered_5v0_idle,External 5V bench supply current limit 100mA
R02,voltage,U2.2,J1.4,3.31,V,powered_5v0_idle,LDO output tab voltage
R03,resistance,U1.44,J1.4,10.02,kohm,power_off_discharged,BOOT0 pulldown resistor path
R04,continuity,J1.4,U2.1,0.2,ohm,power_off_discharged,Buzzer beeped between header pin4 and LDO pin1
R05,diode,J1.4,J1.1,0.58,V_drop,power_off_discharged,Red probe on GND checking ESD/body diode
R06,voltage,U1.7,J1.4,,V,power_off_discharged,Pending probe after macro check
```

---

## 二、蜂鸣导通档（`continuity`）防误判规则

手持万用表蜂鸣导通档通常在回路阻抗低于 `10 Ω ~ 50 Ω` 时发声。实物逆向中，以下元件与拓扑极易触发假“直连同网”：
- `0 Ω` 跨接电阻、`10 mΩ ~ 1 Ω` 电流采样分流电阻；
- 功率电感、磁珠（DCR 常为几十毫欧至数欧姆）及变压器绕组；
- 低压大电流核电源轨（如 MCU / SoC / GPU 的 `VDD_CORE` 对 `GND` 静态阻抗可能仅数欧姆）。

### CLI 强制处理机制
1. **自动附加复核标记**：当 `mode == "continuity"` 且读数为导通状态（如 `beep`、`buzz`、`short`、`pass` 或数值 `<= 50.0`）时，`rea_pcb.py import` 自动为该条 `MS-xxx` 附加：
   - `flags: ["parallel_or_low_ohm_check_required"]`
   - `net_merge_allowed_alone: false`
2. **禁止单证直升 `verified` 同网**：`rea_pcb.py report` 校验 `claim_type == "pin_net"` 的 `verified` 断言时，若其唯一的板级证据是带 `parallel_or_low_ohm_check_required` 标记的 `continuity` 记录（无照片实铜走线佐证，也无低阻电阻档精测/上电电位差复核），直接拦截报错 `continuity_only_parallel_check_unresolved`。
3. **消歧复核方法**：
   - 对照微距照片追踪两端之间是否跨过磁珠、电感、采样电阻或 `0 Ω` 电阻；
   - 切至万用表最小电阻档（先短接表笔归零扣除表笔线阻 `0.1 ~ 0.3 Ω`）比较跨件前后的毫欧级差异。

---

## 三、测量安全前提

- 若样板涉及市电（AC 220V/110V）、PFC 母线或高压储能电容（`high_voltage_hazard == true`），**禁止制定盲目上电 `voltage` 点测计划**；
- 静态测量（`resistance` / `diode` / `continuity`）前必须先断开全部外部供电并确认高压储能电容已泄放至安全电压，避免损坏仪表或危及人身安全。
