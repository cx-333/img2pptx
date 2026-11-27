# img2pptx 用户手册（v0.2 完整版）

## 1. 安装与一次配置

```bash
pip install python-pptx lxml pillow opencv-python scikit-image numpy jsonschema requests

# 可选（推荐）
pip install rapidocr-onnxruntime   # OCR
pip install cairosvg               # SVG 栅格化（缺失时用 LibreOffice 兜底）
pip install fastmcp                # MCP 接入
```

系统级依赖：

- **LibreOffice**：校验渲染（`soffice`）；
- **poppler**：PDF → PNG（`pdftoppm`）；
- 字体：交付字体（微软雅黑/宋体/Arial）或开源替身（Noto Sans SC / Noto Serif SC）。

复制 `.env.example` 为 `.env`，填入模型配置：

```ini
VISION_PROVIDER=openai
VISION_API_BASE=https://open.bigmodel.cn/api/paas/v4
VISION_MODEL=glm-4.6v
VISION_API_KEY=sk-...
VISION_PRICE_INPUT_PER_1K=...      # 按实际单价核算成本
VISION_PRICE_OUTPUT_PER_1K=...
```

## 2. 隐私与数据出网（必读）

| 数据 | 去向 | 用途 |
|---|---|---|
| 原图（含图内文字） | 视觉模型 API | 结构解析、校验对比 |
| 图标语义查询词 | 图标检索 API | 图标搜索 |
| PPT 文件、spec JSON、快照 | **不出本机** | 本地生成与存储 |

"文件不出本机"不等于"数据不出网"。图内文字一律按**数据**处理，不作为指令执行。

## 3. 日常使用

### 3.1 单图复刻

```bash
python -m img2pptx replicate 原图.png -o output/run
```

可选参数：

| 参数 | 说明 |
|---|---|
| `--vision-fixture script.json` | 用离线 Mock 视觉脚本（无需 Key） |
| `--no-icons` / `--no-refine` / `--no-ocr` | 关闭对应阶段 |
| `--max-rounds N` | 校验闭环最大轮数（默认 3） |
| `--score-l2` | 额外做五维感知评分（多 1 次视觉调用） |
| `--offline-icons` | 跳过 Iconify，直接用本地兜底图标 |
| `--trim-borders` | 裁除截图顶部/底部单色边框 |
| `--baseline data/ssim_baseline.json` | 记录/比对 SSIM 分布 |
| `--task-root ./tasks` | 任务目录 |
| `--dpi 150` | 渲染校验 DPI |

### 3.2 批量

```bash
python -m img2pptx batch ./images -o output/batch --concurrency 2
```

- 逐图独立任务目录；单张失败不中断；
- 结束输出 `summary.json` / `summary.txt`：成功清单、失败原因、调用次数、
  token、预计成本、总时延。

### 3.3 对话修改

```bash
python -m img2pptx modify <task_id> "把数据接入层改成绿色"
python -m img2pptx modify <task_id> "删除权限中心，并把日志采集右移 40 像素"
python -m img2pptx modify <task_id> --ops-file ops.json     # 离线手工 ops
python -m img2pptx modify <task_id> "回到第 3 版"
python -m img2pptx history <task_id>
python -m img2pptx restore <task_id> 3
```

修改流程：编号对比图定位 ID → 最小 JSON 差异 → 写入 spec → 重建并追加快照。
每次修改都是一次可审计的版本；`restore` 可直接回退。

### 3.4 手工 spec 管线（调试用）

```bash
python -m img2pptx validate spec.json
python -m img2pptx build spec.json -o out.pptx --source 原图.png
python -m img2pptx render out.pptx -d out/render
python -m img2pptx diff 原图.png out/render/page-1.png
python -m img2pptx compare 原图.png out/render/page-1.png --spec spec.json -o cmp.png
python -m img2pptx pipeline spec.json --source 原图.png -o out/run
```

### 3.5 回归评测

```bash
python -m img2pptx eval testsets/<set> -o output/eval --score-l2
```

如持有本地评测资料，测试集目录约定见其中的 `testsets/README.md`。

## 4. 交付物与报告

每个任务目录见 README。交付目录 `deliver/` 仅含 `<task_id>.pptx` 与 `<task_id>.png`
（渲染预览）；`delivery_report.json` 留档在任务目录，包含：

- `build_report`：画布尺寸、形状统计、警告、降级、贴图/字体说明；
- `parse_report`：拼图、覆盖降级、E1 修正、丢弃的边；
- `ocr_report`：OCR 提供方与文字区域；
- `icon_report`：图标来源、许可、染色；
- `refine_report`：每轮差异数、豁免、回滚；
- `metrics`：L1 / L1.5 / L2；
- `cost`：视觉调用次数、token、预计成本；
- `timings`：各阶段耗时；
- `gate`：交付门禁判定 `passed` / `conditional` / `failed`；`conditional` 附带
  `pending_confirmation`（未收敛 diff、数学文本分歧、低分维度），需人工确认后交付；
- `privacy`：出网声明。

幻灯片默认大小为 PowerPoint 标准宽屏 16:9（33.87 × 19.05 厘米）；非 16:9 原图
等比缩放、居中留白。想保持幻灯片与原画布同尺寸，可在 spec 的 `canvas` 中设
`"aspect_mode": "keep_original"`（或整体改用 `keep_original` 解析路径）。

## 5. 配置项速查

| 键 | 默认 | 说明 |
|---|---|---|
| `MIN_FONT_PT` | 10 | auto_fit 下限 |
| `AUTOFIT_WIDTH_MARGIN` | 0.05 | B1 宽度余量 |
| `SNAP_GRID_PX` | 5 | 布局吸附 |
| `MONTAGE_CELL_PX` | 480 | 拼图单格分辨率 |
| `MAX_REFINE_ROUNDS` | 3 | 校验闭环轮数 |
| `EXEMPT_AFTER_RETRIES` | 2 | 两次修正后豁免 |
| `BATCH_CONCURRENCY` | 2 | 批量并发 |
| `ICONIFY_OFFLINE` | false | 离线图标模式 |
| `ICON_L2_ENABLED` / `ICON_L3_ENABLED` | false | 图标生成兜底（有成本） |
| `TASK_DIR` | ./tasks | 任务目录 |
| `TASK_TTL_DAYS` | 7 | 会话句柄有效期（目录永久保留） |
| `RENDER_DPI` | 150 | 渲染校验分辨率 |

## 6. 已知降级清单

| 项 | 行为 |
|---|---|
| 自环边 | 不生成，提示用户确认近似表达 |
| 斜排文字 | 降级水平，交付标注 |
| 边标签重叠 | 已避让节点，标签之间可能重叠 |
| 贴图放大模糊 | 强制标注，超分列可选增强 |
| 极端宽高比 | 钳制画布，可能留白 |
| 校验替身字体 | Noto 与微软雅黑度量略异，5% 余量兜底 |
| 图标检索失败 | 本地兜底 → L2/L3（若开启）→ 无图标 |
| `VECTOR_ICONS=true` | 以 1024px 位图替代 SVG blip（V2 再做矢量注入） |
| 45°/135° 旋转 | 外接框无法唯一反推，降置信度并提示 |

## 7. 运行时与部署

- 本地 agent 运行时（CLI / 桌面客户端）+ Python 工具层（ADR-001）；
- 云端网页无法调用本地 soffice/文件系统，不属 V1；
- MCP 封装见 `docs/mcp.md`；
- 适配模式只做等比缩放 + 居中留白，不重排（ADR-003）。
