# xiaoai-agent

让小爱音箱 Pro（LX06）成为家庭 AI 助手的语音入口。小爱同学继续处理原生指令，另一个唤醒词接入家中 Linux 服务器。你可以连续追问、查传感器，把耗时任务交给后台，也可以在需要时进入能插话的实时通话。

**实机范围**　LX06 · 固件 1.94.41 · 32 位 ARM 用户空间 · 128 MiB 内存 · Ubuntu x86_64 服务器。其他固件的语音日志、声卡和进程管理方式可能不同。项目与小米、模型服务商没有隶属关系。

> [!IMPORTANT]
> 运行需要自有音箱已具备授权的 SSH 密钥访问。第一次接触请先读[硬件、备份与恢复](docs/01-device.md)。仓库提供只读 USB 识别工具，不分发固件、通用写入程序、用户声学特征或任何账号配置。无需设备也能跑离线测试。

## 直接部署

下载 [v0.1.0 预编译包](https://github.com/Laserpet/xiaoai-agent/raw/main/dist/xiaoai-agent-0.1.0-lx06-armhf.tar.gz) 和 [SHA-256 清单](https://github.com/Laserpet/xiaoai-agent/raw/main/dist/SHA256SUMS)。包内有三份 ARM 程序、双音、服务器源码、服务模板和中文手册。它部署在服务器上，服务器负责把 ARM 程序送到音箱。模型权重、私钥和唤醒模板需另外准备。

想换成自己的唤醒词，请看 [录入、换词与重新编译](docs/04-voice.md)。换发音只需重录，改变识别算法才需要编译。

## 先选一个目标

| 想实现的效果 | 需要的步骤 | 验收口令 |
|---|---|---|
| 小米转写，模型作答，小米播报 | [01 设备](docs/01-device.md) → [02 语音桥](docs/02-bridge.md) | 小爱同学，请问大模型，为什么会有彩虹 |
| 用 Agent 查天气、搜索、追问 | 再做 [03 Agent 服务](docs/03-agent.md) | 小爱同学，请问赫尔墨斯，明天要带伞吗 |
| 直接喊名字，多轮对话 | 再做 [04 唤醒与连续对话](docs/04-voice.md) | 赫尔墨斯 → 上行双音 → 现在几点了 |
| 灯光、传感器、记忆、后台任务、日历、主动播报 | 在 03 之后按需选 [05 扩展能力](docs/05-skills.md) | 检查一下服务器状态 |
| GPT Live 全双工语音 | 在 04 之后做 [06 实时通话](docs/06-live.md) | 进入实时对话 → 再次响铃后提问 |
| 排查故障、关闭服务、回退 | [07 运维与验收](docs/07-operations.md) | 退下，或按麦克风静音键 |

基础问答可以直接选服务商。连续对话和技能当前使用 Hermes Agent 的 Python 接口，默认模型配置面向 OpenCode Go。公开版默认天气示例城市为北京，个人记忆默认关闭。Outlook 需要另行注册应用，实机未完成个人账户授权。

## 从声音到结果

```mermaid
flowchart TD
    A["小爱同学"] --> B["小米语音识别"]
    B --> C["bridge.py 读取带触发词的最终转写"]
    C --> D["基础问答"]
    C --> E["受限的 Hermes 助手"]
    F["本机匹配自定义唤醒词"] --> G["局域网 SSH 音频"]
    G --> H["服务器 SenseVoice Small"]
    H --> E
    E --> I["天气 / 搜索 / 授权的家庭设备"]
    E --> J["后台队列 → ntfy 手机通知"]
    D --> K["小米原生播报"]
    E --> K
    H -->|"明确说进入实时对话"| L["GPT Live · WebRTC"]
    L <-->|"双向语音"| G
    L -->|"按需委托转写问题"| E
```

音箱本地用六路麦克风做近场、远场特征匹配。正常多轮模式在回答播完后才播放上行双音并计时，约 5.5 秒无人说话就以下行双音退出。Live 模式不等每轮提示音，可以边听边打断。两种模式都不验证说话人。

## 五分钟看懂项目

1. 看 [设备接入记录](docs/01-device.md)，先确认你的设备是否满足前提。
2. 在开发机用 Python 3.12 或更新版本跑离线测试。以下命令在 Linux 的项目根目录执行。
3. 看 [部署指南](docs/02-bridge.md)，先跑不出声的连接检查，再用固定测试句验证播报。后续每加一层都留有单独的验收方法。

```bash
git clone https://github.com/Laserpet/xiaoai-agent.git
cd xiaoai-agent
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-test.txt
python -m unittest discover -v
```

测试使用模拟请求、临时数据库和程序生成的双音，不会控制家电、连接真人麦克风或提交云端任务。交叉编译单独安装 `ziglang==0.14.1` 并执行 `python deploy/build_audio.py`。

## 源码导览

| 文件 | 负责的工作 |
|---|---|
| [bridge.py](bridge.py) · [wake.py](wake.py) | SSH 主机校验、触发词路由、部署和监督音箱端程序 |
| [kws/](kws/) | 本机匹配、原生回答暂停、共享声卡、上下行双音 |
| [voice_hermes.py](voice_hermes.py) · [lx_native_trial.py](lx_native_trial.py) | 工具白名单、会话和普通多轮语音 |
| [lx_live.py](lx_live.py) · [lx_live_auth.py](lx_live_auth.py) · [lx_live_route.py](lx_live_route.py) | 实时媒体、订阅会话和可选的独立媒体转发 |
| [lx_skills.py](lx_skills.py) · [lx_tasks.py](lx_tasks.py) | 设备、日历及异步任务路由 |
| [deploy/](deploy/) | 12 个 systemd 模板、配置检查、ARM 编译和模型校验 |
| [lx06-announce/](lx06-announce/) | 给个人助手安装的主动播报技能 |

## 数据边界

普通唤醒匹配在音箱上完成。小米原生识别和播报使用小米服务。Agent 问答会把文本及启用的上下文发给模型提供方。Live 会将通话期间附近的声音实时传给 OpenAI，委托结果也可能被读出。公共 ntfy 主题名可能被持有者用于读取消息。请先阅读[安全与隐私](SECURITY.md)，并确认同住者知情。第三方服务有各自的权限、计费与留存规则。

[MIT 许可证](LICENSE)适用于本仓库的原创代码和文档。模型、固件、外部依赖和服务由各自的许可及条款约束。
