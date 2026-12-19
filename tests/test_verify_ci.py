"""隔離した検証だけを所有し、失敗時にも撤去する境界を検査する。"""

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "verify_ci", Path(__file__).parents[1] / "scripts/verify_ci.py"
)
verify_ci = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify_ci)


class VerifyCITests(unittest.TestCase):
    def test_real_docker_failure_hides_stderr_and_still_removes_owned_resources(self):
        marker = "NON_SECRET_DOCKER_DIAGNOSTIC_MARKER"
        with tempfile.TemporaryDirectory() as directory:
            docker = Path(directory) / "docker"
            calls = Path(directory) / "calls"
            docker.write_text(
                f"#!{sys.executable}\n"
                "import os, sys\n"
                f"print({marker!r}, file=sys.stderr)\n"
                "with open(os.environ['VERIFY_CI_CALLS'], 'a') as output:\n"
                "    output.write(' '.join(sys.argv[1:]) + '\\n')\n"
                "if sys.argv[1:3] == ['compose', 'up']:\n"
                "    sys.exit(17)\n",
                encoding="utf-8",
            )
            docker.chmod(0o755)
            result = subprocess.run(
                [sys.executable, str(SPEC.origin)],
                env={
                    **os.environ,
                    "PATH": directory + os.pathsep + os.environ["PATH"],
                    "VERIFY_CI_CALLS": str(calls),
                },
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(marker, result.stdout + result.stderr)
            self.assertIn("compose down --volumes", calls.read_text())

    def test_existing_project_resources_are_never_started_or_removed(self):
        for occupied in range(3):
            with self.subTest(occupied=occupied):
                responses = [
                    subprocess.CompletedProcess([], 0, "") for _ in range(occupied)
                ]
                responses.append(subprocess.CompletedProcess([], 0, "existing"))
                with patch.object(
                    verify_ci.subprocess, "run", side_effect=responses
                ) as run:
                    with self.assertRaisesRegex(RuntimeError, "既に存在"):
                        verify_ci.main()
                self.assertEqual(run.call_count, occupied + 1)

    def test_failure_is_diagnosed_cleaned_and_propagated_in_isolated_environment(self):
        calls = []

        def run(args, **kwargs):
            calls.append(args)
            env = kwargs["env"]
            self.assertEqual(env["COMPOSE_PROJECT_NAME"], "rsshub-ci")
            self.assertEqual(env["RSSHUB_PORT"], "1201")
            self.assertEqual(env["COMPOSE_FILE"], "compose.yaml:compose.ci.yaml")
            if "--restart" in args:
                raise subprocess.CalledProcessError(17, args)
            return subprocess.CompletedProcess(args, 0, "")

        with patch.object(verify_ci.subprocess, "run", side_effect=run):
            with self.assertRaises(subprocess.CalledProcessError):
                verify_ci.main()
        self.assertIn("--diagnose", calls[-2])
        self.assertEqual(calls[-1], ("docker", "compose", "down", "--volumes"))


if __name__ == "__main__":
    unittest.main()
