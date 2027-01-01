#!/usr/bin/env python3
"""构建精选列表、发现上游候选、检测视频。检测不会自动换源。"""
import argparse
import collections
import concurrent.futures
import datetime
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
JAPAN_CHANNELS = {
    "NHK G": r"NHK\s*(?:G|総合|综合)|JOAK",
    "NHK E": r"NHK\s*(?:E|Eテレ|教育)|JOAB",
    "NTV": r"(?:NTV|日テレ|日本テレビ|Nippon TV)",
    "TBS": r"TBS|JORX",
    "Fuji": r"Fuji|フジ|富士|JOCX",
    "TV Asahi": r"(?:TV Asahi|テレビ朝日|朝日)|JOEX",
    "TV Tokyo": r"(?:TV Tokyo|テレビ東京|テレ東)|JOTX",
    "TOKYO MX": r"(?:TOKYO\s*MX|東京MX|tokyo_mx)",
}
HIGH_RISK_RELAYS = (
    "ayaka-proxy.onrender.com",
    "akariko.netgenx.site",
    "naori-test.netgenx.site",
    "proxyv2.utako.moe",
    "stream01.willfonk.com",
    "ythls-v3.onrender.com",
)


MAX_REDIRECTS = 3


def _is_disallowed_ip(addr):
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return (
        addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_unspecified
        or addr.is_reserved
        or not addr.is_global
    )


def validate_public_url(url, *, require_dns=False):
    if any(ch in url for ch in ("\r", "\n", '"')):
        raise ValueError("URL 含无效控制字符")
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("地址必须是有效的 HTTP(S) URL")
    if u.username is not None or u.password is not None:
        raise ValueError("地址不得包含登录凭据")
    host = u.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost"):
        raise ValueError("拒绝访问环回或本地主机地址")
    # Check standard IPv4/IPv6 literals as well as integer/octal/hex IPv4 forms.
    literal_addr = None
    try:
        literal_addr = ipaddress.ip_address(host)
    except ValueError:
        try:
            literal_addr = ipaddress.IPv4Address(socket.inet_aton(host))
        except OSError:
            literal_addr = None
    if literal_addr is not None:
        if _is_disallowed_ip(literal_addr):
            raise ValueError("拒绝访问内网、环回、链路本地或保留 IP 地址")
        return u
    port = u.port or (443 if u.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        if require_dns:
            raise ValueError("无法解析目标主机地址") from exc
        return u
    for info in infos:
        raw_ip = info[4][0].split("%", 1)[0]
        try:
            resolved = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise ValueError("目标主机解析出无效 IP 地址") from exc
        if _is_disallowed_ip(resolved):
            raise ValueError("拒绝访问解析到内网或保留地址的主机")
    return u


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_public_url(newurl, require_dns=True)
        redirects = getattr(req, "_iptv_redirects", 0)
        if redirects >= MAX_REDIRECTS:
            raise urllib.error.HTTPError(
                req.full_url, code, "重定向次数超过上限", headers, fp
            )
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            new_req._iptv_redirects = redirects + 1
        return new_req


def validate_channels_data(data):
    seen = set()
    for c in data["channels"]:
        if c["id"] in seen:
            raise ValueError("重复频道 ID：" + c["id"])
        seen.add(c["id"])
        u = urllib.parse.urlsplit(c["url"])
        if u.scheme not in ("http", "https") or not u.hostname or u.username is not None or u.password is not None:
            raise ValueError("频道地址必须是没有登录凭据的 HTTP(S) URL")
        validate_public_url(c["url"], require_dns=False)
        for key in ("name", "group", "id", "url"):
            if any(ch in c[key] for ch in ("\r", "\n", '"')):
                raise ValueError("频道字段含无效控制字符")
    return data


def load_channels(channels_path=None):
    target = Path(channels_path) if channels_path else (ROOT / "channels.json")
    return validate_channels_data(json.loads(target.read_text(encoding="utf-8")))


def render_m3u(data):
    validate_channels_data(data)
    lines = ["#EXTM3U", "# Personal curated playlist. See README.md for validation and limitations."]
    for c in data["channels"]:
        lines.extend([
            f'#EXTINF:-1 tvg-id="{c["id"]}" tvg-name="{c["name"]}" '
            f'group-title="{c["group"]}",{c["name"]}', c["url"],
        ])
    return "\n".join(lines) + "\n"


def atomic_write_text(path, text):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def build(check=False, channels_path=None, output_path=None):
    data = load_channels(channels_path)
    text = render_m3u(data)
    path = Path(output_path) if output_path else (ROOT / "playlist.m3u")
    if check:
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            raise ValueError("playlist.m3u 与 channels.json 不一致，请运行 build")
    else:
        atomic_write_text(path, text)
    print(f"精选列表：{len(data['channels'])} 条线路")


def opener():
    # 不继承宿主机的全局系统代理，仅注册 HTTP(S) 处理器以阻断 file/ftp/data 等协议。
    proxy = os.environ.get("IPTV_HTTP_PROXY")
    director = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {}),
        urllib.request.UnknownHandler(),
        urllib.request.HTTPHandler(),
        urllib.request.HTTPSHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
        _SafeRedirectHandler(),
        urllib.request.HTTPErrorProcessor(),
    ):
        director.add_handler(handler)
    return director


def fetch(client, url, limit=8_000_000):
    validate_public_url(url, require_dns=True)
    started = time.monotonic()
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with client.open(request, timeout=15) as r:
        body = r.read(limit + 1)
        if len(body) > limit:
            raise ValueError("响应超过读取上限")
        return body, r.geturl(), round(time.monotonic() - started, 3)


def parse_m3u(text):
    rows, info = [], None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF:"):
            info = line
        elif line.startswith(("http://", "https://")) and info:
            rows.append({"name": info.rsplit(",", 1)[-1], "url": line, "metadata": info})
            info = None
    return rows


def source_coverage(body):
    text = body.decode(errors="replace") if isinstance(body, bytes) else body
    rows = parse_m3u(text)
    coverage = {
        name: sum(bool(re.search(pattern, row["name"], re.I)) for row in rows)
        for name, pattern in JAPAN_CHANNELS.items()
    }
    hosts = collections.Counter(urllib.parse.urlsplit(row["url"]).hostname for row in rows)
    hosts = {host: count for host, count in hosts.items() if host}
    risky = sum(count for host, count in hosts.items()
                if any(relay in host for relay in HIGH_RISK_RELAYS))
    return rows, coverage, hosts, risky


def curl_fetch(url, limit=12_000_000):
    validate_public_url(url, require_dns=True)
    curl = shutil.which("curl")
    if not curl:
        raise ValueError("缺少 curl，无法执行基线审计")
    cmd = [curl, "-fsSL", "--proto", "=http,https", "--proto-redir", "=http,https",
           "--max-redirs", str(MAX_REDIRECTS), "--connect-timeout", "8", "--max-time", "25",
           "--max-filesize", str(limit), "-A", "Mozilla/5.0"]
    source_proxy = os.environ.get("IPTV_SOURCE_HTTP_PROXY")
    if source_proxy:
        cmd.extend(["--proxy", source_proxy])
    cmd.extend(["--", url])
    result = subprocess.run(cmd, capture_output=True)
    if result.returncode:
        raise ValueError(f"curl 读取失败（退出码 {result.returncode}）")
    return result.stdout, url


def audit(site):
    sources = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
    results = []
    for source in sources:
        row = {key: source.get(key) for key in ("name", "url", "kind", "enabled", "role")}
        if not source.get("enabled", True):
            row["skipped"] = "disabled"
            results.append(row)
            continue
        try:
            body, _ = curl_fetch(source["url"])
            if not body.lstrip().startswith(b"#EXTM3U"):
                raise ValueError("上游没有返回 M3U")
            rows, coverage, hosts, risky = source_coverage(body)
            row.update({
                "ok": True,
                "entries": len(rows),
                "coverage": coverage,
                "coverage_score": sum(bool(v) for v in coverage.values())
                + sum(v > 1 for v in coverage.values()),
                "top_hosts": collections.Counter(hosts).most_common(8),
                "high_risk_relay_entries": risky,
            })
        except Exception as e:
            row.update({"ok": False, "error": safe_error(e)})
        results.append(row)
    report = {
        "checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "site": site,
        "scope": "First-level playlist and channel-label audit; not playback, continuity, or content verification.",
        "sources": results,
    }
    save_report("baseline-audit.json", report)
    for row in results:
        state = "skipped" if row.get("skipped") else ("ok" if row.get("ok") else row.get("error"))
        print(f"{row['name']}: {state}", flush=True)
    return 0 if all(row.get("ok") or row.get("skipped") for row in results) else 1


def discover():
    client, results = opener(), []
    for source in json.loads((ROOT / "sources.json").read_text(encoding="utf-8")):
        if not source.get("enabled", True):
            continue
        try:
            body, _, _ = fetch(client, source["url"])
            if not body.lstrip().startswith(b"#EXTM3U"):
                raise ValueError("上游没有返回 M3U")
            results.append({"source": source["name"], "candidates": parse_m3u(body.decode(errors="replace"))})
        except Exception as e:
            results.append({"source": source["name"], "error": safe_error(e)})
    save_report("candidates.json", results)
    print("候选已保存到 reports/candidates.json；尚未加入精选列表。")


def safe_error(e):
    # 网络异常可能包含代理或带签名的 URL；报告只保留异常类型及 HTTP 状态。
    code = getattr(e, "code", None)
    if code:
        return f"HTTP {code}"
    if isinstance(e, ValueError):
        return str(e)
    return type(e).__name__


def media_info(body):
    ffprobe = shutil.which("ffprobe")
    ffmpeg = shutil.which("ffmpeg")
    if not ffprobe or not ffmpeg:
        raise ValueError("缺少 ffprobe 或 ffmpeg，无法确认视频，不能判为通过")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "sample.bin"
        path.write_bytes(body)
        p = subprocess.run([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                           capture_output=True, timeout=20)
        data = json.loads(p.stdout or b"{}")
        videos = [s for s in data.get("streams", []) if s.get("codec_type") == "video"]
        if p.returncode or not videos:
            raise ValueError("响应中未识别出可播放的视频")
        decoded = subprocess.run(
            [ffmpeg, "-nostdin", "-v", "error", "-threads", "1", "-i", str(path),
             "-map", "0:v:0", "-frames:v", "1", "-f", "framemd5", "pipe:1"],
            capture_output=True, timeout=20,
        )
        if decoded.returncode or not any(
            line and not line.startswith(b"#") for line in decoded.stdout.splitlines()
        ):
            raise ValueError("视频样本无法解码出画面")
        v = videos[0]
        result = {k: v.get(k) for k in ("codec_name", "width", "height", "r_frame_rate")}
        result["duration"] = float(data.get("format", {}).get("duration", 0))
        return result


def probe(channel):
    row = {"id": channel["id"], "name": channel["name"], "ok": False}
    try:
        client = opener()
        body, url, elapsed = fetch(client, channel["url"])
        row["playlist_seconds"] = elapsed
        for _ in range(4):
            if not body.lstrip().startswith(b"#EXTM3U"):
                # 部分频道为持续 MPEG-TS；fetch 的有界读取需要单独处理。
                raise ValueError("不是 HLS 播放列表，持续 TS 流需在清单中标记 transport=mpegts")
            text = body.decode(errors="replace")
            links = [x.strip() for x in text.splitlines() if x.strip() and not x.startswith("#")]
            if not links:
                raise ValueError("空播放列表")
            if "#EXT-X-STREAM-INF:" in text:
                body, url, _ = fetch(client, urllib.parse.urljoin(url, links[0]))
                continue
            if "#EXTINF:" not in text:
                raise ValueError("没有视频分片")
            if "#EXT-X-ENDLIST" in text:
                raise ValueError("播放列表已结束，不是持续直播")
            if "#EXT-X-BYTERANGE" in text:
                raise ValueError("分片字节范围暂不支持自动检查")
            durations = [float(x) for x in re.findall(r"#EXTINF:([\d.]+)", text)]
            if "#EXT-X-KEY:" in text and 'METHOD=NONE' not in text:
                raise ValueError("加密 HLS 需由播放器进一步验证")
            init = b""
            init_match = re.search(r'#EXT-X-MAP:.*?URI="([^"]+)"', text)
            if init_match:
                init, _, _ = fetch(client, urllib.parse.urljoin(url, init_match.group(1)))
            segments = []
            for segment in links[-3:]:
                sample, _, cost = fetch(client, urllib.parse.urljoin(url, segment))
                segments.append({"bytes": len(sample), "seconds": cost})
                video = media_info(init + sample)
            row.update(ok=True, video=video, segments=segments,
                       read_seconds=round(sum(s["seconds"] for s in segments), 3),
                       media_seconds=sum(durations[-len(segments):]),
                       slow_segments=sum(s["seconds"] > durations[-len(segments)+i]
                                         for i, s in enumerate(segments)))
            return row
        raise ValueError("播放列表层数过多")
    except Exception as e:
        row["error"] = safe_error(e)
        return row


def probe_ts(channel):
    row = {"id": channel["id"], "name": channel["name"], "ok": False}
    try:
        validate_public_url(channel["url"], require_dns=True)
        client = opener()
        req = urllib.request.Request(channel["url"], headers={"User-Agent": "Mozilla/5.0"})
        started = time.monotonic()
        with client.open(req, timeout=15) as r:
            read_started = time.monotonic()
            body = r.read(2_000_000)
        finished = time.monotonic()
        row.update(ok=True, video=media_info(body), bytes=len(body),
                   read_seconds=round(finished - read_started, 3),
                   sample_seconds=round(finished - started, 3))
    except Exception as e:
        row["error"] = safe_error(e)
    return row


def save_report(name, data, reports_dir=None):
    base = Path(reports_dir) if reports_dir else (ROOT / "reports")
    base.mkdir(parents=True, exist_ok=True)
    atomic_write_text(base / name, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def check(site, channels_path=None):
    if site == "home" and not os.environ.get("IPTV_HTTP_PROXY"):
        raise ValueError("Home 检测必须显式设置 IPTV_HTTP_PROXY，不能猜测出口")
    rows = load_channels(channels_path)["channels"]
    def one(c):
        # URL 的协议类型由已审阅的清单记录，不从频道名字推断。
        result = probe_ts(c) if c.get("transport") == "mpegts" else probe(c)
        print(c["name"], "通过" if result["ok"] else result.get("error"), flush=True)
        return result
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(one, rows))
    save_report("health.json", {"checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                               "site": site, "proxy_explicit": bool(os.environ.get("IPTV_HTTP_PROXY")),
                               "scope": "短时视频读取；不是连续播放或频道内容审核", "channels": results})
    return 0 if all(x["ok"] for x in results) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "check", "discover", "audit"))
    parser.add_argument("--verify", action="store_true", help="只检查生成文件一致性")
    parser.add_argument("--site", default="local-unqualified", help="检测地点；home 需显式代理")
    parser.add_argument("--channels-file", help="指定读取的 channels.json 路径")
    parser.add_argument("--output", help="指定生成或校验的 M3U 输出路径")
    args = parser.parse_args()
    if args.command == "build":
        build(args.verify, channels_path=args.channels_file, output_path=args.output)
    elif args.command == "discover":
        discover()
    elif args.command == "audit":
        return audit(args.site)
    else:
        return check(args.site, channels_path=args.channels_file)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError) as error:
        print(safe_error(error))
        raise SystemExit(1)
