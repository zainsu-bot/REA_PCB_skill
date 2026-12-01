# 外部逆向软件与扩展插件协同索引

本索引列出配合 `REA-PCB` 使用的外部软件与扩展插件原地址及**离线入账边界**。任何插件反推草图、公版图或参考板网表均须通过 `ours/scripts/rea_pcb.py intake` 锁入 `originals/`，在经待测板（`subject: "target_board"`）照片与实测闭环前，最高只能记为 `candidate` 或 `inferred`。

## 1. 丝印反查手册 + 公版典型电路对照（第 1–3 步）

- **`原理图助手` (`pigpiggo/schematic-assistant`)**：<https://ext.lceda.cn/item/pigpiggo/schematic-assistant>
- **官方 `eext-datasheet-helper`**：<https://github.com/easyeda/eext-datasheet-helper>
- **协同与边界**：无需先有原理图，直接按丝印/型号反查原厂 PDF 并定位 **`Typical Application`（原厂公版典型应用电路）**。用于辅助推断周边无字阻容（记 `inferred`）及对比竞品是照搬公版、省料减配还是独家魔改。原厂 PDF 以 `--kind datasheet --source-type datasheet --subject datasheet_generic:<part>` 入账。

## 2. 参考板 / 抄板草图提取 Pin-Net 与冷门丝印联查（第 1、3 步）

- **`EasyEDA AI Assistant` (`jifengshandian/easyeda-ai-assistant`)**：<https://github.com/jifengshandian/easyeda-ai-assistant>
- **协同与 V1 边界**：将参考图纸或抄板初稿转为精确 **`PROTEL NETLIST 2.0` 引脚-网络关系**、联查冷门丝印并支持点击 `U1` / `VCC` 跳转画布定位。**V1 不挂其内置 `eda-mcp-server`**（只读 MCP 留作二期扩展），仅将其导出文件经 `intake` 离线入账。

## 3. 竞品光绘反导 PCB → 自动反向生成原理图草图

- **`G2PCB`（光绘转 PCB）**：<https://ext.lceda.cn/item/darksteel/eext-gerber-import>
- **`PCB 转 原理图` (`darksteel/eext-pcbtosch-tool`)**：<https://ext.lceda.cn/item/darksteel/eext-pcbtosch-tool>
- **官方 `eext-generate-schematic-from-netlist`**：<https://github.com/easyeda/eext-generate-schematic-from-netlist>
- **协同与防呆红线**：在独立隔离沙箱工程中用 `G2PCB` 还原带网络 PCB，再用 `PCB 转 原理图` 或 `eext-generate-schematic-from-netlist` 反向生成原理图初稿。光绘不含阻容感具体参数与打磨芯片真型号，反推草图最高记为 `candidate` / `inferred`，缺参器件与内层盲区必须保留在 `unknowns` 实测闭环。

## 4. 开源参考工程（`.epro2`）离线拆解（第 1–3 步）

- **内置上游脚本**：[upstream/hw-review/parse_epro2.py](../upstream/hw-review/parse_epro2.py)（直接离线解压解析 `.epro2` 输出 `parsed_data.json`）
- **外部深度拆解工具 `SchemCP`**：<https://github.com/yuanzihao/SchemCP>
- **协同与隔离**：拆解相似开源板电源树、时钟树与 MCU 脚位时，原件与解析产物必须标为 `--subject reference_project:<name>`，严禁直接冒充 `target_board` 的 `verified` 事实。

## 5. 固件逆向与桌面测绘 / 波形采集协同（第 3–4 步）

- **固件与录制波形**：协同 [upstream/rea/.agents/skills/reverse-engineer-anything/SKILL.md](../upstream/rea/.agents/skills/reverse-engineer-anything/SKILL.md)（及本机 `reverse-engineer-anything` 技能）分析 `.bin/.elf` 固件分区、字符串、GPIO/DTS 线索（`source_type: "firmware"`）。
- **双面透视描板与点位/波形**：`Sprint-Layout` 双面叠层描线时必须配合 `rea_pcb.py view --mirror-h` 核对背面水平镜像防反；`OpenBoardView`（`.brd/.fz`）与 `PulseView / Sigrok` 原始文件经 `intake` 归档，关键稳态读数经 `import` 入账。

## 个人桌面辅助工具

- [blueTag](https://github.com/Aodrulez/blueTag) 支持 Pico RP2040 上的 JTAG/SWD 接口识别和 UART 串口桥。确认电平域后使用；IDCODE 作为系列线索入账。
- [CMSIS-SVD 数据库](https://github.com/cmsis-svd/cmsis-svd-data) 可按裸机固件寄存器地址核对 GPIO 配置。仓库根许可 Apache-2.0，取用器件数据前核对厂商文件许可。
- [PCB ReTrace](https://github.com/dev-lab/pcb-retrace) 可在本地浏览器描简单双面板。默认 AGPLv3，本项目仅作外部工具使用，严禁复制代码。描线结果用 `intake` 登记，关联断言标 `candidate`。
