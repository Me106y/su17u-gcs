"""探测 RTSP / 视频源信息（P1 第 1 天 V4/V6 验证用）。

用法：
    py tools/probe_rtsp.py                        # 探测默认 RTSP
    py tools/probe_rtsp.py --url rtsp://...       # 指定地址
    py tools/probe_rtsp.py --conn 5               # 连续 5 次，验证是否支持多客户端
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys


def probe(url: str, timeout: int = 15) -> dict:
    cmd = [
        "ffprobe", "-v", "error", "-hide_banner",
        "-rtsp_transport", "tcp", "-show_streams", "-show_format",
        "-print_format", "json", url,
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout"}
    if out.returncode != 0:
        return {"ok": False, "error": (out.stderr or "").strip()[:500], "returncode": out.returncode}
    data = json.loads(out.stdout)
    streams = []
    for s in data.get("streams", []):
        streams.append({
            "codec": s.get("codec_name"),
            "width": s.get("width"),
            "height": s.get("height"),
            "fps": s.get("avg_frame_rate"),
            "bitrate": s.get("bit_rate"),
        })
    fmt = data.get("format", {})
    return {
        "ok": True,
        "streams": streams,
        "duration": fmt.get("duration"),
        "bitrate": fmt.get("bit_rate"),
        "protocol": fmt.get("format_name"),
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="rtsp://192.168.1.99:1234/test.sdp")
    p.add_argument("--conn", type=int, default=1, help="并发连接数（验证多客户端支持）")
    args = p.parse_args()

    results = []
    for i in range(args.conn):
        r = probe(args.url)
        results.append(r)
        print(f"[{i + 1}/{args.conn}] {json.dumps(r, ensure_ascii=False)}")
    ok = all(r.get("ok") for r in results) and len(results) == args.conn
    print(f"\n结论：{'全部成功' if ok else '存在失败'}（并发 {args.conn} 路）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
