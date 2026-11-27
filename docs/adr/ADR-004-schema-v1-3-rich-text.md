# ADR-004 Schema v1.3：数学富文本 runs 与交付门禁增量

- 状态：已接受
- 日期：2026-11-23
- 对应方案：§4 schema、§6.5 构建、§6.6 校验闭环、§10 指标（首个真实架构图复盘落地）

## 背景

SEM 论文架构图复盘结论：管线在“工程框图”上可用，但在“学术架构图”上卡在
四类问题——数学符号被 OCR 篡改、上下标/hat 等版式信息丢失、二轮 detail 全局
坐标漂移、豁免机制静默吞掉未收敛差异。修复组合：**数学文本视觉优先 +
runs 富文本 + 局部坐标第二轮校正 + unresolved 强制可见**。

## 决策

Schema **v1.3 增量**（`schema_v1_3.json`，`schema_version` 接受 `1.2|1.3`，
v1.2 文档不加新字段即合法）：

1. **text 富文本**：`content_type`（plain/math/mixed）、`runs[]`
   （text/baseline/italic/accent）、`line_breaks`（preserve/auto）、
   `source`（vision/ocr/fused/user）、`confidence`。runs 与 content 的
    alphanumeric 折叠一致性由 `schema.py` 出 warning（不硬失败）。
2. **权威分流**：`content_type ∈ {math, mixed}` 以视觉为准，OCR 仅交叉校验，
   分歧记 `【待确认】` warning 并压低 confidence（≤0.6，触发人工确认）；
   plain 仍以 OCR 为准。
3. **版式**：`canvas.decorations`（默认 `[]`，防臆造网格/阴影）；
   `$defs.stack`（count/offset/direction）表达堆叠卡片，count<2 视为未填；
   长连线 `waypoints` 必填提示。
4. **构建映射**：runs → python-pptx run，上下标写 `rPr baseline=±30000`
   （python-pptx 无直接 API，落 XML）；hat/bar 用组合字符 U+0302/U+0305，
   并在 `delivery_notes` 标注人工核对；stack 复制 count-1 层背层。
5. **二轮局部校正**：detail 输出 `groups[].local_canvas/local_bbox/
   relative_constraints`，按成员全局并集 bbox 仿射回写；越界只出 warning
   不硬钳制；块间重叠 >10% 出“疑似碰撞”警告，**不自动铺开**。
6. **diff 四态 + 门禁**：豁免台账 `resolved/unresolved/in_progress`；
   `gate.compute_delivery_gate` 聚合为 `passed / conditional / failed`，
   `conditional` 必须携带 `pending_confirmation`（未收敛 diff、数学分歧、
   低分维度），不做静默豁免。门禁只聚合既有阈值，不新增放宽。

## 明确不做

- 不用 LaTeX 引擎渲染数学（组合字符 + baseline 近似，交付注明人工核对）；
- 不做碰撞自动铺开/重排（只报警）；
- 不把 runs 设为必填（v1.2 兼容）；
- 门禁不修改任何既有指标阈值。

## 回归

`tests/test_rich_text.py`（27 项：schema 兼容、runs 构建 XML、分流、
仿射校正、碰撞检测、四态台账、门禁三态、符号折叠归一）+
`testsets/real/sem/math_symbols.json`（T001-MathDense 16 符号，GT 自检 16/16）。
