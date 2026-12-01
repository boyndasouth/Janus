"""Vendor axe-core's axe.min.js from the npm registry, verifying the tarball's sha512 integrity.

Usage: python scripts/vendor_axe.py [VERSION]   (default: the version pinned below)
Stdlib only, so it runs on the host or in the container.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import sys
import tarfile
import urllib.request
from pathlib import Path

AXE_VERSION = "4.14.1"
REGISTRY = "https://registry.npmjs.org/axe-core/"
DEST = Path(__file__).resolve().parent.parent / "apps" / "api" / "curbcut" / "vendor"


def _get(url: str) -> bytes:
    if not url.startswith("https://registry.npmjs.org/"):
        raise SystemExit(f"refusing unexpected URL: {url}")
    with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 (URL checked above)
        return resp.read()


def main(version: str) -> None:
    meta = json.loads(_get(REGISTRY + version))
    dist = meta["dist"]
    tarball = _get(dist["tarball"])
    algo, _, expected_b64 = dist["integrity"].partition("-")
    if algo != "sha512":
        raise SystemExit(f"unexpected integrity algorithm: {algo}")
    actual = base64.b64encode(hashlib.sha512(tarball).digest()).decode()
    if actual != expected_b64:
        raise SystemExit("integrity mismatch: refusing to vendor axe-core")

    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tar:
        member = tar.extractfile("package/axe.min.js")
        license_member = tar.extractfile("package/LICENSE")
        if member is None or license_member is None:
            raise SystemExit("axe.min.js or LICENSE missing from tarball")
        DEST.mkdir(parents=True, exist_ok=True)
        (DEST / "axe.min.js").write_bytes(member.read())
        (DEST / "axe-core.LICENSE").write_bytes(license_member.read())
    (DEST / "axe-core.VERSION").write_text(version + "\n", encoding="utf-8", newline="\n")
    print(f"vendored axe-core {version} -> {DEST / 'axe.min.js'}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else AXE_VERSION)
