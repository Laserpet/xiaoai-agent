# 02 · 先跑通一句语音问答

[上一步，设备](01-device.md) · [下一步，Agent](03-agent.md)

以下是 Ubuntu x86_64 上的首次部署。服务器需有 Bash、OpenSSH、Python、systemd、systemd-creds 和 sudo。参考主机的系统 Python 为 3.14。使用普通用户操作，只有写入系统目录、加密凭据及管理服务时才使用 sudo。

## 1. 准备目录，选一种方式

**A. 预编译包**。把 [部署包](https://github.com/Laserpet/xiaoai-agent/raw/main/dist/xiaoai-agent-0.1.0-lx06-armhf.tar.gz) 和 [校验文件](https://github.com/Laserpet/xiaoai-agent/raw/main/dist/SHA256SUMS) 下载到同一空目录。也可以从源码仓库的 `dist/` 开始。校验文件与包同源，只用于检查完整性，保留可信的版本记录。

```bash
sha256sum -c SHA256SUMS
tar -xzf xiaoai-agent-0.1.0-lx06-armhf.tar.gz
cd xiaoai-agent-0.1.0
sha256sum -c SHA256SUMS
export APP="$PWD/app"
```

**B. 从源码构建**。在源码根目录操作。Python 部分直接运行，只有三份音箱程序需交叉编译。没有 Zig 环境又要改 Python 时，可先用 A，再按第 04 章更新指定文件。

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-test.txt ziglang==0.14.1
python -m unittest discover -v
python deploy/build_audio.py
python deploy/package.py
mkdir -p out/unpacked
tar -xzf dist/xiaoai-agent-0.1.0-lx06-armhf.tar.gz -C out/unpacked
export APP="$PWD/out/unpacked/xiaoai-agent-0.1.0/app"
```

两种方式都从当前目录执行后面的命令。保存工作目录。换终端时恢复 `PROJECT`、`APP` 和第 01 章中的三个环境变量。应用文件都要在服务器上。ARM 文件会由 `wake.py` 按需传到音箱，不要在 x86 主机上直接执行。

```bash
export PROJECT="$PWD"
cd "$PROJECT"
test -s "$APP/bridge.py" && test -s "$APP/lxguard"
python3 "$APP/bridge.py" test --check
```

成功会打印“音箱密钥登录与语音服务正常”。这一项不出声，不发模型请求。确认本机使用的确实是第 01 章已核对的密钥。不要让两套桥接程序同时监听同一台音箱。

## 2. 前台测试

```bash
python3 "$APP/bridge.py" test
```

说“小爱同学，请问大模型，测试连接”。应听到本地测试模式提示。该模式仍通过小米识别及播报。按 Ctrl+C 退出前台程序。随后用 `python3 "$APP/bridge.py" go --check` 测试 OpenCode Go。此检查会发出一次很短的模型请求。没有配置时交互输入密钥，不要把密钥写到命令行。

基础入口的其他选项是 `deepseek` 和 `openai`，分别读取 `DEEPSEEK_API_KEY` 和 `OPENAI_API_KEY`。`go` 读取 `OPENCODE_GO_API_KEY`，也可以读取本机 OpenCode 的既有授权。服务商和模型名在 `bridge.py` 的 `PROVIDERS` 中，使用前检查自己的账号是否可用。以下 systemd 方案使用 Go。切换基础入口不会自动切换 Agent 的模型。

## 3. 安装程序与首次凭据

先检查 `APP` 是否指向刚校验的发布目录。以下步骤为首次安装，已有目录先按[运维说明](07-operations.md)备份。服务启动时不会出现密码输入框，因此需要一份可非交互使用、只对这台音箱有效的密钥。不要拿日常开发私钥代替。`known_hosts` 仅含目标设备一行公钥，允许动态服务用户读。私钥和服务商密钥只放加密凭据。

```bash
cd "$PROJECT"
sudo install -d -m 755 /opt/lx06-bridge /etc/lx06-bridge
sudo install -m 644 "$APP"/*.py "$APP"/*.sh "$APP"/*.wav /opt/lx06-bridge/
sudo install -m 755 "$APP"/{arraywake,lxwake,lxguard,outlook-setup} /opt/lx06-bridge/
sudo install -m 644 "$LX06_KNOWN_HOSTS" /etc/lx06-bridge/known_hosts
sudo bash deploy/credential.sh speaker.key "$LX06_SSH_KEY"
sudo bash deploy/credential.sh go.key
```

`credential.sh` 只创建缺少的凭据，已有同名文件时拒绝覆盖。`go.key` 由你在服务器终端隐藏输入。密钥绑定本机，换机前另行准备恢复材料。每个服务只加载需要的凭据。

## 4. 生成服务定义并启动

```bash
python3 deploy/render.py bridge
cat out/lx06-bridge.service
sudo install -m 644 out/lx06-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lx06-bridge
sudo journalctl -u lx06-bridge -n 20 --no-pager
```

说“小爱同学，请问大模型，彩虹是怎么形成的”。日志依次出现 `model=go ok`、`tts=go ok` 表示模型返回、音箱接受了播报。固定的“测试连接”不会验证模型。到这一步，可以停在基础问答模式。

## 5. 理解处理流程

`bridge.py` 通过 SSH 从最新语音事件开始监听，只选择匹配触发词的最终转写，并按对话标识去重。文本以 JSON 传入播报接口。`kws/lxguard.c` 用于直接唤醒的单轮回退路径，在指定语音管道就绪时抑制原生抢答。保持物理静音键有效。若固件升级后事件格式改变，先停服务排查，避免让两套程序争用麦克风。
