"""外部障害の診断とキャッシュ検証の境界条件を検査する。"""

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "verify", Path(__file__).parents[1] / "scripts/verify.py"
)
verify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify)

XML = b"<rss><channel><item><title>Test</title><link>https://example.com/item</link><description>Body</description></item></channel></rss>"


class VerifyTests(unittest.TestCase):
    def test_isolated_port_changes_configuration_runtime_and_cache_origin(self):
        config = {
            "services": {
                "rsshub": {
                    "image": "example@sha256:abc",
                    "restart": "unless-stopped",
                    "ports": [
                        {"host_ip": "127.0.0.1", "published": "1201", "target": 1200}
                    ],
                    "environment": {
                        "CACHE_TYPE": "redis",
                        "REDIS_URL": "redis://redis:6379/",
                    },
                },
                "redis": {"image": "example@sha256:abc", "restart": "unless-stopped"},
            }
        }
        with (
            patch.object(verify, "PORT", "1201"),
            patch.object(
                verify, "compose", side_effect=lambda *args: json.dumps(config)
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            verify.check_config()
            config["services"]["rsshub"]["ports"][0]["host_ip"] = "0.0.0.0"
            with self.assertRaisesRegex(RuntimeError, "公開範囲"):
                verify.check_config()
        default_key = verify.cache_key("/ci-fixture/news")
        with patch.object(verify, "BASE_URL", "http://127.0.0.1:1201"):
            self.assertNotEqual(default_key, verify.cache_key("/ci-fixture/news"))

    def test_real_child_stderr_is_hidden_and_command_failure_is_preserved(self):
        marker = "NON_SECRET_CHILD_STDERR_MARKER"
        with tempfile.TemporaryDirectory() as directory:
            docker = Path(directory) / "docker"
            docker.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                f"print({marker!r}, file=sys.stderr)\n"
                "mode = os.environ['VERIFY_TEST_MODE']\n"
                "if mode == 'compose-failure' or (mode == 'inspect-failure' and sys.argv[1] == 'inspect'):\n"
                "    sys.exit(17)\n"
                "if sys.argv[1] == 'compose':\n"
                "    print('fixture-container')\n"
                "else:\n"
                "    print(json.dumps([{'State': {'Status': 'running', 'Health': {'Status': 'healthy'}, 'ExitCode': 0, 'OOMKilled': False}, 'RestartCount': 0}]))\n",
                encoding="utf-8",
            )
            docker.chmod(0o755)
            for mode, option in (
                ("success", "--diagnose"),
                ("compose-failure", "--diagnose"),
                ("inspect-failure", "--diagnose"),
                ("compose-failure", "--static"),
            ):
                with self.subTest(mode=mode, option=option):
                    env = {
                        **os.environ,
                        "PATH": directory + os.pathsep + os.environ["PATH"],
                        "VERIFY_TEST_MODE": mode,
                    }
                    result = subprocess.run(
                        [sys.executable, str(SPEC.origin), option],
                        capture_output=True,
                        text=True,
                        env=env,
                    )
                    self.assertNotIn(marker, result.stdout)
                    self.assertNotIn(marker, result.stderr)
                    if option == "--static":
                        self.assertNotEqual(result.returncode, 0)
                    else:
                        self.assertEqual(result.returncode, 0)
                        if mode == "success":
                            self.assertIn('"health": "healthy"', result.stdout)
                        else:
                            self.assertIn("状態の取得失敗", result.stdout)

    def test_diagnostic_omits_environment_labels_and_raw_health_logs(self):
        state = [
            {
                "State": {
                    "Status": "running",
                    "ExitCode": 0,
                    "OOMKilled": False,
                    "Health": {
                        "Status": "unhealthy",
                        "Log": [{"Output": "secret-health-log"}],
                    },
                },
                "RestartCount": 2,
                "Config": {
                    "Env": ["TOKEN=secret-env"],
                    "Labels": {"secret-label": "secret-value"},
                },
            }
        ]
        output = io.StringIO()
        with (
            patch.object(verify, "compose", return_value="container-id"),
            patch.object(
                verify.subprocess, "check_output", return_value=json.dumps(state)
            ),
            contextlib.redirect_stdout(output),
        ):
            verify.diagnose()
        self.assertNotIn("secret", output.getvalue())
        self.assertEqual(
            json.loads(output.getvalue().splitlines()[0]),
            {
                "service": "rsshub",
                "status": "running",
                "health": "unhealthy",
                "exit_code": 0,
                "oom_killed": False,
                "restart_count": 2,
            },
        )

    def test_http_error_diagnostic_never_copies_secret_body_or_headers(self):
        error = urllib.error.HTTPError(
            "http://127.0.0.1:1200/example?key=secret-url",
            503,
            "secret-reason",
            {"X-Secret": "secret-header"},
            io.BytesIO(b"API rate limit exceeded secret-body"),
        )
        with patch.object(verify.HTTP, "open", side_effect=error):
            with self.assertRaises(RuntimeError) as caught:
                verify.fetch_feed("http://127.0.0.1:1200/example")
        self.assertEqual(
            str(caught.exception), "フィード取得失敗: HTTP 503, rate-limit 表記=True"
        )

    def run_feed(self, responses, reset=True):
        key = verify.cache_key("/github/issue/DIYgod/RSSHub")
        calls = []
        ttl = 1

        def redis(*args):
            nonlocal ttl
            calls.append(args)
            if args[0] == "DEL":
                ttl = 300
                return "3"
            if args[0] == "TTL":
                value = ttl
                ttl -= 2
                return str(value)
            if args[0] == "EXISTS":
                return "1"
            raise AssertionError(args)

        with (
            patch.object(verify, "redis", side_effect=redis),
            patch.object(verify, "hits", side_effect=[10, 12]),
            patch.object(verify, "fetch_feed", side_effect=responses),
            patch.object(verify.time, "sleep"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            verify.check_feed(reset=reset)
        return key, calls

    def test_existing_one_second_ttl_is_reset_for_only_the_sample(self):
        key, calls = self.run_feed([(XML, None), (XML, "HIT")])
        self.assertEqual(
            calls[0],
            (
                "DEL",
                key,
                "rsshub:cacheTtl:" + key,
                key.replace("koa-redis-cache", "path-requested"),
            ),
        )
        self.assertFalse(any("FLUSH" in str(call) for call in calls))

    def test_redis_hits_alone_do_not_pass_without_rsshub_cache_hit(self):
        with self.assertRaisesRegex(RuntimeError, "キャッシュ HIT"):
            self.run_feed([(XML, None), (XML, None)])

    def test_restart_requires_persisted_cache_on_first_request(self):
        with self.assertRaisesRegex(RuntimeError, "キャッシュ HIT"):
            self.run_feed([(XML, None)], reset=False)


if __name__ == "__main__":
    unittest.main()
