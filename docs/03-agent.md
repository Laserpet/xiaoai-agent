# 03 · 把文字交给受限的 Agent

[语音桥](02-bridge.md) · [下一步，本地唤醒和语音](04-voice.md)

## 1. 先验证运行环境

只用“请问大模型”的读者可跳过本章。进阶服务使用 [Hermes Agent](https://github.com/NousResearch/hermes-agent) 的 Python 接口。先按上游说明在服务器普通账号安装 Hermes，确认该账号下的命令行可正常问答。这里采用已有安装，避免重新初始化个人配置。

原型在 Hermes 更新过程中使用了两套 Python 环境，后来语音模块移到了 `speech.voice`。公开版接受显式的运行路径。参考语音源码提交为 `4f19896848cf7d09d934ec99c12f1c2e6c7de6ec`，对应的是本次实机检出的源码。上游分支与安装方式可能不同。运行前务必对照实际安装检查接口，不要仅凭目录名判断兼容性。

先在服务器填写 `LX06_LIVE_PY`，它是安装 Hermes 时创建的虚拟环境内 Python 的**绝对路径**。下面的第一行仅是常见布局示例。不要把虚拟环境的 Python 链接先展开到基础解释器，否则会丢失依赖路径。命令在同一个 Bash 会话中执行。

```bash
cd "$PROJECT"
export LX06_HOME="$HOME" LX06_OWNER="$(id -un)" LX06_UID="$(id -u)"
export HERMES_SRC="$HOME/.hermes/hermes-agent"
export LX06_LIVE_PY="$HERMES_SRC/venv/bin/python"
test -x "$LX06_LIVE_PY"
export LX06_PYTHON="$("$LX06_LIVE_PY" -c 'import sys; print(sys.base_prefix)')"
export LX06_SITE="$("$LX06_LIVE_PY" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
test -x "$LX06_PYTHON/bin/python3" && test -d "$LX06_SITE"
git -C "$HERMES_SRC" rev-parse HEAD
```

建议使用专门的 Python 发行目录和虚拟环境。若 `LX06_PYTHON` 指向整个 `/usr` 或站点包只有指向私有家目录的链接，请先准备独立运行环境。公开模板只接受简单的绝对路径。没有空格，不使用 shell 表达式。

## 2. 给音箱服务准备只读代码

不要复制 `~/.hermes` 整个目录。这里从当前检出的 Git 提交导出受版本控制的 Python 源码及许可文件。每个版本单独放一份，先确认该版本来自可信上游。下面的命令不改动个人工作区。使用 `set -o pipefail` 使归档出错可见。

```bash
set -o pipefail
export LX06_AGENT="/opt/lx06-code/$(git -C "$HERMES_SRC" rev-parse --short HEAD)"
mkdir -p out
git -C "$HERMES_SRC" archive HEAD -- '*.py' 'LICENSE*' ':!tests' ':!**/tests/**' ':!examples' ':!scripts' ':!skills' > out/hermes-src.tar
sudo install -d -m 755 "$LX06_AGENT" /opt/lx06-runtime/{agent,site,python}
sudo tar --no-same-owner -xf out/hermes-src.tar -C "$LX06_AGENT"
sudo chmod -R a+rX "$LX06_AGENT"
"$LX06_PYTHON/bin/python3" -I -B - "$LX06_AGENT" "$LX06_SITE" <<'PY'
import sys
sys.path[:0] = sys.argv[1:]
from run_agent import AIAgent
from tools.registry import registry
from cryptography.fernet import Fernet
from hermes_cli import voice
print("Agent imports OK")
PY
```

确认没有导出个人文件和敏感配置。服务会把上述三个路径只读挂载到 `/opt/lx06-runtime/` 下。若动态用户无权遍历代码或依赖，请创建专用可读副本，保留个人目录权限。若依赖旧版本模块，选择与你的依赖匹配的源码。导入成功仍需用第 4 步验证实际工具调用。

## 3. 创建会话密钥

```bash
sudo bash deploy/credential.sh history.key
python3 deploy/render.py hermes
sudo install -m 644 out/lx06-hermes.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lx06-hermes
sudo journalctl -u lx06-hermes -n 25 --no-pager
```

`history.key` 用于加密最近的普通问答。服务使用动态用户 `lx06hermes` 和本机 Unix 套接字，接收匹配身份的桥接和连续对话请求。每次启动会用一个简短问题预热 Go，可能扣除额度。看到 `Hermes ready` 后继续。若日志报告模型预热失败，请检查模型权限和网络。

## 4. 验证三个层次

1. 说“小爱同学，请问赫尔墨斯，现在几点了”。时间由服务器按北京时间计算。
2. 说“小爱同学，请问赫尔墨斯，为什么月亮有阴晴圆缺”。这一步会请求语言模型。基础入口和 Agent 入口使用不同的提示及长度控制。
3. 说“小爱同学，请问赫尔墨斯，明天天气怎么样”。检查 `speaker_weather` 的结果。天气数据来自 [Open-Meteo](https://open-meteo.com/en/docs)。要用别的城市可以直接说出城市。修改默认值时同步更新 `voice_hermes.py` 中的城市、经纬度、工具说明和测试。

默认使用 `deepseek-v4.1-flash-fast`。更换 Go 模型时同时检查 `bridge.py` 的 `PROVIDERS`、`voice_hermes.py` 的 `GO_MODEL`、模型请求参数和响应字段。简单题、解释题、深入分析的思考强度分别可用 `low`、`high` 和 `max`。长回答上限 220 字。其他模型不一定支持相同字段。

## 5. 选择是否开启联网搜索

没有凭据时不会调用 Brave。要启用时给自己的 [Brave Search API](https://brave.com/search/api/) 设置用量上限，确认费用。以下操作加入独立的服务覆盖文件，保留原来的 unit 模板。

```bash
sudo bash deploy/credential.sh brave.key
sudo install -d -m 755 /etc/systemd/system/lx06-hermes.service.d
echo '[Service]
LoadCredentialEncrypted=brave.key:/etc/lx06-bridge/brave.key.cred' | sudo tee /etc/systemd/system/lx06-hermes.service.d/search.conf >/dev/null
sudo systemctl daemon-reload
sudo systemctl restart lx06-hermes
```

说“联网搜索北京大学官网”。看日志里的 `search provider=brave hits=`。仅发送从当前问题提取的关键词，不把家庭状态或历史记录拼成搜索词。额度用尽、限流和没有结果需要分开排查。临时网络故障会重试一次。

## 6. 保留会话边界

音箱默认不读取个人 Hermes。普通问答共用最近 7 天、最多 30 轮的会话，密文文件位于 `/var/lib/lx06-hermes/turns.fernet`。音箱专用偏好是该目录下单独的 `memory.json`，没有应用层加密。“新对话”清除近期上下文，“清空音箱记忆”同时清理音箱偏好。个人资料及历史检索是[单独的可选项](05-skills.md)。
