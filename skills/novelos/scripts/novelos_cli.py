"""Zero-dependency CLI wrapper that forwards to NovelOS v2's direct-SQLite CLI."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def _find_python(repo_root: Path) -> str:
    win_venv = repo_root / ".venv" / "Scripts" / "python.exe"
    if win_venv.exists():
        return str(win_venv)
    posix_venv = repo_root / ".venv" / "bin" / "python"
    if posix_venv.exists():
        return str(posix_venv)
    return sys.executable


def main() -> int:
    repo_root = Path(__file__).resolve().parents[3]
    py = _find_python(repo_root)
    cmd = [py, "-m", "novelos", *sys.argv[1:]]
    proc = subprocess.run(cmd, cwd=str(repo_root))
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
