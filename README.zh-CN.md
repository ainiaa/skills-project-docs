# Project Docs

**接手陌生项目，让 AI 先交付带源码依据的上手文档、模块关系图和核心流程图。**

[English](README.md) · [看完整案例](docs/examples/petclinic/README.md) · [安装](#快速开始) · [选择其他能力](#选哪个-skill)

先看结果：下面用公开 **Spring Petclinic** 的 Owner 创建案例，展示从任务到上手手册、源码依据、模块图、流程图与测试结果的完整走读。

[![Petclinic 演示：任务、上手手册、源码依据、模块图、流程图和测试结果](docs/media/petclinic-demo.gif)](docs/examples/petclinic/README.md)

24 秒循环 · 已有成果的剪辑演示，非实时生成录像。[查看静态模块图](docs/examples/petclinic/architecture.png) · [静态流程图](docs/examples/petclinic/owner-flow.png)

| 你给什么 | 得到什么 | 可以检查什么 |
| --- | --- | --- |
| 一个本地项目，说明读者和想了解的功能 | [开发者上手手册](docs/examples/petclinic/developer-guide.md)、[模块关系图](docs/examples/petclinic/architecture.png)、[核心流程图](docs/examples/petclinic/owner-flow.png) | 固定源码版本、逐项来源、可编辑图源、实际验证与未验证项 |

```text
使用 $project-docs-overview 为首次接触这个 Spring Boot 项目的 Java 开发者写上手手册，
附模块关系图和一条核心流程；引用具体源码，区分已验证命令和待核实项。
```

这是对公开示例应用的实际代码走读，不是生产落地或效果承诺。[案例页](docs/examples/petclinic/README.md)保留案例任务说明、固定提交、生成过程和验证边界；你可以直接阅读成品后再决定是否安装。

Project Docs 支持 PRD 与可点击原型、Java / FastAPI 接口文档、项目说明，以及从业务痛点到上线的生命周期交接。统一入口 `project-docs` 按任务组合五个专用 Skill，技术图由独立发布的 Diagram 提供。支持 Codex、Claude Code、ZCode、DSH、Gemini CLI、Grok Build、pi 和 OpenCode，共享本机已安装的渲染引擎。

当前版本：[0.14.0](https://github.com/ainiaa/skills-project-docs/releases/tag/v0.14.0)。改动记录见[变更日志](CHANGELOG.md)。

## 快速开始

如果之前用 `install.sh` 为 Codex 安装过本集合，请先在原仓库执行以下命令；它只移除该仓库拥有的 Codex 链接，保留其他 Skill 和共享依赖，避免 Codex 同时发现两套入口：

```bash
bash install.sh --uninstall --host codex
```

安装 Project Docs 及官方 Diagram 依赖：

```bash
npx github:ainiaa/skills-project-docs --with-deps --agent codex --global
```

省略 `--with-deps` 可跳过三个 Product 上游 Skill 的自动安装。省略 `--global` 会把 Project Docs 的入口安装到当前项目，Codex 的 Diagram 仍在用户范围共享。Claude Code 使用 `--agent claude-code`。更新时重新运行同一命令。此方式需要 Python 3.11+、Git、Node.js、npm 和网络，Product 校验另需[固定 Markdown 解析依赖](scripts/requirements-product.txt)。

需要自动安装和更新 Diagram 时，使用上面的套件命令。只复制一个 Project Docs Skill 的高级用法可直接运行 `npx skills@1.7.6 add ainiaa/skills-project-docs --skill <名称> -g -a codex`，其绘图依赖由 Diagram 官方安装器管理。

同一用户的安装通过 `~/.agents/.project-docs-install.lock` 串行执行。若进程被强制终止，请先确认没有安装进程运行，并检查目标 Skill 目录旁的 `.project-docs-backup-*` 备份，再移除遗留锁并重试。

1. 克隆仓库，一次安装统一入口、五个专用 Skill、官方 Diagram 依赖与缺失的绘图引擎：

   ```bash
   git clone https://github.com/ainiaa/skills-project-docs.git
   cd skills-project-docs
   bash install.sh --host codex
   ```

2. 检查 Skill 入口和四个引擎，再重启或刷新宿主的 Skill 发现：

   ```bash
   bash install.sh --doctor --host codex
   ```

   以上只安装到 Codex。Claude Code 使用 `--host claude`；省略 `--host` 时默认管理 Codex、Claude Code。其他宿主在安装和诊断时均加相同的 `--host`，例如 `bash install.sh --host zcode` 和 `bash install.sh --doctor --host zcode`；全部八个宿主使用 `--host all`。完整目录与加载规范见下方[宿主支持](#宿主支持)。

3. 直接描述目标，或显式点名 Skill：

   ```text
   Codex：使用 $project-docs 介绍这个项目，附上系统架构图、核心流程图和接口文档。
   Codex：使用 $project-docs-lifecycle 从这个业务痛点推进到功能实现与测试，先复用已有需求和 PRD。
   Codex：使用 $project-docs-product 根据会议纪要写 PRD，并按需生成可点击原型。
   Codex：使用 $project-docs-api 为这个 Spring Controller 生成 API 文档。
   Codex：使用 $project-docs-diagram 根据这个项目的代码生成 draw.io 架构图，并导出 PNG。
   Codex：使用 $project-docs-overview 根据代码和现有需求资料写项目介绍及主要功能说明。
   Codex：使用 $project-docs-overview 为新开发者写项目上手手册。
   Codex：使用 $project-docs-overview 把项目用途、核心流程和边界做成 explainer 一页说明。
   Claude Code：/project-docs 介绍这个项目，附上系统架构图和核心流程图。
   Claude Code：/project-docs-product 修改已有需求，保留来源与编号并补充验收。
   Claude Code：/project-docs-api 为这个 Spring Controller 生成 API 文档。
   Claude Code：/project-docs-diagram 根据这个项目的代码生成 draw.io 架构图，并导出 PNG。
   Claude Code：/project-docs-overview 为退款功能写现状、规则、端到端链路和风险说明。
   ```

生成文档和图时，只需向当前宿主提出需求；内部 Python 脚本由 Skill 按需调用，普通使用者不必运行它们。

### 选哪个 Skill

| 需求 | Skill | 主要交付物 |
|---|---|---|
| 统一选择入口，或组合交付说明文档、技术图和接口文档 | [`project-docs`](skills/project-docs/SKILL.md) | 按需求组合下列产物 |
| 项目工程、技术/数据库方案、Mock/迁移、测试策略、质量/安全/性能与发布准备 | [`project-docs-engineering`](skills/project-docs-engineering/SKILL.md) | 工程专项方案、实际验证与交接依据 |
| 从业务痛点跨阶段推进，或中途接续已有需求 | [`project-docs-lifecycle`](skills/project-docs-lifecycle/SKILL.md) | 阶段交接、最小版本化追踪、真实验证证据；本地校验不替代批准或上线 |
| 从业务资料梳理需求、创建或修改 PRD，并按需交付交互界面原型 | [`project-docs-product`](skills/project-docs-product/SKILL.md) | PRD、可点击 HTML、必要截图及评审记录 |
| 从 Spring MVC、Feign 或 FastAPI 源码生成接口文档 | [`project-docs-api`](skills/project-docs-api/SKILL.md) | Markdown、Postman Collection、cURL 示例 |
| 根据仓库证据绘制架构、流程、时序、ERD 等技术图 | [`project-docs-diagram`](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/skills/project-docs-diagram/SKILL.md) | 可编辑图源、按需导出的图片或 PDF、验证回执 |
| 根据源码与需求资料介绍项目、评估架构、描述功能或引导新开发者 | [`project-docs-overview`](skills/project-docs-overview/SKILL.md) | 带来源的项目总览、架构总览、功能说明或上手手册 Markdown；按需交付 explainer HTML |

### 按读者与用途交付

先按任务和交付物选择 Skill，再根据读者对业务、技术的熟悉程度及阅读目的组织结果。技术专家可能不熟悉当前业务，领域专家也不一定了解实现；不按职位套固定等级，也不要求填写读者问卷。信息足够时直接交付，只有缺失信息会实质改变结果时才澄清。

| 读者与用途 | 优先呈现 |
| --- | --- |
| 主题新手理解或上手 | 就地解释术语、具体例子、主要关系和必要边界 |
| 操作人员完成任务 | 入口、步骤、成功信号和异常出口 |
| 领域专家评审 | 定义与口径、条件组合、临界反例、依据和未决项 |
| 熟悉技术但不了解业务的研发人员 | 先补业务对象与规则，再给任务所需技术信息 |
| 决策者比较方案 | 影响、备选、收益、代价与成立条件 |

读者适配改变表达与组织，保留相同的事实、规则和授权边界。同一需求沿用唯一正式 PRD、版本及 FR/AC；API 生成原文和逐字接口片段不重写，必要解读放交付回复或独立说明；图形不删必需关系，生命周期摘要不替代证据或批准。混合读者优先共用主干，再按任务展开细节。统一入口与五个专用 Skill 均引用同一份读者与用途约定，直接调用也适用。[读者与用途约定](references/audience.md)

```text
使用 $project-docs-product 把这份已明确的需求整理给业务、研发和测试共阅，保留同一正式 PRD。
使用 $project-docs-overview 给业务负责人解释订单状态机制，用具体例子说明边界。
使用 $project-docs-overview 为领域专家写规则评审页，重点列口径、反例、依据和待决项。
使用 $project-docs-api 生成原始接口文档，并给不熟悉技术的业务同事补一段阅读说明。
```

### ELI5 与多场景图解

ELI5 用于需要建立基础理解的部分，不把成人当儿童。Overview 按解释目标选择内容：概念用关系或对照，流程用步骤或泳道，规则用决策表，机制用输入/处理/输出，问题用证据链或时间线，方案用取舍对照，变更用前后对照，并支持角色培训与客户说明。可组合相邻方式，不强制流程图或固定三段结构；专家页仍可使用同一 explainer 交付通道。

只要求“通俗解释”或“ELI5 解释”时在当前回答或文档中组织内容；明确要求图解页面或 HTML 时才生成页面。独立图源或图片交给 Diagram，可操作业务原型交给 Product。仅有业务材料时不建仓库、不扫描源码或伪造 Git 版本；嵌入真实代码仍须满足固定提交的取证要求。

以下均为合成材料与可编辑 Archify 草稿，不代表生产业务规则或真人试读结果：

| 示例 | 内容组织 |
| --- | --- |
| [报名规则](skills/project-docs-overview/assets/beginner-explainers/registration-rule.archify.md) · [原始材料](skills/project-docs-overview/assets/beginner-explainers/registration-rule.input.md) | 决策表、名额临界值、异常数据与未约定规则 |
| [同材料的专家评审](skills/project-docs-overview/assets/beginner-explainers/registration-rule-expert.archify.md) | 保留相同判断结果，先列口径、边界与待决问题 |
| [通知延迟](skills/project-docs-overview/assets/beginner-explainers/notification-delay.archify.md) · [原始材料](skills/project-docs-overview/assets/beginner-explainers/notification-delay.input.md) | 区分记录、用户反馈、执行证据与根因假设 |
| [报修入口变更](skills/project-docs-overview/assets/beginner-explainers/repair-change.archify.md) · [原始材料](skills/project-docs-overview/assets/beginner-explainers/repair-change.input.md) | 前后对照、角色步骤、保留渠道与拟议状态 |

交付继续使用现有 Archify，按需生成 HTML 和导出，并分别报告结构检查、浏览器检查、内容及视觉复核。固定案例与模型复核不证明所有读者都能稳定理解；独立会话评测和真人试读按实际执行记录说明。写作与交付见 [explainer 规范](skills/project-docs-overview/references/explainer.md)。

## 为什么会有它

Project Docs Product 将业务资料变成有来源、规则、异常恢复与验收的需求，并通过可点击模拟原型讨论完整用户任务。Project Docs API 将 API Savior IDEA 插件的 RESTful 文档风格带到 Codex 和命令行，从真实路由、DTO 和枚举声明生成文档。Project Docs Diagram 让“根据代码画架构图”成为可检查的工作：先确定图型和范围，再关联源码证据、生成图源、调用实际渲染引擎，并检查成品。Project Docs Overview 将需求口径、实际实现和验证证据组织成面向读者的项目或功能叙述。

集合中的所有能力都会保留源码无法确定的部分，不把推断伪装成已验证事实。图源通过引擎验收，也仍需审阅业务解释和视觉效果。

## 产品需求与可点击原型

`project-docs-product` 将业务资料整理成可评审、可交接的 PRD，并按需交付可点击 HTML 原型。支持四类资料：源码、截图／设计稿、旧文档／纪要／口述，以及没有既有系统的新产品；无源码也能编写完整业务规格，现有实现与兼容性按实际证据说明。

```text
使用 $project-docs-product 根据这份会议纪要整理退款审批 PRD，列出已明确规则和真正需要决定的问题。
使用 $project-docs-product 修改这个已有功能的 PRD，在原页面上标出变化，补历史与进行中任务的回归场景。
使用 $project-docs-product 简短说明这次校验阈值变化，保留必要边界和异常验收，不生成无关章节。
使用 $project-docs-product 将业务主文与需求／验收追踪拆分，主文必须独立讲清规则与结果。
使用 $project-docs-product 根据已明确的采购需求生成完整可点击原型，覆盖角色交接、失败恢复与最终结果。
```

Claude Code 使用 `/project-docs-product`，其他宿主也可直接描述目标，或通过统一入口 `project-docs` 选择能力。

### PRD 与增量需求

- **读者优先。** 默认使用[业务主文模板](skills/project-docs-product/assets/prd-reader-template.md)，先说明谁遇到什么问题、这次改哪里，再展开页面、流程、字段、异常和中文验收。简单文案／阈值需求可单文件短交付；需要拆分时，使用同目录的[追踪模板](skills/project-docs-product/assets/prd-traceability-template.md)，保留来源及 FR/AC 编号，不在附件另写一套规则。
- **接续已有产品。** 优先复用可信页面布局与组件，在原页面上标增量，核对字段从准备、固定、保存到使用的生命周期，以及历史、在途对象和失败恢复；没有基线时标明目标草图与待核实边界。
- **决定可追溯。** 来源事实、用户决定、建议和未决分别表达；资料充分直接整理，冲突只阻塞相关部分。保留原编号及有效确认，规则变化后重新核对受影响的主文、追踪、图和验收，不把未回复或局部认可当作全文批准。
- **按授权交付。** 默认输出到被分析仓库之外。PRD 中必要的页面示意和业务图不等于完整原型；只交付文档不自动开始研发、提交或外发。可选 PDLC 协作缺失不阻塞独立交付。

日常写作看[通用 PRD 规范](skills/project-docs-product/references/reading-and-change.md)，涉及财务、电商或供应链时查[领域规范](skills/project-docs-product/references/domains/README.md)。交付前用[PRD 检查清单](skills/project-docs-product/references/prd-checklist.md)走读。

### 可点击原型与实际验收

完整原型先列流程覆盖表，明确角色、入口、页面、状态、交接、结束结果和异常恢复，再用共享模拟数据贯穿用户任务。用户只要求某个弹窗或交互时，按局部范围交付并列出未覆盖部分。HTML 保留可编辑源码及可重置模拟数据，不连接真实业务系统。

提供两套可运行示例：

| 示例 | 模拟任务 |
|---|---|
| [退款审批 PRD](skills/project-docs-product/assets/examples/prd.md) · [HTML](skills/project-docs-product/assets/examples/prototype.html) | 创建申请、审批待办、详情、模拟退款成功／失败／重试及操作记录；包含使用／变更标注模式、键盘及窄屏检查 |
| [资源权限申请 PRD](skills/project-docs-product/assets/examples/access-request/prd.md) · [HTML](skills/project-docs-product/assets/examples/access-request/prototype.html) | 员工撤回、主管审批、管理员执行、异步开通与失败恢复；有独立的旅程测试 |

通用无界面验收入口复用已安装 Mermaid 的 Puppeteer／Chrome，生成当次浏览器回执和截图：

```bash
node scripts/product_browser.mjs --directory /path/to/delivery --test journey.test.mjs
# 运行集合自带的权限申请示例
node scripts/product_browser.mjs --directory skills/project-docs-product/assets/examples/access-request --test journey.test.mjs
```

特殊安装可显式指定 `MERMAID_OFFICIAL_CLI`、`PRODUCT_BROWSER_MODULES` 和 `PUPPETEER_EXECUTABLE_PATH`；配置错误会报告，不静默回退或自动安装。可选 `bundle.json` 关联 PRD、追踪、原型、图、测试和截图及其哈希；当前追踪与全部历史文件绑定同一浏览器输入快照，输入变化后须重验。格式及使用方式见[原型规范](skills/project-docs-product/references/prototype.md)。

macOS 本地验收使用独立的 `chrome-headless-shell` 或显式配置的非 `.app` 无界面运行时。环境变量、Mermaid 配置和自动发现指向桌面 `.app` 时，运行器会在启动前拦截。没有可用运行时则记录未验证，可在隔离 CI 中执行浏览器验收。

### 结构校验与历史修订

普通使用者由 Skill 调用脚本；需要手动检查时，在运行脚本的 Python 环境安装固定 Markdown 解析依赖：

```bash
python3 -m pip install -r scripts/requirements-product.txt
python3 scripts/validate_product_doc.py --file /path/to/delivery/prd.md
# 主文／追踪拆分
python3 scripts/validate_product_doc.py --file /path/to/delivery/prd.md --tracking /path/to/delivery/prd-traceability.md
# 有完整原型时再追加 --prototype /path/to/delivery/prototype.html
```

历史快照按从旧到新重复传 `--baseline <旧主文> [同版旧追踪]`，不猜配对、不批量改写旧确认。引用交付目录外的源码或资料时，显式追加 `--source-root <来源目录>`，可重复；当前和历史资源均检查实际文件及目录边界，该选项不放宽原型资源或追踪的同目录限制。保留既有 `FR-01`、`AC-01`、`Q1` 等编号及可点击来源，不能为通过检查删链接或改号。

`product_bundle.py --file <bundle.json>` 检查可选索引与证据；本次明确要求原型时追加 `--require-prototype`，缺失原型返回失败；纯 PRD 不要求 bundle，也不传该选项。bundle 当前追踪使用 `artifacts.tracking: {path,sha256}`；历史条目可为单文件对象或显式主文／追踪双对象数组。

### 上游能力与验证边界

目标不清时按需复用 Superpowers `brainstorming`，业务决定待澄清时使用 Matt Pocock `grilling`，术语由 `domain-modeling` 维护；只加载当前阶段需要的能力，不同时启动两个访谈流程。安装器会从固定官方提交补齐这三个必要 Skill，已有有效安装直接复用，不覆盖、不自动升级。前端设计、UI/UX、PDLC 等可选 Skill 不默认安装；普通文档生成不触发安装。按实际可见目录单独诊断：

```bash
python3 scripts/product_dependencies.py --skill-root /path/to/upstream/skills
```

可重复传目录；可选 PDLC 诊断追加 `--pdlc-root`。依赖内容身份与完整性不证明宿主已加载或模型已遵循流程。来源、安装与适配见[依赖说明](skills/project-docs-product/references/dependencies.md)。

结构检查证明编号、版本、确认记录、文件与资源关联；不证明业务语义、批准真实性或 JavaScript 行为。浏览器旅程、实际审图、模型内容评审及真人确认分别报告，示例与有限试验不能推导任意需求的成功率。

CI 执行确定性与无界面浏览器检查，明确标记模型行为未执行。发布前须在报告原执行环境运行 `python3 scripts/product_behavior_eval.py --release --report <模型观察报告.json> --artifacts <成品报告.json>`，要求两类报告同时通过当前身份、冻结输入与修订保留检查，并提供覆盖全部既有规则、引用实际成品的独立内容复核记录。单独结构通过或关键词齐全均不能放行发布。开发中仍可分别使用 `--report` 或 `--artifacts` 定向检查。普通 CI 实际执行 `.coveragerc` 声明的 Product 生产模块 90% 行覆盖率门槛；该数字不代表全仓覆盖率。缺报告返回 `uncovered`，陈旧或失败报告返回 `invalid`；普通测试的跳过不计为这两项通过。成品报告可显式提供同结构的 `prd`、`tracking` 文件引用，仍须独立阅读实际成品核对业务含义。详见[评测约定](skills/project-docs-product/references/evaluation.md)。

补充的[多轮回放与已知反例回归](scripts/fixtures/product-behavior/replay-closure/README.md)保留维修三轮原始输入及独立评审要点。生成者与评审资料分开，按轮释放；这组人工／模型回归不计入标准 13 案例发布门槛。

## 能力与边界

[四方职责与完整能力归属](docs/engineering-ownership.md)：Product独占正式PRD及UI产品设计，Engineering维护工程专项方法，Lifecycle协调跨阶段版本/证据与结果，显式选择Converge时由它独立负责工程执行。Engineering可单独交付方案，Converge局部任务无需先运行Product或Lifecycle；普通请求不依赖第三方PDLC。

研发接管与[显式修订/恢复](skills/project-docs-product/references/revision.md)支持主文、追踪及本地附件完整冻结，比较FR/AC差异并沿声明依赖失效关联证据，续接同一native工作项。远程资料需提供本地快照；不透明附件的内部外链须另外声明。保留失败记录与历史，旧成功不能完成新修订；真实Java、CI/CD、部署和效果仍按实际环境验收。

恢复核对记录身份和物理位置，兼容已支持的旧native state原始/规范化摘要。POSIX本地writer支持进程退出后重放，不回收活动writer或未知旧锁；非POSIX强退、网络文件系统及断电持久性不由此认证。

| 能力 | 当前实现 |
|---|---|
| 产品需求与原型 | 多资料输入 PRD、轻量／拆分交付、既有页面增量与历史回归、共享状态交互原型、结构与浏览器证据；业务语义和人工批准另行核实 |
| 接口文档输入 | Java Spring MVC Controller、Feign Client；Python FastAPI 路由 |
| 接口文档内容 | 请求和响应字段、JSON 示例、源码可解析的枚举；未解析类型会明确标出 |
| 项目、功能与上手说明 | 服务对象、功能地图、业务规则、端到端链路、现状与改动、验证场景和风险；上手手册另含环境、运行、测试与排障入口 |
| 架构总览文档 | 系统全景图、核心流程图、模块边界、通信、数据、可观测性、扩展性及有依据的五维评估；跨系统关系复杂时补系统上下文图 |
| 架构图生成 | 源码上下文、候选清单、分型 IR v2、覆盖决策、验证及交付；项目／模块总览默认使用 draw.io |
| 其他图型 | C4、UML 时序、BPMN 可视子集、ERD 等已实现 profile；其余官方图型可编写引擎原生文件并验收 |
| 可用渲染引擎 | Mermaid、PlantUML、draw.io、Archify；按需求选择引擎和导出格式 |

源码行校验能证明引用位置存在，不能单独证明业务关系、运行时行为或图面质量。画图遵循[绘图规范](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/docs/DIAGRAM_STANDARD.md)，审图与交付使用[出图检查清单](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/skills/project-docs-diagram/references/diagram-checklist.md)。[能力审计](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/docs/RENDERER_CAPABILITY_AUDIT.md)区分官方引擎能力、本项目的自动生成能力与原生文件通道。

### 四个渲染引擎分别能画什么

下表将**官方引擎的图型范围**、**本项目有确定性转换器的 IR v2 图型**和**可编写原生文件的图型**分开。官方目录会更新；原生图只有在当前安装的官方 CLI 实际验收成功后，才能算本机可交付。`architecture-landscape` 是本项目的架构总览约定，不宣称符合 C4 标准。

| 引擎 | 官方原生图型举例 | 本项目 IR v2 自动转换 | 其他图型的交付方式 |
|---|---|---|---|
| [Mermaid](https://mermaid.js.org/intro/syntax-reference.html) | 流程／泳道、时序、类、状态、ER、甘特、旅程、思维导图、C4 等 | C4 上下文／容器／组件、基础 UML 时序、ERD | 编写 `.mmd`，经 Mermaid CLI 验证和导出；C4 语法在 Mermaid 官方仍标为实验性 |
| [PlantUML](https://plantuml.com/) | UML 时序、用例、类、活动、组件、部署、状态、Timing；还有 ER、甘特、思维导图、JSON／YAML 等 | C4 上下文／容器／组件、基础 UML 时序、ERD | 编写 `.puml`，经 PlantUML CLI 验证和导出；活动图中的泳道等采用官方原生语法 |
| [draw.io](https://www.drawio.com/docs/diagram-types/) | C4、UML 多种结构／行为图、流程／泳道、BPMN、ER、云与网络架构等；形状和模板可自由组合，没有封闭的图型全集 | 架构总览、C4 上下文／容器／组件、基础 UML 时序、BPMN **可视子集**、ERD | 编写可编辑 `.drawio`，经 draw.io Desktop CLI 验证和导出；BPMN 可视图不等于可执行 BPMN XML |
| [Archify](https://github.com/tt-a1i/archify/blob/208acba8d412335185b2056fedf54b3405df43fb/archify/schemas/README.md) | 3.2.0 的十种 typed 图：architecture、workflow、sequence、dataflow、lifecycle、erd、tree、class、timeline、waterfall | 暂无 IR v2 转换器；旧 IR v1 可转换为 architecture | 编写十种官方 typed JSON，经 Archify CLI 交付为交互 HTML，再按需导出 |

按官网目录细分，Mermaid 还包括用户旅程、饼图、象限、需求、用例、Git 图、时间线、ZenUML、Sankey、XY、Block、Packet、看板、Architecture、Radar、Event Modeling、Treemap、Venn、Ishikawa、Wardley、Cynefin、TreeView 等；完整且可能变化的清单以[官方语法目录](https://mermaid.js.org/intro/syntax-reference.html)为准。PlantUML 的 UML 图还包括对象图，其非 UML 图包括 EBNF、正则、网络图、Salt 界面图、ArchiMate、SDL、Ditaa、Chronology、WBS、IE／Chen ER 和图表等，详见[官方图型目录](https://plantuml.com/)。draw.io 是自由形状编辑器，除了上表还可绘制思维导图、甘特、看板、组织图、机架图等；其[官方示例目录](https://www.drawio.com/docs/diagram-types/)是示例集合，并非受限的类型清单。Archify 3.2.0 的十种 typed 图均已接入原生通道，包括 ERD、树、类图、时间线与耗时瀑布图；IR v2 转换器仍仅覆盖已有 profile。 3.2.0 新增的 `explainer` 已通过 `project-docs-overview` 接入，作为独立的一页文档模式；它不属于这十种图型，不传给原生图形脚本。

因此，“支持某种图”有两种用法：上表 IR v2 列可从本项目分型 IR 确定性转换；其他官方图型由 Skill 根据需求和证据编写原生图源，再用官方引擎验收。后者不是每种图都有独立的自动转换器。[完整差异与边界](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/docs/RENDERER_CAPABILITY_AUDIT.md)列出更多图型。

| 引擎 | 保留的图源／展示文件 | 本项目可请求的导出格式 |
|---|---|---|
| Mermaid | `.mmd` | SVG、PNG、PDF |
| PlantUML | `.puml` | SVG、PNG、PDF |
| draw.io | 可编辑 `.drawio` | SVG、PNG、JPG、PDF |
| Archify | typed JSON、交互 HTML | SVG、PNG、JPG、WebP、WebM、PDF |

HTML 是 Archify 的交互展示文件；其余三种引擎的 HTML 不是本项目当前的导出选项。PNG、JPG、PDF 等格式由所选引擎分别导出，不会先统一转成 SVG 再冒充目标格式。不支持的引擎与格式组合会报错。

### 一页说明（Archify explainer）

需要快速理解或分享项目时，可以要求“把项目用途、核心流程和边界做成一页说明”。`project-docs-overview` 会先核对代码与需求，再生成结论先行的交互 HTML：面板中可包含原生图、步骤、对比表、任务清单、图表与固定 Git 提交的代码引用。读者可切换四种样式和明暗主题，打开图的完整 Viewer。

交付保留可编辑的 `.archify.md`、相邻资源、HTML 和官方回执；[写作与命令规范](skills/project-docs-overview/references/explainer.md)及[可执行结构示例](skills/project-docs-overview/assets/project-explainer.archify.md)可供参考。官方 `finalize explainer` 默认检查文档与成品，不启动浏览器；可加 `--browser-check`，视觉与业务判断仍须另行核对。页面菜单支持 PNG/WebP/JPG 长图及打印 PDF；整页不走图形通道的 SVG/WebM 导出。未要求页面时仍生成原有 Markdown 文档。

## 安装与升级

从 0.4.x 升级时，在原仓库运行 `bash install.sh`。安装器会把本仓库拥有的 `understand-docs`、`understand-arch`、`understand-project` 及更早的旧名称链接迁移到 `project-docs` 集合，之后使用新名称调用；无关同名目录和链接会保留。新入口存在冲突时，安装器会在改动任何宿主链接之前退出。迁移后运行 `bash install.sh --doctor`，再刷新或重启宿主的 Skill 发现。

原有 `UNDERSTAND_PYTHON`、`UNDERSTAND_RENDERER_HOME`、各引擎 CLI 覆盖变量及共享引擎缓存路径继续有效。兼容脚本 `install-arch.sh` 将 Codex 的绘图安装转交 Diagram 官方安装器。完整集合使用 `install.sh`。

[install.sh](install.sh) 默认把统一入口和五个专用 Skill 软链接到 Codex 的 `~/.codex/skills` 和 Claude Code 的 `~/.claude/skills`，补齐三个必要第三方 Skill，并自动安装当前缺失的四个绘图引擎。本集合链接共用仓库文件，更新一次即可同步更新。安装前会检查所有目标路径及必要 Skill，保留无关目录和软链接；本仓库拥有的旧名称链接会迁移。`--uninstall` 只移除本仓库拥有的 Skill 链接，**不会删除**第三方 Skill 或共享引擎。[Claude Code 官方文档](https://code.claude.com/docs/en/skills#choose-where-skills-load)确认个人 Skill 目录与软链接可用；这里支持的是本地 Claude Code，会话之外的 Claude 云端环境不读取本机目录。

必要 Skill 先检查目标技能目录；Codex 还检查 `~/.agents/skills` 和其配置中启用的插件缓存，Claude Code 检查已启用、用户级插件的注册位置。不会把任意缓存或其他宿主的 Skill 当成已加载。已有入口/资源不完整、同名路径冲突或可见的多份内容不同时，停止并报告，不猜版本或覆盖。仅缺失项需要 Git 和网络：从[安装脚本声明的官方提交](scripts/install_product_dependencies.py)暂存所需 Skill 目录及许可、校验后安装，并记录 `.project-docs-source.json`。文件就绪不等于宿主已经加载或模型行为已验证。

新下载的依赖完整保存在技能根旁的 `.project-docs-upstreams`，通过不覆盖已有名称的软链接发布；已有安装不会搬迁。依赖下载/校验失败不发布，发布失败清理本轮新增依赖。集合链接阶段若随后失败，则返回失败并保留已就绪的共享依赖，重试直接复用；不为安装器增加跨工具全局事务。

| 安装命令 | 行为 |
|---|---|
| `bash install.sh` | Codex、Claude Code 均安装本集合，补齐三个必要 Skill 和全部缺失引擎 |
| `bash install.sh --engine drawio` | 两个宿主安装 Skill；只补齐 draw.io。`--engine` 可重复指定 |
| `bash install.sh --no-engines` | 安装本集合并补齐必要 Skill，记录“不要自动安装引擎”的选择 |
| `bash install.sh --host claude --engine mermaid` | 只为 Claude Code 安装 Skill，只补齐 Mermaid |
| `bash install.sh --host all` | 为全部八个宿主安装本集合并补齐必要 Skill；共用绘图引擎 |
| `bash install.sh --host opencode --no-engines` | 只为 OpenCode 安装本集合与必要 Skill，跳过绘图引擎 |
| `bash install.sh --doctor` | 只读检查 Skill 链接、必要第三方 Skill 和引擎；缺失返回非零，不安装 |
| `bash install.sh --update` | 快进更新当前跟踪分支，重新安装套件，更新官方 Diagram 和需要升级的渲染引擎 |
| `bash install.sh --update-deps` | 检查 Diagram 正式版、同步绘图 CLI 并补齐必要 Skill，沿用当前套件版本 |
| `bash install.sh --update --no-engines` | 更新本集合并补齐必要 Skill，保留原有引擎自动安装偏好 |
| `bash install.sh --uninstall --host all` | 移除本集合链接，保留第三方 Skill 和共享引擎 |

`--host` 接受 `codex`、`claude`、`zcode`、`dsh`、`gemini`、`grok`、`pi`、`opencode`、`both`、`all`。默认及 `both` 仍只管理 Codex、Claude Code；`all` 显式选择全部八个宿主。该选项适用于安装、升级、依赖同步、诊断和卸载；后续管理时使用与安装时相同的宿主选择。普通安装使用 `--no-engines` 后，后续画图时 Skill 也不会擅自补装；再次显式运行带 `--engine` 的安装命令可解除这一选择。已装好的引擎会复用，无需每次重新安装。

仓库已由 `skills-api-docs` 更名为 `skills-project-docs`。已有检出可在原目录更新远程地址，继续使用现有 Skill 链接：

```bash
git remote set-url origin https://github.com/ainiaa/skills-project-docs.git
```

### 宿主支持

2026-10-15 核对的官方加载规范如下。每个目标目录下软链接六个套件 Skill 目录，另由官方安装器提供 Diagram，形成 `<skill-name>/SKILL.md` 布局，解析到本仓库的 `skills/`；脚本、引用和模板仍从真实 Skill 目录解析。安装器不依赖宿主 CLI，也不安装或升级宿主软件。

| 宿主 / `--host` | 本安装器管理的用户级目录 | 官方规范与加载方式 |
|---|---|---|
| Codex / `codex` | `${CODEX_HOME:-~/.codex}/skills`（沿用现有安装位置） | [Codex Skills](https://developers.openai.com/codex/skills/)；自然语言或 `$project-docs` |
| Claude Code / `claude` | `${CLAUDE_HOME:-~/.claude}/skills` | [Claude Code Skills](https://code.claude.com/docs/en/skills)；自然语言或 `/project-docs` |
| ZCode / `zcode` | `~/.zcode/skills` | [ZCode Skill](https://zcode.z.ai/cn/docs/skill)；设置 → 技能中刷新并启用，支持 `$project-docs` |
| DeepSeek Harness / `dsh` | `${DSH_HOME:-~/.dsh}/skills` | [官方 Skills 子系统](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md)；一层目录包含 `SKILL.md`，由文件系统 provider 发现、`skill` 工具加载 |
| Gemini CLI / `gemini` | `${GEMINI_CLI_HOME:-~}/.gemini/skills` | [Gemini CLI Agent Skills](https://geminicli.com/docs/cli/skills/)；`/skills list` 检查，`/skills reload` 刷新，按宿主提示确认激活 |
| Grok Build / `grok` | `${GROK_HOME:-~/.grok}/skills` | [xAI 官方 Skills 指南](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/08-skills.md)；`grok inspect` 检查，支持 `/project-docs` |
| pi coding agent / `pi` | `${PI_CODING_AGENT_DIR:-~/.pi/agent}/skills` | [pi 官方 Skills 文档](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/skills.md)；新会话发现，支持 `/skill:project-docs` |
| OpenCode / `opencode` | `${XDG_CONFIG_HOME:-~/.config}/opencode/skills` | [OpenCode Agent Skills](https://opencode.ai/docs/skills/)；从 YAML `name`、`description` 建立目录，经原生 `skill` 工具加载 |

pi 原仓库 `badlogic/pi-mono` 已迁移到 `earendil-works/pi`，见[作者说明](https://mariozechner.at/posts/2026-04-08-ive-sold-out/)；`mariozechner/pi-coding-agent` 在本次核对时返回 404。Grok 适配对象是 [Grok Build](https://grok.com/build)，不涵盖第三方同名 `grok-cli` 或云端聊天的本机目录访问。

`GEMINI_CLI_HOME` 覆盖主目录基址，仍需追加 `.gemini/skills`，见 [Gemini 原生路径实现](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/utils/paths.ts)；`GROK_HOME` 直接覆盖 `.grok` 目录，见 [Grok 用户状态目录说明](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/22-permissions-and-safety.md)。DSH 的空白 `DSH_HOME` 按未设置处理，并展开 `~`、`~/`、`~\`，与[原生路径实现](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/util/home-paths/src/index.ts)一致。OpenCode 只采用绝对 `XDG_CONFIG_HOME`；相对值无效时回退到 `~/.config`，遵循 [XDG 规范](https://specifications.freedesktop.org/basedir/latest/)。升级、诊断、卸载须使用与安装时相同的环境变量。

多个宿主还支持 `.agents/skills` 等兼容路径；本安装器只管理上表目录，不扫描或清理其他来源。同名 Skill 可能被工作区、兼容目录或禁用配置遮蔽，应在宿主里核对实际来源。`--doctor` 汇总检查本集合的链接、可读且非空的 `SKILL.md`、非空版本文件、旧链接和所选引擎；某个引擎缺失后仍检查其余引擎与全部 Skill。诊断失败返回非零状态，**不证明**宿主已启用、发现或执行 Skill；安装、卸载后需刷新或新建会话。现有的权限、信任和激活确认仍由各宿主管理。

卸载按软链接的物理目标识别本仓库归属；即使源 Skill 目录已丢失，仍可清理本仓库拥有的失效链接。含软链接和 `..` 的路径按实际文件系统解析，不把指向其他目录的链接当成本仓库入口；无关目录和链接继续保留。

新增宿主已覆盖隔离目录中的安装、幂等、升级转发、诊断、卸载、旧名迁移、路径冲突和原生目录覆盖回归。2026-10-15 在临时用户目录中，用 Gemini CLI 0.64.0 的 `skills list`、Grok Build 1.0.52 的 `inspect --json` 和 pi 1.2.0 的原生加载器验证了安装后四个 Skill 均可见、卸载后均消失。

同日在 macOS arm64 补齐以下原生集成验收，均按“安装前无目标技能 → 安装并诊断 → 发现及加载四份正文 → 卸载后无目标技能”检查；正文逐字对照本仓库，且核对原生来源路径。三项测试通过，包含五轮独立安装／卸载生命周期和二十份正文加载：

| 宿主版本 | 实际验收入口 | 目录覆盖 |
| --- | --- | --- |
| ZCode Desktop 3.14.5 内置 CLI 0.16.9 | `skills list --json`、`skills inspect <name> --json`；无截断，卸载后加载明确失败 | `~/.zcode/skills` |
| DSH 0.2.0-rc.2 | 官方 Cordis 4.0.4 挂载 `dsh-skill` 和 `dsh-skill-filesystem`，实际调用 `ctx.skills.snapshot()`、`ctx.skills.get()`；目录完整，来源为 `user-dsh`，卸载后正文不可加载 | 默认目录、含空格及 `~/` 的 `DSH_HOME` |
| OpenCode 1.19.0 | `debug skill` 返回目录和完整正文，卸载后目录不再包含目标技能 | 默认目录、含空格的绝对 `XDG_CONFIG_HOME` |

验收未调用模型，DSH 验收范围是官方原生注册表／provider，未启动 Web UI 或模型工具链。所有验收使用临时 `HOME`、工作目录与配置／缓存目录；未改动真实用户配置。六个宿主的模型执行仍未验证；云端或远程沙箱也不保证能读取本机路径。

例如只管理 pi：

```bash
bash install.sh --host pi --no-engines
bash install.sh --doctor --host pi --no-engines
bash install.sh --update --host pi --no-engines
bash install.sh --update-deps --host pi --no-engines
bash install.sh --uninstall --host pi
```

通过源码检出安装时，使用 `bash install.sh --update --host <宿主>`，也可在当前宿主中说“使用 project-docs 更新本集合及依赖”，由 Skill 显式传入对应 `--host`。升级读取当前 Git 分支的跟踪上游，不自动切换分支；本地有未提交或未跟踪文件、处于 detached HEAD、未配置上游或无法快进时会停止，不自动暂存、重置或覆盖本地改动。仓库更新成功后，用新版安装器同步链接与依赖；若后续依赖步骤失败，会明确返回失败，并输出可直接执行的 `--update-deps` 重试命令，保留原 `--host`、引擎选择和带空格的仓库路径。

套件的六个入口随同一仓库更新，Diagram 随独立仓的正式发布更新。四个绘图 CLI 以 Diagram 发布版声明的最低版本为基线，保留下载校验。更新时保留相同或更高的稳定版本，无法识别版本则报错停止。新版准备成功后才切换受管入口，旧版本目录保留。macOS 的 draw.io 更新安装在共享管理目录，Linux 使用现有 apt 安装流程，可能需要系统权限。`*_OFFICIAL_CLI` 显式指定的工具保留原路径并提示由外部管理；管理目录中的自定义入口也不会被强行覆盖。PDLC、understand-anything 和 CodeGraph 属于按需使用的外部能力。

`--update`、`--update-deps` 均支持 `--engine mermaid` 等选项限定 CLI 范围；这两个命令中的 `--no-engines` 只跳过本次引擎同步，不改变原有自动安装偏好，仍补齐缺失的必要 Skill。已有第三方 Skill 不自动升级，即使其版本不同或未知也不替换；第三方升级另走其上游机制。普通生成任务不会在运行前自动联网升级。

`bash install.sh --doctor` 仅读取状态并使用临时文件检查：报告引擎实际版本及最低版本，核对 Node.js、Java、Graphviz（含 PlantUML `-testdot`）、Chrome/Chromium 和无桌面 Linux 的 Xvfb；Mermaid 还会实际生成临时 SVG 验证浏览器可用。缺失、版本过旧或检查失败均返回非零状态，doctor 不安装或升级依赖。Archify 从实际 CLI 对应的 `package.json` 读取版本，安装使用官方发行 ZIP 并校验 SHA-256。

### 渲染引擎要另外安装吗？

**通常不需要手动安装。**默认安装流程会检测并补齐四个引擎；也可用 `--engine` 只装实际需要的引擎。如果生成图时才发现缺少所选引擎，Skill 会保留图源并报告缺失；安装或更新引擎须遵守用户授权和宿主规则，并尊重 `--no-engines` 的选择。生成接口文档不需要绘图引擎。安装程序会使用本地已有命令，缺失时在用户目录安装固定版本或调用系统包管理器；无法完成时明确报错，不会假称导出成功。

| 选择的引擎 | 本机需要的程序 | 安装与运行条件 |
|---|---|---|
| Mermaid | `mmdc` | 自动准备 Node.js 22.13+，并安装 [Mermaid CLI](https://github.com/mermaid-js/mermaid-cli#installation) 12.0.0 |
| PlantUML | `plantuml` | 自动准备 Java 11+ 和 Graphviz `dot`，并下载校验 [PlantUML](https://plantuml.com/download) 1.2026.9 |
| draw.io | `drawio` | macOS 自动下载并校验 [draw.io Desktop](https://github.com/jgraph/drawio-desktop/releases) 32.5.5 通用版 DMG，安装在用户目录；x86-64 的 apt 系 Linux 使用校验过的 32.5.5 安装包，并准备无桌面环境导出所需的 Xvfb |
| Archify | `archify` | 自动准备 Node.js 18+、Chrome/Chromium，并安装校验 [Archify](https://github.com/tt-a1i/archify/releases/tag/v3.2.0) 3.2.0 |

Node.js 缺失或低于引擎要求时，自动安装回退版本为 **24.22.0 LTS**，下载后校验官方 SHA-256；已满足要求的外部 Node.js 继续复用，加载受管运行时时也保留 PATH 中同版或更高的稳定版本。

安装与内部 CLI 要求 **Python 3.11 或更新版本**；解析 Java 源码还需要 JDK 11 或更新版本。macOS 自动安装 Chrome／Java／Graphviz 需要 Homebrew；Linux 的系统包安装需要 apt 与相应权限。系统缺少这些条件、下载校验失败或格式不可用时会明确报错，不会悄悄换用其他引擎或格式。手动指定 CLI 路径的开发者可查看[Skill 入口说明](#文档)。

## 使用 Project Docs API

打开目标项目，在上表任一宿主中描述要生成的文档即可。例如：

```text
使用 $project-docs-api 为当前项目生成完整 API 文档，包含请求、响应、枚举说明、Postman 集合和 cURL 示例。
使用 $project-docs-api 只生成 OrderController 的 createOrder 接口文档。
使用 $project-docs-api 为这个 FastAPI 项目生成接口文档。
```

Skill 会定位源码并运行生成器；完整交付物包括 Markdown、Postman Collection 和 cURL 示例。若一个方法对应多个路由，它会明确选择具体 HTTP 方法与路径；若 DTO 来自另一个源码根或 JAR，则需要能访问该依赖。无法从源码确定的类型或示例值会标出，不会猜造真实请求。已有 CodeGraph 或 tree-sitter 可辅助定位，字段与枚举仍由源码解析。手动 CLI 参数保留在 [Project Docs API Skill](skills/project-docs-api/SKILL.md) 中，普通使用无需填写源码路径和命令参数。

## 使用 Project Docs Overview

在目标项目中描述读者和范围即可。Skill 根据[项目总览模板](skills/project-docs-overview/assets/project-overview.md)、[功能说明模板](skills/project-docs-overview/assets/feature-description.md)、[架构总览模板](skills/project-docs-overview/assets/architecture-overview.md)或[开发者上手手册模板](skills/project-docs-overview/assets/developer-guide.md)起稿，核对需求资料、代码、测试与实际命令，再生成带来源的 Markdown。默认保留所选模板的二级章节及顺序，资料不足的地方明确标为待确认；只有用户要求其他框架时才调整。架构总览吸收 PDLC 的系统全景、通信、数据、可观测性、扩展性与改进建议结构，并要求系统全景图和核心流程图；跨系统关系复杂时再补系统上下文图。图可嵌入本地图片并链接可编辑图源，或在支持 Mermaid 的交付环境中嵌入经过渲染检查的源码。评分需要逐项依据，缺少运行资料时写待评估。开发者手册包含从入口到关键规则与复杂模块的推荐阅读路线。默认写到目标仓库之外，除非明确要求更新仓库文档或发布到飞书。按研发阶段（含泛指“PDLC 阶段”）产出时使用本集合的[自有工程方法](skills/project-docs-engineering/SKILL.md)；只有明确选择第三方 PDLC 项目或命令时才进入[可选交接](skills/project-docs-product/references/pdlc.md)。

```text
使用 $project-docs-overview 为这个项目写一份给新同事看的介绍：业务目标、主要功能、端到端链路和模块职责。
使用 $project-docs-overview 说明退款功能的现状、判据表、改动点、验证场景与风险。
使用 $project-docs-overview 为新开发者生成上手手册，写明环境、启动、测试、文档索引和常见问题。
使用 $project-docs-overview 为这个系统写架构总览文档，包含系统全景架构图、核心流程图，以及模块边界、通信、数据与架构风险。
使用 $project-docs-overview 根据代码和最新 PRD 更新已有的项目介绍，保留人工补充内容。
```

只有源码时可以说明实际实现，不能从代码猜测产品决策、工期或上线状态；缺失口径会列为待确认。上手手册只列项目实际支持的命令，不假设存在 PDLC 的 `make status` 等入口。复杂链路可配图，接口字段细节继续交给 `project-docs-api`。架构总览交付时，Markdown、导出图片、可编辑图源与图形证据放在同一交付目录及其子目录内并使用相对链接；校验命令加 `--check-diagrams`，会调用已安装的官方引擎实际渲染 Mermaid 和链接的图源，并检查图片内容及路径。传入 `--source` 时，原生图需保留同目录的 v2 `diagram.evidence.json`；IR `deliver` 图需保留含 `manifest.json` 的完整 bundle。图与源码所表达的业务关系仍需人工复核。

写作前可用 [`project_doc_context.py`](scripts/project_doc_context.py) 按文件、符号或业务词提取聚焦上下文；它只引用已核实为新鲜的 understand-anything 图谱，过期图谱会被排除。更新已有文档时，[`project_doc_impact.py`](scripts/project_doc_impact.py) 根据文档记录的源码版本和引用，列出直接受影响章节及仍需人工检查的未映射文件。交付前以 `--source <目标仓库>` 运行 [`validate_project_doc.py`](scripts/validate_project_doc.py)，检查章节、版本、每章来源和本地来源行号；架构模式还检查必备图及本地图片路径，并要求五维评估完整、给分时逐项提供来源。业务解释与图示语义仍需人工核对。

## 使用 Project Docs Diagram

[Project Docs Diagram](https://github.com/ainiaa/skills-project-docs-diagram) 发布和管理唯一的绘图入口 `project-docs-diagram`。只需要出图时，按独立仓安装说明运行官方 Diagram 安装器。

Project Docs 的 Git 和 npm 安装入口都会检查 Diagram 的最新正式发布。缺失时安装，已有最新版时复用，旧版先校验发布清单再更新。项目级和全局套件安装均使用宿主的用户级 Diagram。安装会检查当前项目内的旧绘图入口，将可识别的旧副本移出 Skill 扫描范围并保存备份。有未确认来源或本地修改的项目级副本时，安装会报告冲突。卸载 Project Docs 会保留 Diagram。项目内的图源和回执可以继续使用。

从已安装的 Skill 路径运行时，Project Docs 按该宿主查找 Diagram。从共享源码直接运行时，可用 `PROJECT_DOCS_HOST=opencode python3 scripts/diagram_dependency.py --runtime` 核对 OpenCode 实际使用的安装路径。`PROJECT_DOCS_HOST` 与 `install.sh --host` 使用同一宿主名称。

在 Codex 或 Claude Code 中说“根据代码生成架构图”即可开始。Skill 按用途选图型和引擎，再按[绘图规范](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/docs/DIAGRAM_STANDARD.md)规划整图。明确要求 C4、流程图、泳道图、时序图或其他图型时，会采用对应记法。

可以直接说目标，也可以显式触发 Skill 并指定引擎、图型、导出格式。下列示例使用 Codex 的 `$project-docs-diagram`；在 Claude Code 中将其写作 `/project-docs-diagram`：

```text
根据这个项目的代码生成架构图，导出 PNG。
使用 $project-docs-diagram 为 FA 模块画 draw.io 架构总览，并给复杂链路配细节图，导出 PNG。
使用 $project-docs-diagram 根据订单调用链画 PlantUML 时序图，保留 .puml，导出 PDF。
使用 $project-docs-diagram 根据状态转换画 Mermaid 状态图，保留 .mmd，导出 SVG。
使用 $project-docs-diagram 根据审批流程画 Archify workflow，保留 JSON 和交互 HTML，导出 WebP。
使用 $project-docs-diagram 根据代码画 Archify class 和 tree，根据数据库定义画 Archify erd。
使用 $project-docs-diagram 根据事件日志画 Archify timeline，根据 Trace 耗时画 Archify waterfall，保留时间与单位来源。
```

未指定引擎时，Skill 先按问题选图型，再选能表达该图型的引擎；项目／模块架构总览默认用 draw.io。明确指定引擎或导出格式时按要求执行；不支持的组合会报告错误。以上 Mermaid 状态图和 Archify workflow 走**官方原生图源通道**，不是 IR v2 转换。

Skill 会读取源码和可用的 CodeGraph 信息，选择合适的图型，生成可编辑图源，调用已安装的官方引擎导出指定格式，再核对源码证据与实际成图。已实现的图型使用[分型 IR v2](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/skills/project-docs-diagram/references/diagram-view-ir.md)；其他官方图型使用引擎原生文件和[证据清单](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/skills/project-docs-diagram/references/native-diagrams.md)。用户无需手写 IR、JSON 或执行 Python 命令。需要绕过 Codex 手动调用脚本时，参阅 [Project Docs Diagram Skill](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/skills/project-docs-diagram/SKILL.md) 中的命令行流程。

### 引擎如何参与生成

1. **发现与取证**：Skill 扫描仓库，并在已有且新鲜的 CodeGraph 索引可用时，借助它定位类、路由和调用关系；架构总览还会逐项核对候选模块与依赖。引擎本身不理解项目代码。
2. **生成图源**：已实现的图型由本项目将分型 IR 转换为 `.mmd`、`.puml` 或 `.drawio`；旧 IR v1 可转换为 Archify architecture JSON。其余图型由 Skill 编写对应引擎的原生语法或 typed JSON。
3. **调用官方引擎**：Mermaid、PlantUML、draw.io 解析各自图源并导出所需格式；Archify 验证 typed JSON，先生成交互 HTML，再由官方查看器导出图片和 WebM，或由浏览器打印 PDF。Skill 不把一个引擎的图偷偷交给另一个引擎处理。
4. **核查与交付**：源码图核对引用位置；架构总览连同声明的细节图一起交付。引擎通过只证明图源可解析、文件可导出；业务解释和图面效果仍需审阅。

证据清单的 `claimCoverage: complete` 表示图中材料已逐项关联源码，`claimSemantics: not_proven` 则表示业务解释仍需复核。旧[架构 IR v1](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/skills/project-docs-diagram/references/architecture-ir.md)继续兼容。

## 文档

- [Project Docs 统一入口](skills/project-docs/SKILL.md)
- [Project Docs Product Skill](skills/project-docs-product/SKILL.md) · [PRD 模板](skills/project-docs-product/assets/prd-reader-template.md) · [原型规范](skills/project-docs-product/references/prototype.md)
- [Project Docs API Skill](skills/project-docs-api/SKILL.md) · [API Document IR](references/api-document-ir.md)
- [Project Docs Diagram Skill](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/skills/project-docs-diagram/SKILL.md) · [绘图规范](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/docs/DIAGRAM_STANDARD.md) · [出图检查清单](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/skills/project-docs-diagram/references/diagram-checklist.md)
- [Project Docs Overview Skill](skills/project-docs-overview/SKILL.md)
- [渲染引擎能力审计](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/docs/RENDERER_CAPABILITY_AUDIT.md) · [draw.io 模板取舍](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/docs/ARCHITECTURE_TEMPLATE_RESEARCH.md)
- [变更日志](CHANGELOG.md)

## 开发与验证

通过 `python3 scripts/install_diagram_skill.py --host codex` 安装当前最新正式版 Diagram，套件验收使用该独立安装。绘图引擎可以通过 `python3 scripts/install_renderers.py` 交给 Diagram 管理。

修改运行脚本、资料或 Skill 后，运行 `python3 scripts/build_npx_bundles.py` 更新六份安装快照，使用 `--check` 核对。套件里的入口说明以 `GUIDE.md` 打包。绘图脚本和规范从独立 Diagram 安装读取。新增套件资源需纳入 Git 跟踪后再生成快照。

`npx skills add --skill <名称>` 复制所选 Skill 目录，因此单独安装的入口各自携带其运行文件。整套使用时，源码检出运行 `bash install.sh --host <宿主>`，各入口通过软链接复用同一检出的脚本和资料。

Product 与 Lifecycle 的 Python 覆盖率使用[统一检查命令](docs/00_standards/test-commands.yml)中的 `coverage`，与 CI 共用 90% 门槛。执行前准备 `pytest-cov` 和产品 Markdown 解析依赖。

```bash
python3 -m unittest discover -s scripts -p 'test_*.py'
# 隔离目录中实际执行 skills CLI，不改用户的全局安装
PROJECT_DOCS_NPX_TEST=1 python3 -m unittest scripts.test_npx_install
# 产品运行时及退款真实无界面交互
node --test scripts/test_product_runtime.mjs scripts/test_product_browser.mjs
```

默认回归不启动 draw.io 桌面应用：相关真实验收须显式设置 `PROJECT_DOCS_DESKTOP_TESTS=1`，仅安装软件或配置 `DRAWIO_OFFICIAL_CLI` 不算启用。普通 CLI 回归使用隔离的假引擎。代理不得为了让测试全绿而自行开启桌面验收；本机确需运行时先获得用户明确同意，优先在隔离的无桌面 CI 中验收。CI 的 `diagram-renderers` 作业显式启用，跳过的本机验收不计为通过。

原生宿主验收默认跳过；准备好对应的官方运行时后，显式指定路径再运行：

```bash
ZCODE_NATIVE_CLI=/Applications/ZCode.app/Contents/Resources/glm/zcode.cjs \
DSH_NATIVE_MODULES=/absolute/path/to/dsh/node_modules \
OPENCODE_NATIVE_CLI=/absolute/path/to/opencode \
python3 -m unittest discover -s scripts -p test_native_hosts.py -v
```

可只设置某一个变量来验收该宿主。`ZCODE_NATIVE_CLI` 指向随 ZCode Desktop 提供的 JS 入口，需要 Node.js；`DSH_NATIVE_MODULES` 指向官方 `@deepseek-ai/dsh` 安装的 `node_modules`，其中包含 Cordis、技能注册表与文件系统 provider；`OPENCODE_NATIVE_CLI` 指向可执行的 OpenCode。测试不下载或安装宿主软件；显式提供的路径不可用、原生返回异常或正文不匹配时测试失败。测试只使用临时用户目录与空工作目录，不携带当前环境中的宿主配置、模型密钥或项目插件；卸载后再次检查原生加载器。

修改版本或用户可见行为时，同步更新 `VERSION` 和 `CHANGELOG.md`。修改 Skill 入口时，使用 Codex `skill-creator` 的 `quick_validate.py` 校验元数据与目录结构。真实引擎的可用性及图像质量需要对应 CLI 和成品检查；单元测试不替代这两项验收。

## 参考与鸣谢

感谢以下项目和实践。列出它们是说明能力来源与启发，并不表示这些项目为本仓库的生成结果背书。

- **API Savior IDEA 插件**：启发了接口文档的 RESTful 版式与字段呈现方式；本仓库实现的是独立的源码解析和命令行生成流程。
- [Mermaid](https://mermaid.js.org/)、[PlantUML](https://plantuml.com/) 与 [draw.io](https://www.drawio.com/)：提供图形语法、编辑器与实际渲染工具。
- [Archify](https://github.com/tt-a1i/archify)：提供 typed 图型及官方交付与导出能力。
- [CodeGraph](https://www.npmjs.com/package/@colbymchenry/codegraph) 与 [tree-sitter](https://tree-sitter.github.io/tree-sitter/)：提供可选的代码定位能力。
- [Converge Suite](https://github.com/ainiaa/skills-convergent-delivery)：本 README 的信息组织方式参考了该项目。

## 许可与反馈

[Apache License 2.0](LICENSE) · [GitHub Issues](https://github.com/ainiaa/skills-project-docs/issues)

### 生命周期首个切片

生命周期支持业务有 AI 或无 AI 的组织，沿用已有身份和唯一正式 PRD。按授权推进研发与验证，分开记录测试、UAT、发布授权、部署、冒烟和业务效果。追踪工具提供本地依赖版本检查、影响传播及单写者安全更新；不承担外部审批、权限或平台状态管理。

使用与隔离演练见 [生命周期验证说明](skills/project-docs-lifecycle/references/validation.md)。完整 25 实体模型、真实工单/审批/部署适配尚未实现；第三方 PDLC 仅保留显式兼容交接，不作为自有主路径的建设前置。未指定平台时不自动安装新系统。

## 产品发现与原生研发交接

Product 支持按需[产品发现与投入决定](skills/project-docs-product/references/discovery.md)，已明确需求跳过发现。选择联动时按[自有接管约定](skills/project-docs-product/references/engineering.md)显式绑定同一正式PRD到Converge原生工作项；第三方PDLC仅可选人工交接，不再依赖定制补丁。按[工程测试证据](skills/project-docs-lifecycle/references/engineering-evidence.md)关联原始回执，不把测试通过当作业务批准、实际部署或效果达成。

Project Docs 与 Converge 可分别使用、验证和发布。用户可显式选择 native-v1 交接。按需读取[工程方法](skills/project-docs-engineering/SKILL.md)；[38项能力盘点](docs/pdlc-capability-map.md)逐项列出承接、重叠和实际缺口。方法完备不等于真实项目自动化全部验收，迁入资料保留[第三方MIT版权](references/third-party-notices.md)。

原生完成档案支持[写前兼容预检与显式后继迭代](skills/project-docs-product/references/iterations.md)，旧任务不复活，下一轮沿同一业务身份建立新执行目标。Engineering资料冻结及演练见[交接示例](skills/project-docs-engineering/assets/examples/iteration-handoff/README.md)。

套件收口见[真实任务与角色交接验收](docs/suite-acceptance.md)和[协调发布、兼容升级及回退](docs/suite-release.md)。本地机制、真实模型、真人岗位及生产验收分别记录；当前未执行发布。
