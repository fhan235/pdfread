"""Generate the signed desktop manifest and legacy checksums from final assets."""

import argparse
import base64
import hashlib
import os
import re
from pathlib import Path

from cryptography.hazmat.primitives.serialization import load_pem_private_key

from pdfread import __version__, manifest


def generate(folder, version, changelog, key):
    if version != __version__:
        raise ValueError("标签与程序版本不一致")
    sections = re.findall(r"(?ms)^## (\d+\.\d+\.\d+)\s*\n(.*?)(?=^## |\Z)", changelog)
    if not sections or sections[0][0] != version:
        raise ValueError("请先更新 CHANGELOG.md")
    entries = [{"version": v, "notes": body.strip()[:4000]} for v, body in sections[:10]]
    platforms = {}
    sums = []
    for platform, name in manifest.ASSETS.items():
        path = folder / name
        if not path.is_file() or path.is_symlink() or not 0 < path.stat().st_size <= manifest.MAX_SIZE:
            raise ValueError(f"安装包无效或缺失：{name}")
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        platforms[platform] = {"filename": name, "size": path.stat().st_size, "sha256": h.hexdigest()}
        sums.append(f"{h.hexdigest()}  {name}\n")
    payload = {"schema": 1, "version": version, "platforms": platforms, "history": entries}
    signature = key.sign(manifest.canonical(payload))
    envelope = {"payload": payload, "signature": base64.b64encode(signature).decode()}
    for name in manifest.ASSETS.values():
        manifest.verify(envelope, version, name)
    (folder / "SHA256SUMS.txt").write_bytes("".join(sums).encode())
    (folder / "update.json").write_bytes(manifest.canonical(envelope))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("tag")
    parser.add_argument("--key", type=Path)
    args = parser.parse_args()
    pem = args.key.read_bytes() if args.key else os.environ["PDFREAD_SIGNING_KEY"].encode()
    generate(
        args.folder,
        args.tag.removeprefix("v"),
        Path("CHANGELOG.md").read_text("utf-8"),
        load_pem_private_key(pem, password=None),
    )
