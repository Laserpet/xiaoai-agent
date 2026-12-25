# 04 · 录入自己的唤醒词，启用连续对话

[Agent 服务](03-agent.md) · [选装技能](05-skills.md) · [实时语音](06-live.md)

**只换唤醒词时直接做第 2、3、5 步。** 录入产生的声音特征保存在音箱的 `/data/lx06-wake/` 下，程序启动时读取。新词不用编译进二进制，不需要上传声音，也无需重新刷机。

| 要改的内容 | 改哪里 | 是否重编译 |
|---|---|---|
| 直接喊名字时的发音 | 先录 `voice.bin`，再录 `far.bin` | 否 |
| “小爱同学，请问某某”的文字别名 | `bridge.py` 的 `WATCH` 和 `route()`，以及 `test_bridge.py` | 否，重启语音桥 |
| 提示音 | `kws/make_chime.py` 中的频率、包络或时长 | 重新生成 WAV 并更新音箱服务 |
| 麦克风合并、阈值、变速匹配、特征结构 | `kws/lxwake.c`、`kws/arraywake.c` | 是，改特征结构后还要重录 |
| 退出口令 | `lx_native_trial.py` 的本地停止规则和 `EXIT_KEYWORDS`，Live 另见 `lx_live.py` | Python 改完重启语音服务 |

## 1. 确认声音通路

完成第 02、03 章，保证小爱能正常回答、音箱没有更新、没有通话、麦克风未被静音。首次录入前告知同住者。准备安静环境，关闭电视和正在播放的节目。将 `LX06_HOST` 设为与服务模板和 `known_hosts` 一致的私网地址。

本机为六路麦克风加两路扬声器参考。共享采集使用 `hw:0,3`，48 kHz、8 路，原生提示音保留 `notify → dmixer → hw:0,2`。脚本给 `pns` 生成临时 ALSA 配置并重启语音进程，期间小爱会短暂不可用。若硬件与版本不一致，先不要运行。

## 2. 录入近场

建议选择三到五个音节、与“小爱同学”和普通口头语区分明显的词，例如“赫尔墨斯”。每次只说同一句，不加问题。切换成新词后，原生“小爱同学”仍然独立工作。

首次部署还没有下列两个服务时可直接运行录入命令。重新录入时先退出正在进行的对话，停止已安装的自定义服务，保留原厂语音进程。只装了其中一项时仅停止那一项。

```bash
cd "$PROJECT"
```

```bash
sudo systemctl stop lx06-wake lx06-voice-trial
```

首次录入和换词都使用以下命令。它通过临时 systemd 服务取得音箱专用密钥，运行服务器上的 `wake.py enroll`，并校验下发到音箱的二进制。

```bash
sudo bash deploy/enroll.sh "$LX06_HOST" enroll
```

1. 等终端出现 `ready`，先安静约 1 秒，让程序估计底噪。
2. 距离音箱约 1 米，以平常的音量和语速说 **5 遍**唤醒词，每遍停约 2 秒。录入期间无需等待双音。
3. `candidate` 代表候选发音，`consistent` 代表通过一致性检查的数量。至少需要 3 条相互接近的样本。等待 `Saved voice features`。候选不足时程序最长约 2 分钟后结束。
4. 失败时查看是否有长段背景声、最后一个字过轻或每遍语速差异太大。重新跑命令，录入阶段无需喊“小爱同学”。不要拿空文件代替模板。

近场程序在音箱本地对单声道特征打分。越接近，距离分数越低。有效模板先写入临时目录中的 `voice.candidate`，成功后安装为 `/data/lx06-wake/voice.bin`。更新近场时旧模板保留一代 `.previous`，旧远场模板也会移出活动位置，防止新旧两个名字同时生效。

## 3. 补录远场

近场已通过时再运行。站到日常容易漏唤醒的位置，例如距离约 3 米，稍微侧对音箱。保持平时说话的音量。

```bash
sudo bash deploy/enroll.sh "$LX06_HOST" far
```

等 `ready` 后用相同发音说 5 到 6 遍，间隔约 2 秒。出现 `example=` 表示候选被接纳。程序优先收集 5 个一致样本，也可能在窗口结束时接受至少 3 个一致样本。出现 `Saved far features` 后停止。录入太近或背景电视声太大会影响实际效果。单独执行 `far` 只更新远场模板。若不录远场，启动时使用单通道近场程序。

`arraywake` 对 6 路麦克风估计延迟并合并，取短时倒谱特征，用动态时间规整比较发音。强匹配可在约 100 毫秒停顿后触发，普通路径等待约 190 毫秒。与相邻噪声粘在一起时还会比较头尾窗口。数据库中只有有限组模板，持续重复喊名字不会自动训练。

## 4. 安装服务器端识别模型

以下两份模型都只放在服务器上。SenseVoice Small 做普通对话转写，退出关键词模型辅助识别“结束体验”等短句。**它们不参与音箱上名字的录入。** 参考 [sherpa-onnx SenseVoice](https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html) 与 [Open-XiaoAI 的 KWS 下载清单](https://github.com/idootop/open-xiaoai/blob/bc3396c64e2a435f354eb5cb12a203981f1fe422/examples/kws/init.sh)。下载前确认上游许可适合你的用途。

```bash
cd "$PROJECT"
mkdir -p out
curl -fL --proto '=https' --proto-redir '=https' \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2 \
  -o out/sense.tar.bz2
curl -fL --proto '=https' --proto-redir '=https' \
  https://gitee.com/idootop/artifacts/releases/download/open-xiaoai-kws/kws.tar.gz \
  -o out/kws.tar.gz
python3 deploy/stage_models.py out/sense.tar.bz2 out/kws.tar.gz
(cd out/models && sha256sum -c ../../deploy/models.sha256)
```

应得到 6 个 `OK`。程序只提取指定名称的普通文件，摘要不符或已有输出目录都会停止。下载到网页而非归档时不要强行解压。使用与 Agent 运行环境相同 Python ABI 的解释器安装语音依赖。参考依赖版本针对 Python 3.14，其他 Python 版本需自行适配和复测。

```bash
V=/opt/lx06-voice-trial
"$LX06_LIVE_PY" -m pip install --target out/voice-site -r requirements-voice.txt
sudo install -d -m 755 "$V"/{sensevoice,exit-kws,site}
sudo install -m 644 out/models/sensevoice/* "$V/sensevoice/"
sudo install -m 644 out/models/exit-kws/* "$V/exit-kws/"
sudo cp -R out/voice-site/. "$V/site/"
sudo chmod -R a+rX "$V/site"
(cd "$V" && sha256sum -c "$PROJECT/deploy/models.sha256")
```

若 Hermes 的虚拟环境使用 uv 且没有 pip，可将安装命令换成 `uv pip install --python "$LX06_LIVE_PY" --target out/voice-site -r requirements-voice.txt`。正常播报使用小米音色，无需 Piper。源码内部的 `--self-test` 另需 Piper 和中文音色文件，通常只需运行首页的离线单元测试。

## 5. 启动与验收

首次启动执行以下命令。已安装且只是换词时直接启动最后两个服务即可。先启动连续对话，等出现 `armed` 再启动唤醒。

```bash
cd "$PROJECT"
python3 deploy/render.py voice-trial wake
sudo install -m 644 out/lx06-{voice-trial,wake}.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lx06-voice-trial
sudo journalctl -u lx06-voice-trial -n 12 --no-pager
```

```bash
sudo systemctl enable --now lx06-wake
sudo journalctl -u lx06-wake -u lx06-voice-trial -f
```

看到 `LX06_ARRAY` 或 `LX06_MONO` 和 `LX06_LISTENING` 后开始测试。近场、远场、侧面各喊 3 次。每次听到上行双音后问“现在几点了”，等回答结束再响双音，说“退下”。下行双音后等几秒再测下一次。记录一次命中次数，也观察电视或日常说话时有没有误触发。

普通模式每轮最多收音 11 秒，停顿约 0.56 秒判定一句结束。先等待播报完成，下一次双音之后才开始约 5.5 秒的静默计时。没有固定轮数。模型或小米合成超时也可能提前结束。正常退出、明确告别、无人继续时播放下行双音。

## 6. 重新编译和替换

只需改唤醒词时不必执行本节。修改 `kws/lxwake.c` 会同时影响包含它的 `arraywake.c`。如果调整特征结构、采样率或模板版本，请同步更新读写校验并重新录入。不要单纯放宽距离阈值来解决漏唤醒，先确认声道、底噪和样本是否一致。

在**源码仓库根目录**构建。预编译包是部署用的，重建需下载对应版本的源码。Linux 和 Windows Python 均可执行这三个 Python 命令。

```bash
python -m pip install ziglang==0.14.1 -r requirements-test.txt
python deploy/build_audio.py
python -m unittest discover -v
python deploy/package.py
```

构建脚本使用 `arm-linux-gnueabihf.2.25`、`cortex_a53`，检查 ELF 架构，并生成 `hermes.wav`、`hermes-end.wav`。`dist/` 包含新的部署包和 SHA-256 清单。把包传到服务器、按第 02 章逐层校验。如果只换音箱端程序，可在已解包目录运行以下命令。

```bash
sudo systemctl stop lx06-wake
sudo install -m 755 app/{lxwake,arraywake,lxguard} /opt/lx06-bridge/
sudo install -m 644 app/{hermes.wav,hermes-end.wav,run-wake.sh,wake-one.sh} /opt/lx06-bridge/
sudo systemctl start lx06-wake
```

重新启动时服务器会重新发送并校验易失目录 `/tmp/lx06-kws/` 中的程序。更换特征格式时，在启动前先按第 2、3 步重录。停用或恢复见[运维指南](07-operations.md)。
