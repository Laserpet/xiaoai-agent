"""Read the Amlogic boot identification only. Never issue an OUT request."""
import argparse
import time

import libusb_package
import usb.core
import usb.util


def identify(device):
    # AM_REQ_IDENTIFY_HOST, https://github.com/superna9999/pyamlboot/blob/master/PROTOCOL.md
    reply = bytes(device.ctrl_transfer(0xC0, 0x20, 0, 0, 8, timeout=300))
    if not 4 <= len(reply) <= 8 or not any(reply):
        raise ValueError(f"异常响应 {reply.hex()}")
    return "-".join(str(v) for v in reply)


def monitor(seconds):
    if libusb_package.get_libusb1_backend() is None:
        raise RuntimeError("libusb 加载失败")
    print(f"等待 {seconds} 秒，仅识别 USB 1B8E:C003。保持 USB 连接，音箱未在更新时可重新上电一次。", flush=True)
    until = time.monotonic() + seconds
    last_error = None
    seen = False
    while time.monotonic() < until:
        devices = list(libusb_package.find(find_all=True, idVendor=0x1B8E, idProduct=0xC003))
        if len(devices) > 1:
            raise RuntimeError("发现多台 Amlogic 设备，已停止。请只保留一台。")
        if devices:
            seen = True
            dev = devices[0]
            try:
                print("USB 启动协议识别成功：", identify(dev), flush=True)
                print("这是引导程序的响应，不能用来选择音箱系统固件。没有写入。")
                return 0
            except (usb.core.USBError, NotImplementedError, ValueError) as exc:
                if last_error != str(exc):
                    last_error = str(exc)
                    print("USB 设备出现，握手未完成：", last_error, flush=True)
            finally:
                usb.util.dispose_resources(dev)
        time.sleep(0.025)
    if seen:
        print("USB 设备出现过，但未取得识别响应。请检查 Windows 驱动。")
    else:
        print("libusb 在等待期内未发现目标。检查驱动及 Windows 最近到达时间。")
    return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=90)
    try:
        raise SystemExit(monitor(parser.parse_args().seconds))
    except (RuntimeError, usb.core.USBError) as error:
        raise SystemExit(str(error))
