# 05 · 按需开启技能

[连续对话](04-voice.md) · [实时语音](06-live.md)

先完成第 03 章。以下服务独立安装，只有用到的部分才需要凭据。普通模式与实时语音的委托请求都进入同一个受限助手。音箱不能确定发话人的身份。

## 1. Home Assistant

使用可通过 HTTPS 访问的实例和专门的低权限令牌。程序的权限检查只约束本程序，不能缩小令牌自身的权限。不要把管理员令牌写进代码或 Git。先只接一个温度传感器。

1. 在 HA 设备页面核对实体 ID、所属设备、设备型号、设备类别和区域。在开发者工具的模板编辑器里，仅对自己选中的目标查证下列值。把示例实体改为自己的温度传感器。
2. 将 `deploy/entities.example.json` 复制到仓库外的受保护位置，删掉不用的条目。`device` 是设备注册表中 32 位小写十六进制 ID，`model` 必须完全一致。`kind` 对应设备类别，灯光固定为 `light`。`room` 和最外层名称用于口语匹配，`dim` 表示是否支持亮度。
3. 语音服务只查询清单内固定目标。例子中的设备和型号都是虚构的。灯光须同时在服务器上 `/opt/lx06-bridge/lx_home.py` 的 `APPLIANCES` 和 `ALIASES` 登记允许的型号、名称和别名。新增灯光前先核对实体确实代表独立照明设备。不要加入电闸、继电器、开关、电源、插排或门锁。门窗类只读。

```jinja2
{% set e = 'sensor.demo_temperature' %}
{{ [e, device_id(e), device_attr(e,'model'), state_attr(e,'device_class'), area_name(e)] | to_json }}
```

```bash
cd "$PROJECT"
export LX06_HA_URL=https://ha.example.org
sudo install -d -m 700 /etc/lx06-home
sudo install -m 600 /path/outside/repo/entities.json /etc/lx06-home/entities.json
sudo bash deploy/credential.sh ha.key
python3 deploy/render.py home
sudo install -m 644 out/lx06-home.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lx06-home
```

把示例站点换成自己的 HTTPS 源地址，可含端口，不含 `/api` 和末尾斜杠。先说“客厅温度是多少”，再用“打开电闸”验证被拒绝。只有你亲自在场且允许改变灯光时再测试“打开客厅灯”。灯光写入前检查设备绑定和状态，写入后回读。不能确认时先手动核对，避免重复操作。改清单后要重启 `lx06-home`。

## 2. 服务器状态

`lx_status.py` 只读取固定服务、个人网关和指定容器的状态。示例容器名称以 `demo_` 开头。在服务器副本中配套修改 `CONTAINERS`、`GROUPS` 和 `ALIASES`。没有健康检查的进程只能报告运行状态，无法据此保证网站或业务可访问。

```bash
cd "$PROJECT"
python3 deploy/render.py status
sudo install -m 644 out/lx06-status.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lx06-status
```

说“直接回答，服务器上的服务正常吗”。该服务使用第 03 章指定的本机用户读取同一用户的 systemd 总线。Docker 部分依赖该账号已有的 Docker 访问权限，权限不足时可保留为不可用。不要为了语音助手开放新的管理权限。没有终端、日志读取、重启或更新服务的语音入口。

## 3. 异步任务和 ntfy

服务只向 `ntfy.sh` 发送结果，不监听主题中的指令。第三方主题名并不等同于访问控制。知道主题名的人可能读取消息或伪造通知。使用自己的随机主题，避免发送个人日程详情、密钥或其他隐私。先在手机上订阅同一主题，主题名需为 20 至 64 位字母、数字、下划线或短横线。

```bash
sudo install -d -m 700 /etc/ntfy
sudo test ! -e /etc/ntfy/topic && sudo install -m 600 /dev/null /etc/ntfy/topic
```

如果该文件原本已存在，先确认是否有其他系统共用，不要覆盖。仅首次创建的空文件执行以下输入步骤。

```bash
read -rsp 'ntfy topic ' topic
echo
printf '%s' "$topic" | sudo tee /etc/ntfy/topic >/dev/null
unset topic
sudo bash deploy/credential.sh tasks.key
python3 deploy/render.py tasks
sudo install -m 644 out/lx06-tasks.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lx06-tasks
```

说“检查服务器状态”。音箱只确认下发，结果发到手机。再试“后台任务进度”。日程查询、服务状态和受限的整理拟稿可以走后台，时间、天气和搜索优先即时回答。日历读写要另配第 5 节。队列保存加密的待处理文本，重复请求会去重。通知失败可能重试，不能把确认入队理解成任务已经完成。没有开放任意定时任务。

## 4. 个人记忆，可选且默认关闭

先确认附近的人可以接触这些信息。启用后，助手可读取 `USER.md`、`MEMORY.md`，按需以 SQLite FTS5 检索个人历史。会过滤系统消息、工具输出及部分疑似敏感记录。筛选可能遗漏内容。相关片段会交给模型，回答可能被小米或 Live 播出。

确认 `LX06_HOME` 下的 `.hermes/config.yaml`、`.hermes/memories` 路径正确，个人文件由指定用户持有。历史检索还要求匹配的 `state.db` 结构。个人资料运行目录允许写入，数据库挂载只读。备份个人资料之后再开启。

```bash
python3 deploy/render.py profile
sudo install -m 644 out/lx06-profile.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lx06-profile
sudo install -d -m 755 /etc/systemd/system/lx06-hermes.service.d
echo '[Service]
Environment=LX06_PERSONAL=1' | sudo tee /etc/systemd/system/lx06-hermes.service.d/personal.conf >/dev/null
sudo systemctl daemon-reload
sudo systemctl restart lx06-hermes
```

“记住我喜欢喝红茶”会准备一条偏好。听完复述，在 90 秒内说“确认保存个人记忆”或“取消保存个人记忆”。个人 Hermes 自身的审批仍然生效。只想保存在音箱中可说“音箱记住我喜欢喝红茶”。

关闭时把上面覆盖文件的值改回 `0`，重新加载并重启 `lx06-hermes`，随后停用 `lx06-profile`。说“新对话”清理音箱近期上下文中曾引用的个人资料。个人文件不随之删除。

## 5. Outlook 个人账户，实验性

本项目验证了模拟请求与确认流程。原型账户没有可注册应用的目录，尚未完成真实 Microsoft 账户的日历读写验收。

1. 在有权限的 [Microsoft Entra 目录](https://entra.microsoft.com/)注册适用于个人 Microsoft 账户的公共客户端，启用公共客户端流。没有目录权限时可以跳过此服务。不要为音箱生成或粘贴客户端密码。
2. 检查 [设备代码登录](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code) 页面中的应用身份和授权范围。程序请求 `Calendars.ReadWrite` 与 `Mail.ReadBasic`。该授权范围大于音箱提供的口令，不能把程序限制当作账号层权限。
3. 用与 `/usr/bin/python3` 对应的 Python 建临时环境，准备 MSAL 依赖和加密缓存。将命令里的 `CLIENT-ID` 替换为自己应用的客户端 ID。

```bash
/usr/bin/python3 -m venv out/msenv
out/msenv/bin/python -m pip install --target out/msal-lib msal==1.40.0
sudo install -d -m 755 /opt/lx06-bridge/msal-lib
sudo cp -R out/msal-lib/. /opt/lx06-bridge/msal-lib/
sudo chmod -R a+rX /opt/lx06-bridge/msal-lib
sudo bash deploy/credential.sh cache.key
python3 deploy/render.py outlook
sudo install -m 644 out/lx06-outlook.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lx06-outlook
sudo /opt/lx06-bridge/outlook-setup CLIENT-ID
sudo /opt/lx06-bridge/outlook-setup --check
```

先问“直接回答，今天有什么日程”，再问未读数量。新建或移动个人日程须在复述后 90 秒内用“确认新建日程”或“确认修改日程”确认。第一次演练建议说“取消操作”。日历删除、邀请他人和邮件发送均未开放。`--forget` 清理本机缓存，撤销账户授权还需在微软账户管理页面操作。

## 6. 让个人助手主动播报

```bash
python3 deploy/render.py announce
sudo install -m 644 out/lx06-announce.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lx06-announce
mkdir -p "$HOME/.hermes/skills"
cp -Ri lx06-announce "$HOME/.hermes/skills/"
printf '%s\n' '阅读提醒已准备好。' | python3 lx06-announce/scripts/announce.py --check
```

`--check` 不出声。明确需要播报时使用 `--say`。每次最多 220 字，间隔至少 60 秒，北京时间 22:00 至次日 08:00 静音。安装技能不会创建任何计划任务。
