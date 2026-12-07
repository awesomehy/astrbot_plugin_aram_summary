# 海斗战报

AstrBot 海克斯大乱斗点评插件。成员可以在群聊或私聊绑定国服英雄联盟 ID，按需查询最近的对局。战报结合局内表现和 AramHex 的英雄与海克斯统计，调用 AstrBot 的聊天模型，为同一队五人各写一段短点评。

## 安装

需要 AstrBot 4.23.0 或以上的 4.x 版本，以及支持群聊消息的 AstrBot 平台适配器。插件使用 Python 标准库和 AstrBot API。

1. 在 AstrBot 管理面板的插件页通过仓库地址安装 `https://github.com/awesomehy/astrbot_plugin_aram_summary`。也可将插件目录放到 `data/plugins/astrbot_plugin_aram_summary/` 后加载。
2. 在插件配置中填入绩查查 API Token，或给 AstrBot 进程设置 `CHACHACHA_API_TOKEN`。环境变量优先。
3. 在 AstrBot 配置可用的聊天模型。插件设置中可以优先指定点评模型。留空或指定模型不可用时，使用接收战报的群会话当前选择的对话模型。
4. 在群聊或私聊发送 `/海斗绑定 昵称#数字ID 大区`，再用 `/海斗战绩` 查询最近一场。

## 配置

| 配置项 | 用途 |
| --- | --- |
| `api_token` | 绩查查 API Token，通过 AstrBot 插件配置管理 |
| `default_area` | 默认国服大区，留空时绑定需要填写大区 |
| `enable_auto_poll` | 群聊战绩轮询与自动播报，默认关闭（`false`） |
| `poll_interval_seconds` | 开启轮询后生效，默认 600 秒，可设 120–3600 秒 |
| `aramhex_sync_interval_hours` | AramHex 公开快照检查间隔，默认 24 小时，可设 1–168 小时，独立于战绩轮询 |
| `review_provider_id` | 优先使用的 AstrBot 聊天模型，可在配置界面选择。未设置或调用失败时使用群会话的聊天模型 |
| `review_prompt` | 安装时填入[默认点评提示词](_conf_schema.json)，可直接修改。留空恢复默认。可用 `{{MATCH_JSON}}` 指定对局数据的位置，省略时自动把数据附在末尾 |
| `mayhem_queue_ids` | 要查询的队列 ID，默认 `2400` |

## 群聊和私聊指令

| 命令 | 用途 |
| --- | --- |
| `/海斗` | 查看用法 |
| `/海斗绑定 星星汽水#12345 艾欧尼亚` | 验证账号并绑定到当前会话 |
| `/海斗绑定 星星汽水#12345` | 已配置默认大区时可省略大区 |
| `/海斗战绩` | 点评已绑定账号最近一场已结算的海克斯大乱斗 |
| `/海斗战绩 2` | 点评最近第二场，也可填写其他正整数 |
| `/海斗 状态` | 查看本人在当前会话的绑定及战绩接口状态 |
| `/海斗 解绑` | 取消本人在当前会话的绑定 |

命令前缀遵循 AstrBot 配置。`/海斗 绑定` 和 `/海斗 战绩` 仍可使用，`/海斗` 的别名为 `/aram`。各群与私聊的绑定彼此独立。默认仅在用户主动绑定或查询战绩时调用绩查查。绑定时会核对账号及生涯公开状态。开启战绩轮询后，群聊可自动推送新对局，同局同群只推送一次。群里同时有两队的成员绑定时，自动战报以本群最近绑定的参赛成员所在队伍为点评视角。

## 战绩、海克斯和模型数据

- 手动绑定和查询使用绩查查的账号、分页战绩及单场详情接口。启用轮询后，同一账号在不同群共享轮询请求。按默认间隔每 10 分钟轮询，连续运行 30 天，每个账号约有 4,320 次常规列表请求，另计绑定、手动查询和补查。[账号查询](https://s.apifox.cn/fab31940-6f4b-4b49-9263-32c82ca75381/api-283962875) · [分页战绩](https://s.apifox.cn/fab31940-6f4b-4b49-9263-32c82ca75381/api-283962877) · [单场详情](https://s.apifox.cn/fab31940-6f4b-4b49-9263-32c82ca75381/api-498966956)
- 海克斯适配使用 AramHex 同版本可用的常规快照。后台检查的是公开数据，独立于绩查查战绩查询。插件保留通过校验的快照以便离线使用。快照缺失时仍可根据实战生成点评。[AramHex 数据](https://github.com/czgreat/aramhex-data) · [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)
- 英雄、装备和强化的中文资料来自[腾讯英雄联盟资料站](https://101.qq.com/)、[CommunityDragon](https://www.communitydragon.org/)和 [ARAMGG](https://aramgg.com/)。
- 点评通过 [AstrBot 模型 API](https://docs.astrbot.app/dev/star/guides/ai/models.html) 发送给所选模型。输入包括游戏昵称、英雄、相关局内统计和可用的适配参考。绩查查 Token、PUUID、群聊 ID 和微信 ID 用于各自的查询及路由环节。两个模型入口均不可用时，群里会收到只包含同队成员的规则简报。

绑定、去重记录和公开快照缓存保存在 AstrBot 为插件分配的 `data/plugin_data/astrbot_plugin_aram_summary/`。手动查询可读取绑定前的战绩，按服务商返回的历史记录范围分页。启用自动播报后，只处理绑定之后结束的完整对局，补查窗口为最近 36 小时。发送结果不确定时保留去重记录，以免重启后重复播报。
