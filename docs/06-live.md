# 06 · 从普通对话进入 GPT Live

[连续对话](04-voice.md) · [运维](07-operations.md)

## 1. 确认是否需要 Live

普通模式把唤醒后的一轮声音送到家中服务器识别，再用小米合成。Live 会在通话期间把麦克风捕获的声音实时发给 OpenAI，包含播放回答时的周围声音。它支持边听边说和插话。确认周围的人知情，并检查自己账户的订阅及用量限制。

参考环境已经在个人 Hermes 中开通并使用 GPT Live。`lx_live_auth.py` 依赖 Hermes 的 `speech.voice.live`、`create_webrtc_session` 和 `frameless_bidi` 协议。该适配器具有版本依赖，普通 API Key 或一个聊天窗口不能代替这里的授权。本项目不会自动切换到其他计费渠道。

在个人桌面端或 Hermes 客户端先确认可通话，检查现有配置中以下字段。不要用片段覆盖整个配置。

```yaml
voice:
  voice_chat_mode: gpt-live
  gpt_live:
    auth: subscription
```

## 2. 安装媒体依赖

```bash
cd "$PROJECT"
sudo apt-get install libspeexdsp1 python3-venv
/usr/bin/python3 -m venv out/liveenv
out/liveenv/bin/python -m pip install --target out/live-site -r requirements-live.txt
sudo install -d -m 755 /opt/lx06-live/site
sudo cp -R out/live-site/. /opt/lx06-live/site/
sudo chmod -R a+rX /opt/lx06-live/site
/usr/bin/python3 -I -c 'import sys,ctypes; sys.path.insert(0,"/opt/lx06-live/site"); import av,numpy,aiortc,aioice; ctypes.CDLL("libspeexdsp.so.1"); print("media OK")'
```

媒体模块使用系统 Python，订阅服务使用个人 Hermes 虚拟环境。只把依赖放进专门的安装目录，避免与个人 Hermes 的依赖混装。确认 `LX06_LIVE_PY`、`LX06_HOME`、`LX06_OWNER` 已按第 03 章设置。个人源码目录若不是 `$HOME/.hermes/hermes-agent`，同步检查 `lx_live_auth.py` 与服务模板。

## 3. 启动订阅服务

```bash
python3 deploy/render.py live
sudo install -m 644 out/lx06-live.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lx06-live
sudo journalctl -u lx06-live -n 8 --no-pager
```

看到 `live-broker-ready` 后开始短测。只有本机 `lx06trial` 可以通过套接字申请一次会话。认证材料保留在服务器的个人 Hermes 账户中。音箱端不会收到订阅令牌。

## 4. 试通话、插话和退出

1. 喊自定义唤醒词，听到上行双音，说“进入实时对话”。
2. 等待“连接中”及第二次上行双音。开始问“详细讲讲彩虹是怎样形成的”。
3. 在它说到一半时插话“等等，只说一句”。不必等待新的提示音。
4. 说“结束实时对话”“退出实时对话”或“退下”。听到下行双音后，再次喊名字应回到默认模式。急停使用音箱麦克风静音键。
5. 无对话活动且没有未完成的委托时，约 15 秒静默退出。单次通话上限 180 秒。这个上限不影响普通模式。

Live 可以自行回答，也可以把当前转写交给受限助手。程序只接受与用户输入对应的委托。每个委托的设备操作、任务入队只调用一次。已有结果在播报安静约 0.7 秒后交回。若 3.5 秒仍没有音频或输出转写，可补送同一段文字一次。用户继续说话、会话结束或已检测到回复都会取消待补送。补送可能导致迟来的语音重复，涉及动作时先核查设备结果。

## 5. 音量与断音怎么查

`kws/live-audio.sh` 同时运行收音与播放。服务将麦克风与设备播放参考对齐，通过 SpeexDSP 减少回声，播放方向以 20 毫秒为一帧。`Playout` 默认预缓冲 13 帧即约 260 毫秒，最多 40 帧。收到插话转写时会清掉旧的等待音频。`SpeechGain` 增强偏轻语音并平滑限制峰值，只在 Live 生效。先查网络和声卡，再决定是否改增益。

看一次完整通话结束时的统计，避免只测网页速度。

```bash
sudo journalctl -u lx06-live -u lx06-voice-trial -u lx06-live-route -n 45 --no-pager
```

| 字段 | 含义 | 怎样判断 |
|---|---|---|
| `rx received / lost` | 服务器收到的下行媒体包和缺失数 | 用 lost 除以 received 与 lost 之和。丢包时单纯提高音量无效 |
| `tx-report` | 对端报告的上行接收情况 | 与下行分开比较，关注 rtt-ms 和 jitter-ms |
| `refills` | 开始播放后缓冲耗尽的次数 | 网络无明显丢包时还要检查抖动、CPU 调度与 SSH 传输 |
| `trim-ms` | 超过队列上限而裁掉的音频时长 | 持续增加说明积压，需要检查播放节奏 |
| `overlap` | 播放附近收到输入转写的次数 | 不代表每次打断都成功，也可能是回声 |
| `spoken-exit / silence / armed` | 口令退出、静默退出、恢复等待 | 结束后检查临时麦克风、播放与转发均释放 |

**一次调优记录**。原线路短测下行丢失 103 个包，收到 344 个，约 23%。先比较 16 条可用线路的 UDP 延迟，再用三条实际 Live 通路复测。普通探测延迟最低的线路在真实媒体测试中仍丢了 5 个包。换到实测最稳的一条并启用缓冲后，两次约 96 秒和 76 秒的音箱通话分别收到了 4,894 和 3,859 个下行包，报告丢包、缓冲耗尽和积压裁切均为零。短期观测无法保证未来网络状态或主观听感。

## 6. 选装独立媒体转发

默认直接使用服务器现有网络。只有已合法配置并管理本机 Mihomo 的用户才需要本节。该功能依赖特定部署布局，不提供节点或订阅。参考 [Mihomo 的 UDP 转发配置](https://wiki.metacubex.one/en/config/tunnels/)。

1. 检查本机已有 `/opt/mihomo/mihomo`、`/var/lib/mihomo/config.yaml`、系统的 `python3-yaml` 和专用低权限用户。示例用户为 `mhsvc`。此进程需要读取代理配置，信任边界包括本机该用户。不要给予音箱或模型读取配置的权限。
2. 分别观察几条自己有权使用且支持 UDP 的 AnyTLS 出口。优先比较真实下行、上行丢包，再比较抖动和延迟。保持问题长度和观察时长接近。代理本身的证书策略来自现有节点配置，请选用验证服务端证书的安全配置。
3. 执行 `python3 deploy/render.py live-route`，只编辑 `out/lx06-live-route.service`。把 `LX06_ROUTE=example01` 换成所选节点名转小写并去掉英文字母、数字以外的字符后的值。确保该名称唯一。按本机实际用户核对 `User`。示例名称不可直接用。
4. 安装后对比相同问题。没有可用线路或连接异常时，挂断后停用本服务，下一次连接恢复普通路由。没有自动全网测速或修改全局策略。

```bash
sudo install -m 644 out/lx06-live-route.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lx06-live-route
```

该服务仅接受本机语音进程的请求，临时监听回环地址，目的限定为媒体协商中选出的公网 IPv4 和 UDP 3478。只改变媒体候选地址，保留 WebRTC 对端指纹。通话结束关闭转发。`dedicated-route` 表示本次选择了独立路径，`normal-route` 表示原有网络。独立路径已选定而连接失败时，本次不会自动再开第二次订阅会话。
