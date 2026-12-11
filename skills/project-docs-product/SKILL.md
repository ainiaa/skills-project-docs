---
name: project-docs-product
description: Explore product opportunities and investment decisions; clarify business requirements; create, revise, or review PRDs; and deliver clickable HTML prototypes when requested. Work from research, conversations, business materials, or changes to existing systems. Use project-docs-overview for documentation of the current project.
---

# Project Docs Product

Turn business questions into reviewable product requirements, PRD revisions, or requirement reviews, with clickable HTML prototypes when requested. Work from conversations, meeting notes, business materials, and existing systems while keeping business decisions, source evidence, and acceptance criteria traceable.

[中文文档 / Chinese documentation](https://github.com/ainiaa/skills-project-docs/blob/main/README.zh-CN.md)

若当前 Skill 目录下存在 `.bundle` 且其 `../../` 不是本集合的 Git 检出，先读取 `.bundle/skills/project-docs-product/GUIDE.md` 并以该目录为 Skill 真实目录；其中的共享脚本、资料和其他 Skill 均来自同一快照。通过 `npx skills update <已安装的本集合 Skill 名称>` 更新此类安装，按实际作用域加 `-g` 或 `-p`；不运行快照内依赖 Git 检出的更新命令。 帮助产品与业务人员把问题变成可评审、可交接的需求。按[读者与用途约定](.bundle/references/audience.md)选择单主文或独立角色稿，共用需求身份、产品版本、规则与 FR/AC。按 [产品工作流](references/workflow.md) 组合 Superpowers `brainstorming`、Matt Pocock `grilling` 和 `domain-modeling`；先确定当前阶段，只加载该阶段需要的能力，不能同时运行两个访谈主持流程。

先按[工作流的任务路径](references/workflow.md#按需选择阶段)区分评审、整理/修订与探索，再用[生成前澄清](references/workflow.md#生成前澄清与未决分类)确定本轮是先提问、索取基线，还是可以动笔。先解析本 Skill 的真实目录，脚本位于 `../../scripts/`。仅在调用上游能力前按[依赖与适配](references/dependencies.md)核查可用性；完整探索须具备所需依赖，缺失时说明受影响部分。

**先澄清再读模板。** “仅交付 PRD”限定交付物，关键口径仍需先问。若只给出“最多多少字”，又没有明确计数约定，先问表情等字符如何计数，即便长度上限已决定。未定的阈值也先问。收到答复或明确的带未决项出稿授权后再创建 PRD。口径齐全就直接整理。

## 交付选择

先读[资料条件与产品质量](references/input-and-quality.md)，按源码、截图/设计、文档/口述或新产品资料开始；无源码仍交付完整业务规格，分别说明证据与交付用途。读取已有文档时先按工作流核对读取完整性：正文、表格、评论标注及回复共同构成来源，未读到的部分明确留缺口。不能把正文读取成功当作来源完整，也不能为通过校验改编号或移除可点击来源链接。
写作、修订和评审使用[通用 PRD 规范](references/reading-and-change.md)。涉及专业规则时，按[专业领域索引](references/domains/README.md)读取本次实际影响且已启用的领域规范，核实项目口径并沿同一需求及 FR/AC 追溯。

- PRD评审：按[PRD评审](references/workflow.md#prd评审)给结论和独立意见。口径冲突且无优先依据时，直接问用户以哪个为准。保持原稿只读。
- 原型：UI交互与视觉设计按需读[UI设计](references/ui-design.md)，沿同一PRD维护四态与视觉决定，技术实现交Engineering。用户要求出原型，或将原型范围限定为仅验证某个交互（例如比较两个操作后的状态反馈），先读[原型交付规范](references/prototype.md)。后者走局部交互验证，关键状态未定时先澄清，列出未覆盖范围。完整原型默认覆盖本期完整用户任务，先写流程覆盖表，再交付共享模拟数据的可编辑 HTML、旅程验收和截图。
- 独立角色 PRD：用户要求分角色，或接收者需独立完成岗位任务时，按[共用追踪约定](references/prd-delivery.md#独立角色-prd按需)生成相关稿件和追踪基线。按[业务 PRD 规范](references/business-prd.md)或[产研 PRD 规范](references/product-engineering-prd.md)写各稿，用户给出的角色规范优先。逐角色只读本稿走查。验收交接用 Bundle 的 `--require-handoff`，可关联另行授权的工程设计。
- 普通需求：默认用[面向读者的 PRD 模板](assets/prd-reader-template.md)交付 `prd.md`，按[写作与修订基线](references/workflow.md#写作与修订基线)确定主干。简单增量用短文。主文与追踪按[通用规范](references/reading-and-change.md#轻量需求与拆分选择)处理。HTML 阅读版复用同一主文，静态说明页使用 Overview 的 explainer。
- 已有系统改造：先读[增量设计与业务闭环](references/brownfield-delivery.md)，按 Overview 取证核实现有页面、组件和端到端对象链；在原页面上标新增变化，集中列变更清单，复杂业务仍以场景处理为主干；仅沿本次数据及职责边界核对准备、固定、保存和使用，不把外围系统风险自动变成需求。源码是现状依据，不替业务作决策；无页面基线仍画目标任务，明确未核实的原页面边界。
- 业务图按 PRD 和业务资料绘制，使用当前宿主的 Diagram。直接从 Git 源码校验图元追踪或回执时，用 `PROJECT_DOCS_HOST` 指定当前宿主，取值与安装器的 `--host` 一致。[Diagram 原生图规范](https://github.com/ainiaa/skills-project-docs-diagram/blob/main/skills/project-docs-diagram/references/native-diagrams.md)
- 显式选择Converge接管已确认PRD时：读取[自有接管](references/engineering.md)，显式绑定Converge原生工作项；预检及完结后接续见[迭代交接](references/iterations.md)。明确选择第三方时才读[可选PDLC交接](references/pdlc.md)，普通PRD不自动进入研发。

未指定目录时，在被分析仓库外创建本次需求交付目录。统一使用业务语言；术语表只放定义，规则、决策和未决问题放 PRD，重要 ADR 按上游条件按需创建。不要把示例或原型模拟值当作真实业务事实。

## 检查与交付

开始前按[阶段执行检查点](.bundle/skills/project-docs-lifecycle/references/quality-and-trace.md#执行检查点)确定本期适用的详细检查项。新任务机器验收用 `checkpoint` 冻结 `--target`，项目检查绑定冻结输入，独立复核与旅程沿用原验证要求。

项目已有交付格式时，沿用该格式及其校验。独立交付先[把原始来源放入交付目录](references/prd-delivery.md#来源与资源校验)，再链接与校验。适用时按[结构声明模板](assets/prd-template.md)和[专项交付约定](references/prd-delivery.md)核对稿件、追踪和适用的原型与配图回执。修订前与交付前执行[需求保留与恢复走读](references/workflow.md#需求保留与恢复走读)。

生成、修订或评审交付前逐项过[PRD 检查清单](references/prd-checklist.md)，按[内容走读](references/workflow.md#内容走读执行与评审留痕)记录实际证据。修正后复走相关场景，定稿或大改按需给要点覆盖。产品确认和授权边界按[工作流](references/workflow.md#验证与交付)执行。
