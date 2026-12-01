# REA-PCB Skill (`rea-pcb`)

采用 **「顶层薄纪律路由 (`SKILL.md`) + 锁定的只读 MIT 开源底座 (`upstream/`) + 最小实物补丁层 (`ours/`)」** 架构的 PCB / 电子设备逆向分析与复现推导技能包。

## 一、目录结构

```text
E:\REA_PCB_skill\
├── .gitignore                 # 忽略 /upstream/ 与缓存（上游由 ours/upstream.lock 按哈希锁死）
├── SKILL.md                   # 薄纪律总控路由、上游冲突仲裁、四条红线与正向交接边界
├── README.md                  # 架构说明、upstream 初始化/核验与补丁 CLI 指南
├── upstream/                  # 只读检出的 4 个成熟 MIT 开源仓库（本地原样不改一行）
│   ├── hw-review/             # ericshang98/hw-review（手册分级、逐脚验证、parse_epro2.py、DTS 对齐）
│   ├── pcba-design-skills/    # Keitark/pcba-design-skills（电路审查与平替门禁）
│   ├── reverse-skill/         # 仅 hardware-security 与根许可证
│   └── rea/                   # morluto/rea（仅 sparse 检出 reverse-engineer-anything 子树）
└── ours/                      # 实物逆向最小补丁层
    ├── upstream.lock          # 锁定 4 个上游仓库 URL、Commit SHA、sparse 路径及逐文件 SHA-256
    ├── evidence-and-gates.md  # 台账契约、subject 对象隔离及 netlist/layer_copper 独立门禁
    ├── measurement-csv.md     # 万用表标准 CSV 与 continuity 蜂鸣防误并网规范
    ├── re-tools.md            # G2PCB / PCB转原理图 / 原理图助手 / EasyEDA AI Assistant / SchemCP 索引
    ├── scripts/
    │   └── rea_pcb.py         # 确定性 CLI：verify-upstream / intake / view / import / report
    └── tests/
        └── test_rea_pcb.py    # 完整回归与跨 upstream 联调端到端验收测试
```

## 二、运行环境与挂载要求

- **Python 解释器**：`D:\Python\Python310\python.exe`（标准库 + `Pillow >= 9.0`，零外部虚拟环境依赖）
- **全局唯一挂载点**：`C:\Users\Administrator\.agents\skills\rea-pcb`（`mklink /J` 指向 `E:\REA_PCB_skill`）
- **案例目录规范**：默认 `F:\REA_targets\<板名>\`（包含 `originals/`、`derived/`、`hardware-dossier.json`、`HARDWARE.md`）

## 三、上游底座核验与重现命令

新环境拉取本仓后，可按 [ours/upstream.lock](ours/upstream.lock) 锁定的提交稀疏检出 `upstream/` 并执行逐文件哈希核验：

```powershell
# 1. 稀疏/浅克隆检出 4 个只读 MIT 上游底座（按 ours/upstream.lock 锁定 Commit 检出）
git clone --depth 1 https://github.com/ericshang98/hw-review.git E:\REA_PCB_skill\upstream\hw-review
git clone --depth 1 --filter=blob:none --no-checkout --sparse https://github.com/Keitark/pcba-design-skills.git E:\REA_PCB_skill\upstream\pcba-design-skills
git -C E:\REA_PCB_skill\upstream\pcba-design-skills sparse-checkout set --no-cone /LICENSE /.agents/skills/design-and-review-circuit /.agents/skills/qualify-pcba-sourcing/LICENSE /.agents/skills/qualify-pcba-sourcing/references/substitution-gate.md
git -C E:\REA_PCB_skill\upstream\pcba-design-skills checkout
git clone --depth 1 --filter=blob:none --no-checkout --sparse https://github.com/morluto/rea.git E:\REA_PCB_skill\upstream\rea
git -C E:\REA_PCB_skill\upstream\rea sparse-checkout set --no-cone /LICENSE /.agents/skills/reverse-engineer-anything
git -C E:\REA_PCB_skill\upstream\rea checkout

git clone --depth 1 --filter=blob:none --no-checkout --sparse https://github.com/zhaoxuya520/reverse-skill.git E:\REA_PCB_skill\upstream\reverse-skill
git -C E:\REA_PCB_skill\upstream\reverse-skill sparse-checkout set --no-cone /LICENSE /skills/hardware-security
git -C E:\REA_PCB_skill\upstream\reverse-skill checkout

# 2. 离线逐文件 SHA-256、Commit SHA、LICENSE 与工作区洁净度强核验
D:\Python\Python310\python.exe E:\REA_PCB_skill\ours\scripts\rea_pcb.py verify-upstream
```

## 四、补丁 CLI 常用命令

```powershell
# 1. 登记待测板原图（默认 subject="target_board"）与相似参考工程（显式隔离 subject）
D:\Python\Python310\python.exe E:\REA_PCB_skill\ours\scripts\rea_pcb.py intake `
  --case-dir F:\REA_targets\demo_ctrl --board-name DEMO-CTRL --layers 4 --file D:\in\top.png --side top

D:\Python\Python310\python.exe E:\REA_PCB_skill\ours\scripts\rea_pcb.py intake `
  --case-dir F:\REA_targets\demo_ctrl --file D:\in\ref_v1.epro2 --subject reference_project:ref_v1

# 2. 生成背面水平镜像与网格定位视图
D:\Python\Python310\python.exe E:\REA_PCB_skill\ours\scripts\rea_pcb.py view `
  --case-dir F:\REA_targets\demo_ctrl --evidence-id EV-001 --grid 4x4 --contrast 1.15

# 3. 导入万用表标准测量 CSV
D:\Python\Python310\python.exe E:\REA_PCB_skill\ours\scripts\rea_pcb.py import `
  --case-dir F:\REA_targets\demo_ctrl --csv D:\in\bench.csv

# 4. 导出阶段分析报告或执行复现/恢复门禁核验
D:\Python\Python310\python.exe E:\REA_PCB_skill\ours\scripts\rea_pcb.py report `
  --case-dir F:\REA_targets\demo_ctrl --gate functional_reproduction
```

## 五、自动化回归测试

```powershell
D:\Python\Python310\python.exe -m unittest discover -s E:\REA_PCB_skill\ours\tests -v
```

普通个人无法获取多层板内层。层数 ≥4 或未知时严禁臆造内层铜皮走线，默认采用 `analysis_only`，或测清关键端点后按 `functional_reproduction` 正向等价重画。
丝印或排针不明时查[桌面排查手册](ours/chip-and-port-triage.md)与[接口证据核查](upstream/reverse-skill/skills/hardware-security/SKILL.md)。替代选型按[平替门禁](upstream/pcba-design-skills/.agents/skills/qualify-pcba-sourcing/references/substitution-gate.md)记录。
