# 逆向成果与正向网表交接

先按[还原目标](reconstruction.md)核对范围。分析报告、导出网表和允许开始正向设计是三个独立判断。保留上游 `verify-upstream` 输出，标明板号、版本、已核范围、批准的替代和未决项。

## 生成与验证

仅做阶段分析时执行 `report --case-dir <CASE_DIR>`。需要交付功能复现网表时使用下列命令，将占位符替换为实际路径。

```text
python -B <SKILL_DIR>/scripts/rea_pcb.py report --case-dir <CASE_DIR> --gate functional_reproduction --export-netlist
python -B <正向技能目录>/scripts/verify_pcb_plus.py check-netlist --netlist <CASE_DIR>/derived/reconstructed-netlist.json
```

第一条须退出码为 0，且 `handoff_ready_for_forward_design` 为真，再调用第二条。没有可导出的有效连接时不要拼造网表。只交功能分析时可省略导出参数。原板恢复另按 `board_recovery` 判定，不由功能复现代替。

- 保留案卷根目录的 `hardware-dossier.json` 及同一版本的 `derived/reconstructed-netlist.json`、`derived/netlist-handoff.json`。正向核验器按原相对路径核对台账及网表的 SHA-256。由主 Agent 在本地运行，未经授权不发送案卷。
- 案卷修改后应重新导出。失败时旧文件可能仍存在，不能沿用旧回执或剥离来源字段绕过核验。正向检查失败时返回原案卷补证。
- 正向检查通过仅说明交接数据通过对应检查。原理图、布局、布线及投板仍须分别验收，不自动启动 EDA。
