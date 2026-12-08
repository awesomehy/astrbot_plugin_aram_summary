# 海斗战报

AstrBot 的英雄联盟国服海克斯大乱斗插件。群聊和私聊都能绑定账号，按需查询对局。插件结合局内数据和 AramHex 的英雄与海克斯强化统计，为同队五人生成赛后点评，还可以附上结算图。[AramHex 数据](https://github.com/czgreat/aramhex-data) · [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)

## 安装与使用

1. 使用 **AstrBot 4.x，最低 4.23.0**。在管理面板打开 **插件 → 安装插件 → 从链接安装**，填入本仓库地址。[GitHub 仓库](https://github.com/awesomehy/astrbot_plugin_aram_summary)
2. 打开「海斗战报」的插件配置，填入自己的 **绩查查 API Token**。点评默认使用当前会话的聊天模型，也可在插件配置中优先指定模型。需要图片时，打开 **生成结算图**，机器人会先发点评，再单独发图。
3. 在群聊或私聊发送绑定和查战绩指令。绑定前请确认该账号的生涯数据已公开。

```text
/海斗绑定 星星汽水#12345 艾欧尼亚
/海斗战绩
/海斗战绩 2
```

`/海斗战绩` 默认查最近一场，带数字时查最近第几场。`/海斗` 查看帮助，`/海斗 状态` 查看当前绑定，`/海斗 解绑` 解除绑定。各群与私聊的绑定相互独立。战绩自动轮询默认关闭，查询到不足 8 分钟的对局时会提示重开。

## 结算图示例

以下图片由插件使用虚构对局生成。

| 胜利 · 本局 MVP | 战败 · 本局战犯 |
| --- | --- |
| ![胜利结算图，包含 MVP、K/D/A 和输出占比](docs/images/settlement-win.png) | ![战败结算图，包含战犯、K/D/A 和输出占比](docs/images/settlement-loss.png) |

[绩查查 API 文档](https://s.apifox.cn/fab31940-6f4b-4b49-9263-32c82ca75381) · [更新日志](CHANGELOG.md)
