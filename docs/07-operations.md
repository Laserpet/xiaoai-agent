# 07 · 验收、排障和恢复

[返回首页](../README.md)

## 一次只验证一层

| 步骤 | 操作 | 预期 | 未通过先查 |
|---|---|---|---|
| 1 | `python3 "$APP/bridge.py" test --check` | 不出声，提示密钥登录和语音服务正常 | `LX06_HOST`、主机指纹、专用私钥、`mibrain` |
| 2 | 小爱同学，现在几点了 | 原生应声和报时正常 | 原厂音量、`pns`、`hw:0,2` 播放 |
| 3 | 小爱同学，请问大模型，测试连接 | 只播一次 | 有无第二个桥接，语音事件是否变化 |
| 4 | 小爱同学，请问赫尔墨斯，现在几点了 | 按北京时间回答 | `lx06-hermes`、Unix 套接字身份 |
| 5 | 直接喊自定义词 | 一组上行双音 | `LX06_LISTENING`、近场和远场模板、物理静音 |
| 6 | 问长问题，听完继续追问 | 等回答播完再开始听 | `playback-complete`、下一轮 `stream-open` |
| 7 | 说“没事了，你可以退下了”，另测无人说话 | 两次都以下行双音结束 | `stop-phrase`、`agent-exit`、`silent-exit` |
| 8 | 询问灯光状态，再问电闸 | 只读允许的灯光，拒绝电闸 | 清单、设备绑定、HA 服务 |
| 9 | 检查服务器状态 | 已启用任务时语音确认，手机收结果 | `task delivery` 和主题订阅 |
| 10 | 进入实时对话后插话并挂断 | 停下旧回答，恢复默认唤醒 | [实时日志指标](06-live.md) |

```bash
systemctl list-units --all 'lx06-*'
sudo journalctl -u lx06-bridge -u lx06-wake -u lx06-hermes -u lx06-voice-trial -n 50 --no-pager
sudo journalctl -u lx06-tasks -u lx06-status -u lx06-home -u lx06-outlook -n 30 --no-pager
```

## 常见故障

- **小爱没应声**。如果自定义唤醒启动后才出现，先停 `lx06-wake`，检查 `/tmp/lx06-kws/routing.conf` 中采集共享是否影响 `notify → dmixer` 播放。原型要求播放设备为 `hw:0,2`。不要通过调高音量掩盖播放路由错误。
- **叫两三遍才响应**。看是 `LX06_ARRAY` 还是 `LX06_MONO`。近场好、远场差先补录 `far`。与前一句连在一起时留短停顿。录入时避开风扇、电视和其他人的声音。
- **提示“找不到”**。先试时间这类本地问题，再核对搜索授权、模型名、Go 余额和家庭设备允许清单。模型的回答长度与工具是否执行是两个问题。
- **服务启动后退出**。先查 `systemctl status` 和 `journalctl`。凭据名需与加密时的 `--name` 相同。检查基础 Python 路径、模块导入、模型文件和动态用户是否有读取权限。重试上限触发时，修复后使用 `systemctl reset-failed 服务名`。
- **Live 断音**。比较同一时段的 `rx`、`tx-report`、`refills` 和 `trim-ms`。若下行没有丢包，仍可能存在源端静音、回声、局域网问题或突发调度延迟。
- **个人 Hermes 升级**。重新确认代码版本、虚拟环境、个人目录和 voice 模块，重新渲染相关服务。只更新已安装项。升级前保留旧环境和配置，服务定义变更后需 `systemctl daemon-reload`。

## 回退顺序

先用“退下”“结束实时对话”结束通话。紧急时按麦克风静音键。只对已经安装的服务执行停用命令。

```bash
sudo systemctl disable --now lx06-live-route lx06-live
sudo systemctl disable --now lx06-voice-trial
sudo systemctl disable --now lx06-wake
sudo systemctl disable --now lx06-announce lx06-tasks lx06-status lx06-home lx06-outlook
sudo systemctl disable --now lx06-hermes lx06-profile lx06-bridge
```

单独停用 `lx06-live-route` 可恢复默认网络。关闭连续对话而保留唤醒时，直接喊名字会尝试小米转写的单轮路径。关闭唤醒会尝试恢复原生语音进程。若临时声卡配置未恢复，先确保自定义服务已停止，确认无固件升级，再重新上电。停用服务器服务不会移除音箱上的 SSH，也不会删除记忆和密钥。

重新录入前备份旧模板。新模板保存在音箱 `/data/lx06-wake/`，`voice.bin.previous`、`far.bin.previous` 可能是上一次的模板。恢复前先停唤醒和连续对话，在已核实的音箱上核对两个模板来自同一发音和兼容的特征格式。没有配套远场时先只恢复近场。需要彻底清理个人特征时，还要处理旧模板与临时 `*.candidate`。请勿把这些文件发到 Issue。

升级应用前保留 `/opt/lx06-bridge`、已安装的 unit、私有配置及加密状态的受保护副本。用新包逐项校验，停止需要更新的服务后替换，按 1 到 10 的顺序复测。失败则换回原应用和 unit。固件恢复属于另一项硬件操作，见[设备记录](01-device.md)。
