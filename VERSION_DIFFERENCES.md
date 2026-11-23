# 主仓库与租户仓库版本差异

> 文档用途：记录 `agentBot` 主仓库与 `taobot-tenant` 租户仓库的当前实现差异，作为后续修改前的对照基线。
>
> 更新时间：2026-11-23

## 对照基线

| 项目 | 主仓库 | 租户仓库 |
| --- | --- | --- |
| 本地目录 | `D:\items\web\agentBot` | `D:\items\web\taobot-tenant` |
| 发布包名 | `taobot` | `taobot-tenant` |
| `pyproject.toml` 版本 | `0.7.0` | `0.6.10` |
| 当前提交 | `8cd08a4` | `2fa3637` |
| 产品定位 | 单实例机器人管理工作台 | 多租户 Agent 网关与租户工作台 |

两仓库没有共同 Git 提交祖先，以上差异按当前提交的源代码和页面入口整理。两个工作区在本次记录时都存在未提交修改；未提交内容不视为稳定发布基线，后续合并或同步必须逐项核对。

## 共同能力

- Python 后端源码位于 `src/agent_bot/`，React/TypeScript 页面位于 `web/src/`。
- 共有管理员工作台、Agent、对话、供应商与模型、会话、知识/记忆、MCP、ComfyUI、QQ/OneBot、B站和表情包相关能力。
- 两边都使用同一类运行配置、插件目录、OneBot 适配器、媒体/工作流和桌面或 CLI 打包结构。

## 主要功能差异

### 仅租户仓库新增或重点实现

- `/?tenant` 独立租户登录入口和租户工作台。
- 管理员“租户总管理”：创建/停用租户、一次性访问凭据、QQ 分配、Agent 授权、菜单/插件/操作权限。
- 租户级 Agent 选择：一个租户选择一个当前 Agent，名下 QQ 共用该 Agent；不再按 QQ、群或用户选择 Agent。
- 租户数据隔离、Bearer 凭据、租户修订号并发控制和租户专属机器人设置。
- 租户 Token 月度额度、用量结算和额度超限拒绝。
- 租户主动问候：关闭/低/中/高四档，按租户 QQ 和主人 QQ 入队发送。
- 租户授权控制台：按菜单权限投影记录、知识、任务、演进、工作流和表情包等页面。
- 租户版移动端底部一级导航和左侧二级抽屉。
- MOSS API 媒体供应商（语音和文生图）。
- 新 QQ 接入流程：扫码或手动正向 WS，后端生成待识别槽位并在连接事件中确认真实 QQ。

### 仅主仓库当前保留或页面更完整

- GPT-SoVITS 独立插件、配置页和 `tts_generate` 工具。
- SnowLuma（SL）QQ 连接器选择；租户仓库当前 QQ 页面只展示 NapCat 正向 WS 流程。
- `/dsh/review` DSH 审查入口及对应前后端模块。
- B站管理员配置页的“发布记录”和“发布图文”页签；租户仓库仍保留相关后端接口，但租户/管理员页面入口已收窄。
- 主仓库的常规管理员工作台入口默认只有管理端和独立工作台；租户仓库额外装配租户入口并按入口拆分静态资源。

## 页面入口差异

### 主仓库

- `/`：管理员工作台。
- `/?standalone`：独立工作台。
- `/dsh/review`：DSH 审查页面。
- 插件配置包含 QQ、B站、ComfyUI、表情包和 GPT-SoVITS。

### 租户仓库

- `/`：管理员工作台，增加“租户管理”和管理员租户筛选。
- `/?standalone`：独立工作台。
- `/?tenant`：租户登录和租户工作台。
- 租户工作台的菜单由租户权限快照决定；平台密钥、共享连接、插件启停和全局运行开关不向租户开放。

## 数据库、迁移与发布差异

- 租户仓库包含租户表、权限、数据范围、Token 用量和主动问候结构，并使用 `sql/v0.6.8.sql`、`sql/v0.6.8.sqlite.sql` 及 `sql/mysql/v0.6.10.sql`、`sql/sqlite/v0.6.10.sql` 等资源。
- 租户仓库的迁移加载按 `taobot-tenant` 发布包读取合并迁移片段；主仓库使用自己的 `taobot` 资源和版本迁移流水。
- 两边的初始化 SQL、迁移版本、包名和启动命令不能直接混用；统一仓库前必须先确定数据库升级起点和资源包布局。

## 强制同步规则

- `taobot-tenant` 中已经存在的功能、接口、页面和发布能力，必须在 `agentBot` 主仓库提供同等能力；当前“仅租户仓库新增或重点实现”列表表示尚未完成的迁移缺口，不表示可以长期保留分叉功能。
- 租户仓库对功能、接口、数据库、配置、页面、测试、迁移、打包或部署的每次修改，都必须在同一变更中同步到主仓库，并在两个仓库分别验证。
- 同步完成并通过验证前，差异项必须标记为“未同步”或“部分同步”；不能把未提交工作区、仅存在于租户仓库的实现或未验证的改动写成已迁移。
- 任何影响两边行为的修改，必须先更新两边的 `VERSION_DIFFERENCES.md`，再修改目标文件；完成后补写实际结果、验证命令和剩余风险。

## 变更记录规则（必须遵守）

1. **任何文件修改（包括代码、测试、页面、文档、SQL、配置、迁移、打包和部署），先更新本文件，再修改目标文件。**
2. 更新前先在“变更记录”增加日期、仓库、计划修改范围、影响的功能/页面和验证方式。
3. 实现完成后补充实际结果、测试命令和未解决风险；计划与实际不一致时直接修正文档，不保留过时描述。
4. 只影响本仓库的改动更新本仓库文档；影响两边行为、接口、数据库或页面的改动必须同时更新两个仓库的 `VERSION_DIFFERENCES.md`。
5. 未完成或验证失败的修改必须明确标记，不能写成已完成或已兼容。

## 变更记录

### 2026-11-23（供应商模型手动新增：部分同步，验证失败）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：在两个仓库的“供应商与模型”面板加入手动新增模型表单，填写准确上游模型标识、启用状态和供应商协议允许的媒体能力；复用现有模型创建接口，成功后刷新本地目录，失败保留草稿并显示真实错误。同步调整模型面板直接测试。
- 影响：两个仓库的模型管理页面与直接测试；不改变后端接口、数据库结构或上游发现流程。
- 验证：分别运行 `npm --prefix web test -- --run src/pages/Models.test.tsx`、`npm --prefix web run typecheck` 及相关文件 `git diff --check`；验证失败按规则停止扩展并记录。
- 实际结果：两仓库 `web/src/pages/Models.tsx` 与 `web/src/pages/Models.test.tsx` 已同步加入手动新增表单和直接测试；复用已有创建模型接口，可填写上游标识、启用状态、图片理解、图片生成协议和语音生成。当前未完成验证，不宣称功能已验收。
- 验证失败：租户仓库执行 `npm --prefix web test -- --run src/pages/Models.test.tsx`，10 项中 9 项通过、1 项失败：新增模型返回“模型已存在”后，测试 `Models.test.tsx:130` 找到错误提示文本，但 `toBeVisible()` 断言未通过；尚未确定是弹窗显示时序还是页面问题。按验证失败即停规则未运行主仓库测试、两仓库类型检查或差异检查，也未继续修改代码。
- 状态：部分同步；两个仓库代码已同步，验收被租户仓库测试失败阻断。下一轮须先定位该断言失败原因，再决定是否修改实现或测试并重新验证。

### 2026-11-23（QQ 媒体工具路由遗漏：已同步）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：修复 `ChatRouteSelector` 未保留入口已授权的 `image_generate`、`audio_generate`，导致 QQ 请求在调用 Agent 前丢失两项工具；仅修改两仓库对应路由名单及直接回归测试。
- 影响：QQ 聊天工具注入；全局开关、Agent 工具授权、模型绑定和媒体执行规则保持各自原有校验。
- 验证：分别运行两仓库聊天路由定向测试、定向 Ruff 和改动文件差异检查；如验证失败立即登记并停止扩展。
- 实际结果：两仓库 `ChatRouteSelector` 均保留入口已签发的 `image_generate`、`audio_generate`；直接测试覆盖两项均获授权、仅图片获授权和均未授权。租户仓库 `uv run pytest tests/unit/test_chat_pipeline.py --no-cov -q` 通过（47 项）；主仓库同命令通过（45 项）。两仓库定向 Ruff 与 `git diff --check` 通过。
- 运行核对：租户会话 `qq_8f91d2567e8ee8701e754e79b83ace9b` 的调用记录均未携带两项工具；当前租户 MySQL 图片和语音总开关已开启，但当前 Agent `yiyi` 只配置 `image_generate`，未配置 `audio_generate`。租户运行进程须重启加载本次代码；未连接真实 QQ 或付费模型验证投递。

### 2026-11-23（表情出站空正文登记失败：部分同步）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：修复 QQ 表情专用出站队列在登记回执时因空正文触发会话上下文校验失败的问题；仅向表情调用链传递明确的空正文许可，普通文本、图片和其他出站消息继续拒绝空正文。
- 影响：两仓库 OneBot/QQ 表情出站登记、表情队列任务及其直接单元测试；不改变表情搜索、队列幂等键、媒体库正文策略或其他消息协议。
- 实际修改：两仓库的 `OutgoingRecorder.send_sticker` 通过显式 `allow_empty_content` 标记贯穿出站登记、异步 facade、会话上下文存储和兼容发送存储；普通文本、图片、文件仍使用非空校验。新增真实 OneBot 表情出站集成测试，并更新表情测试替身断言该标记。
- 验证：租户仓库表情/出站定向测试 19 项通过，`tests/unit/test_session_context.py tests/unit/test_session_delivery.py` 共 93 项通过，相关 Ruff 和 `git diff --check` 通过；主仓库同组表情/出站定向测试 18 项通过，会话/发送存储定向测试 128 项通过，`git diff --check` 通过。主仓库相关 Ruff 仍被改动前已存在的 `tests/unit/test_session_delivery_integration.py:38` 多余括号阻断。
- 未解决风险：租户仓库更宽的发送存储回归仍被现有缺失文件 `sql/legacy/session-context-v1.sqlite.sql` 阻断（27 项夹具错误、1 项迁移断言失败）；本次未补造该历史 SQL。两仓库未连接真实 QQ/OneBot，运行中的租户进程需重启加载代码。
- 状态：部分同步；两仓库业务代码和直接测试已同步，主仓库 Ruff 与租户仓库缺失历史 SQL 的既有验证阻断待另行处理。

### 2026-11-23（运行配置热刷新边界：部分完成）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：收窄运行配置的重启边界，将 `superusers`、命令前缀/分隔符和会话过期时间改为保存启动文件后热刷新，并同步管理页提示、配置描述和直接测试；保留插件、QQ 连接、数据库连接池及端口等确需重启的边界。
- 影响：两仓库管理配置 API、运行时配置分层、设置页面的重启提示及配置热刷新行为；不改变插件启停本身、数据库切换/连接池初始化、QQ 连接专属重启提示或密钥安全校验。
- 验证：主仓库 Python 定向测试 62 项通过，租户仓库对应测试 26 项通过；两仓库定向 Ruff、TypeScript 类型检查和 `git diff --check` 通过。主仓库 `web/src/pages/Settings.test.tsx` 有 1 项既有主动问候测试超时（25 通过、1 失败），租户同文件 25 项通过；未继续扩大验证。
- 实际结果：两仓库均移除上述四字段的重启保留逻辑，保留启动文件字段范围；管理保存成功后只更新进程内可热刷新的启动字段快照，运行时刷新器随后读取新值。设置页仅在字段确实需要重启时显示提示，超级用户文案改为保存后热刷新；新增配置保存与快照断言。
- 未解决风险：主仓库设置页主动问候测试仍因 5 秒超时未通过，未确认是否与本次改动相关；未执行前端构建或完整离线测试。

### 2026-11-23（续：通用媒体接入验证收尾）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：按用户指示忽略本次无关的永劫查询功能，在主仓库媒体测试中显式注入未启用的查询服务；补齐聊天测试替身的模型身份记录，以及 Redis 对 `audio_generate` 的任务回执类型约束，使其与租户仓库和 SQLite 行为一致。继续完成本次媒体接入尚未执行的前端及静态检查。
- 影响：仅主仓库通用媒体回执校验、直接依赖的离线测试和两仓库本次改动验证；永劫业务功能不在修改范围内。
- 验证：先运行主仓库上轮失败的三个定向用例及相关 Ruff；租户仓库已通过且未改动的同状态检查不重复。再执行两仓库 Agent/模型选择页面测试与剩余媒体接入检查；失败如实登记并停止。
- 实际修改：主仓库媒体测试显式设置 `naraka_service_provider=lambda: None`；生图聊天替身补记 `model_ids`；Redis 的 `audio_generate` 结果现在与 `image_generate` 一样要求 `ImageTaskEffect`。租户仓库同等逻辑原已存在，本轮未重复修改。
- 验证：主仓库执行 `uv run pytest tests/media/test_agent_media_models.py::test_qq_generic_tools_need_no_moss_plugin tests/media/test_direct_image_tool.py::test_named_agent_direct_image_uses_dedicated_model tests/media/test_direct_image_tool.py::test_direct_image_receipt_is_persistent_and_rejects_wrong_effect --no-cov -q --tb=short`，**5 passed、1 failed**。模型身份记录及 SQLite/Redis 图片、语音回执约束均通过；永劫缺参错误已消除，但可用工具测试仍失败：主仓库 `_available_tools` 受 `chat_mcp_enabled` 总开关控制，而该测试沿用租户配置未开启此开关，返回空列表。租户版已取消本地工具的 MCP 总开关门控，本轮没有修改这一既有差异。
- 静态检查：`uv run ruff check src/agent_bot/integrations/tool_operations.py tests/media/test_agent_media_models.py tests/media/test_direct_image_tool.py` 发现 `test_agent_media_models.py:99` 一行 101 字符，超过 100 字符限制。
- 状态：**部分同步，验证失败后停止修改**。尚未处理可用工具测试的主仓库开关配置及测试行长，未继续前端测试或构建。旧记录中的三个失败点已完成代码修补，但整体验收仍未通过；没有访问真实模型、QQ 或修改运行数据库。

### 2026-11-23（主仓库版本统一至 0.7.0：完成）

- 仓库：`agentBot`。
- 计划：将主仓库当前发布版本声明统一为 `0.7.0`，同步 Python、Web、锁文件、发布文档、Windows 说明、SQL 当前初始化说明、升级说明及版本断言；保留历史迁移文件与历史升级说明中的原版本号。
- 影响：主仓库安装包版本、Windows 发布信息、SQL 升级入口和当前版本展示；不修改数据库迁移流水的历史目标版本，不同步修改 `taobot-tenant` 的独立版本。
- 验证：检查当前版本声明无残留旧值，运行版本一致性测试、包资源检查所需的定向检查，并执行 `git diff --check`。
- 结果：已同步 `pyproject.toml`、`src/agent_bot/__init__.py`、`web/package.json`、`web/package-lock.json`、`uv.lock`、版本断言、发布文档、Windows 说明、SQL 初始化说明、`tools/check_package.py` 与新升级说明 `sql/UPGRADE-0.7.0.md`；历史迁移流水和旧升级说明保持原版本号。
- 验证：`uv run pytest tests/agent/test_release.py --no-cov -q` 通过（3 项）；`uv build` 成功生成 `dist/taobot-0.7.0.tar.gz` 与 `dist/taobot-0.7.0-py3-none-any.whl`；`uv run python tools/check_package.py dist/taobot-0.7.0-py3-none-any.whl` 通过（402 项资源）；`git diff --check` 通过。
- 未解决风险：本次未修改 `taobot-tenant` 独立仓库版本（仍为 `0.6.10`），也未改变历史数据库迁移目标版本；发布前仍需按现有流程完成完整离线测试和 Windows 发布站验收。

### 2026-11-23（表情出站历史占位文本修复：计划）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：修复 QQ 表情独立出站记录仍写入“[已发送表情包]”占位文本的问题；表情消息仍按现有队列发送和回执登记，但不把该内部状态文本写入聊天历史，避免在未调用表情工具的对话中显示误导性占位内容。同步两仓库对应的出站测试。
- 影响：QQ/OneBot 表情出站历史正文及其定向测试；不改变 OneBot 发送协议、队列幂等键、图片原件或权限边界。
- 验证：分别运行两仓库表情系统决策定向测试，并检查改动文件差异；验证失败按规则停止并记录真实原因。
- 结果：两仓库 `OutgoingRecorder.send_sticker` 均改为以空正文登记回执，保留 OneBot 表情投递、幂等身份和图库原件处理；对应测试改为断言出站历史正文为空。当前源代码不再生成“[已发送表情包]”文本。
- 验证：主仓库 `uv run pytest tests/stickers/test_system_decision.py --no-cov -q` 通过（5 项），`uv run pytest tests/unit/test_outgoing_context.py --no-cov -q` 通过（12 项）；租户仓库两条同名命令分别通过（6 项、12 项）；两仓库改动文件 `git diff --check` 通过。
- 未解决风险：已经写入数据库的历史占位文本不会被回溯清理；运行中的租户进程需重启后加载本次代码，已有队列任务仍按原有持久队列策略处理。

### 2026-11-23（Agent 统一图片与语音生成：部分同步）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：移除 MOSS 插件及专属配置、工具，将图片与语音模型显式绑定到 Agent；通用 `image_generate`、`audio_generate` 工具使用 Agent 的对应模型，供应商目录统一配置 MOSS/OpenAI 的 URL、Key 和媒体能力。保留 MOSS 图片 URL 下载与单人语音协议，OpenAI 工具朗读使用标准 `/audio/speech`。QQ 持久媒体任务固定服务端选定模型，管理端附件关联当前执行；协议错误直接失败，不切换模型或协议。
- 影响：两仓库的 Agent 配置、供应商媒体能力、通用媒体/QQ 工具、插件目录、运行配置及数据库升级；保留已登记供应商、凭据和模型数据，提供 MySQL/SQLite 初始化与适用增量并登记打包资源。
- 验证：分别运行两仓库相关 Agent/媒体/配置/升级定向测试、前端页面测试、类型检查、Ruff 与差异检查；涉及发布资源时验证前端构建及包资源。
- 实际修改：两仓库增加 Agent `image_model_id`/`audio_model_id` 绑定与能力校验，通用 `image_generate`/`audio_generate` 工具分别使用对应模型；共享媒体服务兼容 MOSS URL 图片、MOSS `voice_id` 单人语音和 OpenAI `/audio/speech`，保留原 OpenAI 对话音频。QQ 子任务固化模型和音色，执行前复查运行开关；管理附件关联原 Agent 执行。租户仓库删除独立 MOSS 插件、配置页和专属工具，主仓库保留原 GPT-SoVITS 能力。
- 数据影响：租户 0.6.10 新媒体增量新增语音模型列；主仓库 0.6.7 新增图片、语音模型列。MySQL/SQLite 初始化与增量已同步。租户启动迁移将旧 MOSS 工具授权和配置模型迁入 Agent，递增 Agent 与配置版本，移除旧插件设置；模型绑定冲突明确停止。供应商、密钥和历史媒体保留。新字段与外键在启动时复核；主仓库新 SQL 已登记打包与包检查。
- 本轮定向验证命令（两仓库分别执行）：`uv run pytest tests/media/test_agent_media_models.py tests/media/test_direct_image_tool.py tests/media/test_generation_protocols.py tests/media/test_admin_tools.py tests/media/test_agent_artifacts.py tests/media/test_catalog.py tests/unit/test_agent_media_migration.py --no-cov -q --tb=short`。租户仓库 **61 passed**；主仓库 **55 passed、3 failed**。
- 主仓库失败详情：`test_qq_generic_tools_need_no_moss_plugin` 的测试装配缺少必需的 `naraka_service_provider`；`test_named_agent_direct_image_uses_dedicated_model` 的聊天替身尚未记录 `model_ids`；`test_direct_image_receipt_is_persistent_and_rejects_wrong_effect[audio_generate-redis]` 发现 Redis 未拒绝语音工具的错误回执类型。最后一项是本次接入尚未补齐的结果类型约束，不能视为已完成。
- 状态：**部分同步，验证失败后停止代码修改**，依照用户硬约束与两仓库 AGENTS.md 登记真实失败。前一阶段两仓库 TypeScript 类型检查通过；本轮前端测试已更新但未执行，Ruff 尚未复核。未更新本轮前端构建产物，未构建或验收发布包，未执行真实 MySQL 升级、QQ 或付费供应商调用。旧 MOSS 子任务字段只兼容读取；仍携带旧专属工具名的父对话任务尚未完成升级兼容验收。

### 2026-11-23（Agent 工具注入展示：部分同步）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：仅统一 Agent 工具选择框中插件工具的显示名称，在工具名称后标明所属插件；保留原工具标识、权限、状态过滤及调用行为，并同步两仓库现有页面的对应文案。
- 影响：两仓库 Agent 配置的“允许工具”下拉展示；不涉及工具协议与数据库。
- 验证：两仓库分别运行 Agent 工具选择框相关前端定向测试，检查改动文件差异。
- 结果：两仓库的 Agent 工具选择框已将 B站、QQ、表情包、ComfyUI 等插件工具标为“工具名称（插件名称）”，主仓库还包含 GPT-SoVITS，租户仓库还包含 MOSS API；工具标识与授权未改。对应页面测试断言已部分同步。
- 验证失败：主仓库执行 `npm --prefix web test -- --run src/components/AgentToolSelects.test.tsx src/pages/PluginAvailability.test.tsx`，31 项通过、1 项失败；`PluginAvailability.test.tsx:92` 仍检查旧文案“工作流列表 · local_workflow_list”，实际显示“工作流列表（ComfyUI） · local_workflow_list”。按验证失败即停规则没有继续修改或验证租户仓库。
- 未解决风险：主仓库该断言待同步，租户仓库页面与测试尚未验证；本次标记为部分同步。

### 2026-11-23（强制同步规则登记）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：将“租户仓库已有功能必须存在于主仓库，租户功能修改必须同步主仓库”的要求设为两仓库的强制协作规则，并以当前已提交版本审计迁移缺口。
- 影响：后续功能、接口、页面、数据库、配置、测试、迁移、打包和部署修改的协作流程；本次不修改业务代码。
- 验证：检查两份 `VERSION_DIFFERENCES.md` 的规则和记录保持一致；核对当前提交基线，未提交工作区不计入已迁移结果。
- 结果：两份 `AGENTS.md` 已写入强制同步规则；现有差异清单仍表示迁移缺口，尚未声称全部功能已迁移。

### 2026-11-23

- 仓库：`agentBot`
- 事项：创建主仓库与租户仓库版本差异基线，并约定文档先行流程。
- 状态：文档已建立；未修改业务代码，未执行测试。

### 2026-11-23（已完成）

- 仓库：`agentBot`
- 计划：将“修改前先更新 `VERSION_DIFFERENCES.md`”写入本仓库 `AGENTS.md`，使其成为后续代码、页面、SQL、配置、迁移、打包和部署修改的执行规则。
- 影响：仅修改协作规则文档，不改变业务功能；完成后回填实际结果。
- 验证：检查 `AGENTS.md` 含规则，检查本文件变更记录完整。
- 结果：已写入本仓库 `AGENTS.md`；同时已在租户仓库 `AGENTS.md` 写入同一规则。未修改业务代码，未执行测试。

### 2026-11-23（规则补充计划）

- 仓库：`agentBot`
- 计划：将文档先行规则的范围明确为任何文件修改，包括测试和普通文档；保留修改差异文档自身时直接登记的例外。
- 影响：仅澄清协作规则，不改变业务功能。
- 验证：两份 `AGENTS.md` 和两份 `VERSION_DIFFERENCES.md` 的规则文字保持一致。
- 结果：规则已扩大为任何文件修改，并在两仓库的 `AGENTS.md` 与 `VERSION_DIFFERENCES.md` 中同步。
### 2026-11-23（机器人配置租户筛选：同步核对）

- 仓库：`agentBot`；主仓库当前没有管理员租户筛选器或“全部租户”页面入口，不新增无对应功能的实现。
- 结果：租户仓库本次仅收窄其已有管理员筛选器，主仓库无代码同步项；后续验证仍分别记录在各仓库。
- 验证：租户仓库管理员租户筛选相关 Vitest 13 项、TypeScript 类型检查和差异检查通过；主仓库无对应实现，未运行无关测试。
- 状态：主仓库无对应代码同步项；租户仓库仅完成机器人配置页的显示收窄，公共资源页面的完整范围待确认。

### 2026-11-23（租户机器人与插件配置真实隔离：未同步计划）

- 仓库：`agentBot` 与 `taobot-tenant`；用户确认机器人配置和每个插件配置均应按租户分别保存，只有公共资源允许全部租户。
- 本次最小执行单元：租户仓库为已有 `TenantBotSettings` 增加管理员指定租户的真实读写接口并验证隔离；主仓库尚无租户模型与筛选入口，接口及页面功能无法在当前单元直接同步。
- 影响：主仓库保留待同步缺口；后续需同步租户存储、接口、页面和逐插件配置隔离，不能把本次登记算作能力已同步。
- 验证：核对主仓库对应代码和差异文档状态；租户仓库使用离线 SQLite 定向测试、Ruff 和差异检查验证本次单元。
- 实际结果：租户仓库已增加管理员指定租户机器人配置读写接口和隔离测试（5 项通过）；主仓库本次只登记差异，未同步代码。两仓库目标文件的 `git diff --check` 通过。
- 验证失败：租户仓库定向 Ruff 发现 `tests/integration/test_tenant_persona.py:295` 和 `:298` 两处 E501 行长错误；按“验证失败即停”规则停止扩展修改。
- 状态：未同步且租户仓库验证失败；管理员页面接线、逐插件配置、主仓库能力迁移待完成。
