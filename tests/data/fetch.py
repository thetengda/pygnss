"""Fetch real GNSS regression fixtures into a local, ignored data directory."""

import argparse
import gzip
import hashlib
import json
import shutil
import subprocess
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
ARCHIVES = ROOT / "archives"


def _extract(package, member, dest, url):
    """Extract exactly the requested file by basename; never extract archive paths."""
    if url.endswith(".zip"):
        with ZipFile(package) as archive:
            matches = [name for name in archive.namelist() if Path(name).name == member]
            if len(matches) != 1:
                raise ValueError(f"expected one {member} in {url}")
            with archive.open(matches[0]) as src, dest.open("wb") as out:
                shutil.copyfileobj(src, out)
    else:
        with tarfile.open(package, "r:gz") as archive:
            matches = [item for item in archive if item.isfile() and Path(item.name).name == member]
            if len(matches) != 1:
                raise ValueError(f"expected one {member} in {url}")
            source = archive.extractfile(matches[0])
            if source is None:
                raise ValueError(f"unreadable {member} in {url}")
            with source, dest.open("wb") as out:
                shutil.copyfileobj(source, out)


def _check(path, row):
    """Reject incorrect transfers and verify pinned hashes when specified."""
    with path.open("rb") as stream:
        head = stream.read(256)
    filename = row["path"]
    if not head:
        raise ValueError("empty download")
    if filename.endswith(".gz"):
        with gzip.open(path, "rb") as stream:
            while stream.read(1 << 20):
                pass
    elif filename.endswith(".Z") and not head.startswith(b"\x1f\x9d"):
        raise ValueError("not a UNIX compress transfer")
    elif not filename.endswith(".html") and b"<html" in head.lower():
        raise ValueError("server returned HTML instead of data")
    if expected := row.get("sha256"):
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("SHA-256 mismatch")


def _fetch(row, allow_wum_untrusted):
    """Download one public fixture to a temporary file and install it atomically."""
    dest = ARCHIVES / row["path"]
    if dest.is_file():
        _check(dest, row)
        return f"cached   {row['path']}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as folder:
        package = Path(folder) / "download"
        cmd = [
            "curl", "--fail", "--silent", "--show-error", "--location",
            "--connect-timeout", "12", "--max-time", "120", "--retry", "2",
            "--output", str(package),
        ]
        url = row["url"]
        host = urlsplit(url)
        if host.scheme == "ftps" and host.hostname == "bdspride.com":
            if allow_wum_untrusted:
                cmd.append("--insecure")
            cmd += ["--proto", "=ftps", "--proto-redir", "=ftps"]
        else:
            cmd += ["--proto", "=https", "--proto-redir", "=https"]
        subprocess.run([*cmd, url], check=True)
        result = package
        if member := row.get("member"):
            result = Path(folder) / "member"
            _extract(package, member, result, url)
        _check(result, row)
        result.replace(dest)
    return f"fetched  {row['path']}"


def main():
    """Download a selected catalog group, or all groups if none was named."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", action="append", help="Select a catalog group (repeatable).")
    parser.add_argument("--allow-wum-untrusted", action="store_true",
                        help="Allow the publisher's untrusted certificate only for WUM FTPS.")
    args = parser.parse_args()
    rows = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    groups = {row["path"].split("/")[0] for row in rows}
    if args.group and set(args.group) - groups:
        parser.error(f"valid groups: {', '.join(sorted(groups))}")
    rows = [row for row in rows if not args.group or row["path"].split("/")[0] in args.group]
    failed = False

    def run(row):
        try:
            return _fetch(row, args.allow_wum_untrusted), False
        except (OSError, ValueError, EOFError, subprocess.CalledProcessError) as error:
            return f"failed   {row['path']}: {error}", True

    # Avoid consuming multiple anonymous connections on the WUM server.
    with ThreadPoolExecutor(max_workers=4) as pool:
        for message, error in pool.map(run, (row for row in rows if not row["path"].startswith("wum/"))):
            print(message, flush=True)
            failed |= error
    for row in rows:
        if row["path"].startswith("wum/"):
            message, error = run(row)
            print(message, flush=True)
            failed |= error
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
