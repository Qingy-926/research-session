"""Render the example specs, copy full-resolution PNGs, and record their hashes."""

import argparse
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from research_session.figures.kit import render
from tools.gallery import gallery_rows, write_repro_manifest

ROOT = Path(__file__).resolve().parents[3]


def gallery_specs():
    """Yield the template name and example spec behind each gallery preview."""
    for name, spec, _ in gallery_rows(ROOT):
        yield name, spec


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    target = parser.parse_args().output_dir.resolve()
    if target.exists():
        parser.error("output directory already exists")
    with TemporaryDirectory() as root:
        work = Path(root)
        images = {}
        for name, example in gallery_specs():
            bundle = work / name
            report = render(example, bundle, "compact" if name == "flow" else None)
            if report["status"] != "pass":
                raise SystemExit(f"{name}: {json.dumps(report['checks'])}")
            images[name] = next(bundle.glob("*.png"))
        target.mkdir(parents=True)
        for name, image in images.items():
            copyfile(image, target / f"{name}.png")
        manifest = write_repro_manifest(target)
        print(f"{target} ({len(images)} previews; hashes in {manifest.name})")


if __name__ == "__main__":
    main()
