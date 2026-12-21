"""Compile and import all tracked Python modules without running entry points."""

import importlib
import subprocess
import sys
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root), str(root / "tests")]
    files = (
        subprocess.check_output(["git", "ls-files", "-z", "*.py"], cwd=root)
        .decode()
        .strip("\0")
        .split("\0")
    )
    for name in files:
        path = root / name
        compile(path.read_bytes(), name, "exec")
        module = name.removesuffix(".py").replace("/", ".").removesuffix(".__init__")
        if module.startswith("tests."):
            module = module.removeprefix("tests.")
        imported = importlib.import_module(module)
        if Path(imported.__file__).resolve() != path:
            raise ImportError("Unexpected source for " + name)
    print(f"Compiled and imported {len(files)} tracked Python modules")


if __name__ == "__main__":
    main()
