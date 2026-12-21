"""Copy a tested release to docs or compare every deployed byte without writing."""

import argparse
import hashlib
import re
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]


def release(source):
    names = {p.relative_to(source).as_posix() for p in source.rglob("*") if p.is_file()}
    if not {"index.html", "mare-px4.zip"} <= names:
        raise ValueError("Build frontend and ZIP first")
    assets = names - {"index.html", "mare-px4.zip"}
    if not all(re.fullmatch(r"assets/[\w-]+\.(js|css)", name) for name in assets):
        raise ValueError("Unexpected build asset")
    index = (source / "index.html").read_text(encoding="utf8")
    links = set(re.findall(r'\./(assets/[^"]+)"', index))
    if not links <= assets or not {".css", ".js"} <= {
        Path(name).suffix for name in links
    }:
        raise ValueError("Missing relative entry point")
    files = {name: (source / name).read_bytes() for name in names}
    with zipfile.ZipFile(source / "mare-px4.zip") as z:
        for name in assets | {"index.html"}:
            if z.read("dist/" + name) != files[name]:
                raise ValueError("Stale ZIP asset " + name)
        for name in z.namelist():
            if name in ("mare_common.py", "PYMAVLINK-COPYING") or name.startswith(
                "dist/"
            ):
                continue
            original = BASE.parent / (
                "bridge/__main__.py" if name == "__main__.py" else name
            )
            if z.read(name) != original.read_bytes():
                raise ValueError("Stale ZIP source " + name)
    files[".nojekyll"] = b"\n"
    return files


def sync(source, target, check):
    files = release(source)
    old = {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()}
    if check:
        if old != files.keys():
            raise ValueError("Release file list differs " + str(old ^ files.keys()))
        for name, payload in files.items():
            if (target / name).read_bytes() != payload:
                raise ValueError("Release byte mismatch " + name)
    else:
        for name in old - files.keys():
            if not re.fullmatch(r"assets/[\w-]+\.(js|css)", name):
                raise ValueError("Review unexpected docs file " + name)
            (target / name).unlink()
        for name, payload in files.items():
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
    print(
        f"{len(files)} files {'verified' if check else 'staged'}, ZIP SHA-256 {hashlib.sha256(files['mare-px4.zip']).hexdigest()}"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    sync(BASE / "dist", BASE.parent / "docs", args.check)


if __name__ == "__main__":
    main()
