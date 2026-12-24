"""Stops keys, passwords and private files from being published. Also looks inside zip and wheel files."""
import io
import re
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
KEYS = re.compile(rb"nvapi-[\w-]{40,}|sk-(?:proj-|ant-)?[A-Za-z0-9_-]{40,}|AIza[\w-]{35}|gh[pousr]_[A-Za-z0-9]{36}|github_pat_\w{60,}|AKIA[0-9A-Z]{16}|"
                  rb"xox[bp]-\d+-[\w-]{20,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----\s+[A-Za-z0-9+/]{40}")
FILES = re.compile(r"(^|/)(\.env|NVIDIA-API-KEY\.txt|GOOGLE-ACCOUNT\.txt|ACCESS-CODE\.txt|CLOUDFLARE-TOKEN\.txt|VAPID\.json|credentials\.toml|id_rsa|id_ed25519)$", re.I)


def look(name: str, data: bytes) -> list[str]:
    bad = [f"{name}: looks like a key ({m.group(0)[:6].decode('ascii', 'replace')}...)" for m in KEYS.finditer(data)]
    if FILES.search(name):
        bad.append(f"{name}: a private file")
    if name.endswith((".zip", ".whl")):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for n in z.namelist():
                bad += look(f"{name} > {n}", z.read(n)) if not n.endswith("/") else []
    return bad


def main() -> int:
    bad = []
    for f in REPO.rglob("*"):
        rel = f.relative_to(REPO)
        if f.is_file() and rel.parts[0] not in (".git", ".build"):
            bad += look(rel.as_posix(), f.read_bytes())
    print("\n".join(bad) or "No keys or private files found.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
