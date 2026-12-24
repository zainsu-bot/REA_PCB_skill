# REA-PCB Skill (`rea-pcb`)

## 一、目录与安装

| 入口 | 用途 |
|---|---|
| [SKILL.md](SKILL.md) | 目标、分工和证据边界 |
| [检索 Agent](agents/research.md) | 独立检索公开来源，按需交接 |
| [阶段规范](references/) | 识别、证据、测量、还原、工具及正向交接 |
| [运行脚本](scripts/) | 上游同步、案卷操作和验收 |
| [依赖清单](upstream.json) | 来源、检出范围及必需文件，不固定提交 |

正式版解压后挂载 rea-pcb 文件夹。旧版迁移只替换技能目录，保留原案卷和外部依赖缓存。旧命令去掉脚本路径中 scripts 前的一级旧目录。开发版在仓库根目录运行 `python tests/build_release.py`，在仓库同级 dist 生成 rea-pcb.zip，不打包测试、Git、案卷或缓存。

## 二、运行环境与挂载要求

- **Python 解释器**：`python`（标准库 + `Pillow >= 9.0`，零外部虚拟环境依赖）
- **宿主挂载示例**：`~/.agents/skills/rea-pcb`（`mklink /J` 指向 `<SKILL_DIR>`）
- **案例目录规范**：显式指定 `<CASE_DIR>`（包含 `originals/`、`derived/`、`hardware-dossier.json`、`HARDWARE.md`）

## 三、上游底座核验与重现命令

新环境将 4 个依赖按 [upstream.json](upstream.json) 初始化到技能目录同级的 .rea-pcb-upstream。直接安装在宿主技能目录下时，默认缓存位于用户目录的 `.cache/.rea-pcb-upstream`。用 REA_PCB_UPSTREAM_DIR 或 --upstream-dir 指定其他外部缓存。已有仓仅核验，请先处理任何本地差异。

```sh
python <SKILL_DIR>/scripts/sync_upstream.py
python <SKILL_DIR>/scripts/sync_upstream.py --check
python <SKILL_DIR>/scripts/rea_pcb.py verify-upstream
```

默认仅安装缺失依赖。用 `sync_upstream.py --check` 离线核验，`--status` 联网比较各仓实际提交与远端默认分支，`--update` 显式逐仓快进，遇本地修改、历史分叉或新版本缺失必要入口即停。开发版更新后运行 `python -B -m unittest discover -s tests`。四仓不做跨仓原子切换，失败后查看各仓实际版本。

每个缓存仓的 `.git/rea-versions.jsonl` 记录同步时间、来源、Git 提交、文件数及文件 SHA-256 汇总。核验器以当前提交为本地比对基准，检查来源、工作树、许可证、必需文件和检出内容，不保证远端发布者身份或新版本兼容性。只读核验不会写历史。请将 `verify-upstream` 的 JSON 输出随案卷归档，避免缓存清理后丢失当时版本。实物原件和测量哈希规则保持不变。

## 四、补丁 CLI 常用命令

```powershell
# 1. 登记待测板原图（默认 subject="target_board"）与相似参考工程（显式隔离 subject）
python <SKILL_DIR>/scripts/rea_pcb.py intake `
  --case-dir <CASE_DIR> --board-name DEMO-CTRL --layers 4 --file <INPUT_DIR>/top.png --side top

python <SKILL_DIR>/scripts/rea_pcb.py intake `
  --case-dir <CASE_DIR> --file <INPUT_DIR>/ref_v1.epro2 --subject reference_project:ref_v1

# 2. 生成背面水平镜像与网格定位视图
python <SKILL_DIR>/scripts/rea_pcb.py view `
  --case-dir <CASE_DIR> --evidence-id EV-001 --grid 4x4 --contrast 1.15

# 3. 导入万用表标准测量 CSV
python <SKILL_DIR>/scripts/rea_pcb.py import `
  --case-dir <CASE_DIR> --csv <INPUT_DIR>/bench.csv

# 4. 导出阶段分析报告或执行复现/恢复门禁核验
python <SKILL_DIR>/scripts/rea_pcb.py report `
  --case-dir <CASE_DIR> --gate functional_reproduction
```

## 五、开发版自动化回归测试

```powershell
python -m unittest discover -s <SKILL_DIR>/tests -v
```

跨仓回归默认使用同级正向开发仓的 scripts/verify_pcb_plus.py，也可设置 `FORWARD_NETLIST_VERIFIER` 指向正向发布包的核验器。详见[网表交接](references/handoff.md)。

普通个人无法获取多层板内层。层数 ≥4 或未知时严禁臆造内层铜皮走线，默认采用 `analysis_only`，或测清关键端点后按 `functional_reproduction` 正向等价重画。
元件型号和一脚方向的 verified 状态需引用目标板照片，电测可作辅助证据。替代记录可填写 domain，旧记录按 core_ics 解释，覆盖域须与替代记录匹配。

丝印或排针不明时查[桌面排查手册](references/identification.md)与`<UPSTREAM_DIR>/reverse-skill/skills/hardware-security/SKILL.md`。替代选型按`<UPSTREAM_DIR>/pcba-design-skills/.agents/skills/qualify-pcba-sourcing/references/substitution-gate.md`记录。

联调测试通过子进程执行正向 check-netlist CLI；默认从同级正向技能仓读取，也可设置 FORWARD_NETLIST_VERIFIER 指向该核验器脚本。使用 report --export-netlist 导出 parts 与 nets；原始连通分组和待复测蜂鸣对和已装板低阻候选单独保留。
