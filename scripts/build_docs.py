"""Build the branded GitHub Pages site from the project checkout."""

import argparse
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT
FRONTEND = ROOT / "frontend"
PAGES = ROOT / "docs" / "pages"


def build(output: Path) -> None:
    """Generate both references and copy the landing page and its brand assets."""
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as doctrees:
        subprocess.run(
            [
                "uv",
                "run",
                "--no-sync",
                "sphinx-build",
                "-W",
                "-b",
                "html",
                "-d",
                doctrees,
                "docs",
                str(output / "backend"),
            ],
            cwd=BACKEND,
            check=True,
        )
    subprocess.run(
        ["node", "node_modules/typedoc/bin/typedoc", "--out", str(output / "frontend")],
        cwd=FRONTEND,
        check=True,
    )
    shutil.copytree(PAGES, output, dirs_exist_ok=True)
    brand = output / "brand"
    brand.mkdir(exist_ok=True)
    for name in ("palette.css", "strigonix-icon.svg", "turnix-logo-sticker.svg"):
        shutil.copyfile(FRONTEND / "src" / "brand" / name, brand / name)

    for name in ("index.html", "backend/index.html", "frontend/index.html"):
        if not (output / name).is_file():
            raise SystemExit(f"Documentation build did not generate {name}.")


def main() -> None:
    """Read the output directory from the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output.resolve())


if __name__ == "__main__":
    main()
