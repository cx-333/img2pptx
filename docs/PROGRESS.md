# 实施进度（对照方案 §13）

日期：2026-11-23　版本：0.2.0

## 阶段总览

| 阶段 | 状态 | 说明 |
|---|---|---|
| P0 准备 | ✅ | ADR ×3、schema v1.2、E1 单元测试、hello-world |
| MVP | ✅ | 手写 JSON → build → 渲染 → SSIM → 编号对比 |
| M1 视觉解析 + OCR + 布局 | ✅（离线验证） | 两轮解析、拼图编号、覆盖降级、OCR 融合、E1、画布钳制 |
| M2 图标 + 贴图 + 字体 | ✅（L1 本地验证） | Iconify 客户端、本地兜底、染色分支、SVG→PNG、贴图、B1 |
| M3 校验闭环 + 指标 | ✅（Mock 验证） | modify/add/remove、哈希豁免、快照回滚、配准 SSIM、L1/L1.5 |
| M4 对话 + 批量 + L2/L3 图标 | ✅（离线验证） | 任务目录、版本恢复、编号图定位、批量并发与汇总、L2/L3 代码 |
| M5 测试集与调优 | ⚠️ 框架就绪 | eval harness + 合成用例；50–100 张真实集与实联调优待做 |
| 复盘改进（学术架构图可交付升级） | ✅（离线回归） | schema v1.3：runs 富文本、OCR 分流、局部坐标校正、diff 四态 + 门禁、符号金标准（ADR-004） |
| 可选 FastMCP | ✅ 代码就绪 | `img2pptx/mcp_server.py`，需安装 fastmcp |

## 已实测（本机，离线 Mock）

- **单元测试**：193 passed / 1 skipped（E2E 默认跳过；`IMG2PPTX_E2E=1` 时通过）
- **端到端**：`replicate` 约 49–62s；Mock 视觉 5 次；本地图标解析（含 LibreOffice 栅格化）；多次构建/渲染
- **L1**：完整率 1.0，位置误差 0.0008，尺寸误差 0.0%（尺寸吸附带 2% 相对误差上限，保护小节点），ΔE2000 0.22
- **L1.5**：edge SSIM ≈0.90、gray SSIM ≈0.96（合成原图，仅管线冒烟）
- **解析准确度**：GT=pred 时 precision/recall/text/type/fill = 1.0
- **校验闭环**：空差异首轮收敛；同一差异第 3 次豁免；不可应用操作回滚最优版
- **对话修改**：改色 v4 成功；`history` / `restore` / 手动 ops 通过
- **批量**：1 图成功，汇总 JSON/TXT、成功率、免干预通过率、P50/P90 时延与成本合计生成
- **成本时延**：逐图记录见 `docs/budget.md`；真实模型 token 待实联补录
- **评测**：`eval testsets/synthetic` L1 四项 pass rate 1.0，L1.5 ≈0.90
- **渐变/阴影**：gradFill 与 outerShdw 渲染验证通过；无效渐变降级纯色并记录
- **真实图（SEM，1421×518，98 节点 / 51 连线）**：L1 完整率 1.0、位置 0.0014、尺寸 1.79%、ΔE 3.39 全过；L1.5 edge SSIM 0.633；11 张拼图、无降级、Mock 编排 53s
- **指标修正**：颜色采样改为整框众数并跳过容器/遮挡/微小图元；小文本框自适应内边距；容器面板纳入 1–9 z 带
- **数学富文本/门禁（2026-11-23，离线 Mock）**：runs 上下标 baseline XML、hat/bar 组合字符、
  stack 复制层渲染验证；`gate.status` 三态判定接入 replicate 输出与 `delivery_report.json`；
  T001-MathDense 清单对人工核对 GT 自检 16/16（Unicode 上下标与 LaTeX 记号折叠归一）

## 未实联验证（环境限制）

本机 HTTPS 被 SSL 拦截，以下路径仅完成实现 + 单测（假响应），**未对真实服务验证**：

1. GLM-4.6V 真实解析质量、返回格式稳定性、超时/限流行为；
2. Iconify 真实检索结果与许可元数据；
3. CogView 文生图 + rembg；
4. RapidOCR 实机识别（引擎未安装，适配器与 sidecar 已测）；
5. 真实 50–100 张测试集上的 L2/L3 指标与调优。

接入方式：配置 `VISION_API_KEY`、确认出网后执行 `python -m img2pptx replicate ...`。

## 与方案的关键映射

| 方案条目 | 落点 |
|---|---|
| §4 schema + E1 | `schema_v1_3.json`（兼容 1.2）、`schema.py`、`geometry.py` |
| §5 冻结签名 | `preprocess/ocr/icons/builder/render/structure_diff` 同名函数 |
| §6.2 拼图三规则 | `montage.py` + `orchestrate.py` 覆盖降级 |
| §6.6 modify/add/remove + 豁免 | `spec_ops.py`、`refine.py` |
| §6.7 交付 | `orchestrate.py` delivery_report + 编号对比图 |
| 复盘 P0-C 门禁 | `gate.py`、`orchestrate.py` `pending_confirmation` |
| 复盘 P2 符号金标准 | `testsets/real/sem/math_symbols.json`、`metrics.evaluate_math_runs` |
| §7 字体两档 / B1 / B2 | `fonts.py`、`render.py`、ADR-002 |
| §8 任务与快照 | `taskstore.py`、`dialogue.py` |
| §9 成本时延 | `vision.cost_summary`、`timings` |
| §10 三层指标 | `metrics.py`、`structure_diff.py`、`baseline.py` |
| §11 测试集 | `testsets/README.md`、`eval.py` |
| §13 批量语义 | `batch.py` |
| §15 可选 MCP | `mcp_server.py`、`docs/mcp.md` |

## 下一轮建议

1. 配置真实 Key，按 §11 建 50–100 张分层测试集，跑 L2/L3 与成本基线；
2. 根据真实模型输出修补提示词与解析容错（尤其 detail 覆盖与 diff 枚举）；
3. 用实测分布替换 SSIM 初始阈值，启动分布法报警；
4. 视需要开启图标 L2/L3 并评估成本；
5. V2 真·重排（Sugiyama）单独立项，V1 不做；
6. 真实视觉模型接入后，用 T001-MathDense 回归本图：符号准确率 1.0、
   分组中心偏移中位数 < 组宽 2%、重叠 ≤10%、L2 均值 ≥4（见
   `testsets/real/sem/math_symbols.json` 的 `regression_rules`）。
