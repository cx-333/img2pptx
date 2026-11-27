# Web UI 与 Skill + MCP

## 本机网页

安装 Python 依赖及 LibreOffice、Poppler。确保 soffice 和 pdftoppm 在 PATH，或在项目 .env 配置 SOFFICE_PATH / PDFTOPPM_PATH。

```powershell
python -m pip install -e ".[mcp,ocr,dev]"
python -m img2pptx.web
```

打开 http://127.0.0.1:7860，填写 OpenAI 兼容 Base URL（通常以 /v1 结尾，不含 /chat/completions）、Key 和支持图像输入的模型名，上传图片。Key 不保存到浏览器。图片和 Key 会经过你指定的后端，图片还会发送到模型 API，请只连接可信服务。

默认同时处理 2 个任务，在途任务上限 8，超额返回 429。支持 PNG/JPEG/WebP，浏览器限制 10MB，服务限制请求 16MB、2400 万像素。下载包含 PPTX、预览 PNG、门禁与指标报告。conditional 需核对待确认项，failed 不应作为合格交付。

任务文件保存在 output/web；任务索引在进程内，重启后旧链接失效但文件仍保留。停服后可清理旧任务目录。当前实现面向本机/可信团队，不含多租户账号、持久队列或崩溃恢复。

## GitHub Pages 与容器

Pages 只能托管静态前端，Python、LibreOffice 必须在独立后端运行。仓库提供手动触发的 .github/workflows/pages.yml。在仓库 Settings → Pages 选择 GitHub Actions，然后运行 Publish Web UI。

网页填写后端地址；后端显式允许前端 Origin（不含仓库子路径）：

```powershell
python -m img2pptx.web --allow-origin https://YOUR-NAME.github.io
```

HTTPS Pages 连接 HTTP 后端可能被浏览器混合内容/本地网络策略拦截，推荐同源 HTTPS 代理或直接打开本机 UI。Key 不得写入仓库、Pages 或 URL。

公网部署须由反向代理提供 TLS、登录、请求大小/频率限制和模型出口白名单，阻断内网/元数据地址。CORS 不是鉴权。服务允许自定义模型地址，不应将默认服务直接暴露公网。

容器配置已提供，当前环境未构建验证：

```sh
docker build -t img2pptx .
docker run --rm -p 127.0.0.1:7860:7860 -v img2pptx-data:/data img2pptx
```

## 桌面 Skill + MCP

项目已有 .claude/skills/img2pptx/SKILL.md，可将完整 img2pptx 目录复制到客户端技能目录（例如 Codex 的 ~/.agents/skills/img2pptx/）。无需在技能正文写入 Key。

Codex ~/.codex/config.toml 示例，替换为自己的绝对路径：

```toml
[mcp_servers.img2pptx]
command = "D:/path/to/python.exe"
args = ["-m", "img2pptx.mcp_server"]
cwd = "D:/cx/code_practice/img2pptx"
tool_timeout_sec = 1800

[mcp_servers.img2pptx.env]
VISION_API_BASE = "https://YOUR-PROVIDER/v1"
VISION_MODEL = "YOUR-VISION-MODEL"
```

VISION_API_KEY 通过客户端环境或项目 .env 配置，不要提交。先调用 doctor_tool，再调用 replicate_tool（本地图片绝对路径）；读取 gate、warnings 和交付路径。modify_task_tool 修改，task_history_tool 查看历史，restore_task_tool 恢复版本。stdio MCP 拥有当前用户文件权限，仅连接可信客户端。

也支持桌面模型自己看图生成 v1.3 spec，然后调用 build_pptx_tool、render_preview_tool、structure_diff_tool，由桌面模型负责校正，此路径不需要额外视觉 API。

## SEM 验收

以下命令适用于保有本地 SEM 样例和测试脚本的环境。公开仓库可使用 README 第 4 节的离线示例验证部署。

```powershell
python -m pytest tests -q
python -m img2pptx replicate examples/real_test/sem.png -o output/engineering-sem/deliver --task-root output/engineering-sem/tasks --vision-fixture examples/real_test/vision_fixture.json --offline-icons --max-rounds 2 --score-l2
```

fixture 验证复杂 spec、构建/渲染和交付链路，不代表真实模型识别准确率。真实模型验收须移除 --vision-fixture，配置 Key 和模型，人工核对节点、连线、文字与数学符号。不能仅凭 Mock 测试宣称生产准确率。
