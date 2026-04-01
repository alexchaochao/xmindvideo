# Short Video Knowledge Template Architecture

## 1. Target

This project should evolve from a mindmap renderer into a short-video knowledge engine with four synchronized layers:

1. structure layer: a compact mindmap overview used as navigation
2. content layer: the current node shown as a content card
3. narration layer: subtitles and voice-over aligned to the current node timeline
4. media layer: node-attached images or short media assets shown in the content area

The primary target scenario is 9:16 short-form knowledge video, not long-form course playback.

The recommended default playback model is not full-screen branch zoom in and zoom out for every branch. The default model should be:

1. show a simplified overview as a persistent navigation anchor
2. highlight the current branch or node inside the overview
3. show the active node in a dedicated content card area
4. synchronize subtitle, voice, image, keywords, and node highlight through one timeline


## 2. Visual Template

### 2.1 Frame Structure

Recommended vertical layout for 1080x1920:

1. top bar, around 10% to 12% height
2. overview navigation zone, around 22% to 28% height
3. main content card zone, around 45% to 52% height
4. subtitle zone, around 12% to 16% height

Suggested block roles:

1. top bar
   - video title or series title
   - current chapter label
   - optional progress indicator such as 2/5
2. overview navigation zone
   - root and level-1 branches always visible
   - current branch highlighted
   - completed branches dimmed but still readable
   - unopened branches low contrast
3. content card zone
   - node title
   - one cover image or illustration
   - one to three bullet points
   - optional example, definition, or takeaway block
4. subtitle zone
   - fixed position
   - short sentence segments
   - optional keyword emphasis matching content card highlights

### 2.2 Motion Rules

Default motion should be stable and economical:

1. overview zone does not do aggressive full-screen zoom transitions
2. current branch highlight uses opacity, scale, stroke, or glow changes
3. content card enters with short upward fade or gentle slide
4. image enters before or together with the main narration sentence
5. bullet points appear sequentially based on narration beats
6. between sibling nodes, prefer card swap and branch highlight switch over full canvas re-stage

### 2.3 When to Use Full Zoom

Full-screen branch zoom should remain an optional template, not the default template.

Recommended use cases:

1. chapter opening
2. single-branch dense diagrams
3. premium long-form lessons

Not recommended as default for short video because it introduces repetitive camera motion and makes subtitle and voice synchronization harder.


## 3. Node Data Schema

The current node structure is enough for shape rendering, but not enough for short-video production. Each node should support both structural fields and presentation fields.

Recommended normalized node schema:

```json
{
  "id": "node-001",
  "topic": "什么是提示词工程",
  "node_type": "point",
  "children": [],
  "summaries": [],
  "style": {
    "text_color": "#0f172a"
  },
  "present": {
    "title": "什么是提示词工程",
    "subtitle": "先用一句话给定义",
    "bullets": [
      "它是组织输入来提升模型输出质量的方法",
      "核心在于目标清晰和约束明确"
    ],
    "keywords": ["输入组织", "输出质量", "约束"],
    "narration": "提示词工程，本质上是通过更清晰地组织输入，来让模型给出更可靠的输出。",
    "subtitle_text": "提示词工程，本质上是更清晰地组织输入。",
    "image": {
      "src": "media/images/mindmap_engine/prompt-engineering-cover.png",
      "fit": "cover",
      "focal": "center"
    },
    "card_template": "image_bullets",
    "min_duration": 2.4,
    "pause_after": 0.2,
    "emphasis_ranges": [
      {"text": "组织输入"},
      {"text": "可靠输出"}
    ]
  }
}
```

### 3.1 Required Fields For Future Pipeline

Recommended new fields under `present`:

1. `title`
   - card title, may differ from raw topic
2. `bullets`
   - concise display bullets for card presentation
3. `narration`
   - full spoken script for TTS or voice-over
4. `subtitle_text`
   - shorter subtitle text if narration is longer than on-screen reading comfort
5. `keywords`
   - highlighted words for subtitle and card emphasis
6. `image`
   - single primary image per node by default
7. `card_template`
   - display mode such as `title_only`, `image_bullets`, `quote`, `compare`, `example`
8. `min_duration`
   - lower bound before TTS duration is known
9. `pause_after`
   - local pause after node narration

### 3.2 Node Type Recommendation

Suggested semantic node types:

1. `chapter`
2. `point`
3. `example`
4. `summary`
5. `transition`
6. `question`

These types should drive both visual template selection and narration style.


## 4. Timeline Event Model

This is the most important upgrade. The renderer should not decide timing while playing. It should first build a timeline plan, then execute it.

Recommended event schema:

```json
{
  "id": "evt-001",
  "kind": "node_card_enter",
  "branch_id": "branch-02",
  "node_id": "node-001",
  "start": 3.20,
  "duration": 0.32,
  "payload": {
    "card_template": "image_bullets"
  }
}
```

Recommended core event kinds:

1. `overview_intro`
2. `branch_focus_on`
3. `branch_focus_off`
4. `node_highlight_on`
5. `node_highlight_off`
6. `node_card_enter`
7. `node_card_exit`
8. `image_enter`
9. `image_exit`
10. `bullet_enter`
11. `keyword_emphasis`
12. `subtitle_segment`
13. `voice_segment`
14. `relation_reveal`
15. `chapter_summary`
16. `outro_overview`

### 4.1 Timeline Ownership

Each node should generate a local event bundle, then the branch planner combines them into a branch sequence, and finally the scene renderer consumes the final event list.

Suggested planner layers:

1. content normalization layer
2. branch segmentation layer
3. node presentation planner
4. voice alignment layer
5. scene execution layer

### 4.2 Timing Source Priority

Duration should be resolved in this order:

1. real voice duration if audio exists
2. explicit `min_duration` or `target_duration` on node
3. template default duration

Recommended formula:

$$
node\_duration = \max(tts\_duration + pause\_after, min\_duration, template\_default)
$$

This is the basis for robust subtitle and voice synchronization.


## 5. Recommended Rendering Architecture

Current implementation mixes parsing, styling, layout, playback state, and batch execution in one scene file. For the target product, recommended structure is:

1. `mindmap_engine.py`
   - keep XMind parsing and raw tree normalization for compatibility
2. `presentation_schema.py`
   - data classes for `PresentationNode`, `ImageSpec`, `NarrationSpec`
3. `timeline_planner.py`
   - convert normalized node tree into ordered timeline events
4. `short_video_renderer.py`
   - render overview zone, content card zone, subtitle zone from timeline events
5. `voice_pipeline.py`
   - optional TTS generation and duration probing
6. `subtitle_export.py`
   - export SRT or internal subtitle segments

### 5.1 Rendering Zones

The renderer should conceptually separate the screen into zones:

1. overview zone renderer
2. card zone renderer
3. subtitle zone renderer
4. decoration or accent renderer

This is more maintainable than treating the entire screen as one mindmap canvas.


## 6. Assessment Of Current Code Against Target

### 6.1 What Already Matches The Goal

Current code already provides:

1. XMind to normalized tree conversion
2. node style merging
3. hierarchical layout support
4. branch-first playback
5. dual-layer focus prototype
6. relation line rendering

This means the current project is a valid base for the target product.

### 6.2 What Does Not Match The Goal Well

Current issues relative to the short-video target:

1. the dual-layer focus system is camera-centric, not content-centric
2. the screen is treated as a single graph canvas, not as a multi-zone composition
3. there is no independent timeline abstraction
4. subtitles and narration cannot be synchronized deterministically yet
5. image-bearing nodes have no dedicated presentation container
6. playback state depends on mutable scene state, which is fragile for later media sync

### 6.3 Current Dual-Layer Mode Should Be Repositioned

`dual_layer_center` should not remain the default future architecture. It should be treated as:

1. a legacy branch-focus template
2. an optional premium lesson template
3. not the primary short-video template


## 7. Mature Playback Strategy For Short Video

Recommended default content flow:

1. opening overview
2. branch anchor highlight
3. current node card presentation
4. image and bullet reveal synchronized with narration
5. switch to next node inside the same branch without full-screen camera reset
6. brief branch summary
7. branch switch via overview highlight
8. final full-map summary

This strategy is more mature than repeated branch zoom in and zoom out because it minimizes camera fatigue and makes voice synchronization easier.


## 8. Concrete Rollout Plan For This Repository

### Phase 1: Stabilize Data and Presentation Model

Goal:
prepare the project for card-based short-video rendering without breaking current batch rendering.

Tasks:

1. extend normalized node schema with `present`
2. support image metadata on nodes
3. support narration and subtitle text per node
4. keep current scene rendering working if `present` is absent

Success criteria:

1. old input still renders
2. new input can carry text, bullets, and image metadata

### Phase 2: Add Timeline Planner

Goal:
turn branch or node playback into explicit ordered events.

Tasks:

1. add timeline event dataclasses
2. generate event list from branch-first order
3. assign preliminary durations without TTS
4. log or export event list for debugging

Success criteria:

1. every node has deterministic start and end time
2. event list can be inspected independent of Manim execution

### Phase 3: Add Short Video Renderer

Goal:
introduce a new renderer for overview plus content card layout.

Tasks:

1. create overview zone renderer
2. create card renderer for title, bullets, image
3. create subtitle renderer
4. map timeline events to visual animations

Success criteria:

1. one sample tree renders as vertical short video
2. current branch is always obvious in overview zone
3. images and bullets show in card zone instead of being forced into the graph

### Phase 4: Add Voice and Subtitle Sync

Goal:
align narration, subtitle, and visual timing.

Tasks:

1. integrate TTS or duration probing
2. back-fill node durations based on audio
3. export subtitle timeline
4. ensure card, subtitle, and highlight share one schedule

Success criteria:

1. subtitle segments align with narration
2. image and bullet reveal timing follows the script
3. final render can be re-generated consistently


## 9. Suggested Refactor Priority In Current Codebase

Recommended order for this repository:

1. introduce presentation fields in the normalized node payload
2. introduce timeline event dataclasses and planner
3. add a new short-video renderer instead of overloading `dual_layer_center`
4. keep the current graph renderer as a compatibility mode
5. only after timeline exists, integrate TTS and subtitle export

This order reduces risk and avoids rewriting the current engine all at once.


## 10. Minimal MVP Definition

The first production-capable MVP should do the following:

1. input XMind or normalized JSON
2. render a 9:16 short video
3. show overview navigation and current node card
4. support per-node title, bullets, image, and subtitle text
5. support one narration track per node
6. support deterministic event timing export

If these six capabilities are in place, the project becomes a real short-video production engine rather than only a mindmap animation script.


## 11. Recommendation Summary

Recommended primary direction for this project:

1. keep current mindmap renderer as compatibility base
2. stop treating branch zoom-back as the main future template
3. move to overview plus card plus timeline architecture
4. make audio duration the final authority for synchronization
5. make images first-class node presentation assets

This is the most mature and scalable route for short-video knowledge production.