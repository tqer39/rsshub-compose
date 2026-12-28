#!/usr/bin/env python3
"""X の認証付きで RSSHub を起動・確認する。秘密と子プロセスの生出力は表示しない。"""

import argparse
import os
import re
import subprocess
import sys
import urllib.error
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from verify import BASE_URL, HTTP, ROOT

OP_REFERENCE = "op://rsshub-secrets/TWITTER_AUTH_TOKEN/credential"
# count は未ログインの公開ページでは使えないため、必ず認証経路を通る。
FEED_PATH = "/twitter/user/NASA/count=20"
# 応答本文は転記せず、固定版 RSSHub の既知のエラー表記だけを報告する。
KNOWN_ERRORS = re.compile(
    r"Twitter API error: \d{3}"
    r"|Twitter API error \([\w, ]{1,60}\)"
    r"|Twitter API user lookup failed(?: \(codes?: [\d, ]{1,60}\))?"
    r"|Twitter API rate limit exceeded"
    r"|Twitter API returned [a-z ]{1,60}"
    r"|Twitter authentication cookie is not valid"
    r"|No valid Twitter token found"
    r"|Twitter API is not configured"
)


def run(step, args, env=None):
    try:
        result = subprocess.run(
            args, cwd=ROOT, env=env, capture_output=True, text=True, check=False
        )
    except OSError:
        raise RuntimeError(f"{step}: コマンドを実行できない") from None
    if result.returncode:
        raise RuntimeError(f"{step}: 失敗（終了コード {result.returncode}）")
    return result.stdout


def read_secret(step, args, env=None):
    value = run(step, args, env).strip()
    if not value or len(value.split()) != 1:
        raise RuntimeError(f"{step}: 値が空か形式が不正")
    return value


def up():
    base = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("OP_") and key != "TWITTER_AUTH_TOKEN"
    }
    service_account = read_secret(
        "キーチェーンの読み取り",
        [
            "/usr/bin/security",
            "find-generic-password",
            "-s",
            "rsshub-op",
            "-a",
            "service-account",
            "-w",
        ],
        base,
    )
    token = read_secret(
        "1Password の読み取り",
        ["op", "read", "--no-newline", OP_REFERENCE],
        {**base, "OP_SERVICE_ACCOUNT_TOKEN": service_account},
    )
    run(
        "RSSHub の起動",
        [
            "docker",
            "compose",
            "-f",
            "compose.yaml",
            "-f",
            "compose.x.yaml",
            "up",
            "-d",
            "--wait",
            "--wait-timeout",
            "120",
        ],
        {**base, "TWITTER_AUTH_TOKEN": token},
    )
    print("X の認証付き起動: OK")


def verify_feed():
    """1 回だけ取得する。失敗しても再試行しない。"""
    try:
        with HTTP.open(BASE_URL + FEED_PATH, timeout=90) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        with error:
            text = error.read(1024 * 1024).decode("utf-8", "replace")
        known = KNOWN_ERRORS.search(text)
        raise RuntimeError(
            f"X のフィード取得失敗: HTTP {error.code}, "
            f"{known.group() if known else '未分類（詳細は非表示）'}"
        ) from None
    items = ET.fromstring(body).findall("./channel/item")
    dates = [parsedate_to_datetime(d) for i in items if (d := i.findtext("pubDate"))]
    if not dates:
        raise RuntimeError("X のフィードに日時付きの投稿がない")
    print(f"X のフィード: {len(items)} 件、最新投稿 {max(dates).isoformat()}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("up", "verify"))
    try:
        {"up": up, "verify": verify_feed}[parser.parse_args().action]()
    except (RuntimeError, OSError, ET.ParseError) as error:
        message = str(error) if isinstance(error, RuntimeError) else "接続か解析に失敗"
        print(message, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
