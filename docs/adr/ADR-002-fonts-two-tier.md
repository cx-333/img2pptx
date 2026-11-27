# ADR-002 字体两档制

- 状态：已接受
- 日期：2026-11-18
- 对应方案：§7 字体两档、§4 auto_fit、§12 配置

## 决策

1. **交付字体**：pptx 内写入微软雅黑 / SimSun / Arial 等用户环境常见字体；
2. **校验字体**：渲染校验环境只允许开源替身，映射表如下：

| 交付字体 | 替身 |
|---|---|
| 微软雅黑 / Microsoft YaHei / 黑体 | Noto Sans SC |
| SimSun / 宋体 | Noto Serif SC |
| Arial | Liberation Sans |
| Calibri | Carlito |

3. **本机校验优先**：若团队有 Windows 校验机（当前开发机已安装 Office 16 +
   LibreOffice），直接用交付字体渲染，免除替身度量偏差；映射表保留给 Linux CI。
4. **偏差缓冲三重**：
   - auto_fit 额外 5% 宽度余量（B1，`AUTOFIT_WIDTH_MARGIN=0.05`）；
   - 字号下限 10pt（`MIN_FONT_PT=10`），触底在构建报告中标记降级；
   - 构建报告列出"交付字体 → 校验替身"映射，交付文案必须注明
     "交付字体为 X，校验渲染使用替身字体 Y，实际显示以本机字体为准"。

## 理由

Noto 与微软雅黑并非严格 metric 兼容（字宽略异），仅靠 auto_fit 会导致换行差异与
溢出。Windows 校验机从根上消除该差异；跨平台 CI 则依赖 5% 余量 + 10pt 下限兜底。

## 影响

- 构建报告包含 `degraded` 列表（字体溢出触底等），交付时必须带出；
- Linux 校验环境不得安装微软商业字体（许可约束）。
