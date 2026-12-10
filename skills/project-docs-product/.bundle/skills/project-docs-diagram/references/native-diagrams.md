# Official native diagram authoring

Use this path for a diagram type outside [typed IR v2](diagram-view-ir.md). Choose the view from the question, follow that engine's current [Mermaid](https://mermaid.js.org/intro/syntax-reference.html), [PlantUML](https://plantuml.com/), [draw.io](https://www.drawio.com/docs/diagram-types/), or [Archify](https://github.com/tt-a1i/archify/blob/208acba8d412335185b2056fedf54b3405df43fb/archify/schemas/README.md) syntax/schema, and write its editable native file. The official engine's actual parser and exporter determine whether the requested type and output are supported by the installed version. draw.io is an open shape language; its gallery is guidance, not an exhaustive type enum.

Mermaid 流程图可用 `config.flowchart.curve` 统一配置走线，例如 `basis` 用于平滑曲线，`step` 用于横竖折线。先确认目标平台支持所用配置，再检查实际导出的连接点、箭头朝向和边标签。需要固定端口或精确控制走线时，按选图约定选择图源。

## Archify 3.2.0 native types

The new upstream `explainer` page mode has a separate Markdown authoring contract; it is not a diagram JSON type accepted by this native diagram channel.
For a one-page project explanation, route to
[Project Docs Overview](https://github.com/ainiaa/skills-project-docs/blob/main/skills/project-docs-overview/references/explainer.md),
which uses official `finalize explainer` on `.archify.md` drafts.

All ten typed modes are accepted: `architecture`, `workflow`, `sequence`, `dataflow`, `lifecycle`, `erd`, `tree`, `class`, `timeline`, and `waterfall`. Set `schema_version: 1`, the exact `diagram_type`, `meta.title`, and a portable relative `meta.output` ending in `.html`. Use the corresponding installed official schema and examples; schema and relationship validation remain the official CLI's responsibility. This path does not add an IR v2 converter or imply exchange-format conformance.

| New type | Meaning and authored fields | Material evidence pointers |
| --- | --- | --- |
| `erd` | Entities and attributes, with relationships carrying both endpoint cardinalities | `/entities/0`, `/relationships/0` |
| `tree` | Containment hierarchy; each node has at most one `parent`, not a call graph | `/nodes/0` (including its parent relation) |
| `class` | `types` with kind, attributes and methods; typed `relationships` such as realization or dependency | `/types/0`, `/relationships/0` |
| `timeline` | Offset-bearing ISO 8601 `events[].at`, optional `lanes`, and `meta.timezone` for display | `/lanes/0`, `/events/0` |
| `waterfall` | Relative `spans[].start` and `end` or `duration`, optional parent; consistent `meta.unit` (`us`, `ms`, `s`) | `/spans/0` (including timing and parent relation) |

The five new modes require a non-empty primary collection (`entities`, `nodes`, `types`, `events`, or `spans`); missing or malformed collections fail inventory. Each material array item must be claimed, including optional arrays when present. An entity/type claim includes its nested attributes/methods; separately review every fact within it. Parent references, timing and lane membership are part of their node/event/span item, not separate pointers. Workflow and lifecycle main-path entries require `/mainPath/0`, `/mainPath/1`, etc.; their order is part of the declared path. Workflow semantic constraints require item pointers such as `/semanticChecks/allowedRoots/0`, `/semanticChecks/allowedTerminals/0`, `/semanticChecks/requiredEdges/0`, and `/semanticChecks/requiredPaths/0`. All ten modes also inventory optional explanation cards as `/cards/0`, `/cards/1`, etc.; card text can contain source claims and must be covered along with structural items. Empty or absent optional relationships/lanes/cards introduce no material items. Evidence coverage proves anchors and item coverage, not the meaning of each nested fact.

For timeline, explicitly set `meta.evidence` to `observed` or `illustrative`; for waterfall use `measured` or `illustrative`. Recorded times and durations require event-log or trace evidence, including the timezone/offset and unit. Source code alone does not establish observed ordering, timestamps or latency. Preserve supplied offsets and units, label illustrative values, and request missing observations when actual timing is required. Overlapping spans and a parent containing its children are not additive latency. Keep this timing evidence in the item claims when using the source flags below.

Native modes deliver editable JSON and interactive HTML; repeat `--export` for `svg`, `png`, `jpg`, `webp`, `pdf`, or `webm`. Set `meta.animation: "trace"` when an animated WebM is intended. `--repo-root` remains specific to architecture; use `--source-repo` with `--evidence` for source-backed diagrams of any type.

The Archify engine uses the source's `meta.quality_profile` by default. Pass `--quality standard` or `--quality showcase` for an explicit override. Check `officialReceipt.validation.compositionProfile` for the effective profile when the engine reports it.

Use the [Python 3.11+ interpreter selected in the Skill guide](https://github.com/ainiaa/skills-project-docs/blob/main/skills/project-docs-diagram/SKILL.md#workflow) for every command below.

```bash
"$PYTHON" scripts/render_native_diagram.py \
  --engine archify --input /tmp/orders.erd.json --output /tmp/orders-erd \
  --source-repo /path/to/repo --evidence /tmp/orders.evidence.json \
  --export png --export svg
```

## Source-based work

1. Read the user's question and choose a semantic view before choosing an engine. A class diagram answers type structure, an activity/flowchart answers branching steps, a state diagram answers lifecycle transitions, a sequence diagram answers time ordered interactions, and an architecture diagram answers system boundaries and dependencies. Use the official notation; do not relabel a generic flowchart as a different standard.
2. Gather code evidence with CodeGraph when an index exists, then verify the current files. Create each element and relationship from a cited fact or an explicitly marked inference. Omit unsupported details; call out ambiguities.
3. Author a native `.mmd`, `.puml`, `.drawio`, or Archify typed `.json` in the work directory. Create a **version 2** evidence manifest. Each material statement needs a `statement`, a verbatim `artifactQuote` within its `artifactRef`, a provenance label, and at least one exact source anchor. Use multiple anchors for inferred cross-file relationships. For Mermaid and top-level PlantUML, `artifactRef` is `line:<one-based source line>`. If a Mermaid line has multiple material statements, use `line:<line>:statement:<one-based material statement>`. A business statement after a same-line diagram declaration still needs evidence. For PlantUML, a local PlantUML `!include`, selected block (`file!0`/`file!ID`), or `!includesub` uses `include:<relative-path>:line:<one-based line>` for the selected content and is copied into the deliverable. For draw.io it is `cell:<cell id>` on a single page or `page:<page id>:cell:<cell id>` on a multi-page file. URL-encode the ID components of a multi-page reference. Identify wrapped cells by the enclosing `object` or `UserObject` ID. Legacy short references in multi-page files resolve only when unique. For Archify the reference is a JSON pointer such as `/components/0` or `/connections/0`. The validator requires every inventoried material line, cell, or typed item to have a claim. Decorative text cells and common syntax/style directives are excluded. A material line containing multiple facts still needs separate human semantic review.
4. Run the official validator/exporter, inspect the image, then fix syntax, scope, labels, edges, and layout within the Skill's two-round correction budget. Deliver the editable native file, requested export(s), evidence manifest, and any unresolved interpretation; unresolved visual defects remain a draft.

Example `diagram.evidence.json`:

```json
{
  "version": 2,
  "engine": "mermaid",
  "diagramType": "class",
  "claims": [
    {
      "statement": "Asset is a declared type",
      "artifactRef": "line:2",
      "artifactQuote": "class Asset",
      "provenance": "INFERRED",
      "evidence": [{"path": "src/Asset.java", "line": 8, "quote": "class Asset"}]
    }
  ]
}
```

```bash
"$PYTHON" scripts/render_native_diagram.py \
  --engine mermaid --input /tmp/classes.mmd --output /tmp/classes \
  --source-repo /path/to/repo --evidence /tmp/diagram.evidence.json \
  --export png
```

`--source-repo` and `--evidence` are a pair. The validator checks the engine, manifest shape, declared type, material item coverage, source path containment, one based line, and exact source quote before writing output. `EXTRACTED` statements must occur literally on cited source lines; use `INFERRED` for translated names or architectural interpretations. Version 2 reports `claimCoverage: complete` only when every inventoried item is claimed and no PlantUML include remains untracked. Standard-library, remote, or out-of-directory includes report `partial` with `untrackedIncludes`; inspect their effective content or use self-contained syntax before claiming complete coverage. Version 1 reports `not_checked`. This inventory cannot prove an inferred arrow or all facts sharing one native line. Invalid diagram-type and evidence-manifest scalar fields fail validation before output is written. A failed Archify render or viewer export reports the failed stage and preserves the previous published directory. The official engine checks syntax/rendering; the agent checks semantics and the exported image. For a diagram unrelated to source code, omit both source flags and say that code evidence was not checked.

For a source-backed Mermaid flowchart, give each business relationship its own statement and cite subgraph headings. The closing `end`, `class` style assignments and invisible layout links (`~~~`) between declared nodes are treated as syntax. Cite any new node introduced on an invisible link. Chained links and grouped endpoints are listed under `compoundStatements` with `claimCoverage: partial`. Split the statements and cite each edge to resolve the partial coverage.

For a source-backed Mermaid sequence diagram, cite the participants, conditions, and messages. A closing `end` and a background highlight (`rect`) are structural syntax. Flowchart or sequence statements whose role cannot be determined are listed by reference under `uncheckedStatements` with `claimCoverage: partial`. Use an explicit supported statement when the document requires complete code evidence.

## Composition and visual review

先按[绘图规范](../../../docs/DIAGRAM_STANDARD.md#绘图要求)规划整图，再用下表的引擎能力落实布局。自动布局有问题时，先调整布局及端口。若用户指定引擎且该引擎无法实现，按草稿说明限制并取得改用其他引擎的同意。

| Engine | Layout controls to use when authoring |
| --- | --- |
| draw.io | Align branch stages explicitly and use fixed ports for crowded splits and merges. For a curved link entering the top or bottom edge of a rectangle, align the last control point vertically with the target port. Align it horizontally for a side port. Check the arrowhead and offset labels in the export. |
| Mermaid | Set the direction for the expected display width. Check the rendering host before using version-specific layout settings. Adjust node and rank spacing or wrap labels wherever the active layout supports it. For an interleaved merge, use a linked detail view or repeat a terminal reference with the same explicit identity on each branch when its subsequent behavior is unchanged. Preserve one logical outcome and every relation in the evidence. |
| PlantUML | In sequence diagrams, order participants along the call path and use `alt`, `opt` or `par` as the interaction requires. Give long message labels horizontal space. In activity diagrams, keep conditions on the relevant branches and use selective directional links for crowded merges. |
| Archify | Use workflow lanes and columns to establish order, and declare `mainPath` when supported by the evidence. Align shared outcomes with the branch exits, then use `fromSide`, `toSide` or an available route preset for remaining conflicts. Inspect official `compositionIssues` even when the standard profile succeeds. Use the existing showcase profile when its stricter composition checks suit the requested workflow. |

### 苹果入库全曲线示例

苹果入库图统一用曲线。入口按单号类型分三路，实收判断按核对结果分两路。[可编辑 draw.io 图源](examples/apple-inbound-curved.drawio) · [图源与 PNG 的同版回执](examples/apple-inbound-curved.render.json)

![苹果入库核对流程全曲线版](examples/apple-inbound-curved.png)

- **曲线末端接箭头。** draw.io 连线设 `curved=1`，用连接器自身的末端箭头。先固定目标端口，再把最后一个控制点放在端口外侧。进顶边或底边时与端口同 X，进左右边时同 Y，使箭头沿末端切线入框。例如「收货单」线的最后一个控制点在 `(230, 160)`，目标顶边端口在 `(230, 296)`。调整到末端弯曲平缓且线身可见，再看尖端是否贴住节点边界、底部是否接住曲线。
- **分支标签随连线。** 把条件作为边自身的可编辑标签，例如「收货单 TR-IN-01」「实收 7 箱，拒收 0」。先排好曲线，再在图源里调标签位置和偏移，让它贴在成图中平缓、留白足够的一段。文字保持水平，用画布底色衬字，两侧留出线身并避开箭头与汇合处。传递数据的交接线可以用动作说明，如「用复制的 PV 号」。

该图的同版 PNG 已逐条核对 12 个曲线箭头、5 个分支条件和 2 个 PV 交接标签。复用后按目标展示尺寸再走一遍[出图检查清单](diagram-checklist.md)。

### 对称分流示例

订单服务同步调用库存服务，并发出由通知服务消费的消息。布局采用订单在上、库存和队列同层、通知在队列正下方的排法。两条边可以共用源端短线时，按[对称分流规范](../../../docs/DIAGRAM_STANDARD.md#对称分流)排线，并保留三个关系标签。

**Mermaid。** 已用本项目支持的 Mermaid 12.0 环境导出验证。用 ELK 的 `mergeEdges` 允许共用出线，`straightenEdges` 收掉端口附近的小折返。图源仍只声明实际业务节点和关系。如果关系、标签或宿主版本发生变化，按这次的实际导出重新审图。[Mermaid 布局说明](https://mermaid.js.org/config/layouts.html)

状态图里同一状态向下分出对称支线时，也可以复用这组 ELK 设置。沿用状态图记法，并在转换线上保留触发事件和必要条件。

```mermaid
---
config:
  layout: elk
  elk:
    mergeEdges: true
    straightenEdges: true
  theme: base
  themeVariables:
    fontFamily: 'PingFang SC, Noto Sans CJK SC, Microsoft YaHei, sans-serif'
    fontSize: '20px'
    lineColor: '#28776e'
    edgeLabelBackground: '#ffffff'
  themeCSS: |
    .flowchart-link { stroke-width: 2px; }
---
flowchart TB
    order("订单服务")
    stock["库存服务"]
    queue["消息队列"]
    notify["通知服务"]
    order -->|同步调用| stock
    order -->|发布消息| queue
    queue -->|消费消息| notify
    classDef primary fill:#def5ee,stroke:#0d8b7e,color:#0f2746,stroke-width:2px;
    classDef dependency fill:#f2f8fb,stroke:#65859c,color:#0f2746,stroke-width:2px;
    class order primary;
    class stock,queue,notify dependency;
```

**draw.io。** 两条边固定从同一个 `exitX=0.5;exitY=1` 出线，分别以 `entryX=0.5;entryY=0` 进框。使用 `noEdgeStyle=1` 和显式折点。两个分支的首个折点重合，第二个折点各在目标顶边中央的正上方。两个折点等高，下行段留出标签及箭头的空间。队列到通知的连线使用固定端口直连。

### 出图检查

按[出图检查清单](diagram-checklist.md)看目标尺寸的最新导出。先检查整图，再合并同一原因的问题，修正后重新导出。最多两轮修正，同类问题再次出现时优先调整整图或使用已验证的布局。修订旧图时先在独立目录出图，通过后再更新原交付。

分别记录引擎、几何和成图审查结果。`visualReview: required` 表示待审，保留实际的 `drawioQuality` 和警告。用渲染回执绑定同版图源和成图，另记成图审查 `passed`、`failed` 或 `skipped`。有缺陷或无法看图时按草稿交付并注明原因。

## 本地诊断日志

`render_native_diagram.py` 和 `generate_architecture.py` 的 `render` / `deliver` 将每次运行的独立 UTF-8 TXT 日志写到 `<输出路径>.diagram-logs/`，包括失败退出；日志不替代渲染回执或视觉审查，且不复制图文、完整路径、原始错误正文或环境变量。记录运行时间、退出码、引擎、检查状态、告警代码、已识别的产物名及输入摘要。日志写入失败会提示，但不改变出图命令的退出结果。提供日志供排查前先检查其内容。

若输出路径的上级目录尚不存在，日志写入最近已有上级目录下的 `diagram-<输出路径摘要>.diagram-logs/`，不为日志创建原本不存在的输出上级目录。

模型、思考强度、Skill、版本和单引擎版本只有在宿主或调用者有明确、可靠信息时，才分别通过 `PROJECT_DOCS_MODEL`、`PROJECT_DOCS_REASONING_EFFORT`、`PROJECT_DOCS_SKILL`、`PROJECT_DOCS_SKILL_VERSION`、`PROJECT_DOCS_ENGINE_VERSION` 传入；这些值标为 `declared`，不等于工具认证。不能确认时留空，日志为未知；不能猜或把密钥、正文填入这些字段。多引擎时引擎版本为未知。

未经过上述脚本的手工出图，在图实际保存及审查后使用同快照的 `scripts/diagram_diagnostics.py --output <输出路径> --engine svg --status passed --visual-review passed` 留本地记录；未审选 `required`，失败选 `failed`。手工状态为声明，不是渲染器或自动检查的证明。脚本不启动桌面应用。保留多轮记录，不覆盖旧日志。

自动渲染后的实际视觉审查另用 `scripts/diagram_diagnostics.py --operation review --output <同一输出路径> --review-file <输出目录内实际审查的文件> --engine <引擎> --status passed --visual-review <passed|failed|skipped>` 追加审查记录；`--status` 表示该记录操作结果，`--visual-review` 表示审图结论，均为调用者声明。日志记录审查文件摘要，与渲染日志中的产物摘要比对；多个导出须分别记录，文件变化后重新审查。摘要一致仅证明文件绑定，不证明审图真实执行或结论正确。

## Publication to an output directory

Use a dedicated output directory for one diagram. After validation and rendering, the renderer stages the complete result, including any unrelated files already in that directory. A concurrent renderer targeting the same directory receives a publication error and can retry. Both the editable source and its exports switch at the same point. An interruption leaves the previous complete directory before the switch or the new complete directory after it.

The renderer validates and renders captured input bytes, then rechecks the original files before publication. A successful receipt records their SHA-256 values in `inputDigests`. Changes to the source, evidence manifest, cited files or local PlantUML includes stop publication. If a concurrent change to the old directory is detected across the swap, the failure receipt gives the original directory in `recoveryBackup`. Recover the concurrent edits from that backup before removing it. Interrupted processes can also leave temporary `native-delivery-*` or `native-publish-*` directories. Check the process has exited and preserve needed files before cleanup.

`.native-delivery.json` records the relative paths and hashes of generated artifacts. Reruns replace or retire recorded files whose bytes still match. A modified recorded artifact or a differing unowned file at a requested output path stops publication. A byte-identical legacy artifact can be reused without transferring ownership. Use a new directory for new exports when legacy artifacts conflict. PlantUML keeps its dedicated `.native-includes.json` and preserves locally edited obsolete includes. Package the paths listed in the latest successful `artifacts` receipt.

For a multi-page draw.io file, SVG, PNG and JPEG use `diagram.drawio.page-<1-based index>.<format>`. Both single-page and all-pages PDF exports crop each sheet to its diagram page. `requestedPages` records logical page IDs in order and `drawioPages` records their tab names. A measured PDF sheet count that differs from the number of source pages stops publication. `exportReadChecks` records the PDF count and its source in `pages` and `pageCountCheck`, and records whether a headless renderer decoded every sheet in `pageDecodeCheck`. `pageContentCheck` leaves shape, text and page identity for visual review. JPEG, WebP and WebM report available headless decoding in the same receipt. When a reader is unavailable, the receipt reports `unverified` after structure checks. Single-page filenames continue to use the standard engine filenames.

PlantUML uses `diagram.plantuml.<format>` for a single rendered diagram, including a named diagram. If the engine produces multiple diagrams or pages, each requested format uses `diagram.plantuml.page-<1-based index>.<format>`. `plantumlDiagramCount` records the engine-numbered SVG count. A requested format must produce the same number of readable outputs.

Architecture `render` tracks output paths and hashes in `.architecture-render.json`. A rerun replaces or retires recorded artifacts that still match. An old file with no record can be reused when byte identical, and stays unowned. A conflict preserves the previous directory and reports the affected path.

Architecture `deliver` renders the package from one staged IR. It rejects input/output path conflicts and refuses to replace an edited artifact. Use a new output directory to update a legacy package without recorded hashes.

For a new Product Bundle diagram or Overview image, pass `--render-receipt` with the requested exports. Native rendering returns the `renderReceipt` path. Architecture `render` and `deliver` produce `renderReceipts` per engine and view. Keep the receipt, published editable source and chosen exports in the same directory with their emitted names. The receipt lists each file's SHA-256 and the requested logical page IDs. For PlantUML, version 2 receipts also list each packaged local include and its digest. Preserve the include paths and rerender a legacy receipt that lacks those digests. Inspect the exported image to confirm appearance and page identity. Review CSS-based graphics, external references and complex layouts visually.

In the published editable sources, absolute paths and symlink aliases to included files within the source directory become relative paths. Block selectors and evidence line numbers are preserved. Move the editable diagram and its included files together to render from another directory.

PlantUML uses fixed top-level names for the main diagram, its exports, the evidence file and the include index. Put local includes under distinct paths. A conflicting top-level path, including a case variant, fails before the renderer runs.

Choose a new output directory when the platform or filesystem lacks atomic directory exchange or when other tools are editing the same directory. Readers that open multiple files across a publication can compare the output directory identity before and after reading and retry if it changed.

## draw.io source quality

原生 draw.io 流程图加 `--flow-layout`，包括只有业务资料的图。BPMN IR 及带 `bpmn-process`、`workflow` 或 `flowchart` 证据类型的原生图自动启用。`drawioQuality` 记录图源检查结果，并在正式导出时用逐页 SVG 更新空图判断。`problems` 非空时停止交付并保留已有产物；有告警或待查项时状态为 `partial`。每张导出仍要按目标尺寸查看。

| 回执字段 | 源码能判定的范围 | 怎么处理 |
| --- | --- | --- |
| `problems` | 图源结构无效、流程页没有可见节点或连线、流程内同层普通节点重叠、确定直段穿过其他节点或标签、受支持的文字或标签框明显放不下。容器不参与同层普通节点检查。 | 修正图源再导出。矩形、文字和直段检测针对工具能测量的源几何。 |
| `layoutWarnings` | 混用曲线与折线、分流缺可见标签、箭头接点异常、连线穿过自身连接的节点、连线交叉候选或偏离已声明的直线路径。曲线包括 `curved=1` 和 `bezier=1`，圆角折线仍属折线。 | 按页和连线 ID 看图，区分需要修正的情况与有意共线、正式并行、特殊端口和注释。 |
| `unchecked` | 圆角附近的疑似碰撞、曲线与自动布线、隐式或变换后的端口、方向不明确的连线，以及可见性或位置不明确的文字与图元。 | 核对实际路径、箭头尖端与线身的衔接、是否穿框和标签可见性。曲线沿末端切线接箭头。 |

外框、线身、两端箭头和文字分别判断可见性。透明节点可作为连线端点，透明线身可用于定位仍然可见的标签，填充箭头也可独立可见。穿框、路径交叉和分流检查按可见线身计算。流程页的渲染结果按页记录为 `present`、`empty` 或 `unchecked`。确认空白时退回；复杂样式和不确定的可见内容按成图复核。普通空白编辑模板可用默认模式出图。

`edge_arrow_connection` 对两端使用相同规则，提示从节点发出但未绑定所指节点的箭头、偏离已知普通矩形边界的固定端口，以及确定直段从直角矩形框内反向贴边。`edge_terminal_crossing` 提示端口在边界上但确定直段穿过自身连接节点的内部，沿边界经过是允许的。`branch_label` 提示多目标分流边的标签为空或明确不可见。纯空白、零宽格式字符和 `color:transparent` 的文字按空标签处理。透明文字的子级可显式设置可见颜色。父级 `display:none`、`opacity:0` 等会压住子级文字。以上均为复核提示。

分流和汇合检查依据唯一可确定的方向箭头。起点端有唯一的方向箭头时，从 XML 的 `target` 读向 `source`。两端均有方向箭头或方向无法确定时按成图复核。路径和端点位置仍按源文件的坐标顺序检查。

对明确设计成直线的边，可在 `mxCell` 设置 `data-flow-route="straight-vertical"` 或 `data-flow-route="straight-horizontal"`，检查折点和对齐。线长、折点精简、判断框共用出口、线内标签间距及曲线末端接箭头统一按[出图检查清单](diagram-checklist.md)在目标尺寸复核。

The page reader rejects missing cell references in parents and declared line terminals, and rejects parent cycles. Freehand lines may still use explicit geometry points as their terminals.

Author uncompressed XML for inspectable geometry. Both compressed and uncompressed pages use the same page inventory. The CLI fails before delivery if a page cannot be read. Background groups use `container=1`; swimlane headers and sequence lifelines (`data-diagram-role="lifeline"`) need notation review. `noLabel=1` and `textOpacity=0` hide labels from source text measurement while leaving shapes inspectable. Prefer widening, heightening or splitting over hiding text.

Default-visible fixed rectangles and supported labels participate in shape and text collision assertions. Flow mode can also trace straight segments attached to fixed, untransformed diamond ports while leaving the diamond outline and text for image review. Hidden layers and collapsed descendants remain in the editable source. A visible connector attached to a hidden terminal requires image review. Evidence coverage requires the default-visible material cells, and any explicitly cited hidden cell still has its evidence checked. Rotations (including ancestors), unsupported shapes, named styles, zero-area shapes, projected/offset terminals and ambiguous parent roles report `partial`; unsupported label layout is excluded from text-fit/collision assertions. Native `object`/`UserObject` IDs and labels are read; duplicate IDs fail, and substituted labels require review. HTML source whitespace is collapsed, while explicit blank lines count toward height. Unsupported CSS, relative/offset/external labels and visible overflow require image review. Geometry beyond the `pageWidth/pageHeight` guides requires export-bound review. See [draw.io page view](https://www.drawio.com/docs/manual/editor/panels/editor-page-view/).
