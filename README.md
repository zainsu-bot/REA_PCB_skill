# REA-PCB Skill (`rea-pcb`)

采用 **「顶层薄纪律路由 (`SKILL.md`) + 锁定的只读 MIT 开源底座 (`<UPSTREAM_DIR>`) + 最小实物补丁层 (`ours/`)」** 架构的 PCB / 电子设备逆向分析与复现推导技能包。

## 一、目录结构

```text
<SKILL_DIR>\
├── .gitignore                 # 忽略 /upstream/ 与缓存（上游由 ours/upstream.lock 按哈希锁死）
├── SKILL.md                   # 薄纪律总控路由、上游冲突仲裁、四条红线与正向交接边界
├── README.md                  # 架构说明、upstream 初始化/核验与补丁 CLI 指南
└── ours/                      # 实物逆向最小补丁层
    ├── upstream.lock          # 锁定 4 个上游仓库 URL、Commit SHA、sparse 路径及逐文件 SHA-256
    ├── evidence-and-gates.md  # 台账契约、subject 对象隔离及 netlist/layer_copper 独立门禁
    ├── measurement-csv.md     # 万用表标准 CSV 与 continuity 蜂鸣防误并网规范
    ├── re-tools.md            # G2PCB / PCB转原理图 / 原理图助手 / EasyEDA AI Assistant / SchemCP 索引
    ├── scripts/
    │   ├── sync_upstream.py   # 初始化并核验外部锁仓
    │   └── rea_pcb.py         # 确定性 CLI：verify-upstream / intake / view / import / report
    └── tests/
        └── test_rea_pcb.py    # 完整回归与跨 upstream 联调端到端验收测试
```

## 二、运行环境与挂载要求

- **Python 解释器**：`python`（标准库 + `Pillow >= 9.0`，零外部虚拟环境依赖）
- **宿主挂载示例**：`~/.agents/skills/rea-pcb`（`mklink /J` 指向 `<SKILL_DIR>`）
- **案例目录规范**：显式指定 `<CASE_DIR>`（包含 `originals/`、`derived/`、`hardware-dossier.json`、`HARDWARE.md`）

## 三、上游底座核验与重现命令

新环境将 4 个依赖按 [ours/upstream.lock](ours/upstream.lock) 初始化到技能目录同级的 .rea-pcb-upstream。直接安装在宿主技能目录下时，默认缓存位于用户目录的 `.cache/.rea-pcb-upstream`。用 REA_PCB_UPSTREAM_DIR 或 --upstream-dir 指定其他外部缓存。已有仓仅核验，请先处理任何本地差异。

```sh
python <SKILL_DIR>/ours/scripts/sync_upstream.py
python <SKILL_DIR>/ours/scripts/sync_upstream.py --check
python <SKILL_DIR>/ours/scripts/rea_pcb.py verify-upstream
```

## 四、补丁 CLI 常用命令

```powershell
# 1. 登记待测板原图（默认 subject="target_board"）与相似参考工程（显式隔离 subject）
python <SKILL_DIR>/ours/scripts/rea_pcb.py intake `
  --case-dir <CASE_DIR> --board-name DEMO-CTRL --layers 4 --file <INPUT_DIR>/top.png --side top

python <SKILL_DIR>/ours/scripts/rea_pcb.py intake `
  --case-dir <CASE_DIR> --file <INPUT_DIR>/ref_v1.epro2 --subject reference_project:ref_v1

# 2. 生成背面水平镜像与网格定位视图
python <SKILL_DIR>/ours/scripts/rea_pcb.py view `
  --case-dir <CASE_DIR> --evidence-id EV-001 --grid 4x4 --contrast 1.15

# 3. 导入万用表标准测量 CSV
python <SKILL_DIR>/ours/scripts/rea_pcb.py import `
  --case-dir <CASE_DIR> --csv <INPUT_DIR>/bench.csv

# 4. 导出阶段分析报告或执行复现/恢复门禁核验
python <SKILL_DIR>/ours/scripts/rea_pcb.py report `
  --case-dir <CASE_DIR> --gate functional_reproduction
```

## 五、自动化回归测试

```powershell
python -m unittest discover -s <SKILL_DIR>/ours/tests -v
```

普通个人无法获取多层板内层。层数 ≥4 或未知时严禁臆造内层铜皮走线，默认采用 `analysis_only`，或测清关键端点后按 `functional_reproduction` 正向等价重画。
元件型号和一脚方向的 verified 状态需引用目标板照片，电测可作辅助证据。替代记录可填写 domain，旧记录按 core_ics 解释，覆盖域须与替代记录匹配。

丝印或排针不明时查[桌面排查手册](ours/chip-and-port-triage.md)与`<UPSTREAM_DIR>/reverse-skill/skills/hardware-security/SKILL.md`。替代选型按`<UPSTREAM_DIR>/pcba-design-skills/.agents/skills/qualify-pcba-sourcing/references/substitution-gate.md`记录。

联调测试通过子进程执行正向 check-netlist CLI；默认从同级正向技能仓读取，也可设置 FORWARD_NETLIST_VERIFIER 指向该核验器脚本。使用 report --export-netlist 导出 parts 与 nets；原始连通分组和待复测蜂鸣对和已装板低阻候选单独保留。
