"""Report the context cost and structure of source Markdown.

Standard library only. The tool never writes files and never calls a model.
Excluded: backups, quarantine, evidence and build output.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
SKIP_PARTS = {"备份", "隔离", "隔离区", "04-验证", "01-资料", "dist", "__pycache__", ".git", ".pytest_cache"}
NORMATIVE = re.compile(r"必须|不得|禁止|只能|仅在|不要|需要|应当|应|must|never|only|do not", re.I)
CJK = re.compile(r"[\u4e00-\u9fff]")
WORD = re.compile(r"[A-Za-z0-9_]+")
LINK = re.compile(r"\]\(([^)\s]+)\)")
HEADING = re.compile(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$")
HEADING_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
GUIDE_TOKEN_LIMITS = {
    "references/review/independent-review.md": 2100,
    "references/review/codex-review-pack.md": 3900,
    "references/review/review-evidence.md": 1900,
}


def source_markdown(root: Path = ROOT):
    for folder, directories, names in os.walk(root):
        directories[:] = sorted(set(directories) - SKIP_PARTS)
        for name in sorted(names):
            path = Path(folder, name)
            if path.suffix.lower() == ".md":
                yield path, path.relative_to(root).as_posix()


def tokens(text: str) -> int:
    return len(CJK.findall(text)) + int(len(WORD.findall(text)) * 1.3)


def sentences(text: str):
    for line in text.splitlines():
        normalized = re.sub(r"\s+", "", re.sub(r"[`*_#>\-]", "", line))
        if NORMATIVE.search(line) and len(normalized) >= 16:
            yield normalized


def heading_anchors(text: str) -> set[str]:
    anchors = set()
    fence = ""
    for line in text.splitlines():
        marker = FENCE.match(line)
        if marker:
            run = marker[1]
            if not fence:
                fence = run
            elif run.startswith(fence) and not line[marker.end():].strip():
                fence = ""
            continue
        heading = HEADING.match(line)
        if fence or not heading:
            continue
        title = HEADING_LINK.sub(r"\1", heading[1])
        slug = re.sub(r"[^\w\s-]", "", title.lower()).replace(" ", "-")
        anchor = slug
        number = 1
        while anchor in anchors:
            anchor = f"{slug}-{number}"
            number += 1
        anchors.add(anchor)
    return anchors


def audit(root: Path = ROOT) -> dict:
    files = []
    duplicates: dict[str, set[str]] = {}
    linked = set()
    broken = []
    anchors = {}
    fragment_links = []
    for path, relative in source_markdown(root):
        text = path.read_text(encoding="utf-8")
        if relative in GUIDE_TOKEN_LIMITS:
            anchors[path.resolve()] = heading_anchors(text)
        links = LINK.findall(text)
        for target in links:
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            clean, _, fragment = target.partition("#")
            destination = (path.parent / clean).resolve() if clean else path.resolve()
            if fragment:
                fragment_links.append((destination, unquote(fragment), relative, target))
            if clean:
                if not destination.exists():
                    broken.append({"source": relative, "target": target})
                linked.add(destination)
        if relative != "CHANGELOG.md":
            for sentence in sentences(text):
                duplicates.setdefault(sentence, set()).add(relative)
        files.append({"path": relative, "tokens": tokens(text),
                      "lines": text.count("\n") + 1,
                      "normative": sum(1 for line in text.splitlines() if NORMATIVE.search(line)),
                      "links": len(links)})
    entry = next(item for item in files if item["path"] == "skills/research-session/SKILL.md")
    entry_text = (root / entry["path"]).read_text(encoding="utf-8")
    routed = {os.path.normpath(os.path.join("skills/research-session", target.split("#", 1)[0])).replace("\\", "/")
              for target in LINK.findall(entry_text)
              if not target.startswith(("http://", "https://", "mailto:", "#"))}
    routed |= {item["path"] for item in files if item["path"].endswith("/SKILL.md")}
    orphans = [item["path"] for item in files
               if ("/references/" in item["path"] or item["path"].startswith((
                   "references/methods/", "references/entry/", "references/review/")))
               and (root / item["path"]).resolve() not in linked]
    repeated = {line: sorted(paths) for line, paths in duplicates.items() if len(paths) > 1}
    broken_anchors = [{"source": source, "target": target}
                      for path, fragment, source, target in fragment_links
                      if path in anchors and fragment not in anchors[path]]
    length_violations = [{"path": item["path"], "tokens": item["tokens"],
                          "limit": GUIDE_TOKEN_LIMITS[item["path"]]}
                         for item in files if item["tokens"] > GUIDE_TOKEN_LIMITS.get(item["path"], float("inf"))]
    return {
        "files": len(files),
        "md_tokens": sum(item["tokens"] for item in files),
        "entry_tokens": entry["tokens"],
        "routed_files": sum(1 for item in files if item["path"] in routed),
        "routed_tokens": sum(item["tokens"] for item in files if item["path"] in routed),
        "unrouted_tokens": sum(item["tokens"] for item in files if item["path"] not in routed),
        "broken_links": broken,
        "broken_anchors": broken_anchors,
        "length_violations": length_violations,
        "duplicate_normative_lines": len(repeated),
        "duplicate_normative_sources": repeated,
        "orphan_references": orphans,
        "top": sorted(files, key=lambda item: item["tokens"], reverse=True),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--top", type=int, default=12)
    parser.add_argument("--check", action="store_true", help="exit 1 if a text check fails")
    args = parser.parse_args()
    report = audit()
    report["top"] = report["top"][: args.top]
    print(json.dumps(report, ensure_ascii=True, indent=2))
    checks = ("broken_links", "broken_anchors", "length_violations",
              "duplicate_normative_sources", "orphan_references")
    return int(args.check and any(report[key] for key in checks))


if __name__ == "__main__":
    raise SystemExit(main())
