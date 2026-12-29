"""Package Decky Discord Integration into a Decky Loader installable .zip."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_FOLDER_NAME = "decky-discord-integration"
RELEASES_DIR = ROOT / "releases"
OUT_ZIP = RELEASES_DIR / "Decky Discord Integration.zip"
OUT_SHA256 = RELEASES_DIR / "Decky Discord Integration.zip.sha256"

INCLUDE_FILES = [
    "plugin.json",
    "package.json",
    "main.py",
    "README.md",
    "SECURITY.md",
    "LICENSE",
]

INCLUDE_DIRS = [
    "dist",
    "py_modules",
    "assets",
    "docs",
]


def main() -> None:
    dist_index = ROOT / "dist" / "index.js"
    if not dist_index.exists():
        raise SystemExit(
            f"Missing built frontend bundle {dist_index}. Run `npm run build` first."
        )

    RELEASES_DIR.mkdir(parents=True, exist_ok=True)
    if OUT_ZIP.exists():
        OUT_ZIP.unlink()

    file_count = 0
    with zipfile.ZipFile(OUT_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in INCLUDE_FILES:
            src = ROOT / rel
            if src.is_file():
                zf.write(src, f"{PLUGIN_FOLDER_NAME}/{rel}")
                file_count += 1

        for rel_dir in INCLUDE_DIRS:
            base = ROOT / rel_dir
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*")):
                if not path.is_file():
                    continue
                if "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo"):
                    continue
                arcname = f"{PLUGIN_FOLDER_NAME}/{path.relative_to(ROOT).as_posix()}"
                zf.write(path, arcname)
                file_count += 1

    size_kb = os.path.getsize(OUT_ZIP) / 1024.0
    sha256_hex = hashlib.sha256(OUT_ZIP.read_bytes()).hexdigest().lower()
    OUT_SHA256.write_text(f"{sha256_hex}  {OUT_ZIP.name}\n", encoding="utf-8")
    print(f"Created {OUT_ZIP} ({file_count} files, {size_kb:.1f} KiB)")
    print(f"Created {OUT_SHA256} (sha256={sha256_hex})")


if __name__ == "__main__":
    main()
