# 01 · 从 LX06 到可验证的 SSH 连接

[返回首页](../README.md) · [下一步，连接语音桥](02-bridge.md)

## 1. 判断能否直接开始

已能用自己的专用密钥连接 LX06 的读者可跳至第 5 步。只想看代码可直接跑首页的离线测试。原厂系统若没有可用的授权维护入口，先解决设备访问前提。下载部署包不会自动开通 SSH。

参考设备是小爱音箱 Pro，底部型号 LX06，主板有 Micro USB，固件为 1.94.41。用小米音箱 App 的设备升级页查看**当前**版本。先确认没有升级任务。蓝牙播放设备、局域网播放地址、引导阶段的 USB 接口分别用于不同用途。只看到播放设备不能说明能访问系统。

记录型号、固件、主板接口、米家中显示的 IP 及路由器里的设备对应关系。多台同型号设备同时在线时，可在无更新且安全的情况下断开目标电源，再复核设备离线与上线。不要把猜测的网络地址当作设备身份。

## 2. Windows 只读识别

本步骤在源码目录运行。确保数据线可以传输数据。确认引导阶段出现的硬件 ID 为 `1B8E:C003` 后，再用受信任的驱动安装工具选择该设备的 WinUSB。仔细核对选中的硬件，避免误改键盘或鼠标驱动。保留驱动签名校验。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-usb.txt
.\.venv\Scripts\python.exe usb_identify.py --seconds 90
```

先启动程序，保持 USB 线连接，在没有升级时将音箱重新上电一次。抓到响应后程序退出。只出现一瞬间也可能正常。没有响应就先查线材、USB 口和驱动。识别工具只请求引导标识，不能判断正在运行的系统分区，也不会备份或写入。

## 3. 原型机实际如何取得维护入口

下面是一次实机改造记录。分区、启动槽和原始镜像都与具体设备有关。**不要照抄本次的槽位、大小或写入长度。** 硬件改造和固件变更存在损坏设备、丢失数据、影响升级和保修的风险。没有可靠恢复方法时停在识别阶段。

| 顺序 | 原型机执行的操作 | 继续前检查 |
|---|---|---|
| 1 | 读取引导信息，确认本机启动组合为 `boot1 + system1` | 型号、版本、启动项和分区大小一致 |
| 2 | 分别读取 `boot0`、`boot1`、`system0`、`system1`，各保留两次读取的校验记录 | 本机 boot 各 6 MiB，system 各 40 MiB。逐字节比较两遍结果，保存独立副本 |
| 3 | 离线检查两个原始 SquashFS 的版本 | 本机 system0 为 1.94.13，system1 为 1.94.41。没有备份引导加载器及用户数据，四个分区不能当作整机备份 |
| 4 | 给本机生成专用密钥对，在离线副本中配置已有 Dropbear 的授权公钥，关闭密码登录和 TCP 转发 | 差异只涉及 `etc/config/dropbear`、`etc/init.d/dropbear`、`etc/dropbear/authorized_keys`，私钥始终保留在受信任主机 |
| 5 | 重新打包并解包，比较路径、文件类型、内容和权限。再次核对原分区摘要 | 当时构建出的写入区为 38 MiB，余下区域保持原值。该数字只用于解释这次记录 |
| 6 | 在电源稳定、镜像和恢复方案已经确认后，只更新本机对应的系统区域 | 原机回读完整分区两次，比较目标范围、尾部和两次结果。没有更换启动槽 |
| 7 | 完成校验后断电、移除 Micro USB、仅接电源启动 | 检查小爱原生应声、联网、密钥登录和音量，再开始部署 |

原型使用的离线构建及写回程序含这台机器的原始摘要、USB 路径和保护条件。公开版保留识别工具和复核清单。其他设备需自行取得合法授权的维护方式和与设备匹配的恢复材料。不要删除保护检查去强行匹配别的音箱。项目也没有在实机验证写回原厂系统。

## 4. 保管备份

把两份原始读取结果、原始和修改后的 SHA-256 清单、固件版本、槽位记录、访问公钥和恢复说明放在仓库外。私钥单独保管。若上电后出现异常，先停止写入和自动化重试，确认同一设备、同一原始镜像和恢复入口。不要盲目切槽或下载别人的整机备份。

## 5. 绑定音箱身份

后续命令在受信任的 Ubuntu 主机上运行。使用与设备授权公钥配对的专用密钥。若设备已有授权公钥，请勿重新生成同名密钥。将路由器的地址保留功能设置好。下文的私网地址只是示例。

```bash
export LX06_HOST=192.168.1.50
export LX06_SSH_KEY="$HOME/.ssh/lx06"
export LX06_KNOWN_HOSTS="$HOME/.ssh/lx06_known_hosts"
chmod 600 "$LX06_SSH_KEY"
umask 077
ssh-keyscan -T 5 -t rsa "$LX06_HOST" > "$LX06_KNOWN_HOSTS.candidate"
ssh-keygen -lf "$LX06_KNOWN_HOSTS.candidate"
```

把打印的**设备主机密钥**指纹与可信的本机控制台或之前独立核验的记录比较。扫描结果本身无法证明身份。它与用于登录的用户密钥是两组不同的密钥。指纹不符时停止。以下命令仅在确认后执行。

```bash
mv -i "$LX06_KNOWN_HOSTS.candidate" "$LX06_KNOWN_HOSTS"
ssh -F /dev/null -i "$LX06_SSH_KEY" -o IdentitiesOnly=yes \
  -o UserKnownHostsFile="$LX06_KNOWN_HOSTS" -o StrictHostKeyChecking=yes \
  -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAcceptedAlgorithms=+ssh-rsa \
  "root@$LX06_HOST" 'grep LX06 /usr/share/mico/version && ubus list mibrain'
```

只对这台老设备启用兼容选项，保持音箱 SSH 在受信任的局域网内。成功时应看到 LX06 和 `mibrain`。连续对话还依赖原机的声卡拓扑。

项目参考了 [Open-XiaoAI 的设备说明](https://github.com/idootop/open-xiaoai/blob/main/docs/flash.md) 和 [pyamlboot 引导协议](https://github.com/superna9999/pyamlboot/blob/master/PROTOCOL.md)。这些项目独立维护。
