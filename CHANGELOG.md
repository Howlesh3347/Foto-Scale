# Changelog

Newest first. Every change gets a line; `python3 tools/set-version.py X.Y.Z` keeps all version numbers in step.

## 0.1.0 — 2026-12-04 — First version
- Download and Send / Download and Process, from the page or with a token (browser extension, phone).
- Process: Lanczos3 shrink so Topaz (2x, 4x or 6x, picked per picture) lands at 30-32 MP; pictures already at 30 MP
  skip Topaz. One picture per Topaz run, downloaded as soon as it finishes. Wonder 4 by default; any model and version.
- Finished pictures are WebP q90 (transparency kept), named <name>-Upscaled, same date and albums, stacked over the
  original. Immich tags under "Foto Scale": Downloaded, Downscaled, Upscaled, Finished, Failed.
- Topaz is driven like a person: real mouse movement and clicks, varying pauses. Sign in once through the built-in
  browser view.
