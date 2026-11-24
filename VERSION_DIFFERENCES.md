# 主仓库与租户仓库版本差异

> 文档用途：记录 `agentBot` 主仓库与 `taobot-tenant` 租户仓库的当前实现差异，作为后续修改前的对照基线。
>
> 更新时间：2026-11-23

## 对照基线

| 项目 | 主仓库 | 租户仓库 |
| --- | --- | --- |
| 本地目录 | `D:\items\web\agentBot` | `D:\items\web\taobot-tenant` |
| 发布包名 | `taobot` | `taobot-tenant` |
| `pyproject.toml` 版本 | `0.7.0` | `0.7.0` |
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

- 租户仓库包含租户表、权限、数据范围、Token 用量和主动问候结构；0.7.0 新库仍使用 `sql/v0.6.8.sql`、`sql/v0.6.8.sqlite.sql`，既有库仍使用 `sql/mysql/v0.6.10.sql`、`sql/sqlite/v0.6.10.sql` 已登记的历史增量。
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

### 2026-11-24（CI 仅按当前版本推送 HAR 镜像：本地验证通过）

- 仓库：`agentBot` 与 `taobot-tenant`，两仓库先登记再同步修改 CI。
- 问题：`deploy-production` 在 Shell Runner 中执行 Alpine 的 `apk` 失败；用户要求不再执行生产部署，只构建当前版本号的镜像并推送 HAR。
- 计划：删除生产部署作业、部署专用检查与镜像摘要交接；保留 Dockerfile 必需的 wheel 构建，由镜像作业读取包 artifact 中 `pyproject.toml` 的当前发行版本作为 HAR 标签并推送。保留受保护 `master` 自动构建和镜像作业不 checkout 源码的设置。
- 影响：主仓库镜像标签为 `har.loserbai.cn/dispatch/taobot:0.7.0`，租户版独立使用自己的版本；流水线不再提供生产 SSH 部署作业。
- 验证：分别解析两仓库 YAML、核对版本标签与 job 依赖、执行 `git diff --check`；不运行真实部署，实际 HAR 推送结果以 GitLab 作业为准。失败立即记录。
- 实际结果：两仓库删除 `deploy-production`、`deployment-check` 和镜像摘要 artifact；镜像作业从 wheel 构建 artifact 的 `pyproject.toml` 读取版本，继续自动向 HAR 推送；`package` 保留 wheel 构建并只等待 Python 与前端检查。
- 验证结果：两仓库 YAML 解析和 CI 依赖断言通过；Git Bash 实际执行镜像作业的版本提取命令，主仓库得到 `har.loserbai.cn/dispatch/taobot:0.7.0`，租户版得到 `har.loserbai.cn/dispatch/taobot-tenant:0.7.0.1`；`git diff --check` 通过。
- 未解决风险：HAR 凭据及真实 Docker 构建/推送须由受保护 `master` 的 GitLab 作业验证；本地未触发生产部署。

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
