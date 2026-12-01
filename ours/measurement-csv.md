# 标准测量 CSV 格式与蜂鸣导通防误判补丁规范

`ours/scripts/rea_pcb.py import` 接收标准 UTF-8（兼容 UTF-8 BOM）8 列 CSV，将原件锁入 `originals/` 后生成 `MS-xxx` 记录写入 `hardware-dossier.json`。

## 一、固定 8 列表头契约

```csv
row_id,mode,probe_a,probe_b,value,unit,condition,note
```

- `row_id`（文件内唯一）、`probe_a`（红表笔/端点 A）、`probe_b`（黑表笔/参考端 B）均必填非空；
- `mode` 仅限：`voltage | resistance | diode | continuity`（大小写不敏感）；
- **空值铁律**：`value` 留空、`unknown`、`n/a` 一律原样保存为 `"unknown"`，严禁转成 `0`；开路 `OL` 原样记为 `"OL"`；
- 默认导入的测量记录 `subject` 为 `"target_board"`（也可通过 `--subject` 指定其他被测参照物）。

## 二、`continuity` 蜂鸣档防误并网规则

万用表蜂鸣档常在 `< 10 Ω ~ 50 Ω` 发声，采样电阻、`0 Ω` 跨接电阻、电感/磁珠绕组及低阻核电源轨极易被误判为直连同网：

1. 当 `mode == "continuity"` 且读数为导通（`beep`、`buzz`、`short`、`pass` 或数值 `<= 50.0`）时，CLI 自动打标 `flags: ["parallel_or_low_ohm_check_required"]` 且置 `net_merge_allowed_alone: false`，绝不自动合并网络。
2. `report` 强核：若本板 `pin_net` 的 `verified` 断言仅依赖带 `parallel_or_low_ohm_check_required` 的蜂鸣记录（无本板走线照片，也无扣除表笔线阻后的毫欧级 `resistance` / 上电 `voltage` 消歧证据），直接拦截报错 `continuity_only_parallel_check_unresolved`。

## 三、高压安全前提

若 `board_meta.high_voltage_hazard == true`（涉及市电 AC 220V/110V 或高压储能电容），严禁安排盲目带电 `voltage` 点测；静态测量前必须断电并确认母线储能电容安全泄放完毕。
