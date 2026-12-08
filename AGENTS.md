# 仓库维护

- 每次更新插件功能、修复问题、调整配置或更新面向用户的文档时，同一提交更新根目录的 `CHANGELOG.md`。用简短条目说明使用者能看到的变化。
- 未发行的改动记在「未发布」。发布时新增版本小节，使用 `metadata.yaml` 中的版本号和发布日期，按从新到旧排列。保留已有版本记录。
- 日志使用 UTF-8 Markdown，与 `metadata.yaml` 放在同一目录。为 AstrBot 市场源提供日志时，`changelog_url` 使用固定到对应发布版本的公开 HTTPS 地址，返回 `text/markdown` 或 `text/plain`，并允许管理面板跨域读取。[AstrBot 市场规范](https://docs.astrbot.app/dev/plugin-market/2026-11-25.html)
- 示例默认用虚构战绩。用户指定实际对局时，公开示例可使用替换昵称后的结算图和点评。原始战绩、本地缓存和 API 凭据留在本地。
