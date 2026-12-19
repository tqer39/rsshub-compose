"""診断に設定値を転記せず、固定した検査の成否だけを返す。"""

import subprocess
import sys

COMMANDS = {
    "actions": ["zizmor", "--offline", "--strict-collection", ".github/workflows"],
    "secrets": [
        "betterleaks",
        "dir",
        "--no-banner",
        "--redact",
        "--unsafe-auto-load-config",
        ".",
    ],
}

if __name__ == "__main__":
    command = COMMANDS[sys.argv[1]]
    result = subprocess.run(
        command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
    )
    print(
        "検査: OK"
        if result.returncode == 0
        else "検査: 失敗（詳細は非公開の端末で確認）"
    )
    sys.exit(result.returncode)
