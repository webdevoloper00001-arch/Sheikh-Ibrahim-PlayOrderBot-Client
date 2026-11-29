"""
Synchronizes app/ -> functions/app/ and bot.py -> functions/bot.py
and verifies 100% SHA256 byte-for-byte parity across all files.
"""

import hashlib
import os
from pathlib import Path
import shutil
import sys

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()

def sync():
    root = Path(__file__).resolve().parent.parent
    app_dir = root / "app"
    func_app_dir = root / "functions" / "app"
    bot_file = root / "bot.py"
    func_bot_file = root / "functions" / "bot.py"

    # Copy bot.py
    shutil.copy2(bot_file, func_bot_file)
    print(f"Copied {bot_file} -> {func_bot_file}")

    # Copy all files from app_dir to func_app_dir
    copied_count = 0
    for src in app_dir.rglob("*"):
        if src.is_file():
            rel = src.relative_to(app_dir)
            dst = func_app_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied_count += 1

    print(f"Copied {copied_count} files from app/ to functions/app/")

    # Verification phase
    mismatches = []
    # Verify bot.py
    if sha256_file(bot_file) != sha256_file(func_bot_file):
        mismatches.append("bot.py != functions/bot.py")

    # Verify all files in app/
    for src in app_dir.rglob("*"):
        if src.is_file():
            rel = src.relative_to(app_dir)
            dst = func_app_dir / rel
            if not dst.exists() or sha256_file(src) != sha256_file(dst):
                mismatches.append(f"app/{rel} != functions/app/{rel}")

    if mismatches:
        print("ERROR: SHA256 Mismatches detected:", file=sys.stderr)
        for m in mismatches:
            print(f"  - {m}", file=sys.stderr)
        sys.exit(1)

    print("SUCCESS: 100% byte-for-byte SHA256 parity confirmed across all files!")

if __name__ == "__main__":
    sync()
