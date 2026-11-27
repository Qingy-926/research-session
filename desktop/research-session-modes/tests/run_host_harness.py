#!/usr/bin/env python3
"""Run the real-browser fake-host harness with headless Chrome.

Loads tests/host-harness.html via file://, parses the JSON written into
<pre id="result">, prints each check and exits 0 on PASS / 1 on FAIL.
No dependencies, no network, no host configuration changes.
"""

from __future__ import annotations

import html
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
HARNESS = Path(__file__).resolve().parent / "host-harness.html"

RESULT_RE = re.compile(r"<pre id=\"result\">([\s\S]*?)</pre>", re.IGNORECASE)
TITLE_RE = re.compile(r"<title>([\s\S]*?)</title>", re.IGNORECASE)


def extract_json(dom: str) -> dict:
    match = RESULT_RE.search(dom)
    if not match:
        raise SystemExit("FAIL: <pre id=\"result\"> not found in dumped DOM")
    raw = html.unescape(match.group(1)).strip()
    if not raw:
        raise SystemExit("FAIL: result block is empty; harness likely crashed before assertions")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"FAIL: result block is not valid JSON: {exc}\n{raw[:500]}")


def extract_title(dom: str) -> str:
    match = TITLE_RE.search(dom)
    return html.unescape(match.group(1)).strip() if match else ""


def main() -> int:
    if not CHROME.is_file():
        print(f"FAIL: Chrome not found at {CHROME}")
        return 1
    if not HARNESS.is_file():
        print(f"FAIL: harness not found at {HARNESS}")
        return 1

    with tempfile.TemporaryDirectory(prefix="rsp-harness-") as profile:
        command = [
            str(CHROME),
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--allow-file-access-from-files",
            "--virtual-time-budget=4000",
            "--dump-dom",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            f"--user-data-dir={profile}",
            HARNESS.as_uri(),
        ]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                check=False,
            )
        except subprocess.TimeoutExpired:
            print("FAIL: headless Chrome timed out after 90s")
            return 1

    dom = completed.stdout or ""
    result = extract_json(dom)
    title = extract_title(dom)

    for item in result.get("checks", []):
        if item.get("ok"):
            print(f"[PASS] {item.get('name', '')}")
        else:
            print(f"[FAIL] {item.get('name', '')}: {item.get('error', '')}")

    errors = result.get("errors") or []
    if errors:
        print("host errors:")
        for error in errors:
            print(f"  - {error}")

    passed = bool(result.get("pass")) and title == "PASS"
    print(f"RESULT: {'PASS' if passed else 'FAIL'} (title={title!r})")
    if not passed:
        stderr_tail = (completed.stderr or "").strip().splitlines()[-15:]
        if stderr_tail:
            print("chrome stderr tail:")
            for line in stderr_tail:
                print(f"  {line}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
