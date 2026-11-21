# DSH 集成模块

此包是可选的 DSH 边界，不属于 QQ、OneBot、媒体或普通 Agent 业务插件。

当前实现：

- 管理页面：独立 `/dsh/management` 入口，默认关闭，复用既有管理员登录；独立 `/dsh/review` 审查入口复用同一管理壳和认证，不加载 QQ 或普通工作台；
- API 探针与提案交接：独立 `/dsh/api/v1/status`、`/dsh/api/v1/proposals`，默认关闭，只接受与管理员密码不同的专用令牌；提案、人工处置和外部验证报告使用独立的有界持久化收件箱；
- 出站 Bridge：严格的只读 `status/read/search/tree` 协议、调用截止时间、最大深度、并发限制、响应大小限制和脱敏审计；
- Agent 工具适配：管理端命名 Agent 可显式授权 `dsh_submit_proposal`，把摘要交给共享提案收件箱；只读 Bridge 工具仍未装配到生产 ToolRuntime，避免现有配置悄然扩大工作区权限；

启用交接 API（`AGENT_BOT_DSH_API_ENABLED=1`、独立 `AGENT_BOT_DSH_API_TOKEN`）且配置 taobot 管理员密码后，访问 taobot 服务上的 `/dsh/review`。页面使用管理员密码登录；如果要在 DSH 右侧浏览器打开，还需配置 `AGENT_BOT_DSH_EMBED_ENABLED=1` 和 `AGENT_BOT_DSH_EMBED_ORIGIN`。确认接受只登记人工决定，显示的验证结果是 DSH 客户端自报，而非测试或沙箱证明。

明确未实现：自动发起 DSH 分析或沙箱执行、任意 shell、写文件、删文件、安装依赖、服务重启、QQ/B站副作用、自动审批、自动部署、管理员密码转发和 DSH 原生插件包。

安全原则：测试会执行项目代码，不能被声明成只读；文件写入和命令执行必须由 DSH 原生审批，并应在隔离副本完成。任何 DSH Bridge 不可用只影响集成，不应阻断 bot 业务。
