"""Compose の診断がフック経由で公開されないことを実コマンドで検査する。"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class HookTests(unittest.TestCase):
    def test_invalid_dotenv_port_fails_hook_without_exposing_diagnostic(self):
        marker = "NON_SECRET_INVALID_PORT_MARKER"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "scripts").mkdir()
            for name in ("compose.yaml", "scripts/verify.py"):
                shutil.copyfile(ROOT / name, root / name)
            # 本物の設定から Compose のブロックを取り、他のフックの副作用を隔離する。
            section = re.search(
                r"(?ms)^    compose:\n.*?(?=^    \S|\Z)",
                (ROOT / "lefthook.yml").read_text(),
            ).group()
            (root / "lefthook.yml").write_text("pre-commit:\n  commands:\n" + section)
            (root / ".env").write_text(f"RSSHUB_PORT={marker}\n", encoding="utf-8")
            # 呼び出し元の個人設定を使わず、隔離した .env の不正値だけを検証する。
            env = {
                key: value
                for key, value in os.environ.items()
                if not key.startswith(("COMPOSE_", "RSSHUB_", "GIT_", "LEFTHOOK_"))
            }
            subprocess.run(
                ["git", "init", "--quiet"],
                cwd=root,
                env=env,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            raw = subprocess.run(
                ["docker", "compose", "config", "--quiet"],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(raw.returncode, 0)
            # 診断が実際にマーカーを含む条件を先に確認し、非露出の偽陽性を防ぐ。
            self.assertTrue(marker in raw.stderr, "隔離した診断にマーカーがない")
            hook = subprocess.run(
                ["lefthook", "run", "pre-commit", "--force"],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(hook.returncode, 0)
            self.assertTrue(
                "compose ❯" in hook.stdout + hook.stderr, "対象フックが実行されていない"
            )
            self.assertTrue(
                marker not in hook.stdout + hook.stderr, "フックが診断を公開した"
            )


if __name__ == "__main__":
    unittest.main()
