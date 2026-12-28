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
# 応答本文の一部も転記しない。固定版 RSSHub の既知の表記を、固定の診断文に置き換える。
# 上から順に照合するため、対処が変わる認証・制限のエラーを先に置く。
DIAGNOSES = (
    (r"Twitter API error: 401(?!\d)", "X が認証を拒否（401）"),
    (r"Twitter API error: 403(?!\d)", "X がアクセスを拒否（403）"),
    (
        # 32 は認証失敗、64 は凍結、326 はロック。
        r"Twitter API (?:error|user lookup failed) "
        r"\((?:codes?: )?(?:\d+, )*(?:32|64|326)(?:, \d+)*\)",
        "X の認証エラーかアカウントの制限",
    ),
    (r"Twitter authentication cookie is not valid", "X の認証 Cookie が無効"),
    (r"No valid Twitter token found", "使える X の認証情報がない"),
    (r"Twitter API is not configured", "X の認証情報が未設定"),
    (
        r"Twitter API error: 429(?!\d)|Twitter API rate limit exceeded",
        "X の取得回数の制限",
    ),
    (r"Twitter API user lookup failed", "X のユーザー情報の取得エラー"),
    (r"Twitter API returned", "X の応答が不完全"),
    (r"Twitter API error", "X API のその他のエラー"),
)


def diagnose(text):
    for pattern, message in DIAGNOSES:
        if re.search(pattern, text):
            return message
    return "未分類（詳細は非表示）"


COMPOSE = ["docker", "compose", "-f", "compose.yaml", "-f", "compose.x.yaml"]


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
    try:
        run(
            "RSSHub の起動",
            [*COMPOSE, "up", "-d", "--wait", "--wait-timeout", "120"],
            {**base, "TWITTER_AUTH_TOKEN": token},
        )
    except (RuntimeError, KeyboardInterrupt) as error:
        # 失敗したコンテナの設定にもトークンが残るため、コンテナごと撤去する。
        reason = str(error) or "RSSHub の起動: 中断"
        try:
            run("後片付け", [*COMPOSE, "down"], base)
        except RuntimeError as cleanup:
            raise RuntimeError(
                f"{reason}。{cleanup}。トークンを持つコンテナが残っている可能性がある。"
                "mise run down を実行すること"
            ) from None
        raise RuntimeError(f"{reason}。コンテナは撤去済み") from None
    print("X の認証付き起動: OK")


def verify_feed():
    """1 回だけ取得する。失敗しても再試行しない。"""
    try:
        with HTTP.open(BASE_URL + FEED_PATH, timeout=90) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        with error:
            text = error.read(1024 * 1024).decode("utf-8", "replace")
        raise RuntimeError(
            f"X のフィード取得失敗: HTTP {error.code}, {diagnose(text)}"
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
