from __future__ import annotations

import os
from pathlib import Path

import PyInstaller.__main__


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    static_src = root / "src" / "katopsis" / "ui" / "static"
    entry = root / "scripts" / "pyinstaller_entry.py"
    sep = os.pathsep

    args = [
        str(entry),
        "--name=katopsis",
        "--onefile",
        "--clean",
        "--noconfirm",
        f"--paths={root / 'src'}",
        f"--add-data={static_src}{sep}katopsis/ui/static",
        "--collect-submodules=katopsis",
        "--copy-metadata=katopsis",
    ]
    PyInstaller.__main__.run(args)


if __name__ == "__main__":
    main()
