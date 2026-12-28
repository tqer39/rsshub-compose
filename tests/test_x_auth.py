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
    def run_up(self, fail_at=None, empty_at=None):
        calls = []

        def run(args, **kwargs):
            name = Path(args[0]).name
            calls.append((name, args, kwargs))
            output = {"security": ACCOUNT + "\n", "op": TOKEN}.get(name, "")
            return subprocess.CompletedProcess(
                args,
                17 if name == fail_at else 0,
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
        self.assertEqual(self.run_up(fail_at="docker")[0], 1)

    def test_compose_overlay_disables_redis_persistence(self):
        result = subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                "compose.yaml",
                "-f",
                "compose.x.yaml",
                "config",
                "--format",
                "json",
            ],
            cwd=ROOT,
            env={**x_auth.os.environ, "TWITTER_AUTH_TOKEN": "fake"},
            capture_output=True,
            text=True,
            check=True,
        )
        services = json.loads(result.stdout)["services"]
        self.assertEqual(
            services["rsshub"]["environment"]["TWITTER_AUTH_TOKEN"], "fake"
        )
        self.assertEqual(services["rsshub"]["ports"][0]["host_ip"], "127.0.0.1")
        redis = services["redis"]
        self.assertFalse(redis.get("volumes"))
        self.assertEqual(redis["tmpfs"], ["/data"])
        self.assertEqual(redis["command"][1:5], ["--save", "", "--appendonly", "no"])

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

    def test_feed_failure_is_classified_once_without_body(self):
        for text, expected in (
            ("<p>Error: Twitter API error: 403</p>" + TOKEN, "Twitter API error: 403"),
            (TOKEN, "未分類"),
        ):
            error = urllib.error.HTTPError(
                "http://example.com", 503, "", {}, io.BytesIO(text.encode())
            )
            with (
                self.subTest(expected=expected),
                patch.object(x_auth.HTTP, "open", side_effect=error) as opened,
                self.assertRaises(RuntimeError) as raised,
            ):
                x_auth.verify_feed()
            self.assertIn(expected, str(raised.exception))
            self.assertNotIn(TOKEN, str(raised.exception))
            self.assertEqual(opened.call_count, 1)


if __name__ == "__main__":
    unittest.main()
