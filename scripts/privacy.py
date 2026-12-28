"""Offline release-tree lint. Report identifiers of rules, never the matched text."""
import getpass
import os
from pathlib import Path
import re
import subprocess

RULES = {
    "home": rb"(?i)(?:/(?:home|Users|root)/[^/\s]+|[a-z]:[\\/]Users[\\/][^\\/\s]+)",
    "workspace": rb"(?i)\blab-20\d{2}\b",
    "email": rb"(?i)\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b",
    "private_key": rb"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "api_token": rb"\b(?:gh[pousr]_[\w]{22,}|github_pat_\w{20,}|sk-[\w-]{20,}|AKIA[A-Z0-9]{16}|xox[baprs]-[\w-]{10,})",
    "assignment": rb"(?i)\b(?:api[_-]?key|password|access[_-]?token|secret)\b[\"']?\s*[:=]\s*[\"']?[\w+/.-]{10,}",
    "authorization": rb"(?i)\bbearer\s+[a-z0-9._-]{12,}",
    "remote_link": rb"(?i)\b(?:https?|ftp|ssh)://",
}
account = getpass.getuser()
if len(account) >= 3 and account not in {"root", "user", "runner", "admin", "developer", "test", "build"}:
    RULES["account"] = rb"(?i)(?<![a-z0-9])" + re.escape(account.encode()) + rb"(?![a-z0-9])"
PATTERNS = {name: re.compile(pattern) for name, pattern in RULES.items()}


def scan(root=Path(".")):
    count, issues = 0, []
    # A checkout may contain interpreter caches after a normal --help invocation.
    # Forbid staging them or the original input mount, even with git add -f.
    if (root / ".git").exists():
        tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).split(b"\0")
        if any(p.startswith((b"inputs_" + b"readonly/")) or b"__pycache__" in p.split(b"/") for p in tracked):
            issues.append("tracked input or bytecode cache")
    for directory, folders, files in os.walk(root, onerror=raise_error):
        here = Path(directory)
        if here == root:
            folders[:] = [n for n in folders if n != ".git"]
        for name in sorted(folders + files):
            path = here / name
            if any(pattern.search(os.fsencode(name)) for pattern in PATTERNS.values()):
                issues.append("sensitive filename")
            if path.is_symlink():
                issues.append("symlink")
            elif here.name == "__pycache__" and name.endswith(".pyc") and path.is_file():
                continue
            elif not path.is_dir():
                count += 1
                if not path.is_file() or path.stat().st_size > 32 * 1024 ** 2:
                    issues.append("unsupported file")
                    continue
                data = path.read_bytes()
                if b"\0" in data:
                    issues.append(f"file #{count} (unexpected binary)")
                # Only the published repository and maintainer contact are public.
                data = re.sub(rb"https" rb"://github\.com/yuezhihuafou/agent\-governor(?![\w./?%-])", b"", data)
                data = re.sub(rb"(?<![\w.+-])sunwangyu25@mails\.ucas\.ac\.cn(?![\w.-])", b"", data)
                for key, pattern in PATTERNS.items():
                    if pattern.search(data):
                        issues.append(f"file #{count} ({key})")
    print(f"Release privacy scan: {len(issues)} hits across {count} files")
    if issues:
        raise ValueError(", ".join(issues))
    return len(issues)


def raise_error(error):
    raise error


if __name__ == "__main__":
    scan()
