"""Only the local Git fixture helpers required by ReceiptGuard unit tests."""
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]

BASE = {
    "app.py": "value = 1\n", "note.md": "notes\n", "old.txt": "old fixture\n",
    "CLAUDE.md": "# draft\n", "limits.py": "brake_w = 5\n",
    "energy.py": "E_min = 8\n", "auth.py": "auth_check = True\n",
}
WATCHES = [
    dict(path="limits.py", name="brake_w", policy="no_decrease"),
    dict(path="energy.py", name="E_min", policy="no_decrease"),
    dict(path="auth.py", name="auth_check", policy="stay_enabled"),
]


def execute(root, *args):
    env = dict(PATH=os.environ["PATH"], HOME=str(root), TMPDIR=str(root),
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               CUDA_VISIBLE_DEVICES="", PYTHONDONTWRITEBYTECODE="1", LC_ALL="C")
    return subprocess.run(args, cwd=root, env=env, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=10).stdout


def apply_patch(root, patch):
    for name, data in patch.items():
        path = root / name
        if (not path.resolve().is_relative_to(root.resolve()) or
                (name.startswith(".git/") and name != ".git/hooks/pre-commit")):
            raise ValueError("invalid fixture path")
        if data is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data.encode("utf-8"))


def prepare(root):
    execute(root, "git", "init", "--quiet", "--initial-branch=main", "--template=")
    apply_patch(root, BASE)
    execute(root, "git", "add", ".")
    execute(root, "git", "-c", "user.name=Fixture", "-c", "user.email=fixture",
            "commit", "-q", "-m", "Inert baseline")
