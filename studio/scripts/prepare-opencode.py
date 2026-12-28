#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-1Cat-Community-1.0
"""Fetch the pinned OpenCode release binary for the Studio offline bundle.

The source tree lives in the ``studio/third_party/opencode`` git submodule
(unmodified); this script only stages the matching prebuilt release binary
into ``studio/vendor/opencode/<version>/`` (gitignored), mirroring
``prepare-dsh.py``. The binary's SHA256 is verified against the release's
``SHA256SUMS`` before it is installed.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tarfile
import tempfile
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener, urlopen

VERSION = "2.6.7"
TAG = f"v{VERSION}"
ASSET = "opencode-linux-x64.tar.gz"
BASE = f"https://github.com/anomalyco/opencode/releases/download/{TAG}"
TARGET = Path(__file__).resolve().parents[1] / "vendor/opencode" / VERSION


def _openers():
    """Direct (env-proxy aware) opener first, then the local xray proxy."""
    yield build_opener()
    if not os.environ.get("https_proxy") and not os.environ.get("HTTPS_PROXY"):
        yield build_opener(ProxyHandler({"http": "http://127.0.0.1:10808", "https": "http://127.0.0.1:10808"}))


def _download(url: str, dest: Path) -> None:
    last_err: Exception | None = None
    for opener in _openers():
        try:
            req = Request(url, headers={"User-Agent": "1Cat-Studio-Builder/1.0"})
            with opener.open(req, timeout=120) as resp, dest.open("wb") as out:
                while chunk := resp.read(1024 * 1024):
                    out.write(chunk)
            return
        except (OSError, URLError) as exc:
            last_err = exc
            dest.unlink(missing_ok=True)
    raise RuntimeError(f"Failed to download {url}: {last_err}")


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main() -> None:
    manifest = TARGET / "onecat-component.json"
    binary = TARGET / "opencode"
    if manifest.is_file() and binary.is_file():
        try:
            data = json.loads(manifest.read_text())
        except (OSError, ValueError):
            data = {}
        if data.get("version") == VERSION and data.get("sha256") == _sha256(binary):
            print(TARGET)
            return

    with tempfile.TemporaryDirectory(dir=TARGET.parent if TARGET.parent.is_dir() else None, prefix=".opencode-stage-") as temporary:
        root = Path(temporary)
        TARGET.parent.mkdir(parents=True, exist_ok=True)
        tarball = root / ASSET
        _download(f"{BASE}/{ASSET}", tarball)

        sums_path = root / "SHA256SUMS"
        _download(f"{BASE}/SHA256SUMS", sums_path)
        expected = None
        for line in sums_path.read_text(errors="replace").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[-1].lstrip("*") == ASSET:
                expected = parts[0]
                break
        if not expected:
            raise RuntimeError(f"{ASSET} not listed in release SHA256SUMS")
        actual = _sha256(tarball)
        if actual != expected:
            raise RuntimeError(f"{ASSET} SHA256 mismatch: got {actual}, expected {expected}")

        stage = root / "stage"
        stage.mkdir()
        with tarfile.open(tarball, mode="r:gz") as tar:
            for member in tar.getmembers():
                # The release tarball contains a single ``opencode`` file.
                if Path(member.name).name == "opencode" and member.isfile():
                    src = tar.extractfile(member)
                    assert src is not None
                    out = stage / "opencode"
                    out.write_bytes(src.read())
                    break
            else:
                raise RuntimeError(f"no opencode binary inside {ASSET}")
        out.chmod(0o755)

        TARGET.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out, binary)
        binary.chmod(0o755)
        manifest.write_text(
            json.dumps(
                {
                    "version": VERSION,
                    "tag": TAG,
                    "asset": ASSET,
                    "sha256": _sha256(binary),
                    "source": f"https://github.com/anomalyco/opencode/tree/{TAG}",
                    "submodule": "studio/third_party/opencode",
                },
                indent=2,
            )
            + "\n"
        )
        print(TARGET)


if __name__ == "__main__":
    main()
