"""Smoke test the build in dist/ without opening a window or using real user data."""

import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

from pdfread import __version__


def check(dist: Path):
    if sys.platform == "darwin":
        exe = dist / "pdfread.app/Contents/MacOS/pdfread"
    else:
        exe = dist / "pdfread" / ("pdfread.exe" if sys.platform == "win32" else "pdfread")
    resources = (exe.parent.parent / "Resources" if sys.platform == "darwin"
                 else exe.parent / "_internal")
    for asset in ("webview/js/api.js", "pdfread/CHANGELOG.md", "pdfread/static/index.html"):
        if not (resources / asset).stat().st_size:
            raise RuntimeError(f"Missing packaged resource: {asset}")
    token = secrets.token_hex(16)
    with tempfile.TemporaryDirectory() as folder:
        update = Path(folder) / "update"
        update.mkdir()
        env = dict(os.environ, PDFREAD_CACHE_DIR=folder, PDFREAD_CONFIG_DIR=folder,
                   PDFREAD_STARTUP_TOKEN=token)
        subprocess.run([exe.resolve(), "--check-update-startup"], check=True, timeout=45,
                       cwd=folder, env=env)
        if (update / ("ready-" + token)).read_text("utf-8") != __version__:
            raise RuntimeError("Unexpected packaged version")
    print(f"Packaged pdfread {__version__} startup passed")


if __name__ == "__main__":
    check(Path(sys.argv[1] if sys.argv[1:] else "dist"))
