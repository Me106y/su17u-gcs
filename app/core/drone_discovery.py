"""无人机 IP 自动发现（用于「部署到别处也能用」）。

地面站通过网线/图传与无人机相连时，无人机 IP 由现场网络决定，不能写死。
策略（按优先级）：
1. 配置显式指定 `drone_ip`（现场固定部署时用）；
2. 内存缓存的上次成功地址（先做一次 TCP 探活）；
3. 枚举本机网卡所在 /24 网段，并发扫描 RTSP 端口（默认 1234，其次 554），
   第一个能建立 TCP 连接的即无人机（相机/吊舱）地址。

只做 TCP connect 探活，不发送任何协议数据。
"""
from __future__ import annotations

import ipaddress
import logging
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Iterable, List, Optional

log = logging.getLogger(__name__)

#: 常见 RTSP 端口（SU17 吊舱是 1234）
RTSP_CANDIDATE_PORTS = (1234, 554)
#: 扫描并发与超时
_SCAN_WORKERS = 96
_SCAN_TIMEOUT = 0.25
_CACHE_TTL = 60.0

_cache: dict = {"ip": "", "ts": 0.0, "port": 0}


# ---------------------------------------------------------------- 本机网段
def _run(cmd: List[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=8,
                              creationflags=(subprocess.CREATE_NO_WINDOW
                                             if sys.platform == "win32" else 0)).stdout
    except Exception:  # noqa: BLE001
        return ""


#: 虚拟网卡/VPN关键词（按适配器名称/描述过滤，避免扫到 Tailscale/VMware/Clash 等）
_VIRTUAL_HINTS = ("tailscale", "vmware", "virtualbox", "hyper-v", "vethernet", "docker",
                  "wsl", "tap-", "tun", "wireguard", "clash", "vpn", "zerotier",
                  "vbox", "loopback", "bluetooth", "虚拟", "vmnet")
#: 以太网适配器关键词（无人机一般走网线，优先扫它）
_ETHERNET_HINTS = ("以太网", "ethernet", "本地连接", "lan")


def _is_virtual(name: str) -> bool:
    low = (name or "").lower()
    return any(h in low for h in _VIRTUAL_HINTS)


def _adaptive_ipv4s() -> List[tuple]:
    """返回 [(适配器名, ip)]，Windows 解析 ipconfig 段，Linux 解析 ip -o。"""
    items: List[tuple] = []
    if sys.platform == "win32":
        out = _run(["ipconfig"])
        current = ""
        for raw in out.splitlines():
            line = raw.rstrip()
            stripped = line.strip()
            if not stripped:
                continue
            # 适配器段标题：形如 "以太网适配器 以太网:" / "无线局域网适配器 WLAN:"
            if stripped.endswith(":") and ("适配器" in stripped or "adapter" in stripped.lower()):
                current = stripped
                continue
            if "IPv4" in stripped and ":" in stripped:
                ip = stripped.rsplit(":", 1)[-1].strip()
                items.append((current, ip))
    else:
        out = _run(["ip", "-o", "-4", "addr"])
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 4 and "/" in parts[3]:
                items.append((parts[1], parts[3].split("/")[0]))
    return items


def local_ipv4s(prefer_ethernet: bool = True) -> List[str]:
    """获取本机所有 IPv4 地址（排除回环/169.254/虚拟网卡；以太网优先）。"""
    items = _adaptive_ipv4s()
    physical = [(name, ip) for name, ip in items
                if not _is_virtual(name) and _is_usable_ip(ip)]
    if prefer_ethernet:
        eth = [(n, ip) for n, ip in physical if any(h in (n or "").lower() for h in _ETHERNET_HINTS)]
        ordered = eth + [x for x in physical if x not in eth]
    else:
        ordered = physical
    ips = [ip for _name, ip in ordered]
    if not ips:
        # 兜底：UDP connect 不会真的发包，但能拿到默认路由所在网卡地址
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(0.2)
            sock.connect(("223.5.5.5", 53))
            fallback = sock.getsockname()[0]
            sock.close()
            if _is_usable_ip(fallback):
                ips.append(fallback)
        except OSError:
            pass
    seen = set()
    ordered_ips = []
    for ip in ips:
        if ip not in seen:
            seen.add(ip)
            ordered_ips.append(ip)
    return ordered_ips


def _is_usable_ip(ip: str) -> bool:
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    if addr.is_loopback or addr.is_link_local or addr.is_multicast:
        return False
    # 常见虚拟网段：CGNAT/Tailscale 100.64/10、Docker 172.17/16 等
    if addr in ipaddress.IPv4Network("100.64.0.0/10"):
        return False
    if addr in ipaddress.IPv4Network("172.17.0.0/16"):
        return False
    return True


def subnets_from_ips(ips: Iterable[str]) -> List[str]:
    """192.168.1.123 -> 192.168.1（返回 /24 前缀）。"""
    prefixes = []
    seen = set()
    for ip in ips:
        parts = ip.split(".")
        if len(parts) == 4:
            prefix = ".".join(parts[:3])
            if prefix not in seen:
                seen.add(prefix)
                prefixes.append(prefix)
    return prefixes


def candidate_hosts(prefixes: Iterable[str]) -> List[str]:
    """展开 /24 网段的全部主机地址（跳过该网段网络地址与广播地址）。"""
    hosts: List[str] = []
    for prefix in prefixes:
        try:
            net = ipaddress.IPv4Network(f"{prefix}.0/24", strict=False)
        except ValueError:
            continue
        for host in net.hosts():
            hosts.append(str(host))
    return hosts


# ---------------------------------------------------------------- 探活
def tcp_open(ip: str, port: int, timeout: float = _SCAN_TIMEOUT) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def rtsp_probe(ip: str, port: int, path: str = "/test.sdp", timeout: float = 1.5) -> bool:
    """发送 RTSP OPTIONS，确认该端口真的是 RTSP 服务（而不是随便一个开着端口的服务）。"""
    url = f"rtsp://{ip}:{port}{path}"
    try:
        sock = socket.create_connection((ip, port), timeout=timeout)
        sock.settimeout(timeout)
        sock.sendall(f"OPTIONS {url} RTSP/1.0\r\nCSeq: 1\r\n"
                     f"User-Agent: SU17U-GCS\r\n\r\n".encode())
        data = b""
        while len(data) < 512:
            chunk = sock.recv(512)
            if not chunk:
                break
            data += chunk
            if b"\r\n\r\n" in data:
                break
        sock.close()
        first = data.decode("utf-8", "ignore").split("\r\n")[0]
        return first.startswith("RTSP/1.")
    except OSError:
        return False


def _scan(prefixes: List[str], ports: Iterable[int], timeout: float) -> Optional[tuple]:
    hosts = candidate_hosts(prefixes)
    candidates = [(ip, port) for ip in hosts for port in ports]
    with ThreadPoolExecutor(max_workers=_SCAN_WORKERS) as pool:
        futures = {pool.submit(tcp_open, ip, port, timeout): (ip, port)
                   for ip, port in candidates}
        for fut in as_completed(futures):
            ip, port = futures[fut]
            try:
                if fut.result():
                    return ip, port
            except Exception:  # noqa: BLE001
                continue
    return None


def discover_rtsp_host(explicit_ip: str = "", ports: Iterable[int] = RTSP_CANDIDATE_PORTS,
                       force: bool = False, timeout_total: float = 8.0) -> Optional[tuple]:
    """返回 (ip, port)；找不到返回 None。

    - explicit_ip 非空：只探活该地址（任一端口）
    - force=True：忽略缓存重新扫描
    结果缓存 60 秒，避免每次请求都扫描。
    """
    ports = tuple(ports) or RTSP_CANDIDATE_PORTS

    if explicit_ip:
        for port in ports:
            if rtsp_probe(explicit_ip, port, timeout=1.0):
                return explicit_ip, port
        return None

    now = time.time()
    if not force and _cache["ip"] and now - _cache["ts"] < _CACHE_TTL:
        if rtsp_probe(_cache["ip"], _cache["port"] or ports[0], timeout=1.0):
            return _cache["ip"], _cache["port"]
        _cache.update(ip="", ts=0.0, port=0)

    ips = local_ipv4s()
    prefixes = subnets_from_ips(ips)
    if not prefixes:
        log.warning("未找到本机网段，无法自动发现无人机 IP")
        return None
    log.info("自动发现无人机：扫描网段 %s，端口 %s", prefixes, ports)

    # 按网段顺序（以太网优先）扫描，每个网段同时探所有候选端口
    deadline = time.time() + timeout_total
    for prefix in prefixes:
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        found = _scan([prefix], ports, min(_SCAN_TIMEOUT, max(0.1, remaining / 64)))
        if found:
            ip, p = found
            if not rtsp_probe(ip, p):
                log.info("%s:%s 端口开放但不是 RTSP 服务，忽略", ip, p)
                continue
            _cache.update(ip=ip, ts=time.time(), port=p)
            log.info("自动发现无人机 IP: %s:%s", ip, p)
            return ip, p
    log.warning("网段 %s 内未发现开启 RTSP 端口的主机", prefixes)
    return None


def reset_cache() -> None:
    _cache.update(ip="", ts=0.0, port=0)
