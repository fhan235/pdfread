"""Signed update.json shared by the desktop client and release tooling."""

import base64
import json
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import load_pem_public_key

PUBLIC_KEY = load_pem_public_key(b"""-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAcdkJ2jV1q/tCFH09ceojDyQFe93dydMIIA4FhzqnHUw=
-----END PUBLIC KEY-----
""")

ASSETS = {
    "macos-arm64": "pdfread-macos-arm64.dmg",
    "windows-x64": "pdfread-windows-x64.zip",
    "linux-x64": "pdfread-linux-x64.tar.gz",
}
MAX_SIZE = 500 * 1024 * 1024


def canonical(payload: dict) -> bytes:
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def verify(envelope: dict, version: str, name: str) -> dict:
    """Only accept the pinned version, exact filename, signed size and digest."""
    try:
        payload = envelope["payload"]
        PUBLIC_KEY.verify(base64.b64decode(envelope["signature"], validate=True), canonical(payload))
        if (
            payload["schema"] != 1
            or payload["version"] != version
            or not re.fullmatch(r"\d+\.\d+\.\d+", version)
        ):
            raise ValueError
        platform = next(k for k, v in ASSETS.items() if v == name)
        asset = payload["platforms"][platform]
        if (
            asset["filename"] != name
            or type(asset["size"]) is not int
            or not 0 < asset["size"] <= MAX_SIZE
            or not re.fullmatch("[a-f0-9]{64}", asset["sha256"])
        ):
            raise ValueError
        return asset
    except (InvalidSignature, KeyError, TypeError, ValueError, StopIteration, AttributeError):
        raise ValueError("更新清单签名、版本或平台校验失败，已停止更新") from None
