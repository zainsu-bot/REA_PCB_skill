# 硬件逆向外部软件与扩展插件武器库（5 步协同与证据准入规范）

本文档收录配合 `REA-PCB` 使用的外部软件、EDA 扩展插件与固件/测绘协同工具，按逆向 5 步工作流映射职责，并规定严格的**离线证据入账方法与防呆红线**。

> [!IMPORTANT]
> **核心铁律**：任何外部软件或插件自动反推生成的原理图草图、网表、公版电路或参考板连接，**绝不等于目标实物样板的既定事实**，严禁直接标为 `verified`；必须按二维证据规则（`source_type × status`）先登记为 `candidate` 或 `inferred`，经样板照片走线、1 脚方向与万用表/波形实测闭环后方可升级。

---

## 一、`REA-PCB` 5 步逆向流程与工具分工总表

| 逆向步骤 | 核心任务 | 推荐协同工具 | 台账准入上限（未实测前） |
|---|---|---|---|
| **第 1 步 · 样本入库与硬件识别** | 拍正反全景/微距、查冷门芯片丝印、定正反面镜像基准 | `rea_pcb.py intake / view`、`原理图助手`、`eext-datasheet-helper`、`EasyEDA AI Assistant` | 通用封装脚位可标 `ic_pinout_def (verified)`；打磨/多候选芯片标 `candidate` |
| **第 2 步 · 手册与公版资料检索** | 提取原厂 Datasheet PDF、锁定 `Typical Application` 公版典型应用图 | `原理图助手`、`eext-datasheet-helper` | 外围无字阻容按公版反推仅限 `inferred` |
| **第 3 步 · 拓扑提取、描线与魔改比对** | 光绘反导、描板网表提取、公版 vs 竞品差异对照、开源参考拆解 | `G2PCB`、`PCB 转 原理图`、`eext-generate-schematic-from-netlist`、`EasyEDA AI Assistant`、`SchemCP`、`Sprint-Layout`、`OpenBoardView` | 反推连接草图最高记 `candidate` / `inferred`，缺内层或阻容值留入 `unknowns` |
| **第 4 步 · 实测消歧与固件联证** | 静态阻抗/上电电压/协议波形采集、固件分区与 GPIO 引脚线索反查 | `rea_pcb.py import`、`reverse-engineer-anything`、`PulseView / Sigrok` | 固件线索记 `source_type: "firmware"`；蜂鸣低阻必过并联消歧 |
| **第 5 步 · 台账强核与门禁签发** | 核查二维证据闭环、必答覆盖度并确定性导出 `HARDWARE.md` | `rea_pcb.py report [--gate ...]` | 达标退 `0`；缺口退 `1` 并输出阻塞清单 |

---

## 二、分类工具详解、原地址与证据防呆边界

### 1. 丝印反查手册 + 公版电路对照（对应第 1–3 步：识别硬件 / 查阅资料 / 揪出竞品魔改）

- **`原理图助手` (`pigpiggo/schematic-assistant`)**：<https://ext.lceda.cn/item/pigpiggo/schematic-assistant>
- **官方 `eext-datasheet-helper`**：<https://github.com/easyeda/eext-datasheet-helper>

**逆向用法与证据边界**：
1. 无需先画好原理图，直接按芯片型号或可见丝印反查原厂 Datasheet PDF，并快速定位手册中的 **`Typical Application`（原厂公版典型应用电路）**。
2. **实物跑线辅助**：面对板载无丝印贴片阻容（去耦、分压反馈、软启动、自举电容等），先以原厂 `Typical Application` 为参照建立外围连接假设，在台账中标为 `status: "inferred"`，待静态阻抗或上电电压实测确认后再升级。
3. **竞品魔改识别**：拿到竞品实测拓扑后与原厂公版逐块对照，清晰区分竞品属于**照搬公版**、**省料减配**（如砍掉输入 TVS / π 型滤波 / 保护管）还是**独家魔改**（如改反馈网络实现动态调压）。查得的原厂 PDF 通过 `rea_pcb.py intake --kind datasheet --source-type datasheet` 锁入 `originals/`。

---

### 2. 陌生参考板 / 抄板草图精确提取 Pin-Net 与冷门丝印联查（对应第 1、3 步）

- **`EasyEDA AI Assistant` (`jifengshandian/easyeda-ai-assistant`)**：<https://github.com/jifengshandian/easyeda-ai-assistant>

**逆向用法与证据边界**：
1. 可将已有参考图纸或初步抄板草图转换为精确的 **`PROTEL NETLIST 2.0` 引脚-网络关系**，辅助联网反查冷门芯片丝印手册，并支持点击 `U1`、`VCC` 等标识直接在画布跳转定位。
2. **V1 架构隔离边界**：`REA-PCB` V1 **不挂载**其内置的 `eda-mcp-server`（只读 MCP 协同留作二期扩展入口）。V1 仅将其导出的网表文本或核查记录通过 `rea_pcb.py intake --kind document` 作为离线原件锁入 `originals/`，再按二维证据规则择要录入台账。

---

### 3. 竞品光绘反导 PCB → 自动反向生成原理图草图（对应拿到竞品 Gerber / 抄板文件场景）

- **`G2PCB`（光绘转 PCB）**：<https://ext.lceda.cn/item/darksteel/eext-gerber-import>
- **`PCB 转 原理图` (`darksteel/eext-pcbtosch-tool`)**：<https://ext.lceda.cn/item/darksteel/eext-pcbtosch-tool>
- **官方 `eext-generate-schematic-from-netlist`**：<https://github.com/easyeda/eext-generate-schematic-from-netlist>

**逆向用法与硬防呆红线**：
1. **沙箱反推链路**：当手头持有竞品外流光绘（Gerber）或已完成表层描板的 PCB 文件但缺少原理图时，必须在**独立隔离沙箱工程**中先用 `G2PCB` 还原出带铜皮网络连通关系的 PCB，再调用 `PCB 转 原理图` 或 `eext-generate-schematic-from-netlist` 一键反向生成原理图初稿。
2. **硬防呆边界**：
   - 纯光绘反导**不包含贴片阻容感的具体数值、耐压/精度，也不包含打磨/无字芯片的真实型号与极性细节**；
   - 若仅基于正反两面照片描板生成 Gerber，多层板（`layers >= 4`）的内层电源/信号盲区在反推草图中会被漏连；
   - 因此，反向生成的原理图草图在 `hardware-dossier.json` 中**最高只能登记为结构或连接候选（`candidate` / `inferred`）**，缺失的器件参数与内层盲区必须诚实保留在 `unknowns` 并通过实测闭环。

---

### 4. 开源竞品 / 参考工程离线拓扑拆解（对应有 `.epro2` 开源参考板比对场景）

- **`SchemCP`**：<https://github.com/yuanzihao/SchemCP>

**逆向用法与证据边界**：
1. 当存在同主控或同类方案的开源参考工程（`.epro2`）时，可用 `SchemCP` 离线拆解其电源树、时钟树与 MCU 脚位分配，快速建立对照基线，辅助多源交叉印证。
2. **防张冠李戴**：开源参考板的脚位分配在未与当前实物样板照片/实测核对一致前，一律按 `inferred` 候选线索处理，禁止把参考板网表直接冒充为当前样板的 `verified` 结论。

---

### 5. 固件镜像逆向与传统桌面测绘 / 信号采集工具协同（离线文件入账）

1. **固件层逆向协同（`reverse-engineer-anything`）**：
   - 当拿到样板提取出的 SPI Flash / MCU 固件镜像（`.bin` / `.hex` / `.elf`）时，先把原始镜像通过 `rea_pcb.py intake --kind firmware --source-type firmware` 锁入 `originals/`；
   - 协同本机已装的 `reverse-engineer-anything` 技能分析固件分区结构、启动日志字符串、I2C 从机地址、设备树（DeviceTree）或 GPIO 初始化表，将提取出的硬件配置线索绑定至该固件 `EV-xxx`（`source_type: "firmware"`），与板级实测交叉印证。
2. **实物双面透视描板与点位/逻辑波形辅助**：
   - **`Sprint-Layout`**：适合导入正反面高清平板扫描图进行双面透视叠层描线与过孔追踪。**防反铁律**：背面原图导入或核对时，必须配合 `rea_pcb.py view --mirror-h` 核对水平镜像翻转关系，严禁正反面 X 轴未对齐导致整排过孔与芯片脚号左右反接。
   - **`OpenBoardView`**：若目标板已有公开或历史维修点位图（`.brd` / `.fz` / `.cad`），可离线对照焊盘网络与测试点，原始点位文件经 `intake` 锁入 `originals/`。
   - **`PulseView / Sigrok` 或逻辑分析仪 / 示波器导出**：上电协议采样（UART 波特率、SPI/I2C 帧、晶振起振频率）原始捕获文件与截图通过 `rea_pcb.py intake` 入账锁定；关键稳态电压、阻抗、二极管压降与导通读数整理为标准 8 列 CSV 后通过 `rea_pcb.py import` 结构化入账。
