"""稼働中の通常構成から隔離して、実コンテナを検証する。"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    env = {
        **os.environ,
        "COMPOSE_FILE": "compose.yaml:compose.ci.yaml",
        "COMPOSE_PROJECT_NAME": "rsshub-ci",
        "RSSHUB_PORT": "1201",
    }

    def run(*args, **kwargs):
        # Docker の警告に設定値を含む場合も、生の stderr を表示しない。
        if not kwargs.get("capture_output"):
            kwargs["stderr"] = subprocess.PIPE
        return subprocess.run(args, cwd=ROOT, env=env, check=True, **kwargs)

    # 既存のキャッシュやネットワークも再利用・撤去しない。
    checks = [
        ("docker", "compose", "ps", "--all", "--quiet"),
        (
            "docker",
            "volume",
            "ls",
            "--filter",
            "label=com.docker.compose.project=rsshub-ci",
            "--quiet",
        ),
        (
            "docker",
            "network",
            "ls",
            "--filter",
            "label=com.docker.compose.project=rsshub-ci",
            "--quiet",
        ),
    ]
    for command in checks:
        existing = run(*command, capture_output=True, text=True)
        if existing.stdout.strip():
            raise RuntimeError("rsshub-ci が既に存在するため検証を開始しない")
    try:
        run("docker", "compose", "up", "-d", "--wait", "--wait-timeout", "120")
        run(sys.executable, "scripts/verify.py", "--fixture", "--restart")
    except subprocess.CalledProcessError:
        run(sys.executable, "scripts/verify.py", "--diagnose")
        raise
    finally:
        run("docker", "compose", "down", "--volumes")


if __name__ == "__main__":
    main()
