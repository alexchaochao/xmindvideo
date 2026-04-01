# MindMap Engine 使用说明

这个项目用于把思维导图数据渲染成 MP4 视频，底层使用 Manim。

## 快速开始：XMind 转 JSON

如果你先有 `.xmind` 文件，可以先转换为项目可用的 JSON：

```bash
python3 mindmap_engine.py xmind \
  --input your_map.xmind \
  --sheet-index 0 \
  --output-json /tmp/your_map.json
```

转换后可直接用于批量渲染：

```bash
python3 mindmap_engine.py batch --json /tmp/your_map.json --quality l
```

如果希望先生成短视频编排时间轴，再用于后续字幕、语音或卡片渲染，可以导出 timeline：

```bash
python3 mindmap_engine.py timeline \
  --json /tmp/your_map.json \
  --output-json /tmp/your_map.timeline.json \
  --result-json /tmp/your_map.timeline.result.json
```

如果希望先校验输入 JSON 是否满足渲染要求，可以使用 `validate-json`：

```bash
python3 mindmap_engine.py validate-json \
  --json /tmp/your_map.json \
  --output-json /tmp/your_map.validate.json \
  --result-json /tmp/your_map.validate.result.json
```

可选地传入 `--voice-manifest-json`，一起检查节点 ID 对齐和音频文件是否存在。

如果希望直接渲染新的短视频模板骨架，可以使用 short-video 子命令：

```bash
python3 mindmap_engine.py short-video \
  --json /tmp/your_map.json \
  --quality m \
  --output-name your_map_short
```

如果只是做 smoke render，想直接自动带语音，不必先单独跑 `voice`，可以加 `--auto-voice`：

```bash
python3 mindmap_engine.py short-video \
  --json /tmp/your_map.json \
  --quality l \
  --output-name your_map_smoke \
  --auto-voice
```

这会自动生成临时 voice manifest，并在渲染后把音频混入最终 MP4。

如果需要给工作流系统返回稳定的结构化结果，可以给 `batch` / `timeline` / `validate-json` / `voice` / `subtitle` / `short-video` 增加 `--result-json`。命令完成后会额外写出统一格式的结果对象，包含：

- `command`：执行的子命令
- `status`：`success` 或 `failed`
- `artifacts`：产物路径，例如 timeline、voice manifest、字幕、视频
- `warnings` / `errors`：工作流可直接消费的警告与错误列表
- 额外字段：按命令附带验证结果、节点数、字幕段数、是否 `auto_voice` 等上下文

例如：

```bash
python3 mindmap_engine.py short-video \
  --json /tmp/your_map.json \
  --quality l \
  --output-name your_map_smoke \
  --auto-voice \
  --result-json /tmp/your_map.short-video.result.json
```

推荐外部编排系统优先读取 `--result-json`，而不是解析控制台日志文本。

Web 端现在也沿用同一套结构化结果协议：每个渲染任务都会在对应的 `web_jobs/<job_id>/result.json` 写出结果对象，FastAPI 的 `/api/render/{job_id}` 会直接返回 `artifacts`、`warnings`、`errors` 和视频输出列表。短视频预设默认走 `short-video --auto-voice`，因此 Web 成片会优先产出带语音的 MP4。

Web 请求体现在也支持显式短视频字段，而不是只能通过环境变量间接控制：`auto_voice`、`voice_manifest_json`、`voice`、`rate`、`pitch`、`volume`、`output_name` 都可以直接传给 `/api/render/start`。其中 `auto_voice` 和 `voice_manifest_json` 只对 `short_video` 预设有效。

短视频渲染命令现在会先生成 timeline plan，再通过环境变量 `MINDMAP_TIMELINE_JSON` 显式传给短视频场景，避免场景内部重复推导时间线。

如果希望“转换后立即渲染”，可以一次完成：

```bash
python3 mindmap_engine.py xmind \
  --input your_map.xmind \
  --sheet-index 0 \
  --output-json /tmp/your_map.json \
  --render --quality l
```

说明：

- 优先解析 `.xmind` 压缩包中的 `content.json`
- 若没有 `content.json`，会自动回退解析 `content.xml`
- 会保留节点 `id`，并导出节点联系为 `relations`
- 现在也支持从标准化 JSON 导出短视频 timeline 计划，用于后续卡片、字幕、语音同步

## 1. 项目包含什么

- `mindmap_engine.py`：主脚本，既包含 Manim 场景，也包含批量渲染命令行入口。
- `timeline_planner.py`：短视频 timeline 规划器，输出节点级事件流。
- `presentation_schema.py`：短视频展示层 dataclass 定义。
- `short_video_renderer.py`：短视频模板渲染场景，包含总览区、卡片区、字幕区骨架。
- `mindmaps.sample.json`：批量渲染示例数据。
- `install_deps.sh`：安装系统依赖和 Python 依赖。
- `media/`：Manim 输出目录，渲染后的视频会出现在这里。

## Web 交互（上传 xmind -> 解析 JSON -> 设置参数 -> 生成视频）

项目内置了 FastAPI Web 服务，可在浏览器端完成完整流程。当前 Web 默认预设已经切到短视频链路；如果要回退旧版导图动画，可以把 `Render Preset` 切换为 `classic_mindmap`。

### 1) 安装 Web 依赖

```bash
pip install -r requirements-web.txt
```

### 2) 启动 Web 服务

```bash
uvicorn main:app --host 0.0.0.0 --port 8010 --reload
```

浏览器打开：`http://127.0.0.1:8010`

健康检查：`http://127.0.0.1:8010/healthz`

### 3) 页面操作流程

1. 上传 `.xmind` 文件，设置 `Sheet Index`，点击“解析为 JSON”
2. 在右侧 JSON 编辑器确认/编辑解析结果
3. 在“渲染参数”区设置关键参数（质量、布局、间距、颜色、速度、目标时长等）
4. 点击“开始生成视频”提交渲染
5. 页面会自动轮询任务状态并展示日志与视频链接

### 4) Web 端可配置关键参数

- 基础渲染：`quality`、`growth_style`、`split_level`
- 场景入口：`scene_name`、`manim_file`
- 常用环境参数（页面直接填写）：
  - `MINDMAP_BACKGROUND_COLOR`
  - `MINDMAP_TEXT_COLOR_SCHEME`
  - `MINDMAP_TEXT_COLOR`
  - `MINDMAP_LAYOUT_MODE`
  - `MINDMAP_CONNECTOR_STYLE`
  - `MINDMAP_NODE_SCALE`
  - `MINDMAP_MIN_FIT_SCALE`
  - `MINDMAP_HORIZONTAL_GAP`
  - `MINDMAP_VERTICAL_GAP`
  - `MINDMAP_FONT_SIZE`
  - `MINDMAP_SPEED_FACTOR`
  - `MINDMAP_TARGET_DURATION`
  - `MINDMAP_FINAL_WAIT`
  - `MINDMAP_FRAME_PADDING`
  - `MINDMAP_WRAP_CHARS`
- 额外参数：可在“更多环境变量(JSON)”中以 JSON 形式传入（键必须以 `MINDMAP_` 开头）

### 5) Web 渲染队列（单工 + 上限 + 拒绝）

Web 服务默认启用单工渲染：同一时刻仅执行 1 个渲染任务，其余请求进入等待队列。

- 队列上限由环境变量 `MINDMAP_RENDER_MAX_QUEUE` 控制（默认 `8`）
- 当有运行中任务且队列已满时，`POST /api/render/start` 会返回 `429`
- 返回体会包含当前 `queue_limit`，状态查询接口会返回 `queue_position`

示例（限制最多排队 8 个任务）：

```bash
export MINDMAP_RENDER_MAX_QUEUE=8
uvicorn main:app --host 0.0.0.0 --port 8010
```

## 2. 先安装依赖

推荐在 Linux 下先执行：

```bash
bash install_deps.sh
```

这个脚本会检查并安装：

- 系统依赖：`ffmpeg`、`texlive-latex-extra`、`sox`、`pkg-config`、`libcairo2-dev`、`libpango1.0-dev`、`python3-dev`、`build-essential`
- Python 依赖：`manim`

如果你已经有自己的 Python 环境，也可以手动安装：

```bash
pip install manim
```

## 3. 最简单的单个视频生成方式

`mindmap_engine.py` 里内置了一个默认的 `DATA`，可以直接渲染：

```bash
manim -pqh mindmap_engine.py MindMapEngineScene --format=mp4
```

说明：

- `-p`：渲染完成后尝试预览
- `-q h`：高质量输出
- `MindMapEngineScene`：要渲染的场景类名
- `--format=mp4`：输出 MP4

如果你只是想快速测试，建议先用低质量：

```bash
manim -pql mindmap_engine.py MindMapEngineScene --format=mp4
```

## 4. 如何替换成你自己的思维导图

有两种方式。

### 方式 A：直接改脚本里的默认数据

编辑 `mindmap_engine.py` 中 `MindMapEngineScene.DATA`：

```python
DATA = {
    "topic": "Root",
    "children": [
        {
            "topic": "Branch A",
            "children": [
                {"topic": "A-1"},
                {"topic": "A-2"}
            ]
        },
        {"topic": "Branch B"}
    ]
}
```

数据格式要求：

- 根节点和子节点都是对象
- 每个节点至少包含 `topic`
- 子节点通过 `children` 数组表示

最小格式如下：

```json
{
  "topic": "中心主题",
  "children": [
    {"topic": "分支 1"},
    {"topic": "分支 2"}
  ]
}
```

如果需要短视频链路（timeline / voice / subtitle / short-video），每个节点还可以附加 `present` 字段，详见 **[第 4b 节：短视频节点字段规格](#4b-短视频节点字段规格)**。

### 方式 B：通过环境变量动态传入

适合不修改源代码、从外部程序传数据：

```bash
export MINDMAP_DATA_JSON='{"topic":"AI","children":[{"topic":"ML"},{"topic":"NLP"}]}'
export MINDMAP_GROWTH_STYLE='cascade'
manim -pql mindmap_engine.py MindMapEngineScene --format=mp4
```

脚本会优先读取：

- `MINDMAP_DATA_JSON`
- `MINDMAP_GROWTH_STYLE`

如果环境变量无效或为空，则回退到脚本内默认值。

## 5. 批量生成多个视频

项目已经提供了命令行入口：

```bash
python3 mindmap_engine.py batch --json mindmaps.sample.json --quality l
```

这个命令已经在当前项目中实际验证通过，会从 `mindmaps.sample.json` 中加载多个任务并逐个输出 MP4。

### 批量命令参数

```bash
python3 mindmap_engine.py batch \
  --json your_mindmaps.json \
  --quality h \
  --growth-style line_then_node \
  --split-level 1 \
  --scene-name MindMapEngineScene \
  --manim-file mindmap_engine.py
```

参数说明：

- `--json`：输入 JSON 文件路径，必填
- `--quality`：Manim 清晰度，支持 `l/m/h/p/k`
- `--growth-style`：默认动画风格，可被每条任务单独覆盖
- `--split-level`：拆分输出层级。`0` 为不拆分（默认）；`1` 为“总览 + 每个一级分支单独视频”
- `--scene-name`：场景类名，默认是 `MindMapEngineScene`
- `--manim-file`：Manim 脚本路径，默认是 `mindmap_engine.py`
- `--config-env-json`：外部环境变量 JSON 文件（批量设置渲染参数）
- `--set KEY=VALUE`：命令行直接覆盖单个参数（可重复）

示例（外部参数文件 + 命令行覆盖）：

```bash
python3 mindmap_engine.py batch \
  --json mindmaps.ai_methodology.json \
  --quality l \
  --config-env-json render.env.json \
  --set MINDMAP_VERTICAL_GAP=2.2 \
  --set MINDMAP_BACKGROUND_COLOR=#111827
```

`render.env.json` 示例：

```json
{
  "MINDMAP_LAYOUT_MODE": "hierarchical",
  "MINDMAP_HORIZONTAL_GAP": "1.9",
  "MINDMAP_VERTICAL_GAP": "2.0",
  "MINDMAP_CONNECTOR_STYLE": "orthogonal"
}
```

### 批量 JSON 支持的 3 种格式

#### 格式 1：单个思维导图对象

```json
{
  "topic": "AI",
  "children": [
    {"topic": "ML"},
    {"topic": "DL"}
  ]
}
```

#### 格式 2：对象数组

```json
[
  {
    "name": "AI_Overview",
    "growth_style": "line_then_node",
    "data": {
      "topic": "AI",
      "children": [
        {"topic": "ML"},
        {"topic": "NLP"}
      ]
    }
  },
  {
    "name": "Project_Plan",
    "growth_style": "cascade",
    "data": {
      "topic": "Project",
      "children": [
        {"topic": "Design"},
        {"topic": "Develop"}
      ]
    }
  }
]
```

#### 格式 3：带 `mindmaps` 字段的对象

```json
{
  "mindmaps": [
    {
      "name": "AI_Overview",
      "growth_style": "line_then_node",
      "data": {
        "topic": "AI",
        "children": [
          {"topic": "ML"},
          {"topic": "NLP"}
        ]
      }
    }
  ]
}
```

项目自带的 `mindmaps.sample.json` 就是第 3 种格式。

## 6. 动画风格

支持 3 种节点生长风格：

- `line_then_node`：先画线，再出现节点
- `grow_from_parent`：从父节点方向长出子节点
- `cascade`：线和节点按延迟节奏级联出现

可以在两处设置：

- 单次渲染时通过环境变量 `MINDMAP_GROWTH_STYLE`
- 批量渲染时通过 `--growth-style` 或每个条目的 `growth_style`

### 控制时长与生长速度

现在支持直接控制动画节奏：

```bash
export MINDMAP_SPEED_FACTOR=1.4
export MINDMAP_FINAL_WAIT=0.3
python3 mindmap_engine.py batch --json mindmaps.ai_methodology.json --quality l
```

或指定目标总时长（秒）：

```bash
export MINDMAP_TARGET_DURATION=12
python3 mindmap_engine.py batch --json mindmaps.ai_methodology.json --quality l
```

说明：

- `MINDMAP_SPEED_FACTOR`：速度系数，`>1` 更快，`<1` 更慢（默认 `1.0`）
- `MINDMAP_TARGET_DURATION`：目标总时长（秒）。设置后会自动计算速度并覆盖 `MINDMAP_SPEED_FACTOR`
- `MINDMAP_FINAL_WAIT`：结尾停留时长（秒，默认 `0.8`）

## 7. 输出文件在哪里

Manim 会把生成结果放到 `media/videos/` 下面。

例如当前项目里已经实际生成过：

- `media/videos/mindmap_engine/480p15/01_AI_Overview.mp4`
- `media/videos/mindmap_engine/480p15/02_Project_Plan.mp4`

不同质量会落到不同目录，常见形式类似：

- `media/videos/mindmap_engine/480p15/`
- `media/videos/mindmap_engine/720p30/`
- `media/videos/mindmap_engine/1080p60/`

中间过程片段会出现在 `partial_movie_files/` 中，这些通常不是最终成品。

## 8. 中文字体说明

脚本会自动尝试选择中文字体，优先顺序包括：

- `Source Han Sans CN`
- `Noto Sans CJK SC`
- `WenQuanYi Zen Hei`
- `Microsoft YaHei`
- `SimHei`
- `PingFang SC`

如果系统里没有这些字体，Manim 仍然会尝试使用默认字体，但中文显示可能不理想。

## 9. 推荐使用流程

如果你只是想快速上手，按这个顺序即可：

```bash
bash install_deps.sh
python3 mindmap_engine.py batch --json mindmaps.sample.json --quality l
```

如果你要生成自己的内容：

1. 参考 `mindmaps.sample.json` 新建自己的 JSON。
2. 先用 `--quality l` 低质量预览布局和文案。
3. 确认无误后再改成 `--quality h` 或更高质量正式导出。

## 10. 控制节点重叠（重点）

如果你的主题文本较长、节点较多，建议通过环境变量先调布局再渲染：

```bash
export MINDMAP_LEVEL_GAP=2.6
export MINDMAP_MIN_DISTANCE_FACTOR=1.22
export MINDMAP_RELAX_STEPS=28
python3 mindmap_engine.py batch --json mindmaps.ai_methodology.json --quality l
```

参数说明：

- `MINDMAP_LEVEL_GAP`：层级间距，越大越不容易重叠（常用范围 `2.2~3.2`）。
- `MINDMAP_MIN_DISTANCE_FACTOR`：节点最小安全间距系数，越大越分散（常用范围 `1.1~1.35`）。
- `MINDMAP_RELAX_STEPS`：碰撞松弛迭代次数，越大越充分但渲染前计算更久（常用范围 `15~40`）。

实战建议：

- 先提高 `MINDMAP_LEVEL_GAP`，再微调 `MINDMAP_MIN_DISTANCE_FACTOR`。
- 如果仍有轻微交叠，增加 `MINDMAP_RELAX_STEPS`。
- 文本特别长时，建议拆分为 2~3 层更短节点，视觉质量会明显提升。

## 11. 节点层级样式（默认）

当前默认布局已经改为树形层次布局，并按节点等级自动套用样式：

- 一级节点：`rounded_rect`，粗边框，字号 `28`
- 二级节点：`rounded_rect`，中等粗细边框，字号 `26`
- 三级及以上节点：仅保留底部下横线，字号 `24`

边框高度会随文字高度自动适配，不需要手工调框高。

如果要改层间距和纵向间距：

```bash
export MINDMAP_LAYOUT_MODE=hierarchical
export MINDMAP_HORIZONTAL_GAP=1.8
export MINDMAP_VERTICAL_GAP=2.0
export MINDMAP_FRAME_PADDING=0.4
export MINDMAP_CONNECTOR_STYLE=orthogonal
python3 mindmap_engine.py batch --json mindmaps.ai_methodology.json --quality l
```

说明：

- `MINDMAP_HORIZONTAL_GAP`：父子节点横向间距
- `MINDMAP_VERTICAL_GAP`：同级子节点纵向等间隔，默认 `2`
- `MINDMAP_FRAME_PADDING`：画布四周预留边距，越小最终成片里的整体图会越大，常用范围 `0.2~0.8`
- `MINDMAP_MIN_FIT_SCALE`：限制整体自动缩放的最小比例（`0~1`，默认 `0` 表示不限制）。例如设为 `0.75` 可避免导图被压得太小，但极端情况下边缘可能超出画面
- `MINDMAP_NODE_SCALE`：全局节点放大系数（默认 `1.0`，常用 `1.05~1.3`）
- `MINDMAP_CONNECTOR_STYLE`：连线风格，`orthogonal`（折线，默认）或 `straight`（直线）
- `hierarchical` 模式下会自动做“左锚定”排布（不再强制居中），更充分利用右侧空间，减少不必要整体缩放

如果你觉得“整体缩放太狠、单个节点太小”，可以这样调：

```bash
export MINDMAP_FRAME_PADDING=0.2
export MINDMAP_MIN_FIT_SCALE=0.78
export MINDMAP_NODE_SCALE=1.15
python3 mindmap_engine.py batch --json mindmaps.ai_methodology.json --quality l
```

### 背景配置

支持配置纯色背景，或加载背景图片（可叠加透明度）：

```bash
export MINDMAP_BACKGROUND_COLOR="#0B1220"
export MINDMAP_BACKGROUND_IMAGE="/abs/path/to/background.png"
export MINDMAP_BACKGROUND_IMAGE_OPACITY=0.9
python3 mindmap_engine.py batch --json mindmaps.ai_methodology.json --quality l
```

说明：

- `MINDMAP_BACKGROUND_COLOR`：背景颜色（十六进制）
- `MINDMAP_BACKGROUND_IMAGE`：背景图片路径（绝对或相对当前工作目录）
- `MINDMAP_BACKGROUND_IMAGE_OPACITY`：图片透明度，范围 `0~1`

黄色背景 + 文字配色方案示例（按层级分配文字色：一级、二级、三级及以上）：

```bash
export MINDMAP_BACKGROUND_COLOR="#FDE68A"
export MINDMAP_TEXT_COLOR_SCHEME="#1F2937,#111827,#334155"
python3 mindmap_engine.py batch --json mindmaps.ai_methodology.json --quality l
```

## 12. 自定义颜色和换行

现在支持两种方式：

- 全局环境变量：适合整批视频统一风格
- 单个节点 `style`：适合局部特殊节点单独定制

### 方式 A：全局环境变量

```bash
export MINDMAP_NODE_SHAPE=rounded_rect
export MINDMAP_TEXT_COLOR="#F8FAFC"
export MINDMAP_FONT_SIZE=26
export MINDMAP_WRAP_CHARS=20
python3 mindmap_engine.py batch --json mindmaps.ai_methodology.json --quality l
```

支持的节点形状：

- `circle`
- `rectangle`
- `rounded_rect`
- `pill`
- `no_border`（无边框）

说明：在默认 `hierarchical` 布局下，节点形状和字号会优先按层级规则决定。环境变量和 JSON 里的 `shape/font_size` 更适合在 `radial` 或 `directional` 布局下使用。

参数说明：

- `MINDMAP_NODE_SHAPE`：默认节点形状
- `MINDMAP_TEXT_COLOR`：统一覆盖所有层级的文字颜色（例如 `#111827`）
- `MINDMAP_TEXT_COLOR_SCHEME`：分层文字配色，格式如 `"#1F2937,#111827,#334155"`（分别对应一级、二级、三级及以上）
- `MINDMAP_FONT_SIZE`：默认字号
- `MINDMAP_NODE_SCALE`：全局节点放大系数（`1` 为默认大小）
- `MINDMAP_WRAP_CHARS`：自动换行阈值（已统一上限为 `20`）

### 方式 B：在 JSON 中给单个节点加 `style`

```json
{
  "topic": "AI学习方法论",
  "style": {
    "shape": "pill",
    "text_color": "#FFF7ED",
    "font_size": 30,
    "wrap_chars": 8,
    "fill_color": "#9A3412",
    "stroke_color": "#FDBA74"
  },
  "children": [
    {
      "topic": "逐步深入了解目前AI的应用和边界",
      "style": {
        "shape": "rounded_rect",
        "text_color": "#E0F2FE",
        "font_size": 24,
        "wrap_chars": 7
      }
    }
  ]
}
```

`style` 支持这些字段：

- `shape`
- `text_color`
- `font_size`
- `wrap_chars`
- `fill_color`
- `stroke_color`
- `growth_direction`
- `sector_width`

如果你有很多中文长句，建议：

- 用 `rounded_rect` 或 `pill`，比圆形更适合多行文本
- 保留文本里的手工换行符（`\n`）
- `wrap_chars` 推荐设为 `20`（代码层上限也是 `20`）
- `font_size` 控制在 `22~28`

## 13. 同方向生长（Directional）

如果你想让某个分支“朝同一个方向扩展”（类似流程图/右向树），可以开启定向布局：

```bash
export MINDMAP_LAYOUT_MODE=directional
export MINDMAP_DIRECTIONAL_SECTOR_DEG=40
export MINDMAP_GLOBAL_RELAX_STEPS=24
export MINDMAP_GLOBAL_RELAX_STRENGTH=0.36
python3 mindmap_engine.py batch --json mindmaps.ai_methodology.json --quality l
```

然后在节点 `style` 中给出方向（支持英文方向、中文方向、角度）：

```json
{
  "topic": "AI学习方法论",
  "children": [
    {
      "topic": "尝试优秀的AI模型工具",
      "style": {
        "growth_direction": "右上",
        "sector_width": 30
      }
    },
    {
      "topic": "逐步深入了解目前AI的应用和边界",
      "style": {
        "growth_direction": "right",
        "sector_width": 28
      }
    },
    {
      "topic": "你想/可以做什么",
      "style": {
        "growth_direction": -35,
        "sector_width": 35
      }
    }
  ]
}
```

说明：

- `growth_direction`：分支主方向（度数或方向词）
- `sector_width`：该分支子节点扩散角度（度），越小越“同向”
- 子树默认继承父方向，如果子节点未设置 `growth_direction`，会继续沿父方向生长
- `MINDMAP_GLOBAL_RELAX_STEPS`：全局防碰撞迭代次数（跨分支）
- `MINDMAP_GLOBAL_RELAX_STRENGTH`：全局防碰撞推开力度（跨分支）

## 14. 当前已验证的命令

下面这个命令已经在当前工作区实际执行成功：

```bash
python3 mindmap_engine.py batch --json mindmaps.sample.json --quality l
```

成功生成的文件为：

- `media/videos/mindmap_engine/480p15/01_AI_Overview.mp4`
- `media/videos/mindmap_engine/480p15/02_Project_Plan.mp4`

## 15. 读取 XMind 并生成 JSON/视频

新增了 `xmind` 子命令：

```bash
python3 mindmap_engine.py xmind \
  --input your_map.xmind \
  --sheet-index 0 \
  --output-json /tmp/your_map.json
```

如果希望转换后直接渲染：

```bash
python3 mindmap_engine.py xmind \
  --input your_map.xmind \
  --sheet-index 0 \
  --output-json /tmp/your_map.json \
  --render --quality l \
  --config-env-json render.env.json
```

说明：

- 优先解析 `.xmind` 压缩包中的 `content.json`
- 如果没有 `content.json`，会尝试 `content.xml`
- 会保留 XMind 的节点 `id`，并导出节点联系为 `relations`

## 16. 概要节点（支持继续生长子节点）

现在支持在 JSON 中定义 `summaries`。概要本身是节点，可继续挂 `children`：

```json
{
  "topic": "中心主题",
  "children": [
    {"topic": "节点A"},
    {"topic": "节点B"},
    {"topic": "节点C"}
  ],
  "summaries": [
    {
      "topic": "A/B 小结",
      "node_type": "summary",
      "summary_range": [0, 1],
      "children": [
        {"topic": "小结后续动作1"},
        {"topic": "小结后续动作2"}
      ]
    }
  ]
}
```

字段说明：

- `node_type: summary`：标记概要节点
- `summary_range: [start, end]`：该概要覆盖的同级普通子节点索引范围（从 `0` 开始）
- `children`：概要节点继续生长的子节点

如果概要框与被概括节点组之间距离不合适，可以调整：

- `MINDMAP_SUMMARY_HORIZONTAL_GAP`：概要节点到被概括节点组右侧的横向间距，默认 `1.0`

## 17. 节点联系（relations）

现在支持节点“联系”线，避免把联系误识别成概要：

```json
{
  "topic": "中心主题",
  "children": [
    {"id": "n1", "topic": "节点A"},
    {"id": "n2", "topic": "节点B"}
  ],
  "relations": [
    {"source": "n1", "target": "n2", "label": "依赖"}
  ]
}
```

说明：

- `relations` / `relationships` 都支持
- `source` 与 `target` 指向节点 `id`
- XMind 转 JSON 时会自动导出关系线

## 4b. 短视频节点字段规格

以下字段适用于 `timeline` / `voice` / `subtitle` / `short-video` 链路。导图渲染（`batch` / `xmind`）不使用这些字段。

### 文件外层结构（3 种写法均可）

**写法 1：直接一棵树（推荐）**

```json
{ "topic": "根标题", "children": [...] }
```

**写法 2：对象包裹**

```json
{ "任意key": { "topic": "根标题", "children": [...] } }
```

**写法 3：数组（取第一条）**

```json
[ { "topic": "根标题", "children": [...] } ]
```

### 节点完整字段

```json
{
  "id": "唯一ID（可选；不填时系统按路径自动生成稳定key）",
  "node_id": "同 id，两者取其一",
  "topic": "节点标题（必填，其他字段可回退到它）",
  "node_type": "point",

  "present": {
    "title":         "卡片大标题（默认取 topic）",
    "subtitle":      "副标题（一行说明）",
    "subtitle_text": "字幕显示文案（不填则回退到 narration）",
    "narration":     "TTS 语音读出文案（不填则回退到 subtitle → title）",
    "bullets":       ["要点1", "要点2"],
    "keywords":      ["关键词A", "关键词B"],
    "card_template": "image_bullets",
    "min_duration":  2.5,
    "pause_after":   0.3,
    "image": {
      "src":   "图片路径或 URL",
      "fit":   "cover",
      "focal": "center"
    },
    "emphasis_ranges": [
      { "start": 0, "end": 5 }
    ]
  },

  "children":  [ ...子节点... ],
  "summaries": [ ...摘要节点... ],

  "relations": [
    { "source": "nodeID_A", "target": "nodeID_B", "label": "关联说明" }
  ]
}
```

### node_type 取值

| 值 | 说明 |
|---|---|
| `point`（默认） | 普通知识点 |
| `chapter` | 章节/大标题 |
| `example` | 示例 |
| `summary` | 摘要/小结 |
| `question` | 问题/思考 |
| `transition` | 过渡 |

### node_type 与 card_template 自动映射

不填 `card_template` 时按 `node_type` 推断：

| node_type | 默认模板 |
|---|---|
| `chapter` / `transition` | `title_only` |
| `example` | `example` |
| `summary` | `summary` |
| `question` | `quote` |
| `point` | `image_bullets` |

### card_template 取值

| 值 | 适用场景 |
|---|---|
| `title_only` | 章节封面、过渡页 |
| `image_bullets` | 带图片 + 要点（默认） |
| `quote` | 引用/问题 |
| `compare` | 对比两侧内容 |
| `example` | 示例说明 |
| `summary` | 小结/总结 |

### image 字段

| 字段 | 取值 | 说明 |
|---|---|---|
| `src` | 路径 / URL | 图片来源 |
| `fit` | `cover` / `contain` | `cover` 裁剪填满，`contain` 等比留白 |
| `focal` | `center` / `top` / `bottom` / `left` / `right` | 裁剪焦点 |

### 文案回退链路

| 用途 | 优先级 |
|---|---|
| 卡片标题 | `present.title` → `topic` |
| 字幕文案 | `present.subtitle_text` → `narration` → `subtitle` → `title` |
| TTS 语音 | `present.narration` → `subtitle` → `title` |
| 卡片模板 | `present.card_template` → 由 `node_type` 自动推断 |

### 最小可渲染示例

```json
{
  "topic": "AI学习方法论",
  "children": [
    {
      "topic": "第一步：选一个好工具",
      "node_type": "chapter",
      "present": {
        "narration": "先选一个靠谱的AI工具，跑通一个真实场景。",
        "bullets": ["OpenAI", "Claude", "DeepSeek"]
      },
      "children": [
        {
          "topic": "动手跑一个任务",
          "present": {
            "narration": "用你自己的问题去测试，比看教程快十倍。",
            "keywords": ["实操", "场景驱动"]
          }
        }
      ]
    }
  ]
}
```

### 短视频完整生产命令

```bash
# 1. 生成语音音频 + manifest
python mindmap_engine.py voice \
  --json your_map.json \
  --output-json media/texts/voice_manifest.json \
  --audio-dir media/audio/your_map

# 2. 导出字幕（SRT + JSON）
python mindmap_engine.py subtitle \
  --json your_map.json \
  --voice-manifest-json media/texts/voice_manifest.json \
  --output-srt media/texts/your_map.srt \
  --output-json media/texts/your_map.subtitles.json

# 3. 渲染短视频（时长与真实语音对齐）
python mindmap_engine.py short-video \
  --json your_map.json \
  --voice-manifest-json media/texts/voice_manifest.json \
  --quality m \
  --output-name your_map_final
```

## 18. 中文乱码统一处理

渲染前会自动做以下处理：

- JSON 读取按 `utf-8` → `utf-8-sig` → `gb18030` → `gbk` 回退
- 对常见中文乱码（如 `?§?°`、`瀛︿範`）自动尝试修复
- 输出文件名会先做中文修复再生成

## 19. Web 界面（MVP）

项目新增了一个最小可用的 Web 入口：

- 后端：`web_app.py`（FastAPI）
- 前端页面：`web/index.html`

### 安装 Web 依赖

```bash
pip install fastapi uvicorn python-multipart
```

### 启动 Web 服务

在项目根目录执行：

```bash
uvicorn main:app --host 0.0.0.0 --port 8010 --reload
```

浏览器访问：

```text
http://127.0.0.1:8010
```

健康检查：

```text
http://127.0.0.1:8010/healthz
```

### 页面支持的完整流程

1. 上传 `.xmind` 文件并点击“解析为 JSON”
2. 页面展示解析后的 JSON，可直接修改
3. 在前端填写渲染参数（背景色、文字方案、节点缩放等）
4. 点击“开始生成视频”提交任务
5. 页面轮询任务状态并显示日志
6. 成功后可直接预览/下载生成的 MP4

### API（MVP）

- `POST /api/xmind/parse`：上传 xmind，返回解析后的 JSON
- `POST /api/render/start`：提交渲染任务
- `GET /api/render/{job_id}`：查询任务状态与日志
- `GET /api/render/{job_id}/video?index=0`：获取生成视频

参数透传说明：

- 前端参数会映射到 `MINDMAP_*` 环境变量并通过 `--set KEY=VALUE` 传给批量渲染命令
- 出于安全考虑，仅允许 `MINDMAP_` 前缀参数

## 20. 以 systemd 服务运行

项目已提供 systemd 模板与安装脚本：

- 模板：`deploy/systemd/movemoive-web.service`
- 脚本：`scripts/install_systemd_service.sh`

### 一键安装（推荐）

在项目根目录执行：

```bash
./scripts/install_systemd_service.sh
```

可选参数：

```bash
./scripts/install_systemd_service.sh <service_name> <port>
```

示例：

```bash
./scripts/install_systemd_service.sh movemoive-web 8010
```

### 常用 systemctl 命令

```bash
sudo systemctl status movemoive-web --no-pager
sudo systemctl restart movemoive-web
sudo systemctl stop movemoive-web
sudo systemctl start movemoive-web
sudo systemctl disable movemoive-web
```

查看日志：

```bash
sudo journalctl -u movemoive-web -f
```

## 21. Nginx 反向代理（公网访问）

项目已提供 Nginx 配置模板与安装脚本：

- 模板：`deploy/nginx/service-proxy.conf`
- 脚本：`scripts/install_nginx_proxy.sh`

### 一键安装 Nginx 反代

在项目根目录执行：

```bash
./scripts/install_nginx_proxy.sh
```

可选参数：

```bash
./scripts/install_nginx_proxy.sh <site_name> <movemoive_port> <mediahandle_port> <movemoive_prefix>
```

示例（保留旧服务根路径到 8000，新服务走 `/xmindvideo/` 到 8010）：

```bash
./scripts/install_nginx_proxy.sh movemoive 8010 8000 /xmindvideo
```

安装后路由规则：

- `http://<公网IP>/` -> `127.0.0.1:8000`（mediahandle，旧路径不变）
- `http://<公网IP>/xmindvideo/` -> `127.0.0.1:8010`（当前服务新路径）

脚本会自动备份冲突配置：`/etc/nginx/conf.d/mediahandle.conf -> .bak`（若存在）。

### 验证

```bash
sudo nginx -t
sudo systemctl status nginx --no-pager
curl http://127.0.0.1
```

### 对外访问前检查

- 云平台安全组放行 `80/TCP`
- 系统防火墙放行 `80/TCP`
- 服务状态正常：`sudo systemctl status movemoive-web --no-pager`

完成后可通过公网地址访问：

```text
http://<公网IP>
http://<公网IP>/xmindvideo/
```