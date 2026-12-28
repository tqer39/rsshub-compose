"""X の認証情報が引数・出力・設定・Redis の永続化に残らないことを検査する。"""

import contextlib
import io
import json
import subprocess
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import x_auth  # noqa: E402

ACCOUNT = "FAKE_SERVICE_ACCOUNT_MARKER"
TOKEN = "FAKE_X_VALUE_MARKER"


class XAuthTests(unittest.TestCase):
    def run_up(self, fail_at=None, empty_at=None, interrupt=False, down_fails=False):
        calls = []

        def run(args, **kwargs):
            name = Path(args[0]).name
            calls.append((name, args, kwargs))
            if interrupt and "up" in args:
                raise KeyboardInterrupt
            failed = name == fail_at and ("down" not in args or down_fails)
            output = {"security": ACCOUNT + "\n", "op": TOKEN}.get(name, "")
            return subprocess.CompletedProcess(
                args,
                17 if failed else 0,
                "" if name == empty_at else output,
                TOKEN + ACCOUNT,
            )

        output = io.StringIO()
        code = 0
        with (
            patch.object(x_auth.subprocess, "run", side_effect=run),
            patch.object(sys, "argv", ["x_auth.py", "up"]),
            patch.dict("os.environ", {"OP_CONNECT_TOKEN": "other"}),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(output),
        ):
            try:
                x_auth.main()
            except SystemExit as error:
                code = error.code
        for _, args, kwargs in calls:
            self.assertNotIn(TOKEN, " ".join(args))
            self.assertNotIn(ACCOUNT, " ".join(args))
            self.assertTrue(kwargs["capture_output"])
            self.assertNotIn("OP_CONNECT_TOKEN", kwargs["env"])
        self.assertNotIn(TOKEN, output.getvalue())
        self.assertNotIn(ACCOUNT, output.getvalue())
        self.output = output.getvalue()
        return code, calls

    def test_each_secret_reaches_only_the_process_that_needs_it(self):
        code, calls = self.run_up()
        self.assertEqual(code, 0)
        self.assertEqual([call[0] for call in calls], ["security", "op", "docker"])
        self.assertNotIn(ACCOUNT, calls[0][2]["env"].values())
        self.assertEqual(calls[1][2]["env"]["OP_SERVICE_ACCOUNT_TOKEN"], ACCOUNT)
        self.assertEqual(calls[2][2]["env"]["TWITTER_AUTH_TOKEN"], TOKEN)
        self.assertNotIn(ACCOUNT, calls[2][2]["env"].values())

    def test_failure_or_empty_value_stops_before_docker_without_output(self):
        for options in (
            {"fail_at": "security"},
            {"empty_at": "security"},
            {"fail_at": "op"},
            {"empty_at": "op"},
        ):
            with self.subTest(options=options):
                code, calls = self.run_up(**options)
                self.assertEqual(code, 1)
                self.assertNotIn("docker", [call[0] for call in calls])

    def test_failed_or_interrupted_start_removes_containers_without_token(self):
        for options, message in (
            ({"fail_at": "docker"}, "コンテナは撤去済み"),
            ({"interrupt": True}, "コンテナは撤去済み"),
            ({"fail_at": "docker", "down_fails": True}, "mise run down"),
        ):
            with self.subTest(options=options):
                code, calls = self.run_up(**options)
                self.assertEqual(code, 1)
                self.assertIn(message, self.output)
                _, args, kwargs = calls[-1]
                # 通常構成のキャッシュを消さないよう、ボリュームは残す。
                self.assertEqual(args, [*x_auth.COMPOSE, "down"])
                self.assertNotIn("TWITTER_AUTH_TOKEN", kwargs["env"])

    def test_compose_overlay_keeps_redis_in_memory_and_unreachable(self):
        result = subprocess.run(
            [*x_auth.COMPOSE, "config", "--format", "json"],
            cwd=ROOT,
            env={**x_auth.os.environ, "TWITTER_AUTH_TOKEN": "fake"},
            capture_output=True,
            text=True,
            check=True,
        )
        config = json.loads(result.stdout)
        rsshub, redis = config["services"]["rsshub"], config["services"]["redis"]
        self.assertEqual(rsshub["environment"]["TWITTER_AUTH_TOKEN"], "fake")
        self.assertEqual(rsshub["ports"][0]["host_ip"], "127.0.0.1")
        command = redis["command"]
        options = dict(zip(command[1::2], command[2::2], strict=True))
        self.assertEqual(options["--save"], "")
        self.assertEqual(options["--appendonly"], "no")
        self.assertEqual(options["--bind"], "127.0.0.1")
        self.assertEqual(options["--unixsocket"], rsshub["environment"]["REDIS_URL"])
        self.assertEqual(redis["tmpfs"], ["/data"])
        # 永続化用のボリュームは付けず、共有するのは tmpfs のソケットだけにする。
        self.assertEqual([v["source"] for v in redis["volumes"]], ["redis-socket"])
        self.assertEqual(
            config["volumes"]["redis-socket"]["driver_opts"]["type"], "tmpfs"
        )

    def test_feed_reports_only_count_and_latest_date(self):
        body = (
            b"<rss><channel>"
            b"<item><title>PRIVATE</title><pubDate>Tue, 01 Dec 2026 00:00:00 GMT</pubDate></item>"
            b"<item><title>PRIVATE</title><pubDate>Wed, 02 Dec 2026 00:00:00 GMT</pubDate></item>"
            b"</channel></rss>"
        )
        output = io.StringIO()
        with (
            patch.object(x_auth.HTTP, "open", return_value=io.BytesIO(body)),
            contextlib.redirect_stdout(output),
        ):
            x_auth.verify_feed()
        self.assertEqual(
            output.getvalue().strip(),
            "X のフィード: 2 件、最新投稿 2026-12-02T00:00:00+00:00",
        )

    def test_feed_failure_prints_only_fixed_diagnosis_once(self):
        for text, expected in (
            ("Twitter API error: 401", "X が認証を拒否（401）"),
            (f"Twitter API error: 403 {TOKEN}", "X がアクセスを拒否（403）"),
            ("Twitter API error: 429", "X の取得回数の制限"),
            (f"Twitter API error ({TOKEN})", "X API のその他のエラー"),
            ("Twitter API error (88, 326)", "X の認証エラーかアカウントの制限"),
            (
                "Twitter API user lookup failed (codes: 64)",
                "X の認証エラーかアカウントの制限",
            ),
            (
                "Twitter API user lookup failed (code: 987654321)",
                "X のユーザー情報の取得エラー",
            ),
            (f"Twitter API returned {TOKEN}", "X の応答が不完全"),
            ("Twitter API returned fakevaluemarker", "X の応答が不完全"),
            (TOKEN, "未分類（詳細は非表示）"),
        ):
            error = urllib.error.HTTPError(
                "http://example.com", 503, "", {}, io.BytesIO(text.encode())
            )
            stdout, stderr = io.StringIO(), io.StringIO()
            with (
                self.subTest(text=text),
                patch.object(x_auth.HTTP, "open", side_effect=error) as opened,
                patch.object(sys, "argv", ["x_auth.py", "verify"]),
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                with self.assertRaises(SystemExit) as raised:
                    x_auth.main()
                self.assertEqual(raised.exception.code, 1)
                self.assertEqual(stdout.getvalue(), "")
                # 全文一致で、本文由来の値が混ざらないことまで検査する。
                self.assertEqual(
                    stderr.getvalue(),
                    f"X のフィード取得失敗: HTTP 503, {expected}\n",
                )
                self.assertEqual(opened.call_count, 1)


if __name__ == "__main__":
    unittest.main()
