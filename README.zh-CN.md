# memBrain

[English](README.md) | 简体中文

memBrain 让 Claude Code、Codex 和其他受支持的 Agent 在你自己的电脑上共用一份记忆：它把你说的话和助手的建议分开保存，能显示一条笔记来自哪些消息，并让你查看和删除它保存的内容。

![memBrain 记忆页面演示（虚构数据）：3D 展示模式，然后是记忆图谱、选中一条笔记，以及打开到这条笔记并显示其来源消息的页面](.github/assets/demo.gif)

*真实的记忆页面，使用通过插件钩子录入的虚构数据；一段录屏，部分加速，指针为后期绘制。脑形外壳和发光是装饰，流动的光是模拟的，不代表 Agent 的活动（[演示说明](.github/assets/README.md)）。*

**在 Claude Code 中试用**（[Codex 和其他宿主](#claude-code-plugin)）。先安装 [uv](https://docs.astral.sh/uv/)，然后运行：

```sh
claude plugin install membrain --marketplace chriswu727/membrain
```

然后开启一个新会话。插件会在后台安装运行时和数据库，随后一次性下载本地嵌入模型（约 135 MB）。运行时就绪之前发送的消息不会保存（[首次运行](#what-is-and-is-not-verified)）。

**有何不同**

- **Claude Code 和 Codex 共用一份本地记忆**：两者使用你电脑上的同一个嵌入式数据库，无需云账号、无需 API key。memBrain 不运行自己的语言模型；它唯一的模型是一个小型本地嵌入模型，用来按语义找到消息。
- **你的话和助手的话分开保存**：自动召回默认不带上助手以前的回复，除非你问起。
- **能看到一条记忆依据的是什么**：本地记忆页面（`membrain plugin ui`）会显示一条笔记来自哪些消息、替换了哪条笔记。
- **可以在页面上删除，也可以让 Agent 忘掉它**，两种方式都会告诉你哪些内容会一并带走，例如 Agent 的回复和依据这条消息的笔记。

<a id="what-is-and-is-not-verified"></a>

**哪些已验证、哪些尚未验证**

- **首次运行。** 早期版本在一次由驱动程序扮演 Claude Code 的 Linux 沙盒测试中测得：网络较快时约 70 秒后记忆工具开始给出结果，20 Mbit/s 时约 90 秒；期间输入的消息排队后得以保存，Claude 被告知了此前有几条没有保存（[记录](evaluations/first-run-fix-2026-11-19.md)）。
- **在真实宿主上安装。** 在 Linux 上的真实 Claude Code 2.1.322 中，这条安装命令从空白配置开始顺利完成：第一轮说明记忆仍在安装，下一轮就用上了记忆，新会话也能据此回答（仅一次运行，且这台机器上已缓存了数据库引擎和依赖包；[记录](evaluations/forget-and-first-install-on-a-real-host-2026-11-21.md#3-the-documented-install-command-from-a-clean-seat)）。Codex、WorkBuddy 以及 macOS、Windows 上的文档安装方式尚未在真实宿主上运行过。
- **网络。** 插件安装和更新时需要联网，另外会一次性下载本地嵌入模型。除此之外在本地运行。Agent 收到的记忆内容会随对话一起发给它自己的模型服务。[网络审查](docs/reference.md#what-leaves-your-machine)覆盖的是早期 Linux 版本，当时同样会下载这个模型；当前版本尚未重新审查。
- **两个宿主。** 跨会话记忆已在每个宿主上分别验证；在 Claude Code 和 Codex 之间接续使用的情形尚未验证。
- **来源。** 在一次[真实宿主检查](evaluations/host-recheck-2026-11-19.md)中，用户请 Claude Code 展示自己是在哪里说的，它运行了打开页面上这条笔记的命令（仅一次运行）。页面还会把承诺、感受、心情触发和人格变更链接回它们依据的笔记或消息；边界目前没有保存来源。
- **删除。** 消息、笔记、承诺、感受和搜索结果都可以在页面上逐条删除；单个人格版本或人格修改建议目前还不能单独删除。
- **遗忘。** 在一次[真实宿主检查](evaluations/forget-and-first-install-on-a-real-host-2026-11-21.md#1-forget-what-i-told-you-now-forgets)中（五轮对话、一个模型），用户让 Claude Code 忘掉自己说过的 pnpm 偏好，它擦除了这条笔记、用户的那条消息和它自己的回复，memBrain 在下一个会话中也不再提供相关内容。Codex、WorkBuddy 和 CodeBuddy 提供同一个工具，但没有实际运行过；OpenClaw、AstrBot 和 Hermes 没有逐条遗忘。它擦除的是 memBrain 的记忆，不包括 Agent 已经写进你项目文件里的内容。
- **为什么不带上助手的回复。** 在此前的验收测试中，Agent 曾把自己以前的建议当作关于用户的事实复述。

**状态：发布前版本，尚无带标签的发布。** 行为验收（R4）在第七次尝试中以很小的优势通过，只用了一个经模拟的宿主模型，且是在更早的运行时上；发布门槛中的安装、测试、隐私和性能项仍未完成。详见[状态与验证](#status-and-verification)。

[Claude Code 插件](#claude-code-plugin) · [为什么选择 memBrain](#why-membrain) · [快速开始](#quickstart) · [Python 接入](#python-integration) · [记忆如何工作](#how-memory-works) · [状态与验证](#status-and-verification) · [完整参考](docs/reference.md)

<a id="brain-view"></a>

## 大脑视图

![memBrain 大脑视图：虚构记忆按类别分布，并与来源相连](.github/assets/brain-showcase.png)

*实际运行的大脑视图，使用虚构演示数据。运行 `membrain plugin ui`，选择“大脑”，再打开“展示”。光点代表记忆，连线代表已记录的关联；脑形和发光是示意装饰。*

预发布源码已包含支持旋转、缩放、点选、键盘列表及 2D 降级的 3D 观测台。在“大脑”中选择“记忆”或“养成图谱”，可以查看实际保存的人格版本与反馈、建议决策、带触发依据的模拟心情、关系设置、共同经历和承诺状态。只读的[养成图谱 API](docs/reference.md)遵守归属、敏感信息和删除规则。点击**展示模式**可进入整屏沉浸式 3D 全息大脑，展示皮层纤维、类似神经元的分支，以及沿图中记录关联传递的光脉冲。信号是模拟动画，不代表 agent 的实时活动；皮层外壳和投影光环属于装饰。动画可暂停，遵循减少动态效果设置，并在后台停止。上图是 2D 展示模式，即页面在没有 WebGL 时的视图。记忆图谱现已加入有限数量的真实断言版本、依据与派生关系、整合情节及成员关系、跨情节模式、带类型的关联和信念关系。3D 排布遵循这些已记录的连线，真实结构模式不再添加随机神经分支。已保存的工作状态版本、条目和待办事项现已映射，并显示经校验的依据连线、认知状态和过期标记；到期不代表完成。养成图谱现已包含完整熟悉度计数、有限数量的存储依据和真实重置记录。熟悉度汇总属于计算结果，并非额外的神经元；最终产品验收仍未完成。

<a id="claude-code-plugin"></a>

## 在 Claude Code 中使用

对你的 Agent 说：

> 安装 memBrain 插件：`claude plugin install membrain --marketplace chriswu727/membrain`

也可以在 Claude Code 会话中运行 `/plugin install membrain --marketplace chriswu727/membrain`。请先安装[uv](https://docs.astral.sh/uv/)；不需要 `uvx`，没有它时插件会改用 `uv tool run`。没有 uv 时插件无法运行，但会说明原因：每个会话开始时，Claude 会被告知找不到 uv，并被要求提醒你安装（已用模拟的 uv 命令检查，尚未在真实宿主上试过）。受支持的原生环境使用内置数据库，无需Docker、配置向导或额外的模型API key。Linux还需要兼容的系统库，当前预发布限制见上文。

从下一个会话开始，插件会：

- 在本地记录每条消息和 Claude 的最终回复；
- 让 Claude 为持久事实（健康限制、人物及其昵称、计划及是否已完成、它做过的承诺、偏好等）记下简短笔记，并在每个会话开始时注入这些笔记、近期待办和用户最近的消息；
- 在每次回复前召回相关的早期消息：按关键词和 Claude 整理时写下的检索线索匹配，本地嵌入模型安装后还会跨语言按语义匹配；
- 为 Claude 提供记忆工具，用于主动检索、记录简短笔记以及按用户要求删除。

随插件提供的宿主安装入口会下载固定到已验证完整 Git 提交的源码压缩包，不需要 Git 命令。需要自定义版本时，可在 shell 启动入口设置 `MEMBRAIN_PACKAGE`，或修改 MCP 配置中的 `--from` 参数。

第一个会话会在后台安装运行时和嵌入式 PostgreSQL 数据库；运行时能够运行后才开始记录。运行时就绪之前，会话开始时 Claude 会被告知记忆尚未就绪、就绪后会自动开始，以便告诉你（[措辞](docs/reference.md#when-the-runtime-cannot-run)）；uv 仍在安装时，钩子等待 uv 的锁最多 2 秒（uv 0.9.30 及以后版本），而不是一直等到 Claude Code 把它们停掉。在此之前发送的消息不会保留，避免 shell 将未经隐私过滤的原文写入队列；运行时看到的第一条消息会告诉 Claude 这次对话中有多少条更早的消息没有保留。运行时安装完成后，数据库服务启动期间或不可用时，消息经隐私过滤后写入本地队列；工具服务器会立即应答，在记忆就绪之前它的工具会说明 memBrain 仍在启动（[沙盒记录](evaluations/first-run-fix-2026-11-19.md)，2026-11-19，含修复前后）。2026-11-21 在真实 Claude Code 上，安装从空白配置开始完成：第一轮说明记忆仍在安装，下一轮就用上了记忆（[记录](evaluations/forget-and-first-install-on-a-real-host-2026-11-21.md#3-the-documented-install-command-from-a-clean-seat)；同一台机器上两次运行，没有单独检查队列）。

理解经历的是你正在用的 Agent。调用 `memory_consolidate` 时，它可以逐条对照最初的原文，把不同会话、不同语言中描述同一任务的经历关联起来。同一批消息里的多次变化可以一次整理。多个任务争用有限位置时，插件会参考过去的检索线索和不同阶段的原话，优先把可能相关的原文交给 Agent 核对。搜索命中一条时，最多可以找回 16 条明确关联的经历，或 8 条任务表述相同的经历。如果用户同时使用过几种工具，停用其中一种只影响被点名的工具。一次例外会单独标出。即使搜索只命中旧记录，也能提示后来出现的不同选择。重新采用过去的选择，需要后续两个不同会话的支持。你可以核对原文和日期。证据含糊、不完整或篇幅超出预算时，插件可能不展示推断。插件的本地嵌入模型只用来找到消息，不负责理解。缺少合适的检索线索时，仍可能找不到相关经历。

运行一次 `membrain plugin import`，可以把 Claude Code、Hermes 或 OpenClaw 已经记住的关于你的内容导入 memBrain（加 `--dry-run` 先预览；Codex 的记忆描述的是项目而不是你本人，只有加 `--all` 才会导入）。运行 `membrain plugin ui` 可打开本地记忆页面（支持中文和英文），查看和删除已记住的内容、核对每条笔记的来源，暂停记录，或下载便于迁移的记忆归档。`membrain plugin ui --note <id>` 会直接打开到某一条笔记，显示它取代了哪条笔记以及它来自哪些消息，每条消息都能打开所在的对话；当你请 Claude 给你看某条记忆从哪里来时，每个会话开头的笔记块会告诉它运行这个命令。在 2026-11-18 的真实宿主试验中，这个命令只写在技能说明里，宿主从未打开技能说明，还告诉用户无法展示那段对话；把这句话放进笔记块之后，宿主运行了这个命令，并告诉用户页面上显示了什么（[2026-11-19 的复查](evaluations/host-recheck-2026-11-19.md)，一次运行）。归档有[容量限制](docs/reference.md)；较大的记忆库可以使用[安装备份与恢复](architecture/desktop-recovery.md)。页面提供独立的人物和计划视图、原始消息来源，以及服务、索引和召回就绪状态；页面不提供记忆内容的文字输入：要添加或更正，直接告诉 Claude。运行 `membrain doctor` 可诊断启动、队列和磁盘问题，并获得具体恢复命令。memBrain 不需要自己的模型服务或 API key，由 Claude 完成理解和解释。记忆保存在你的用户数据目录（例如 Linux 上的 `~/.local/share/membrain`），由你的各个会话共享。记忆也由你的所有项目共享：每条消息都会记下其会话所在项目文件夹的名称（从不记录路径；git worktree 记为主仓库的名称），笔记的项目取自写下它所依据的消息；来自其他项目的笔记或消息送到会话时会标注该项目的名称（`in Tidepool`），区块装不下时最先让位。不会因为在哪里说过而隐藏任何内容。此项改动之前记录的消息没有项目，显示方式不变。这已在本地安装上通过钩子测试，钩子交给宿主的内容也已回放给宿主模型（Harbor 会话从 4 次回复中 4 次提到 Tidepool 的 SQLite，变为 4 次都用自己的 MySQL）；尚未在真实宿主会话中试过（[记录](evaluations/workspaces-2026-11-19.md)）。设计、验证和限制详见[插件模式](architecture/plugin-mode.md)。

其他 MCP 宿主可以添加一个 stdio 服务器，运行 `uvx --python 3.12 --from "membrain-ai[embedded,semantic] @ git+https://github.com/chriswu727/membrain" membrain plugin mcp`（没有安装 `uvx` 时，用 `uv tool run` 加相同参数）。这样可以使用记忆工具，但不会自动记录。

**Codex。** 同一个插件也可以在 OpenAI Codex 中使用：

```sh
codex plugin marketplace add chriswu727/memBrain
codex plugin add membrain@membrain
```

下次启动时 Codex 会请你审核插件的 hooks；请选择信任（也可以之后用 `/hooks` 信任），因为 Codex 不会运行未受信任的 hooks。之后 Codex 获得与 Claude Code 相同的笔记、历史、召回、记录和记忆工具，同一台电脑上两者共享同一份记忆。已在 Linux 上用 Codex CLI 0.165 配合模拟的模型 API 验证：在一个会话中告诉它的事实出现在了下一个会话的上下文里。尚未测量真实 Codex 模型下的回答质量。

**QQ、微信、Telegram 等平台上的聊天机器人。** [AstrBot 插件](integrations/astrbot/README.zh-CN.md)为每一个和 AstrBot 机器人聊天的人提供独立的长期记忆，适用于 AstrBot 支持的所有平台和模型服务（包括 DeepSeek）。一个人说过的话永远不会出现在给另一个人的回复里，群聊默认也与私聊分开保存。该插件已在 Windows 11 上的 AstrBot 4.29.3 中配合 DeepSeek、通过 AstrBot 自带的 WebChat 实际运行（两个用户互相隔离、跨对话召回、笔记与检索）；尚未通过 NapCat 接入 QQ 测试。

**任何可设置 `base_url` 的机器人（抖音和 B 站直播、NoneBot、Koishi、SillyTavern 等）。** [`membrain proxy`](integrations/openai-proxy/README.zh-CN.md) 是一个 OpenAI 兼容代理：把机器人的 `base_url` 从 DeepSeek 等模型服务改为指向它，每个人（通过请求的 `user` 字段或请求头区分）就有了自己的记忆。已在 Windows 11 上接入真实的 DeepSeek API 运行，流式和非流式回复都已验证；尚未配合具体的机器人项目运行。SillyTavern 等角色扮演前端可以用 `X-Membrain-Roleplay: <角色名>` 请求头，让每个角色的故事各有一份记忆，与这个人谈论自己真实生活的内容分开。

**WorkBuddy 和 CodeBuddy。** 同一个插件也可以安装到腾讯的 WorkBuddy 和 CodeBuddy。在 WorkBuddy 中打开 **Skills → Plugins → Add Marketplace**（WorkBuddy 5.9.3），添加插件市场 `https://raw.githubusercontent.com/chriswu727/memBrain/main/.codebuddy-plugin/marketplace.json`，然后安装 **membrain**；在 CodeBuddy Code 中运行 `codebuddy plugin marketplace add chriswu727/memBrain` 和 `codebuddy plugin install membrain@membrain`。由于这些宿主不会把最终回复传给 Stop hook，memBrain 会从会话记录中读取回复。该 hook 流程已在 Linux 上用模拟的 WorkBuddy hook 输入验证，并在 Windows 11 上通过 WorkBuddy 5.8.3 自带、也用来运行 hook 的 Git Bash 验证；尚未在 WorkBuddy 或 CodeBuddy 应用内实际运行。

**OpenClaw。** [OpenClaw 插件](integrations/openclaw/README.zh-CN.md)为 OpenClaw 助手在每个渠道上加入同一份记忆，与 OpenClaw 自带的记忆并行工作。Windows 11 上真实的 OpenClaw 2026.10.8 Gateway 已加载该插件，并在关闭 OpenClaw 自带记忆的情况下，配合 DeepSeek 在新会话中召回了之前的事实。

**Hermes Agent。** memBrain 也可以作为 Hermes Agent 的记忆后端。把它安装到 Hermes 的 Python 环境并选用：

```sh
uv pip install --python ~/.hermes/hermes-agent/.venv/bin/python 'membrain-ai[embedded,semantic] @ git+https://github.com/chriswu727/membrain'
hermes config set memory.provider membrain   # 或：hermes memory setup
```

之后 Hermes 会在每个会话开始时注入你的笔记和最近消息，在每次回复前加入相关的早期消息，记录每一轮对话，并获得 `membrain_note`、`membrain_search`、`membrain_pause` 和 `membrain_resume` 工具，以及用于报告最近的消息是否已进入记忆的 `membrain_recording_status`。Hermes 在 `USER.md` 中记下的关于你的内容会被导入，之后的写入也会同步为笔记；它的 `MEMORY.md`（环境信息）留在 Hermes 中。默认 Hermes 配置档与同一台电脑上的 Claude Code 共享记忆；其他配置档各自独立。来自 Hermes 消息网关的会话属于发消息的人：每个发送者有自己的记忆，群聊也单独分开，其他人看不到你的笔记。如果想让你自己的账号共用你的记忆，在 Hermes 主目录的 `membrain.json` 中把它们列为 `owner_ids`（例如 `["telegram:12345"]`）。该适配器已按 Hermes 的接口和真实 memBrain 服务测试，但尚未在真实的 Hermes 安装中运行过。

**基准测试。** 在 LoCoMo（1540 道题）上，走插件流程的 memBrain 答对 76.4%，把整段对话放进上下文为 81.4%，没有记忆为 2.4%；memBrain 给模型的上下文约为后者的七分之一。在相同的模型、评判和向量模型下运行的 Mem0 开源版得分 81.3%；开启可选的笔记提取后 memBrain 得分 78.4%，在留出的对话上两者没有明显差距（78.5% 和 80.3%，[报告](evaluations/mem0-and-extraction-2026-11-01.md)）。在没有用于调整召回的 7 段对话上，得分从调整前的 69.3% 提高到 76.2%（[报告](evaluations/locomo-2026-10-29.md)）。在 LongMemEval 的 30 题抽样上，它与把完整历史放进上下文打平（都答对 22 题），提示词 token 约为后者的二十分之一；薄弱点是询问助手自己之前说过什么的问题（[报告](evaluations/longmemeval-2026-10-29.md)）。在两个留出的、关于记住一个人生活的场景上（计划是否真的完成、相似的人名、即将发生的事、承诺、角色扮演），插件得分 18.5/22，Phase B 之前为 14.5，把完整历史放进提示词为 18（[报告](evaluations/v1-2026-10-29-phase-b.md)）。

<a id="stop-uninstall-remove"></a>

## 停止、卸载、删除

- **暂时停止：** `membrain plugin stop` 会停止服务及其数据库，你的记忆保留。插件会在你的 agent 下一条消息或下一个会话时再次启动它们。要让 memBrain 保持停止，请在 agent 中关闭插件（Claude Code：`claude plugin disable membrain@membrain`）；对于 Codex、WorkBuddy 和 OpenClaw，本仓库不知道有关闭开关，请在那里移除插件，记忆仍会保留。
- **查看电脑上有什么：** `membrain plugin status` 会列出记忆所在的文件夹及大小、清除记录（保存在它旁边）、uv 安装的程序、数据库引擎缓存、agent 存放插件的位置，以及正在运行的 memBrain 进程（Windows 上不列出）。
- **卸载但保留记忆：** `membrain plugin uninstall --keep-data` 会停止一切，并删除程序及其缓存。再次安装插件后，记忆会回来。
- **删除一切：** `membrain plugin uninstall` 还会删除你的记忆及其清除记录，删除前会先提出保存一份导出（`--export FILE`）。

两种方式都会要求你输入一个词确认（加 `--yes` 则不问）；只要还有 agent 会话打开着 memBrain 就会拒绝；也绝不会在 agent 会话中运行：agent 可以告诉你命令，但不能替你运行。memBrain 不会修改 agent 的设置；最后一步是 agent 自己的命令（Claude Code：`claude plugin uninstall membrain@membrain`），在你运行它之前，agent 的下一个会话会再次安装 memBrain。memBrain 无法删除：agent 自己的对话历史和记忆文件（Claude Code 放在 `~/.claude` 下，Codex 放在 `~/.codex` 下）、agent 写进你项目里的内容、uv 共享的下载缓存，以及 2026-11-19 之前的版本创建的 `~/.cache/Microsoft/DeveloperTools/.onnxruntime/`；命令会逐一指出它找到的这些位置。已在 Linux 沙盒中用插件真实的启动脚本、并通过本地服务上的测试检查（[记录](evaluations/lifecycle-2026-11-21.md)）。在真实 Claude Code 上只运行过按锁定版本的安装和 `membrain plugin stop`，没有运行 `membrain plugin uninstall`；没有在 macOS 或 Windows 上运行过，Claude Code 以外宿主的命令未经检查。

<a id="why-membrain"></a>

## 为什么选择 memBrain

- **可追溯，不改写。** 每条记忆都保留是谁说的、什么时候说的。召回的内容会标明是历史数据，模型能区分“你说过的话”和“它曾经的建议”。
- **本地、私有。** 一条命令即可在本机安装嵌入式数据库；无需 Docker、云账号或额外的模型 key，由你正在使用的宿主模型负责理解。memBrain 只在安装或更新自身时、以及一次性下载本地嵌入模型时对外连接；模型运行库 ONNX Runtime 默认会向 Microsoft 发送使用报告，memBrain 会把它关闭。召回的内容会随对话一起发给 Agent 使用的模型服务（[详情](docs/reference.md#what-leaves-your-machine)）。
- **不打扰宿主。** 钩子出错时直接放行：记忆不可用时，Agent 照常回复。运行时安装完成后，记录会先经过隐私过滤再排队，服务恢复后写入。
- **可审计的遗忘。** 删除会被登记，从旧备份恢复后也不会“复活”。
- **明确的记录控制。** 插件和聊天代理会在保存对话前识别 `Off the record: ...`、`请不要记录这一段：...` 等直接开头的指令，不依赖模型调用工具。识别范围有限，其他说法请使用暂停控件。`desktop chat` 和 `open_agent` 会话对单个会话分支应用同样的指令，并提供明确的 `/off-record` 和 `/on-record`。这项本地策略不覆盖直接 SDK 写入或直接构造的 `BrainRuntime`，也不会删除聊天宿主的历史。[适用范围与限制](docs/reference.md#chat-adapter-identity-compatibility)。
- **公开评测。** 评测结果（包括失败的）连同方法和成本一并公开。下面的伙伴相关功能已通过本地测试和浏览器检查，尚未进行付费行为评测。
- **始终是它自己、而且说得清原因的伙伴。** 带版本的人格设定，可在用户接受根据反复明确反馈提出的建议后成长，也可以回滚；用户表达过的感受作为证据保存，标明是用户说的还是推断的，从不打分；有记录触发原因、会回到基础心情、并标明是“模拟”的短时心情；以及关系记忆：共同时刻、推算出的熟悉程度、边界、做到和错过的承诺。每一层在上下文里各占一段，在记忆页上连同证据展示，可以单独删除或重置；重置后不会从旧对话里重新推算出来。修改的方式是直接告诉 Agent：记忆页没有编辑器。记忆页还有大脑视图和全屏展示模式。详见 [Phase C 设计](architecture/phase-c-design.md)。

<a id="desktop-setup"></a>
<a id="quickstart"></a>

## 快速开始

**为已有的 Agent 增加记忆：** 安装上面的 Claude Code 或 Codex 插件，批准其记忆工具和 hooks，然后正常聊天。不需要额外的模型 API key。运行时安装完成后，运行：

```sh
membrain plugin setup
```

命令会启动本地记忆并打开引导页面。页面区分“服务运行中”和“确实收到 Agent 消息”，本地嵌入模型下载失败时可重试，并说明如何在新会话中检查回忆。在首次运行时安装完成前发送的消息会跳过；依赖自动记录前，请先检查页面。这个页面用来查看：保存了什么、每条笔记来自哪里，以及删除任何内容，另有几个针对整个记忆的控制（暂停、导出、全部清除）。页面上没有文字输入：要添加或更正什么，直接告诉你的 Agent。并非每个宿主都能通过对话完成每种修改（Hermes 没有人格和遗忘工具，OpenClaw 没有遗忘工具，AstrBot 的遗忘命令会清除全部内容，OpenAI 兼容代理不写入任何内容）；见[各宿主能修改什么](docs/host-compatibility.md#what-the-user-can-change-by-talking)。在 Claude Code、Codex、WorkBuddy 和 CodeBuddy 上，让 Agent 忘掉某件事，一次工具调用就会把它清除：一条笔记会连同它取代的笔记和它出自的消息一起清除，但如果某条消息还支撑着另一条笔记，Agent 会指出这条消息并先问你；Agent 会被告知按日期列出的确切清除内容。这已在本地服务上通过钩子和工具服务器测试，并在真实 Claude Code 上的一次五轮检查中生效（[记录](evaluations/forget-and-first-install-on-a-real-host-2026-11-21.md#1-forget-what-i-told-you-now-forgets)，[详情](docs/reference.md#the-hosts-forget-tool)）；其他宿主没有运行过。在进行中的会话里，笔记更正和移除会在下一次回复前刷新已保存笔记的上下文；未变化的笔记不会重复注入。更正会被标明是更正：Agent 保存一条取代旧笔记的新笔记后，Agent 看到的笔记会注明被取代那条笔记的日期，但绝不复述它的内容；被当前笔记推翻的你的消息，在 Agent 收到的历史和召回消息里、在它的记忆搜索里，以及页面的搜索和对话里，都会标明“已被取代”；Agent 的记忆搜索会把匹配的当前笔记列在消息之前。在页面上，被更正的笔记会按从新到旧列出它取代的笔记，并把它出自的消息与被取代笔记所依据的消息分开列出，每条都注明所在的对话。删除当前笔记会同时删除它取代的笔记。这些内容每次都从存储的记录读取，所以删除一条笔记或一条消息，会把它从所有显示过的地方去掉。只有当 Agent 把更正保存为取代旧笔记的新笔记时，消息才会被标明；不会通过读消息文字来猜测某条消息是不是在更正另一条。这会更新 Agent 的上下文，但无法撤回宿主模型已经看到的文本。

**为没有插件的其他 MCP 宿主使用：** 安装 [uv](https://docs.astral.sh/uv/)，设置本地服务，然后[通过 MCP 连接](#mcp)：

```sh
uv tool install --python 3.12 'membrain-ai[embedded,semantic] @ https://github.com/chriswu727/membrain/archive/refs/heads/main.zip'
membrain desktop setup
```

设置不会询问任何模型或 API key。设置会创建一个持久大脑，并启动数据库、API 和后台任务处理器。在 macOS ARM64／x86_64、Windows x86_64 或 Linux ARM64／x86_64 上使用 Python 3.12 并安装 `embedded` 附加组件时，数据库使用嵌入式 PostgreSQL 16.15 和 pgvector 0.8.6，无需 Docker；其他环境下设置会使用 Docker Desktop（可用 `--database docker|embedded` 指定）。无需克隆仓库，也无需分别启动这些服务。如果终端找不到安装后的命令，请运行 `uv tool update-shell`，然后重新打开终端。

旧版内置数据库首次升级时，会先保存原引擎和冷备份，再修改数据库目录，因此需要额外的可用磁盘空间。数据库维护、应用初始化和恢复检查全部成功后，API 才会启动。采用新引擎后，旧版程序会拒绝该配置；请让已安装的工具和 MCP 配置使用相同的软件包来源。升级失败会阻止就绪，并保留现有数据和恢复文件。

**数据存储在本地，memBrain 不需要自己的模型服务。** 召回按关键词和宿主提供的线索匹配，本地嵌入模型安装后还会按语义匹配。理解和解释由宿主的 AI 完成。由 memBrain 自带模型驱动的后台学习已移除；在早期版本中配置过这种模型的安装仍可正常加载，并在没有它的情况下运行（见[参考文档](docs/reference.md#desktop-setup)）。

<a id="automatic-integration"></a>
<a id="python-integration"></a>

## Python 接入

内置聊天模式（`membrain desktop configure-chat`、`membrain desktop chat`）以及运行它的 Python 会话 SDK（`open_agent`、`BrainRuntime`）已移除：memBrain 通过本文介绍的插件、适配器、MCP 和代理接入智能体宿主，由宿主的 AI 回复（[详情](docs/reference.md#bundled-chat-and-python-sessions-removed)）。

Python、HTTP 和 TypeScript 客户端提供底层记忆操作（[底层接口](docs/reference.md#current-low-level-interfaces)）。TypeScript 客户端还提供[人格、感受、模拟心情、关系控制和真实记忆图接口](docs/reference.md#typescript-companion-controls-and-maps)，人格建议须由用户明确接受或拒绝。各接入方式提供的控制和仍未验证的原生宿主流程，见[宿主功能与验证范围](docs/host-compatibility.md)。

<a id="mcp"></a>

## 通过 MCP 连接

完成设置后，为 stdio MCP 宿主生成配置：

```sh
membrain desktop mcp-config
```

将生成的配置添加到宿主。桥接进程会启动或连接同一个本地服务，并提供记忆工具。

**MCP 当前为 `tools_only`。** 它不会捕获每一段对话、确认消息交付或接管上下文压缩。自动捕获和回复前回忆需要接入对话生命周期：使用上文的插件和适配器、[记忆代理](integrations/openai-proxy/README.zh-CN.md)或 Python 运行时。详见 [MCP 参考](docs/reference.md#mcp)。

<a id="how-memory-works"></a>

## 记忆如何工作

“受人类记忆机制启发”描述的是设计方向：不同形式的记忆、随时间和使用而变化的可访问性、线索引导的回忆，以及根据新证据进行学习。目前尚未证明其与生物记忆等价，也未达到经过验证的人类级可靠性。

```mermaid
flowchart LR
    A[收到消息] --> B[捕获来源]
    B --> C[在预算内回忆]
    C --> D[生成回复]
    D --> E[确认交付]
    E --> F[记录已交付来源]
    B -.-> G[后台学习]
    F -.-> G
    G --> H[持久记忆]
    H --> C
```

| 机制 | 运行时的行为 |
| --- | --- |
| 工作记忆与长期记忆 | 将有界的近期上下文与持久保存的情节、语义和程序性记忆表示结合。 |
| 选择性遗忘 | 根据记忆年龄、表示形式、保留优先级和已记录的使用情况调整可访问性。重要记忆可以受到保护。降低可访问性与删除数据是不同操作。 |
| 按需展开细节 | 可以先呈现旧记忆经过核验的简短表达，在出现具体线索或明确检查来源时展开完整细节。原始记录仍然保存；是否生成简短表达由配置的模型选择。 |
| 线索引导的回忆 | 通过词面检索、宿主写下的线索、本地语义嵌入和有边界的上下文关联查找候选记忆。相关的简短回复也可通过相邻来源被找到。 |
| [从使用经历中学习](evaluations/activity-review/README.md) | 整理消息时，宿主可以结合整条消息核对候选经历，也可以自行标注原文。主动查询时可查看跨会话的变化线索及其来源。宿主仍可能误读语境。 |
| [从结果中学习](docs/reference.md#choice-outcomes) | 即使过了几天才提到使用效果，宿主 Agent 也能在整理时把结果关联到原先的选择，比较不同任务中相似的效果。保持 MCP 连接的 Agent 可以用另一种语言或说法补查任务和效果，核对原文及后来遇到的问题。补查本身不会建立关联。宿主还可以引用结果适用的条件。同样条件下出现反例时，插件会暂停沿用这条经验。后续独立尝试可以支持修正建议，原来的反例仍可查阅。Agent 可以核对当前条件，判断是否沿用经验，或先比较当下的实测结果再选择。它还可以把预测和后来报告的结果对照，停止依赖反复误导判断的小试。 |
| [选择背后的理由](docs/reference.md#decision-criteria) | 当你在不同会话中为不同任务做出不同选择时，Agent 可以引用你明确说过的理由。若这些理由指向相同的考量，插件可连同出处、已关联的反例和例外一起提示，供你核对。你可以直接说明哪些判断成立、只适用于什么情况，或指出自己已改变想法、原推测有误。宿主复核后，插件会引用你的原话更新判断。即使新任务与旧经历没有共同关键词，安装了 MCP 插件的 Agent 也能在给出建议时查阅这些取舍。 |
| [经历变化](docs/reference.md#message-cues) | 经历历史可以区分停用后只再用一次和跨会话多次恢复使用。[已移除的本地推断功能](evaluations/activity-evidence/README.md)容易漏掉陌生动作，有时会错误关联不同任务。它的分数无法反映宿主的理解能力。 |
| 修订与不确定性 | 保留来源版本、条件、冲突和适用性标记，使新信息能够限定旧记忆的含义与适用范围。 |
| 可追溯的学习 | 保留支持记忆的来源引用，并在发布前检查记忆提议。模型判断仍可能出错。 |
| 持久身份 | 将大脑与回复模型、进程分离，并显式处理作用范围、重启和恢复。 |

当前上下文仍有容量上限。运行时会在预算内选择记忆；长期状态独立于当前模型提示保存。详细行为见[架构](architecture/architecture.html)、[检索设计](architecture/conversation-retrieval.md)和[运行时参考](docs/reference.md)。

[保留来源的分层回忆设计](architecture/recall-resolution.md)说明了编码、线索展开和升级兼容性。没有经过核验的简短表达时，旧记忆仍使用完整视图；升级不会自动付费重写整个记忆库。

[忠于来源的表达机制](architecture/source-composition.md)区分事实细节与写作风格，并要求新版普通记忆、简短表达和事件分组通过人物动作检查。新的 AI 发言记忆保留来源引用，引用内部的叙述者不被擅自确定；写入前会重新按来源构造视图，而非信任改写文本。用户报告的事实仍支持语义提炼和经过核验的简短表达。有大小上限的完整原文上下文可以一起保留画面和原文表达的意义。宿主指令和模型判断仍可能出错；只安装记忆工具，无法强制任意 Agent 遵守写作约束。

## 本地运行

```sh
membrain desktop status
membrain desktop logs
membrain desktop stop
membrain desktop start
```

停止服务会保留已提交的记忆。下一次 MCP 或 SDK 连接可以重新启动服务。配置位于安装目录，记忆内容位于数据库中（嵌入式数据库的数据目录，或使用 Docker 引擎时的 Docker 数据卷）。仅复制配置目录不等于备份数据库。

参阅[更新与配置](docs/reference.md#local-status-and-configuration)、[备份与恢复](architecture/desktop-recovery.md)和[故障排查](architecture/integration-troubleshooting.md)。无需管理界面。

<a id="current-implementation-boundaries"></a>
<a id="verification"></a>
<a id="status-and-verification"></a>

## 状态与验证

<a id="current-pre-release-state"></a>

### 当前的发布前状态

> **发布前版本，尚未发布。** 当前运行时 `302c19d`（2026-11-21）：下面的验收结果是在运行时 `3afc0dd` 及更早版本上测得的；此后新增了陪伴方面的修复、外部评审指出的两处信任问题的修复、只用于查看、核对来源和删除的记忆页（对记忆的一切修改都通过告诉 agent 完成，[记录](evaluations/conversation-first-and-trust-2026-11-18.md)），以及把纠正显示为纠正：笔记会说明它替换了什么，页面上附有更早的那句话和各自依据的消息（[记录](evaluations/correction-visible-2026-11-18.md)）；记忆页还可以直接打开到某条回复所依据的那条笔记（[记录](evaluations/basis-link-2026-11-18.md)）。在 [Claude Code 上对这一场景的试验](evaluations/host-trial-2026-11-18.md)中，宿主替换了旧决定，并在新会话里按正确的方式继续，但没能展示来源；这一点以及缺少 `uvx` 时的静默失效[已修复](evaluations/page-hint-and-launchers-2026-11-18.md)。[第二次试验](evaluations/host-recheck-2026-11-19.md)中来源得以展示，同时发现让 agent 忘掉某件事并不生效；这一点[已修复，并在真实宿主上生效](evaluations/forget-and-first-install-on-a-real-host-2026-11-21.md)。此后还新增了：写代码时保持安静的陪伴（[记录](evaluations/quiet-companion-2026-11-19.md)）、首次运行时说明记忆仍在安装并在运行时装好后把消息排队（[记录](evaluations/first-run-fix-2026-11-19.md)）、页面上每一项都能追溯来源并删除（[记录](evaluations/page-trace-and-host-text-2026-11-21.md)）、从其他项目进入会话的内容标上项目名（[记录](evaluations/workspaces-2026-11-19.md)），以及停止和卸载命令、安装时使用测试所用的依赖版本（[记录](evaluations/lifecycle-2026-11-21.md)）。真实宿主上的检查都是单次运行、单一模型。尚未在这个运行时上做过验收运行。
>
> - **公开基准上的回答。** 在 LoCoMo 上，插件路径（运行时 `933f4d8`，尚无线索）答对了 1,540 题中的 82.5%（在未用于调参的对话上为 80.7%），与把整段对话放进提示词的做法持平（此前运行为 81.4%），而上下文只有后者的约五分之一。这只是一个基准、一个答题模型，不等同于行为验收。[报告](evaluations/locomo-controls-and-cues-2026-11-11.md)。
> - **记忆质量。** 在不调用模型的 LoCoMo 测量中，为问题召回的上下文包含全部证据的比例为 74.1%（1,535 题；留出对话上为 72.2%），此前为 52.7%，现已与对同样的消息做普通检索在相同大小下的结果（73.6%）持平。这是在单一基准上对检索的测量，不代表回答质量。见[基线](evaluations/locomo-evidence-recall-2026-11-10.md)以及此后的三次改动（[召回块大小](evaluations/memory-path-recall-budget-2026-11-10.md)、[排序](evaluations/recall-fusion-2026-11-10.md)、[按整条消息做嵌入](evaluations/message-context-embeddings-2026-11-10.md)）。
> - **线索：按“这条记忆是关于什么的”来找到它。** 一条消息现在可以带有线索，即说明它关于谁、属于哪一类事实的短语；召回可以通过线索找到这条消息，返回的仍是原始消息。使用模型事先写好的线索时，同一测量升至 79.5%（留出对话上为 78.5%）；对需要多条记忆的问题，留出对话上从 34.9% 升至 45.5%；这些对话上的答题正确率从 80.7% 升至 83.2%（[付费确认](evaluations/locomo-cue-answers-2026-11-11.md)）。以上数字使用的是模型事先写好的线索。在实际安装中，**线索由主机自己的 AI 来写**：新会话会告诉它有较早的消息等待索引，`memory_consolidate` 工具交给它一批消息并保存它交回的线索。memBrain 不调用任何模型，也不需要配置模型。在[试用](evaluations/host-consolidation-trial-2026-11-11.md)中，使用 Sonnet 和 Haiku 的 Claude Code 以及 Codex 在被提示时都照做了（Codex 的钩子工作由驱动脚本代为执行）；由替身模型按产品的批次格式写出的线索，使留出对话上的测量从 72.2% 升至约 77%，约为上述提升的五分之四。使用这些按批次写出的线索时，留出对话上的答题正确率为 82.7%，无线索时为 80.7%（[付费确认](evaluations/locomo-host-cue-answers-2026-11-12.md)）。WorkBuddy、CodeBuddy 以及没有该工具的主机尚未试用，真实主机在长历史上写出的线索也尚未评分。报告：[线索](evaluations/message-cues-2026-11-11.md)、[由主机 AI 整理](evaluations/host-consolidation-2026-11-11.md)。
> - **行为验收。** R4 在[第七次成熟度验收](evaluations/maturity-seventh-attempt-2026-11-16.md)（2026-11-16）中首次通过，优势很薄：在两个全新的保留场景上，插件路径得 16.5 分（满分 22），完整历史参照 16.0 分；插件路径没有由记忆导致的严重错误，有一次由宿主导致的严重错误（参照组有两次）。结果取决于一项归因判断，独立的最终审查在说明这一局限的前提下认定通过成立。这只是一个样本：一个宿主模型、经测试框架模拟，而非真实的插件宿主。此前的验收均未通过（[第五次](evaluations/maturity-fifth-attempt-2026-11-07.md)：插件路径 20 分，笔记抽取未通过；[第六次](evaluations/maturity-sixth-attempt-stop-2026-11-16.md)：8 轮后因无效而停止）。陪伴层评测 C5 于 2026-11-17 在[第二次双臂陪伴层验收](evaluations/maturity-c5-second-attempt-2026-11-17.md)中通过，但有保留：插件路径 18.5 分（满分 22），参照组 17.0 分，无成立的严重错误；不过结果取决于一项裁决判断，且模拟心情和共同经历的运用未被证明有效。同日较早的[一次验收](evaluations/maturity-c5-attempt-stop-2026-11-17.md)因供应商超时而停止。R4 与 C5 是在不同的运行时上测得的。
> - **第二个基准及其发现。** 在 60 道 LongMemEval 题上（未针对它调过任何参数），对用户说过的话，召回与普通检索持平（证据齐全的题目占 90.2%，普通检索为 84.3%）；对助手说过的话则远远落后（11% 对 100%），因为助手以前的回复默认不显示，除非被问到。现在主机 AI 可以通过召回工具主动请求这些回复。在另外 30 道关于助手说过的话的题目上，一个代替主机的作答模型在它做的每一次搜索中都这样做了（30 题中的 14 题），答对数从 19 升到 24；把长回复完整显示后是 27，但这个长度就是在这些题上选定的。尚未在真实主机上测量。[结果](evaluations/longmemeval-evidence-recall-2026-11-12.md)、[改动](evaluations/assistant-replies-and-warm-up-2026-11-12.md)、[作答检查](evaluations/assistant-replies-answers-2026-11-12.md)。
> - **装配给各种 agent 的大脑，而不是独立的产品。** memBrain 在任何地方都不再要求配置自己的模型：安装时不再提示，单独的笔记抽取模型和远程向量服务已移除（[记录](evaluations/no-second-model-2026-11-13.md)），由用户配置的模型驱动的后台学习及其额度和命令也已移除（[记录](evaluations/no-learning-pipeline-2026-11-14.md)）。自带的聊天模式和会话 SDK 也已移除（[记录](evaluations/no-runtime-mode-and-erasure-2026-11-14.md)）：这些移除去掉了软件包约三分之一的源码，插件路径的召回在 385 道题上没有变化。因此，模型不会调用工具的主机（代理、部分 AstrBot 模型）不再有新的自动笔记；记录和召回不受影响。陪伴层（人格、模拟心情、亲近度）是 memBrain 的一部分，始终开启：前一天为它加的开关是负责开发的 AI 误解了项目所有者的意思，现已移除。主机 AI 现在会告诉 memBrain 它保存的共同时刻属于哪一类，包括一起经历的不愉快（会随着时间和相处慢慢淡去），并在每个主机上报告用户对它说话方式的意见。OpenClaw 和 AstrBot 可以像 MCP 主机一样整理记忆并搜索助手自己的回复。以上内容尚未在真实主机上运行过。[记录](evaluations/second-parallel-batch-2026-11-12.md)、[上一份记录](evaluations/parallel-work-2026-11-12.md)、[调研](evaluations/audits-2026-11-12/)。
> - **从第一次会话起就有人格。** 新用户的伙伴一开始会随机成为十六种人格类型之一（即大家熟悉的 MBTI 四字母类型）；agent 会说明一次，并告诉用户如何切换。在编程主机上（Claude Code、Codex、WorkBuddy），用户工作时伙伴保持安静（自 2026-11-19 起）：工作会话只拿到人格的语气、用户的约定和禁忌话题，其余部分连同这次介绍，要等对话转为闲聊或带有情绪时才一次性给出（[记录](evaluations/quiet-companion-2026-11-19.md)）。在 Claude Code 中，`/membrain:persona` 可以列出全部类型、切换，或随机换一个；在每个主机上用户都可以直接用话说。心情和亲近度属于同一段关系，切换后保持不变。主机 AI 可以提议修改人格（添加、删除或替换其中的条目），服务只有在用户之后发来消息确认时才会应用。人格会占用会话上下文中大约三条近期消息；在 383 道题上测量，只有一道题因此失去了完整证据。最初起草的五个语气预设不是项目所有者所说的人格，已被替换。[记录](evaluations/personality-types-2026-11-13.md)。
> - **已在真实主机上试用。** 在 Claude Code 上用 Sonnet 和 Haiku 试用，第一轮发现主机从不提议修改人格、从不记录用户对它说话方式的意见、也从不保存不愉快的共同经历：这些功能的说明放在了它不会读的地方。改为由工具服务提供常驻说明、并在会话提示中加两句话之后，第二轮三项都做到了，还完成了提议的确认与拒绝，并能搜索自己说过的话。即便如此仍未记录的：不愉快经历中用户的感受。第二轮之后改动的三处措辞尚未再试。[试用](evaluations/host-trial-2026-11-13.md)、[修复](evaluations/trial-fixes-and-anchors-2026-11-13.md)。
> - **旧记忆沉到更深处，而不是消失。** 自动召回优先近期记忆；按消息的真实日期存入后测量，在最后一次对话的一天后，这会让证据召回低 2.9 个百分点，全部落在 90 天以前的证据上，一年后则没有影响。主机 AI 主动发起的搜索过去也按同样方式排序，现在只按相关度排序，因此找回旧记忆和找回新记忆一样容易（383 道题中证据齐全的占 80.4%，此前为 77.5%）。自动召回对近期记忆的偏向也调缓了：同样相关时，新记忆对半年前记忆的优势从约 3 比 1 降到约 1.8 比 1；在未用于调参的对话上，1,152 道题中证据齐全的占 76.2%（此前 72.2%），关于最近 30 天的题目 232 道中少了 2 道。按重要性排序尚未实现。测量过三种做法：用主机 AI 写的线索作为重要性标志，已否决；给笔记所依据的原话一个固定的提升，已否决；让这条原话在排序时视同与之竞争的最新记忆一样新，它在开发对话上通过、已实现，但在未用于调参的对话上没有通过（它只是挪动了证据，把没有笔记支撑的证据挤了出去），已撤回。[报告](evaluations/time-depth-recall-2026-11-12.md)、[衰减力度与重要性](evaluations/age-weight-and-importance-2026-11-13.md)。
> - **此运行时的验证。** 完整的本地测试已在其固定源码上通过：4,576 项 Python 测试，无失败，3 项跳过（需要 Docker 的桌面端到端测试）（[记录](evaluations/hard-moment-and-provider-retry-2026-11-17.md)）。上面的 R4 通过是在前一个运行时 `a85ca15` 上测得的；之后的改动（智能体如实说明某段对话曾按用户要求未被记录；整理旧消息时只回复一次；全部清除时一并删除“未记录日期”；人格调整未保存时不再报告为已确认）来自那次验收和陪伴层评测的准备工作，只做过回放和测试验证。GitHub Verify（含 39 项 TypeScript 测试、类型检查和两种软件包构建）上一次通过是在前一个运行时 `548674c` 上，未重跑；数量比项目早期少，是因为被移除部分的测试已退役。五个原生引擎任务（Linux x86_64 与 aarch64、macOS x86_64 与 arm64、Windows x86_64）在更早的源码 `83d2282` 上通过，同样未重跑。未对它运行 R5 开销协议，也未经独立审查。
> - **删除与凭据。** 擦除一条消息时会同时擦除回答它的那条回复；一个[端到端场景](evaluations/reply-erasure-database-auth-2026-11-11.md)验证了一条记忆被保存、更正、删除，且不会被旧存档带回。擦除之后，记忆数据库里不再有这条消息的原文，也没有任何可用来验证猜测的摘要（[记录](evaluations/no-runtime-mode-and-erasure-2026-11-14.md)）；主机下一次与服务接触时，它自己排队中和被拒收的副本以及会话记录里关于这条消息的内容也会被清除（[记录](evaluations/backend-host-erasure-2026-11-14.md)）。此前做的备份和导出，以及主机应用自己保存的内容，无法触及。笔记和人格修改建议不会再比它所依据的消息活得更久：编辑或擦除那条消息会撤回它们（[笔记](evaluations/note-source-lifecycle-2026-11-14.md)、[建议](evaluations/memory-evolution-2026-11-14.md)）。本机数据库连接要求使用 SCRAM-SHA-256。
> - **未解决的缺陷与限制。** 见 [2026-11-10 现状审核](evaluations/status-audit-2026-11-10.md)，其中也标明了此后已修复的部分。更早的运行时及其证据见[发布清单](docs/releasing.md)。默认分支在经过验证的节点跟进集成分支，可能落后一个运行时；两者都不代表已发布。

### 最终行为验收（R4），第 1–6 轮

每一轮都在两个新的保留场景上，对比以下三条路径，宿主模型为 DeepSeek V4 Pro，盲评打分，满分 22：
- 插件路径（`P`）；
- 带笔记提炼的代理（`E`）；
- 把全部历史放进提示的参照组（`F`）。

保留场景由无法访问产品的独立 agent 编写。

| 轮次 | `P` | `E` | `F` | 结果 |
| --- | --- | --- | --- | --- |
| [1](evaluations/v1-2026-11-02-final-acceptance.md) | 16.5 | 19.5 | 17 | 未通过：记忆缺陷，已修复 |
| [2](evaluations/v1-2026-11-03-final-acceptance-2.md) | 17 | 17 | 16.5 | 按最初规则（22 分中至少 20 分且无严重错误）未通过，连 `F` 也达不到；[规则已修订](evaluations/v1-2026-11-03-gate-review.md) |
| [3](evaluations/v1-2026-11-04-final-acceptance-3.md) | 11 分中 8 | 11 分中 10.5 | 11 分中 6 | 无效（宿主空回复）；第一个场景发现两个记忆缺陷，已修复 |
| [4](evaluations/v1-2026-11-05-final-acceptance-4.md) | 19.5 | 21 | 13 | `E` 通过；`P` 因一条记忆导致的回复未通过 |
| [5](evaluations/v1-2026-11-06-final-acceptance-5.md) | 19 | 16 | 17.5 | 未通过 |
| [6](evaluations/v1-2026-11-07-final-acceptance-6.md) | 19.5 | 20 | 15 | 未通过：两条路径各有一条记忆导致的回复 |

**这六轮均未通过。** R4 之后在只评插件路径的[第七次成熟度验收](evaluations/maturity-seventh-attempt-2026-11-16.md)中首次通过，优势很薄。从第 4 轮起，两条记忆路径的得分除一次外都高于全历史参照组；这些测试之后进行了源码修复，原行为失败结论仍然保留。

在上述较早的测试中，剩余的记忆导致的错误几乎都是同一种：宿主把召回的助手建议当成了用户的事实。现在自动召回不再带回助手自己的回复，除非用户明确问助手之前说过什么（提交 `ac93f33`）。[第三次成熟度验收](evaluations/maturity-third-attempt-2026-11-06.md)已测试该运行时：提取模式通过 R4，但插件模式仅得 17.5 分，低于 18 分门槛，并有两次归因于记忆系统的严重错误；C5 未完成。之后的源码修复堵住了辅助检索线索绕过召回限制的路径，并拒绝以草稿或已取消消息作为笔记来源；这些修复尚未经过新一轮行为验收。

当前候选版本支持**本地同步文本 Agent**，提供宿主插件和适配器、HTTP API、Python 和 TypeScript 客户端以及 MCP 工具。核心记忆行为独立于聊天框架。桌面端到端验证目前覆盖 **macOS、uv 和 Docker** 的组合。

[插件模式](architecture/plugin-mode.md)已在 **Linux x86_64** 上完成端到端验证。嵌入式数据库分别以 root 和普通用户身份，通过了真实的启动、重启、备份、恢复和激活检查。在隔离配置的 Claude Code 2.1.311 中，插件从本地插件市场安装成功；使用模拟模型 API 时，插件记录了消息和回复，新会话发给模型的请求中包含上一个会话的记录。这项检查覆盖的是集成流程，不是回答质量。当时自动召回只做关键词匹配；现在安装本地嵌入模型后还会按语义匹配。在一台 Windows 11 机器上，嵌入式数据库、本地服务、hook 启动脚本（Git Bash 与 `cmd.exe`）、代理以及 AstrBot 和 OpenClaw 插件都已实际运行；这次运行发现并修复了两个安装问题，它们会让所有新的 Windows 安装以及 AstrBot 首次启动失败。Claude Code 和 Codex 尚未在 Windows 上运行。模型激活候选版本已在真实 Mac 上通过 17 项独立安装检查，包括嵌入式数据库。较早的 `6656720`（固定到 `a01903a`）通过 49 项检查的结果仍作为[历史证据](evaluations/maturity-install-mac-2026-11-03.json)保留。之后的 CPU 候选版本 `91271f5`（固定到 `9d8509c`）也在 macOS 上通过了完整安装验收的全部 49 项检查（[检查清单](evaluations/maturity-install-mac-cpu3-2026-11-03.json)），覆盖全新安装、升级、伙伴状态、代理以及备份与恢复。这只验证了当时的运行时；该版本尚未达到 R5 并发召回延迟目标。之后的 `d4d7126` 已通过 R5 门槛，但之后 `e749a24` 的全屏对照再次超标，[发布清单](docs/releasing.md)中的这项门槛重新打开，之后运行时 `f1fc97b` 的 36 个窗口已全部达标。新的图谱隐私候选版本 `b994ec8` 已通过全新安装及文件一致性检查，但完整对照中有三个八脑窗口失败（最高 659.56 ms），因此该运行时未通过 R5。此前运行时 `f5e265c` 随后已通过全部 36 个窗口，详见[当前验收](evaluations/maturity-month-qualification-2026-11-07.md)。最新[真实模型成熟度验收](evaluations/maturity-fifth-attempt-2026-11-07.md)整体未通过 R4（插件模式通过，提取模式存在一个记忆系统导致的隐私错误）；C5 无效且未评分。新的实现验证和剩余门槛见[临时成熟度证据](evaluations/maturity-free-checks-2026-11-03.md)。

在一个全新的十会话场景上进行的[盲评 A/B 诊断](evaluations/v1-2026-10-27-ab-baselines.md)中，默认记忆运行时得 4.5 分（满分 12），无记忆基线得 2 分，直接放入完整历史的朴素做法得 11.5 分。记忆组消耗的 token 约为完整历史组的三十倍，并需要 58 次人工干预。它失分的主要原因是召回没有取回相关事实。在这样的小规模下，完整历史是更强的基线；更长的历史尚未测试。使用相同模型和用例对插件路径进行的[第二次盲评](evaluations/v1-2026-10-27-plugin-path-ab.md)中，插件在该场景得 10.5 分，完整历史得 11 分。在一个包含粘贴代码和日志的 34 会话长版本上，插件先得 7.5 分，针对问题改进历史注入和召回后得 12 分，完整历史得 11.5 分，插件消耗的 token 约为完整历史的四分之一。这些都是单次运行，且改进是在同一场景上设计的。由另一个智能体编写的[两个全新场景](evaluations/v1-2026-10-27-fresh-scenarios.md)对此做了检验：在第一个场景的长版本上，当时已合并的插件（含本地语义召回）只得 6 分，完整历史得 11 分。随后的重新设计（由宿主模型维护笔记、按整条消息召回）在预留的第二个场景长版本上得 11.5 分，与完整历史相同，而之前的插件只得 5.5 分，token 消耗约为完整历史的三分之一。这只是使用一个宿主模型（DeepSeek V4 Pro）的单次运行。

[记忆质量验证基线](evaluations/v1-2026-10-25-memory-efficiency.md)记录了：

- 完整候选源码测试中 **5,234 项通过**，四项受 Docker 条件限制而跳过的测试已另行执行。随后恢复原有默认核验格式，又通过了 311 项重点源码检查。
- 安装包检查覆盖记忆处理、迁移和桌面／聊天流程。报告区分了实验候选版本与最终默认配置；有重叠的测试组不能相加作为独立总数。
- 四次配对 DeepSeek 核验调用测得实验性共享来源格式的输入消耗更低，但引用准确性问题阻止了它成为默认格式。此前的[有界宿主观察](evaluations/v1-2026-10-25-preference-use.md)也仍有整段回答缺陷。这些诊断均不代表通过长线验收。

[最新准备流程改进](evaluations/v1-2026-10-25-learning-preparation.md)减少了重复读取工作记忆和重复发现比较候选的开销，保持模型收到的计划不变。语义层面的记忆决策由接入模型负责，运行时保留证据与生命周期约束。

[多场景长线诊断](evaluations/v1-2026-10-26-longitudinal-round.md)在同一个持久化大脑上走过了十六次会话的全部 33 条输入，完成 32 条回复，并保留一次超时失败。场景跨越 56 个虚构日，并非实际运行了 56 天。它暴露了重要记忆未被召回、回忆出现无依据细节、回复语言偏移和认知处理成本较高的问题。独立提示回忆与访问年龄诊断及原始证据均已记录；**行为验收没有通过**。

[修复后续报告](evaluations/v1-2026-10-26-longitudinal-repairs.md)记录了有效陈述误判、区分性线索排序、相邻原文意义取回、助手发言归属、索引与近期记忆分数校准，以及事件关联慢查询的修复。[架构说明](architecture/longitudinal-repairs.md)解释了兼容方式和剩余限制。原长线失败结果继续保留；这些修复不代表重新通过了完整验收。

[保留来源的分层回忆后续报告](evaluations/v1-2026-10-26-recall-resolution.md)记录了可选且经过核验的简短表达、线索展开和更小的本地编码输入，原始记录仍然保存。专项检查覆盖展开、持久化和明确删除；真实模型诊断仍有卡片补写细节、事件分组措辞含糊，以及小型编码案例尚未展示自动形成简短表达的问题。这些结果不代表通过长线验收。

[后续发布场景验收](evaluations/v1-2026-10-26-release-longitudinal.md)在交付十一条回复后停止：两条配文遗漏了已保存的个人意义，一条普通助手发言摘要混淆了人物动作，另有引用格式错误中止了学习。原始证据与用量继续保留。后续修复把核验扩展到普通记忆，并提供有大小上限的完整来源消息；本地检查本身不代表重新通过行为验收。

[下一轮来源连贯性测试](evaluations/v1-2026-10-26-coherent-recall.md)遇到了宿主推理输出上限，后续诊断又发现固定日程未被取回。[来源单元修复](evaluations/v1-2026-10-26-source-capsules.md)同时处理候选名额和上下文中的重复拥挤，已通过 5,591 项源码检查、430 项安装包检查和四条桌面流程。配对 SQL 回放能在原预算内保留固定安排。之后在同一记忆库上的诊断有三次回复正确，但后台从第一人称代写文本中写入了错误的人物归属，已在复核时结束。行为验收仍未通过；失败与未执行案例继续保留。

0.1.0 版本尚未发布。2026-11-03 负责人决定：产品成熟后再发布。[发布清单](docs/releasing.md)列出了成熟度门槛，其中要求 R4 和伙伴功能评测都必须通过。在此之前不打标签、不建 GitHub release，也不上传 PyPI。[更新日志](CHANGELOG.md)仍是未发布草稿。

[按来源构造发言记忆的候选版本](evaluations/v1-2026-10-26-communication-views.json)修复代写口吻被错误归为 AI 经历的写入路径，没有新增模型调用。最终本地检查通过了 5,660 项源码测试、497 项安装包检查、四条桌面流程、40 项 TypeScript 测试及严格类型检查；122 个运行时文件一致。随后新的真实模型测试在首次编码时因重复来源撑大核验输入而停止：两次调用、24,088 个已知 token、一条回复，尚无完整学习轮次。[来源共享修复](evaluations/v1-2026-10-26-shared-communication.json)保留这次失败，并已在原预算内缩小同一个真实失败请求。行为验收仍未通过。

来源共享版本已通过 5,717 项源码测试、524 项安装包检查和全部四条独立安装后的桌面流程。随后[固定方案的多场景测试](evaluations/v1-2026-10-26-shared-communication-longitudinal.json)交付了全部 26 条输入：18 项整段回答案例中 17 项通过，最后的地图标签因无关的修架子计划挤掉原始场景细节而失败。测试已停止，116 次调用的用量全部明确，没有重试。[关系邻域排序修复](evaluations/v1-2026-10-26-belief-inheritance.md)让补入的关联记忆继承查询相关性，零模型 SQL 回放能在原上下文预算内恢复完整场景。原回答仍记为失败；修复后的真实模型回答，以及有用的随年龄变化的摘要回忆，仍未验证。行为验收尚未通过。

已知限制仍然存在：模型可能把历史信息当作当前事实，检索可能包含无关内容，语义核验也可能拒绝有效提议。完整长线验收和真实时间流逝下的老化验证尚未完成。目前尚未交付流式输出、工具循环、多模态输入、原生一键安装，以及对任意 AI 客户端的完整接入。桌面聊天流程只在 macOS 上通过了实机验收；插件流程在 Windows 上部分实际运行过，在 Linux 上于容器中验证。人格、感受、心情和关系（Phase C）已经实现并有本地测试覆盖，其中包括人格成长（P2）：用户反复给出明确反馈后，系统会提出人格修改建议，由用户在记忆页的“伙伴”标签页接受或拒绝，已接受的修改可以回滚。最近一次成熟度验收中，插件通过 R4，但提取模式存在一个记忆系统导致的隐私错误；C5 无效且未评分。之后的修复尚未通过新的留出场景行为验收，因此伙伴功能仍未获得行为验收通过结论。反馈只能从一小张固定的中英文说法表里识别出来。

<a id="manual-deepseek-evaluation"></a>

[验收标准](architecture/v1-acceptance.md)、[已关闭的长线失败记录](evaluations/v1-2026-10-25-longitudinal-v5-stopped.md)和[评估参考](docs/reference.md#retired-model-evaluations)提供可复现的方法、保留的失败结果与证据边界。所有历史报告继续保留。

## 文档

| 入口 | 内容 |
| --- | --- |
| [运行时与接入参考](docs/reference.md) | 详细设置、模型配置、SDK／API／MCP、限制、监控和评估命令。 |
| [架构与验收规范](architecture/architecture.html) | 记忆结构、系统职责和完整设计。 |
| [自动运行时契约](architecture/autonomous-runtime.contract.json) | 生命周期职责、接入要求和实现边界。 |
| [认知预算控制（已移除的功能，仅作历史记录）](architecture/cognitive-budgets.md) | memBrain 自带模型的后台学习及其额度，已随该功能一并移除。 |
| [记忆质量与效率](architecture/memory-quality-and-efficiency.md) | 实测开销、算法选择，以及未来人格与情绪研究的架构边界。 |
| [路线图：面向聊天与生活类 Agent 的记忆](architecture/companion-roadmap.md) | 与其他记忆工具功能对齐、记住人物、计划与关系（大部分已实现，每项都标明状态），然后是人格、感受、心情与关系（已实现，包括根据反复反馈的人格成长；C5 行为评测仍未完成）。 |
| [开发设置](docs/reference.md#development-setup) | 克隆仓库后的设置、数据库迁移和后台任务处理器。 |
| [本地验证](docs/reference.md#verification) | 测试命令和现有证据的覆盖范围。 |

## 反馈与贡献

正在为 Agent 加入持久记忆？欢迎[分享使用场景或安装问题](https://github.com/chriswu727/membrain/issues)。可复现步骤、已脱敏的日志和你使用的接入方式尤其有帮助。仓库文档及面向开发者的贡献使用英文。本页是中文概览；[英文首页](README.md)为默认入口。

如果项目对你有帮助，欢迎 **Star 仓库**，并帮助我们确定下一项值得支持的接入方式。优先使用本地检查：GitHub 上的 Verify 只在拉取请求和推送到 `main` 时运行，日常改动在开发者本机验证。

## 许可证

本项目采用 [MIT 许可证](LICENSE)。

<a id="former-name"></a>

## 曾用名

memBrain 原名 Agent Memory。已有的安装、数据目录和 `agent_memory` 导入均可继续使用。
