# REA-PCB Skill (`rea-pcb`)

面向实物 PCB 与电子设备的逆向证据管理、电路原理分析及复现方案推导技能包（V1：规范文档 + 轻量确定性 Python CLI，无 MCP 依赖）。

## 运行环境要求

- **Python 解释器**：`D:\Python\Python310\python.exe`（Python 3.10+ 标准库 + `Pillow >= 9.0`）
- **物理隔离**：本仓库独立运行，不依赖其他目录的虚拟环境或脚本仓库。
- **全局挂载路径**：仅挂载至 `C:\Users\Administrator\.agents\skills\rea-pcb`（Windows 目录联接 `mklink /J` 指向 `E:\REA_PCB_skill`）。

## 仓库目录结构

```text
E:\REA_PCB_skill\
├── SKILL.md                         # 技能总控入口、四条暂停红线、高压安全规范与交接边界
├── README.md                        # 仓库说明与快速上手指南
├── references/
│   ├── evidence-and-gates.md        # hardware-dossier.json 完整契约、二维证据判据与三档门禁规则
│   ├── measurement-csv.md           # 标准测量 CSV 列定义、空值处理与蜂鸣导通防误判规范
│   └── re-tools.md                  # 外部逆向软件、EDA 扩展插件与固件/测绘协同指南（含证据防呆边界）
├── scripts/
│   └── rea_pcb.py                   # 唯一确定性 CLI（intake / view / import / report）
└── tests/
    └── test_rea_pcb.py              # unittest 完整回归测试套件
```

核心规范索引：
- [总控工作流与安全红线](SKILL.md)
- [台账 Schema、二维证据判据与三档门禁](references/evidence-and-gates.md)
- [标准测量 CSV 格式与蜂鸣防误判规范](references/measurement-csv.md)
- [外部逆向软件与插件武器库（5 步协同与证据边界）](references/re-tools.md)

## 实物案例目录约定

所有逆向目标板案例存放在源码仓库之外（推荐默认路径 `F:\REA_targets\<板名>\`），内部统一采用相对路径以便整目录迁移复验：

```text
F:\REA_targets\<board_name>\
├── originals/               # 只读锁定的原始照片、测量 CSV、固件与手册（禁止覆盖修改）
├── derived/                 # 裁切、旋转、背面水平镜像、增强与 A1..H8 网格派生图
├── hardware-dossier.json    # 结构化硬件逆向台账（唯一数据真源）
└── HARDWARE.md              # 由 rea_pcb.py report 确定性渲染的分析与门禁报告
```

## 快速命令示例

```powershell
# 1. 初始化案例并登记正面原图（无比例尺标定时不传 --scale-mm-per-px，自动记为 null）
D:\Python\Python310\python.exe E:\REA_PCB_skill\scripts\rea_pcb.py intake `
  --case-dir F:\REA_targets\demo_ctrl `
  --board-name DEMO-CTRL `
  --layers 4 `
  --revision REV-A `
  --file D:\incoming\top.jpg `
  --side top

# 2. 生成 8x8 定位网格派生图（背面图可加 --mirror-h 与正面过孔水平对齐）
D:\Python\Python310\python.exe E:\REA_PCB_skill\scripts\rea_pcb.py view `
  --case-dir F:\REA_targets\demo_ctrl `
  --evidence-id EV-001 `
  --contrast 1.15 `
  --grid 8x8

# 3. 导入万用表静态/动态实测 CSV
D:\Python\Python310\python.exe E:\REA_PCB_skill\scripts\rea_pcb.py import `
  --case-dir F:\REA_targets\demo_ctrl `
  --csv D:\incoming\measurements.csv

# 4. 默认阶段分析报告（analysis_only）
D:\Python\Python310\python.exe E:\REA_PCB_skill\scripts\rea_pcb.py report `
  --case-dir F:\REA_targets\demo_ctrl

# 5. 功能等价复现门禁签发核验（不达标返回退出码 1 并列出全部阻塞项）
D:\Python\Python310\python.exe E:\REA_PCB_skill\scripts\rea_pcb.py report `
  --case-dir F:\REA_targets\demo_ctrl `
  --gate functional_reproduction
```

## 自动化测试

```powershell
D:\Python\Python310\python.exe -m unittest discover -s E:\REA_PCB_skill\tests -v
```
