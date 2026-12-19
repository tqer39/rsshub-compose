#!/usr/bin/env python3
"""公開サンプルだけで稼働を検証する。応答やキャッシュ内容は保存しない。"""

import argparse
import hashlib
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = os.environ.get("RSSHUB_PORT", "1200")
if not PORT.isascii() or not PORT.isdecimal() or not 1 <= int(PORT) <= 65535:
    raise ValueError("RSSHUB_PORT が範囲外")
PORT = str(int(PORT))
BASE_URL = "http://127.0.0.1:" + PORT
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def docker_output(*args):
    # Docker は設定の警告や失敗時に秘密を stderr へ出す場合がある。
    # 生出力は捕捉し、終了コードによる失敗判定は check_output に任せる。
    return subprocess.check_output(
        ["docker", *args], text=True, cwd=ROOT, stderr=subprocess.PIPE
    ).strip()


def compose(*args):
    return docker_output("compose", *args)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def redis(*args):
    return compose("exec", "-T", "redis", "redis-cli", "--raw", *args)


def check_config():
    config = json.loads(compose("config", "--format", "json"))
    services = config["services"]
    require(set(services) == {"rsshub", "redis"}, "想定外のサービス")
    for name, service in services.items():
        require("@sha256:" in service["image"], "イメージの digest 固定が必要")
        require(service.get("restart") == "unless-stopped", "再起動ポリシーが不正")
    ports = services["rsshub"].get("ports", [])
    require(
        len(ports) == 1
        and ports[0].get("host_ip") == "127.0.0.1"
        and str(ports[0]["published"]) == PORT
        and ports[0]["target"] == 1200,
        "RSSHub の公開範囲が不正",
    )
    require(not services["redis"].get("ports"), "Redis が公開されている")
    env = services["rsshub"].get("environment", {})
    require(
        env.get("CACHE_TYPE") == "redis"
        and env.get("REDIS_URL") == "redis://redis:6379/",
        "Redis キャッシュ設定が不正",
    )
    print("設定・構文: OK")


def check_runtime():
    for name in ("rsshub", "redis"):
        cid = compose("ps", "-q", name)
        require(bool(cid), f"{name} が未起動")
        state = json.loads(docker_output("inspect", cid))[0]
        require(
            state["State"].get("Health", {}).get("Status") == "healthy",
            f"{name} が unhealthy",
        )
        require(
            state["HostConfig"]["RestartPolicy"]["Name"] == "unless-stopped",
            "再起動設定不一致",
        )
        bindings = state["HostConfig"].get("PortBindings") or {}
        if name == "rsshub":
            require(
                bindings == {"1200/tcp": [{"HostIp": "127.0.0.1", "HostPort": PORT}]},
                "実際の公開範囲が不正",
            )
        else:
            require(not bindings, "Redis の実ポートが公開されている")
        image = json.loads(docker_output("image", "inspect", state["Image"]))[0]
        host_arch = docker_output("info", "--format", "{{.Architecture}}")
        expected_arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(
            host_arch, host_arch
        )
        require(
            image["Architecture"] == expected_arch,
            "ホストとイメージのアーキテクチャが不一致",
        )
        print(f"{name}: healthy, {image['Architecture']}, 公開設定 OK")
    with HTTP.open(BASE_URL + "/healthz", timeout=15) as response:
        require(response.status == 200, "healthz 失敗")


def hits():
    return int(
        next(
            line.split(":")[1]
            for line in redis("INFO", "stats").splitlines()
            if line.startswith("keyspace_hits:")
        )
    )


def cache_key(path):
    parts = [path, "rss", "", "", False, False, BASE_URL, "", ""]
    digest = hashlib.sha256(
        json.dumps(parts, separators=(",", ":")).encode()
    ).hexdigest()
    return "rsshub:koa-redis-cache:" + digest


def fetch_feed(url):
    try:
        with HTTP.open(url, timeout=90) as response:
            require("xml" in response.headers.get("Content-Type", ""), "XML ではない")
            return response.read(), response.headers.get("RSSHub-Cache-Status")
    except urllib.error.HTTPError as error:
        # 本文・任意のヘッダー・URL を診断に転記しない。
        try:
            body = error.read(1024 * 1024).lower()
        finally:
            error.close()
        rate_limited = b"rate limit" in body or b"ratelimit" in body
        raise RuntimeError(
            f"フィード取得失敗: HTTP {error.code}, rate-limit 表記={rate_limited}"
        ) from None


def diagnose():
    """撤去前に許可した状態フィールドだけを出す。health の出力は秘密を含み得る。"""
    for name in ("rsshub", "redis"):
        try:
            cid = compose("ps", "--all", "-q", name)
            if not cid:
                print(f"診断 {name}: コンテナなし")
                continue
            state = json.loads(docker_output("inspect", cid))[0]
            status = state.get("State", {})
            print(
                json.dumps(
                    {
                        "service": name,
                        "status": status.get("Status"),
                        "health": status.get("Health", {}).get("Status"),
                        "exit_code": status.get("ExitCode"),
                        "oom_killed": status.get("OOMKilled"),
                        "restart_count": state.get("RestartCount"),
                    },
                    ensure_ascii=False,
                )
            )
        except (subprocess.CalledProcessError, ValueError, KeyError, IndexError):
            print(f"診断 {name}: 状態の取得失敗（詳細は非表示）")


def check_feed(fixture=False, reset=True):
    # 個人の収集対象を指定させず、固定の公開サンプルか CI 用ルートだけを使う。
    path = "/ci-fixture/news" if fixture else "/github/issue/DIYgod/RSSHub"
    url = BASE_URL + path
    key = cache_key(path)
    if reset:
        # 残り TTL が短い既存キャッシュの自然失効を検証失敗にしない。
        redis(
            "DEL",
            key,
            "rsshub:cacheTtl:" + key,
            key.replace("rsshub:koa-redis-cache:", "rsshub:path-requested:"),
        )
    bodies = []
    before = hits()
    for index in range(2):
        body, cache_status = fetch_feed(url)
        if index == 1 or not reset:
            require(cache_status == "HIT", "RSSHub がキャッシュ HIT を返していない")
        root = ET.fromstring(body)
        items = root.findall("./channel/item")
        require(bool(items), "記事が空")
        require(
            all(item.findtext("title") and item.findtext("link") for item in items),
            "記事のタイトル・リンクが不足",
        )
        require(
            any(item.findtext("description") for item in items), "本文を持つ記事がない"
        )
        if fixture:
            require(
                len(items) == 1
                and items[0].findtext("title") == "CI 検証記事"
                and items[0].findtext("link") == "https://example.com/ci-item"
                and "検証専用の記事本文" in items[0].findtext("description", ""),
                "CI 固定入力と RSSHub の出力が不一致",
            )
        bodies.append(body)
        if len(bodies) == 1:
            first_ttl = int(redis("TTL", key))
            # 2 回目に再取得・再保存して TTL を更新していないことも検査する。
            time.sleep(2)
    require(bodies[0] == bodies[1], "キャッシュ応答が不一致")
    require(hits() > before, "Redis のヒットが増えていない")
    require(int(redis("EXISTS", key)) == 1, "フィードのキャッシュキーがない")
    require(
        0 < int(redis("TTL", key)) < first_ttl <= 300,
        "キャッシュ TTL が更新されたか範囲外",
    )
    print(
        f"{'CI 固定入力' if fixture else '公開フィード'}: XML・記事 {len(items)} 件・同一応答・RSSHub HIT・Redis ヒット・TTL OK"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--static", action="store_true")
    parser.add_argument("--restart", action="store_true")
    parser.add_argument("--fixture", action="store_true")
    parser.add_argument("--diagnose", action="store_true")
    args = parser.parse_args()
    if args.diagnose:
        diagnose()
        return
    print("検証段階: 設定", flush=True)
    check_config()
    if args.static:
        return
    print("検証段階: 再起動前の稼働状態", flush=True)
    check_runtime()
    print("検証段階: 再起動前のフィードとキャッシュ", flush=True)
    check_feed(args.fixture)
    if args.restart:
        print("検証段階: コンテナ再起動", flush=True)
        compose("restart")
        for _ in range(60):
            statuses = compose("ps", "--format", "{{.Health}}").splitlines()
            if len(statuses) == 2 and all(status == "healthy" for status in statuses):
                break
            time.sleep(2)
        else:
            raise RuntimeError("再起動後 120 秒以内に healthy にならなかった")
        print("検証段階: 再起動後の稼働状態", flush=True)
        check_runtime()
        print("検証段階: 再起動後のフィードとキャッシュ", flush=True)
        check_feed(args.fixture, reset=False)
        print("このプロジェクトの再起動後: OK")


if __name__ == "__main__":
    main()
