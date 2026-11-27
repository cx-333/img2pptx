# FastMCP 接入（可选）

方案 §15 第 7 项：工具签名不变，直接封装为 MCP 工具。

## 启动

```bash
pip install fastmcp
python -m img2pptx.mcp_server
```

## Claude Code 注册示例

在项目 `.mcp.json`（或客户端配置）中加入：

```json
{
  "mcpServers": {
    "img2pptx": {
      "command": "python",
      "args": ["-m", "img2pptx.mcp_server"],
      "cwd": "D:/cx/code_practice/img2pptx",
      "env": {
        "VISION_API_KEY": "your-key",
        "OUTPUT_DIR": "./output"
      }
    }
  }
}
```

## 暴露的工具

| 工具 | 说明 |
|---|---|
| `preprocess_image_tool` | 压缩长边，返回可解析图片路径 |
| `crop_region_tool` | 按像素 bbox 裁剪 |
| `search_icon_tool` | 图标检索（返回路径/许可 JSON） |
| `svg_to_png_tool` | SVG 栅格化 |
| `build_pptx_tool` | spec → pptx（冻结签名） |
| `render_preview_tool` | pptx → PNG（多页） |
| `structure_diff_tool` | 本地边缘 SSIM 对比 |
| `replicate_tool` | 图片 → 完整交付（七阶段） |
| `modify_task_tool` | 对话式修改已有任务 |

所有工具内部复用同一批 Python 函数，不改变方案 §5 的签名与行为。
