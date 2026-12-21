"""Bundle the built local console and the standalone pymavlink generated dialect."""

import zipfile
from importlib.metadata import distribution
from pathlib import Path

from pymavlink.dialects.v20 import common

base = Path(__file__).resolve().parents[1]
dist = base / "dist"


def main():
    assert (dist / "index.html").is_file()
    dep = distribution("pymavlink")
    lic = next(p for p in dep.files if p.name == "COPYING")
    with zipfile.ZipFile(
        dist / "mare-px4.zip", "w", compression=zipfile.ZIP_DEFLATED
    ) as z:

        def add(path, name):
            # Repeated builds with identical inputs must produce identical bytes.
            info = zipfile.ZipInfo(Path(name).as_posix())
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(
                info, Path(path).read_bytes(), compress_type=zipfile.ZIP_DEFLATED
            )

        root = base.parent
        add(root / "bridge/__main__.py", "__main__.py")
        for name in (
            "backend/__init__.py",
            "backend/px4.py",
            "backend/camera.py",
            "backend/weather.py",
            "backend/copilot.py",
            "backend/observations.py",
            "backend/archive.py",
            "backend/runtime.py",
            "backend/control.py",
            "mare/__init__.py",
            "mare/schema.py",
            "mare/esc.py",
            "mare/diagnosis.py",
            "LICENSE",
            "SITL.md",
        ):
            add(root / name, name)
        add(common.__file__, "mare_common.py")
        add(dep.locate_file(lic), "PYMAVLINK-COPYING")
        add(dist / "index.html", "dist/index.html")
        for p in sorted((dist / "assets").glob("*")):
            if p.suffix in (".js", ".css"):
                add(p, p.relative_to(base))


if __name__ == "__main__":
    main()
