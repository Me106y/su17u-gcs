#!/usr/bin/env python
"""本地脚本：不修改机载任何代码，直接通过 SSH 启动机载已有的 MID360 定位。

做什么：
1. SSH 到机载电脑（默认 amov@192.168.1.88，密码 amov）；
2. 依次启动机载已有的两个 launch：
     roslaunch su17_experiment msg_MID360.launch      （Livox MID360 雷达驱动）
     roslaunch su17_experiment mapping_mid360.launch  （FAST-LIO 建图/定位，输出 /Odometry）
3. 只启动已有程序，不写入/修改机载文件。

用法：
    python tools/start_mid360.py              # 启动定位
    python tools/start_mid360.py --stop       # 停止定位
    python tools/start_mid360.py --status     # 只看节点/日志
    python tools/start_mid360.py --host 192.168.1.88 --user amov --password amov

注意：机载脚本 mid360_output.sh 依赖 gnome-terminal，本工具不需要显示环境，
直接后台 roslaunch，效果相同。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

DEF_HOST = "192.168.1.88"
DEF_USER = "amov"
DEF_PASS = "amov"

WS = "/home/amov/su17_experiment"
LIDAR_LAUNCH = "su17_experiment msg_MID360.launch"
MAPPING_LAUNCH = "su17_experiment mapping_mid360.launch"
LIDAR_LOG = "/tmp/su17_mid360_lidar.log"
MAPPING_LOG = "/tmp/su17_mid360_mapping.log"


def _ssh_bin() -> str:
    cand = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "OpenSSH" / "ssh.exe"
    return str(cand) if cand.exists() else "ssh"


def _askpass_file(password: str) -> str:
    """Windows OpenSSH 非交互密码：用 SSH_ASKPASS 指向一个输出密码的 bat。"""
    fd, path = tempfile.mkstemp(suffix=".bat", prefix="su17_askpass_")
    os.close(fd)
    with open(path, "w", encoding="ascii") as f:
        f.write(f"@echo {password}\r\n")
    return path


def run_ssh(host: str, user: str, password: str, remote_cmd: str, timeout: float = 60.0) -> str:
    askpass = _askpass_file(password)
    env = dict(os.environ)
    env["SSH_ASKPASS"] = askpass
    env["SSH_ASKPASS_REQUIRE"] = "force"
    env.setdefault("DISPLAY", "localhost:0")
    args = [
        _ssh_bin(),
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=NUL",
        "-o", "ConnectTimeout=8",
        f"{user}@{host}",
        remote_cmd,
    ]
    try:
        proc = subprocess.run(args, env=env, capture_output=True, text=True,
                              timeout=timeout, encoding="utf-8", errors="replace")
        out = (proc.stdout or "") + (proc.stderr or "")
        if "Permanently added" in out:
            out = "\n".join(line for line in out.splitlines() if "Permanently added" not in line)
        return out.strip()
    finally:
        try:
            os.remove(askpass)
        except OSError:
            pass


def _env_prefix() -> str:
    return (
        f"cd {WS} || exit 9; "
        "source /opt/ros/noetic/setup.bash 2>/dev/null; "
        f"source {WS}/devel/setup.bash 2>/dev/null; "
    )


def start(host: str, user: str, password: str) -> str:
    remote = (
        _env_prefix()
        + f"nohup roslaunch {LIDAR_LAUNCH} > {LIDAR_LOG} 2>&1 & "
        + "sleep 4; "
        + f"nohup roslaunch {MAPPING_LAUNCH} > {MAPPING_LOG} 2>&1 & "
        + "sleep 4; "
        + "echo '--- nodes ---'; rosnode list 2>/dev/null"
    )
    return run_ssh(host, user, password, remote, timeout=90)


def stop(host: str, user: str, password: str) -> str:
    remote = (
        _env_prefix()
        + "rosnode kill /fliter_points /laserMapping /livox_lidar_publisher2 /tf_MID360 2>/dev/null; "
        + "pkill -f 'mapping_mid360.launch' 2>/dev/null; "
        + "pkill -f 'msg_MID360.launch' 2>/dev/null; "
        + "sleep 2; echo '--- nodes ---'; rosnode list 2>/dev/null"
    )
    return run_ssh(host, user, password, remote, timeout=60)


def status(host: str, user: str, password: str) -> str:
    remote = (
        _env_prefix()
        + "echo '--- nodes ---'; rosnode list 2>/dev/null; "
        + f"echo '--- lidar log ---'; tail -n 8 {LIDAR_LOG} 2>/dev/null; "
        + f"echo '--- mapping log ---'; tail -n 12 {MAPPING_LOG} 2>/dev/null"
    )
    return run_ssh(host, user, password, remote, timeout=60)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="通过 SSH 启动/停止机载 MID360 定位（不修改机载代码）")
    ap.add_argument("--host", default=DEF_HOST)
    ap.add_argument("--user", default=DEF_USER)
    ap.add_argument("--password", default=DEF_PASS)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--stop", action="store_true", help="停止定位节点")
    g.add_argument("--status", action="store_true", help="查看节点和日志")
    args = ap.parse_args(argv)

    try:
        if args.stop:
            out = stop(args.host, args.user, args.password)
        elif args.status:
            out = status(args.host, args.user, args.password)
        else:
            out = start(args.host, args.user, args.password)
    except subprocess.TimeoutExpired:
        print("SSH 超时", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"SSH 失败: {exc}", file=sys.stderr)
        return 1

    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
