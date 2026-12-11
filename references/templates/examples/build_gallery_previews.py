"""Render the example specs and copy full-resolution PNGs for the repro gallery."""

import argparse
import json
import sys
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

TEMPLATES = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TEMPLATES.parents[1] / "scripts"))
from figure_kit import list_templates, render


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    target = parser.parse_args().output_dir.resolve()
    if target.exists():
        parser.error("output directory already exists")
    with TemporaryDirectory() as root:
        work = Path(root)
        images = {}
        for item in list_templates():
            name = item["name"]
            example = TEMPLATES / item["examples"][0]
            bundle = work / name
            report = render(example, bundle, "compact" if name == "flow" else None)
            if report["status"] != "pass":
                raise SystemExit(f"{name}: {json.dumps(report['checks'])}")
            images[name] = next(bundle.glob("*.png"))
        target.mkdir(parents=True)
        for name, image in images.items():
            copyfile(image, target / f"{name}.png")
        print(f"{target} ({len(images)} previews)")


if __name__ == "__main__":
    main()
