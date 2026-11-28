# 智能体图片复刻 SOP（CLI / MCP 通用）

本协议适用于能够看图并操作本项目的智能体，不依赖特定客户端或模型。入口为 CLI 或 `img2pptx.mcp_server`；结构化 spec 是唯一绘图依据。先读本文件，再读 README 的安装与参数章节。

## 1. 明确测试模式

- 有视觉 API：执行 `replicate`，记录真实模型名称、配置和调用报告。
- 智能体自身能看图：直接解析原图生成 spec，再执行 `pipeline`；必须标记“智能体看图建 spec”，不能声称验证了项目自动识图。
- fixture：只验证编排，不验证识别准确率。不得以占位图、整张截图或合成图片替代可编辑图元交付。
- 确认输入文件与用户原图一致，保存原始尺寸。默认不重排；需要保持比例时用 `keep_original`。
- 用户指定 PPTX 页宽和页高时，CLI 传 `--slide-size 297x210mm`，MCP 传 `slide_size`，直接写 spec 时设置 `canvas.slide_size.width_in` 和 `height_in`（英寸）。保留 `canvas.width` 和 `height` 的原图坐标尺寸。交付前核对构建报告的 `slide_w_in`、`slide_h_in` 与生成文件的实际页宽、页高。

## 2. 先记录拓扑，再落几何

逐条登记边 ID、源 ID、目标 ID、方向、实线/虚线、颜色、端口位置、全部转折点。区分主数据流、条件输入、反馈和共用总线。视觉相交不等于连接；没有明确分支点时不得猜测节点关系。不可把容器中心当作内部 token 的端口。看不清的关系列入待确认，不得标记工程可用。

节点必须包含可编辑的形状、文字；照片单独用 image_region 裁剪。公式保留所有符号、下标、上标和维度。不要用 Unicode 近似掩盖缺失字符；检查目标字体渲染结果。

## 3. 显式定义端口和路径

- from_anchor / to_anchor 指定 top、bottom、left、right。
- from_offset / to_offset 取 0–1；左右侧从上到下，上下侧从左到右。例如高 200px 的列在顶端下方 40px 接线，offset=0.2。
- straight 仅用于原图直线；刻意斜线允许保留。
- elbow 的每一对相邻点必须同 x 或同 y，包括源端口到首拐点、末拐点到目标端口。waypoints 是全局像素坐标，不含起终点。
- 首段沿源侧外法向出线，末段沿目标侧内法向入线；不要倒穿源节点。
- curve 使用两个 control_points；检查起终点切线方向。曲线不可用折线弦代替验收。
- 共用总线使用独立分支边，精确共用分支坐标；必要时建无文本、无样式的微小 text_only 锚点。每个真实箭头只画一次，不给每一段都加箭头。
- 已明确端口与拐点时不要自动吸附或改写路径来掩盖 spec 错误。移动节点后必须更新端口和拐点并重新构建。

示例：

```json
{"id":"flow","from":"tokens","to":"module","type":"elbow","from_anchor":"right","from_offset":0.2,"to_anchor":"left","to_offset":0.75,"waypoints":[{"x":190,"y":140},{"x":190,"y":260}],"style":{"color":"#000000","width":1.5,"arrow":"end","dash":"solid"}}
```

这些坐标仅演示字段结构，必须与实际两个节点的端口坐标配套。

## 4. 构建、渲染、检查、修复

```bash
python -m img2pptx validate path/to/spec.json
python -m img2pptx pipeline path/to/spec.json --source path/to/source.png -o output/review
```

读取 build_report.json 的 edge_routes 和 routing_issues。边 ID 对应 PPT 中的形状名称。检查 diagonal_elbow（折线中出现斜段）、source_port_reversed、target_port_reversed、missing_curve_controls。修复 spec 后重建，直到问题清零或有明确的人工确认记录。自动流程也会将这些问题传入交付门禁，禁止静默 passed。

必须实际打开生成预览，与原图并排逐边核查：源/目标、箭头数量与方向、虚实线、分支、跨线、端口高度、穿字、穿非目标模块、被填充遮盖、超出画布。自动检查仅覆盖局部几何，不检测全部障碍和语义；routing_issues 为空也不能代替此步骤。字体及全部公式另行逐项核对。SSIM 仅作为定位差异线索，不是正确率。

## 5. 工程交付条件

只有以下条件全部满足，才能称“工程可用”：原图连接关系逐边核对完成；没有未解释的几何告警、漏边、错边和公式缺失；PPT 可重新打开与渲染；节点/文本/边仍是可编辑对象；附 spec、报告和预览。明确照片为栅格裁剪，折线/曲线是可编辑路径，当前不承诺节点移动后的自动吸附。需要自动吸附的用户必须获知此限制。

输出 PPTX + PNG + spec.json + build_report.json / delivery_report.json，并报告使用模式、检查范围、未解决事项。仅构建成功、gate=passed 或 SSIM 达标不得单独作为交付依据。有未解决连线问题时交付标记为草稿，继续修复；没有条件验证的事项明确标记未验证。

## 6. 本图回归

以下命令适用于保有本地回归样例和测试脚本的环境。公开仓库可使用 README 第 4 节的离线示例验证构建与渲染。

```bash
python examples/window_context/make_spec.py
python -m img2pptx pipeline examples/window_context/spec.json --source examples/window_context/source.png -o output/window-context
python -m pytest tests/test_edge_paths.py tests/test_routing_audit.py -q
```

该样例为智能体手工建模，保留原图、建模脚本与 spec 便于复现。需要独立验证真实模型时，直接使用 source.png 执行 replicate，不可用此 spec 作为自动识图预测。
