<p align="right"><a href="README.md">简体中文</a> · <strong>English</strong></p>

# img2pptx

Convert architecture diagrams, flowcharts, and figures from research papers into editable PowerPoint slides.

A vision model, optionally assisted by OCR, extracts a structured diagram specification (`spec`) from the source image. The project rebuilds the layout with PowerPoint shapes, text boxes, and paths, then compares the rendered slide with the source to refine the result. Use the Web UI, a local agent Skill with MCP, the command line, or the Python API.

> The offline pipeline and SEM example have been verified. Review live model results diagram by diagram. A successful build or a passing delivery check still requires a review of the text, mathematical notation, and connections.

## Conversion example

> The reconstructed diagram can be edited directly in PowerPoint.

| Original diagram | Rendered PowerPoint slide |
| --- | --- |
| ![Original two-stage segmentation network diagram](docs/assets/figure1-source.png) | ![Rendered preview of the editable PowerPoint slide](docs/assets/figure1-pptx-render.png) |

An agent wrote the structured spec by referring to the source image. The project built and rendered it as a single slide. Modules, equations, and connectors are editable. Endoscopy photos and segmentation masks are retained as separate images. After rendering, 80 connectors and paths, including those in the legend, were checked against the source.

## Agent workflow

When using a CLI, desktop assistant, or MCP client to reproduce a diagram, follow the [agent SOP (Chinese)](docs/agent-sop.md). It covers topology, ports, connector routing, render review, and delivery criteria. The build report records `edge_routes` and `routing_issues` so geometric issues can be flagged during automated checks.

## Quick start

Run all commands from the project root. Install the dependencies, verify an offline example, configure a vision model, and then convert and review your own image.

| Task | Where to start | Model API key |
| --- | --- | --- |
| Upload an image, preview the result, and download it | Web UI, section 2 | Enter a key in the UI |
| Convert and revise a diagram in a desktop assistant | Skill and MCP, section 3 | Required for automatic parsing. An assistant can also write the spec directly |
| Verify the local installation | Offline build and render, section 4 | No |
| Integrate with scripts or run batch conversions | CLI, section 4 | Required to parse images with a vision model |
| Build from an existing spec | `build` or `pipeline` | No |

1. Install Python, LibreOffice, and Poppler as described in section 1. Confirm that the dependency check returns both executable paths.
2. Run `python -m img2pptx.web` and open <http://127.0.0.1:7860>.
3. Enter the vision API base URL, model name, and API key. Upload an image and start the conversion.
4. Review the preview, quality notices, and connections. Download the PPTX and retain the spec and snapshots from the task directory if you plan to revise the conversion later.

To get started without a model API key, run the offline example in section 4. It still requires local rendering dependencies.

### One-step local setup with an agent

Download and extract the project, or clone the repository. Open the project root in a desktop assistant with terminal access, such as Codex (recommended), Qoder, Zcode, or WorkBuddy. Paste this setup request into the assistant:

```text
Set up img2pptx in the current project directory. Follow the README to check Python, LibreOffice, and Poppler, and install the project dependencies. Run the offline example in section 4 and confirm that it produces a PPTX and a preview image.
```

To convert your own image, save it on your computer, then give the assistant a request like this. The width and height are optional; replace the path and dimensions with your own values.

```text
Convert <path-to-image> into an editable PPTX. Set the slide size to A × B cm.
```

The resulting PPTX is written under the project's `output/` directory. Review its preview, text, formulas, and connections against the source before using it. The Web UI is also available at <http://127.0.0.1:7860>; automatic image parsing requires a compatible vision model API key.

[Installation](#1-installation) · [Web UI](#2-web-ui) · [Skill and MCP](#3-local-skill-and-mcp) · [Command line](#4-command-line-and-offline-examples) · [Outputs](#5-pipeline-and-outputs) · [Troubleshooting](#6-configuration-and-troubleshooting)

## Features and limitations

- Two-pass vision parsing. The model identifies the overall diagram structure, then extracts details from numbered crops. The pipeline retries missing nodes separately.
- Editable text and shapes with colors, borders, rotation, rich text, subscripts, superscripts, and stacked shapes.
- Straight connectors, single-path polylines, and Bézier curves with anchors, distinct ports, and alignment of nearly collinear trunks.
- Optional OCR and icon lookup with a local icon fallback.
- Rendered previews, source comparisons, automatic refinement, task snapshots, natural-language edits, and version restoration.
- Folder batch processing, structural metrics, and evaluation against annotated test sets.

Image regions and icons are typically embedded as pictures and edited as whole objects. You can edit polyline vertices in PowerPoint. If you move a node, adjust its polyline endpoints manually. The default 16:9 canvas preserves the diagram layout by scaling it proportionally and centering it with padding as needed. Set `canvas.aspect_mode = "keep_original"` in a hand-written spec to retain the original aspect ratio.

### Set the PowerPoint slide width and height

Enter `297x210mm` in the Web UI slide size field or pass `--slide-size` when converting. Supported units include `mm`, `cm`, `in`, and `px` at 96 DPI. This sets the actual slide dimensions in the PPTX. The diagram scales proportionally and is centered on the page. By default, each side must be between 1 and 56 inches. Missing units or dimensions outside the range produce an error. Omitting the size keeps the default behavior.

```bash
python -m img2pptx replicate diagram.png --slide-size 297x210mm -o output/a4
python -m img2pptx pipeline examples/demo_arch.json --source examples/source_demo.png --slide-size 210x297mm -o output/portrait
python -m img2pptx modify TASK_ID "Set the PPTX size to 29.7x21cm"
```

The `build`, `batch`, and `modify` commands also accept `--slide-size`. MCP clients can pass `slide_size: "297x210mm"`. In a hand-written spec, set `width_in` and `height_in` under `canvas.slide_size`. Task edits retain the saved dimensions, and restoring a historical version uses the dimensions saved in that version.

## 1. Installation

### System dependencies

| Dependency | Purpose | Requirement |
| --- | --- | --- |
| Python | Run the project | Python 3.9 or later. Python 3.11 is recommended for new environments |
| LibreOffice | Convert PPTX to PDF | `soffice` executable |
| Poppler | Convert PDF to PNG | `pdftoppm` executable |
| Chinese fonts | Render and preview Chinese text | Noto Sans CJK is recommended. Font substitutions can affect layout |

On Debian or Ubuntu, use these commands to install the rendering tools and fonts.

```bash
sudo apt-get update
sudo apt-get install libreoffice-impress poppler-utils fonts-noto-cjk
```

On Windows, install LibreOffice and Poppler, then add their executable directories to PATH or specify the full executable paths in `.env`.

### Python environment

Create a virtual environment from the project root.

```bash
python -m venv .venv
```

Choose the activation command for your platform.

```powershell
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
```

```bash
# Linux / macOS
source .venv/bin/activate
```

Install the base dependencies.

```bash
python -m pip install -e .
```

Include the relevant extras if you need optional features.

```bash
python -m pip install -e ".[mcp,ocr,icons,dev]"
```

| Extra | Purpose |
| --- | --- |
| `mcp` | FastMCP support for desktop clients |
| `ocr` | Text recognition with RapidOCR |
| `icons` | Icon conversion with CairoSVG. Some platforms also require the Cairo runtime |
| `dev` | Tests with pytest |

Run the dependency check to find both rendering executables.

```bash
python -c "from img2pptx.render import find_soffice, find_pdftoppm; print(find_soffice()); print(find_pdftoppm())"
```

Both lines should contain executable paths. If either line shows `None`, configure that dependency before converting.

## 2. Web UI

### Start the service

```bash
python -m img2pptx.web
```

Open [http://127.0.0.1:7860](http://127.0.0.1:7860) in your browser. You can also run `img2pptx-web` after installing the project.

### Convert an image

1. Leave the conversion service URL blank when using the bundled local UI. Enter the backend URL if you deployed the frontend separately.
2. Enter an OpenAI-compatible **base URL**, such as `https://YOUR-PROVIDER/v1`. Use the API base path before the `/chat/completions` endpoint.
3. Enter the name of a model that accepts images and its API key.
4. Upload a PNG, JPEG, or WebP, choose the number of automatic refinement rounds, and start the conversion.
5. Review the results and quality notices, then download the PPTX, PNG, and JSON report.

The browser does not store the API key. The configured backend receives the image and key, and sends the image to the model API. Use trusted services. The UI accepts uploads up to 10 MB. The server limits JSON requests to 16 MB and images to 24 megapixels. By default, two jobs run concurrently, with a maximum of eight in-flight jobs. A full queue returns HTTP 429.

Use `--port` and `--root` to select a port and output directory.

```bash
python -m img2pptx.web --port 7860 --root output/web
```

The Web UI keeps its task index in memory. Restarting the service invalidates existing download links, while generated files remain under `output/web/` by default. Download results you want to keep and manage file retention on the backend host.

### Deploy the frontend to GitHub Pages

GitHub Pages can serve the static frontend. Use a separate backend to run Python and LibreOffice and store task files.

The repository includes a [Pages publishing workflow](.github/workflows/pages.yml). After pushing the repository to GitHub, select **GitHub Actions** under **Settings → Pages**, then run **Publish Web UI** manually. Enter the reachable backend URL in the UI and use `--allow-origin` on the backend to allow the frontend origin.

```bash
python -m img2pptx.web --allow-origin https://YOUR-NAME.github.io
```

An origin contains the scheme, hostname, and optional port. Omit the repository subpath. Browsers may block requests from an HTTPS page to an HTTP backend because of mixed-content or local-network rules. Use an HTTPS backend or the bundled local UI.

The service binds to `127.0.0.1` by default. For a public deployment, configure TLS, authentication, rate limits, and an allowlist for outbound model traffic. Configure authentication separately from CORS. The current implementation has no multi-tenant accounts, persistent queue, or crash recovery. See [deployment (Chinese)](docs/deployment.md) for container and deployment details.

## 3. Local Skill and MCP

### Install and configure

Install the MCP extra.

```bash
python -m pip install -e ".[mcp]"
```

The project includes `.claude/skills/img2pptx/SKILL.md`. Copy the entire `img2pptx` skill directory to a location supported by your desktop client, such as `~/.agents/skills/img2pptx/` for Codex. The Skill defines the workflow and MCP provides the local tools.

Copy `.env.example` to `.env` in the project root and fill in the vision model settings.

```dotenv
VISION_PROVIDER=openai
VISION_API_BASE=https://YOUR-PROVIDER/v1
VISION_MODEL=YOUR-VISION-MODEL
VISION_API_KEY=YOUR-API-KEY
```

For Codex, add an entry like the one below to `~/.codex/config.toml`.

```toml
[mcp_servers.img2pptx]
command = "D:/path/to/img2pptx/.venv/Scripts/python.exe"
args = ["-m", "img2pptx.mcp_server"]
cwd = "D:/path/to/img2pptx"
tool_timeout_sec = 1800
```

Set the absolute paths to your Python executable and project directory. On Linux and macOS, the virtual environment executable is usually `.venv/bin/python`. Other clients can use the same `command`, `args`, and `cwd` values. You can also provide model settings through the client's environment. Keep API keys out of the Skill and version control. The project's `.env` values take precedence over matching process environment variables.

### Use the tools

Confirm that MCP is connected, then ask the client to convert an image using a prompt like the one below.

> Convert this local architecture diagram into an editable PowerPoint slide. Keep the original layout and return a preview with any items that need review.

| Tool | Purpose |
| --- | --- |
| `doctor_tool` | Check LibreOffice and Poppler |
| `replicate_tool` | Run the full conversion using an absolute image path |
| `modify_task_tool` | Revise a task using its ID and a natural-language request |
| `task_history_tool` | List historical versions |
| `restore_task_tool` | Restore a version and rebuild |
| `build_pptx_tool` / `render_preview_tool` | Build and render from a spec |
| `structure_diff_tool` | Compare the structures of the source image and the rendered slide |

MCP returns local file paths. Review `gate`, `warnings`, and the reports before delivering files. A desktop assistant with vision capabilities can also write the spec directly from the image and call the build and render tools. This workflow can run without configuring the project's vision API.

## 4. Command line and offline examples

Run the commands from the project root. Once installed, `img2pptx` is also available as a shorthand for `python -m img2pptx`.

### Verify the build and rendering without an API key

Use the public example spec to verify the local build and rendering setup.

```bash
python -m img2pptx pipeline examples/demo_arch.json --source examples/source_demo.png -o output/demo
```

Open the PPTX and preview in the output directory. This example uses a prepared spec to verify the build and rendering stages. Use your own image and a vision model in the next section to evaluate recognition.

### Convert with a vision model

Copy the configuration template using the command for your platform.

```powershell
# Windows PowerShell
Copy-Item .env.example .env
```

```bash
# Linux / macOS
cp .env.example .env
```

Set `VISION_API_BASE`, `VISION_MODEL`, and `VISION_API_KEY` in `.env` before running a conversion.

```bash
python -m img2pptx replicate examples/source_demo.png -o output/real/deliver --score-l2
```

To convert your own image, change the input path and output directory.

```bash
python -m img2pptx replicate "path/to/diagram.png" --task-root output/my-task/tasks -o output/my-task/deliver
```

Record the task ID returned by the command. Open the PNG preview and `comparison.png` to verify text, arrow directions, and endpoints. Review `gate`, `warnings`, and items requiring confirmation in `delivery_report.json`, then edit the PPTX in PowerPoint.

| Option | Purpose |
| --- | --- |
| `--max-rounds 2` | Refine the result up to twice |
| `--no-refine` | Skip automatic refinement |
| `--no-ocr` | Skip OCR |
| `--offline-icons` | Use the local icon fallback |
| `--score-l2` | Ask the vision model to score the final result |
| `--task-root PATH` | Set the task directory and reuse it for later edits or restores |

### Revise, restore, or convert in batch

Replace `TASK_ID` with the ID from the conversion.

```bash
python -m img2pptx modify TASK_ID "Change the selected module to green"
python -m img2pptx history TASK_ID
python -m img2pptx restore TASK_ID 1
python -m img2pptx batch ./images -o output/batch
```

If you set a custom task directory during conversion, pass the same `--task-root` to `modify`, `history`, and `restore`.

```bash
python -m img2pptx tasks --task-root output/my-task/tasks
python -m img2pptx history TASK_ID --task-root output/my-task/tasks
python -m img2pptx modify TASK_ID "Change the title to System Architecture" --task-root output/my-task/tasks
python -m img2pptx restore TASK_ID 1 --task-root output/my-task/tasks
```

Natural-language edits require model configuration. Restoring a version rebuilds and renders the slide. For more options, run `python -m img2pptx --help` or `python -m img2pptx replicate --help`.

### Build from a hand-written spec

```bash
python -m img2pptx validate examples/hello.json
python -m img2pptx build examples/hello.json -o output/hello.pptx
```

## 5. Pipeline and outputs

1. Preprocess the image and establish a common pixel coordinate system.
2. Identify the overall diagram with the vision model and extract details from local crops.
3. Integrate OCR and icon results, and flag disagreements in mathematical text for review.
4. Validate the structured spec, map coordinates, and build the PowerPoint slide.
5. Use LibreOffice to create a PDF and convert it to PNG. Compare the preview with the source, refine the result, and save snapshots.
6. Write the PPTX, preview, comparison image, and delivery report.

`spec.json` is the editable intermediate representation from which the slide can be rebuilt. Tasks are stored under `tasks/TASK_ID/` by default.

| File or directory | Contents |
| --- | --- |
| `spec.json` | Current structured diagram description |
| `session.json` | Task state and version history |
| `snapshots/` | Specs, previews, differences, and reports for each version |
| `comparison.png` | Source image alongside the numbered preview |
| `delivery_report.json` | Build and parsing results, metrics, cost, warnings, and delivery status |
| `deliver/` | Final PPTX and PNG. Use `-o` to specify a different delivery directory |

Read the delivery status before using the result.

- `passed` means the result passed the configured checks. Review the text and connections before using the slide.
- `conditional` flags unmet metrics, incomplete refinement, or items that need manual review.
- `failed` indicates that too much of the spec could not be built for the result to qualify for delivery.

L1 checks whether the spec was built as intended. L1.5 uses grayscale and edge SSIM to compare visual structure. L2 uses a model to assess semantic and visual differences. Review the rendered slide against the source to assess overall fidelity.

## 6. Configuration and troubleshooting

See [.env.example](.env.example) for the full configuration.

| Setting | Purpose |
| --- | --- |
| `VISION_API_BASE` / `VISION_MODEL` / `VISION_API_KEY` | OpenAI-compatible vision model settings |
| `SOFFICE_PATH` / `PDFTOPPM_PATH` | Full paths to the rendering executables |
| `MAX_REFINE_ROUNDS` | Default number of refinement rounds |
| `SNAP_GRID_PX` | Grid snapping. The default of 0 preserves the original geometry |
| `TASK_DIR` / `OUTPUT_DIR` | Task and output directories |
| `ICONIFY_OFFLINE` | Offline icon mode |

| Issue | What to check |
| --- | --- |
| `soffice` or `pdftoppm` is missing | Run the dependency check from the installation section and set the full executable paths |
| The API returns 401 or 403 | Verify the API key, permissions, and base URL |
| The API returns 429 | Check the model quota and concurrency. The Web UI also returns 429 when its queue is full |
| The model cannot read the image | Confirm that the chosen model and service accept image input |
| The browser blocks a cross-origin request | Check the backend URL, HTTPS, and `--allow-origin` |
| Fonts, formulas, or connections still differ | Inspect the comparison image and spec. Revise the diagram through a natural-language request or edit the spec manually |

Self-loop edges are currently unsupported. Rotated text, math accents, tightly packed labels, and complex crossings may need manual work. The Web UI provides conversion and downloads. Use MCP or the CLI for natural-language revisions. The vision model receives the source image and local crops, and icon lookup may contact Iconify. Task files are stored on the backend host.

## 7. Development and testing

Use the offline example in section 4 to test the public repository. The regression commands below require a development environment with the local `tests/` directory and test assets.

```bash
python -m pip install -e ".[dev]"
python -m pytest tests -q
```

Set `IMG2PPTX_E2E=1` to enable the rendering integration test.

```powershell
# PowerShell
$env:IMG2PPTX_E2E = "1"
python -m pytest tests/test_integration_render.py -q
```

```bash
# Linux / macOS
IMG2PPTX_E2E=1 python -m pytest tests/test_integration_render.py -q
```

The local regression run on 2026-11-24 reported **207 passed and 1 skipped**. The rendering integration test reported **1 passed** when explicitly enabled. Evaluate live model accuracy separately on independently annotated data.

## Project layout

| Directory | Contents |
| --- | --- |
| `img2pptx/` | Parsing, building, rendering, task management, and Web and MCP services |
| `img2pptx/webui/` | Standalone static frontend |
| `.claude/skills/img2pptx/` | Local agent Skill |
| `examples/` | Public example images and specs |
| `docs/` | Deployment guide, user manual, and design notes |
| `output/` / `tasks/` | Regenerable runtime output excluded from version control |

[Deployment](docs/deployment.md) · [Connector rendering](docs/connector-rendering.md) · [User manual](docs/user-manual.md) (in Chinese)

## Runtime files

Git ignores the generated `output/`, `tasks/`, and `cache/` directories. Once you have downloaded and backed up your deliverables, you can clean up old outputs by task. Deleting a task directory removes the data needed for later edits and version restoration. Python recreates `__pycache__/`, `*.pyc`, and `.pytest_cache/` as needed.

Regression fixtures, images, and annotations are kept in the local development environment.

## Buy Me a Coffee

If this project helps you, you can support its ongoing maintenance with a coffee. ☕

<p align="center">
  <img src="img/ddb6dbc44751cba456c97bbd98ed0a94.jpg" alt="Support the img2pptx project" width="33%">
</p>
