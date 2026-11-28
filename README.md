<p align="right"><strong>简体中文</strong> · <a href="README.en.md">English</a></p>

# img2pptx

将架构图、流程图和论文框图转换为可编辑的 PowerPoint 幻灯片。

**工作原理**：项目先通过视觉模型与可选 OCR 将图像解析为结构化 `spec`，再使用 PowerPoint 形状、文本框和路径重建布局，并通过渲染对比进行自动校正。支持 **Web UI** 和 **本地 Skill + MCP** 两种主要使用方式，也提供命令行和 Python 接口。

> 离线流水线与 SEM 示例已验证；真实模型的识别质量仍需按图片验收。生成成功或门禁通过，不代表所有文字、数学符号和连接关系均正确。

## 转换示例

> 转换后的pptx框图可以直接进行编辑。

| 原始论文框图 | 转换后的 PowerPoint 渲染图 |
| --- | --- |
| ![原始两阶段分割网络框图](docs/assets/figure1-source.png) | ![可编辑 PowerPoint 的渲染预览](docs/assets/figure1-pptx-render.png) |

智能体对照原图编写结构化 `spec`，由项目构建并渲染为单页 PowerPoint。模块、公式和连线可以编辑，内镜照片和掩膜作为独立图片保留。渲染后对照原图核对了 80 条连线和路径（含图例）。

## 智能体执行入口

所有智能体（CLI、桌面助手或 MCP 客户端）复刻图片时，先执行 [智能体 SOP](docs/agent-sop.md)。该流程规定拓扑登记、端口与折线路径、渲染复核和工程交付条件。构建报告新增 `edge_routes` 与 `routing_issues`，几何问题会阻止自动流程静默通过。

## 快速开始

所有命令均在项目根目录执行。首次使用按“安装依赖 → 验证离线示例 → 配置模型 → 转换自己的图片 → 检查结果”的顺序操作。

| 使用场景 | 推荐入口 | 是否需要模型 Key |
|---|---|---|
| 上传图片、预览并下载 | Web UI，见第 2 节 | 需要，在页面填写 |
| 在桌面助手中转换和修改 | Skill + MCP，见第 3 节 | 完整自动解析需要；助手自行生成 spec 时不需要 |
| 验证本机环境 | 第 4 节离线构建与渲染示例 | 不需要 |
| 脚本集成、批量转换 | 第 4 节命令行 | 真实图片解析需要 |
| 已有结构化 spec | `build` 或 `pipeline` | 不需要 |

最短本机使用流程：

1. 按第 1 节安装 Python 环境、LibreOffice 和 Poppler，并确认依赖检查返回两个路径。
2. 执行 `python -m img2pptx.web`，浏览器打开 <http://127.0.0.1:7860>。
3. 填写视觉模型 Base URL、模型名称和 API Key，上传图片并开始转换。
4. 检查预览、质量提示和连接关系，下载 PPTX；需要保留后续编辑能力时同时保留任务目录中的 spec 和快照。

无需模型 Key 时，先运行第 4 节的离线示例。离线示例仍需本机渲染依赖。

### 一键部署（本地智能体）

先下载并解压本项目，或将仓库克隆到本机。用 Codex/Qoder/Zcode/WorkBuddy （推荐codex） 等支持终端操作的桌面智能体打开项目根目录，然后在对话框中粘贴以下指令：

```text
在本地部署【img2pptx】项目。请在当前项目根目录执行部署，按 README 检查 Python、LibreOffice 和 Poppler，安装项目依赖。运行第 4 节的离线示例，确认能生成 PPTX 和预览图。
```

**使用方法：** 首先，将想转换为pptx的图像保存在电脑上，在该项目目录下，然后使用以下参考命令(其中，宽高为可选命令)：
```text
将【<图像路径>】转换为 pptx，要求：宽高为【A×B cm】。
```

最终生成的pptx 文件在项目中的 `output` 目录下。

<!-- Web UI 默认地址为 <http://127.0.0.1:7860>。安装和离线验证无需模型 API Key。转换自己的图片时，再打开网页填写视觉模型 Base URL、模型名和 API Key。 -->

导航：[安装](#1-安装) · [Web UI](#2-方式一web-ui) · [Skill 与 MCP](#3-方式二本地-skill--mcp) · [命令行](#4-命令行与离线示例) · [输出说明](#5-工作原理与输出) · [配置与排错](#6-配置与排错)

## 功能与边界

- 两轮视觉解析：先识别整体骨架，再通过带编号的局部拼图补充细节；缺失节点单独重试。
- 可编辑文字与形状，支持颜色、边框、旋转、富文本、上下标和堆叠图形。
- 直线、单路径折线和贝塞尔曲线；支持连接锚点、独立端口及近共线主干对齐。
- 可选 OCR、图标检索和本地图标兜底。
- 渲染预览、原图对比、自动校正、任务快照、对话修改与版本恢复。
- 文件夹批处理、结构指标和标注测试集评估。

图片区域与图标通常以图片嵌入，内部内容不能逐元素编辑。折线路径可编辑顶点，但不会在移动节点后自动吸附。默认输出 16:9 宽屏，等比缩放并居中留白，不重新排版；手写 spec 可设置 `canvas.aspect_mode = "keep_original"` 保留原画布比例。

## 1. 安装

### 系统依赖

| 依赖 | 用途 | 要求 |
|---|---|---|
| Python | 运行项目 | 3.9+；新环境建议使用 3.11 |
| LibreOffice | PPTX 转 PDF | `soffice` 可执行程序 |
| Poppler | PDF 转 PNG | `pdftoppm` 可执行程序 |
| 中文字体 | 中文排版与预览 | 建议安装 Noto Sans CJK；字体差异会影响排版 |

Linux（Debian / Ubuntu）可安装：

```bash
sudo apt-get update
sudo apt-get install libreoffice-impress poppler-utils fonts-noto-cjk
```

Windows 安装 LibreOffice 和 Poppler 后，将相应程序目录加入 PATH，或在 `.env` 中设置可执行文件的完整路径。

### Python 环境

在项目根目录执行：

```bash
python -m venv .venv
```

激活虚拟环境：

```powershell
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
```

```bash
# Linux / macOS
source .venv/bin/activate
```

安装基础依赖：

```bash
python -m pip install -e .
```

按需安装扩展：

```bash
python -m pip install -e ".[mcp,ocr,icons,dev]"
```

| 扩展 | 用途 |
|---|---|
| `mcp` | FastMCP 桌面客户端接入 |
| `ocr` | RapidOCR 文字识别 |
| `icons` | CairoSVG 图标转换；部分系统还需 Cairo 运行库 |
| `dev` | pytest 测试 |

检查渲染依赖是否可被项目找到：

```bash
python -c "from img2pptx.render import find_soffice, find_pdftoppm; print(find_soffice()); print(find_pdftoppm())"
```

两行均应返回实际路径；出现 `None` 时先配置依赖，再进行转换。

## 2. 方式一：Web UI

### 启动

```bash
python -m img2pptx.web
```

浏览器打开 [http://127.0.0.1:7860](http://127.0.0.1:7860)。安装项目后也可使用 `img2pptx-web`。

### 转换步骤

1. 本机自带页面的“转换服务地址”留空；独立部署前端时填写转换后端地址。
2. 填写 OpenAI 兼容 **Base URL**，例如 `https://YOUR-PROVIDER/v1`，不要追加 `/chat/completions`。
3. 填写支持图像输入的模型名和 API Key。
4. 上传 PNG、JPEG 或 WebP 图片，选择自动校正轮数并开始转换。
5. 等待完成，检查质量提示与预览，再下载 PPTX、PNG 和 JSON 报告。

API Key 不保存到浏览器；上传图片和 Key 会发送至你指定的转换后端，图片还会发送至模型 API，请只连接可信服务。网页上传限制为 10 MB；服务端限制 JSON 请求 16 MB、图片 2400 万像素。默认并发 2，在途任务最多 8 个，队列满时返回 429。

自定义端口和保存位置：

```bash
python -m img2pptx.web --port 7860 --root output/web
```

Web 任务索引保存在进程内。服务重启后旧下载链接失效，但已生成文件仍保存在 `output/web/`；请及时下载结果并自行管理保留周期。

### GitHub Pages 能否直接部署？

**可以部署静态前端，不能仅靠 Pages 完成转换。** Python、LibreOffice 和任务文件需要独立后端。

仓库提供 [Pages 发布工作流](.github/workflows/pages.yml)。推送到 GitHub 后，在仓库 Settings → Pages 选择 GitHub Actions，手动运行 **Publish Web UI**。页面中填写可访问的后端地址，后端显式允许前端 Origin：

```bash
python -m img2pptx.web --allow-origin https://YOUR-NAME.github.io
```

Origin 不包含仓库子路径。HTTPS 页面连接 HTTP 服务可能受浏览器混合内容或本地网络策略限制，推荐使用 HTTPS 后端，或直接使用本机自带 UI。

默认服务绑定 `127.0.0.1`。公网部署还需 TLS、登录鉴权、限流及模型出口白名单；CORS 不是鉴权。当前未提供多租户账号、持久队列和崩溃恢复。容器与部署细节见 [部署说明](docs/deployment.md)。

## 3. 方式二：本地 Skill + MCP

### 安装与配置

先安装 MCP 扩展：

```bash
python -m pip install -e ".[mcp]"
```

项目提供 `.claude/skills/img2pptx/SKILL.md`。将完整的 `img2pptx` 技能目录放入桌面客户端支持的技能目录，例如 Codex 的 `~/.agents/skills/img2pptx/`。Skill 负责调用流程，MCP 提供本地工具。

在项目根目录复制 `.env.example` 为 `.env`，填写：

```dotenv
VISION_PROVIDER=openai
VISION_API_BASE=https://YOUR-PROVIDER/v1
VISION_MODEL=YOUR-VISION-MODEL
VISION_API_KEY=YOUR-API-KEY
```

Codex 的 `~/.codex/config.toml` 配置示例：

```toml
[mcp_servers.img2pptx]
command = "D:/path/to/img2pptx/.venv/Scripts/python.exe"
args = ["-m", "img2pptx.mcp_server"]
cwd = "D:/path/to/img2pptx"
tool_timeout_sec = 1800
```

请替换 Python 与项目的绝对路径；Linux / macOS 的虚拟环境 Python 通常位于 `.venv/bin/python`。其他客户端使用相同的 command、args、cwd 配置。也可通过客户端环境变量提供模型配置；不要将 Key 写入 Skill 或提交到仓库。当前配置实现中，项目 `.env` 的同名值会覆盖进程环境变量。

### 使用流程

在客户端确认 MCP 已连接，然后请求：

> 将本地这张架构图转换为可编辑 PPT，保持原布局，并给出预览和待确认问题。

| 工具 | 用途 |
|---|---|
| `doctor_tool` | 检查 LibreOffice 与 Poppler |
| `replicate_tool` | 图片完整转换；图片路径使用绝对路径 |
| `modify_task_tool` | 根据任务 ID 和自然语言修改 |
| `task_history_tool` | 查询历史版本 |
| `restore_task_tool` | 恢复版本并重建 |
| `build_pptx_tool` / `render_preview_tool` | 根据 spec 构建和渲染 |
| `structure_diff_tool` | 对比原图与渲染图的结构 |

MCP 返回的是本机文件路径。客户端应读取 `gate`、`warnings` 和报告后交付文件。也可以由桌面模型直接看图生成 spec，再调用构建与渲染工具；此路径不需要额外配置项目的视觉 API。

## 4. 命令行与离线示例

以下命令均在项目根目录执行。安装后可将 `python -m img2pptx` 换成 `img2pptx`。

### 无 API Key 验证构建与渲染

使用公开示例 spec 检查本机的构建与渲染环境：

```bash
python -m img2pptx pipeline examples/demo_arch.json --source examples/source_demo.png -o output/demo
```

打开输出目录中的 PPTX 和预览图。此示例使用现成 spec 验证构建与渲染。视觉模型的识别效果可按下一节用自己的图片验证。

### 使用真实模型

先复制配置模板：

```powershell
# Windows PowerShell
Copy-Item .env.example .env
```

```bash
# Linux / macOS
cp .env.example .env
```

编辑 `.env` 中的 `VISION_API_BASE`、`VISION_MODEL` 和 `VISION_API_KEY`，再执行：

```bash
python -m img2pptx replicate examples/source_demo.png -o output/real/deliver --score-l2
```

转换自己的图片时，替换输入路径和输出目录：

```bash
python -m img2pptx replicate "path/to/diagram.png" --task-root output/my-task/tasks -o output/my-task/deliver
```

命令完成后记下返回的任务 ID，打开 PNG 预览及 `comparison.png` 核对文字、箭头方向和端点，查看 `delivery_report.json` 的 `gate`、`warnings` 与待确认问题，再在 PowerPoint 中编辑 PPTX。

常用选项：

| 选项 | 作用 |
|---|---|
| `--max-rounds 2` | 最多校正两轮 |
| `--no-refine` | 跳过自动校正 |
| `--no-ocr` | 不运行 OCR |
| `--offline-icons` | 使用本地图标兜底 |
| `--score-l2` | 请求视觉模型进行最终感知评分 |
| `--task-root PATH` | 指定任务目录；后续修改/恢复需使用相同目录 |

### 修改、恢复与批量转换

将 `TASK_ID` 替换为转换返回的任务 ID：

```bash
python -m img2pptx modify TASK_ID "把指定模块改为绿色"
python -m img2pptx history TASK_ID
python -m img2pptx restore TASK_ID 1
python -m img2pptx batch ./images -o output/batch
```

如果转换时使用了自定义任务目录，应在 `modify`、`history`、`restore` 命令后加上对应的 `--task-root`。

使用自定义任务目录的完整示例：

```bash
python -m img2pptx tasks --task-root output/my-task/tasks
python -m img2pptx history TASK_ID --task-root output/my-task/tasks
python -m img2pptx modify TASK_ID "将标题改为系统架构" --task-root output/my-task/tasks
python -m img2pptx restore TASK_ID 1 --task-root output/my-task/tasks
```

自然语言修改需要模型配置；恢复历史版本会重新构建和渲染。更多参数可运行 `python -m img2pptx --help` 或 `python -m img2pptx replicate --help`。

### 从手写 spec 构建

```bash
python -m img2pptx validate examples/hello.json
python -m img2pptx build examples/hello.json -o output/hello.pptx
```

## 5. 工作原理与输出

1. 预处理图片，建立统一的像素坐标系。
2. 视觉模型识别整体骨架，再通过局部拼图补充细节。
3. 融合 OCR 与图标；数学文本发生分歧时保留待确认信息。
4. 校验结构化 spec，映射坐标并生成 PPT。
5. 使用 LibreOffice → PDF → PNG 渲染，比较原图与预览，执行修改并保存快照。
6. 输出 PPT、预览、对比图和交付报告。

`spec.json` 是可重建、可修改的中间表示。默认任务保存在 `tasks/TASK_ID/`，主要文件包括：

| 文件或目录 | 内容 |
|---|---|
| `spec.json` | 当前结构化绘图描述 |
| `session.json` | 任务状态与版本历史 |
| `snapshots/` | 每版 spec、预览、差异与报告 |
| `comparison.png` | 原图与编号预览对比 |
| `delivery_report.json` | 构建、解析、指标、成本、警告与门禁 |
| `deliver/` | 最终 PPTX 和 PNG；指定 `-o` 时交付到指定目录 |

门禁状态：

- `passed`：通过当前检查，仍建议抽查文字与连接关系。
- `conditional`：存在未通过指标、未完成校正或待确认问题，需人工核对。
- `failed`：执行完整率不足，不应视为合格交付。

L1 检查 spec 执行情况；L1.5 使用灰度与边缘 SSIM 检查外观结构；L2 使用模型评价语义与视觉差异。任何单一指标都不能证明完整复刻正确。

## 6. 配置与排错

完整配置见 [.env.example](.env.example)。

| 配置项 | 用途 |
|---|---|
| `VISION_API_BASE` / `VISION_MODEL` / `VISION_API_KEY` | OpenAI 兼容视觉模型 |
| `SOFFICE_PATH` / `PDFTOPPM_PATH` | 渲染程序完整路径 |
| `MAX_REFINE_ROUNDS` | 默认校正轮数 |
| `SNAP_GRID_PX` | 网格吸附；默认 0，保留原始几何坐标 |
| `TASK_DIR` / `OUTPUT_DIR` | 任务与输出目录 |
| `ICONIFY_OFFLINE` | 离线图标模式 |

| 问题 | 检查方法 |
|---|---|
| 找不到 soffice / pdftoppm | 执行安装章节的依赖检查，配置完整路径 |
| API 返回 401 / 403 | 核对 Key、服务权限和 Base URL |
| API 返回 429 | 检查模型额度或并发；Web 队列满时也返回 429 |
| 模型无法识别图片 | 确认所选模型及服务支持图像输入 |
| 网页跨域请求失败 | 检查后端地址、HTTPS 与 `--allow-origin` |
| 字体、公式或连线仍有差异 | 检查对比图和 spec，使用对话修改或手动校正 |

目前不支持自环边；斜排文字、数学重音符号、密集标签和复杂跨线关系可能需要人工处理。Web UI 目前提供转换和下载，对话修改通过 MCP 或命令行使用。原图与局部裁剪会发送至模型，图标查询可能访问 Iconify；任务文件保存在运行后端的机器上。

## 7. 开发与测试

公开仓库可以运行第 4 节的离线示例。以下回归命令适用于另有本地 `tests/` 和测试素材的开发环境。

```bash
python -m pip install -e ".[dev]"
python -m pytest tests -q
```

显式运行渲染集成测试：

```powershell
# PowerShell
$env:IMG2PPTX_E2E = "1"
python -m pytest tests/test_integration_render.py -q
```

```bash
# Linux / macOS
IMG2PPTX_E2E=1 python -m pytest tests/test_integration_render.py -q
```

2026-11-24 本机回归结果：**207 passed / 1 skipped**；显式开启渲染集成测试后 **1 passed**。真实模型准确率需使用独立标注数据另行验收。

## 项目目录

| 目录 | 内容 |
|---|---|
| `img2pptx/` | 解析、构建、渲染、任务管理及 Web/MCP 服务 |
| `img2pptx/webui/` | 可独立部署的静态前端 |
| `.claude/skills/img2pptx/` | 本地 Skill |
| `examples/` | 公开示例图片与 spec |
| `docs/` | 部署、使用手册与设计记录 |
| `output/` / `tasks/` | 可再生成的运行产物，不应提交到仓库 |

进一步阅读：[部署说明](docs/deployment.md) · [连线实现](docs/connector-rendering.md) · [用户手册](docs/user-manual.md)

## 运行文件管理

`output/`、`tasks/` 与 `cache/` 为运行生成目录，已在 `.gitignore` 中排除。交付文件下载并备份后，可按任务清理旧输出；删除任务目录会同时失去对话修改、版本历史和恢复所需数据。Python 的 `__pycache__/`、`*.pyc` 与 `.pytest_cache/` 可删除，后续运行会自动重建。


## Buy Me a Coffee
如果这个项目对你有帮助，欢迎请作者喝杯咖啡 ☕  
你的支持，是我持续维护和更新的动力。

<p align="center">
  <img src="img/ddb6dbc44751cba456c97bbd98ed0a94.jpg" alt="alt" style="width:33%; height:auto;">
</p>