# 启动数据库版本检测与自动升级

## 调用记录分类索引（0.6.2）

适用已具备完整统一归档表 `agent_bot_call_record` 的旧业务库。
备份并停止共享该库的旧实例后，启动清单在既有迁移之后执行
`mysql/v0.6.2.sql#call-record-classification` / `sqlite/v0.6.2.sql#call-record-classification`，
以 `call-record-classification-v1` 登记；同版本缺少流水时也执行。
完整新库已含相同生成列和索引，首次启动只核验结构并登记流水。

只新增虚拟生成列 `system_kind` 和联合索引 `idx_call_system_time`。
沿用原来的历史决策、指令识别规则和决策优先级，NULL 仍表示普通对话；
不改写正文、JSON、原类型、状态或密钥。索引保存分类结果，写入与更新自动维护，
分类计数无需逐行解析大 JSON；列表也可复用分类和时间索引。

首次建立索引会扫描既有归档，耗时与记录量、JSON 大小有关，需预留升级时间。
SQLite 原地增加虚拟列，不重建表，整个升级同一事务提交；
MySQL DDL 隐式提交，中断后按已有列和索引恢复，不重复 ADD。
手工执行 SQL 前须核对状态，两条增量语句不可盲目重复执行。
缺资源或结构不匹配时停止启动，不回退到无索引的 JSON 全表计数。

## 定时任务恢复租约（0.6.2）

适用已具备 `agent_bot_job_owner`、`agent_bot_job` 的完整旧业务库。
停止旧代码的所有实例并备份后，由启动清单在既有迁移之后执行
`mysql/v0.6.2.sql#job-recovery` / `sqlite/v0.6.2.sql#job-recovery`，登记 `job-recovery-v1`。
即使版本已为 0.6.2，缺少该迁移流水时仍执行；新库完整初始化脚本已含相同结构。

仅新增 `agent_bot_job_attempt` 及索引和外键，不修改任务、身份、密钥或历史结果。
未完成任务保留；旧 RUNNING 任务在原领取时间六分钟后可恢复，
新执行开始记录租约历史，不为升级前的执行补造记录。已有 FAILED 任务不自动复活。
正常退出可释放任务重新领取，硬中断须等租约到期；累计三次执行仍中断则停止恢复。
恢复不保证供应商侧请求幂等，可能产生重复模型费用。
MySQL DDL 可重入，SQLite 同一事务提交；升级失败停止启动，不扫描历史 SQL。

下面为通用升级机制及既有迁移说明。

正常启动 `agent-bot`、`chat` 或桌面后端时，在读取运行配置、装配插件和监听网络之前，
检查所选业务数据库的程序版本，并按 `database_upgrade.MIGRATIONS` 的明确顺序执行适用 SQL。
不会扫描并执行全部 SQL、归档脚本或重新运行完整初始化脚本。独立队列库不在本清单内。

新库使用对应后端的完整初始化脚本，其中包含版本表及迁移流水表；首次启动核验后登记版本。
同版本且迁移已完成时不重复执行增量 DDL。没有结构变化的软件版本只更新版本记录。

## 已有部署的首次版本登记

支持已完成 0.5.5 模型身份及记忆生命周期升级的 0.5.5、0.5.6、0.5.7 完整结构。
这些旧版没有数据库版本表，因此先核对实际表列及模型身份唯一索引，不用软件版本猜测库状态。
起点匹配后自动补齐 `mysql/v0.5.7.sql#startup-versioning` / `sqlite/v0.5.7.sql#startup-versioning`，
并执行 `mysql/v0.5.7.sql#bilibili-init` / `sqlite/v0.5.7.sql#bilibili-init`，保留已有配置、凭据、账号与业务数据。
已手工执行 B站增量的库可直接登记，不覆盖已有账号。

更旧或结构不完整的部署若缺少所需历史数据转换，会停止启动并提示缺少的结构。
请先完成原版本升级说明中的模型身份、会话及记忆数据迁移；不能为了通过检测而手填版本号。
无引用的历史归档已删除；`sql/script/` 中的手动过渡及旧表清理脚本不会自动执行。

## Comfy 插件兼容选择（0.5.9）

完整 0.5.5–0.5.9 起点通过结构核验后，先完成 B站结构步骤，再执行
`mysql/v0.5.9.sql#comfy-plugin` / `sqlite/v0.5.9.sql#comfy-plugin`。
该步骤无结构变化：仅旧 `chat_local_workflow_enabled=true` 时，在原有插件列表补入 `comfy`；
列表缺失时保留原默认 `qqbot`，显式空列表只添加 `comfy`。变更同时增加配置 revision，
工作流、默认选择、连接配置及密钥保留。新库默认不启用 Comfy。

`comfy-plugin-v1` 流水保证只执行一次。用户以后停用不会被再次开启；
不要脱离迁移流水重复手工执行这份数据 SQL。SQLite 与 MySQL 均在同一数据事务内更新，
失败回滚并停止启动，不读取部分升级的运行配置。

## 素材来源类型与标签（0.5.9）

完成上述步骤后执行 `mysql/v0.5.9.sql#material-classification` / `sqlite/v0.5.9.sql#material-classification`，
以 `material-classification-v1` 登记迁移。升级起点必须已具备完整 `chat_material` 素材表；
无版本旧库允许缺少这两个新增关联表，但不会放宽原素材表的结构要求。
该步骤仅新增 `chat_material_category`、`chat_material_tag` 与筛选索引，保留所有原件和旧数据，
不猜测、回填历史素材的未知来源类型或标签。新库完整初始化脚本包含相同有效结构。

## Agent 独立人格（0.5.10）

完成上述步骤后，以 `agent-personality-v1` 登记 `mysql/v0.5.10.sql#agent-personality` /
`sqlite/v0.5.10.sql#agent-personality`。适用起点包括已完成历史模型身份与记忆升级的完整
0.5.5–0.5.10 部署；即使版本表已是 0.5.10，缺少该迁移流水仍须执行。
无版本库只允许缺少新增 `personality_prompt`，不会放宽任何既有 Agent 字段的核验。

每个 Agent 新增独立人格，旧数据初始化为空字符串；`system_prompt` 原角色原样保留，
不会拆分、移动或改写旧角色、模型选择、工具权限、关联、配置、密钥及历史数据。
SQLite 新增 `TEXT NOT NULL DEFAULT ''`，在原子写事务中完成。
MySQL 为兼容不支持文本默认值的版本，最终为 `MEDIUMTEXT NOT NULL` 且不设置默认值；
先添加可空列，只为该新列的 NULL 回填空字符串，再收紧为非空。
完整新库使用同后端相同定义，MySQL 新建 Agent 由应用显式提供人格字符串。

启动升级器核验类型、可空性与默认值，完整新库或已手工完成的库只登记流水，
不会重复 `ADD COLUMN`；已完成的流水在每次启动仍核验该列最终定义。
MySQL 中断后重启按列状态跳过已提交的 ADD，恢复回填及非空约束，保留已有非空人格；
未知的同名列结构会停止启动。手工执行时应先检查列状态，再按上述顺序执行尚未完成步骤，
不能把这份含 ADD 的独立 SQL 当作可任意重复执行的脚本。

## 独立表情包图库（0.5.10）

完成上述步骤后，以 `stickers-v1` 登记 `mysql/v0.5.10.sql#stickers-init` /
`sqlite/v0.5.10.sql#stickers-init`。适用完整 0.5.5 至 0.5.10 业务库；同版本缺少流水仍执行。
无版本基线只排除新增 `agent_bot_sticker`，不会放宽任何既有业务表的要求。
只增加图库元数据表与索引，不修改配置、凭据、原素材、历史记录或插件启用列表。
完整初始化包含同后端相同定义；`CREATE TABLE IF NOT EXISTS` 支持 MySQL 已提交 DDL
后的重入恢复，SQLite 在统一事务内升级。现有同名不完整表不会被重建，结构核验失败即停止。

文件保存在启动媒体目录的 `stickers/`，不包含于 SQL 或发布包；原件与 PNG 识图预览分开。
删除先写墓碑使条目不可访问，再删除两份文件；文件清理若中断，下次独占启动继续清理。
活跃原件按 SHA256 去重，删除解除唯一占位；墓碑保留原摘要与修订，允许再次上传相同内容。
升级不自动启用插件或重新识图，已有部署不重建数据库。

## 长期互动驱动的表达习惯（0.6.0）

完成前述登记步骤后执行 `mysql/v0.6.0.sql#agent-evolution` / `sqlite/v0.6.0.sql#agent-evolution`，以
`agent-evolution-v1` 登记。适用已完成旧版模型身份与记忆升级的完整 0.5.5 至 0.6.0
业务库；同版本缺少流水时也补齐。只增加 `agent_bot_evolution_config`、
`agent_bot_evolution_profile` 和 `agent_bot_evolution_event` 及其索引、外键。
不修改原角色、人格、模型、工具授权、凭据、记忆或历史，不从旧聊天记录回填猜测。

无版本基线只允许缺少这三张新增表，不放宽其他业务结构。新库完整初始化包含相同结构；
MySQL 外键与 Agent 主键保持 `BIGINT UNSIGNED` 一致，SQLite 采用对应整数主键。
`CREATE TABLE IF NOT EXISTS` 支持中断重入；SQLite 在统一事务中完成，MySQL 已提交表
可继续恢复，最终缺列核验失败即停止。发布包显式包含两种增量，缺失时构建或启动明确失败。

新功能默认启用，初始零状态不改变旧行为。只从发布后真实入站明确反馈积累，至少三个
UTC 日期且跨度七天、反向抵消后净支持三次才调整一档，档位限制为负三至三。
管理暂停不清数据，重置保留审计但消费旧反馈；删除 Agent 随外键级联清理专属演化数据。
会话密钥改变后匿名用户身份空间更新，旧记录继续保留，不参与新身份的演化。

## 不依赖角色的演化及独立记录（0.6.0）

在 `agent-evolution-v1` 之后执行 `mysql/v0.6.0.sql#evolution-independent` /
`sqlite/v0.6.0.sql#evolution-independent`，以 `evolution-independent-v2` 登记。
适用已完成前述历史结构及演化 v1 的业务库；同版本缺少新增流水时仍须执行。

新增 `agent_bot_evolution_scope`、`agent_bot_evolution_state` 和
`agent_bot_evolution_record`。固定 `global` 范围不关联任何角色；角色范围关联可空，
角色删除通过 `ON DELETE SET NULL` 解除关联，状态及事件不级联删除。
应用改用新三表；旧 v1 三表作为兼容基线原样保留，不重建、不删除，也不继续双写。

迁移按 `agent:ID` 复制旧配置，保留旧画像 ID、事件 ID、消费标记和全部证据引用。
只复制尚不存在的稳定键，重入不覆盖新状态。新部署执行完整初始化获得同样结构，首次启动登记独立增量时
创建通用范围。MySQL DDL 可中断重入，复制数据在随后事务内提交；SQLite 由启动升级器
在一个事务中完成。不得改写已经登记的 v1 SQL，也不扫描历史脚本批量执行。

通用演化无需已有角色，可查看、暂停、重置；可选角色范围保留独立状态。
管理端 `/evolution/records` 独立分页显示各范围的反馈、变化和重置，并支持类型与范围筛选。
旧 `/agents/{id}/evolution` 接口继续仅作用于对应角色范围。
完整初始化、增量和包资源一起更新，发布包缺失任一后端脚本时明确失败。

## 四阶段持续智能体（0.6.3）

在 `call-record-classification-v1` 之后登记 `persistent-agent-v1`，执行
`mysql/v0.6.3.sql#persistent-agent` / `sqlite/v0.6.3.sql#persistent-agent`。完整 0.6.2 业务库更新至 0.6.3
时自动执行；0.6.3 同版本缺少该流水时仍追加执行，更早部署先完成前述历史兼容起点。

只新增 `agent_bot_autonomy_profile`、`agent_bot_autonomy_task`、
`agent_bot_autonomy_episode`、`agent_bot_autonomy_proposal`、`agent_bot_autonomy_audit`
及索引、外键。不重建旧表、不回填推测身份、不更改凭据、配置或已有任务。
新身份默认暂停，升级本身不启动自主模型调用。两种完整初始化包含相同定义。

SQLite 在升级事务内原子提交；MySQL 的 `CREATE TABLE IF NOT EXISTS` 可中断重入，
恢复后须完整核验结构，异常同名表不会被自动删除。旧库基线仅允许缺少新增五表，
不放宽历史业务结构要求。两种增量均为发布必需资源，缺失则构建、包检查或启动失败。

## 版本、校验和与失败

- `agent_bot_schema_version` 记录最终核验成功的程序版本；升级前后可查询该表核对。
- `agent_bot_schema_migration` 记录迁移 ID、版本、当前后端 SQL 的 SHA256、状态及完成时间。
  已执行脚本的内容或所属版本改变会阻止启动；后续变更必须新增迁移 ID。
- 数据库版本高于程序版本时拒绝启动，不自动降级；恢复旧版程序前需核对数据兼容性。
- 缺资源、锁不可用或执行失败时停止启动，不回退初始化、数据库后端或旧环境配置。
- SQLite 在同一个 `BEGIN IMMEDIATE` 写事务内升级、核验和更新版本，失败整体回滚。
- MySQL 使用专属连接命名锁保护完整过程；DDL 隐式提交，失败可能留下已完成结构。
  迁移流水保留失败状态且不推进版本。只有清单明确标记可重入的步骤允许重新启动重试；
  其他中断步骤须先修复或恢复备份，禁止盲目重放 SQL。

## 运维与新增迁移

升级会改变所选业务数据库。按正常发布流程保存一致备份，停止共享同一数据库的旧版实例。
命名锁只协调采用该机制的新实例，不会阻止未升级的旧程序访问业务表。

可显式运行 `taobot database upgrade` 提前完成与启动相同的升级并查看结果。
普通 `settings list` 等离线配置命令不执行迁移，也不启动机器人。

后续数据库结构变更须同步完整 MySQL / SQLite 初始化脚本、提供两种后端增量，
并在清单登记目标版本、唯一 ID、文件名与重入策略。文件显式加入 wheel / 源码包，
包检查和构建钩子在缺失时失败；不要修改已应用的历史增量。


## 角色人物图持久化（0.6.3 补充迁移）

完成已有 0.6.3 的 `persistent-agent-v1` 后，自动执行并登记 `agent-portrait-v1`，
对应 `mysql/v0.6.3.sql#agent-portrait` / `sqlite/v0.6.3.sql#agent-portrait`。版本号已为 0.6.3 但未登记
该步骤的部署仍会补执行；重复启动不重放已完成迁移，缺失脚本或结构核验失败停止启动。
只新增 `agent_bot_agent_portrait`，旧角色默认无图片，不修改旧角色、配置或密钥。
每张图片最大 5 MiB，以二进制保存于所选数据库，与角色配置同事务写入并校验角色版本。
图片不在 `data/media`，不参加附件过期清理，删除角色时由外键级联删除。
新库完整 MySQL / SQLite 初始化脚本包含相同结构；备份人物图须包含这张表。
旧版页面未上传的浏览器临时预览无法迁移，需要重新选择图片并保存 Agent。


## Job Agent 执行迁移（0.6.3 补充）

完成 `agent-portrait-v1` 后执行 `job-agent-execution-v1`，对应
`mysql/v0.6.3.sql#job-agent-execution` / `sqlite/v0.6.3.sql#job-agent-execution`。适用于已有 Job 表的完整
0.6.3 库；已是 0.6.3 但缺少该流水也会自动补执行。更早版本先按既有清单升级。

为 `agent_bot_job` 新增可空 `agent_code` 和 `execution_context`，不重建表、不改任务正文、
配置或密钥，无新增索引/外键。后者仅保存创建时本地工具授权及 MCP 服务白名单，
不保存聊天令牌、模型或远程服务凭据。旧行均为空，继续纯文本兼容；新任务均通过 Agent
工具循环执行，未选择命名 Agent 时使用原模型及提示，不因 agent_code 为空降级。
角色被删除/禁用或执行器缺失时明确失败，不自动切换其他角色或纯文本模型。

SQLite 事务内升级；MySQL 每个 ADD 可能隐式提交，重启按实际字段逐项补齐并核验类型、
可空性和默认值，拒绝错误同名字段。迁移与完整初始化结构同步，发布包必须包含两种脚本。
先备份并停止旧执行实例，再更新后启动服务或执行 `taobot database upgrade`（`taobot db upgrade` 为同一入口的别名）；升级本身不会开启
`chat_job_enabled` 或执行新任务。
