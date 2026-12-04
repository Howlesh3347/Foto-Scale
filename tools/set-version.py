#!/usr/bin/env python3
"""Set Foto Scale's version everywhere it appears: python3 tools/set-version.py 0.2.0"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
v = sys.argv[1] if len(sys.argv) > 1 else ""
if not re.fullmatch(r"\d+\.\d+\.\d+", v):
    sys.exit("usage: set-version.py X.Y.Z")
edits = [
    (ROOT / "app/fotoscale/__init__.py", r'VERSION = "[^"]+"', 'VERSION = "%s"' % v),
    (ROOT / "howlesh-foto-scale/umbrel-app.yml", r'^version: "[^"]+"', 'version: "%s"' % v),
    (ROOT / "app/extension/manifest.json", r'"version": "[^"]+"', '"version": "%s"' % v),
    (ROOT / "howlesh-foto-scale/docker-compose.yml", r"(ghcr\.io/howlesh3347/foto-scale:)[^\s@]+(@sha256:[0-9a-f]+)?", r"\g<1>%s" % v),
]
for path, pat, rep in edits:
    s = path.read_text()
    new = re.sub(pat, rep, s, count=1, flags=re.M)
    if new == s and v not in s:
        sys.exit("could not set the version in %s" % path)
    path.write_text(new)
print("version set to", v, "- now add a CHANGELOG.md entry and releaseNotes in umbrel-app.yml")
