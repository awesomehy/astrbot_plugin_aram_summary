# 海斗战报

AstrBot 群聊插件。群成员绑定国服英雄联盟 ID 后，插件检查新完成的海克斯大乱斗。战报结合局内表现和 AramHex 的英雄与海克斯统计，调用 AstrBot 的聊天模型，为同一队五人各写一段短点评。

## 安装

需要 AstrBot 4.23.0 或以上的 4.x 版本，以及支持群聊消息的 AstrBot 平台适配器。插件使用 Python 标准库和 AstrBot API。

1. 在 AstrBot 管理面板的插件页通过仓库地址安装 `https://github.com/awesomehy/astrbot_plugin_aram_summary`。也可将插件目录放到 `data/plugins/astrbot_plugin_aram_summary/` 后加载。
2. 在插件配置中填入绩查查 API Token，或给 AstrBot 进程设置 `CHACHACHA_API_TOKEN`。环境变量优先。
3. 在 AstrBot 配置可用的聊天模型。插件设置中可以优先指定点评模型。留空或指定模型不可用时，使用接收战报的群会话当前选择的对话模型。
4. 在目标群内绑定账号，新结算的海克斯大乱斗会自动生成战报。

## 配置

| 配置项 | 用途 |
| --- | --- |
| `api_token` | 绩查查 API Token，通过 AstrBot 插件配置管理 |
| `default_area` | 默认国服大区，留空时绑定需要填写大区 |
| `poll_interval_seconds` | 战绩轮询间隔，默认 600 秒，可设 120–3600 秒 |
| `aramhex_sync_interval_hours` | AramHex 快照检查间隔，默认 24 小时，可设 1–168 小时 |
| `review_provider_id` | 优先使用的 AstrBot 聊天模型，可在配置界面选择。未设置或调用失败时使用群会话的聊天模型 |
| `review_prompt` | 点评提示词。留空使用 [内置提示词](report.py)。可用 `{{MATCH_JSON}}` 指定对局数据的位置，省略时自动把数据附在末尾 |
| `mayhem_queue_ids` | 要监测的队列 ID，默认 `2400` |

## 群聊指令

| 命令 | 用途 |
| --- | --- |
| `/海斗` | 查看用法 |
| `/海斗 绑定 星星汽水#12345 艾欧尼亚` | 验证账号并订阅该群的战报 |
| `/海斗 绑定 星星汽水#12345` | 已配置默认大区时可省略大区 |
| `/海斗 状态` | 查看本人在当前群的绑定及战绩接口状态 |
| `/海斗 解绑` | 取消本人在当前群的绑定 |

命令别名为 `/aram`，前缀遵循 AstrBot 配置。绑定需由群成员自愿登记，绩查查会核对账号及生涯公开状态。同局同群只推送一次。群里同时有两队的成员绑定时，以本群最近绑定的参赛成员所在队伍为点评视角。

## 战绩、海克斯和模型数据

- 绩查查提供[账号查询](https://s.apifox.cn/fab31940-6f4b-4b49-9263-32c82ca75381/api-283962875)、[分页战绩](https://s.apifox.cn/fab31940-6f4b-4b49-9263-32c82ca75381/api-283962877)和[单场详情](https://s.apifox.cn/fab31940-6f4b-4b49-9263-32c82ca75381/api-498966956)。同一账号在不同群共享战绩查询。默认每 10 分钟轮询，连续运行 30 天时，每个账号约有 4,320 次常规列表请求，另计绑定和补查。请按服务商实际额度配置。
- 海克斯适配来自[海克斯大乱斗统计数据（AramHex）](https://github.com/czgreat/aramhex-data)，采用 [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)。只使用同版本可用的常规快照作为历史参考。插件在后台检查更新，保留通过校验的快照以便离线使用。快照缺失时仍可根据实战生成点评。
- 英雄、装备和强化的中文资料来自[腾讯英雄联盟资料站](https://101.qq.com/)、[CommunityDragon](https://www.communitydragon.org/)和 [ARAMGG](https://aramgg.com/)。
- 点评通过 [AstrBot 模型 API](https://docs.astrbot.app/dev/star/guides/ai/models.html) 发送给所选模型。输入包括游戏昵称、英雄、相关局内统计和可用的适配参考。绩查查 Token、PUUID、群聊 ID 和微信 ID 用于各自的查询及路由环节。两个模型入口均不可用时，群里会收到只包含同队成员的规则简报。

绑定、去重记录和公开快照缓存保存在 AstrBot 为插件分配的 `data/plugin_data/astrbot_plugin_aram_summary/`。插件只播报绑定之后结束的完整对局，补查窗口为最近 36 小时。发送结果不确定时保留去重记录，以免重启后重复播报。
