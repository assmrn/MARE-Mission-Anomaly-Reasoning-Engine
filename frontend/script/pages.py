"""Publish the exact tested artifact and relative assets under /docs for Pages."""

import re
import shutil
import zipfile
from pathlib import Path

base = Path(__file__).resolve().parents[1]
source = base / "dist"
target = base.parent / "docs"
index = (source / "index.html").read_bytes()
assets = set(re.findall(r'\./(assets/index-[\w-]+\.(?:js|css))"', index.decode()))
if not assets or not {"js", "css"} <= {name.split(".")[-1] for name in assets}:
    raise SystemExit("Build frontend first. Expected relative Vite entry paths.")
with zipfile.ZipFile(source / "mare-px4.zip") as bundle:
    for name in ("index.html", *assets):
        if bundle.read("dist/" + name) != (source / name).read_bytes():
            raise SystemExit("Rebuild mare-px4.zip before publishing.")
(target / "assets").mkdir(exist_ok=True, parents=True)
for name in (*assets, "index.html", "mare-px4.zip"):
    shutil.copyfile(source / name, target / name)
for folder in (target, target / "assets"):
    for old in folder.glob("index-*"):
        if (
            re.fullmatch(r"index-[\w-]+\.(js|css)", old.name)
            and old.relative_to(target).as_posix() not in assets
        ):
            old.unlink()
