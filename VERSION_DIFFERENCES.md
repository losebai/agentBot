# 主仓库与租户仓库版本差异

> 文档用途：记录 `agentBot` 主仓库与 `taobot-tenant` 租户仓库的当前实现差异，作为后续修改前的对照基线。
>
> 更新时间：2026-11-25

## 对照基线

| 项目 | 主仓库 | 租户仓库 |
| --- | --- | --- |
| 本地目录 | `D:\items\web\agentBot` | `D:\items\web\taobot-tenant` |
| 发布包名 | `taobot` | `taobot-tenant` |
| `pyproject.toml` 版本 | `0.7.1.2` | `0.7.1.2` |
| 当前分支 | `0.7.1.2` | `0.7.1.2` |
| 本次发布准备起点 | `840360c` | `7857bb4` |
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

- 租户仓库包含租户表、权限、数据范围、Token 用量和主动问候结构；0.7.1.1 新库仍使用 `sql/v0.6.8.sql`、`sql/v0.6.8.sqlite.sql`，正式增量按迁移所属版本分别归档到 `sql/mysql/v版本号.sql`、`sql/sqlite/v版本号.sql`；每个后端、每个版本一个文件。主动问候提示词保留在已发布的 `v0.7.0.1.sql`，记忆缓冲表保留在 `v0.7.1.sql`；`0.7.1.1` 没有新增结构迁移。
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

### 2026-12-01（两仓版本更新至 `0.7.5`）

- 仓库：`agentBot`、`taobot-tenant`；只更新版本，不发布或部署，保留租户仓已有工作区改动。
- 计划与影响：同步 Python 与前端版本声明、锁文件、版本断言及当前版本说明。两仓沿用各自完整初始化脚本和既有迁移，不新增 `0.7.5` SQL，不改业务或页面源码。
- 验证计划：两仓分别校验版本和锁文件，离线验证已完整升级的 `0.7.4` SQLite 库只推进总版本，并构建、检查各自 wheel。
- 实际结果：两仓 Python 与前端声明及锁文件均已对齐 `0.7.5`。完整的 `0.7.4` SQLite 库只推进总版本，保留数据和迁移流水；MySQL、SQLite 初始化及历史迁移未修改。
- 验证：两仓 `uv lock --check --offline`、改动 Python 文件的 `uv run --no-sync ruff check` 和 `git diff --check` 通过。离线 `uv run --no-sync pytest -q --no-cov -x --disable-socket --allow-hosts=127.0.0.1,::1` 定向版本与迁移测试，主仓 8 项、租户仓 9 项通过。
- 打包：两仓 `npm --prefix web run build`、`uv build --offline`、`uv run --no-sync python tools/check_package.py` 验证各自 `0.7.5` wheel 均通过。主仓 Vite 提示主分块超过 500 kB；租户包按其当前工作区构建，包含已有未提交改动。未发布、部署或连接真实数据库。

### 2026-12-01（设计对象更正为自我演进：文档核对通过）

- 仓库：`agentBot`。将上一版草案改名为 `docs/SELF_EVOLUTION_DESIGN.md`，统一使用「自我演进」称呼，补充它与既有习惯演化、心情和自我演讲的区分；同步调整 `.gitignore` 和文档链接。
- 影响：仅文档名称、用语、现状对照及跟踪规则。保留用户方向、独立工具、情绪人格变化与独立记忆空间的设计，不修改两仓运行行为。
- 实际结果：使用 [自我演进设计原理](docs/SELF_EVOLUTION_DESIGN.md) 归档目标设计；「自我演讲」只作为现状对照，不属于本轮设计对象。
- 验证：`git diff --check -- .gitignore VERSION_DIFFERENCES.md`、Markdown 链接和行尾空白检查通过，确认新路径可被 Git 跟踪且旧草案路径已移除。未运行应用测试。

### 2026-12-01（自我演讲目标重定：设计已修订，尚未实现）

- 仓库：`agentBot`。修订主仓自我演讲专题；租户仓没有该入口，本轮不涉及共同接口或同步。
- 计划：把 `docs/SELF_REFLECTION_DESIGN.md` 的主目标改为用户引导下的 Agent 自我演化，补齐独立工具配置、最近记忆／历史对话／任务读取、情绪人格更新和独立记忆空间，允许新增表。旧 `reflect` 检查点只作为现状对照。
- 影响：本轮只修订设计文档，不改代码、API、页面或 SQL；不把目标设计标记为已实现。
- 验证计划：逐项核对用户提出的目标与设计验收标准，并检查 Markdown 链接和空白差异。
- 实际结果：当时以自我演讲为名改写的草案（现见[自我演进设计原理](docs/SELF_EVOLUTION_DESIGN.md)）明确了用户设定长期方向、生效状态进入后续对话和任务；具体表结构和迁移尚未设计。
- 验证：五项目标逐项核对，Markdown 相对链接和行尾空白检查通过，`git diff --check -- VERSION_DIFFERENCES.md` 通过。仅修改文档，未运行应用测试。

### 2026-12-01（新增自我演讲设计原理文档：完成）

- 仓库：`agentBot`。
- 计划：新增 `docs/SELF_REFLECTION_DESIGN.md`，记录自我演讲的目标、状态模型、证据边界、决策权限、唤醒排期、失败处理、成本控制和验证原则；在 `.gitignore` 中仅放行该文档，确保可被 Git 跟踪。
- 影响：项目设计归档与持续智能体维护文档；不改运行代码、页面、API、SQL 或租户仓库。
- 实际结果：已归档当前消息、Cron 和手动触发机制，区分模型建议、宿主执行与回执，并说明格式校验无法保证内容有据；没有改变运行行为。
- 验证：对照 `src/agent_bot/autonomy/`、管理页面及记忆归纳设计核对文档；`git diff --check -- .gitignore VERSION_DIFFERENCES.md`、Markdown 相对链接和行尾空白检查通过，用 `git ls-files --others --exclude-standard -- docs/SELF_REFLECTION_DESIGN.md` 确认新文档可跟踪。仅修改文档及其 Git 跟踪规则，未运行测试或模型。

### 2026-12-01（记忆归纳触发模式：两仓实现，扩展验证部分通过）

- 仓库：`agentBot`、`taobot-tenant`。两仓同步人物档案开关和触发配置；自我演讲只在主仓接入，租户仓不恢复已移除的持续智能体。
- 计划：在「机器人配置 → 自动决策」新增独立人物档案开关、消息／定时选择和定时 Cron 校验。保持共享记忆取证范围、心情和已有档案不变。
- 验证计划：两仓使用固定时间、决策替身验证配置与人物档案触发，主仓另验证自我演讲在消息、Cron 和手动触发下的行为；运行设置页定向测试、类型检查和定向 Ruff。
- 实际结果：两仓共同字段、校验及人物档案触发已同步，无 SQL 迁移、新依赖或发布。主仓自我演讲按当前模式自动触发，切换不影响手动唤醒；租户仓仅处理按平台或租户隔离的人物档案。详见[设计](docs/PERSON_PROFILE_MOOD_DESIGN.md)。
- 验证：`uv run --no-sync pytest --no-cov --allow-hosts=127.0.0.1,::1` 定向运行 `tests/agent/test_person_state.py tests/autonomy/test_reflection_details.py tests/unit/test_core_runtime.py`，29 项通过，设置测试 60 项通过。扩展测试初跑 188 项通过、6 项失败；修正仍按旧周期驱动的经验测试后，该用例与两个自我循环用例重跑通过。其余 5 项在加载 `HEAD` 源码后也失败：异步演进的 `AI_NOT_INITIALIZED`（2 项）、绑定 Agent 工具循环的 `AGENT_INTERNAL_ERROR`（2 项）、普通对话演进无偏好条目（1 项），未改动这些路径。
- 前端初跑 3 项既有设置页测试达到 5 秒时限，使用 `npm --prefix web test -- --run --testTimeout 15000 src/pages/Settings.test.tsx` 验证 32 项通过；`npm --prefix web run typecheck`、改动文件 `uv run --no-sync ruff check`、`git diff --check` 通过。未验证生产环境；停机或未轮询到的 Cron 分钟不补跑。

### 2026-12-01（持续智能体自我演讲唤醒：回归通过，离线套件未通过）

- 仓库：`agentBot`。`taobot-tenant` 当前没有持续智能体和自我演讲入口，不涉及共同功能或租户仓同步。
- 计划：修复自我循环在同一时间段内再次唤醒时复用已结束任务的问题；创建新一轮时同时推进唤醒时间，避免失败或拒绝后每次轮询都新建任务。
- 影响：「持续智能体 → 自我演讲」的手动唤醒及后台排期；不改生成内容、任务授权、页面/API 契约或数据库结构。
- 验证计划：使用固定时钟、临时 SQLite 和模型替身验证同段手动唤醒、同段到期及失败后的轮询，运行持续智能体离线测试和定向 Ruff。
- 实际结果：每轮自我循环使用独立请求键，创建任务时在同一事务内推进唤醒时间，并关联实际任务的唤醒审计。成功后的模型唤醒间隔及已有预算和权限校验不变。见[自我循环设计](docs/persistent-agent.md#自我循环当前实现)。
- 验证：`uv run --no-sync pytest -q --no-cov '--allow-hosts=127.0.0.1,::1' tests/autonomy`，108 项通过（含同段手动唤醒、同段到期和失败后不立即重建），3 项失败。`test_agent_binding.py` 两项文字工具循环未进入替身模型，报 `AGENT_INTERNAL_ERROR`；`test_evolution_memory.py` 一项普通聊天偏好演进未生成档案。失败路径未启用自我循环或不经过其排期；本次未修复，按失败即停规则未继续运行 Ruff。未连接真实模型或部署。

### 2026-11-30（QQ 当前心情移入消息来源：两仓同步，定向验证通过）

- 仓库：`agentBot`、`taobot-tenant`；先更新人物档案与心情设计，再将 QQ Agent 本轮的心情提示移入服务端生成的 `[QQ消息来源]` 块，移除独立元数据中的心情副本。
- 影响：仅改模型输入中的心情位置；保留消息时间、身份、共享档案、管理端对话和原有心情读取规则，不改 QQ 原文、页面或数据库。
- 验证计划：两仓离线验证模型收到的来源块、心情关闭及非 QQ 上下文，并检查改动文件的 Ruff 和空白差异。
- 实际结果：有服务端 QQ 来源块时，心情仅出现在块内的最后一行；没有分数时不添加，零分正常显示。人物档案及没有 QQ 来源块的对话保持原有系统上下文，不识别正文中的仿写标签。见[人物档案与心情设计](docs/PERSON_PROFILE_MOOD_DESIGN.md)。
- 验证：两仓使用 `uv run --no-sync pytest --no-cov --allow-hosts=127.0.0.1,::1` 运行 `tests/agent/test_person_state.py`、`tests/unit/chat/test_prompting_limits.py`、`tests/unit/test_auto_speak_metadata.py`，主仓另运行 `tests/agent/test_system_prompt.py`；主仓 54 项、租户仓 38 项通过。两仓改动的 Python 文件通过 `uv run --no-sync ruff check`。未联机调用 QQ 或模型，未部署。

### 2026-11-30（会话记录执行轨迹倒序编号：两仓同步，定向验证通过）

- 仓库：`agentBot`、`taobot-tenant`；调整会话记录及关联调用详情的执行轨迹，最新展示项在前，序号从最大值向下递减到 1。
- 租户版复用与主仓相同的 Agent 分轮轨迹，移除会话详情中独立的附件入口；保留独立执行详情和媒体记录的附件，不改接口、归档、数据或权限。
- 验证计划：两仓分别验证 Agent 分轮与轮内倒序、系统调用倒序、附件入口移除，运行前端类型检查及改动文件空白检查。
- 实际结果：两仓会话及关联调用统一使用倒序轨迹和递减编号；移除附件弹窗入口，保留独立执行详情和媒体记录的附件。设计见 [详情执行轨迹](docs/CALL_RECORD_SOURCE_DESIGN.md#详情执行轨迹)。
- 验证：`npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000` 定向运行 `AgentToolSteps`、`AgentRunDetail`、`RecordDialogs`，并选测 `CallRecords`、`SystemCalls` 轨迹用例，主仓 19 项、租户仓 16 项通过。主仓首轮两项在弹窗可见前断言失败，改为等待可见后通过；澄清编号方向后，主仓重验 5 项、租户仓重验 3 项通过。两仓 `npm --prefix web run typecheck` 和改动文件 `git diff --check` 通过。
- 边界：仅改前端展示，租户已有归档缺失的字段不补写；未构建静态资源或部署。

### 2026-11-30（本机桃桃双图参考更换底图：部分完成，验证未通过）

- 仓库：`agentBot`；仅同步当前实例的 `taotao-qwen-dual-reference`，不涉及租户仓、应用代码或数据库结构。
- 计划：将 ComfyUI 已保存的新底图同步到 API 配对文件和工作流登记的第 27 节点；保留用户上传槽、其他工作流和管理员设置。
- 实际结果：本机 `api/桃桃双图参考-api.json` 的第 27 节点已指向新底图；用户保存的画布未修改，工作流数据库仍使用旧底图。
- 验证：通过 `Get-FileHash -Algorithm SHA256` 和 `.venv\Scripts\python.exe -B -` 核对新图及受控副本，两者摘要一致，均为 1152×1280 的 RGB PNG。运行中的 ComfyUI `GET /object_info/LoadImage` 未列出该 `chat-reference/` 路径，检查在写库前停止；未执行请求准备、数据库写入或生图。
- 未解决风险：尚未验证运行中的 ComfyUI 能否按受控子目录路径加载此图，机器人尚未切换底图。

### 2026-11-30（管理员机器人配置切换平台与租户：两仓同步，定向验证通过）

- 仓库：`agentBot`、`taobot-tenant`；范围为管理端「机器人配置」。
- 主仓保留单实例平台设置的既有读写路径，并同步表单范围提示；租户仓「全部租户」表示可编辑平台默认设置，不做批量保存，选中具体租户时只读写该租户。不改插件页、API、数据库或运行时。
- 实际结果：主仓平台 `Settings` 继续读写 `/api/v1/settings` 并显示平台默认设置说明；租户仓「全部租户」挂载同一平台表单，具体租户仍使用租户配置接口，平台保存不批量修改租户。不改插件页、API、数据库或运行时。
- 验证：主仓 `npm --prefix web run typecheck`；`npm --prefix web test -- --run --maxWorkers=1 --testTimeout=25000 src/App.test.tsx -t '管理员无需切换平台表单|机器人配置默认'`（2 项通过）；两仓目标 `git diff --check` 通过。
- 未解决风险：租户仓的单实例平台设置仍由平台接口和现有字段权限控制，不改变运行时对租户配置的隔离规则。

### 2026-11-30（QQ 临时记忆晋级与七天有效期：两仓同步，定向验证通过）

- 仓库：`agentBot`、`taobot-tenant`；同步修改 QQ 临时记忆的个人晋级提交和临时可见范围，先更新记忆漏斗设计。
- 影响：达标后仍严格核验本人来源并由晋级审核决定；通过即直接保存，新增个人长期记忆有效期七天。确有新增回执的话题不再参与临时分类候选、召回、列表和计数；保留原始保留期、来源和重放保护。旧长期事实以及去重命中的有效期不变；不重放历史、不改表结构、知识审核或租户边界。
- 页面：在漏斗问号和临时记忆列表说明审核通过后直接转入长期记忆及七天有效期。
- 实际结果：晋级模型批准即按本人来源直接写入，不再发起 `apply_memory`；仅新建记录设置七天有效期。用已提交的新增回执将话题排除出临时列表、统计、分类及召回；拒绝、无效输出及去重不触发转出，已归档详情仍可核对来源。见 [个人晋级设计](MEMORY_FUNNEL.md#个人晋级直写与七天有效期已实现)。
- 后端验证：`PYTHONPATH=src;tests`，用 `uv run --no-sync pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1` 运行 `tests/unit/test_memory_context.py`、`tests/unit/test_memory_buffer.py`、`tests/unit/test_memory_statistics.py`、`tests/admin/test_knowledge_routes.py`，租户另测 `tests/integration/test_admin_tenant_scope.py` 的日志及两项记忆统计隔离。首轮主仓 52 项、租户 58 项通过，各 1 项失败：人格演变旧替身缺少启用范围方法；补齐替身后，两仓重验晋级的三个分支及管理端归档用例，各 4 项通过，未修改人格演变业务。目标 `uv run --no-sync ruff check` 首轮发现 SQL 拼接行超长，拆行后通过。
- 前端验证：两仓 `npm --prefix web run typecheck` 通过，`npm --prefix web test -- --run --bail 1 --maxWorkers=1 --testTimeout=25000 src/components/MemoryCenter.test.tsx src/App.test.tsx -t '基础概况|记忆中心|长期记忆栏目|分别显示临时话题|手机底栏'` 各 6 项通过。
- 边界：使用既有表结构与有效期字段，未连接真实 MySQL、QQ 或生产环境，未回填历史有效期或部署。

### 2026-11-30（长期记忆召回统计漏记：两仓同步，定向验证通过）

- 仓库：`agentBot`、`taobot-tenant`；只调整已完成的长期标签记忆召回回执。离线复现：一次带父请求 ID 的命中与一次无父请求 ID 的未命中，统计只收到前者，错误显示 100%。
- 影响：未绑定父请求的真实召回使用本次唯一回执标识计数；租户版的语义及词项结果提交同时登记已授权归属，防止无目录预读时漏入租户分母。不改变时间区间、命中标准、召回排序、页面、晋级或表结构，不回填历史。
- 验证计划：两仓离线覆盖有父请求的命中、无父请求的标签及查询未命中、空分母、状态接口和租户隔离，并运行目标 Ruff 及差异空白检查。
- 实际结果：两仓对实际完成的独立召回生成回执，原有父请求关联保留；租户版词项和语义结果同事务登记归属。回归样本 1 次命中、2 次未命中，命中率为 1/3；只有本租户的零命中显示 0%，无样本仍未知。见 [召回设计](MEMORY_FUNNEL.md#召回回执补齐已实现)。
- 验证：设置 `PYTHONPATH=src;tests`，运行 `uv run --no-sync pytest -q --no-cov -x --disable-socket --allow-hosts=127.0.0.1,::1`，执行 `tests/unit/test_memory_statistics.py`、`tests/unit/test_memory_lifecycle.py` 的 `test_usage_counts_successful_recall_without_reply` 与 `test_failed_recall_rolls_back_usage`、`tests/admin/test_ai_routes.py::test_status_memory_statistics_uses_utc_dates_and_independent_errors`；主仓 7 项通过，租户仓加上 `tests/integration/test_admin_tenant_scope.py` 的首次查询与记忆统计租户边界用例共 9 项通过。两仓目标 `ruff check` 与 `git diff --check` 通过。
- 已知范围外失败：扩展运行的 `tests/unit/test_memory_recall_fallback.py` 在主仓工具描述断言、租户仓索引提示语断言失败；已对照各仓 `HEAD` 的原实现及断言，未修改这些路径。未读生产数据或补写旧回执；临时记忆晋级与 7 天有效期不在本轮。

### 2026-11-30（记忆中心概况与栏目布局：两仓同步，定向验证通过）

- 仓库：`agentBot`、`taobot-tenant`；本轮仅调整记忆中心展示及其只读统计。先更新记忆漏斗设计。
- 影响：以当前有效缓冲的实际数量展示漏斗，规则移入问号提示；补充今日召回的命中与未命中数，日志独立页签，QQ 临时话题更名为 QQ 临时记忆，移除页面标题区。不改召回算法、晋级、期限、权限或表结构。
- 实施细化：仅租户版在实时缓冲写入时复用现有作用域登记，使没有关联话题的实时内容也能在所属租户统计中出现。不猜测历史匿名归属。
- 验证计划：两仓核验有效缓冲的按类计数与到期边界、概况与日志切换、TypeScript 类型、目标 Ruff 和差异空白检查。
- 实际结果：两仓同步展示今日召回命中与未命中、有效话题及实时内容；规则移入问号悬浮与聚焦提示，日志改为按需加载的独立页签，移除记忆中心页头并更名临时记忆栏目。见 [记忆漏斗](MEMORY_FUNNEL.md#基础概况汇总已实现)。租户版沿用原有归属规则登记实时内容，历史未知归属不回填。
- 验证：设置 `PYTHONPATH=src;tests`，运行 `uv run --no-sync pytest -q --no-cov -x --disable-socket --allow-hosts=127.0.0.1,::1 tests/admin/test_knowledge_routes.py -k 'buffer or require_admin_auth'`，主仓 3 项通过；租户仓加入 `tests/unit/test_memory_context.py` 及 `ttl` 筛选，共 7 项通过。两仓 `npm --prefix web run typecheck`、目标文件 `uv run --no-sync ruff check`、`git diff --check` 通过；`npm --prefix web test -- --run --bail 1 --maxWorkers=1 --testTimeout=25000 src/components/MemoryCenter.test.tsx src/App.test.tsx -t '基础概况|记忆中心|长期记忆栏目|分别显示临时话题|手机底栏'` 各 6 项通过。首次检查发现测试行过长和租户实时缓冲缺少归属，已修正。
- 待处理：长期记忆召回率持续 100% 的原因、临时记忆晋级入库与 7 天有效期另行实施；本轮不改这些逻辑，不部署。

### 2026-11-30（QQ 多条回复识别数组外时间前缀）

- 仓库：`agentBot`、`taobot-tenant`；计划调整多条回复解析器、时间标记清理及直接测试。请求 `auto-82e5b6d0582a489a9c736f1a67dbec96` 的数组前带 QQ 时间标记，旧解析将整个数组作为一条纯文本，日志记录一次投递。
- 影响：多条回复在解析前识别数组外开头的 QQ 来源时间标签，避免合法数组失去消息边界；保留普通纯文本、超限合并、配置和发送规则，不改历史记录。
- 验证计划：两仓离线核对时间标签前缀、普通纯文本、JSON 边界和主动发言 OneBot 替身投递，运行定向 pytest、Ruff 和差异空白检查。
- 实际结果：两仓先移除数组外的开头时间标签，再解析 JSON，保留解码后逐条清理标签的规则。替身确认主动发言投递三条，不含时间标签或数组包装。未部署或重放原发言。见 [QQ 多条回复设计](docs/CONVERSATION_CONTEXT_DESIGN.md#qq-多条回复的输出协议)。
- 验证：两仓设置 `PYTHONPATH=src;tests`，运行 `uv run --no-sync pytest -q --no-cov -x --disable-socket --allow-hosts=127.0.0.1,::1 tests/unit/test_multi_reply.py tests/unit/test_conversation_processor.py tests/unit/test_auto_speak.py -k 'multi_reply or explicit_silence or empty_or_cleaned_reply or time_marker'`，主仓 164 项、租户仓 165 项通过。`uv run --no-sync ruff check src/agent_bot/services/multi_reply.py src/agent_bot/services/reply_text.py tests/unit/test_multi_reply.py tests/unit/test_conversation_processor.py` 和本次文件的 `git diff --check` 均通过。

### 2026-11-30（QQ 多条回复超限合并）

- 仓库：`agentBot`、`taobot-tenant`；计划同步更新 QQ 多条回复解析器、定向测试和现有行为说明。
- 影响：有效 JSON 或纯文本分段超过配置条数时，保留前面的独立消息，将剩余正文按顺序并入最后一条；空白和无效消息仍报错。关闭多条回复、页面、数据库和发送间隔不变。
- 验证计划：两仓离线验证 JSON 和纯文本超限、上限为 1、非法消息及 OneBot 替身投递，并检查目标 Ruff 与差异空白。
- 实际结果：两仓已同步。四段正文在上限为 3 时投递三条，第三条包含原第三、第四段；上限为 1 时全部并为一条。保留沉默和非法消息校验、原有正文长度限制。未部署，未重放原请求。见 [QQ 多条回复设计](docs/CONVERSATION_CONTEXT_DESIGN.md#qq-多条回复的输出协议)。
- 验证：两仓设置 `PYTHONPATH=src;tests`，运行 `uv run --no-sync pytest -q --no-cov -x --disable-socket --allow-hosts=127.0.0.1,::1 tests/unit/test_multi_reply.py tests/unit/test_conversation_processor.py tests/unit/test_auto_speak.py -k 'multi_reply or explicit_silence or empty_or_cleaned_reply'`，主仓 161 项、租户仓 162 项通过。`uv run --no-sync ruff check src/agent_bot/services/multi_reply.py tests/unit/test_multi_reply.py tests/unit/test_conversation_processor.py` 和本次文件的 `git diff --check` 均通过。

### 2026-11-29（两仓 `0.7.4` 版本与迁移资源核验）

- 仓库：`agentBot`、`taobot-tenant`；沿用两仓现有 `0.7.4` 分支。
- 计划与影响：租户仓版本声明和锁文件从 `0.7.3` 更新至 `0.7.4`，与主仓对齐；主仓包检查以迁移清单确定允许的版本 SQL，与租户仓已有做法一致。两仓保留各自完整初始化和历史增量，不改业务、页面或数据库结构。
- 验证计划：分别离线检查版本、SQLite 升级、构建和 wheel 资源；主仓保留对缺失迁移与未登记 SQL 的拒绝。
- 实际结果：两仓已对齐 `0.7.4`。主仓包检查器仅接纳清单里已通过路径、版本和片段校验的迁移 SQL，通用初始化及历史过渡资源仍明确登记；原先误报的四个文件通过。租户仓沿用其已有的清单校验；已完整升级的 `0.7.3` 库只推进总版本，不重放历史迁移。
- 验证：两仓 `uv lock --check --offline` 和修改的 Python 文件 Ruff 检查通过。使用 `uv run --no-sync pytest -q --no-cov -x --disable-socket --allow-hosts=127.0.0.1,::1` 执行版本、升级和包资源相关用例，主仓 15 项、租户仓 9 项通过。主仓另用真实 wheel 的内存副本验证拒绝未登记的 `v0.7.4.sql`；定向用例仍拒绝缺少迁移的 wheel。
- 构建：租户仓 `npm --prefix web run build` 通过；两仓 `uv build --offline` 与 `uv run --no-sync python tools/check_package.py` 检查各自 `0.7.4` wheel 均通过。未发布、部署或接入真实数据库。

### 2026-11-29（主仓版本更新至 `0.7.4`）

- 仓库：`agentBot`；沿用当前 `0.7.4` 分支，不改 `taobot-tenant`。
- 计划与影响：同步 Python 和前端版本声明及锁文件，更新版本断言和升级说明；不改业务、页面和数据库结构。两种数据库继续使用现有完整初始化 SQL 及已登记增量。
- 验证计划：检查锁文件、版本一致性、离线数据库升级及 SQL 打包资源，不连接真实服务。
- 实际结果：主仓版本声明及锁文件已更新至 `0.7.4`；`sql/README.md` 记录升级顺序和影响，保留 MySQL、SQLite 初始化与历史迁移原文。前端构建重新生成静态入口，不涉及页面源码。
- 验证：`uv lock --check --offline` 和修改的 Python 文件 Ruff 检查通过；`uv run --no-sync pytest -q --no-cov -x --disable-socket --allow-hosts=127.0.0.1,::1 tests/agent/test_release.py tests/unit/test_database_upgrade.py -k 'package_versions_match or packaged_nondestructive_resource or mood_recovery or memory_buffer_upgrade_preserves_data'` 通过 8 项，确认已完整升级的 SQLite 库只推进总版本，不重放迁移。`npm --prefix web run build`、`uv build --offline` 均成功，Vite 提示主分块超过 500 kB。
- 首轮失败记录：`uv run --no-sync python tools/check_package.py dist/taobot-0.7.4-py3-none-any.whl` 曾将两后端已登记的 `v0.7.1.2.sql`、`v0.7.3.sql` 误报为 `unregistered SQL`。已在上方两仓 `0.7.4` 核验变更中修复并复验；未发布或部署，未连接真实 MySQL。

### 2026-11-29（租户 Agent 人设仅由管理员维护）

- 仓库：`agentBot` 核对已有的管理员维护和对话使用行为；`taobot-tenant` 移除租户提示词覆盖。
- 计划与影响：两仓均只以管理员维护的 Agent 目录作为新对话角色与性格的来源。主仓没有租户工作台和 `agent_persona:` 配置，不新增租户接口、页面或 SQL。
- 验证计划：主仓定向检查 Agent 提示词与管理角色页；租户仓另验证读取、QQ 运行取值、保存拒绝、两后端迁移和租户角色页。
- 实际结果：主仓保留已有的管理员人设读写和运行时组合提示词；租户仓已取消独立覆盖，使用管理员分配的 Agent。既有定时任务快照不变。
- 主仓验证：设置 `PYTHONPATH=src;tests`，运行 `uv run --no-sync pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/agent/test_personality.py`，5 项通过；`npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000 Agents.personality AgentNavigation`，14 项通过。
- 同步状态：部分同步（两仓人设来源一致，租户扩展回归未全绿）；租户定向角色页、人设调用和离线迁移通过，旧迁移夹具及已知人格准入替身失败保留在租户仓同名记录中。未发布或连接真实数据库。

### 2026-11-29（明确多条回复的 JSON 输出边界：已同步）

- 仓库：`agentBot`、`taobot-tenant`；先同步登记与设计，再明确普通回复和自动发言共用的多条回复 JSON 提示，禁止回显 QQ 时间、提醒和素材标记。
- 影响：模型仅生成可发送正文的 JSON 数组；真实来源时间由宿主在后续上下文渲染时添加。保留已要求的纯文本换行兼容和现有正文清理，不改关闭多条回复、Laya 决策报告、数据库结构和页面。
- 验证：两仓执行自动发言与多条回复定向 pytest、相关 Ruff 和差异空白检查，不连接真实 QQ 或模型。
- 实际结果：两仓 `services/multi_reply.py` 提示要求一个 JSON 字符串数组且元素不得回显上下文标记；`ai/context.py` 的来源说明以本轮回复协议为准，避免“只输出正文”被理解为纯文本要求。解析和发送路径不变。
- 验证结果：两仓 `uv run --no-sync ruff check src/agent_bot/services/multi_reply.py src/agent_bot/ai/context.py tests/unit/test_auto_speak.py` 通过。设置 `PYTHONPATH=src;tests`，执行 `uv run --no-sync pytest --no-cov -x -q tests/unit/test_multi_reply.py tests/unit/test_conversation_processor.py tests/unit/test_auto_speak.py tests/unit/test_session_context.py -k 'multi_reply or explicit_silence or empty_or_cleaned_reply or qq_history_adds' --disable-socket --allow-hosts=127.0.0.1,::1`，主仓 **158 passed**，租户 **159 passed**。未部署，未验证真实模型遵循率。

### 2026-11-29（移除 QQ 本轮处理时间系统提示：已同步）

- 仓库：`agentBot`、`taobot-tenant`；先同步登记与设计，再移除 QQ 模型请求中独立的处理时间说明及来源规则中的对应引用。
- 影响：普通文本和 Agent 不再收到该系统提示；消息自身的真实来源时间标签、QQ 来源与权限约束、人设、历史存储、页面和数据库不变。
- 验证：两仓离线检查提示组装、普通文本/Agent 路由与历史时间标签，执行相关文件 Ruff 和差异空白检查。
- 实际结果：删除 `services/chat/prompting.py` 的独立处理时间消息，移除 `ai/context.py` 来源规则中对处理时间的引用，保留来源权限规则及消息的真实来源时间。
- 验证结果：两仓对修改的五个 Python 文件执行 `uv run --no-sync ruff check`，均通过。设置 `PYTHONPATH=src;tests`，执行 `uv run --no-sync pytest --no-cov -x -q tests/unit/chat/test_prompting_limits.py tests/ai/test_routing.py tests/unit/test_session_context.py -k 'test_prompting_limits or qq_long_history or qq_history_adds or current_model_request_omits' --disable-socket --allow-hosts=127.0.0.1,::1`，主仓 **29 passed**，租户 **28 passed**。未连接真实 QQ 或模型，未部署。

### 2026-11-29（Agent 调用来源文案）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：将 `python:agent_bot_agent_run` 在调用记录列表和详情的用户可见来源文案显示为「触发」，保留数据库原始来源供核对。
- 影响：普通调用来源列、详情来源行及对应前端测试；不改归档来源值、筛选参数、调用分类、权限或运行行为。
- 验证计划：两仓定向 CallRecords 测试、TypeScript 类型检查和差异空白检查。
- 实际结果：列表和详情显示「触发」，悬停可核对旧标识；来源筛选仍按原始标识，已有业务来源名称不变。见 [来源筛选设计](docs/CALL_RECORD_SOURCE_DESIGN.md)。
- 验证：两仓 `npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000 CallRecords -t 'Agent 调用来源|来源筛选|显示心情决策'` 各通过 4 项，`npm --prefix web run typecheck` 和差异空白检查通过。
- 同步状态：两仓已同步，未构建发布资源或部署。

### 2026-11-29（QQ 多条回复兼容纯文本换行：已同步）

- 仓库：`agentBot`、`taobot-tenant`；先同步登记和归档设计，再改两仓共用的多条回复解析器及直接测试。
- 影响：开启多条回复时，模型的非 JSON 文本按非空行顺序投递，保留围栏代码块和既有条数限制；不改 JSON 的消息边界、关闭时的行为、页面或数据库。同步修正主仓 README 的回复说明。
- 验证：两仓前台运行多条回复解析和 OneBot 替身投递的定向 pytest、相关文件 Ruff 及差异空白检查，不连接真实 QQ 或模型。
- 实际结果：两仓 `services/multi_reply.py` 按纯文本可见行分条，跳过空行，围栏代码块保留为一条；有效 JSON、沉默和超限报错沿用现有规则，发送间隔不变。两仓同步更新 `docs/CONVERSATION_CONTEXT_DESIGN.md`。
- 验证结果：两仓 `uv run --no-sync ruff check src/agent_bot/services/multi_reply.py tests/unit/test_multi_reply.py tests/unit/test_conversation_processor.py` 均通过。设置 `PYTHONPATH=src;tests` 后执行 `uv run --no-sync pytest --no-cov -x -q tests/unit/test_multi_reply.py tests/unit/test_conversation_processor.py -k 'multi_reply or explicit_silence or empty_or_cleaned_reply' --disable-socket --allow-hosts=127.0.0.1,::1`，主仓 **149 passed、89 deselected**，租户 **150 passed、91 deselected**。
- 验证边界：OneBot 替身确认两行依次投递为两条，覆盖普通回复及工具回复；未连接真实 QQ 或模型，未部署。

### 2026-11-29（记忆中心汇总决策与日志）

- 仓库：`agentBot` 与 `taobot-tenant`；计划在记忆中心基础概况保留概要和召回统计，并增加按需展开的记忆决策与日志，复用现有调用详情和权限。
- 影响：记忆中心与统一归档的记忆分类；不调整会话记录、系统调用原有视图、记忆策略、统计口径或数据库结构。
- 验证计划：两仓离线检查分页与计数、记忆归档筛选、会话记录不变、租户边界、前端概况与日志详情及类型检查。
- 实际结果：两仓已同步；基础概况集中显示原有指标和概要，按需展开记忆决策、漏斗日志、摘要生成和知识审核回执。复用权限和详情；原会话记录及系统调用视图不变。见 [记忆漏斗](MEMORY_FUNNEL.md#基础概况汇总已实现)。
- 验证：两仓 `npm --prefix web run typecheck` 通过，`npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000 MemoryCenter CallRecords -t '基础概况汇总|记忆日志|分类失败|来源筛选|按需加载知识学习'` 各 7 项通过；定向 `uv run --no-sync pytest -q --no-cov tests/admin/test_ai_routes.py -k 'memory_record_category or record_source_filters or system_records_api' --disable-socket --allow-hosts=127.0.0.1,::1` 各 3 项通过（分次验证），租户版另通过 `tests/integration/test_admin_tenant_scope.py -k memory_log_category`。目标 Ruff 和 `git diff --check` 通过。
- 失败记录：首轮断言早于弹窗可见且有两处行长超限；加入摘要后分页测试曾假定日志固定占据开头两行。修正等待、行长和分页断言后均已通过。未部署，未运行全量测试；无来源标记的历史记录不补分类。

### 2026-11-29（记忆日志详情流程图）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：在系统调用的记忆日志详情按执行顺序展示宿主步骤和直接模型子调用，略过未执行的步骤。
- 影响：记忆日志详情、同会话归档关联及新语境分类的独立请求标识；不改数据库结构、业务策略、权限或普通调用详情。
- 验证计划：两仓离线验证旧日志关联、重放隔离、前端流程及 TypeScript 类型，并检查修改差异。
- 实际结果：两仓详情已增加可展开的竖向流程图，并按同会话的确切请求与动作关联语境分类和话题晋级审核；旧记录不回填，多个可能归属时显示无可核实的模型归档。见 [记忆漏斗设计](MEMORY_FUNNEL.md#调用排查)。
- 验证：两仓 `npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000 CallRecords -t '记忆日志|分类失败'` 各 3 项通过，`npm --prefix web run typecheck` 和改动 Python 文件 Ruff、`git diff --check` 通过。`uv run --no-sync pytest -q --no-cov tests/ai/test_call_records.py tests/unit/test_memory_context.py --deselect 'tests/unit/test_memory_context.py::test_promoted_topic_uses_tagged_memory_admission[save]' --disable-socket --allow-hosts=127.0.0.1,::1` 主仓 65 项、租户仓 67 项通过。
- 失败记录：首轮新增后端用例使用不支持 `rowcount` 的替身结算，改为在关联用例直接构造归档场景后通过。较宽验证两仓各有两项普通/Agent 关联响应展开可见性断言失败，以及一项人物演进测试因替身缺少 `enabled_learning_scopes` 未产生证据，均未修改对应逻辑。
- 同步状态：代码与设计已同步，较宽验证部分通过；未验证真实 MySQL、未构建发布资源或部署。

### 2026-11-29（会话记录按来源筛选）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：系统调用直接显示对应的中文业务名称；会话记录的普通调用与系统调用增加来源筛选，列表、计数和分页共用条件。
- 影响：会话记录页面和归档只读查询；不修改归档数据、表结构、决策配置或租户权限。
- 验证计划：两仓定向检查中文来源、筛选请求、筛选后的总数及分页，并核对旧归档来源。
- 实际结果：系统调用列表和详情直接显示业务名，系统调用按业务来源下拉筛选，普通调用显示并支持精确输入归档来源；`call_source` 在后端分页和计数前生效，游标绑定来源。见 [来源筛选设计](docs/CALL_RECORD_SOURCE_DESIGN.md)。
- 验证：两仓 `npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000 CallRecords -t '来源筛选|显示心情决策|显示语境来源'` 各通过 4 项；`npm --prefix web run typecheck` 均通过。
- 后端验证：两仓 `uv run --no-sync pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1` 定向运行 `tests/admin/test_ai_routes.py` 的 `test_record_source_filters_apply_before_paging_and_count`、`test_numbered_record_api_and_independent_count_keep_authentication`、`test_system_records_api_filters_and_validates_category` 各通过 3 项；改动的三份 Python 文件 Ruff 通过。首轮未标记来源判断对 SQLite 已解包字符串调用 `JSON_TYPE` 失败，修正后通过。
- 同步状态：两仓代码和设计已同步，使用 SQLite 离线替身验证，未验证真实 MySQL，未构建发布资源或部署。

### 2026-11-29（心情决策调用来源文案）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：将系统调用列表和详情的 `统一自动决策 · agent_mood` 显示为「心情决策」。
- 影响：仅改展示文案，不改其他决策来源、内部标识、接口或心情计分。
- 验证计划：两仓定向测试覆盖列表、详情与其他决策来源文案。
- 实际结果：系统调用列表与详情均显示「心情决策」，「统一自动决策 · 语境分类」不变；归档仍使用 `agent_mood`。
- 验证：两仓 `npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000 CallRecords -t '显示心情决策|显示语境来源'` 各通过 2 项。首轮主仓测试在弹窗可见前断言失败，改为等待可见后通过。
- 同步状态：两仓已同步，未构建发布资源或部署。

### 2026-11-29（角色心情读取保持数据库分数）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：让自然恢复在读取时把结算后的分数和恢复计时起点写回 `agent_bot_agent_mood`，再由角色概要读取已持久化的分数；保留每小时 2 分、80 分封顶和互动计分规则。
- 影响：两仓角色概要的当前心情读取；不改接口形状、权限和数据库结构。
- 实际结果：角色概要、对话上下文和 QQ 自动发言在读取到已到期的恢复时，在事务中写回分数和计时起点，提交后才返回；同一角色的互动写入使用相同的加锁顺序。未满一小时不改分，到 80 清空起点，不新增后台任务。
- 验证：两仓 `uv run --no-sync pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/agent/test_person_state.py tests/admin/test_evolution_routes.py::test_person_state_requires_auth_and_checks_agent` 分别通过 6、7 项，覆盖 79→80 写回和计时边界。首轮主仓路由缩进错误已修正；两仓 `uv run --no-sync ruff check src/agent_bot/evolution/store.py src/agent_bot/admin/agent_routes.py tests/agent/test_person_state.py` 均通过。
- 同步状态：两仓已同步通过离线检查；未连接真实 MySQL 或部署，无前端代码改动。

### 2026-11-29（精简租户 QQ 配置页）

- 仓库：`taobot-tenant`、`agentBot`。
- 计划：按截图移除租户 QQ 配置页的通用副标题、插件说明与运行状态卡、「管理我的 QQ」入口及表单前的授权提示；保留标题和设置表单。
- 影响：仅租户 QQ 配置页；不改授权、保存、工作空间及其他插件页面。主仓无该租户入口，不变更管理员界面。
- 验证计划：租户定向验证说明和卡片不渲染、表单仍按权限读写；主仓核对对应页面不存在。
- 实际结果：租户 QQ 页面直接显示标题和设置表单，不再挂载插件目录卡片和账号管理快捷入口；其他插件和工作空间不变。
- 验证和同步：`npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000 TenantConsole.qq` 通过 2 项，两仓相关 `git diff --check` 通过。主仓已核对没有租户 QQ 页面，同步记录，无对应代码改动；未构建或部署。

### 2026-11-29（人物档案按人物和条目级联展示）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：将共享档案按可明确识别的人物归纳为独立条目；角色概要左边展示人物，右边只展示所选人物的整理条目，不展示原始记忆。
- 影响：两仓角色概要、共享档案归纳和只读状态接口；保留现有表结构、共享范围、租户隔离和心情逻辑。旧纯文本档案不猜测拆分，等既有后台流程按共享证据重新整理。
- 验证计划：两仓离线验证归纳、旧档案重新整理与权限边界，并运行组件和角色导航测试、TypeScript 检查。
- 补充范围：同步联动接口的页面回归夹具；响应缺少档案字段或仍返回旧契约时，应显示格式错误，而不是让角色页崩溃。追加手机导航定向验证。
- 实际结果：档案按明确人物归纳为独立条目；点击人物只切换右侧内容，不重新读取，窄屏纵向排列。旧文本保留至下一次成功重整，期间页面提示等待整理。心情和档案仍共用原只读接口。
- 后端验证：两仓 `.venv\Scripts\python.exe -m pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/agent/test_person_state.py tests/admin/test_evolution_routes.py::test_person_state_requires_auth_and_checks_agent` 分别通过 6、7 项；改动文件 Ruff 检查通过。
- 前端验证：两仓 `npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000 PersonState AgentNavigation src/App.test.tsx`（租户仓追加 `TenantConsole.persona src/tenants/TenantApp.test.tsx`）分别通过 21、33 项；两仓 `npm --prefix web run typecheck` 通过。首轮发现长行、两字姓名自动插空格和手机导航旧夹具，均已修正；超出本次档案范围的 QQ 验证仍见其独立记录。
- 同步状态：两仓源码已同步并通过离线验证；未使用真实模型、未构建发布资源或部署。

### 2026-11-29（租户自管 QQ 与 B 站设置）

- 仓库：`taobot-tenant`、`agentBot`。设计先归档；本轮最小执行单元为 QQ，B 站单独实施。
- 计划：QQ 配置页展示本人租户的私聊开关、白名单、用户及群黑名单、自动发言目标群；只读菜单与保存权限分开，主人账号和 OneBot 接入仍由管理员维护。B 站后续按租户隔离扫码、账号与运行时使用，保留平台账号且不回退。
- 影响：租户插件菜单、QQ 业务配置读写及授权；主仓没有租户工作台，核对现有单实例 QQ 配置。QQ 单元不改表结构、部署或平台连接。
- 验证计划：租户仓使用两个租户验证隔离、撤权、过期修订、越权字段和 QQ 运行读取，前端验证授权读写；主仓运行对应 QQ 设置测试。
- 实际结果：租户「QQ 配置」可读取五项已按租户生效的业务字段；新增「编辑 QQ 业务设置」授权，沿用租户修订与配置事务，拒绝主人账号、连接字段和其他越权字段。私聊白名单保存与运行时使用同一号码规则。主仓已补单实例对应字段的回归用例，保留原有分类及管理员接口；B 站未实施。
- 验证：租户定向 Ruff 通过；`.venv/Scripts/pytest.exe tests/integration/test_tenant_persona.py -k 'qq_self_service or qq_access_policy or saved_tenant_auto_speak or admin_full_tenant_config' --no-cov -q --tb=short --allow-hosts=127.0.0.1,::1` 通过 4 项。`npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000 TenantConsole.qq TenantApp TenantManagement PluginNavigation` 为 31 通过（含 QQ 自助两项）、2 失败：`TenantManagement` 的分别保存权限用例在其 15 秒限制下超时；`TenantApp` 手机导航用例在 `PersonProfileCascade` 读取未定义的 `people.length` 后失败。
- 同步状态：部分同步，前端扩展回归未通过；按验证失败即停约束未重跑，租户类型检查和主仓验证未执行。主仓无租户工作台；不修改真实账号、数据库或部署。

### 2026-11-29（角色概要、配置与心情展示）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：先更新 `docs/PERSON_PROFILE_MOOD_DESIGN.md`，再将当前角色预览、心情和人物档案归入「角色概要」，将编辑表单独立为「角色配置」，心情卡片沿用工作台粉蓝主题。
- 影响：两仓管理端角色设定与租户工作台角色页；不改接口、权限、心情计分或保存流程。
- 实际结果：已同步同页分区；心情卡片突出分数与状态标签，保留端点标签及无障碍数值，宽屏在预览右侧，窄屏换行。租户只读角色页不展示编辑区。
- 验证：两仓运行 `npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000 PersonState AgentNavigation Agents.layout`（租户仓追加 `TenantConsole.persona`），分别通过 12 项与 16 项；两仓 `npm --prefix web run typecheck` 通过。首轮并行运行有 11 项 5 秒超时，串行验证均通过。主仓以离线数据检查了桌面和 390 px 窄屏预览。
- 同步状态：已同步并通过本地验证；未构建发布静态资源或部署。

### 2026-11-29（管理工作台登录保留 7 天）

- 仓库：`agentBot`、`taobot-tenant`。
- 实际结果：两仓按 `docs/ADMIN_LOGIN_SESSION.md` 实现固定 7 天的 HttpOnly 会话和主动退出；Windows 使用本机安装目录内独立的 WebView2 配置。密码不持久化，Bearer 接口、免登录模式、租户用户登录和独立入口不变。未改数据库、启动配置或发布版本。
- 后端：`python -m pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/admin/test_auth.py tests/admin/test_routes.py tests/admin/test_entrypoint.py::test_application_assembles_management_and_preserves_existing_routes tests/unit/test_updates.py::test_desktop_menu_prevents_duplicate_dialog_and_installer`，主仓 36 项、租户仓 35 项通过；改动文件 Ruff 通过。
- 前端：两仓 `npm --prefix web run typecheck` 和输出到临时目录的 `npm --prefix web run build -- --outDir <目录>` 通过。`npm --prefix web test -- --run src/App.test.tsx src/components/MediaUpload.test.tsx` 租户仓 23 项通过；主仓 21 项通过，手机底栏用例首轮触及 5 秒限制，随后 `npm --prefix web test -- --run --testTimeout 15000 src/App.test.tsx` 12 项全通过。
- 同步状态：实现已同步，扩展回归部分通过。额外运行完整 `test_entrypoint.py` 时，主仓两个正向 WS 用例在进入管理装配前报 `plugin qqbot prepare failed`；租户仓未知命令用例的帮助文本断言失败。这三项均未改动。未在实际 WebView2 窗口验收，未替换既有静态产物、重打包或部署。

### 2026-11-29（Python 项目依赖切换到清华 PyPI 镜像）

- 仓库：`taobot-tenant`、`agentBot`；用户确认仅切换 Python 项目依赖源，不更换容器镜像。
- 计划：先在两仓 `deploy/README.md` 归档方案，再设置 `pyproject.toml` 的 uv 默认索引为 `https://pypi.tuna.tsinghua.edu.cn/simple`，用 uv 同步更新 `uv.lock`。本地、CI 打包与 Docker 构建使用同一来源；保留 `--locked`，不加备用源。
- 实际结果：两仓的 `pyproject.toml` 与 `uv.lock` 已同步切换到清华源；容器镜像、Ruff、构建检查及 npm 源未改。
- 验证：两仓的 `uv lock --check --offline`、`uv sync --locked --extra dev --dry-run` 与 `git diff --check` 通过。与变更前的锁文件逐项比较，租户仓 117 个包、2852 个制品和主仓 112 个包、2017 个制品，包版本、制品文件名及 SHA-256 均未变；制品 URL 全指向清华源。另从该源实际下载租户锁定的 `packaging==26.3` wheel，散列与锁文件一致。
- 同步状态：已同步并完成本地验证；未提交、推送或触发流水线，Runner 访问及实际耗时仍待确认。`uv.lock` 内容变化会切换 CI 的缓存键。

### 2026-11-29（GitLab 打包环境跳过 pip 安装 uv）

- 仓库：`taobot-tenant`、`agentBot`；用户要求移除耗时的 `pip install uv` 步骤。
- 计划：先更新两仓 `deploy/README.md`，再把根流水线打包环境改为官方 `ghcr.io/astral-sh/uv:${UV_VERSION}-python3.12-trixie-slim`，使用镜像内置 uv，移除 pip 引导及其专用环境变量。
- 影响：仅打包作业的容器从 Debian Bookworm 换为 Trixie；Python 3.12、uv 0.11.2、锁定同步、uv 缓存、Ruff、包检查及最终运行镜像均保持原配置。
- 结果：两仓均已移除 pip 安装和对应变量，`package` 继承内置 uv 的镜像。GHCR Linux amd64 清单核对通过，镜像配置显示 Python 3.12.13 和位于 `/usr/local/bin` 的 uv/uvx。
- 本地验证：两仓用 PyYAML 校验实际镜像标签、无 pip 的引导命令及缓存键，并分别运行 `uv run --no-sync pytest -q --no-cov --allow-hosts=127.0.0.1,::1 tests/deploy/test_pipeline.py::test_ci_checks_gate_packaging_and_protected_image_publishing`，各 1 项通过。
- 同步状态：已同步并通过本次范围的本地验证。未推送或部署；Runner 拉取 GHCR 的可用性及实际耗时仍需新流水线验证，主仓上次记录的全仓 Ruff 告警不在本次修复范围。

### 2026-11-29（合并 Ruff 检查与 GitLab 打包作业）

- 仓库：`taobot-tenant`、`agentBot`；用户确认移除独立的 `python-check`，保留 Ruff 作为打包门槛。
- 计划范围：先在两仓 `deploy/README.md` 归档已确认的流程，再调整根目录 `.gitlab-ci.yml` 和直接对应的流水线契约测试。`package` 接收前端构建产物，只准备一次 CI Python 环境，先运行 Ruff，再构建并检查发行包。
- 影响：只影响后续流水线的作业编排；不改变前端检查、受保护 `master` 推送 HAR 的限制或运行中的服务。
- 实际结果：两仓均移除独立 `python-check`；`package` 仅依赖 `frontend-check` 并将 Ruff 放在 `uv build` 前，包检查及受保护 `master` 镜像推送条件不变。契约测试更新为当前的打包及镜像门槛，保留 Compose 断言。
- 验证：设置 `PYTHONPATH=src` 后，两仓运行 `uv run --no-sync pytest -q --no-cov --allow-hosts=127.0.0.1,::1 tests/deploy/test_pipeline.py::test_ci_checks_gate_packaging_and_protected_image_publishing`，各 1 项通过。`uv run --no-sync ruff check .` 在租户仓通过，主仓有 16 处既有告警（未使用导入 `F401` 与多余括号 `UP034`），均位于本次未修改的测试文件。
- 同步状态：**部分同步**（配置和定向测试均已同步，主仓全仓 Ruff 未通过）。未修复范围外告警，未触发新流水线或发布，未实测提速；已启动的 #673 不受此变更影响。

### 2026-11-29（修复 QQ 插件准备阶段缺少租户上下文依赖）

- 范围：租户仓补齐群近期上下文的租户解析依赖；主仓核对单实例 QQ 插件装配，不引入租户层。
- 结果：租户仓按接收 QQ 从当前租户存储解析群近期上下文归属；主仓单实例构造没有 `recent_context_tenant` 参数，无需改动运行代码。
- 验证：两仓设置 `PYTHONPATH=src` 后以 `.venv/Scripts/python.exe -m pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/integration/test_plugin.py::test_draw_command_is_registered` 各通过 1 项。租户首轮在插件加载后的自动发言启动阶段失败；同期代码接通新接口后复验通过。
- 同步状态：两仓已验证离线插件启动及命令注册；未连接真实 QQ、未重启运行实例、未发布。

### 2026-11-29（QQ 群自动发言运行时接入租户配置）

- 范围：租户仓自动发言运行时按可信 QQ 归属装配消息与定时模式、近期群快照及队列检查。主仓没有租户账号分配，不引入虚构租户，不取消独立单实例的固定 QQ 配置。
- 实际结果：两仓定时发言的正文来源保留实际在线 QQ 和最近成员身份；仍按本仓显式配置的机器人与目标群运行。租户仓已接通账号归属、热保存和队列复核。
- 验证：设置 `PYTHONPATH=src`，用 `uv run --no-sync pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1` 运行 `test_auto_speak.py`、`test_auto_speak_trigger.py`、`test_auto_speak_metadata.py`、`test_group_followups.py`，合计 67 项通过；`tests/integration/test_auto_speak_plugin.py` 4 项通过。首次关闭顺序测试另复现既有 NoneBug 资源跨事件循环，已改为由测试替身验证实际所有者的关闭调用顺序。改动文件 Ruff 通过。
- 同步状态：部分同步，共同的接收 QQ 来源已同步；单实例仓没有租户分配和租户业务存储，未移入该专属路径。未连接真实 QQ、未发布或部署。

### 2026-11-28（租户自动发言启用校验不再要求固定机器人 QQ）

- 范围：租户仓管理员租户完整配置启用自动发言时不要求单实例 QQ 字段；保留目标群和原有决策、上下文校验，不改运行调度。
- 主仓没有租户配置入口，仍要求固定机器人 QQ 和目标群。设置 `PYTHONPATH=src` 后运行 `uv run --no-sync pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/unit/test_config.py -k 'auto_speak'`，45 项通过；租户仓自动发言配置与保存回归 47 项通过，Ruff 通过。
- 同步状态：部分同步，已核对共同单实例行为，未移植租户专属校验或修改主仓运行代码。租户调度尚未接入对应配置，未部署。

### 2026-11-28（租户 QQ 记忆漏斗与 Agent 心情使用本租户配置：部分同步）

- 仓库：`taobot-tenant` 修复租户配置保存后的运行取值；`agentBot` 对照验证已有单实例行为，不引入租户层。
- 范围：租户记忆漏斗的开关、分类/晋级配置与互动心情的决策模型，从已授权的租户配置读取；按租户目录解析模型，不继承平台业务值。不改页面、表结构、心情规则、自动发言调度或知识审核后台。
- 验证计划：租户仓用两个租户和离线模型复现保存后的实际分类与评分，检查热更新、作用域及未配置模型；主仓运行对应的记忆和心情测试。两仓检查相关文件差异，租户仓检查改动 Python 文件 Ruff。
- 实际结果：租户保存后下一个合格 QQ 请求使用本租户的缓冲开关、模型与超时、晋级策略及归档授权；人物状态后台恢复租户范围后使用该租户的模型。缺模型或跨租户模型均不回退。主仓已有单实例等效行为，只同步说明。见 [记忆漏斗](MEMORY_FUNNEL.md) 和 [人物档案与 Agent 心情](docs/PERSON_PROFILE_MOOD_DESIGN.md)。
- 主仓验证：2026-11-29，`PYTHONPATH=src`，`.venv/Scripts/python.exe -m pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/unit/test_memory_context.py tests/agent/test_person_state.py tests/unit/test_core_runtime.py`，47 通过、1 失败。`test_promoted_topic_uses_tagged_memory_admission[save]` 的已有替身缺少 `enabled_learning_scopes`；未改范围外的人格学习用例，标记部分同步。
- 租户验证：相同离线选项运行 `test_tenant_persona.py`、`test_memory_context.py`、`test_person_state.py`、`test_async_evolution.py`、`test_core_runtime.py` 和 `test_evolution_routes.py`。新增端到端用例 1 项及回归 74 项通过（QQ 转移夹具补齐解绑清理后通过；跳过上述既有失败）；Ruff 通过。租户自动知识审核后台仍未接入；未运行实库、QQ 或上游模型，未发布。

### 2026-11-28（QQ 七项设置按接收账号的租户生效）

- 范围：租户仓 QQ 权限、主人账号、Agent 群成员 @ 工具和群聊自动发言的运行配置归属；不改数据库结构或平台接入设置。
- 计划：租户仓的 `chat_mention_tool_enabled`、`chat_auto_speak_groups`、`chat_allowed_users`、`chat_blocked_groups`、`chat_blocked_users`、`chat_allow_all`、`superusers` 均按 OneBot 账号的有效租户读取。主仓当前没有租户绑定与配置存储，核对同等单实例行为，不引入伪造的租户身份或平台兜底。
- 实际结果：租户仓第一独立单元接入 `chat_allowed_users`、`chat_blocked_groups`、`chat_blocked_users`、`chat_allow_all` 的实时访问、定时 Agent、轮询及投递；另三项的剩余路径尚未实施。主仓保留独立单实例配置，不改运行代码。
- 验证：主仓 `uv run --no-sync pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/unit/test_state.py tests/unit/test_ai_jobs.py tests/integration/test_plugin.py -k 'access_policy or blocked_messages or test_poller_advances_past_blocked_results'` 通过 6 项。租户仓定向 42 项通过、10 项失败；原鉴权方法也复现代表性定时工具适配器缺少 `prompt_contexts` 的失败。
- 同步状态：部分同步。主仓缺少租户绑定和配置存储，未移植租户运行机制；租户仓扩展回归未全部通过。

### 2026-11-28（租户筛选下模型列表返回 500：主仓行为已验证，部分同步）

- 范围与结果：`taobot-tenant` 修复租户筛选下的目录错误，仅为已可见模型按外键读取供应商名称和协议。`agentBot` 无租户筛选，其模型目录已采用同样的元数据查询，无代码同步项。
- 验证与剩余风险：设置 `PYTHONPATH=src` 后运行 `uv run --no-sync pytest -q --no-cov --allow-hosts=127.0.0.1,::1 tests/ai/test_catalog.py tests/admin/test_ai_routes.py`，主仓 26 项通过；两仓 `git diff --check` 通过。租户仓回归测试通过，扩展验证 42 通过、1 失败（与本次修改无关的知识学习记录领取失败，已用修改前目录代码复现）。未连接实际 MySQL 或发布。

### 2026-11-28（Agent 心情独立开关与性格评分：两仓实现，部分验证）

- 范围：`agentBot` 与 `taobot-tenant` 的 `0.7.3` 机器人配置、角色状态、心情评分及 QQ 自动发言联动。
- 结果：在「机器人配置 → 自动决策」新增默认开启的 `chat_auto_decision_mood_enabled`。关闭后不发起心情评分或注入分数，自动发言不再受心情影响；自动回复、问候与人物档案配置不变。评分参考本轮 Agent 性格；租户开关独立保存和使用，不新增 SQL 迁移。本轮不发布。
- 后端：`PYTHONPATH=src uv run --no-sync pytest --no-cov --allow-hosts=127.0.0.1,::1` 定向检查 `test_person_state.py`、`test_evolution_routes.py`、`test_auto_speak.py`、`test_runtime_reload.py`、`test_config.py`（租户另含 `test_tenant_persona.py`、`test_memory_context.py`）。主仓 295 通过，租户 342 通过、1 失败；本次改动相关用例均通过。
- 前端：`npm --prefix web test -- --run src/pages/Settings.test.tsx src/components/PersonState.test.tsx` 中本次用例通过；主仓 3 个、租户 2 个既有用例超过默认 5 秒，仅对这些用例用 `-t` 和 `--testTimeout 20000` 复核后全部通过。两仓 `npm --prefix web run typecheck`、改动文件 Ruff 与 `git diff --check` 通过。
- 未解决风险（部分同步：租户扩展验证未全绿）：`test_promoted_topic_uses_tagged_memory_admission[save]` 的既有替身未提供原本就需要的 `enabled_learning_scopes`，后台 `AttributeError` 导致未记录偏好；未修改无关学习逻辑或测试替身。未连接真实模型或 QQ。

### 2026-11-28（独立自动发言决策补记调用来源：两仓同步）

- 仓库：`agentBot`、`taobot-tenant`；归入 `0.7.3`，不发布。
- 计划与影响：独立 LLM 自动发言决策在归档时写入 `call_origin="auto_speak"`，系统调用页显示「独立自动发言决策」，不再回退为内部来源 `python:agent_bot_ai_session`。只影响来源展示，不改变调用、分类、模型、用量或权限；主仓持续智能体来源不变。
- 历史数据：新增 `auto-speak-call-origin-v1` 增量，仅对 `source='python:agent_bot_ai_session'`、`request_id` 以 `auto-decision-` 开头且原 `data` 无 `call_origin` 的记录补写；统一自动决策、失败说明及其它记录保持不变。无结构变更，初始化脚本不变。
- 实际结果：归档分支和页面文案已修改，回填增量已登记到 `database_upgrade.py` 与 `v0.7.3.sql`；持续智能体、统一自动决策、失败说明和其他来源不变。
- 本地资源：主仓源码已同步，但本地 editable 安装未刷新；运行前需执行 `uv sync --locked --extra dev --python 3.12 --reinstall-package taobot`。迁移资源读取逻辑未改。
- 验证结果：`uv run --no-sync pytest -q --no-cov --allow-hosts=127.0.0.1,::1 tests/ai/test_llm_auto_speak.py tests/ai/test_call_classification.py` 20 项通过；`tests/unit/test_database_upgrade.py -k "mood_recovery or release_071"` 2 项通过。前端新用例通过；`CallRecords.test.tsx` 全量 12 项通过、2 项失败（既有供应商响应可见性断言）。Ruff、TypeScript 类型检查、构建输入核对、`git diff --check` 和迁移登记核对通过。
- 边界：未连接 MySQL 实库、未构建静态资源或部署；历史回填在下次启动升级时执行。
- 设计见 [对话上下文设计 · 调用来源归档](docs/CONVERSATION_CONTEXT_DESIGN.md#调用来源归档)。

### 2026-11-28（Agent 心情单轮波动范围收窄为 `-3` 至 `+3`）

- 仓库：`agentBot`、`taobot-tenant` 同步修改自动决策的心情增量校验与提示词；不改自然恢复、主人倍率、分数上下限、数据库结构或接口。
- 影响：模型基础变化只接受 `-3` 至 `+3`；主人互动仍按既有规则加倍，但加倍后实际单轮变化也限制在 `-3` 至 `+3`。
- 验证计划：两仓运行人物状态定向测试，覆盖模型输入边界、主人倍率、实际波动上限和自然恢复；检查改动文件 Ruff 与 `git diff --check`。
- 实际结果：两仓共用同一边界约束模型输出和实际互动变化，主人倍率照常计算后限幅。文档见[心情设计](docs/PERSON_PROFILE_MOOD_DESIGN.md)。
- 验证：两仓设置 `PYTHONPATH=src` 后运行 `uv run --no-sync pytest -q --no-cov --allow-hosts=127.0.0.1,::1 tests/agent/test_person_state.py`，各 2 项通过；两仓改动文件 Ruff、`git diff --check` 通过。租户仓首轮 Ruff 的测试闭包变量告警修正后，追加 `-k configured_owner` 复验通过。未构建或发布。

### 2026-11-28（租户 Token 总量与每月固定模式：主仓未同步）

- 仓库：`taobot-tenant` 实施租户额度模式；`agentBot` 当前没有租户身份、归属、额度账本及管理页面，未同步。
- 影响范围：租户额度 API、实际模型请求校验、管理端与租户端额度展示，以及新库和既有库结构。主仓单实例接口与数据库不变。
- 实际结果与验证：租户仓已实现两种额度模式，额度定向验证及 SQLite 迁移通过，前端相关测试有一项权限切换超时，详见租户仓同题记录。主仓仅登记差异，未同步实现或运行同等功能测试；租户删除未实现。

### 2026-11-28（QQ 主人账号按租户配置：租户仓已完成，主仓未同步）

- 仓库：`taobot-tenant`；主仓 `agentBot` 没有租户配置层和租户 QQ 归属，继续使用单实例 `superusers`。
- 问题：`superusers` 属于启动静态字段，租户完整配置快照和 QQ 插件配置都不显示它，管理员无法为每个租户维护自己的主人 QQ；运行路径仍读取进程级平台主人列表，属于共享配置兜底。
- 本次范围：租户完整配置把 `superusers` 作为可覆盖静态字段，只在 QQ 分类显示和保存；未配置时使用空集合，不继承平台主人列表。新增按接收 QQ 查询所属租户主人列表的存储方法；QQ 事件权限、工具白名单、素材库授权、宿主工具、B站写工具、配置修改工具和回复后的心情主人倍率按接收 QQ 的租户主人列表判定；未分配 QQ 保留平台单实例行为，已分配但停用的 QQ 不回退平台值。
- 验证计划：两个租户分别保存不同主人列表并读回；平台 `chat_setting` 无租户行不被改写；QQ 页面显示 `superusers` 且机器人配置页不显示；对应 QQ 的 `/new`、配置修改工具、宿主工具和心情主人倍率按租户值放行或拒绝；运行 Ruff、定向 pytest、前端类型检查和相关页面测试后回填结果。
- 实际结果与验证：租户仓已完成：租户配置快照和保存包含 `superusers`，QQ 页面显示并提交，机器人配置页不显示；运行路径按接收 QQ 读取租户主人，未分配 QQ 才使用平台单实例主人。租户仓 12 项租户配置、64 项配置/宿主/工具、3 项人物状态、54 项演化服务、84 项会话上下文、13 项自动决策、15 项插件、3 项 B站写工具测试及前端 55 项测试通过，Ruff、类型检查和 `git diff --check` 通过；详细命令与既有无关失败见租户仓同题记录。主仓未实现租户归属和同等测试。
- 主仓状态：未同步。主仓没有租户归属、租户配置接口和租户页面，不能把单实例主人列表伪装成租户隔离实现。

### 2026-11-28（自动发言目标群接受短数字群号：两仓修复）

- 仓库：`taobot-tenant`、`agentBot`。
- 问题：管理员在 QQ 配置保存自动发言目标群 `["123"]` 时，后端以“必须填写有效的 QQ 群号”拒绝；群号校验额外要求至少 5 位数字，用户确认的短数字群号无法保存。
- 本次范围：`chat_auto_speak_groups` 只接受 1–20 位、首位非零的纯数字群号，允许 `123` 等短群号；仍拒绝前导零、超过 20 位和非数字值。`chat_auto_speak_bot_id`、OneBot 账号等其他 QQ 标识校验不变。
- 验证计划：两仓更新自动发言配置单测，覆盖 `123` 可保存及前导零、超长、非数字仍被拒绝；租户完整配置测试改用 `["123"]` 验证真实保存路径；运行 Ruff 和两仓定向 pytest 后回填结果。
- 实际结果：`chat_auto_speak_groups` 已接受 `["123"]`；前导零、超过 20 位和非数字值仍返回配置校验错误。租户完整配置保存测试实际写入并读回 `["123"]`。
- 验证：租户仓自动发言配置定向测试 14 项、租户完整配置保存测试 1 项、Ruff 通过；主仓自动发言配置定向测试 13 项、Ruff 通过。

### 2026-11-28（租户删除无效自动发言机器人 ID，目标群归入 QQ：租户仓已完成，主仓未同步）

- 仓库：`taobot-tenant`；主仓 `agentBot` 没有租户配置接口，继续保留单实例自动发言配置。
- 本次范围：租户仓从租户配置和 QQ 插件页删除 `chat_auto_speak_bot_id`，将 `chat_auto_speak_groups` 归入 QQ 分类；主仓不修改单实例字段或页面。
- 验证计划：租户仓后端与前端定向测试、类型检查；主仓仅核对文档与既有单实例配置。
- 实际结果：主仓未修改。租户仓快照和保存接口已排除 `chat_auto_speak_bot_id`，提交该字段返回 422；`chat_auto_speak_groups` 只在 QQ 分类展示和保存。主仓继续保留单实例自动发言字段，不引入租户分类页面。
- 验证：租户仓后端定向测试 1 项、`ruff check`、TypeScript 类型检查、`Settings` 28 项、`PluginNavigation` 15 项和 `App` 12 项均通过；主仓无代码改动，未运行主仓测试。
- 同步状态：未同步。按用户确认，主仓不需要租户分类编辑；主仓没有租户配置接口或租户修订，不能将单实例配置视为租户隔离实现。租户仓自动发言运行时目标选择仍未按租户隔离。

### 2026-11-28（机器人名称归回机器人配置层：主仓未同步）

- 仓库：`taobot-tenant`；主仓 `agentBot` 没有租户机器人配置页，继续使用单实例配置。
- 本次范围：租户仓把机器人名称与触发别名从 QQ 分类移到机器人基础/快速配置，QQ 插件页不再显示该字段；主仓不增加租户入口，不修改单实例配置。
- 验证计划：租户仓定向页面测试和类型检查；主仓仅核对文档与既有单实例配置。
- 实际结果：主仓未修改；租户仓机器人名称与触发别名已出现在“机器人配置”的基础/快速设置，QQ 插件页仍只保留 QQ 分类且不显示名称。主仓继续使用单实例配置。

### 2026-11-28（QQ 插件配置仅保留 QQ 分类：主仓未同步）

- 仓库：`taobot-tenant`；主仓 `agentBot` 没有租户插件配置页，继续使用单实例 QQ 配置。
- 本次范围：租户仓“QQ 配置 → 配置”只保留 QQ 分类，不再显示非 QQ 分类；主仓不增加租户分类入口，不修改单实例配置。
- 验证计划：租户仓定向页面测试和类型检查；主仓仅核对文档与既有单实例配置。
- 实际结果：主仓未修改；租户仓 QQ 插件页只显示 QQ 分类，单分类导航隐藏，非 QQ 设置不再出现在该页。主仓继续使用单实例 QQ 配置。

### 2026-11-28（QQ 专属配置归入 QQ 插件页：主仓未同步）

- 仓库：`taobot-tenant`；主仓 `agentBot` 没有租户配置页和租户选择，继续在单实例“QQ 配置”中维护 QQ 字段。
- 本次范围：租户仓管理员“机器人配置”隐藏 QQ 分类及快速设置中的 QQ 访问权限分组，QQ 专属字段只在租户“QQ 配置 → 配置”中编辑；机器人名称随后按上一条归回机器人配置层。主仓不增加租户入口，不修改单实例配置行为。
- 验证计划：租户仓前端定向测试和类型检查；主仓仅核对文档与既有单实例配置，不把该租户页面差异视为主仓能力。
- 实际结果：主仓未修改。主仓没有租户选择或租户机器人配置页，继续在单实例“QQ 配置”维护 QQ 字段；该分类拆分只适用于租户仓。租户仓已通过类型检查及 `App.test.tsx`、`PluginNavigation.test.tsx`、`Settings.test.tsx` 定向测试。租户仓 QQ 插件页随后按上一条要求只保留 QQ 分类。

### 2026-11-28（QQ 插件配置改为租户完整分类设置：主仓未同步）

- 仓库：`taobot-tenant`；主仓 `agentBot` 没有租户插件配置、租户修订或对应接口，继续使用单实例 QQ 配置，不伪造租户范围。
- 本次范围：租户仓把“QQ 配置 → 配置”从名称与私聊白名单两项专用表单改为租户完整分类设置；主仓不增加对应页面、接口或数据库字段。
- 验证计划：主仓核对现有 QQ 配置与单实例保存，运行类型检查和定向页面测试；租户能力未同步。
- 实际结果：本轮未修改主仓。主仓没有租户选择、租户修订或 `/api/v1/tenants/{id}/config`，继续在“QQ 配置”使用单实例保存，不增加租户分类入口，也不把平台配置伪装成租户配置。租户仓该入口默认打开“QQ”分类，随后按更新要求只保留 QQ 分类，属于租户专属能力，未同步。

### 2026-11-28（管理员租户完整机器人配置：租户仓必需能力，主仓未同步）

- 仓库：`agentBot`、`taobot-tenant`；租户仓新增管理员按租户读写完整机器人业务配置并移除平台业务配置页。主仓没有租户管理架构，继续使用单实例完整配置，未同步 `Settings` 的租户模式，不伪造租户范围。
- 最新确认：业务设置按租户隔离，管理员逐个租户查看编辑完整设置和权限，租户只编辑获准子集；启动基础设施和平台连接不进入租户业务值。
- 本次范围：租户仓新增 `GET/PATCH /api/v1/tenants/{id}/config`，复用租户修订和 `chat_setting.tenant_id`，快照使用启动静态基础与运行默认值，不读取平台动态值。主仓不增加租户接口、数据库字段或页面入口，保留平台单实例完整配置。
- 验证计划：主仓验证 `Settings` 既有完整配置编辑与类型检查；租户仓验证完整快照隔离、静态拒绝、前端多分类一次保存、未选租户不请求以及租户子集。完成后回填两仓实际结果和同步状态。
- 实际结果：租户仓已移除平台业务配置页和双页签，管理员必须选择具体租户后按分类编辑完整业务字段；主仓未修改 `App.tsx`、`Settings.tsx` 或新增租户模块，仍以平台入口编辑单实例配置。主仓此前仅隐藏不参与鉴权的 `chat_allowed_groups` 输入，不改变平台 API 或数据库。
- 验证：主仓 `npm --prefix web run typecheck` 通过；`npm --prefix web test -- --run src/pages/Settings.test.tsx -t "记忆、QQ 接入" --maxWorkers=1 --testTimeout=25000` 1 项通过；`npm --prefix web test -- --run src/App.test.tsx -t "管理员无需切换平台表单即可修改并保存平台配置" --maxWorkers=1 --testTimeout=25000` 1 项通过。
- 同步状态：未同步。主仓没有租户配置接口、租户修订、租户业务配置页或运行时租户路由；不将单实例平台配置视为等价实现。租户仓运行时仍未全量隔离，详见租户仓记录。

### 2026-11-28（业务配置按租户隔离：QQ 保存先行，整体未完成）

- 仓库：`agentBot`、`taobot-tenant`；同步下线不参与鉴权的 `chat_allowed_groups` 编辑入口，保留历史值和平台 API 兼容。
- 主仓保持单实例 QQ 配置及一个保存按钮，不增加租户 UI。按用户最新确认，租户仓不新增 QQ 平台业务配置，选定租户后由管理员单次保存；总体租户化和租户可编辑字段尚未完成，主仓无对应租户架构。
- 验证计划：两仓 QQ 配置页面定向测试、类型检查及差异空白检查；单独验证租户事务与隔离。不改变群聊黑名单或私聊用户白名单鉴权。
- 实际结果：主仓隐藏无效群名单输入，保留历史值、平台 API 兼容和原单实例保存；租户 QQ 表单无平台业务入口，选定租户后一次保存已支持的别名和私聊用户白名单。管理员完整租户字段及租户部分字段授权仍待迁移，租户专属接口未同步主仓（主仓无租户架构）。
- 验证：主仓 `npm --prefix web test -- --run src/pages/Settings.test.tsx --maxWorkers=1 --testTimeout=25000 -t '记忆、QQ 接入'` 1 项通过；两仓类型检查和目标文件 `git diff --check` 通过。租户后端定向 4 项通过，按最新要求撤销 QQ 平台页后，受影响的前端定向 3 项通过。未部署。

### 2026-11-28（Agent 心情自然恢复：`0.7.3`，两仓实现同步）

- 仓库：`agentBot`、`taobot-tenant`；实现及迁移归入 `0.7.3`，同步更新版本声明，不发布。
- 计划与影响：Agent 心情低于 80 时每满一小时增加 2 点，到 80 停止；高于 80 不因恢复规则而下降。角色设定、对话上下文和 QQ 自动发言沿用同一心情读取口径，互动计分不变。
- 验证计划：两仓用离线时钟和 SQLite 验证整小时边界、80 分上限、高分不变、重启与互动叠加，并核对 MySQL、SQLite 初始化与迁移结构。
- 实际结果：两仓心情读取和互动写入共用恢复计算，保留未满一小时的进度，不新增后台任务。`agent-mood-recovery-v1` 保留既有分数及互动记录，低分从升级时起算；初始化 SQL、资源声明和版本声明已同步。见[心情设计](docs/PERSON_PROFILE_MOOD_DESIGN.md)和[升级说明](sql/UPGRADE-0.7.3.md)。
- 主仓验证：设置 `PYTHONPATH=src`，运行 `uv run --no-sync pytest -q --no-cov --allow-hosts=127.0.0.1,::1 tests/agent/test_person_state.py tests/agent/test_release.py tests/unit/test_database_upgrade.py tests/unit/test_auto_speak.py tests/admin/test_evolution_routes.py -k 'mood or person_state or package_versions_match or patch_release_preserves_completed or memory_buffer_upgrade'`，16 项通过；租户仓对应定向 17 项通过。两仓改动文件 `uv run --no-sync ruff check`、`uv run --no-sync python tools/ci/check_build_inputs.py --root .`、`git diff --check` 通过。
- 验证限制：首轮 Ruff 发现查询行超长，断行后通过。首轮 MySQL 替身在到达本次迁移前失败：主仓执行历史 `agent-media-models-v1` 失败，租户仓夹具引用已归档的 `comfy-plugin.sql`。本次核对 MySQL 增量与初始化的列定义，实际升级走独立 SQLite 库；未连接 MySQL 实库，未构建或发布。

### 2026-11-28（QQ 机器人名称与触发别名按租户保存：主仓无对应租户能力）

- 范围：`taobot-tenant` 修复 QQ 别名的单租户配置和触发；`agentBot` 不含租户接口，保留现有单实例别名保存、热刷新和触发机制，不引入假租户。
- 验证计划：主仓跑 `tests/unit/test_bot_names.py` 与 QQ 配置页面定向用例，分别核对保存、热更新和触发；租户能力未同步。
- 实际结果：不修改主仓代码。设置 `PYTHONPATH=src` 后运行 `uv run --no-sync pytest -q --no-cov --allow-hosts=127.0.0.1,::1 tests/unit/test_bot_names.py` 四项通过；`npm --prefix web test -- --run src/pages/PluginNavigation.test.tsx -t 'QQ 插件页独立管理接入' --maxWorkers=1 --testTimeout=25000` 一项通过。租户接口、页面和运行时能力未同步，未构建或部署。

### 2026-11-28（禁止全部租户插件配置：主仓无对应租户能力）

- 范围：`taobot-tenant` 撤销插件的全部租户配置表单与 QQ 白名单批量接口，保留平台 QQ 账户管理和单租户插件配置；机器人配置的批量保存不变。
- 主仓 `agentBot` 无对应租户筛选或批量接口，计划不改主仓单实例插件代码，定向验证既有 QQ 配置页面。
- 实际结果：租户仓已移除全部租户插件配置入口及 QQ 白名单批量写入；主仓只保留既有单实例配置，租户接口和页面未同步。主仓 `npm --prefix web test -- --run src/pages/PluginNavigation.test.tsx -t 'QQ 插件页独立管理接入' --maxWorkers=1 --testTimeout=25000` 一项通过；两仓 `git diff --check` 通过。未构建或部署。

### 2026-11-28（QQ 私聊白名单按租户保存并鉴权：未同步）

- 范围：租户仓修复按接收 QQ 归属保存和读取的私聊白名单（消息、戳一戳和离线文件），并在「全部租户」二次确认后替换每个租户的名单。主仓缺少租户管理和数据归属，本次不变更平台私聊白名单。
- 验证计划：核对主仓既有访问策略和本文档差异，不将单实例测试视为租户验收。
- 实际结果：主仓已有单实例白名单，不改代码；`git ls-files -- 'src/agent_bot/tenants/**' 'web/src/tenants/**'` 无匹配，租户能力未同步。设置 `PYTHONPATH=src` 后运行 `uv run --no-sync pytest -q --no-cov --allow-hosts=127.0.0.1,::1 tests/unit/test_state.py -k access_policy`，4 项通过。直接校验 JSON 时首轮导入路径写错；改用 `agent_bot.admin.models.SettingsUpdate` 后确认 `['12321']` 能解析为平台白名单。`git diff --check -- VERSION_DIFFERENCES.md` 通过。
- 页面调整计划：租户仓把白名单并回 QQ 插件配置的字段列表，验证分类位置、租户切换和批量确认；主仓无对应租户页面和接口，保持单实例配置，仅核对差异。
- 页面调整核对：`git ls-files -- 'src/agent_bot/tenants/**' 'web/src/tenants/**'` 无匹配，`git diff --check -- VERSION_DIFFERENCES.md` 通过；主仓未改代码，无对应页面可验证，租户页面调整未同步。

### 2026-11-28（租户独立设置只保留常用设置和自动回复：未同步）

- 范围：`taobot-tenant` 收敛单租户、批量和租户工作台共用的配置表单；主仓没有租户表单，不移除平台 LLM 设置。
- 核对：`git ls-files 'src/agent_bot/tenants/**' 'web/src/tenants/**'` 无匹配，`git diff --check -- VERSION_DIFFERENCES.md` 通过。主仓未改功能，无对应租户表单验收。

### 2026-11-28（QQ 账户列表不受管理员租户筛选）

- 范围：租户仓拆分 QQ 账户列表与插件配置的租户筛选；主仓无租户切换，保留既有全局 QQ 账户列表，不改功能。
- 实际结果：平台 QQ 账号管理在两仓均不受租户筛选；主仓单实例不适用租户配置页签，租户能力未同步。
- 验证：`npm --prefix web test -- --run src/pages/PluginNavigation.test.tsx -t 'QQ 插件页独立管理接入' --maxWorkers=1 --testTimeout=20000` 一项通过，本文档 `git diff --check` 通过。

### 2026-11-28（全部租户机器人配置批量保存与二次确认：未同步）

- `taobot-tenant` 增加现有租户机器人配置的局部批量写入；平台配置仍独立。主仓无对应租户入口与存储，本次不改变单实例行为。
- 核对结果：主仓 `git ls-files 'src/agent_bot/tenants/**' 'web/src/tenants/**'` 无匹配，`web/src/App.tsx` 仍挂载原有平台配置表单；`git diff --check -- VERSION_DIFFERENCES.md` 通过。无对应租户功能，未执行主仓租户验收。

### 2026-11-28（恢复管理员完整配置与租户独立编辑）

- 仓库：`taobot-tenant` 恢复租户管理员完整配置；`agentBot` 保留现有单实例完整配置，不改行为。
- 验证：主仓 `npm --prefix web test -- --run src/App.test.tsx -t '管理员无需切换平台表单即可修改并保存平台配置' --maxWorkers=1` 一项通过，本文档 `git diff --check` 通过。主仓无对应租户页签，租户独立配置能力仍未同步。

### 2026-11-28（管理员机器人配置入口绑定租户：由恢复完整配置记录纠正）

- 范围：`taobot-tenant` 管理员「机器人配置」改为先选择租户，只使用已有单租户设置接口；不再在该页修改平台配置。
- 实际结果：租户仓第一执行单元已通过入口回归；主仓无对应租户入口与接口，未同步实现，单实例配置保留。
- 验证：主仓 `git ls-files 'src/agent_bot/tenants/**' 'web/src/tenants/**'` 无匹配，`git diff --check -- VERSION_DIFFERENCES.md` 通过；未执行主仓租户功能验收。

### 2026-11-28（机器人与各插件配置按租户隔离：要求已确认，运行时未完成）

- 仓库：`taobot-tenant`；`agentBot` 同步记录差异，不改主仓单实例行为。
- 范围：租户版全部机器人配置及各插件业务配置必须按租户读、写和生效；租户筛选、菜单授权及插件进程状态不等于配置隔离。本次仅登记要求，不改代码、数据库或部署。
- 实际结果：租户仓已更新协作规则及租户模块说明，源码仍有平台共享配置读取；主仓当前无对应租户工作台或租户模块，租户隔离实现未同步，不将单实例配置视为等效实现。
- 验证：核对主仓 `git ls-files 'src/agent_bot/tenants/**' 'web/src/tenants/**'` 无匹配；`git diff --check -- VERSION_DIFFERENCES.md` 通过。仅文档更新，未执行运行时验收。

### 2026-11-27（QQ Agent 失败回复携带 Token 用量：已同步）

- 仓库：`agentBot` 与 `taobot-tenant` 同步。
- 范围：已结束模型轮次上报的用量在 Agent 失败时仍写入调用记录，并随现有 QQ 失败提示返回原会话；未知用量不填零，不重跑模型或工具。不改租户结算入口、页面或数据库结构。
- 验证：两仓离线模拟工具轮产生用量后收尾失败，验证终态、用量和原会话投递；租户仓额外验证额度结算，检查目标 Ruff 与差异。
- 实际结果：Agent 失败事件、调用归档及原 QQ 会话的固定失败提示使用同一份已知用量；未收到供应商用量时不虚报。设计见 [QQ Agent 失败反馈](docs/CONVERSATION_CONTEXT_DESIGN.md#qq-agent-失败反馈)。
- 验证结果：以 `PYTHONPATH=src` 执行 `uv run --no-sync pytest -q -x --no-cov --allow-hosts=127.0.0.1,::1`，定向选择 `test_service.py`、`test_plugin.py`、`test_conversation_processor.py` 的失败归档、跨轮用量、超时及固定通知用例，主仓 37 项通过。租户仓额外选择 `test_tenant_token_quota.py` 的 `agent_finished_rounds_keep_reported_usage`：首轮 38 项通过、1 项失败（工具异常被现有逻辑转换成回执，未终止执行）；改用收尾模型超时模拟终态失败后，额度用例 2 项复验通过。目标 `ruff check` 与差异空白检查通过。
- 边界：未部署、未调用真实模型或重发历史 QQ 请求；不从轮次数估算历史 Token，也不补造未上报的用量。

### 2026-11-27（暂停习惯演化与调用来源文案：已同步，定向验证通过）

- 仓库：`agentBot` 与 `taobot-tenant` 同步。
- 范围：普通对话后台在模型判断前读取通用和当前角色的演化开关；适用范围都关闭时不调用模型，仅向开启范围提交反馈，写入仍复核暂停状态。不改心情评分、已有记录或数据库结构。
- 页面：系统调用显示「记忆漏斗」「语境分类」，记忆中心显示「记忆漏斗概要」；仅调整显示，不改来源标识和处理逻辑。
- 设计见 [普通对话的习惯演化暂停](docs/HABIT_EVOLUTION_PAUSE.md)。
- 两仓后端各通过 15 项：`uv run --no-sync pytest --no-cov --allow-hosts=127.0.0.1,::1 tests/agent/test_async_evolution.py tests/agent/test_evolution_service.py --tb=short`。首次使用 `--disable-socket` 阻止了 Windows 异步测试初始化；测试改为仅允许回环地址。两仓相关 Python 文件的 `ruff check` 和修改范围的 `git diff --check` 均通过。
- 两仓前端各通过 5 项：`npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000 -t '语境来源|记忆日志筛选|记忆中心按需|在长期记忆栏目|分别显示临时话题' src/pages/CallRecords.test.tsx src/components/MemoryCenter.test.tsx`。首次运行两个文件的全部测试时，两项记忆中心用例超时（定向验证通过），另有两项供应商响应可见性断言失败，未改动供应商响应展示。

### 2026-11-27（QQ 回复分流与未回复上下文：已同步）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划与影响：模型上下文只保留未回复消息的正文，不再渲染未回复宿主备注；@ 本机器人及配置的关键词命中不进入自动回复，其他群消息仍按已有自动回复规则运行。保留内部投递状态，不改写历史数据库。
- 验证：两仓运行会话历史、QQ 消息分流和普通群消息自动决策的离线定向测试，再检查目标文件 Ruff 与差异。
- 实际结果：会话历史与新生成的压缩输入不再拼接未回复备注；现有事件重读也不显示该字段。句中 @ 本机器人走直接聊天，关键词命中复用直接回复的匹配规则；普通群消息的自动回复策略不变。
- 验证结果：两仓执行 `uv run --no-sync pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/unit/test_session_context.py tests/unit/test_auto_speak.py tests/unit/test_automatic_decision.py tests/integration/test_plugin.py -k 'unanswered or context_threshold_compresses or finish_failed_request or automatic_reply_strategy or direct_chat_enqueues or natural_chat_replies_to_bot_mention or recent_group_context_skips_nickname_and_keyword or recent_group_context_does_not_trigger_on_native or passive_plain_group_text or group_keyword_reply_uses_llm or message_auto_speak_skips'`，首轮各 36 项通过、4 项失败（群历史断言漏发言人前缀、@ 测试缺 Agent 名称替身）；修正后将文件限定为 `test_session_context.py` 和 `test_plugin.py`，用 `-k 'unanswered_state_is_persisted or natural_chat_replies_to_bot_mention'` 复验各 6 项通过。目标 `ruff check` 与 `git diff --check` 通过。
- 状态与风险：两仓已完成离线验证，未部署、未连接真实 QQ 或模型；不改写历史数据库或已生成的摘要。

### 2026-11-27（记忆维护间隔可配置）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划与影响：在管理员记忆设置新增维护间隔，默认 3600 秒；两种现有维护入口共用此值，不改到期规则、每日复盘或人物档案。
- 验证：两仓离线检查配置默认值和边界、独立 Worker 调度与 QQ 清理周期，以及改动文件 Ruff 和差异。
- 实际结果：两仓共用数据库配置 `chat_memory_maintenance_interval_seconds`，可设 60 至 86400 秒。独立 Worker 刷新后按上次完成时间重算；QQ 后台从下一轮等待起用新值。无 SQL 迁移。
- 验证结果：两仓 `uv run --no-sync pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/admin/test_settings.py tests/jobs/test_memory_worker.py tests/unit/test_qqbot_plugin.py -k 'memory_maintenance or test_memory_worker'` 各 19 项通过；首次 Ruff 报配置名称中的全角括号和长横线，修正后改动文件 Ruff 与 `git diff --check` 均通过。
- 状态与风险：两仓已同步并完成离线验证，未部署、未连接真实 QQ 或模型；人物档案不受此配置控制。

### 2026-11-27（QQ 回复不发送上下文时间标签）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划与影响：保留模型可见的时间上下文，在来源规则中明确不得照抄时间标签，并在现有回复清理边界移除该标签。单条、分条和文本文件回复均不发送标签，不改时间记录或普通时间表述。
- 验证：两仓离线验证标签不会占正文预算、进入实际消息或文件，只有标签的回复仍报错；检查模型上下文时间、目标 Ruff 与差异。
- 实际结果：两仓在 QQ 来源提示和共用正文清理处实施；`[YY-MM-DD HH:MM]` 留在模型上下文，投递正文和文件保留普通日期、时间及换行。
- 验证结果：`uv run --no-sync pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1` 定向运行 `test_conversation_processor.py` 的内部标签与空正文用例、`test_long_reply_files.py` 的排队文件用例、`test_routing.py` 的 QQ 历史限额用例及 `test_prompting_limits.py`，主仓 47 项、租户仓 46 项通过；目标 `ruff check` 通过。
- 状态与风险：离线模拟验证通过，未部署、未连接真实 QQ 或模型；不改写已经发送的消息。

### 2026-11-27（QQ 近期群聊持久化时间修复）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划与影响：修复持久化群快照不接收 `message_time` 导致的写入失败；在原有 JSON 内保存成员事件时间和机器人投递确认时间，不改表结构、旧消息正文、去重或有效期。
- 验证：两仓离线验证持久化重读、旧记录、长回复预算和非法时间，检查目标 Ruff 与差异。
- 实际结果：两仓同步保存带时区的来源时间；重读和裁剪保留时间，旧记录仍无前缀，规范同步说明，无需 SQL 迁移。
- 验证结果：两仓 `uv run --no-sync pytest -q --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/unit/test_memory_store.py -k 'group or confirmed_large_reply'` 各 11 项通过；目标 `uv run --no-sync ruff check src/agent_bot/memory_store.py tests/unit/test_memory_store.py` 通过。
- 状态与风险：未部署，未连接真实 QQ 或生产库。旧版严格校验 JSON 字段，不能读取含新时间字段的快照。

### 2026-11-27（QQ 上下文时间前缀改用冒号）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划与影响：QQ 模型上下文时间格式改为 `[26-11-27 17:14]`，仅更换时分分隔符；同步设计和精确格式断言，不改时间来源、时区或实际回复。
- 验证：两仓运行时间前缀相关定向用例及差异检查。
- 实际结果：两仓共用时间格式器均已改为冒号，设计与格式断言同步。`uv run --no-sync pytest -q --no-cov` 时间前缀定向用例每仓 16 项通过，目标 `ruff check` 和 `git diff --check` 均通过；未部署。

### 2026-11-27（QQ 对话上下文逐条时间前缀）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：按确认的 `[26-11-27 17-14]` 格式，为模型上下文中有来源时间的当前消息、近期群聊、会话历史及短期召回添加北京时间前缀；另标明本轮处理时间。
- 影响：只改变模型所见文本及新入站历史的来源时间元数据，不回写原消息，不改 QQ 发出的正文、页面、表结构、权限和记忆生命周期。
- 验证：两仓离线定向覆盖时间格式、午夜跨天、已确认发送、缺少原时间及普通文本/Agent 共用的模型上下文；检查目标 Ruff、Markdown 和差异。
- 实际结果：当前发言、近期群聊、会话历史和短期召回按北京时间加前缀，本轮处理时间独立注入；旧入站无可证来源时间时不补写，助手沿用持久投递确认时间。时间标签计入模型预算，长消息仍保留素材标识。
- 验证结果：两仓首次 `uv run --no-sync pytest` 定向验证各 7 项失败，涉及测试调用不支持的参数、旧断言未计入本轮系统消息及群集成替身缺少 Agent；修正后受影响的群投递、队列和会话断言通过。最终以 `--no-cov --disable-socket --allow-hosts=127.0.0.1,::1` 重测路由、提示词预算和历史时间相关用例，主仓 29 项、租户仓 28 项通过；目标 `ruff check` 通过。
- 状态：两仓同步并完成离线定向验证，未部署，未用真实 QQ 或模型验证。

### 2026-11-27（对话上下文时间规范草案）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：同步草拟 QQ 普通文本和 Agent 对话的时间上下文规范，区分本轮处理时间、消息事件时间与时区；仅新增设计文档及其 Git 忽略例外。
- 影响：仅设计归档，不修改运行逻辑、页面、配置或数据库；不调整记忆到期和定时执行规则。
- 验证：两仓限定本次文档范围执行 `git diff --check`，核对 Markdown 内容一致及设计文档未被忽略。
- 实际结果：同步新增 `docs/CONVERSATION_CONTEXT_DESIGN.md` 草案和对应 Git 忽略例外，未修改运行逻辑。
- 验证结果：两仓 `git diff --check -- .gitignore VERSION_DIFFERENCES.md` 通过；`Get-FileHash` 与 `git ls-files --others --exclude-standard` 确认两份草案一致且未被忽略。未跟踪文档的 `git diff --no-index --check` 返回差异状态 1，改由 PowerShell 核对标题、行尾空白和末尾换行，检查通过。
- 状态：草案已同步，待确认；尚未确定可复用的会话时区来源，未实施运行时注入。

### 2026-11-27（人物档案决策输出预算修复）

- 仓库：`agentBot`、`taobot-tenant`。
- 依据：主仓当日 143 次 `person_profile` 都以 `AI_RESPONSE_INVALID` 结束，输入相同；同模型的成功样本显示多数输出 Token 用于推理，但失败记录没有上游终态，不能断定全部由截断造成。
- 计划：只将人物档案请求的输出预算从 768 提至 2048 Token，并请求关闭推理；先更新人物档案专题说明。保留模型、超时、严格 JSON 校验、心情参数和归档规则。
- 验证：两仓离线人物状态与供应商协议测试、目标 Ruff 和差异检查；不重放线上请求。
- 实际结果：两仓同步 `person_profile` 的独立输出预算与关闭推理请求；不更换供应商，不修改共享证据、心情判断、写库或再次触发条件。
- 验证结果：两仓在 `PYTHONPATH=src` 下运行 `uv run --no-sync pytest -q -x --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/agent/test_person_state.py tests/ai/test_providers.py` 各 21 项通过，目标 Ruff 与 `git diff --check` 通过。未部署、未调用真实模型；仍需从上线后新记录验证供应商是否遵循推理选项及失败率是否下降。

### 2026-11-27（话题分类改用完整问答轮的设计修订）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：同步更新 `MEMORY_FUNNEL.md` 的重设计草案，明确同轮输入与输出都存在且共同指向话题才可分类，保留现行行为说明。
- 影响：拟将 QQ 话题分类移出回复前路由，改在确认送达后基于完整问答轮处理；本次只改设计文档。
- 验证计划：核对两仓回复确认与提交边界，比较草案正文并检查目标文档差异。
- 结果：两仓草案已同步，明确缺一端或无共同主题则不分类；Agent 正文不能作为用户事实。未修改或部署运行代码，不代表已经能记录整场事件。
- 验证结果：PowerShell 比对两仓 `MEMORY_FUNNEL.md` 草案正文一致；检查两仓 `services/conversation_queue.py` 的送达索引与 `queue_commit` 顺序；两仓执行 `git diff --check -- MEMORY_FUNNEL.md VERSION_DIFFERENCES.md` 通过。仅文档，未运行应用测试。

### 2026-11-27（QQ 话题分类使用已有群聊背景）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：已授权入漏斗的 QQ 群聊队列请求，把该请求已有的近期群聊快照传给分类模型作为参考；先同步记忆漏斗文档。
- 影响：只补群聊话题分类上下文，不扩大采集，不将背景作为本人原话或晋级证据，不新增数据库、开关或模型调用；不回放历史争执。
- 验证：两仓离线记忆上下文测试、目标 Ruff 及差异检查；验证有背景时可接续话题、其他发言者仍隔离、背景不得充作证据。
- 结果：已同步。分类可读取队列已有群背景的最后 2000 字符，仍只写本条原话；分类模型调用沿用现有请求归档，没有独立事件摘要或补录，未查线上样本。
- 验证结果：两仓 `PYTHONPATH=src` 下执行 `uv run --no-sync pytest -q -x --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/unit/test_memory_context.py`，主仓 39 项、租户仓 41 项通过；目标 Python 文件 Ruff 和 `git diff --check` 通过。未部署、未实测模型命中率。

### 2026-11-27（QQ 语境分类关闭额外推理）

- 仓库：`agentBot`、`taobot-tenant`。
- 依据：主仓最近 40 次分类中有 8 次 `AI_RESPONSE_INVALID`；三笔按时间、模型与耗时对应的失败调用在网关均已用满 512 输出 Token。成功样本归档显示 247 个输出 Token 中有 240 个用于推理，而不是分类 JSON。
- 计划范围：两仓仅调整 QQ 语境分类请求，保留 512 上限，显式请求关闭推理；先登记记忆漏斗专题说明。严格输出校验、调用次数、失败反馈和归档逻辑不变。
- 验证计划：两仓离线记忆上下文及模型传输检查、目标 Ruff 和差异检查；不重放线上聊天或发布。
- 实际结果：两仓同步，分类请求固定 `reasoning_effort=none`，保留 512 输出上限和严格 JSON 校验，不调整模型选择或回复流程。
- 验证结果：两仓执行 `uv run --no-sync pytest -q -x --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 tests/unit/test_memory_context.py tests/ai/test_langchain_http.py`，主仓 66 项、租户仓 68 项通过；目标 Python 文件 Ruff 和改动文件 `git diff --check` 通过。两仓 OpenAI Responses 离线 `MockTransport` 均确认实际请求包含 `reasoning.effort=none` 与 `max_output_tokens=512`。
- 未验证：未发布或重放真实模型调用；历史失败没有归档上游终态，网关用量能证明达到预算但不能证明全部失败同因；该模型是否遵循关闭推理请求仍需上线后核对。

### 2026-11-27（心情标题显示状态与分数）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：在角色卡片右侧的「当前心情」标题右边显示心情状态和 `分数 / 100`，保留彩色进度条及抑郁、活跃端点标签。
- 影响：两仓管理员角色设定及租户角色工作台的心情展示；不改心情存储、自动发言规则、接口或权限。
- 验证：两仓运行人物状态组件测试、TypeScript 检查和改动文件差异检查。
- 实际结果：两仓已同步状态文案和实际分数，例如「平平常常 65 / 100」。有分数才显示，彩色进度条和端点标签保留。
- 验证结果：`npm --prefix web test -- --run --maxWorkers=1 --testTimeout=20000` 定向运行人物状态及角色导航测试，主仓 7 项通过，租户仓加测角色工作台共 11 项通过。主仓首轮类型检查发现进度条参数可能为空；修正后两仓人物状态组件复验各 1 项通过，`npm --prefix web run typecheck` 与目标文件差异检查通过。未构建或部署。

### 2026-11-27（QQ 戳一戳触发 Agent 回复）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：两仓接收 OneBot V11 私聊和群聊的戳一戳通知；仅其他用户戳到当前机器人时，按现有 QQ 权限和限流进入原会话的 Agent 回复队列。
- 影响：QQ 入站通知和回复触发；不把事件提示记作用户原话，不新增页面、配置、工具或数据库结构。设计见 [QQ 戳一戳](docs/QQ_POKE_DESIGN.md)。
- 验证计划：两仓运行前台离线 Matcher 测试，核对私聊和群聊的入队身份、Agent 预检、拒绝与来源边界，并检查改动文件 Ruff 和差异。
- 实际结果：两仓已同步。符合条件的通知交现有 Agent 队列处理，私聊投递给戳人者，群聊投递到原群；本人自戳、戳其他人、拒绝访问和超限均不入队。通知保留真实会话身份，不提供用户原话或本地聊天工具授权。
- 验证结果：两仓以 `PYTHONPATH=src` 执行 `uv run --no-sync pytest -q -x --no-cov --allow-hosts=127.0.0.1,::1 tests/integration/test_plugin.py -k 'poke_notice or private_natural_chat_calls_service_and_sends_text_segment or group_natural_chat_passes_group_and_sender_context'`，各 9 项通过；目标 Python 文件 `uv run --no-sync ruff check` 与目标文件差异空白检查通过。未连接真实 QQ 或模型，未部署。

### 2026-11-27（记忆中心展示 QQ 记忆漏斗概要）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划范围：两仓记忆中心「基础概况」增加现行 QQ 记忆漏斗说明，同步专题文档及相邻页面测试。
- 影响：只读展示话题划分、短期保留和归档去向；不新增请求、统计、配置或后端行为。
- 验证计划：两仓 `MemoryCenter.test.tsx`、TypeScript 类型检查与目标文件差异检查。
- 实际结果：两仓已同步说明卡和专题文档。统计读取失败时说明仍可见；只描述现行规则，不展示草案或推断开关状态。
- 验证结果：主仓首轮在默认 5 秒时限下有两项测试超时。使用 `npm --prefix web test -- --run --testTimeout=20000 src/components/MemoryCenter.test.tsx` 复验，两仓各 3 项通过；两仓 `npm --prefix web run typecheck` 和目标文件 `git diff --check` 通过。未重新构建发布静态资源。

### 2026-11-27（QQ 记忆入库失败不跳过短期召回）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划范围：两仓回复路由分别处理 QQ 记忆入库与召回异常，同步专题文档和故障注入用例。
- 影响：入库失败保留原错误并尝试一次短期召回；召回异常独立反馈，取消仍终止回复；不改权限、存储、晋级或重试策略。
- 验证计划：两仓定向记忆上下文测试、目标 Python 文件 Ruff 及文档差异检查。
- 实际结果：两仓已同步。分类超时时普通回复和 Agent 回复都能读到 SQLite 中既有的有效证据；两步失败分别报告，不泄露异常正文。未调整模型超时、输出协议或回复等待顺序，未测线上故障率。
- 验证结果：两仓执行 `uv run --no-sync pytest -q --no-cov --allow-hosts=127.0.0.1,::1 tests/unit/test_memory_context.py`，主仓 39 项、租户仓 41 项通过；目标文件 `uv run --no-sync ruff check src/agent_bot/ai/routing.py tests/unit/test_memory_context.py` 和 `git diff --check` 通过。

### 2026-11-27（QQ 记忆漏斗重设计草案）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划范围：在两仓 `MEMORY_FUNNEL.md` 同步待确认草案，保留现行说明；只改文档。
- 影响：拟拆开 QQ 短期召回、证据提炼和分目标归档，调整失败口径；本轮不改运行行为、页面、配置或数据库。
- 验证计划：对照两仓源码核实现行问题，比较草案正文，检查 Markdown 差异和 Git 跟踪状态。
- 实际结果：草案已双仓同步，保留现行说明；首个待确认执行单元仅拆开入库与召回的失败边界。现网失败分布及供应商输出终态未核验，未验证运行效果。
- 验证结果：PowerShell 对比两仓草案章节正文一致；两仓分别通过 `git ls-files --error-unmatch -- MEMORY_FUNNEL.md VERSION_DIFFERENCES.md` 和 `git diff --check -- MEMORY_FUNNEL.md VERSION_DIFFERENCES.md`。本轮无运行改动，未跑应用测试。

### 2026-11-27（Agent 每日日记设计草案）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划范围：新增每日定时日记设计草案，登记为可跟踪文档；待确认写入时间和取材范围后再实现。
- 影响：规划中的 Agent 每日日记和管理端查看；本次仅文档及其 Git 跟踪规则，不改现有行为。
- 验证：比对两仓设计正文，核对文档未被忽略及目标文件差异。
- 实际结果：两仓同步[每日日记设计草案](docs/AGENT_DAILY_DIARY_DESIGN.md)及其 Git 跟踪规则。待确认日记记录时刻和是否纳入 QQ 群聊；未改功能代码或数据库。

### 2026-11-27（Agent 心情联动 QQ 自动发言）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：以当前 Agent 的 80 分心情维持原频率，低分减少、高分增加自动发言判断，0 分暂停、回升后恢复。沿用原决策器，保留定时和逐消息模式。
- 影响：QQ 群聊自动发言，不改被点名时的回复、主动问候、心情计分、权限或数据库结构。
- 验证：两仓运行定向离线自动发言和心情读取测试、改动文件 Ruff 和差异检查。
- 实际结果：两仓按运行 Agent 心情调节定时和逐消息的检查频率；0 分跳过决策和入队，回升后恢复检查。原有时段、决策器及显式呼叫和问候不变。规则见[人物档案与 Agent 心情设计](docs/PERSON_PROFILE_MOOD_DESIGN.md)。
- 验证结果：两仓 `uv run --no-sync pytest --no-cov --allow-hosts=127.0.0.1,::1` 定向覆盖 `tests/unit/test_auto_speak.py`、`tests/unit/test_auto_speak_metadata.py`、`tests/unit/test_auto_speak_trigger.py`、`tests/jobs/test_auto_speak.py`、`tests/integration/test_auto_speak_plugin.py`、`tests/unit/test_runtime_reload.py::test_runtime_state_builds_group_only_auto_speak`，排除下述关停用例后各通过 92 项；`tests/agent/test_person_state.py` 单独复核各通过 1 项。两仓改动文件 Ruff 和差异检查通过。
- 状态：部分同步（功能已同步且定向验证通过；关停回归未全通过）。首轮修正了 SQLite 夹具角色未启用、租户群聊上下文缺群号及 Ruff 行长问题；两仓 `test_shutdown_stops_auto_speak_before_closing_clients` 在贴纸队列关停时报跨事件循环错误，关停代码不在本次范围，未修改该用例。未构建或部署。

### 2026-11-27（心情进度条端点标签）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：在角色卡片右侧的彩色心情进度条下方左对齐「抑郁」、右对齐「活跃」，保留原颜色和无障碍数值。
- 影响：两仓管理员角色设定及租户角色工作台。心情联动自动发言的频率和状态规则待确认，本次不改调度或决策。
- 验证：两仓运行人物状态组件测试、TypeScript 检查和改动文件差异检查。
- 实际结果：两仓已同步进度条下方左「抑郁」、右「活跃」，不改人物档案位置、接口或权限。
- 验证结果：两仓 `npm --prefix web test -- --run src/components/PersonState.test.tsx` 各通过 1 项，`npm --prefix web run typecheck` 和改动文件 `git diff --check` 通过；租户仓未跟踪的目标文件另用 `git diff --no-index --check` 核对。
- 当时未实现自动发言联动，后续实现见「Agent 心情联动 QQ 自动发言」；该次未构建或部署。

### 2026-11-27（会话记录展示 LLM 实际响应）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：从协议适配层保留脱敏后的上游响应，在会话记录的「响应数据」展示；普通调用存入现有调用 JSON，Agent 按模型轮次存入现有步骤 JSON，诊断元数据独立展示。
- 影响：调用记录、系统调用及关联调用详情；不修改对话输出、授权、表结构或历史数据。
- 验证：两仓运行离线协议与归档集成测试、调用详情组件测试、类型检查和改动文件 `git diff --check`。
- 实际结果：两仓已接入脱敏的供应商 JSON 归档，Agent 按轮次展示，宿主元数据单列；旧记录不补造。仅保存已取得并通过协议校验的响应，不保存 HTTP 错误正文或未完成流。
- 验证结果：主仓 `uv run --no-sync pytest --no-cov tests/ai/test_providers.py tests/ai/test_service.py tests/agent/test_langchain_integration.py tests/agent/test_tool_records.py` 通过 47 项；租户仓用同一命令去掉最后一个文件，38 项通过。两仓的 `npm --prefix web test -- --run --maxWorkers=1 src/pages/CallRecords.test.tsx src/pages/RecordDialogs.test.tsx` 均为 18 项通过、2 项失败：展开关联响应后找到「未记录 LLM 响应」，但 Vitest 判定该元素不可见。
- 状态：部分同步（实现已同步、两仓前端验证未通过）；按失败即停规则未继续修改，未执行类型检查、`git diff --check`、构建或部署。

### 2026-11-27（角色状态与知识学习记录入口归位）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：两仓管理员工作台将自我演进的档案、心情及演化管理和记录移入「角色配置 → 心情和日志」，将共享知识学习记录移入「记忆中心 → 知识学习记录」，移除原入口，不改接口或授权。
- 影响：桌面和移动管理端的角色配置、自我演进、记忆中心，以及主仓持续智能体里重复展示的知识学习记录；租户独立工作台权限和入口不变。
- 验证：两仓分别运行导航、记忆中心定向 Vitest、TypeScript 类型检查和本次改动的 `git diff --check`。
- 实际结果：两仓管理员工作台已同步。角色设定草稿跨页签保留；心情和日志及知识学习记录只在各自页签读取。已移除旧菜单和持续智能体中的重复知识记录，不改接口、数据或授权。
- 验证结果：主仓首次 `npm --prefix web test -- --run --maxWorkers=1 src/pages/AgentNavigation.test.tsx src/components/MemoryCenter.test.tsx src/App.test.tsx src/pages/Autonomy.test.tsx` 中，角色导航和持续智能体通过；另有旧断言要求没有页签、长期记忆用例超时两项失败。更新断言后，以 `npm --prefix web test -- --run --maxWorkers=1 --testTimeout=15000 src/App.test.tsx src/components/MemoryCenter.test.tsx` 验证两文件 14 项全过，主仓共 25 项通过。租户仓以同一命令加 `src/pages/AgentNavigation.test.tsx`，21 项通过。两仓 `npm --prefix web run typecheck` 与改动文件 `git diff --check` 通过。
- 状态：已实现并验证；未构建发布包、未部署。

### 2026-11-27（角色预览卡片内显示彩色心情条）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：按截图将心情从角色列表旁移到当前角色预览大卡片内部右侧，窄屏在卡片内换行。进度条按分数填充，以红、橙、绿区分低、中、高分，不展示数字，保留无障碍数值。
- 影响：两仓管理员及独立租户的角色设定界面；人物档案仍在底部，不改权限、接口或状态计算。
- 验证：两仓运行人物状态、角色导航定向 Vitest 和 TypeScript 类型检查；租户仓另测独立工作台，检查修改空白。
- 实际结果：心情位于预览卡片内右列，窄屏在卡片内换行；进度条隐藏数字，保留无障碍数值，按低、中、高分分别显示红、橙、绿。人物档案继续放在页面底部，沿用原请求和权限。
- 验证结果：`npm --prefix web test -- --run --maxWorkers=1 --testTimeout=15000 src/components/PersonState.test.tsx src/pages/AgentNavigation.test.tsx` 主仓 7 项通过；租户仓加 `src/tenants/TenantConsole.persona.test.tsx` 后 11 项通过。两仓 `npm --prefix web run typecheck` 和改动文件空白检查通过。
- 状态：两仓已同步，未做浏览器视觉验收，未部署。

### 2026-11-27（角色卡片旁显示心情，人物档案移至底部）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：所选 Agent 的心情移到角色卡片区域右侧，窄屏在卡片下方显示；共享人物档案移到角色设定页面底部。两处继续共用同一次只读请求。
- 影响：两仓管理端角色设定、租户角色工作台；不改变状态接口、权限、存储或对话注入。
- 验证：两仓运行角色导航、人物状态定向 Vitest、TypeScript 类型检查与 `git diff --check`，租户仓另验证独立工作台。
- 实际结果：心情位于角色卡片区右侧，窄屏显示在卡片下方；人物档案位于设置表单之后。两处共用状态请求，角色切换、刷新和离开页面会取消旧读取，编辑草稿与权限不变。
- 验证结果：`npm --prefix web test -- --run --maxWorkers=1 --testTimeout=15000 src/pages/AgentNavigation.test.tsx src/components/PersonState.test.tsx` 主仓 7 项通过，租户仓加 `src/tenants/TenantConsole.persona.test.tsx` 后 11 项通过；两仓 `npm --prefix web run typecheck` 与本次改动的空白检查通过。
- 状态：两仓已同步；未做浏览器视觉验收，未部署。

### 2026-11-27（人物档案与心情并入角色设定）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：将人物档案和当前心情直接展示在角色设定编辑界面，使用当前选中的 Agent 读取对应心情；保留演化日志页面及现有只读接口，不修改状态存储、权限和对话注入。
- 影响：两仓管理员角色设定页面及租户角色工作台的角色设定区域；页面状态读取请求从独立心情页签移至角色设定页面。
- 验证：两仓运行角色页面、导航和人物状态相关 Vitest，TypeScript 类型检查及本次修改的 `git diff --check`。
- 实际结果：两仓管理员在「角色设定」查看共享人物档案及所选 Agent 心情，原「心情和日志」改为「演化日志」，不再读取人物状态。租户工作台将档案和心情纳入角色页，编辑时随所选角色切换，只读用户仍查看运行角色。保留原权限、状态接口、角色草稿及对话注入。
- 验证结果：`npm --prefix web test -- --run --maxWorkers=1 --testTimeout=15000 src/pages/AgentNavigation.test.tsx src/App.test.tsx src/components/PersonState.test.tsx` 主仓 18 项通过；租户仓用同一命令加 `src/tenants/TenantConsole.persona.test.tsx`，23 项通过。两仓 `npm --prefix web run typecheck` 及本次改动的 `git diff --check` 通过。
- 状态：两仓已同步并通过离线验证；未构建发布包、未部署。

### 2026-11-27（QQ 群聊提示词中的 Agent 称呼）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：确认送达的群聊回复以当前 Agent 名称写入近期快照；旧快照读取时动态使用当前 Agent 名称。自动发言提示词使用当前 Agent 称呼而非配置别名。清除 Agent 面向模型的 QQ、记忆和素材规则中的“机器人”身份措辞，保留实际权限及执行边界。
- 影响：QQ 群聊、自动发言及 Agent 面向模型的 QQ、记忆、素材规则。配置别名继续用于入站消息触发。
- 验证：两仓运行离线群快照、群聊追问、QQ 来源和独立自动发言决策相关测试，以及目标文件 Ruff 和 `git diff --check`。
- 实际结果：确认发送回执写入当前 Agent 名称，读取历史群快照时按 QQ 入口身份动态显示当前名称，不再展示存储的旧别名。自动发言的独立决策提示使用动态当前名称，群聊状态结构和长度预算保持原样；Agent 面向模型的 QQ、记忆、素材及任务规则不再用“机器人”描述自身。配置别名仍只用于消息触发。
- 验证结果：两仓同一组离线定向测试均为 **178 passed、1 deselected**；目标 Python 文件 Ruff 和本次修改文件 `git diff --check` 均通过。完整测试命令为 `uv run pytest --no-cov --disable-socket --allow-hosts=127.0.0.1,::1 -q tests/unit/test_group_context.py tests/unit/test_group_followups.py tests/unit/test_memory_store.py tests/integration/test_group_reply_context.py tests/unit/test_auto_speak.py tests/unit/test_auto_speak_trigger.py tests/unit/test_auto_speak_metadata.py tests/jobs/test_auto_speak.py tests/integration/test_auto_speak_plugin.py tests/ai/test_llm_auto_speak.py tests/ai/test_routing.py -k 'not test_shutdown_stops_auto_speak_before_closing_clients'`。
- 未解决风险：两仓单独运行 `tests/integration/test_auto_speak_plugin.py::test_shutdown_stops_auto_speak_before_closing_clients` 均失败，`ConversationQueue.stop()` 报 `Future attached to a different loop`；本次未改动关闭清理逻辑，保留此失败，不宣称该项验证通过。
- 状态：**部分验收**。两仓实现已同步，名称和提示词相关定向验证通过；关闭测试的事件循环失败仍待独立处理，未部署。

### 2026-11-26（共享人物档案与 Agent 心情：功能同步，定向验证通过）

- 仓库：`agentBot`、`taobot-tenant`。
- 实现：主仓全局共用一份档案，租户仓每租户共用一份独立档案，只归纳有效的显式共享长期记忆。心情以 Agent ID 隔离，初始 80，成功互动后由统一自动决策模型判断 −5 至 +5 的变化，主人互动乘 2，结果限于 0–100。
- 影响：两仓对话上下文、演进后台及只读 `GET /evolution/person-state`。平台从「自我演进」读取状态，租户工作台从「角色和人格」读取本租户档案和所选 Agent 心情。初始化及 `0.7.1.2` 增量包含 `agent_bot_person_profile`、`agent_bot_agent_mood` 和 `agent_bot_agent_mood_event`。设计见 [人物档案与 Agent 心情](docs/PERSON_PROFILE_MOOD_DESIGN.md)。
- 验证：两仓 `uv run pytest --no-cov` 定向档案与心情、演进路由、发布资源及 SQLite 补丁升级测试通过，覆盖已登记 `0.7.1.2` 的旧构建。`npm --prefix web test -- --run src/components/PersonState.test.tsx`、`npm --prefix web run typecheck`、改动文件 `uv run ruff check`、`uv run python tools/ci/check_build_inputs.py --root .` 和 `git diff --check` 通过。MySQL 初始化与增量的三条建表语句相同。
- 状态：部分同步。两仓功能和迁移已同步，完整历史迁移套件仍有旧断言与夹具失败。主仓涉及旧迁移数量、清单版本顺序和 MySQL `agent-media-models-v1` 替身。租户仓涉及旧 B 站表夹具、已归档 SQL 路径和 CLI 替身。此次新增迁移影响的主仓 `0.6.2` 升级断言已更新。真实 MySQL 和模型未实测，未构建或部署发布包。

### 2026-11-26（QQ 记忆分类输出上限修正：代码同步，定向验证通过）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：根据请求 `qq-3df9381ec2004d28bf30377ca440d9c6` 的失败归档，将 QQ 记忆分类请求输出上限从 256 调整为 512，并在离线记忆分类测试中验证请求参数。
- 影响：仅影响 QQ 记忆缓冲分类调用，不改变模型选择、分类契约、存储结构或回复调用。
- 实际结果：两仓语境分类 `max_tokens` 从 256 提高到 512，并在分类用例中断言请求预算；现有设置页实现了「自动发言决策模型」下拉，本轮未改其代码。
- 验证：主仓/租户 `tests/unit/test_memory_context.py` 分别 **31 passed**、**33 passed**；两仓 `AutoSpeakSettings.test.tsx` 均 **4 passed**；目标 Python 文件 Ruff 和两仓 `git diff --check` 通过。不重放真实模型调用。
- 状态：代码两仓同步且定向验证通过。归档记录显示同一 WorkBuddy 模型的 3 次分类均在 256 上限下失败，而该模型 512 上限的其他自动决策调用有成功记录；这支持预算不足的判断，但没有上游终态/正文证据证明 `AI_RESPONSE_INVALID` 具体由截断引起，不能声称线上错误已端到端消除。

### 2026-11-26（系统调用执行轨迹：两仓同步，已验证）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划：在「会话记录 → 系统调用 → 查看详情」及关联的系统调用中加入默认折叠的执行轨迹，复用归档请求消息、调用结果和现有 Agent 步骤；记忆日志只显示宿主处理状态，不推断模型调用。
- 影响：两仓调用详情前端及说明文档，不改 API、数据库或权限；普通对话详情保持原样。
- 验证计划：两仓定向调用详情 Vitest、TypeScript 类型检查及差异空白检查。
- 实际结果：两仓系统调用和归类为系统调用的关联记录均可展开轨迹，按归档顺序展示请求消息及调用结果。记忆日志展示宿主处理状态；主仓保留 Agent 多轮轨迹，租户仓将已有工具步骤纳入系统调用轨迹。两仓 `README.md` 已同步，无需迁移。
- 验证：两仓 `npm --prefix web test -- --run src/pages/CallRecords.test.tsx` 各 11 项通过；`src/pages/RecordDialogs.test.tsx` 各 7 项通过。首轮各有 1 项因断言同时匹配请求 JSON 与轨迹正文失败，限定到原请求上下文区域后通过。两仓 `npm --prefix web run typecheck` 与改动文件 `git diff --check` 通过。
- 边界：未归档的历史消息、步骤或耗时不补填；未重新生成打包静态资源。

### 2026-11-26（记忆漏斗处理日志与知识审核：代码同步，运行入口部分同步）

- 仓库：`agentBot`、`taobot-tenant`；先登记两仓，再保存设计和实现。
- 计划：每次实际进入 QQ 记忆漏斗均写入处理日志，包括分类、缓冲与晋级、知识送审、失败和取消。管理端「系统调用 → 记忆日志」按现有权限查询。
- 范围调整：删除普通对话、Agent 调用及人格演变证据的独立知识送审；后台只领取达标话题，跳过上述来源的旧待审记录。
- 影响：记忆漏斗、知识审核、统一归档和系统调用筛选；复用现有表，保留历史归档和已收录条目。
- 验证计划：双仓离线 SQLite 漏斗及归档用例、前端系统调用测试与类型检查、目标文件 Ruff 和空白检查。
- 实际结果：两仓为每次入漏斗保存独立日志，可在系统调用筛选；自动知识审核只领取首次达标群聊话题，普通对话、Agent 回复、人格演变停止独立送审。旧旁路待审记录跳过，原归档和已收录知识保留。`MEMORY_FUNNEL.md` 已同步，无 SQL 迁移。
- 验证：`uv run --no-sync pytest -q --no-cov` 离线定向检查，主仓 `tests/autonomy/test_knowledge_review.py`、`tests/unit/test_memory_context.py`、`tests/jobs/test_worker.py`、`tests/stickers/test_system_decision.py` 共 71 项通过。租户仓审核和漏斗 58 项、任务和表情 10 项通过；首轮单参数绑定错误及任务夹具旧路径已修正。两仓系统调用前端用例各 10 项原用例通过，新日志用例修正按钮空白及弹窗等待后定向通过；`npm --prefix web run typecheck`、目标文件 Ruff 和 `git diff --check` 通过。
- 未解决：租户仓已有的 `serve_reviews` 未由常规宿主启动，离线验证覆盖明确调用的审核函数，未启用新后台任务。未重建发布静态资源、未部署。

### 2026-11-26（项目设计归档规则与记忆漏斗文档补全）

- 仓库：`agentBot`、`taobot-tenant`。
- 计划范围：在两仓 `AGENTS.md` 固定每次项目设计的归档要求，在 `MEMORY_FUNNEL.md` 补记记忆中心、来源追溯和记忆处理失败的排查方式。
- 影响：仅协作规则与设计说明，涉及记忆中心和系统调用的文档。
- 验证计划：对照两仓现有实现核对补记内容，比较双仓文档，检查目标文件差异与空白。
- 实际结果：两仓已写入设计归档规则，并补齐记忆中心概况、话题来源和归档去向、记忆错误处理与系统调用排查说明。
- 验证：对照两仓现有路由和管理页面；PowerShell 比对归档规则及漏斗文档正文一致；两仓 `git diff --check -- AGENTS.md MEMORY_FUNNEL.md VERSION_DIFFERENCES.md` 通过。仅文档修改，无需运行应用测试。

### 2026-11-26（记忆中心合并标签与知识库：代码同步，验证部分同步）

- 仓库：`agentBot`、`taobot-tenant`；两仓先登记差异。
- 计划范围：管理员桌面侧栏和移动端更多菜单只保留“记忆中心”；合并为基础概况、长期记忆、QQ 临时话题、知识条目和素材库五个栏目，长期记忆统一到可管理列表。
- 影响：保留原有知识、素材及标签记忆管理能力和来源追溯；租户独立工作台及其权限、后端和数据库不变。
- 验证计划：两仓运行记忆中心、知识与素材相关前端测试、定向导航测试、TypeScript 类型检查和目标文件 `git diff --check`。
- 实际结果：两仓管理员端统一到“记忆中心”，长期记忆保留管理和来源追溯，临时话题中的归档详情保持只读。主仓移除旧页面，租户仓仅为独立租户工作台保留原有入口及权限。
- 验证：两仓 `npm --prefix web run typecheck` 通过；`npm --prefix web test -- --run src/components/MemoryCenter.test.tsx src/pages/Knowledge.test.tsx src/components/MaterialLibrary.test.tsx` 中记忆中心用例两仓各 2 项通过，主仓合计 10 项通过、9 项失败（旧分页断言或超时），租户仓合计 13 项通过、6 项超时。目标文件 `git diff --check` 通过。按失败即停要求未运行后续桌面／手机导航用例，未改分页实现、重建发布资源或部署。

### 2026-11-26（机器人配置排除插件配置：两仓同步）

- 仓库：`agentBot`、`taobot-tenant`；先登记两仓差异，再修改前端。
- 计划范围：机器人配置的完整表单仅展示平台级非插件配置；QQ、游戏资讯、Comfy、表情包、GPT-SoVITS 等插件分类及插件启停字段继续只从各自插件入口管理。保留插件独立配置页和原有保存接口。
- 影响：机器人配置不再显示或提交插件配置，平台配置仍可跨非插件分类编辑；不改数据库、后端接口、插件运行逻辑或租户独立配置协议。
- 验证计划：两仓运行机器人配置与插件导航定向前端测试、TypeScript 类型检查和目标文件 `git diff --check`；核对机器人配置分类不含插件、插件页仍可编辑其配置。
- 实际结果：平台表单的分类、快速设置和保存均排除插件专属字段及插件启停选择；保留通用字段、未启用的通用模式、独立插件页和租户独立设置。仅修改前端与直接测试。
- 验证：两仓 `npm --prefix web test -- --run src/pages/Settings.test.tsx src/App.test.tsx src/pages/PluginNavigation.test.tsx --testTimeout 10000` 首轮主仓 48 通过、3 失败（两处仍期望插件重复出现、一处未等设置加载）；租户 50 通过、2 失败（设置加载时序和 QQ 导航超时）。修正旧断言、等待和查询范围后，使用同三文件及 `-t` 定向复核（不调整超时），主仓 7 项、租户 5 项通过；两仓 `npm --prefix web run typecheck` 与目标文件 `git diff --check` 通过。未重跑完整三文件组，未重建发布资源或部署。

### 2026-11-26（机器人配置入口按仓库区分：已验证）

- 仓库：`agentBot`、`taobot-tenant`；先登记两仓差异，再修改前端。
- 计划范围：主仓取消“配置编辑 / 完整配置”的重复页签，直接显示一份完整平台配置表单；保留快速设置、常用模型选择及队列维护能力。只有租户版需要区分平台和租户配置，租户页签与表单的间距单独调整。
- 影响：保留可编辑的停用插件、未启用模式配置以及原有字段权限和保存接口；不改数据库和启动配置协议。
- 验证计划：两仓运行直接相关的前端测试、TypeScript 类型检查和变更空白检查，核对租户桌面和窄屏页签布局。
- 实际结果：主仓机器人配置直接进入完整平台表单，快速设置与各字段分类共用一份草稿；常用模型选择和基础设置中的队列维护保留，工作流及 QQ 账号管理仍在插件页。租户独立配置仍仅在租户仓提供。
- 验证：主仓 `npm --prefix web test -- --run src/App.test.tsx src/pages/Settings.test.tsx src/pages/PluginNavigation.test.tsx` 按本次变更筛选 7 项；首轮 5 项通过，Comfy 旧入口断言和 QQ 测试超时各 1 项失败。更新 Comfy 入口断言并把 QQ 查询缩小至对应表单后，两项定向复核通过，未增加超时。租户定向 2 项通过，前台离线浏览器核对 1360px、390px 页签布局。两仓 `npm --prefix web run typecheck`、目标文件 `git diff --check` 通过。未重建发布静态资源或部署。

### 2026-11-26（系统调用来源与真实模型：两仓同步，验收通过）

- 仓库：`agentBot` 与 `taobot-tenant` 同步。
- 范围：「系统调用」列表增加业务来源列，详情显示同一来源和实际模型；文本模型失败时保留已解析的上游模型名，旧记录仅按已有模型引用核对。复用现有归档，无迁移。
- 结果：列表和详情展示归档业务来源，例如 QQ 语境分类、话题晋级审核；超时保留实际请求的上游模型名，旧引用可按原 ID 解析，缺乏依据时显示「未记录模型」。诊断 JSON 保留原配置引用。
- 验证：两仓 `uv run --no-sync pytest -q --no-cov tests/ai/test_service.py tests/ai/test_call_records.py` 首轮各 36 通过、3 失败；新增用例将异步上下文写成同步，修正后 `uv run --no-sync pytest -q --no-cov tests/ai/test_call_records.py` 各 26 通过，普通模型服务各 13 项已通过。Ruff 首轮报告测试行超长，修正后通过。两仓 `npm --prefix web test -- --run src/pages/CallRecords.test.tsx` 各 10 通过，TypeScript 类型检查及变更空白检查通过。
- 验证边界：离线测试，未重建静态资源、未部署；无需执行 SQL。

### 2026-11-26（聊天回复不展示共享知识来源）

- 仓库：`agentBot`、`taobot-tenant`；先在两仓登记，再同步修改。
- 计划范围：撤销上次的标题式引用；共享知识只在与当前话题相关时自然融入正文，不展示条目标题、编号、引用标记、来源列表或检索过程。
- 影响：仅调整新聊天回复的生成指令，不变更检索权限、返回数据、管理页面或历史回复。
- 验证计划：两仓运行提示词与知识工具定向离线测试、Ruff、差异空白和旧引用格式残留检查。
- 实际结果：两仓已同步。普通轮和收尾轮均要求只将相关信息自然融入聊天；不另列知识来源，也不复述内部检索过程。工具结果仍保留内部条目数据。
- 验证：两仓 `.venv/Scripts/python.exe -m pytest tests/agent/test_prompt_cache.py tests/agent/test_knowledge_tool.py --no-cov --allow-hosts=127.0.0.1,::1` 各 7 项通过，变更文件 Ruff、`git diff --check` 和源码旧引用格式检查均通过。未调用真实模型验证生成表现，未部署。

### 2026-11-26（共享知识回复引用格式）

- 仓库：`agentBot`、`taobot-tenant`；先在两仓登记，再同步修改。
- 计划范围：替换 Agent 提示词、知识工具说明和结果中的旧引用格式，实际引用时在正文末尾按标题注明来源，不显示内部编号。
- 影响：只调整新生成的共享知识回复格式，不改检索、权限、历史记录或管理页面。
- 验证计划：两仓运行提示词与知识工具定向离线测试，检查变更文件的 Ruff、差异空白及旧格式残留。
- 实际结果：两仓已同步。实际使用共享知识时，回复末尾按「参考：《条目标题》」标注本轮采用的来源，不显示知识编号；未使用则不标注。收尾轮保留格式指令，不要求重新检索。
- 验证：两仓 `.venv/Scripts/python.exe -m pytest tests/agent/test_prompt_cache.py tests/agent/test_knowledge_tool.py --no-cov --allow-hosts=127.0.0.1,::1` 各 6 项通过。首次 Ruff 检出新提示词超长，拆行后两仓变更文件 Ruff、差异空白及旧格式残留检查均通过。未调用真实模型验证生成表现，未部署。

### 2026-11-25（构建 0.7.1.2：两仓产物完成，回归部分通过）

- 仓库：`taobot-tenant`、`agentBot`；用户指定版本 `0.7.1.2`，两仓同名分支均不存在。先登记本记录，再分别创建并切换 `0.7.1.2` 分支，保留已有工作区修改与暂存状态。
- 计划范围：同步 Python/前端版本及锁文件、当前版本断言、0.7.1.2 升级说明和包资源检查；纳入管理员完整配置编辑修复。两仓前台构建前端静态资源、wheel 和 sdist 到各自 `dist/release-0.7.1.2`，不提交、推送或部署。
- 数据库：无结构变更，不创建空版本迁移；包内保留各仓 MySQL/SQLite 完整初始化 SQL 和全部登记迁移。从各自已完成升级的 0.7.1.1 数据库启动，仅推进总版本，保持结构、迁移流水、配置与业务数据。
- 验证计划：构建输入预检、版本/发布资源和数据库升级离线测试、锁文件一致性、前端构建、wheel 包检查，核对 sdist/wheel 版本、初始化 SQL、迁移资源与管理员编辑文案，生成 SHA256SUMS。
- 已知限制：上一轮主仓快速设置测试和主动问候超时未解决；此次不扩大修改范围，不宣称全量回归通过。构建基于当前工作区，主仓已有 SQL 暂存状态不重置。
- 执行失败记录：首次使用系统 `python` 预检因缺少 `tomllib` 失败，改用项目 `uv run --locked python`（Python 3.12.10）后通过。首次 pytest 使用 `--disable-socket` 阻止 Windows 事件循环本地 socketpair，租户 43、主仓 49 项均在 setup 报错；按仓库要求修正为 `--allow-hosts=127.0.0.1,::1`，未修改业务代码或断言。
- 测试结果：`uv run --locked pytest tests/agent/test_release.py tests/unit/test_database_upgrade.py --no-cov --allow-hosts=127.0.0.1,::1 --tb=short`：租户 **29 passed / 14 failed**，主仓 **43 passed / 6 failed**。两仓版本一致性、发布资源和 `0.7.1.1 → 0.7.1.2` 保留结构/流水/数据的测试均通过。租户失败为历史夹具移除 B站表与当前升级器基线冲突，以及 CLI 测试引用已不存在的 `database_cli.upgrade_database`；主仓失败为旧迁移数量/集合断言及自定义迁移顺序不符合当前校验。相关逻辑未在本次修改，按最小范围规则只记录，不修复范围外迁移测试。
- 构建与校验：两仓 `uv run --locked python tools/ci/check_build_inputs.py --root .`、本次 Python 文件 Ruff、`npm --prefix web run build`、`uv build --out-dir dist/release-0.7.1.2`、对应 wheel 的 `tools/check_package.py` 均通过；前端保留大于 500 kB 的分块提示。包检查分别为租户 401、主仓 413 个条目。源码包重建 wheel 成功。
- 产物复核：wheel/sdist 的 Python 和前端版本均为 0.7.1.2；逐字节核对 SQL/升级说明与当前源文件一致，租户 30、主仓 37 项；两仓包内存在管理员完整配置可编辑文案且不含旧只读提示。源码包未含运行数据库、日志或真实 `.env`；各产物目录已生成 `SHA256SUMS`。
- 租户产物：`dist/release-0.7.1.2/taobot_tenant-0.7.1.2-py3-none-any.whl`（1,773,353 字节，SHA256 `2830d11a0ccd61efd44b1708b6b09430ea298b26ed5a9a557bfb30c5175e9ef9`）和 `taobot_tenant-0.7.1.2.tar.gz`（7,208,850 字节，SHA256 `0f5d32c986d26e316bcb0810e0a21bd4ed7a2ac2c5dafded6279ea304a1ea5f7`）。
- 主仓产物：`dist/release-0.7.1.2/taobot-0.7.1.2-py3-none-any.whl`（1,890,204 字节，SHA256 `ea1d722558beb0c9d27faa3f0a7918c1bcfdfe6912a4907a733e26bb7d5fc3f8`）和 `taobot-0.7.1.2.tar.gz`（7,956,247 字节，SHA256 `92cc9803de50fc06cae66481b48a3df7d8adc3718ed7d4211d9d82a8918cc7dd`）。
- 实际结果：**两仓构建完成；部分同步（回归未全通过）**。两仓均在新建的 `0.7.1.2` 分支，版本和构建资源已同步；不宣称完整回归通过。没有提交、推送、远端镜像构建或部署，没有连接真实业务数据库或重启业务。差异空白检查通过。


### 2026-11-25（管理员完整配置恢复编辑：实现已同步，回归部分通过）

- 仓库：`taobot-tenant`、`agentBot`；先在两仓登记，再修改实现。
- 计划范围：将 `Settings.tsx` 的完整只读模式改为完整编辑模式，展示全部后端公开字段、允许修改并通过现有保存接口提交；同步 `App.tsx` 入口及直接相关回归测试。租户仓库的平台配置读写明确不带租户筛选，管理员无需先选租户即可编辑平台配置，租户独立配置继续使用独立接口。
- 影响：管理员完整配置中的停用插件、未启用模式及原先隐藏的可写字段可保存；仅提交编辑草稿，保留后端字段权限、环境变量覆盖规则、密钥脱敏和双版本校验，不改数据库或启动进程。
- 验证计划：两仓运行设置页与 App 定向离线测试、TypeScript 类型检查及差异空白检查；覆盖跨分类保存、密钥新值、启动版本、平台/租户隔离。无需发布构建或真实业务调用。
- 首轮验证：两仓 TypeScript 类型检查通过；两仓设置页与 App 测试各 38 通过、2 失败。本次完整配置跨分类/密钥保存测试及主仓完整入口保存测试通过。租户失败为原“未选择租户”夹具缺少 `restart_required_fields`（新入口实际读取后暴露）及租户切换保存测试超过 15 秒；已补全该夹具，并把保存按钮定位限定到当前页签，减少整页可访问性计算，不放宽断言或超时。
- 主仓范围外失败：快速设置测试未展开默认收起的“常用开关”便查找“会话记忆”；主动问候频率测试超出原有 5 秒限时。这两处测试与功能逻辑不在本次变更范围，不顺带修改；保留失败记录。
- 验证命令：两仓 `npm --prefix web test -- --run src/pages/Settings.test.tsx src/App.test.tsx` 均首轮 38 passed / 2 failed；两仓 `npm --prefix web run typecheck` 均通过。租户修正直接相关夹具和按钮定位后，`npm --prefix web test -- --run src/App.test.tsx -t '管理员机器人配置|管理员未选择租户'` 为 2 passed / 10 skipped，租户类型检查再次通过；未重复执行已通过的设置页测试。两仓本次修改文件 `git diff --check` 通过。
- 实际结果：两仓实现及本次管理员完整编辑回归已同步并通过；租户平台保存不带租户参数，独立租户保存继续校验自己的修订号，未选择租户也能打开平台配置。因主仓范围外测试仍有上述两项失败，按仓库规则总体标记为**部分同步（回归未全通过）**，不宣称整个设置页与 App 测试集通过。未打包、发布或部署，未修改数据库、后端权限、环境变量规则及现有密钥。


### 2026-11-25（0.7.1.1 服务器重建启用 pip 缓存：已同步，租户 CI 构建成功）

- 仓库：`taobot-tenant`、`agentBot`；先同步登记，再修改 CI。
- 现场：`master`（192.168.1.5）上的租户 GitLab 作业检出 `47b2b6d5`，停留在 `pip install --no-cache-dir uv==0.11.2` 下载 24.6 MB wheel；现有 GitLab 本地 uv 缓存已成功恢复，但 pip 被显式禁用缓存。
- 计划范围：两仓 `.gitlab-ci.yml` 设置 `PIP_CACHE_DIR=$CI_PROJECT_DIR/.uv-cache/pip`，复用已有 `.uv-cache/` 的 GitLab 缓存与源码包排除规则，移除 `--no-cache-dir`；保持原 uv 版本、锁文件和构建路径。租户提交该最小变更并推送现有 GitLab master，触发用户要求的 0.7.1.1 重建；既有发布分支不覆盖或重置。
- 影响与验证：只改变安装缓存行为，不修改依赖或服务运行状态；首次无 pip 缓存仍需下载。验证两仓 YAML、缓存路径与命令，核对实际服务器作业缓存写入/恢复、pip 安装、包检查与镜像构建结果。主仓同步 CI 配置并本地验证，不纳入已有暂存 SQL。
- 本地验证：两仓 YAML 可解析，pip 命令未禁用缓存，`PIP_CACHE_DIR` 位于已持久化的 `.uv-cache/` 内且该目录已排除源码包；两仓差异空白检查通过。
- 服务器执行：租户提交 `b33761954ac3ec7e562848f81270a0f0424e3a9d` 已推送 GitLab master，流水线 `671` 的四个作业全部成功：python-check `2805` **1087.98 秒**（首次下载 uv 24.6 MB、约 26.2 kB/s），frontend-check `2806` **22.40 秒**，package `2807` **25.96 秒**，container-image `2808` **10.27 秒**。uv 依赖安装复用既有缓存，97 包安装约 450 ms。
- 缓存验收：新作业实际环境为 `PIP_CACHE_DIR=/builds/bai/tao-bot-tenant/.uv-cache/pip`；已核对 GitLab 持久化 cache.zip 包含三个 pip HTTP 缓存正文，最大文件 **24,586,892 字节**，完整 uv wheel 已保存。后续 package 作业无需再次长时间下载，整个作业约 26 秒成功；没有手工重试或切换镜像源。
- 镜像结果：`10.0.8.6:8899/dispatch/taobot-tenant:0.7.1.1`，Linux amd64；镜像 revision 为 `b33761954ac3ec7e562848f81270a0f0424e3a9d`，推送摘要 `sha256:0af9d73e8b8f20795e7976ee6f5a815be12cba96ccc88d3f365c11e8077a8624`。实际仓库地址来自服务器 CI 环境覆盖，已按构建结果核对。
- 最终状态：**已同步并验证**。两仓本地配置验证通过，租户 GitLab 重建与镜像推送成功；主仓同等缓存改动保留本地，未触发主仓远端发布。没有重启业务容器或修改数据库；首次下载仍受网络影响，缓存按现有 uv.lock 键及 Runner 本地缓存范围复用。完成后的本条验收结果保留工作区，避免仅回填文档再次触发构建。

### 2026-11-25（记忆按工具召回统计并移除编号提示、重建 0.7.1.1：构建完成，回归部分通过）

- 仓库：`taobot-tenant`、`agentBot`；先同步登记，再修改提示词。
- 计划范围：删除 `agent/prompting.py` 与 `services/tagged_memory.py` 中要求回复附带 `【记忆 #ID v版本】` 的文案；保留真实来源规则及工具内部 ID/revision 操作契约。按用户追加要求，将单条记忆使用次数移至 `memory_lifecycle.py` 的成功召回事务，移除 `session_delivery.py` 的文本解析计数接线及其直接依赖，更新相关回归测试。
- 影响：回复不再被提示强制展示记忆编号和版本；每次成功召回给实际返回的每条有效记忆累计一次使用并更新时间，同一调用内重复结果只计一次。空命中、目录读取、管理端查看和失败事务不增加单条使用次数；再次实际调用算新的一次，投递与正文不参与计数。保留历史计数，不修改数据库结构或 SQL。
- 构建范围：两仓当前均在已有 `0.7.1.1` 分支，原分支不覆盖、不重置；按用户同版本重建要求，基于当前工作区（含既有未提交修改）生成前端资源、wheel 和 sdist 至 `dist/release-0.7.1.1`。不包含远端发布或部署。
- 验证计划：两仓记忆生命周期、召回统计、会话投递及现有工具提示与策略测试、发布资源测试，修改文件 Ruff、版本锁检查、前端构建、wheel 资源检查，并核对最终包中的两处提示词；不新增仅复述字符串的测试。
- 首轮失败：租户 `tests/agent/test_chat_tools.py` 收集时报 `ImportError: cannot import name 'GPT_SOVITS_METADATA'`；该测试与 `plugins/catalog.py` 均与 HEAD 无差异，属范围外既有测试/插件目录不匹配。本次不修改该契约，独立执行剩余策略与发布测试，保留失败限制。
- 统计首轮失败：租户记忆测试夹具引用已不存在的 `sql/material-memory.sqlite.sql`，在 setup 阶段失败。本次直接依赖修复为两仓夹具使用各自当前 SQLite 初始化脚本补齐素材结构，不再创建并删除退役关联表；随后重跑受阻测试。
- 夹具修正过程：首次替换误匹配同文件更早的 SQLite 代码块，导致 `memory_store` 导入失败；已恢复该文件原有测试与夹具，仅精确修改夹具内资源读取段，保留全部原有断言。
- 统计验证进展：两仓生命周期、统计与首项召回测试各 **35 passed**，包括标签/语义无正文计数、重复实际调用计数、同批去重及事务回滚。随后两仓旧检索能力文案断言分别失败：租户期望尾部包含“不可信主题数据”，主仓期望工具定义包含“本请求未配置 Embedding”；均与当前能力说明文案/位置不匹配，本次不改该文案契约或删除断言，继续运行剩余独立测试。
- 构建进展：两仓前端构建、锁文件检查及本次 Python 文件 Ruff 通过；前端保留既有大于 500 kB 分块提示。
- 实际结果：两仓删除两处编号输出要求；`_remember_recall` 在成功召回的事务中按返回的唯一 ID/revision 增加 `use_count` 并更新 `last_used_at`，失败回滚。删除 `record_adoption`、仅供该路径使用的逐条 recall 回执及投递接线，保留整体召回成功/命中统计。两仓夹具使用当前初始化脚本，已有历史计数与旧回执不清理。
- 测试命令：设置 `PYTHONPATH=src;tests`，前台执行 `uv run --no-sync pytest --no-cov -x -q`，目标为 `tests/unit/test_memory_lifecycle.py tests/unit/test_memory_statistics.py tests/unit/test_memory_recall_fallback.py tests/unit/test_session_delivery.py tests/unit/test_tagged_memory.py`；主仓另含 `tests/agent/test_chat_tools.py tests/agent/test_policy.py tests/agent/test_release.py tests/media/test_release.py`。首轮两仓各 35 项通过后遇到上述文案断言失败；仅对尚未执行的独立用例继续验证（`-k` 排除已通过首项召回和旧文案参数化用例），租户 **39 passed、3 deselected**，主仓 **72 passed、3 deselected**。
- 合计结果：租户另有此前独立策略/发布测试 **17 passed**，本次累计 **91 passed**；主仓累计 **107 passed**。此次计数、同批去重、失败回滚、授权召回和投递测试均通过；保留前述租户工具测试导入错误及两仓旧文案断言失败，未宣称全库通过。
- 构建与验收：两仓 `uv lock --check --offline`、`npm --prefix web run build`、`uv build --offline --out-dir dist/release-0.7.1.1`、`uv run --no-sync python tools/check_package.py <wheel>` 均通过；租户 wheel **400** 项、主仓 **412** 项资源检查通过。额外解包 wheel/sdist 核对五个功能文件与工作区字节一致，编号要求和文本解析计数已从成包代码移除。目标 Python 文件 Ruff 通过。
- 产物 SHA256：租户 wheel `f0939e9b42719cdc783c9cfb81384f37af892ef9eff3ec1e8600d55cd3ec69c7`、sdist `f0e509f870b257a55a2d62652d097359904cc9a806cf3cfa2a5bd12b2d3f0644`；主仓 wheel `237e65e36b246c82fad4627de983a64f6eefa3368e1b60e640b6baf8e255677e`、sdist `adbfcaec1c23cec83042cefabd698bb5a943ded8c21cd441b27da024663a5db8`。
- 最终状态：**部分同步（功能代码已同步、计数相关验收及两仓构建完成；扩展回归存在上述既有测试问题）**。产物基于当前工作区，包含此前已存在的未提交修改；未提交 Git、推送、构建容器或部署。未新增 SQL/迁移，历史计数不重算。

### 2026-11-25（最终模型轮正文归档：主仓已验证，租户不适用）

- 仓库：`agentBot`；同步登记 `taobot-tenant` 的适用范围差异后实施。
- 计划范围：主仓 `agent/graph.py` 保存无工具调用轮的非空正文到 `model_end.result.content`，`AgentToolSteps.tsx` 将正文标签改为“回复正文”；更新直接相关归档及组件测试。
- 影响：新会话的最终轮可展开查看实际正文，即使没有思考文本；保留独立最终输出，不从思考内容推断正文，不回填历史记录，不改数据库结构或工具执行。
- 租户差异：租户仓尚无 `model_end` 按轮模型输出归档及对应轨迹页面，本次修复不适用；不在本次局部修复中迁移整套轨迹功能。
- 验证计划：主仓离线 `tests/agent/test_tool_records.py`、AgentToolSteps 定向 Vitest、TypeScript 类型检查、修改 Python 文件 Ruff 及差异空白检查。
- 结果：主仓已完成上述修改，最终轮有无思考均保存正文，实时事件仍不公开 `model_end` 思考内容；组件正确显示无工具最终轮的“回复正文”。
- 验证：`uv run --no-sync pytest --no-cov -x -q tests/agent/test_tool_records.py --disable-socket --allow-hosts=127.0.0.1,::1` 为 **9 passed**；`npm --prefix web test -- --run src/components/AgentToolSteps.test.tsx` 为 **6 passed**；`npm --prefix web run typecheck`、`uv run --no-sync ruff check src/agent_bot/agent/graph.py tests/agent/test_tool_records.py` 与本次修改文件 `git diff --check` 通过。
- 限制：未构建静态资源、未重启或发布；修复生效后仅新生成记录具备最终轮正文节点，历史记录仍从原最终输出字段读取正文。

### 2026-11-25（删除主动发言间隔未到的宿主记录：已同步）

- 仓库：`agentBot`、`taobot-tenant`；先同步登记，再修改代码。
- 计划范围：仅删除 `AutoSpeakService.handle_group_message` 在判断间隔未到时调用未回复记录器的分支；保留间隔判断和跳过行为。同步修改既有间隔边界测试，验证跳过时不写宿主记录且不调用模型。
- 影响：不再新增“主动发言判断间隔未到”的未回复宿主记录；不改其他决策结果记录，不清理已有数据库历史。
- 验证计划：两仓 `tests/unit/test_auto_speak.py` 离线定向 pytest、修改文件 Ruff 与空白检查。
- 结果：两仓均删除间隔未到分支的记录器调用，直接返回；既有间隔测试增加记录器未调用断言，涵盖上一轮发言、沉默及失败三种情况。
- 验证：两仓 `uv run --no-sync pytest --no-cov -x -q tests/unit/test_auto_speak.py --disable-socket --allow-hosts=127.0.0.1,::1` 均 **47 passed**；`uv run --no-sync ruff check src/agent_bot/integrations/onebot/auto_speak.py tests/unit/test_auto_speak.py` 及修改文件 `git diff --check` 均通过。
- 状态：已同步；本次无未解决验证问题。已有数据库历史未清理，未打包或发布。

### 2026-11-25（主动问候与自动回复独立时间段：功能完成，扩展回归部分通过）

- 仓库：`agentBot`、`taobot-tenant`；先登记两仓文档，再修改功能。
- 计划范围：配置、管理员“自动回复设置”、问候调度及自动发言入口与直接依赖测试。两套每日时间段分别保存，格式 HH:MM-HH:MM，使用北京时间；留空全天，支持跨午夜，起止相同拒绝保存，包含开始、不包含结束。
- 行为边界：限制主动问候和自动回复（群聊自动发言的定时/消息模式），不影响私聊、@、名称呼叫和关键词直接回复；在决策及入队前检查。旧配置未设置时保持全天。主仓作用于原全局问候，租户仓管理员全局问候时段作用于已有租户问候，不新增租户个人时段或修改数据库。
- 验证计划：两仓离线定向 pytest（时间边界、非法配置、问候调度和自动发言）、相关 Vitest、TypeScript 类型检查及修改文件 Ruff。保留已有未提交修改，不发布或构建静态资源。
- 首轮页面验证：主仓 Settings.test.tsx 为 27 passed、2 个旧用例 5000ms 超时；租户为 26 passed、2 个旧用例 5000ms 超时。两仓新增独立时段保存/清空用例均通过。验证进程有重叠，待串行复查失败项；不删除断言或修改全局超时。
- 存储验证补充：完整运行配置往返测试的固定字段清单及 fixture 需要同时增加两个时段；首轮发现 fixture 漏填导致 setup 断言失败，补齐样例值后重跑存储与直接回复回归。
- 扩展直接回复回归：主仓存储/私聊等 34 项通过后，既有 `test_group_natural_chat_replies_to_bot_only_mention` 因未配置 Agent（AGENT_REQUIRED）失败；该测试与直接回复实现均与 HEAD 完全一致，属于范围外旧夹具问题，本次不修改或删除断言。继续验证剩余定向项目，最终保留该限制。
- 实际结果：两仓已实现两个独立运行字段 `chat_greeting_time_range`、`chat_auto_speak_time_range`，管理员“自动回复设置”可分别保存、清空；统一北京时间、跨午夜及开始包含/结束排除校验。主仓问候按当前配置检查；租户问候按管理员全局时段检查；两仓自动回复在上下文读取前、决策锁内及最终入队前检查，不改变直接回复入口。无 SQL/迁移/依赖变更。
- 后端验证：主仓 `uv run --no-sync pytest --no-cov -x -q tests/unit/test_config.py tests/unit/test_greeting.py tests/unit/test_auto_speak.py tests/admin/test_settings.py --disable-socket --allow-hosts=127.0.0.1,::1` 为 **322 passed**。租户对应 config/auto_speak/admin settings 加 `tests/integration/test_tenant_management.py -k 'not test_tenant_management or global_greeting_time_range'` 为 **298 passed、15 deselected**（租户整文件旧数据库用例未运行）。
- 补充验证：主仓完整存储测试及私聊 **34 passed** 后遇到上记旧 @ 用例失败；剩余名称与关键词直接回复 `tests/integration/test_plugin.py -k 'test_group_keyword_reply_uses_llm_and_mentions_sender or test_group_natural_chat_triggers_when_message_contains_configured_nickname'` 为 **2 passed**。租户 `tests/unit/test_settings.py` 为 **32 passed**；所有 pytest 均使用 `--no-cov --disable-socket --allow-hosts=127.0.0.1,::1`，未连接真实业务。
- 前端验证：两仓 `npm --prefix web run typecheck` 通过。`npm --prefix web test -- --run src/pages/Settings.test.tsx` 新增用例均通过；主仓串行按原 5 秒限制复查仍超时，最终仅对各仓两条失败旧用例用 `-t` 选择并添加命令参数 `--testTimeout=20000` 后均 **2 passed**。原项目测试超时和全部断言保留；合计主仓 29 项、租户 28 项页面用例通过（分轮执行）。
- 静态检查：两仓本次修改 Python 文件定向 `uv run --no-sync ruff check ...` 及 `git diff --check -- src tests web` 通过。
- 最终状态：**部分同步（功能代码已同步，本次功能验证通过；主仓扩展回归有范围外旧 @ 测试失败）**。未完成全库验证；未构建静态资源、打包或发布。限制发生在触发/入队阶段，已入队消息不因时间段结束而取消；租户只提供管理员全局问候时段，不增加租户个人时间段。既有 SQL 暂存/删除状态与其他文档记录保留。

### 2026-11-25（0.7.1.1 构建与发布：本地验收完成，待 CI 发布）

- 仓库：`taobot-tenant`、`agentBot`；用户明确要求构建并发布 `0.7.1.1`，先同步登记，再修改发布文件。
- 基线：租户 `master=7857bb4`（Gitee 相同），GitLab `master=18aca99`；主仓 `0.7.1=840360c`（Gitee 相同）。本地及对应远端均无 `0.7.1.1` 分支。主仓既有 SQL 暂存/删除状态保留，不纳入本次提交。
- 计划范围：两仓新建并切换 `0.7.1.1`，更新 Python/运行/Web/锁文件版本、直接版本断言、当前版本说明与升级文档及打包声明；验证新版本从已完成 `0.7.1` 数据库升级时保留结构、迁移流水与业务数据。已有 Agent 名称与完整配置查看改动随当前提交发布；不新增数据库增量或改写已发布 SQL。
- 发布路径：两仓分别完成必要的版本、升级与包检查，提交明确的发布文件；租户发布分支推送 Gitee，并将该提交快进推送 GitLab `master`，沿用受保护分支 CI 构建、验收并推送 `10.0.8.6:8899/dispatch/taobot-tenant:0.7.1.1`。主仓同步发布版本及构建验收，保留现有独立远端流程。
- 验证：前台执行两仓版本/锁文件检查、相关发布与隔离 SQLite/MySQL 替身测试、Ruff、前端类型检查和构建、wheel/sdist 构建及包资源检查；核对 GitLab 实际提交、各作业结果、Harbor 镜像摘要与 revision。失败如实记录并定位必要依赖，不绕过有效检查；实际结果如下。
- 首轮结果：两仓已切换 `0.7.1.1` 并更新版本、升级说明及必要资源声明；锁文件检查、类型检查、前端和 wheel/sdist 构建通过。租户全量 Ruff、25 项发布/升级定向测试与 wheel 400 项资源验收通过。
- 主仓失败与修正范围：全量 Ruff 的 16 处问题经 AST 比对均位于与 HEAD 相同的 12 个旧测试文件，记录为范围外基线问题，本次修改文件定向 Ruff 通过。首轮发布/升级测试 8 passed、1 failed：旧 0.6.2 升级用例遗漏已经发布的 `agent-media-models-v1`、`memory-buffer-v1` 预期；补全该精确列表，保留结构与重入断言。包检查再次报 `agent-media-models` 缺失，已核实 wheel SQL 字节与源码完全一致且为 CRLF；仅检查器读取 ZIP 后未采用运行时 `read_text` 的换行语义，已在检查器读取 SQL 时统一换行，不修改 SQL 或运行时解析器。

- 本地验收结果：租户 `uv run --no-sync pytest --no-cov -x -q tests/agent/test_release.py tests/media/test_release.py tests/unit/test_database_upgrade.py -k 'release or memory_buffer or four_part' --disable-socket --allow-hosts=127.0.0.1,::1` 为 **25 passed**；主仓相同首轮已通过 8 项，修正旧断言后对失败项和剩余缓冲迁移用例执行定向 pytest，**17 passed**，本次合计 25 项通过。两仓 `0.7.1 → 0.7.1.1` 验证均确认零新增迁移、结构/流水/业务数据保留及重复启动无增量。
- 构建核对：两仓 `uv lock --check --offline`、`npm --prefix web run typecheck`、`npm --prefix web run build`、`uv build --offline --out-dir dist/release-0.7.1.1` 通过；租户 wheel 检查 400 项，主仓修复检查器后 412 项通过。两仓全部已提交 SQL 与 HEAD 内容逐一比较未变，Python/Web/锁文件版本一致；修改文件空白检查与定向 Ruff 通过。前端保留已有的大于 500 kB 分块提示。
- 验证边界：主仓既有 16 处全量 Ruff 问题仍存在，不将本次定向通过表述为主仓全库检查通过。之前租户管理整文件的旧迁移夹具问题未纳入本次版本变更；本次不修改真实业务数据、不重放 QQ/模型调用。租户镜像推送与实际 revision 待 CI 完成后回填。
- 提交与远端：租户发布提交 `019e84ddf611ccb965ec3fbd3f37631763f26e48` 已同步 Gitee `0.7.1.1` / `master` 与 GitLab `master`；主仓发布提交 `435e8f94e4b4c646bb5c28f4114604e8fd6a402c` 已推送 Gitee `0.7.1.1`。主仓原有 44 个暂存/删除 SQL 项未纳入提交且状态保持。GitLab 流水线 `668` 已检出 `019e84d`，目标仓库为 `10.0.8.6:8899/dispatch`。

### 2026-11-25（机器人 At 使用当前 Agent 名称：代码已同步，验收部分同步）

- 仓库：`taobot-tenant`、`agentBot`；先同步登记，再修改机器人自身 At 的入站语义转换及必要名称读取依赖和测试。
- 计划：租户版沿用 QQ 所属租户的当前 Agent 选择，主仓沿用当前运行 Agent；读取目录中的 Agent 名称替换自身 At，不读取 QQ 昵称或群名片，不增加默认名称。其他成员 At、原始消息和附件保持现有行为；未选择、停用或目录不可用直接返回配置错误，不入队、不调用回复模型。
- 验证：两仓离线运行机器人提及、直接聊天和名称读取相关测试，检查修改文件 Ruff 与 Git 空白错误；不连接 QQ 或付费模型。
- 线上只读诊断：`10.0.8.9` 当前运行 `taobot-tenant:0.7.1`，提交 `18aca9983988bd92e842140ac1b817fe1d4456d5`。只读事务确认 QQ `1196799494` 属于租户 2，获授权 Agent 2「小鲸鱼」且启用，但 `selected_agent_id` 为空，导致 `TENANT_AGENT_REQUIRED`；QQ `2098741548` 属于租户 3，已选择并获授权启用的 Agent 3「小鲨鱼」。未修改线上配置或数据、未重启部署，SSH 已退出。
- 实际实现：两仓 `AgentCatalog.get_agent_name` 复用已有启用校验，`RoutingAiClient.current_agent_name` 沿用各自运行角色选择；`ConversationHandler._render_group_mentions` 仅替换机器人自身 At，名称读取错误直接使用配置错误响应。更新原机器人提及和直接聊天测试，补充改名、切换、无效角色及租户隔离验证。没有改动 SQL、线上配置或发布资源。
- 首轮验证：两仓修改文件 Ruff、Git 空白检查通过；主仓机器人提及首项失败，原因是同步测试误把主仓上下文当成始终携带 `bot_id`。主仓仅启用任务功能时携带该字段，当前角色由运行预设确定；修正主仓测试为核对群和发送者上下文，租户版继续断言 QQ 身份，随后重跑主仓受影响测试。
- 主仓复验：设置 `PYTHONPATH=src;tests`，执行 `uv run --no-sync pytest --no-cov -x -q tests/unit/test_conversation_bot_mention.py tests/unit/test_automatic_decision.py tests/agent/test_catalog.py --disable-socket --allow-hosts=127.0.0.1,::1`，**60 passed**；修改后测试文件 Ruff 通过。
- 租户验证：同样设置 `PYTHONPATH`，上述命令增加 `tests/integration/test_tenant_management.py`，结果 **75 passed、1 failed**；本次涉及的名称、QQ 身份、两租户选择隔离、停用与未选择拒绝、其他成员及附件测试均通过。失败位于旧 `test_tenant_increment_matches_fresh_and_preserves_existing_data`，尝试删除已不存在的 `agent_bot_tenant_binding`；`-x` 后续未执行的迁移用例不计为通过。
- 基线核验：对比确认失败函数 AST 与初始化 SQLite SQL 均与 `HEAD` 一致；直接执行 `HEAD` 原函数，在临时 SQLite 库复现相同 `no such table: agent_bot_tenant_binding`。异常回溯持有连接导致 Windows 临时目录自动清理报占用，进程退出后已核实绝对路径并清理；未修改业务库或旧迁移测试。
- 最终状态：**名称行为代码两仓已同步、直接相关验证通过；整体验收标记“部分同步”**，因租户管理整文件仍有上述基线失败，不能宣称全部测试通过。两仓本次 Python 文件 Ruff 与 Git 空白检查通过。未提交、打包或部署；主仓租户架构的既有缺口仍为未同步，旧迁移测试需另行处理。


### 2026-11-25（管理员完整配置查看恢复：展示能力已同步并验证）

- 仓库：`taobot-tenant`、`agentBot`；先登记本次范围，再修改配置展示和直接回归测试。
- 用户要求：管理员必须看到完整配置数据；不能以租户简化表单代替原完整管理视图。
- 计划：租户管理员机器人配置增加默认“完整配置”与“租户独立配置”页签。完整视图复用 `Settings`，展示管理 API 提供的全部字段和分类，包括停用插件及未启用模式的已存配置；只读展示平台保存值并保留密钥脱敏，租户独立覆盖值继续由现有独立表单读取和保存。共用只读展示能力同步主仓，保留主仓原有编辑入口。
- 范围：仅完整查看与现有租户编辑入口的组合，不新增配置写接口或 SQL，不把平台值伪装为租户覆盖值，不解除共享保存拒绝。主仓机器人配置增加同一“完整配置”查看页签，默认保留原配置编辑页签；主仓缺少租户架构的既有缺口仍为“未同步”，本次不扩展到架构迁移。
- 验证：两仓配置组件定向测试与 TypeScript 检查；租户 App 验证完整分类、只读边界、两个租户独立保存和切换草稿；前台构建租户静态资源并核对入口。此前 App 隔离测试首轮 5 秒超时需保留记录，本轮优先收窄测试查询范围，不删除隔离断言。
- 实际实现：两仓 `Settings.tsx` 复用原分类和字段控件提供完整只读查看，不按插件运行状态或决策/触发模式隐藏已存值，模型引用直接展示，密钥维持脱敏；不挂载队列清理、工作流管理和保存操作。租户 `App.tsx` 默认展示完整配置，独立页签继续按租户保存；主仓增加同一查看入口并保留原编辑入口。两仓静态入口由 Vite 构建更新。
- 首轮验证：两仓 TypeScript 通过；主仓组件 3 项通过，App 1 项失败。已定位为编辑与只读表单同时挂载导致 `setting-nickname` 重复，标签关联到隐藏表单；为只读控件增加独立 ID 前缀后重跑受影响入口测试，不删除断言。
- 租户首轮结果：4 项通过、1 项失败；新测试用标签定位租户下拉时同时匹配外层容器和搜索输入，改为限定 `input`。主仓控件 ID 修复后，完整查看组件及入口 2 项通过。
- 租户第二轮：完整查看组件通过，App 隔离流程再次达到默认 5 秒总限时（5153ms）。该流程包含三次租户切换重建、完整视图及两次独立保存，为此单项设置 15 秒有界总限时，保留每一步等待和全部隔离断言，继续验证实际完成结果。
- 最终测试：租户 `npm --prefix web test -- --run src/App.test.tsx -t '管理员机器人配置按租户独立保存'` **1 passed（用例 7.87 秒）**；加上先前已通过且未受后续修改影响的完整查看、两项记忆编辑、未选租户禁止读取，本次范围共 **5 项通过**。主仓 `npm --prefix web test -- --run src/pages/Settings.test.tsx src/App.test.tsx -t '完整只读视图|管理员保留配置编辑'` **2 passed**，加上两项记忆编辑共 **4 项通过**。
- 类型与构建：两仓 `npm --prefix web run typecheck`、`npm --prefix web run build`、本次文件 `git diff --check` 均通过；Vite 仍有现有大于 500kB 分块提示，不作为构建失败。未修改依赖、后端或数据库。
- 视觉验证：前台 Node/Edge 使用本地模拟 API 检查构建后的租户管理员页面，1360px 桌面与 390px 手机截图已核对，无横向溢出；浏览器和临时 HTTP 服务均已退出。截图位于 `C:/Users/bai/.codex/visualizations/2026/11/25/01a211e9-7ab1-73a2-9571-e38921edc67d/tenant-complete-settings-desktop.png` 与同目录 `tenant-complete-settings-mobile.png`。
- 状态与限制：**完整配置查看能力两仓同步、定向验收通过，未部署或提交**。完整视图明确展示平台保存值；租户覆盖值在独立页签查看/编辑。全部字段的租户化保存与主仓租户架构仍为既有“未同步”范围，本次没有把这些缺口宣称为完成。

### 2026-11-25（0.7.1 镜像仍构建旧版本：GitLab 已同步，镜像推送验收通过）

- 仓库：`taobot-tenant`，并同步登记 `agentBot` 的发布差异；本次不修改业务代码、SQL 或流水线实现。
- 已确认原因：租户本地 `master`、`0.7.1` 与 Gitee `origin/master` 均为 `18aca9983988bd92e842140ac1b817fe1d4456d5`，版本 `0.7.1`；实际执行 CI 的 GitLab `lab/master` 仍为 `8b22b7bb9212b39c32834d8c9ecfe5785c94343e`，版本 `0.7.0.1`。镜像任务从 package 产物中的 `pyproject.toml` 读取版本，因此旧提交继续生成旧标签。
- 计划与影响：将已有 `0.7.1` 发布提交快进同步至 GitLab `master`，由现有流水线构建 `taobot-tenant:0.7.1`；不覆盖历史、不修改运行容器。主仓版本已为 `0.7.1`，本项不涉及主仓代码或远端发布。
- 验证计划：核对提交祖先关系、两仓版本声明、CI 版本提取结果与远端实际引用；跟踪新流水线的构建提交、镜像标签及推送结果，再回填实际状态。
- 发布源已同步：`git push lab 0.7.1:master` 成功快进 `8b22b7b → 18aca99`；`git ls-remote --heads lab master` 确认远端为完整目标提交。两仓 Python/Web 版本及租户 CI 提取结果均为 `0.7.1`；首轮诊断脚本因 Windows 默认 GBK 解码失败，显式采用 Git 文件的 UTF-8 编码后校验通过。
- 流水线核对：[GitLab 流水线 667](http://lab.loserbai.cn/bai/tao-bot-tenant/-/pipelines/667) 的 `python-check / 2786`、`frontend-check / 2787`、`package / 2788`、`container-image / 2789` 四个作业均成功；包含 Ruff、TypeScript 类型检查、前端构建、wheel/sdist 构建及包资源检查。运行环境确认目标提交为 `18aca99`，镜像作业实际使用 `HAR_IMAGE=10.0.8.6:8899/dispatch/taobot-tenant:0.7.1`。
- 成品验收：Harbor 于北京时间 `2026-11-25 16:39:14` 收到 `0.7.1` 镜像，摘要为 `sha256:d997a4db07aab059fc58b37cc396c9492fedb0e4bc42ef60a190f7aab68dc3ae`；通过 Registry manifest/config 只读核验 `org.opencontainers.image.revision=18aca9983988bd92e842140ac1b817fe1d4456d5`。旧 `0.7.0.1` 镜像的相同标签字段为 `8b22b7b`，与旧 GitLab 发布源一致。
- 诊断记录：尝试从构建进程目录核对 wheel 时，该进程已随作业完成退出，因此该过程核对未执行；随后直接核验了已推送的镜像，并从 Runner 日志确认镜像作业 `job-status=success`。只读 Python TOML 解析现有 Docker Runner 配置曾报告第 37 行重复键，本次未修改 Runner 配置。
- 最终状态：发布源同步和 `0.7.1` 镜像构建、推送、提交标识核验均完成；两仓记录同步。本次仅同步已有发布提交并更新本文档，未修改运行服务或业务数据库；先前主仓包验收等范围外问题仍按原记录保留。

### 2026-11-25（记忆缓冲迁移版本重归档导致启动失败：已同步，定向验收通过）

- 仓库：`agentBot`、`taobot-tenant`；先同步登记，再修改升级器的历史流水校验及直接回归测试。
- 已确认原因：主仓实际 MySQL 的 `memory-buffer-v1` 为 `0.7.0 / applied`，数据库、源码和已安装资源的 SHA256 均为 `35a4c7d485391be2403ee5e024cbb0bd73a7d60c612a36e5748041db747bb44a`；当前清单归入 `0.7.1`，仅目标版本不同触发启动拒绝。诊断使用只读事务，未修改真实库。
- 计划范围：仅接受 `memory-buffer-v1` 从主仓 `0.7.0`、租户仓 `0.7.0.1` 归档到 `0.7.1` 的已完成记录，要求原校验和与当前 SQL 完全一致；保留原流水，不重跑 SQL、不重写版本，不放宽其他迁移或失败状态。同步修正两仓 `UPGRADE-0.7.1.md`。
- 影响：开发期已执行相同缓冲表迁移的旧库可继续正常升级；不修改 SQL、表结构、业务数据或发布版本。已核对主仓 `taobot` 为 editable 安装：包入口在 `.venv`，升级模块直接加载当前 `src/agent_bot/database_upgrade.py`，无需重装。
- 验证：前台运行两仓隔离 SQLite 与 MySQL 协议替身的旧版本记录、校验和变化、未完成状态、未知版本及重复启动测试，保留原有新建缓冲表升级用例；执行定向 Ruff、差异检查和本地安装入口核对，不启动 QQ 或调用真实模型。
- 实际修改：两仓升级器各增加一处针对已完成旧流水的精确兼容条件；升级说明和 SQLite/MySQL 回归用例已同步，验证结果见下。
- 首轮静态检查：主仓定向 Ruff 通过；租户测试新增行触发 Ruff `E501`（104 字符，限制 100），已定位为校验和表达式过长，后续拆行修正。两仓本次文件差异空白检查通过。
- 首轮测试：两仓执行 `PYTHONPATH=src;tests` 下的 `uv run --no-sync pytest --no-cov -x -q tests/unit/test_database_upgrade.py -k memory_buffer --disable-socket --allow-hosts=127.0.0.1,::1`；主仓 **16 passed、29 deselected（37.18 秒）**，租户 **3 passed、1 failed（22.88 秒）**。租户新增夹具漏加载独立的 `v0.5.9.sql` 版本元数据片段，报 `no such table: agent_bot_schema_version`；补齐夹具实际元数据后重跑租户新增用例，已有三项缓冲表迁移测试通过且不受修改影响。
- 最终验证：租户补齐实际元数据片段后执行 `uv run --no-sync pytest --no-cov -x -q tests/unit/test_database_upgrade.py -k rearchived --disable-socket --allow-hosts=127.0.0.1,::1`，**12 passed、27 deselected（25.98 秒）**；加上首轮未受修改影响的三项，租户共 **15 项**通过，主仓 **16 项**通过。两仓 `uv run --no-sync ruff check src/agent_bot/database_upgrade.py tests/unit/test_database_upgrade.py` 均通过；MySQL 替身确认只更新总版本、不执行 DDL、不改旧流水，SQLite 确认数据和原始记录保留、再次启动无新增迁移。
- 入口与边界：`uv run --no-sync agent-bot --help` 成功，已确认当前命令通过 editable 映射加载修复后的升级模块。**两仓同步并完成本项定向验收**；未修改真实数据库、未启动 QQ/模型或完整服务，未提交、构建发布包或部署。先前发布包验收等范围外问题仍按原记录保留。

### 2026-11-25（兼容连续多个 JSON 并逐条发送：已同步）

- 仓库：`agentBot`、`taobot-tenant`；先同步登记，再修改多条回复解析及直接测试。
- 原因：连续两个 JSON 会被 `json.loads` 拒绝，现有解析失败分支把整段原文作为单条发送。
- 计划：用户明确要求兼容此异常，不因连续多个 JSON 报错。按顺序解码完整 JSON 序列，展开字符串数组，以及现有单条模式已支持的 JSON 字符串和 `消息内容` 单字段包装，形成有序消息列表后走原有分条发送。提示词仍要求仅输出一个 JSON 数组，每个元素对应一条消息。
- 范围：两仓 `services/multi_reply.py`、`test_multi_reply.py`、`test_conversation_processor.py`；保留现有非 JSON 单条处理、条数和非空校验、沉默约定，不改页面、数据库或模型重试机制。先前拟改为解析失败直接报错的方案已撤销，未实施。
- 验证：两仓前台运行解析测试及队列多条回复相关定向 pytest（`--no-cov -x`），修改代码 Ruff 和差异空白检查；覆盖两个 JSON 顺序投递、转义和代码块边界、普通/工具回复。禁止真实 QQ 与模型调用，验证失败即停止报告。
- 实际结果：两仓解析器改用 `JSONDecoder.raw_decode` 按文档边界顺序解析，再统一执行原有消息清理及条数校验；连续数组、字符串、`消息内容` 包装均正常分条，不再合并 JSON 原文。提示词强调单个数组。已覆盖字符串内部括号、换行、反斜杠及代码块，完整解析失败时保留原有整段正文处理，避免丢失尾部。
- 验证通过：两仓 `uv run --no-sync ruff check src/agent_bot/services/multi_reply.py tests/unit/test_multi_reply.py tests/unit/test_conversation_processor.py`；设置 `PYTHONPATH=src;tests` 后执行 `uv run --no-sync pytest --no-cov -x -q tests/unit/test_multi_reply.py tests/unit/test_conversation_processor.py -k 'multi_reply or explicit_silence or empty_or_cleaned_reply' --disable-socket --allow-hosts=127.0.0.1,::1`，主仓 **140 passed、87 deselected**，租户 **141 passed、89 deselected**。发送替身确认普通/工具路径都发送两条、仅首条 @ 提醒、正文不含外层 JSON。
- 状态与边界：本项已同步并通过定向验证；未调用真实 QQ 或付费模型，未部署。只兼容完整连续 JSON 及已确认的消息包装，不推断任意对象字段；原有最大条数与非空消息约束继续生效。

### 2026-11-25（工具与记忆错误回传模型：两仓同步，定向验收通过）

- 仓库：`agentBot`、`taobot-tenant`；先登记共同错误处理行为，再修改直接调用边界及相关测试。
- 问题：`qq-dfbaf994fa294f1dbd1d5b1f3261f041` 在前置模型调用约 30 秒超时后直接结束；记忆分类的 `MEMORY_CONTEXT_INVALID` 同样被路由转成顶层拒绝，工具异常也会打断 Agent。
- 计划：工具校验、执行与结果拒绝保留真实错误码/异常类型，作为失败 tool 结果交回原模型循环；记忆分类和召回失败作为本轮错误上下文交给回复模型。沿用已有权限、调用额度、请求截止时间和取消释放边界，不自动重放失败调用，不把错误记为成功，不写入无效记忆。
- 影响：QQ 普通文本和 Agent 回复、管理端 Agent 工具错误反馈；不修改页面、数据库结构、配置、发布版本或运行服务。
- 验证：两仓前台执行对应记忆路由、工具反馈、并发与归档定向 pytest（`--no-cov -x`），以及修改文件 Ruff、差异空白检查；按用户最新要求，失败后继续定位、修复并重跑相关检查，保留真实失败记录。
- 实际修改：两仓 `ai/routing.py` 将记忆分类/召回失败作为带阶段、真实错误码和异常类型的本轮上下文传入回复模型；`agent/graph.py` 将工具异常转成失败回执并保留同批结果；`agent/tools/langchain.py`、`validation.py` 将校验拒绝交给模型，同时拒绝整批副作用。同步修改记忆路由、权限反馈、LangChain 和并发归档回归用例。
- 已通过：两仓 `uv run --no-sync ruff check src/agent_bot/agent/graph.py src/agent_bot/agent/tools/langchain.py src/agent_bot/agent/tools/validation.py src/agent_bot/ai/routing.py tests/agent/test_argument_feedback.py tests/agent/test_langchain_tools.py tests/agent/test_parallel_tools.py tests/unit/test_memory_context.py`。
- 主仓验证：以前台命令设置 `PYTHONPATH=src;tests` 后运行 `uv run --no-sync pytest --no-cov -x -q tests/unit/test_memory_context.py tests/agent/test_argument_feedback.py tests/agent/test_parallel_tools.py tests/agent/test_langchain_tools.py tests/agent/test_tool_records.py tests/agent/test_graph.py tests/agent/test_service.py --disable-socket --allow-hosts=127.0.0.1,::1`，结果 **40 passed、1 failed（44.88 秒）**；此前的记忆处理和参数/权限反馈测试通过。
- 首次失败：`test_parallel_queries_overlap_and_preserve_protocol_order` 在 `tests/agent/test_parallel_tools.py:108` 等待首批四个调用进入执行的 3 秒限时内超时，当时根因未定；后续定位和修复见下。
- 继续计划：用户明确纠正“验证失败不允许停下”；先在两仓 `AGENTS.md` 固定该协作规则，再定位并发测试的实际前置错误，修复必要的实现或测试依赖，继续完成错误回传的有效验证。已通过且未受后续改动影响的检查不重复执行，不修改其他正在进行的发布工作。
- 已定位：前台直接调用真实 `build_agent_graph` 复现 `AttributeError: 'QueryTools' object has no attribute 'usage_contexts'`，发生在图构建阶段；主仓共享替身 `tests/agent/test_engine.py::Tools` 缺少生产 `BoundTools` 已有的使用规则上下文字段，导致并发测试等待未启动的工具。租户替身已有该字段，主仓同步补齐后继续运行失败项及剩余检查。
- 继续结果：两仓 `AGENTS.md` 已明确验证失败须继续定位、修复和重跑受影响检查；主仓测试替身补齐 `usage_contexts=()`，与生产契约及租户现有替身一致，未放宽并发等待条件、删除断言或修改生产图来兼容测试。
- 主仓后续验证：设置 `PYTHONPATH=src;tests`，运行 `uv run --no-sync pytest --no-cov -x -q tests/agent/test_parallel_tools.py tests/agent/test_langchain_tools.py tests/agent/test_tool_records.py tests/agent/test_graph.py tests/agent/test_service.py tests/agent/test_engine.py --disable-socket --allow-hosts=127.0.0.1,::1`，**106 passed（11.77 秒）**；加上上轮未受替身修改影响的 40 项，主仓本次定向范围共 146 项通过。
- 租户验证：同样设置 `PYTHONPATH=src;tests`，运行 `uv run --no-sync pytest --no-cov -x -q tests/unit/test_memory_context.py tests/agent/test_argument_feedback.py tests/agent/test_parallel_tools.py tests/agent/test_langchain_tools.py tests/agent/test_tool_records.py tests/agent/test_graph.py tests/agent/test_service.py tests/agent/test_engine.py --disable-socket --allow-hosts=127.0.0.1,::1`，**144 passed（52.12 秒）**。
- 最终检查：主仓新增修改的 `tests/agent/test_engine.py` Ruff 通过，两仓原有修改文件 Ruff 已通过；本次文件差异空白检查通过。工具错误/超时及结果拒绝交回模型、同批成功保留、权限拒绝无副作用、无效记忆不写入、取消资源释放均由定向用例覆盖。
- 状态与边界：**两仓同步，定向验收通过**。未连接真实 QQ/付费模型或修改真实数据库，未构建发布包、提交或部署。本次覆盖工具与记忆子步骤失败；主回复模型自身不可用、请求总期限耗尽和外部取消仍沿用既有终止边界，不宣称这些情况下必然生成回复。

### 2026-11-25（两仓同步更新 0.7.1：版本已修改，主仓包验收失败）

- 仓库：`taobot-tenant`、`agentBot`；用户确认 `0.7.0.1` 已发布，本次新变更使用 `0.7.1`。
- 计划：两仓先新建并切换到 `0.7.1` 分支，统一 Python 包、运行版本、Web 包及锁文件版本；将未发布的 `memory-buffer-v1` 归入各后端唯一的 `v0.7.1.sql`，同步迁移清单、打包声明、当前版本说明和直接相关测试。租户已发布的 `tenant-greeting-prompt-v1` 继续属于 `0.7.0.1`，其他已发布迁移版本、正文及校验和保持不变。
- 影响：本地版本和发布资源准备，已有数据库按登记流水升级到 `0.7.1`；完整初始化保留当前全部结构。保留两仓其他已有改动，不修改真实数据库，不推送或部署。
- 验证：两仓版本/锁文件一致性、历史迁移摘要、隔离 SQLite 从旧版升级至 `0.7.1` 的流水与数据保留、定向 Ruff、安装资源及 wheel/sdist 包检查；上轮临时脚本清理失败已记录，本轮使用明确关闭连接的验证路径。失败即停，不自动重试。
- 实际修改：两仓已新建并切换 `0.7.1` 分支，Python 声明/运行版本、`uv.lock`、Web 包与锁文件均为 `0.7.1`；记忆缓冲增量及迁移目标版本均归入 `0.7.1`，租户 `0.7.0.1` 仅保留已发布的提示词迁移。补齐两仓 `UPGRADE-0.7.1.md`、打包引用、当前源码说明和定向测试；完整初始化结构保持原有当前内容。此条取代上轮把未发布缓冲增量留在 `0.7.0.1`/`0.7.0` 的版本归属。
- 静态核对：前台 Python 脚本核对两仓版本与锁文件、每个版本唯一 SQL、资源映射；与 Git HEAD 比较，租户 46 个、主仓 36 个已发布 SQL 片段的正文/校验和及迁移版本、顺序全部一致。两仓定向 `uv run --no-sync ruff check` 通过。
- 后端验证：租户执行 `uv run --no-sync pytest --no-cov -x -q tests/agent/test_release.py tests/media/test_release.py tests/unit/test_database_upgrade.py::test_release_071_upgrades_completed_database_without_tenants tests/unit/test_database_upgrade.py::test_memory_buffer_upgrade_preserves_data_and_matches_fresh_schema tests/unit/test_database_upgrade.py::test_four_part_release_follows_three_part_database_version`，**12 passed**；主仓执行发布与媒体测试、缓冲表升级、版本比较及片段校验和用例，**14 passed**。覆盖租户 `0.7.0.1 → 0.7.1` 只新增缓冲迁移、旧流水/业务数据保留及重复启动无增量。
- 安装与构建：两仓 `uv run --no-sync pytest --no-cov -x -q tests/unit/test_unified_package.py::test_installed_package_resources_share_wheel_layout` 各 **2 passed**，wheel/editable 隔离安装读取全部迁移资源成功。两仓 `npm --prefix web run build` 通过（均有大于 500 kB 的现有打包体积提示），`uv build --offline --out-dir dist/release-0.7.1` 均产出 0.7.1 wheel/sdist。
- 包验收：租户 `uv run --no-sync python tools/check_package.py dist/release-0.7.1/taobot_tenant-0.7.1-py3-none-any.whl` 通过，**399 项资源**。主仓对应 `taobot-0.7.1-py3-none-any.whl` 检查退出码 **1**：`tools/check_package.py` 调用 `read_sql_section` 解析 `agent-media-models` 时抛出 `ValueError: SQL 迁移片段缺失或重复：agent-media-models`。尚未确认包内解析失败的根因，不把构建成功等同包验收通过。
- 状态与边界：**部分同步，主仓包验证失败并停止**。失败后未修改解析器或自动重跑，未执行后续差异空白检查或刷新工作区现有 editable 环境。未运行全量测试或真实 MySQL 升级，未连接真实业务库、提交、推送或部署；构建产物保留在两仓 `dist/release-0.7.1/`，主仓产物不能标记为验收通过。

### 2026-11-25（SQL 按每个版本归档：部分同步，验证中止）

- 仓库：`taobot-tenant`、`agentBot`；用户纠正规则为每个版本保留一个 `v版本号.sql`，MySQL、SQLite 继续分目录维护。
- 计划：租户仓库按现有迁移清单的版本拆分 `v0.6.10.sql` 合集，同版本迁移保存在同一文件，`0.7.0.1` 增量归入 `v0.7.0.1.sql`；同步迁移引用、显式打包声明、文件名校验、SQL 说明与协作规则。主仓库已按版本分文件，同步规则并核验其现有版本归属。
- 影响：仅 SQL 资源归档及其直接加载、打包约束；保留迁移 ID、版本、执行顺序、片段正文与校验和，不改业务结构、初始化结构或发行版本，不执行现有数据库升级。
- 验证：两仓核对全部迁移归属及拆分前后片段摘要；运行隔离 SQLite 的缓冲表迁移和重复启动检查、相关 Ruff、wheel 构建与包检查；任一验证失败即停止并记录。
- 实际修改：租户仓库将 24 项迁移按清单拆为 10 个版本、两种后端共 20 份 SQL，两个 `0.7.0.1` 片段已归入 `v0.7.0.1.sql`，版本元数据保留在首个版本 `v0.5.9.sql`；迁移引用与 wheel/sdist 显式收集同步。两仓协作规则、SQL 说明、构建与包检查均要求文件名匹配迁移版本；主仓库现有 SQL 归属不变。租户包安装测试补充全部迁移片段的资源读取核对，尚未运行。
- 验证命令：租户仓库前台执行 `./.venv/Scripts/python.exe -`，读取拆分前快照逐项比较 SQL，并用临时 SQLite 验证旧资源流水在新资源下继续有效。48 个片段的正文/校验和、24 项迁移的 ID/版本/顺序及每版本唯一文件检查通过；隔离数据库的历史流水不变、无需重跑迁移、业务数据保留断言已执行，但整条命令退出码为 1。
- 失败原因：本轮临时验证脚本使用 SQLite 连接上下文但未显式关闭连接，`TemporaryDirectory` 退出清理 `business.sqlite3` 时发生 Windows `PermissionError: [WinError 32]`。这是本轮验证脚本的资源释放错误；不能把该命令记为通过。失败后未修补脚本或自动重跑。
- 状态与风险：**部分同步，验证失败并中止**。实现修改已同步，主仓库有效验证、两仓定向 pytest、Ruff、wheel/sdist 构建及包检查尚未执行；当前 editable 安装资源尚未刷新，不可将源码拆分视为安装资源已可用。本轮未修改真实业务库、未启动服务、未发布；临时验证目录由失败清理遗留。

### 2026-11-25（记忆中心临时话题 HTTP 500：两仓同步，定向验收通过）

- 仓库：`agentBot` 与 `taobot-tenant` 同步。
- 范围：正式管理运行时为临时话题列表、统计和详情提供宿主数据库的只读查询对象；沿用原数据结构、认证和租户范围。
- 结果：正式管理运行时适配器提供临时话题查询，管理路由通过同一能力读取列表和详情；解决原路由访问适配器未暴露的 `database_params` 引发的 `AttributeError`。
- 验证：两仓 `uv run --no-sync pytest --no-cov -x -q tests/admin/test_knowledge_routes.py` 分别通过 7 项和 8 项，使用正式管理适配器和隔离 SQLite，覆盖概况 `page=1&limit=1` 的计数、空列表、详情、认证及租户范围。修改文件的 Ruff 检查和 Git 变更空白检查通过。
- 验证边界：未连接现有业务库、未重启或部署；本修复不新增 SQL 或配置。

### 2026-11-25（记忆中心基础概况与布局：两仓同步，定向验收通过）

- 仓库：`agentBot` 与 `taobot-tenant` 同步。
- 范围：管理界面「记忆中心」统一页面边距和栏目导航，增加默认「基础概况」，保留「长期记忆」和「QQ 临时话题」独立栏目。概况复用现有状态和话题接口，不更改 API、数据结构或权限。
- 结果：默认概况显示当前有效长期记忆、当前有效 QQ 临时话题、北京时间今日召回次数和命中率；读取失败单独显示。三个栏目使用同一标题和内容边距，临时话题保留一个列表入口。
- 验证：两仓 `npm --prefix web test -- --run src/components/MemoryCenter.test.tsx` 各通过 2 项，`npm --prefix web run typecheck` 通过。Edge 使用模拟 API 在 1200 px 和 390 px 核对三个栏目对齐，无整页横向溢出。变更空白检查通过。
- 验证边界：未连接真实管理 API，未部署；无需 SQL 或配置修改。

### 2026-11-25（租户机器人配置与 QQ 归属误报修复：同步核对计划）

- 仓库：`agentBot`、`taobot-tenant`；先登记再修改，保留双方已有未提交修改。
- 计划：租户仓接通管理员租户机器人设置，补齐回复长度的租户读取，阻止租户筛选下写平台配置；核实并修复已分配 QQ 被误报未分配的直接原因。主仓保持单实例架构，核对是否涉及共有运行时逻辑，涉及则同步修复和定向验证。
- 影响：租户特有设置和路由在主仓没有对应模块，当前标记“未同步”；不为本次缺陷新增主仓租户架构，不修改数据库表结构。
- 验证：租户仓隔离数据库、接口与前端定向测试、类型检查和 Ruff；主仓如有公共代码改动则分别执行对应检查，文档和规则核对内容及格式。
- 发布规则：以后每次发布前新建并切换到以版本号原文命名的分支（如 `0.7.0.2`），不加前缀；同步写入两仓 `AGENTS.md`。本次尚未确定新发布版本。
- 核对结果：主仓 `AccountTokenAdapter` 没有租户版手动正向 WS 热接入的 `_spawn_forward`，也没有租户设置模块；不能直接移植清理租户管理上下文的修复。本轮只同步发布分支规则，租户特有行为保持“未同步”，不冒称两仓功能一致。
- 实际结果：两仓 `AGENTS.md` 已同步版本号原文分支规则。租户仓实现管理员独立机器人表单、回复长度覆盖、旧共享设置拒绝租户范围写入，以及长期正向 WS 任务不继承管理请求上下文。主仓没有相应租户 API 或热接入任务创建点，未修改普通版业务代码。
- 租户验证：定向 Ruff 通过；后端四个相关文件 **217 passed、1 failed**，唯一失败为旧 `TENANT_ROUTE_UNBOUND` 提示断言，新增加的隔离及热接入路由回归均通过。失败后未继续前端检查、构建或部署，也未修改此旧断言。
- 状态：**部分完成、验证失败、租户专属能力未同步**。主仓仅核对两仓发布分支规则文本，未运行无关业务测试。当前没有新发布版本或发布分支，没有改动线上服务。

### 2026-11-25（记忆中心临时话题及归档去向：两仓同步，定向验收通过）

- 仓库：`agentBot`、`taobot-tenant` 同步。
- 计划：增加有效 QQ 话题的只读分页和详情，展示原话来源以及由标签记忆操作回执、知识审核回执证实的归档目标。
- 影响：管理端记忆中心、只读 API；租户仓在追加话题原话的事务中登记可信作用域归属，未登记的旧话题仅全局管理员可查。复用现有表，无新迁移。
- 验证：两仓缓冲存储、管理接口及记忆中心定向用例，前端类型检查。
- 实际结果：两仓增加「长期记忆」「QQ 临时话题」页签。话题详情显示最近 50 条有效原话、晋级资格、知识审核状态和可访问的归档链接；新标签记忆回执绑定话题 ID，知识链接来自既有审核回执。过期话题不返回，旧的标签记忆回执没有话题 ID 时不补造链接。
- 验证结果：主仓 `uv run pytest --no-cov tests/admin/test_knowledge_routes.py tests/unit/test_memory_buffer.py tests/unit/test_memory_context.py` 23 项通过。租户仓缓冲 3 项通过，管理与语境 23 项经定向验证均通过（21 项初次通过；用正常租户创建流程和当前 SQL 修正夹具后，最末两项以 `-k 'tenant_scoped or promoted_group_topics'` 复验通过）。两仓 `npm --prefix web test -- --run src/components/MemoryCenter.test.tsx` 各 2 项通过，`npm --prefix web run typecheck` 和修改范围 Ruff 通过。
- 未覆盖：未连接真实 MySQL 或部署；上轮知识页分页与统计用例不在本次验证范围。

### 2026-11-25（记忆中心来源摘录可见性：两仓验收通过）

- 仓库：`agentBot`、`taobot-tenant` 同步。
- 计划：检查来源摘录及父元素的计算样式，按实测结果修正界面或用例，保留来源和历史的可见性断言。
- 影响：记忆中心来源详情验收。
- 验证：两仓定向执行 `MemoryCenter.test.tsx`。
- 结果：诊断发现摘录本身可见，弹窗处于 `ant-zoom-appear-prepare` 且计算透明度为 0；变更用例等待该阶段结束后断言可见性，移除诊断输出。两仓 `npm --prefix web test -- --run src/components/MemoryCenter.test.tsx` 均为 1 通过。未修改运行代码。

### 2026-11-25（记忆中心详情可见性：测试改动已同步，验收失败）

- 仓库：`agentBot`、`taobot-tenant` 同步。
- 计划：在 `MemoryCenter.test.tsx` 使用现有测试惯例关闭 Ant Design 动画，核实来源与版本历史可见性断言。
- 影响：长期记忆来源详情的组件测试；不涉及管理端运行逻辑和数据库。
- 验证：两仓分别运行 `npm --prefix web test -- --run src/components/MemoryCenter.test.tsx`。
- 实际结果：两仓仅在该用例中设置 `motion: false`，保留原有可见性断言。两仓均为 0 通过、1 失败；摘录仍存在于 DOM 中，但 `toBeVisible()` 失败。
- 未解决：关闭动画未解决问题，尚未定位导致不可见的元素或样式。按验证失败即停规则未扩改或复跑；知识页分页与统计未重测，临时话题和归档去向未接入。

### 2026-11-25（记忆中心长期记忆来源视图：代码已同步，验收部分通过）

- 仓库：`agentBot`、`taobot-tenant` 同步。
- 计划：管理端增加只读记忆中心入口，复用长期标签记忆的列表、筛选及版本详情，把真实来源证据呈现为时间线。
- 影响：管理端导航和记忆详情；本切片无数据库或业务权限变更。临时话题及归档去向另行实施。
- 验证：两仓前端类型检查和记忆详情页面测试。
- 实际结果：两仓桌面导航及移动端“更多”新增“记忆中心”，复用现有授权列表与详情；来源摘录、事件时间与引用以时间线展示，可读版本历史。只读入口不提供新增、编辑、遗忘、批量操作或冲突处置。
- 验证结果：两仓 `npm --prefix web run typecheck` 与定向 `git diff --check` 通过。运行 `npm --prefix web test -- --run src/components/MemoryCenter.test.tsx src/pages/Knowledge.test.tsx src/pages/MemoryScopeTitles.test.tsx`，主仓 **4 通过、4 失败**，租户仓 **6 通过、2 失败**。
- 未解决：两仓新增用例均找到原话摘录，但在 `toBeVisible()` 断言失败，原因待查；主仓另有 3 个知识页分页或统计用例失败，租户仓另有 1 个知识页跳页用例超时。按验证失败即停规则，没有扩改、复跑或部署；临时话题及归档去向未接入。

### 2026-11-24（记忆漏斗 Hindsight REST 增强：实现已同步，验收部分通过）

- 仓库：`agentBot`、`taobot-tenant` 同步。
- 计划：新增可选运行配置，把漏斗审核通过的通用知识索引到指定 Hindsight bank；现有知识检索合并外部相关候选，始终以本地记录、租户范围和正文版本为准。独立 REST 模块持有接口细节，不上送缓冲原话、私聊事实或人格证据。
- 影响：记忆设置、知识收录后的外部索引与知识检索；无数据表改动。离线验证设置脱敏、外部请求/回执、租户范围和忽略失效命中。
- 收尾：补充漏斗配置与数据范围使用说明；验证 QQ 平台原始事件不随请求重入队改变，并区分来源身份与本次请求 ID。
- 设置验收：Hindsight URL 未配置时也应使用文本控件；保留 HTTP(S) 根地址校验，验证管理设置首次读取、填入地址和密钥脱敏。
- 实际结果：审核通过并提交本地的群聊话题可使用独立 REST 模块索引到 Hindsight。召回只补充本地知识检索，并复核条目权限、删除状态和标题正文版本。设置页从未配置状态直接接受 URL；API 密钥不回显。两仓使用说明见 [MEMORY_FUNNEL.md](MEMORY_FUNNEL.md)。
- 验证：两仓以 `PYTHONPATH=src` 运行 `.venv/Scripts/python.exe -m pytest --no-cov -q --allow-hosts=127.0.0.1,::1`，目标为 `tests/unit/test_memory_promotion.py`、`test_memory_buffer.py`、`test_memory_context.py`、`test_hindsight.py`、QQ 缓冲清理用例、运行设置全字段往返用例、管理设置 Hindsight 用例、`tests/agent/test_evolution_service.py`、`test_knowledge_tool.py` 和各仓的 `test_knowledge_review.py`。主仓 **64 通过、7 失败**，租户仓 **62 通过**；两仓漏斗、来源重放、Hindsight、设置和知识工具定向用例通过。两仓目标文件 Ruff 和定向空白检查通过。
- 主仓未通过项：4 项人格 Agent 回归报 `AGENT_INTERNAL_ERROR`，这些用例共用的 `Tools` 替身没有当前 Agent 图读取的 `usage_contexts`。3 项 QQ 旧审核回归中，合并决策两组未触发模型调用，静默回复用例未设置 `reply_review_request`。按验证失败即停规则未修改这些相邻链路，未运行全量验收。
- 边界：未部署；未连接真实 QQ、模型、MySQL 或 Hindsight 实例。仅处理新达标并获准的资料，不回填；本地删除立即阻止召回，外部索引副本由 Hindsight 管理。

### 2026-11-24（记忆漏斗知识准入：双仓定向验证通过）

- 仓库：`agentBot`、`taobot-tenant` 同步。
- 计划：群聊话题首次达标后，可作为知识审核队列的新来源；沿用调用记录、知识准入、真实摘录验证、去重及租户范围，私聊和 TTL 不进入该入口。
- 实际结果：群聊达标时新建原生知识审核来源。只核对单条实际消息中的摘录，通过后复用同内容条目；租户条目登记到来源会话的租户。主仓测试通过，租户将审核状态断言改为读取已有 JSON 后通过。
- 验证：两仓 `PYTHONPATH=src` 下 `.venv/Scripts/python.exe -m pytest --no-cov -q tests/unit/test_memory_context.py::test_promoted_group_topics_reuse_knowledge_queue` 各 1 项通过；知识接线目标文件 Ruff 通过。

### 2026-11-24（记忆漏斗人格证据与租户归档开关：双仓定向验证通过）

- 仓库：`agentBot`、`taobot-tenant` 同步。
- 计划：人格学习按宿主绑定的真实用户读取本人长期偏好，保留原画像键和证据准入规则。租户关闭标签记忆时保留缓冲行为，停止长期归档。
- 实际结果：仅有标签记忆授权的 QQ Agent 可以用真实用户身份读取本人有效偏好；演变证据用原始来源时间。保留既有直接反馈、人格范围和更新规则。租户禁止标签记忆时仍可录入和判定短期话题。
- 验证：两仓 `PYTHONPATH=src` 下运行 `.venv/Scripts/python.exe -m pytest --no-cov -q tests/unit/test_memory_context.py::test_promoted_topic_uses_tagged_memory_admission`；租户加跑同文件 `test_tenant_routes_capture_only_for_the_authorized_owner` 和 `test_tenant_tagged_memory_switch_keeps_promotion_local`，主仓 3 项、租户仓 5 项通过；目标文件 Ruff 通过。

### 2026-11-24（记忆漏斗长期记忆准入：双仓定向测试通过）

- 仓库：`agentBot`、`taobot-tenant` 同步。
- 计划：话题首次达标后，交由既有决策模型提议保留可核对的长期事实；宿主绑定真实 QQ 发言者、消息引用和逐字来源，通过 `MemorySession` 写入本人标签记忆。仅已开启标签记忆且未暂停自动行动时执行。
- 实际结果：QQ 话题首次达标时以最多六条同话题原话送审；允许时只保留其中一段可独立理解的逐字事实，保留真实事件、时间和本人权限。拒绝无写入；格式、证据或存储错误直接报告；不重试。资格标记仍按缓冲时限清理。
- 验证：`PYTHONPATH=src` 下 `.venv/Scripts/python.exe -m pytest --no-cov -q tests/unit/test_memory_context.py tests/unit/test_memory_buffer.py`，主仓 15 项、租户仓 16 项通过；两仓目标文件 Ruff 通过。

### 2026-11-24（记忆漏斗晋级验收收尾：双仓定向验证通过）

- 仓库：`agentBot`、`taobot-tenant`。
- 实际结果：两仓修正晋级设置描述与语境提示中的全角括号；主仓全字段配置测试补充本仓已有的 `chat_greeting_prompt` 样例。租户仓的问候提示词属于租户设置，没有该全局字段。无数据库结构或页面改动。
- 验证：两仓以 `PYTHONPATH=src` 执行 `.venv/Scripts/python.exe -m pytest --no-cov -q tests/unit/test_memory_promotion.py tests/unit/test_memory_buffer.py tests/unit/test_memory_context.py tests/unit/test_settings.py::test_round_trips_all_runtime_settings tests/unit/test_qqbot_plugin.py::test_memory_maintenance_purges_expired_buffer_after_capture_is_disabled`，主仓 19 项、租户仓 20 项全部通过。两仓晋级目标文件 `.venv/Scripts/ruff.exe check` 和 `git diff --check`（允许 Windows CRLF，新文件用 `--no-index`）通过。
- 边界：仅完成本地资格标记的离线验收；未接入长期记忆准入或连接真实 QQ、模型、MySQL 与 Hindsight。

### 2026-11-24（记忆漏斗晋级接线：代码已同步，验证部分通过）

- 仓库：`agentBot`、`taobot-tenant`。
- 实际结果：现有「设置 → 记忆设置」以 JSON 编辑 `chat_memory_buffer_promotion`。默认按同话题 3 个独立事件取得资格；可调整门槛，或选用允许配置类别的本人自述提前达标的策略。语境模型建议自述类型，宿主验证摘录逐字存在于本轮 QQ 原话并绑定事件。话题追加、续期和首次 `promoted_at` 标记在同一事务完成；重复事件、实时记录和其他范围的事件不计入。
- 影响：应用新运行配置后，仍活跃且未达标的话题在下一次追加时按新规则评估，不回填存量，不重写已有资格。无 SQL 或页面代码修改；本地资格不代表写入长期记忆，知识库、人格演变和独立 Hindsight 增强尚未接线。
- 定向验证：两仓以 `PYTHONPATH=src` 执行 `.venv/Scripts/python.exe -m pytest --no-cov -q tests/unit/test_memory_promotion.py tests/unit/test_memory_buffer.py tests/unit/test_memory_context.py tests/unit/test_settings.py::test_round_trips_all_runtime_settings tests/unit/test_qqbot_plugin.py::test_memory_maintenance_purges_expired_buffer_after_capture_is_disabled`。主仓 18 项通过，设置全字段测试在 fixture 初始化时报错：既有示例未提供 `chat_greeting_prompt`；租户仓 20 项通过。新晋级链路用例在两仓均通过。未连接真实 QQ、模型或生产数据库。
- 静态验证：主仓 `.venv/Scripts/ruff.exe check` 对两处字符串的 4 个全角括号报 `RUF001`（`config.py`、`memory/context.py`）。按验证失败即停规则结束；租户 Ruff 和双仓空白检查未运行。未验证真实 MySQL。

### 2026-11-24（记忆漏斗定时清理：双仓定向验证通过）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：将缓冲过期删除接入 QQBot 现有每小时记忆维护循环，复用同一业务数据库和现有批次上限。关闭缓冲采集或长期标签记忆后，QQBot 仍按到期时间删除已有缓冲记录。过期话题与其消息在同一事务处理。
- 影响：仅 QQBot 的维护周期和缓冲记录保留；不修改数据库结构、现有回复行为或独立记忆 Worker。
- 验证：两仓用临时 SQLite 执行一个真实维护周期，验证过期 TTL、到期话题及其消息被删除，活跃记录保留；运行现有 QQBot 生命周期和缓冲测试、目标文件 Ruff 与差异检查。
- 实际结果：QQBot 已有维护循环每小时筛选最多 500 个过期候选，过期话题及其子消息同事务删除。关闭采集及长期标签记忆不影响清理。失败记录脱敏数据库错误类型和代码，本轮不重试；仍使用原有维护周期。未启用 QQBot 时，该循环不运行。
- 验证结果：两仓分别设 `PYTHONPATH=src` 后运行 `.venv/Scripts/python.exe -m pytest --no-cov -q tests/unit/test_qqbot_plugin.py tests/unit/test_memory_buffer.py tests/unit/test_memory_context.py tests/unit/test_core_runtime.py`，各 **23 项通过**；目标文件 Ruff 和定向差异检查均通过。未处理部署数据库，也未执行真实 MySQL 清理。

### 2026-11-24（记忆漏斗回复检索：实现已同步，回归验证部分通过）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：在已授权 QQ 回复请求中读取当前机器人、场景、群组、发言者和租户作用域的未过期缓冲内容，作为不可信动态资料注入当前模型上下文；当前请求的原话不在检索结果中，避免分类写入后立即自引用。本轮只接回复检索，定时物理清理另行接入。
- 影响：仅影响已开启语境记忆缓冲且已通过现有 QQ/租户权限的请求；不改变现有标签记忆工具权限，不连接 Hindsight，不新增身份确认。
- 验证：两仓使用临时 SQLite 和模型替身覆盖命中、作用域隔离、到期不可见和提示词注入边界；运行定向 pytest、Ruff 与差异检查。
- 实际结果：普通文本和 Agent 回复共用一条本地召回路径，以真实 QQ 原话匹配同作用域内最近 64 条有效消息的正文或话题标题，实时内容同样须命中。排除本轮事件和事件时间晚于本轮的消息；读取不续期。按匹配词数排序，同分优先较新的消息，正文去重，最多注入 5 条，总长最多 1200 字符并受现有输入字符预算约束。内容位于历史之后、当前问题之前的独立用户消息中，带不可信提示和来源时间。
- 验证结果：两仓设 `PYTHONPATH=src`，运行 `.venv/Scripts/python.exe -m pytest --no-cov -q tests/unit/test_memory_context.py tests/unit/test_memory_buffer.py tests/unit/test_memory_vectors.py tests/ai/test_routing.py tests/agent/test_system_prompt.py`。租户 **72 通过**；主仓 **79 通过、2 失败**，两仓新增召回用例通过。主仓失败用例是 `test_named_qq_agent_replaces_global_prompt_and_keeps_context` 的两个参数；仅在测试执行时换回主仓 `HEAD` 路由，两项仍报 `AGENT_INTERNAL_ERROR`，定位到既有测试工具替身 `Tools` 缺少 `usage_contexts`。未在本轮修改该夹具。
- 静态验证：两仓目标文件 Ruff 和定向空白检查通过。未连接真实 QQ、模型供应商、MySQL 或 Hindsight。
- 边界：关键词暂不支持语义近义词；到期后不会再次从缓冲召回，已进入模型输入的副本仍遵循现有调用归档保留规则。定时物理清理、晋级运行接线和 Hindsight 增强尚未接入。


### 2026-11-24（记忆漏斗 QQ 语境入库：双仓定向验证通过）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：在真实 QQ 会话队列复用平台消息来源；语境模型根据同作用域话题判断丢弃、实时 TTL、追加或新建，并按原事件时间写入缓冲。新建话题与首条消息同事务，已写入的事件再次执行时不再分类或续期。
- 影响：新增独立的语境缓冲开关，默认关闭，开启需配置现有统一决策模型。复用管理设置分类，不更改页面代码和数据库结构；不接入回复检索、定时清理、晋级和 Hindsight。
- 实际结果：复用真实 QQ 队列绑定的请求 ID、会话 ID、原文和平台时间。不增加身份确认；只把本人原话交给分类模型。已持久化事件重放不续期，丢弃动作不留去重记录。实时内容从 QQ 事件时间起算保留 2 小时；话题由同范围新消息延长至该消息时间后 24 小时，且不超过话题创建后 72 小时。分类协议无效会停止本轮生成。租户版先执行既有额度与权限检查，以读出人设与设置时核实的租户归属隔离记忆，尊重关闭会话记忆的设置。
- Python 验证：两仓设 `PYTHONPATH=src`，运行 `.venv/Scripts/python.exe -m pytest --no-cov -q tests/unit/test_memory_context.py tests/unit/test_memory_buffer.py tests/ai/test_routing.py tests/unit/test_conversation_queue.py`；租户仓另含 `tests/integration/test_tenant_persona.py tests/integration/test_tenant_token_quota.py`。首轮主仓 115 项、租户 131 项通过；主仓 3 项及租户 4 项因新增测试未提供必填路由参数失败。补齐后用各仓 `tests/unit/test_memory_context.py -k routing`（租户 `-k 'routing or tenant_routes'`）复验，分别 3 项、4 项通过。
- 静态验证：修正首轮 Ruff 报出的行长和全角括号后，两仓目标文件 `.venv/Scripts/ruff.exe check <本轮 Python 文件>` 均通过；跟踪文件 `git diff --check` 与新增文件空白检查均通过。未连接真实 QQ、MySQL、模型或 Hindsight。
- 未完成：当前仅接入进入回复生成的真实 QQ 队列消息。临时记录到期后查询不可见，尚未挂接定时物理清理；回复检索、晋级策略运行接线、知识库复用、人格演变扩展与可替换的 Hindsight REST 增强均待接入。

### 2026-11-24（视频任务按原上游 ID 恢复：已同步，历史任务待处理）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：队列视频任务在提交 Comfy 后中断且尚未保存成功回执时，从任务元数据中读取原 `prompt_id` 和端点，按原工作流输出节点查询并校验结果，再沿原有媒体保存与 QQ 投递路径完成；不再次 POST `/prompt`，提交中但没有上游 ID 时明确报错。
- 影响：仅视频任务恢复路径与 Comfy 视频读取；已经清理的历史死信暂不自动重投，也不修改普通任务。
- 验证：两仓库视频协议和后台任务定向离线测试、目标文件 Ruff 与差异检查；只读核对已完成的原视频记录。
- 实际结果：为视频生成加入已提交 prompt 的读取、原工具执行权复用、原工作流摘要与输出节点校验，以及 Comfy history/view 原产物下载。端点变化、记录缺失、签名不符及提交中无 ID 均明确失败；结果仍沿原媒体保存和 QQ 投递路径发送，不再 POST `/prompt`。
- 验证结果：两仓分别运行 `uv run pytest --no-cov -q tests/unit/test_comfy_video.py tests/unit/test_tool_operations.py tests/unit/test_sqlite_task_stores.py tests/unit/test_image_tasks.py tests/unit/test_conversation_queue.py tests/media/test_h3_tools.py -k 'not admin_h3_requires_owned_image_and_saves_video_attachment'`：主仓库 **129 passed、1 deselected**，租户仓库 **127 passed、1 deselected**。两仓目标文件 Ruff 和改动文件定向 `git diff --check` 均通过；排除项在租户仓库仍有既有必填参数缺失，主仓库本轮为对等过滤。
- 风险：原实例 `image-396b7755ec652784b4857b6fcbe71689` 的 Comfy history 已只读核对为 success、completed，但其本地任务已 settled/failed，原队列条目和工具执行权已失效。本次不会自动重投该死信、也未真实下载或 QQ 发送；需要单独从原 prompt 安全恢复并登记投递。

### 2026-11-24（记忆漏斗缓冲存储：双仓定向验证通过）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：在现有 `chat_memory_buffer` 表实现话题、消息和 TTL 的异步读写；用新来源事件触发话题续期，受创建时间和最大保留期限制；分批回收过期记录。
- 影响：新增本地存储模块；不改表结构、身份确认、页面或对话装配。实时 TTL 固定到期，过期内容不进入读取结果。
- 验证：双仓执行缓冲存储 SQLite 回归、定向 Ruff 和差异检查；核对两仓实现一致。
- 实际结果：双仓同步 `src/agent_bot/memory/buffer.py`；提供话题创建、同作用域消息追加、实时 TTL 写入及有效记录读取。话题由新来源事件续期，受创建时刻加最大保留期限制；到期后不读、不续。每次清理限制到期候选数，过期话题及其消息在一笔事务内删除。未改 DDL。
- 验证结果：两仓分别设置 `PYTHONPATH=src` 执行 `.venv/Scripts/python.exe -m pytest --no-cov -q tests/unit/test_memory_buffer.py`，各 3 项通过；定向 Ruff、差异及双仓源码一致性检查通过。
- 验证边界：测试使用独立 SQLite，不连接真实 MySQL。尚未装配消息入口、定时清理、语境和晋级。

### 2026-11-24（移除验证失败即停协作规则：已同步）

- 仓库：`agentBot` 与 `taobot-tenant`；按用户要求同步修改两仓库根目录 `AGENTS.md`。
- 计划：删除要求一旦验证失败就停止后续修改的协作条款；继续如实记录验证失败及两仓库同步状态，不改应用运行时的错误处理或数据库启动失败行为。
- 影响：协作验证流程；失败时可定位和修复相关问题并继续验证。
- 验证：核对两仓库 `AGENTS.md` 已无验证失败即停条款，检查本次修改的文档差异。
- 结果：两仓库 `AGENTS.md` 同步删除验证失败后必须停止扩展修改的要求；继续保留失败原因及未同步状态的如实记录。历史变更记录中的旧流程描述仍按发生时的事实保留。
- 验证结果：两仓库 `rg` 核对现行协作条款、`git diff --check -- AGENTS.md VERSION_DIFFERENCES.md` 均通过；无需运行应用测试。
- 风险：本次仅改协作规则，原视频任务尚未恢复。

### 2026-11-24（记忆漏斗缓冲单表：双仓定向验证通过）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：修正缓冲迁移回归测试在租户版的无版本旧库准备和双仓空行，核对直接受影响的迁移断言。
- 影响：本轮只收尾缓冲表迁移，不修改消息处理或存储逻辑。
- 验证：双仓运行缓冲表 SQLite 回归测试、MySQL 离线迁移与发布清单检查、定向 Ruff 和差异检查。
- 实际结果：修正两仓测试空行和租户无版本测试准备，加入上一版本升级场景。未改变迁移 DDL 或运行时代码。
- SQLite：两仓分别用 `PYTHONPATH=src` 执行 `.venv/Scripts/python.exe -m pytest --no-cov -q tests/unit/test_database_upgrade.py -k memory_buffer`，各 3 项通过。覆盖无版本、上一版本、同版本缺流水、旧数据保留、二次启动及缓冲约束。
- 静态检查：两仓定向执行 Ruff 与 `git diff --check` 均通过；MySQL 初始化与迁移 DDL 一致，发布清单映射正确，租户合集保留原始 SQL 前缀。
- MySQL：两仓通过前台 Python 脚本及 `MagicMock` 验证迁移登记。使用实际 SQL，注入只有 `memory-buffer-v1` 的清单；覆盖同版本缺流水时执行建表、已有流水时跳过及连接关闭。首次租户替身遗漏版本元数据；使用租户版本脚本补齐替身后验证通过。
- 验证边界：未运行真实 MySQL、全量测试或 wheel 构建。缓冲存储的写入、读取、续期和清理仍未接入。

### 2026-11-24（记忆漏斗缓冲单表：部分同步，验证失败）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：为 MySQL 和 SQLite 增加 `chat_memory_buffer`，统一保存话题、消息和 TTL 内容，限制跨作用域关联及重复来源，索引支持话题读取和到期清理。同步更新完整初始化、当前版本增量、启动登记、发布资源和升级说明。
- 影响：仅新增空表及其约束与索引。无历史数据回填，无页面或对话行为变化；本轮不装配存储服务、语境模型及 Hindsight。
- 验证：两仓库分别验证正式升级、新库与升级结构一致、重复启动，以及 SQLite 约束和 MySQL 替身与资源登记；运行定向 Ruff 和差异检查。
- 实际结果：两仓库已加入双后端完整初始化和 `memory-buffer-v1` 增量、启动登记与升级说明；主仓显式登记新增发布资源，租户版在合并资源末尾追加片段。
- SQLite 验证：两仓分别设置 `PYTHONPATH=src`，运行 `.venv/Scripts/python.exe -m pytest --no-cov -q tests/unit/test_database_upgrade.py -k memory_buffer`。主仓 2 项通过；租户 1 项通过、1 项失败：无版本用例尝试删除完整初始化从未创建的 `agent_bot_schema_migration`，在执行升级前即失败。
- 静态验证：两仓分别运行 `.venv/Scripts/ruff.exe check src/agent_bot/database_upgrade.py tests/unit/test_database_upgrade.py`（主仓另查 `tools/check_package.py`），均通过。定向 `git diff --check -- <本轮修改的跟踪文件>` 均因测试文件末尾多一个空行失败。
- 未解决：按验证失败即停规则结束扩展，未完成租户无版本用例、MySQL 替身、旧迁移测试及发布包验证。缓冲表只提供结构，消息写入、续期和晋级尚未接入。

### 2026-11-24（视频生成任务期限覆盖 ComfyUI 执行：部分同步，验证失败）

- 仓库：`agentBot` 与 `taobot-tenant`；共同队列行为先在两仓库登记。
- 计划：只调整图生视频后台任务的总期限，使其覆盖原队列等待和已配置的 ComfyUI 生成期限；非视频任务继续使用原有期限，不改变生成次数与投递路径。
- 影响：未来图生视频任务在 ComfyUI 正常完成后仍有时间下载、校验并发送视频，任务查询随既有成功投递记录更新；已经过期并进入死信的任务不会自动重新生成或补发。
- 验证：两仓库定向运行视频与队列相关离线测试、Ruff 和 `git diff --check`，如失败则停止并记录。
- 实际结果：两仓库已同步修改 `conversation_queue.py`、Redis/SQLite 队列装配和一项定向回归测试；仅未来视频任务改用额外预算。原有已过期任务未恢复；未执行真实 ComfyUI 下载或 QQ 发送。
- 验证结果：两仓库分别执行 `uv run pytest --no-cov -q tests/unit/test_conversation_queue.py -k video_finishes_after_ordinary_deadline_and_delivers_once`，各 1 项通过。随后修正本次新增条件的超长行和测试导入顺序，定向 Ruff 在两仓库均通过。执行 `uv run pytest --no-cov -q tests/unit/test_conversation_queue.py tests/unit/test_image_tasks.py tests/media/test_h3_tools.py`：主仓库 112 通过；租户仓库 109 通过、1 失败，失败项 `test_admin_h3_requires_owned_image_and_saves_video_attachment` 在调用 `AdminMediaTools.bind()` 时缺少必填 `model` 参数，尚未进入本次队列期限逻辑。按失败即停规则未修改该范围外测试或接口，未运行 `git diff --check`；仍为部分同步、未完成验证。
- 风险：历史死信中的视频依旧为 failed，Bot 无法感知其上游成功，也不会自动补发；需另行按原上游标识安全核验与回收，不能重新提交生成。

#### 2026-11-24 视频任务期限验证续查（部分同步，验证失败即停）

- 核对租户仓库 HEAD 版本的 `tests/media/test_h3_tools.py`：缺少 `bind()` 必填 `model` 的调用原本已存在，不属于本次队列期限修改。排除这一项后，租户仓库视频、图片任务与队列定向回归 **109 passed、1 deselected**；此前主仓库同组 **112 passed**，两仓库目标文件 Ruff 均通过。
- 两仓库执行 `git diff --check` 均失败：各自已有改动的 `tests/unit/test_database_upgrade.py` 文件末尾新增空行（主仓库第 623 行、租户仓库第 595 行）。该文件不在本次视频队列修复范围内，未改动；按失败即停规则未继续扩大修改或验证。
- 只读核对本地 `data/queue.sqlite3`：`image-396b7755ec652784b4857b6fcbe71689` 有已记录的原上游 `prompt_id`，本地任务为 `failed`、`settled=true`、`delivered_parts=0`，队列项已不存在且有死信。当前修改仅影响未来入队的视频任务，尚未回收或发送这条已完成的历史视频。
- 状态：**部分同步，验证失败**；历史任务恢复仍待沿原 `prompt_id` 核验上游产物并受控投递，不能重新提交生成。

### 2026-11-24（记忆漏斗晋级策略：已同步并离线验证）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：实现可配置的本地晋级策略，支持按独立消息数、或按消息数与明确自述择一晋级。仅对话题候选做判定，并返回命中条件和真实来源引用。
- 影响：新增本地规则及参数校验，不涉及数据库、页面、消息入口或 Hindsight 调用。运行配置装配与保存随缓冲链路接入。
- 实际结果：两仓库均新增 `src/agent_bot/memory/promotion.py` 和 `tests/unit/test_memory_promotion.py`。只评估话题，事件重放不增加计数，提前晋级的自述要在当前话题有来源，TTL 不晋级。
- 验证：两仓库各运行 `python -m pytest --no-cov -q tests/unit/test_memory_promotion.py`（各 5 项通过）、`ruff check src/agent_bot/memory/promotion.py tests/unit/test_memory_promotion.py`（均通过）、`git diff --check -- VERSION_DIFFERENCES.md`（均通过）。
- 状态与风险：已同步独立规则；单表缓冲、语境模型、策略的管理配置和运行链路尚未实现。

### 2026-11-24（Hindsight 独立 API 增强模块：已同步并离线验证）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：同步新增独立 Hindsight HTTP 集成模块。模块接收外发范围和本地文档引用，支持批量索引及按作用域召回，只返回本地候选引用。
- 影响：仅增加可替换的外部记忆增强接口；当前会话、晋级策略、长期记忆、知识、人格演变、页面和数据库结构不变。本次不装配运行入口、不连接真实 Hindsight。
- 实际结果：两仓库已同步 `src/agent_bot/integrations/hindsight.py` 和 `tests/unit/test_hindsight.py`。HTTP 写入仅接受已完成回执；召回过滤作用域并仅返回本地候选引用。未修改应用装配、配置和 SQL。
- 验证：两仓库在各自虚拟环境、`PYTHONPATH` 指向各自 `src` 的条件下运行 `python -m pytest --confcutdir=tests/unit --no-cov -q tests/unit/test_hindsight.py`。租户仓库 3 项通过；主仓库 3 项均在 NoneBug 初始化阶段报错（`session_expire_timeout` 的 `120.0` 未被解析为时长），测试主体未执行。`ruff check src/agent_bot/integrations/hindsight.py tests/unit/test_hindsight.py` 两仓库均通过。
- 补验：保留项目标准 `tests/conftest.py` 执行 `python -m pytest --no-cov -q tests/unit/test_hindsight.py`，两仓库各 3 项通过。原命令跳过了隔离开发环境配置的测试夹具；未改启动配置或产品代码。
- 状态与风险：模块已同步并通过离线验证；尚未验证真实服务，也未接入记忆漏斗。

### 2026-11-24（CI 仅按当前版本推送 HAR 镜像：本地验证通过）

- 仓库：`agentBot` 与 `taobot-tenant`，两仓库先登记再同步修改 CI。
- 问题：`deploy-production` 在 Shell Runner 中执行 Alpine 的 `apk` 失败；用户要求不再执行生产部署，只构建当前版本号的镜像并推送 HAR。
- 计划：删除生产部署作业、部署专用检查与镜像摘要交接；保留 Dockerfile 必需的 wheel 构建，由镜像作业读取包 artifact 中 `pyproject.toml` 的当前发行版本作为 HAR 标签并推送。保留受保护 `master` 自动构建和镜像作业不 checkout 源码的设置。
- 影响：主仓库镜像标签为 `har.loserbai.cn/dispatch/taobot:0.7.0`，租户版独立使用自己的版本；流水线不再提供生产 SSH 部署作业。
- 验证：分别解析两仓库 YAML、核对版本标签与 job 依赖、执行 `git diff --check`；不运行真实部署，实际 HAR 推送结果以 GitLab 作业为准。失败立即记录。
- 实际结果：两仓库删除 `deploy-production`、`deployment-check` 和镜像摘要 artifact；镜像作业从 wheel 构建 artifact 的 `pyproject.toml` 读取版本，继续自动向 HAR 推送；`package` 保留 wheel 构建并只等待 Python 与前端检查。
- 验证结果：两仓库 YAML 解析和 CI 依赖断言通过；Git Bash 实际执行镜像作业的版本提取命令，主仓库得到 `har.loserbai.cn/dispatch/taobot:0.7.0`，租户版得到 `har.loserbai.cn/dispatch/taobot-tenant:0.7.0.1`；`git diff --check` 通过。
- 未解决风险：HAR 凭据及真实 Docker 构建/推送须由受保护 `master` 的 GitLab 作业验证；本地未触发生产部署。
- 推送后验证受阻：租户 CI 修改已推送至 `lab/master`（`8b22b7b`）；只读 GitLab Rails 状态查询因 `undefined method 'pipelines' for Project` 失败。按规则停止进一步查询；尚未确认本次 HAR 镜像推送结果。主仓库同步修改已本地提交（`2df015e`）。

### 2026-11-24（补齐 HAR 主机默认配置：已完成）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 问题：镜像标签已改为自动提交短 SHA，但 HAR 主机仍依赖外部 `HAR_DOCKER_HOST` 变量；缺少该非敏感变量会在镜像构建前停止。
- 计划：在两仓库顶层 CI 变量中明确设置 `HAR_DOCKER_HOST: "har.loserbai.cn"`；保留 `HAR_NAMESPACE` 默认值和账号密码的严格检查，不把凭据写入仓库。
- 影响：镜像地址和 Docker 登录默认指向 `har.loserbai.cn/dispatch`；用户只需在 GitLab 中配置 HAR 用户名和密码。
- 验证：两仓库 YAML 解析、HAR 地址静态检查、Bash 镜像地址展开检查、`git diff --check`；验证失败即停止并记录。
- 实际结果：两仓库顶层 CI 变量增加 `HAR_DOCKER_HOST: "har.loserbai.cn"`；`HAR_NAMESPACE` 保持 `dispatch`，镜像标签使用 `CI_COMMIT_SHORT_SHA`。账号密码仍不写入仓库。
- 验证结果：两仓库 YAML 解析、HAR 地址静态检查、Bash 镜像地址展开检查、`git diff --check` 均通过。
- 未解决风险：真实 Runner 仍需配置 `DOCKER_HUR_USERNAME` 和 `DOCKER_HUR_PASSWORD` 两个受保护 CI/CD Secret；本地无法验证凭据有效性。
- 状态：租户仓库已提交并推送到 `lab/master`（`e566e26`），主仓库已本地提交（`29ea796`）；主仓库原有暂存 SQL 保持原状态。

### 2026-11-24（镜像标签改为自动使用提交短 SHA：已完成）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 问题：`container-image` 使用 `${IMAGE_TAG:?缺少 IMAGE_TAG}`，GitLab 项目未配置该变量时在登录 HAR 前退出；镜像尚未构建或推送。
- 计划：将镜像标签改为 GitLab 预定义的 `${CI_COMMIT_SHORT_SHA}`，不再要求手工配置 `IMAGE_TAG`；保留 `HAR_DOCKER_HOST`、账号密码和 `HAR_NAMESPACE` 的严格检查，不改变受保护 `master` 规则。
- 影响：每个提交自动使用唯一的短 SHA 标签，例如 `har.loserbai.cn/dispatch/taobot-tenant:abc12345`；部署仍接收推送后的不可变摘要。
- 验证：两仓库 YAML 解析、镜像标签变量静态检查、Bash 标签展开检查、`git diff --check`；验证失败即停止并记录。
- 实际结果：两仓库 `container-image` 使用 GitLab 预定义的 `CI_COMMIT_SHORT_SHA` 生成镜像标签，移除对手工 `IMAGE_TAG` 的依赖；HAR 主机、命名空间和凭据仍严格检查。
- 验证结果：两仓库 YAML 解析、镜像标签变量静态检查、Bash 标签展开检查、`git diff --check` 均通过。
- 未解决风险：真实 Runner 仍需验证 HAR 凭据和主机变量是否已配置；这些变量不能安全写入仓库。
- 状态：租户仓库已提交并推送到 `lab/master`（`2c9c111`），主仓库已本地提交（`0b4cd2b`）；主仓库原有暂存 SQL 保持原状态。

### 2026-11-24（镜像作业使用干净 artifact 上下文，跳过 Runner checkout：已完成）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 问题：`container-image` 作业在执行脚本前仍按 GitLab 默认策略拉取 `http://lab.loserbai.cn/...` 仓库；当 Runner DNS 失败时，尚未执行 Docker 构建就退出。
- 计划：让 `package` artifact 同时携带 Docker 构建所需的 `Dockerfile`、`pyproject.toml`、`uv.lock` 和 `dist-ci/*.whl`，并仅为 `container-image` 设置 `GIT_STRATEGY: empty`，由 `needs: [package]` 下载构建上下文；保留检查作业的源码 checkout、HAR 登录/推送和受保护 `master` 规则。
- 影响：镜像作业不再依赖 GitLab Runner 对仓库地址的 DNS 解析；镜像内容仍来自同一提交的已检查 wheel 和锁文件。
- 验证：两仓库 YAML 解析、CI 策略和 artifact 路径静态检查、构建上下文文件清单检查、`git diff --check`；验证失败即停止并记录。
- 实际结果：两仓库 `package` artifact 增加 `Dockerfile`、`.dockerignore`、`pyproject.toml`、`uv.lock` 和 `dist-ci/`；`container-image` 增加 `GIT_STRATEGY: "empty"`，先清空工作目录再通过 `needs: [package]` 获取 artifact。检查作业仍按原策略 checkout 源码。
- 验证结果：两仓库 YAML 解析、checkout 策略和 artifact 路径静态检查、构建上下文文件清单检查、`git diff --check` 均通过。
- 未解决风险：真实 Runner 仍需确认 `empty` 策略、artifact 下载和 Docker 推送；package/check 作业仍需 checkout 源码以完成检查和打包。
- 状态：租户仓库已提交并推送到 `lab/master`（`6f0eac4`），主仓库已本地提交（`0d13139`）；主仓库原有暂存 SQL 保持原状态。

### 2026-11-24（补齐 HAR 命名空间默认配置：已完成）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 问题：受保护 `master` 的 `container-image` 作业在展开 `${HAR_NAMESPACE:?缺少 HAR_NAMESPACE}` 时因 GitLab 未提供该变量而失败，未执行 HAR 登录、构建和推送；`image.env` 未生成属于该失败的后果。
- 计划：在两仓库 `.gitlab-ci.yml` 顶层变量中明确设置 HAR 命名空间 `dispatch`，保留缺失变量的严格报错；不改变镜像名、凭据变量、受保护分支规则或测试跳过策略。
- 影响：两仓库镜像作业能够形成 `har.loserbai.cn/dispatch/<镜像名>:<IMAGE_TAG>` 地址；不修改应用代码和部署脚本。
- 验证：两仓库 YAML 解析、HAR 变量和镜像地址静态检查、`git diff --check`；验证失败即停止并记录。
- 实际结果：两仓库 `.gitlab-ci.yml` 顶层变量均增加 `HAR_NAMESPACE: "dispatch"`；`container-image` 仍使用严格变量展开、受保护 `master` 规则和现有 HAR 登录/推送流程。
- 验证结果：两仓库 YAML 解析、HAR 变量和镜像地址静态检查、`git diff --check` 均通过。
- 未解决风险：GitLab 项目仍需确认 `DOCKER_HUR_USERNAME`、`DOCKER_HUR_PASSWORD`、`HAR_DOCKER_HOST`、`IMAGE_TAG` 已配置且 `master` 已标记为受保护；本地无法替代真实 Runner/HAR 推送验证。
- 状态：配置已同步；租户仓库已提交并推送到 `lab/master`（`8c1dd54`），主仓库已本地提交（`90a7bd8`）但未推送；主仓库原有暂存 SQL 保持原状态。

### 2026-11-24（同步 CI 镜像发布目标为 HAR：本地配置验证通过）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 问题：两仓库现有 `container-image` 仅推送 GitLab 的 `$CI_REGISTRY_IMAGE`；租户版 `package` 成功并不产生 HAR 镜像。
- 用户补充旧 CI 的实际 HAR 配置：`shell` Runner 与 `DOCKER_HUR_USERNAME`、`DOCKER_HUR_PASSWORD`、`HAR_DOCKER_HOST`、`HAR_NAMESPACE`、`IMAGE_TAG`。两仓库将沿用这些变量，各自推送 `taobot` 和 `taobot-tenant` 镜像，向部署传递 HAR 摘要；移除本轮未提交的 `package.env`/`tomllib` 方案，不更改业务或数据库。
- 验证：两仓库 YAML 解析、CI 推送地址和版本信息检查、`git diff --check`；租户 GitLab 发布结果及 HAR 标签按实际作业核对。
- 实际修改：两仓库 `container-image` 同步改用 `shell` Runner 和用户明确的五项 HAR 变量，分别构建各自镜像并将 HAR 摘要交给手动部署；`package` 与 `needs: [package]` 保持原状，未引入 `tomllib`/`package.env`。
- 验证结果：两仓库 YAML 解析及 HAR 变量、仓库、摘要的静态检查通过；`git diff --check` 通过。原本地未提交方案因默认 `python` 无 `tomllib` 而验证中断，已废弃。
- 状态：两仓库本地配置已同步并通过静态验证；普通版镜像未推送，租户版实际 GitLab Runner 与 HAR 发布尚待核对。

### 2026-11-24（同步修复媒体测试 Ruff 超长断言：配置已同步）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：租户仓库修复 `python-check` 报出的六处 Ruff 错误；主仓库仅同步修复同样存在于 `tests/media/test_agent_media_models.py` 的超长断言，其余五处位于主仓库不存在或未报错的位置。
- 影响：媒体模型测试格式及租户版 CI Ruff 结果；不改变测试断言或应用行为。
- 验证：两仓库定向 Ruff，租户仓库执行 CI 同款 `ruff check .`，两仓库执行 `git diff --check`。
- 实际结果：主仓库媒体模型测试将原超长断言拆为读取附件与断言两行；租户仓库同一处与其余五处 Ruff 报错均已修正，未改变业务逻辑或测试语义。
- 验证结果：主仓库 `uv run --no-sync ruff check tests/media/test_agent_media_models.py` 通过；租户仓库 `uv run --no-sync ruff check .` 通过；两仓库 `git diff --check` 通过。未运行 pytest。
- 状态：两仓库对应代码已同步并通过本地静态检查；GitLab Runner 尚未验证本次提交的构建与镜像推送。

### 2026-11-24（同步受保护 master 镜像 CI 与跳过测试：配置已同步）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：同步 GitLab CI 规则，受保护的 `master` 分支自动构建并推送各自镜像；移除 CI 中 Windows EXE 作业、后端 pytest 与前端 Vitest 命令，保留资源预检、Ruff、TypeScript、前端构建、wheel 包检查及部署配置检查。
- 影响：两仓库 CI 触发条件与检查时间；不修改应用代码或生产部署脚本。
- 验证：主仓库 YAML 解析、CI 静态断言和两仓库 `git diff --check`。
- 实际结果：两仓库均移除 Windows EXE 作业、后端 pytest、前端 Vitest 和对应测试报告；`container-image` 与手动生产部署作业只匹配受保护的 `master`，镜像仍按提交 SHA 推送。其余构建和静态检查继续运行。
- 验证结果：主仓库 YAML 解析及 CI 静态断言通过；两仓库 `git diff --check` 通过。租户仓库同样通过 YAML 解析和静态断言。
- 状态：两仓库配置已同步，本地验证通过；尚未在 GitLab Runner 验证真实镜像构建与推送。主仓库已有暂存 SQL 删除保持原状，不包含在本次改动。

### 2026-11-24（QQ 多条回复遇到非 JSON 正文：部分同步，验证未完成）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：仅修改两仓库多条回复正文解析器及其直接测试；模型未返回合法 JSON 时，将清理后的非空正文作为单条消息发送，不再抛出 `CHAT_MULTI_REPLY_INVALID`；合法 JSON 数组及无效空正文继续沿用现有校验。
- 影响：启用 QQ 多条回复时的正文投递；不改变提示词、模型调用与其他协议。
- 验证：两仓库分别运行 `tests/unit/test_multi_reply.py`、`tests/unit/test_conversation_processor.py` 的定向 pytest 与对应 Ruff 检查。
- 实际结果：两仓库解析器均将无法解析为 JSON 的模型正文清理后作为单条消息发送；合法 JSON 数组仍分条，空正文和合法 JSON 的错误结构仍报协议错误。两仓库同步更新了解析器和直接投递测试。
- 主仓库验证：`uv run pytest tests/unit/test_multi_reply.py tests/unit/test_conversation_processor.py --no-cov -q`（212 passed）；`uv run ruff check src/agent_bot/services/multi_reply.py tests/unit/test_multi_reply.py tests/unit/test_conversation_processor.py`（通过）。
- 租户仓库验证：同名 pytest（212 passed、1 failed），失败于 `test_unbound_qq_reports_agent_binding_without_calling_reply_model`：未绑定 QQ 的错误提示断言不符，此处与多条回复解析逻辑无关；按验证失败即停止规则，租户 Ruff 未运行。
- 状态与风险：代码已同步，验证部分完成；租户仓库既有错误提示测试失败尚未解决，未验证真实 QQ 投递。

### 2026-11-24（群聊 @ 机器人称呼：部分同步，验证未完成）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：仅调整入站群聊 @ 机器人转文本时的名称来源；每条含机器人 @ 的消息查询当前群成员资料（禁用接口缓存），其他成员仍使用现有目录。同步更新两仓库直接相关测试。
- 影响：QQ 群聊进入对话队列的机器人称呼；不改变真实 @ 消息段的发送方式。
- 验证：两仓库分别运行机器人 @ 定向测试及对应 Python 代码检查。
- 实际结果：两个仓库均已在机器人 @ 入站时调用 `get_group_member_info(no_cache=True)` 获取实时群内称呼；同步修改定向测试，覆盖目录中的旧名称和混合 @。
- 验证：主仓库 `uv run pytest tests/unit/test_conversation_bot_mention.py --no-cov -q`（18 通过）、`uv run ruff check src/agent_bot/integrations/onebot/conversation.py tests/unit/test_conversation_bot_mention.py`（通过）。租户仓库同名定向测试在加载 `tests/conftest.py` 时因缺少 `fakeredis` 失败；同名 Ruff 检查因环境中找不到 `ruff` 失败。
- 状态与风险：部分同步，租户仓库尚未完成有效验证；未验证真实 OneBot 群聊环境中的效果。依照验证失败即停止的规则，本次不扩展修改。

### 2026-11-23（MCP、插件与内置工具提示词：计划）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：调整 MCP、内置插件和内置工具的 system prompt 聚合，移除“已授权工具”名称清单，改为仅提供面向行为、边界和结果确认的指导；保留工具协议本身和本轮最终授权筛选，不改变可调用工具集合。
- 影响：Agent 的 `mcp-context`、`plugins-context`、`builtin-tools-context` 提示词内容；同步优化插件和内置工具规则的表达，避免提示词重复枚举工具。
- 验证：分别运行两仓库的 MCP/工具提示词定向测试和 Ruff；若测试失败，记录实际失败并停止扩展修改。
- 实际结果：两仓库运行时均移除“已授权工具”名称清单；插件上下文保留插件级指导和去名称化的操作约束，MCP 上下文仅保留服务标题、原生 Prompt 与宿主补充规则，内置工具上下文改为去名称化的指导条目；插件及本机工具提示词同步改为行为、边界和结果确认表达，授权筛选与工具协议未改。
- 主仓库验证：`uv run pytest tests/agent/test_chat_tools.py tests/agent/test_runtime_mcp.py tests/agent/test_mcp.py::test_mcp_usage_rule_is_a_labeled_markdown_system_context tests/agent/test_mcp.py::test_native_mcp_prompts_are_injected_as_markdown_context --no-cov -q`，**28 passed**；定向 Ruff、`compileall` 与 `git diff --check` 通过。
- 未解决风险：完整 `tests/agent/test_mcp.py` 仍有两项既有工具上限断言按 32 项预期，而当前 `MAX_MCP_TOOLS` 为 128；本次未修改该无关授权上限或测试。
- 租户仓库验证：目标文件 `compileall` 与 `git diff --check` 通过；定向 pytest 因环境缺少 `fakeredis` 无法收集，定向 Ruff 因环境没有 `ruff` 可执行文件而未运行，不能宣称租户测试完整通过。
- 状态：提示词调整已同步；租户验证受本地依赖缺失阻断。

#### 2026-11-23 二次优化计划

- 原因：上一轮虽移除了工具名称清单，但仍把工具级 `usage_prompt` 逐条拼进系统消息；去掉名称后规则失去归属，并与工具定义中的详细说明重复。
- 计划：插件和 MCP system prompt 只保留服务级指导；工具级限制继续由原生工具描述和 schema 表达；普通内置工具改为一段通用的调用、资料可信度和结果确认原则；无实际指导内容的 MCP 服务不生成空上下文。
- 影响：`plugins-context`、`mcp-context`、`builtin-tools-context` 的内容和聚合条件；工具授权、工具定义、MCP 协议和执行逻辑保持不变。
- 验证：更新提示词边界测试，运行主仓库定向 Agent 测试、Ruff、编译和差异检查；租户仓库按现有依赖条件验证。
- 实际结果：插件 system prompt 只注入插件级使用指导，工具级 `usage_prompt` 不再重复进入 system message；MCP 仅在存在原生 Prompt 或宿主补充规则时生成上下文；普通内置工具改为一段通用调用原则，原有工具描述和 schema 保留具体参数、前置条件与结果限制。
- 验证结果：主仓库定向 Agent 测试 **29 passed**，Ruff、`compileall` 和 `git diff --check` 通过；租户仓库 `compileall` 和 `git diff --check` 通过，pytest/Ruff 仍受缺少 `fakeredis` 与 `ruff` 环境依赖阻断。
- 状态：二次提示词优化已同步，授权筛选、工具协议和执行逻辑未改变。

### 2026-11-23（租户版及普通版 0.7.0 镜像：范围内已构建）

- 仓库：`taobot-tenant` 与 `agentBot`（主仓库现有版本为 0.7.0）。
- 计划：同步登记租户版发行版本提升至 0.7.0 和 Linux amd64 镜像构建；租户版保留现有 MySQL/SQLite 历史迁移片段并提供 0.7.0 升级说明，确认无租户时管理员配置。主仓库业务代码不变。
- 影响：两仓库版本对照与租户版发布资源；不把租户版 SQL/配置混入主仓库。
- 验证：分别核对两仓库版本差异文档，租户版执行定向迁移/配置及发布构建检查，在构建机核对镜像和 SQL；验证失败记录实际阻断。
- 实际结果：租户版的 Python、Web、uv 锁文件版本声明已改为 0.7.0，补充 0.7.0 升级说明并登记到发行包；现有历史 MySQL/SQLite 迁移 SQL 保留。主仓库业务代码及原有 0.7.0 版本未改动。
- 验证失败：首次执行租户仓库定向 pytest 未启动，`uv run` 替换被占用的 `.venv\\Scripts\\taobot-tenant.exe` 时返回 Windows `os error 32`。用户要求继续后再次执行同命令，0.7.0 项目已安装且测试开始，但输出连续失败标记（`...FFFFFF..F.F..F.`），发现后中断，尚无完整回溯。按仓库失败即停规则，尚未构建、验收两仓库镜像或运行升级 SQL。
- 未解决风险：租户版历史旧库直升测试不适用于本次确认的 0.6.10 起点；两仓库均未完成全量离线测试及真实 MySQL/生产数据库升级。
- 状态：两镜像在限定范围已构建并验收；此前失败与澄清过程保留在下方记录。

#### 2026-11-23 租户版复验补充（仍未通过）

- 用户明确要求重新运行租户仓库定向 pytest，增加 `--maxfail=1` 后结果为 **3 passed、1 failed**：租户版历史升级测试的旧库夹具删除了 B 站表，却仍预期退役的 `bilibili-v1` 自动补表；当前升级器最终核验报告缺少两张 B 站表。
- 两仓库业务代码、SQL 未因该失败改动；租户版 0.7.0 镜像仍未构建，也未修改远端运行服务或数据库。保留真实失败，不放宽结构核验。

#### 2026-11-23 租户版升级起点澄清

- 用户明确答复不支持缺 B 站表的更早旧库直接升级；租户版 0.7.0 后续在现有升级测试文件覆盖已完成 0.6.10 的零租户数据库版本推进，不改变主仓库独立数据库脚本与配置。

#### 2026-11-23 镜像构建进展与普通版计划

- 租户版零租户升级及发行版本定向测试 **4 passed**；Web 类型检查、构建、定向 Ruff、wheel/sdist 构建与 wheel 资源检查通过。`taobot-tenant:0.7.0` 已在 root@192.168.1.5 构建并验收 Linux amd64、包版本及 MySQL/SQLite 升级资源；旧库直升失败记录保留，未视为全套测试通过。
- 普通版计划：使用本仓库已登记的 0.7.0 版本及不含租户的配置，完成版本/包检查、前端构建、wheel/sdist 核对，并在同一构建机上生成和验收独立 `taobot:0.7.0` Linux amd64 镜像。不更改主仓库未提交业务改动或线上运行服务、数据库与凭据。

#### 2026-11-23 最终构建与限定范围验收

- 租户版：0.6.10 → 0.7.0 零租户 SQLite 升级及版本测试 **4 passed**，Web 类型检查与构建、定向 Ruff、wheel/sdist 构建及 386 项包资源检查通过；`taobot-tenant:0.7.0` 为 `linux/amd64`，ID `sha256:3506d217761d7e0bf9a9216c4da6f5e01d8ffc79a9498b95cf92606f5bf9c25e`，容器内验证包版本和 MySQL/SQLite 升级资源。
- 普通版：发行版本测试 **3 passed**，资源预检、Web 类型检查和构建、wheel/sdist 构建及 402 项包检查通过；`taobot:0.7.0` 为 `linux/amd64`，ID `sha256:253b94dd23352f006c3788d343ba6cd06d3d0fa3c8f9222d2275c7303a287a08`。容器内确认普通版 SQL，隔离内存 SQLite 完整初始化无租户表。
- 限制：历史旧库升级测试失败记录保留；未运行全量离线测试、真实 MySQL 迁移或生产数据库升级。镜像仅保留在构建机，未推送、未发布、未启动或切换线上服务；没有修改服务器凭据、数据库或主仓库已有业务改动。
- 最后只读汇总命令 `docker image ls` 误传两个镜像位置参数，Docker 返回 `requires at most 1 argument`；此前已分别通过 `docker image inspect` 和镜像只读容器验收，按失败即停规则未重试汇总命令。

### 2026-11-23（MOSS 生图关闭水印：已同步）

- 仓库：`taobot-tenant` 与 `agentBot`。
- 计划：按用户“不允许带水印”的要求，在共享 MOSS 文生图请求中固定发送 `output_watermark: {enabled: false}`；同步已有 HTTP 请求参数测试。
- 影响：仅 MOSS 图片生成请求编码及直接协议测试；不新增配置项，不修改图片文件。
- 验证：两仓库分别运行 MOSS 生图请求参数定向测试、改动 Python 文件 Ruff 和差异检查；不调用真实付费接口。
- 结果：两仓库 `src/agent_bot/media/providers.py::_generate_moss` 均固定发送 `output_watermark: {enabled: false}`，相应测试核对序列化后的实际 HTTP JSON 包含该字段。
- 验证结果：两仓库分别执行 `uv run pytest tests/media/test_generation_protocols.py::test_moss_image_downloads_one_public_png_without_forwarding_credential --no-cov -q --tb=short`，均为 **1 passed**；`uv run ruff check src/agent_bot/media/providers.py tests/media/test_generation_protocols.py` 均通过。
- 限制：仅以离线 HTTP 替身验证请求参数，未调用真实 MOSS 服务生成图片；本处完成不代表前序通用媒体接入的其他未完成检查已通过。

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

### 2026-11-23（配置页面租户必选：同步核对）

- 仓库：`agentBot`；主仓库没有对应管理员租户筛选器和机器人/插件配置入口，本次不新增无对应功能的实现。
- 结果：租户仓库已在机器人配置页和插件配置页未选择具体租户时阻止配置读取与保存；主仓库没有对应页面实现，本次无代码同步项。
- 验证：核对主仓库对应代码与差异文档；租户仓库前端定向测试 15 项与插件导航测试 12 项、TypeScript 类型检查均通过。
- 未同步范围：租户仓库新增管理员机器人配置接口尚未接入页面，各插件真实租户存储仍待后续同步设计。
- 状态：主仓库无对应代码同步项；租户仓库前端租户必选约束已完成。

### 2026-11-23（机器人配置接口 Ruff 阻塞：同步核对）

- 仓库：`agentBot`；主仓库没有对应租户机器人配置隔离测试，不修改主仓库代码。
- 结果：租户仓库已修复两条测试断言的行长检查错误，主仓库保留无对应文件的状态。
- 验证：核对主仓库差异文档；租户仓库机器人配置隔离测试 5 项和定向 Ruff 均通过。
- 状态：主仓库无同步项；租户仓库验证阻塞已解除。

### 2026-11-23（供应商与模型平台唯一：同步核对）

- 仓库：`agentBot`；主仓库没有对应租户管理员配置入口，不新增无对应功能的实现。
- 结果：租户仓库已将供应商与模型页面固定在平台唯一范围；主仓库没有对应租户页面，本次无代码同步项。
- 验证：核对主仓库页面与差异文档；租户仓库供应商平台唯一回归断言、前端定向测试和 TypeScript 类型检查通过。
- 状态：主仓库无同步项；租户仓库供应商与模型平台唯一约束已完成。

### 2026-11-23（QQ 换租户会话清理：计划，待验证）

- 仓库：`taobot-tenant`；主仓库 `agentBot` 同步状态先记为“未同步”。
- 计划：修补租户 QQ 解绑流程，在同一数据库事务中清理该 QQ 已登记会话的上下文、统一调用、Agent 执行步骤/记录、媒体、素材、任务和会话归属索引；新会话登记保存 QQ 与会话的关联键，确保 QQ 重新分配到其他租户时不会复用旧租户会话。远端 `1196799494` 的历史会话已单独按事务删除，不由代码迁移自动处理。
- 影响：租户管理 API 的 QQ 解绑/重新分配流程和租户数据隔离；不改变 Agent 选择规则、NapCat 连接配置或其他租户数据。
- 验证：运行租户管理及会话归属定向测试、Ruff；检查主仓库无租户实现，保持“未同步”记录并报告。
- 状态：计划登记，尚未修改目标代码。

#### 2026-11-23 实现补充（代码已修改，验证进行中）

- `src/agent_bot/tenants/store.py` 已加入 `session_bot` 关联登记；`remove_bot` 在同一事务中删除会话上下文、调用归档、Agent 步骤/运行、媒体、素材、记忆证据、任务及租户会话索引，并兼容读取旧会话上下文/任务中的 QQ 来源。
- 主仓库仍未同步：`agentBot` 当前没有租户管理模块，无法直接应用该租户解绑实现；两仓库差异保持“未同步”。
- 后续：增加租户管理定向测试并运行 Ruff；若验证失败停止扩展修改并记录失败原因。

#### 2026-11-23 验证结果（部分通过，按失败即停）

- 通过：`uv run ruff check src/agent_bot/tenants/store.py tests/integration/test_tenant_management.py`；新增 `test_remove_bot_deletes_qq_session_data_before_reassignment` 定向测试通过；原有 `test_tenant_isolation_and_global_qq_ownership` 通过。
- 失败：整文件 `tests/integration/test_tenant_management.py` 为 **12 passed、2 failed**。失败用例是既有 `test_tenant_increment_matches_fresh_and_preserves_existing_data`（测试夹具删除不存在的 `agent_bot_tenant_binding`）和 `test_permission_upgrade_keeps_legacy_capabilities_and_never_restores_revoked_rights`（旧夹具向当前表写入不存在的 `code` 列）；未修改这些范围外测试或数据库结构，按规则停止扩大验证。
- 远端运行库：目标会话删除事务已完成并复核为零残留；代码尚未发布到远端容器，主仓库仍未同步。
- 状态：租户仓库实现完成但整体验证部分通过；主仓库同步未完成，不能宣称两仓库发布完成。

### 2026-11-23（租户版 0.7.0 重新构建与远程发布：计划）

- 仓库：`agentBot` 与 `taobot-tenant`；本次目标是租户仓库的镜像和远端部署，主仓库只同步登记发布差异。
- 计划：核对租户仓库当前修复和验证状态后重建并推送 `taobot-tenant:0.7.0`；在备份既有 MySQL、队列及配置后发布至 `10.0.8.9`，核对数据库迁移及容器健康。验证或备份失败即停；主仓库现有未同步功能仍如实保留记录。
- 影响：租户版 Linux 镜像和远端 MySQL 部署；普通版 `taobot:0.7.0` 镜像、运行服务和数据库不受本次发布改动。
- 验证：租户版相关测试、构建与镜像校验，发布后核对数据库版本、迁移状态、健康检查；主仓库核对本次无代码改动及既有同步状态。
- 状态：计划登记；尚未开始构建或部署。

#### 2026-11-23 租户版重新构建发布验证结果（失败即停）

- 租户仓库 `uv run pytest tests/integration/test_tenant_management.py -q --no-cov --tb=short`：12 passed、2 failed；旧夹具分别引用不存在的 `agent_bot_tenant_binding` 表与 `agent_bot_tenant.code` 列。
- 因租户仓库整文件验证失败，未重建、推送新的租户版镜像，未修改线上容器、MySQL、队列和配置；此前推送的 0.7.0 镜像不含当前未提交修复。普通版主仓库本次未改代码、未重新验证，租户 QQ 会话清理功能仍未同步。
- 状态：租户版重新发布受阻；主仓库同步状态仍为未同步。

### 2026-11-23（租户版 0.7.0.1 发布：同步计划）

- 仓库：`agentBot` 与 `taobot-tenant`；租户版计划以 0.7.0.1 新镜像发布已提交的 QQ 会话清理修复。
- 计划：两仓库数据库升级器同步接受三段或四段数字稳定版本，保留迁移清单与历史校验和；主仓库普通版仍为 0.7.0，仅同步该共用版本格式能力。租户版发布包以 0.7.0.1 打包既有 MySQL/SQLite 初始化及适用增量；前端 npm 包按 SemVer 保持 0.7.0。
- 影响：主仓库数据库版本比较接口和定向测试；普通版镜像、服务、数据库不部署。租户 QQ 会话清理在主仓库没有对应租户实现，原有“未同步”状态继续如实保留。
- 验证：主仓库定向版本解析测试及 Ruff；租户版定向测试、构建包检查、镜像核对与远端健康和迁移流水。
- 状态：计划登记；尚未修改主仓库代码或启动远端服务。

#### 2026-11-23 租户版 0.7.0.1 构建结果（部分同步，失败即停）

- 主仓库数据库升级器已经同步支持三段或四段数字稳定版本，普通版发行版本仍为 `0.7.0`；相关定向测试 4 项和 Ruff 已通过。租户仓库 0.7.0.1 包、前端和定向验证通过，但整文件租户管理测试仍有 2 项旧夹具失败，具体见租户仓库记录。
- 租户版镜像在 `192.168.1.5` 构建时，获取 `ghcr.io/astral-sh/uv:0.11.2` 元数据失败：`Head "https://ghcr.io/v2/astral-sh/uv/manifests/0.11.2": EOF`；停止构建且不自动重试。新镜像未生成、未推送，`10.0.8.9` 未备份、未部署或升级数据库。
- 状态：0.7.0.1 发布受阻，主仓库租户 QQ 解绑会话清理功能仍未同步；本次仅版本格式能力部分同步，不能宣称两仓库完整同步或发布完成。

#### 2026-11-23 租户版直接拉取核对结果

- 用户改为要求在 `10.0.8.9` 直接拉取镜像。目标机从 `10.0.8.6:8899` 和 `har.loserbai.cn` 拉取 `taobot-tenant:0.7.0.1` 均返回镜像标签不存在；只成功拉取已有旧 `0.7.0`（摘要 `sha256:310d88676767be11fa337334b5c0f75b7c01157e1e524701be685a58b196b2f9`）。
- 未使用旧 0.7.0 冒充 0.7.0.1，未切换线上 Compose、数据库或容器；主仓库租户 QQ 解绑会话清理功能仍未同步。
- 状态：0.7.0.1 发布仍受镜像仓库缺少该标签阻塞。

#### 2026-11-23 用户纠正发布仓库（部分同步计划）

- 用户明确要求将租户版 0.7.0.1 构建并发布到 `har.loserbai.cn`，由 `10.0.8.9` 直接拉取。主仓库本次只登记发布目标，不修改普通版代码、镜像或服务。
- 计划：租户仓库在 `192.168.1.5` 构建 Linux amd64 镜像并推送 `har.loserbai.cn/dispatch/taobot-tenant:0.7.0.1`，再备份并切换目标机 Compose，核对健康和数据库迁移。
- 状态：计划登记；租户仓库主仓库同步缺口仍存在，尚未重新构建、推送或部署。

### 2026-11-23（租户主动问候提示词同步：计划）

- 仓库：`taobot-tenant` 与 `agentBot`；先登记两仓库版本差异，再修改目标文件。
- 计划：租户仓库为主动问候增加可编辑提示词并持久化到租户设置，调度入队使用该提示词；主仓库当前是单实例全局主动问候实现，需核对可复用的提示词配置能力并提供对应同步，或在验证后记录结构差异与未同步原因。两仓库分别更新直接测试和必要的 SQL/配置说明。
- 影响：租户主动问候设置及消息生成提示词；主仓库现有全局主动问候频率、目标和队列协议保持不变，除非代码核对确认同一字段可安全同步。
- 验证：两仓库分别运行相关主动问候测试、前端类型检查（涉及页面时）、Ruff 和 `git diff --check`；租户数据库结构修改后核对初始化 SQL 与迁移结果。任一失败立即停止扩展修改并记录真实原因。
- 实际结果：主仓库全局主动问候新增 `chat_greeting_prompt` 动态配置、设置页编辑控件和调度入队使用；租户仓库同步新增租户问候提示词字段、接口、页面、调度及数据库迁移。
- 验证：主仓库主动问候单元测试 **17 passed**。租户迁移定向组 **2 passed、2 failed**，失败原因及停止范围记录在租户仓库本节；两仓库前端类型检查、相关 Ruff 和 `git diff --check` 未执行。
- 状态：**部分同步，租户既有迁移夹具阻断整体验证**；主仓库代码已同步但未宣称本次两仓库完整验收。

### 2026-11-23（主动问候租户隔离补齐：计划）

- 仓库：`agentBot` 与 `taobot-tenant`；用户明确要求主仓库和租户版本的主动问候提示词都按租户隔离。
- 现状核对：`taobot-tenant` 已在独立租户问候表、租户凭据接口和调度领取/投递复核中按 `tenant_id` 隔离；`agentBot` 当前没有租户身份、问候表或租户 API，现有 `chat_greeting_prompt` 仍是全局运行配置。
- 计划：先确认主仓库租户架构同步范围；在没有真实租户边界前，不把全局提示词字段宣称为隔离实现。若继续实施，必须同步主仓库所需的租户身份、持久化、接口和调度边界。
- 影响：主仓库主动问候配置与运行链路、数据库结构及管理接口；普通版现有全局配置行为在形成租户边界前不作假隔离。
- 验证：两仓库分别验证租户交叉读取/写入、调度领取和投递前复核，以及相关 SQL、Ruff、前端类型检查和定向测试；任一验证失败即停止扩展修改。
- 状态：计划登记；主仓库租户隔离尚未实现，当前不能宣称两仓库完成。

### 2026-11-23（主动问候租户隔离范围确认）

- 用户确认：主仓库保持单实例，不需要租户架构；主动问候的租户隔离只在 `taobot-tenant` 实现。
- 处理：主仓库不再补租户身份、租户问候表或租户 API；现有 `chat_greeting_prompt` 作为普通版全局配置保留。租户仓库继续按 `tenant_id` 保存和复核主动问候设置。
- 验证：主仓库不追加租户隔离代码；租户仓库单独验证租户交叉访问、问候调度领取/投递前复核、迁移结构和租户前端。
- 状态：范围已确认；主仓库没有租户缺口，租户仓库最终定向验证仍需完成。

#### 2026-11-23 验证结果（租户仓库环境阻断）

- 租户仓库后端隔离测试因缺少 `fakeredis` 未加载，租户前端测试因 Vitest 过滤路径错误未执行，Ruff 因环境缺少可执行文件未执行。
- 主仓库本次没有新增租户代码，也没有因租户仓库验证阻断而修改普通版实现。
- 状态：主仓库范围已确认；租户仓库实现保持当前工作树，最终验证待依赖和测试命令环境恢复后再运行。

### 2026-11-24（收尾轮提示词边界：已完成）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：收尾轮不再注入依赖工具调用的记忆与知识规则，避免“不能再调用工具”与“需要调用工具”同时出现在同一提示词中；不改变工具授权、工具协议或执行流程。
- 影响：两仓库 Agent 收尾轮 system prompt 的条件注入。
- 验证：运行提示词定向测试、目标文件 Ruff、编译检查与 `git diff --check`；验证失败停止扩展修改并记录真实原因。
- 实际结果：`AgentPromptBuilder` 在 `final_only` 收尾轮跳过记忆与共享知识规则；新增测试确认收尾提示词不再包含依赖工具调用的指导。工具授权、工具协议和执行流程未改变。
- 验证：主仓库提示词/策略定向测试 **14 passed**；MCP、插件和工具上下文定向回归 **29 passed**；主仓库及租户目标文件 `compileall`、`git diff --check` 通过。
- 状态：已完成；租户仓库完整 pytest/Ruff 仍受既有环境依赖缺失影响，未宣称完整验证通过。

### 2026-11-24（提示词信任边界与指导规则收敛：计划）

- 仓库：`agentBot` 与 `taobot-tenant`。
- 计划：一次性完成 MCP 远程 Prompt 信任边界、收尾轮措辞、内置工具通用规则、插件服务级规则和记忆规则的收敛；继续移除工具名称清单，不改变授权筛选、工具协议和执行逻辑。
- 影响：`AgentPromptBuilder`、MCP/插件/内置工具 system context，以及两仓库对应定向测试。
- 验证：运行提示词、MCP、插件和工具定向测试，执行两仓库目标文件 Ruff、`compileall` 与 `git diff --check`；任一失败如实记录并停止扩展。
- 实际结果：完成 `mcp-context` 远程 Prompt 资料边界，插件上下文明确不授予权限；收尾轮改为“本轮不能再调用工具”；内置工具规则改为调用时机、资料可信度和结果状态指导；插件服务级规则去掉“当前可用/已授权工具”措辞；记忆规则压缩为读取、保存更正和生命周期边界。工具授权、工具协议和执行逻辑未改变。
- 验证：主仓库提示词、策略、插件、MCP 和运行时定向回归 **43 passed**；主仓库目标文件 Ruff、`compileall` 与 `git diff --check` 通过。租户仓库目标文件 `compileall` 与 `git diff --check` 通过；pytest 因缺少 `fakeredis` 无法收集，Ruff 因环境没有可执行文件未运行。
- 状态：主仓库完成；租户代码已同步，完整验证受环境依赖阻断。

### 2026-11-24（租户主动问候提示词隔离验收：范围记录）

- 仓库：`taobot-tenant` 开展租户主动问候隔离的定向验收；`agentBot` 保留普通版全局提示词，不新增租户身份或租户配置。
- 影响：本次不修改主仓库业务代码、数据库或页面；若租户仓库后续出现需要同步的普通版能力，再先登记差异后处理。
- 验证：租户仓库定向 pytest、Vitest、typecheck、Ruff 和差异检查；主仓库已有主动问候单元测试 17 项通过的记录沿用，不重复执行。
- 状态：范围已明确，租户版验证待执行。

#### 2026-11-24 租户主动问候验收结果（部分验证）

- 租户仓库已恢复锁定的开发依赖；问候调度、租户 API 和 QQ 归属定向用例 **5 passed**。租户问候迁移测试 **2 failed**：旧 SQLite 夹具引用已删除的 `agent_bot_tenant.code`，MySQL 替身引用租户仓库不存在的 `sql/comfy-plugin.sql`。
- 租户仓库按失败即停规则未继续前端、Ruff 和迁移结构验证；本次主仓库没有业务代码修改，普通版全局问候行为保持不变。
- 状态：**部分验证**；租户仓库待迁移夹具问题处理后继续验收，主仓库无租户隔离实现需求。
