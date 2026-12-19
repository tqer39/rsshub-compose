#!/usr/bin/env python3
"""公開サンプルだけで稼働を検証する。応答やキャッシュ内容は保存しない。"""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time
import urllib.request
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def compose(*args):
    return subprocess.check_output(
        ["docker", "compose", *args], text=True, cwd=ROOT
    ).strip()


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
    require(len(ports) == 1 and ports[0].get("host_ip") == "127.0.0.1"
            and str(ports[0]["published"]) == "1200" and ports[0]["target"] == 1200,
            "RSSHub の公開範囲が不正")
    require(not services["redis"].get("ports"), "Redis が公開されている")
    env = services["rsshub"].get("environment", {})
    require(env.get("CACHE_TYPE") == "redis" and env.get("REDIS_URL") == "redis://redis:6379/",
            "Redis キャッシュ設定が不正")
    print("設定・構文: OK")


def check_runtime():
    for name in ("rsshub", "redis"):
        cid = compose("ps", "-q", name)
        require(bool(cid), f"{name} が未起動")
        state = json.loads(subprocess.check_output(["docker", "inspect", cid], text=True))[0]
        require(state["State"].get("Health", {}).get("Status") == "healthy", f"{name} が unhealthy")
        require(state["HostConfig"]["RestartPolicy"]["Name"] == "unless-stopped", "再起動設定不一致")
        bindings = state["HostConfig"].get("PortBindings") or {}
        if name == "rsshub":
            require(bindings == {"1200/tcp": [{"HostIp": "127.0.0.1", "HostPort": "1200"}]}, "実際の公開範囲が不正")
        else:
            require(not bindings, "Redis の実ポートが公開されている")
        image = json.loads(subprocess.check_output(["docker", "image", "inspect", state["Image"]], text=True))[0]
        host_arch = subprocess.check_output(["docker", "info", "--format", "{{.Architecture}}"], text=True).strip()
        expected_arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(host_arch, host_arch)
        require(image["Architecture"] == expected_arch, "ホストとイメージのアーキテクチャが不一致")
        print(f"{name}: healthy, {image['Architecture']}, 公開設定 OK")
    with HTTP.open("http://127.0.0.1:1200/healthz", timeout=15) as response:
        require(response.status == 200, "healthz 失敗")


def hits():
    return int(next(line.split(":")[1] for line in redis("INFO", "stats").splitlines()
                    if line.startswith("keyspace_hits:")))


def check_feed():
    # 個人の収集対象を指定させず、公開プロジェクトのサンプルだけを使う。
    url = "http://127.0.0.1:1200/github/issue/DIYgod/RSSHub"
    parts = ["/github/issue/DIYgod/RSSHub", "rss", "", "", False, False,
             "http://127.0.0.1:1200", "", ""]
    digest = hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()
    key = "rsshub:koa-redis-cache:" + digest
    bodies = []
    before = hits()
    for _ in range(2):
        with HTTP.open(url, timeout=90) as response:
            require("xml" in response.headers.get("Content-Type", ""), "XML ではない")
            body = response.read()
        root = ET.fromstring(body)
        items = root.findall("./channel/item")
        require(bool(items), "記事が空")
        require(all(item.findtext("title") and item.findtext("link") for item in items),
                "記事のタイトル・リンクが不足")
        require(any(item.findtext("description") for item in items), "本文を持つ記事がない")
        bodies.append(body)
        if len(bodies) == 1:
            first_ttl = int(redis("TTL", key))
            # 2 回目に再取得・再保存して TTL を更新していないことも検査する。
            time.sleep(2)
    require(bodies[0] == bodies[1], "キャッシュ応答が不一致")
    require(hits() > before, "Redis のヒットが増えていない")
    require(int(redis("EXISTS", key)) == 1, "フィードのキャッシュキーがない")
    require(0 < int(redis("TTL", key)) < first_ttl <= 300, "キャッシュ TTL が更新されたか範囲外")
    print(f"公開フィード: XML・記事 {len(items)} 件・同一応答・Redis ヒット・TTL OK")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--static", action="store_true")
    parser.add_argument("--restart", action="store_true")
    args = parser.parse_args()
    check_config()
    if args.static:
        return
    check_runtime()
    check_feed()
    if args.restart:
        compose("restart")
        for _ in range(60):
            statuses = compose("ps", "--format", "{{.Health}}").splitlines()
            if len(statuses) == 2 and all(status == "healthy" for status in statuses):
                break
            time.sleep(2)
        else:
            raise RuntimeError("再起動後 120 秒以内に healthy にならなかった")
        check_runtime()
        check_feed()
        print("このプロジェクトの再起動後: OK")


if __name__ == "__main__":
    main()
