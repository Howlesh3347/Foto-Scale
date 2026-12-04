# Changelog

Newest first. Every change gets a line; `python3 tools/set-version.py X.Y.Z` keeps all version numbers in step.

## 0.1.5 — 2026-12-04 — Topaz view never strands you on "Connect"
- noVNC's page opened without its settings (after a reload, from a bookmark, going back) showed a Connect button that
  tried the wrong address. It now goes through the view's own address, which adds the settings and opens the Topaz
  browser, so the view always connects by itself.

## 0.1.4 — 2026-12-04 — Topaz browser opens with its view
- "Open Topaz browser to sign in" showed a black screen in Harrbor: the button opened the view and, separately, asked
  Foto Scale to open the browser, but Harrbor opens the view in the same tab, which cut that request off. Now the
  view connecting is what opens the browser, so it works however the view is opened (a new tab, the same tab, a
  bookmark, a reload).
- Opening the view again never reloads the page that is there (a half-typed sign-in stays); a closed tab or a closed
  browser window is opened again.
- Tests: the view's page and its connection open the browser; repeated opens keep the page; closed tab and window.

## 0.1.3 — 2026-12-04 — PNG icon
- The App Store icon is a 256x256 PNG (the SVG also gets a size), so it shows in every Umbrel view.

## 0.1.2 — 2026-12-04 — App Store page fixed
- The listing now has an icon and three screenshots. With an empty gallery the umbrelOS App Store page crashed
  ("Something went wrong"), because it shows each app's first screenshot. Tests now check the icon, the gallery
  and the rest of umbrelOS's manifest rules. tools/make_gallery.py remakes the screenshots.

## 0.1.1 — 2026-12-04 — Magic Kernel Sharp on Ubuntu's libvips
- The Magic Kernel Sharp downscaler uses the 2013 kernel where libvips is older than 8.16 (Ubuntu 24.04, the
  container's base), and Lanczos3 without libvips, instead of failing. Found by the GitHub test run.
- Container build: Python packages install next to Debian's own copies instead of failing to replace them.

## 0.1.0 — 2026-12-04 — First version
- Download and Send / Download and Process, from the page or with a token (browser extension, phone).
- Process: Lanczos3 shrink so Topaz (2x, 4x or 6x, picked per picture) lands at 30-32 MP; pictures already at 30 MP
  skip Topaz. One picture per Topaz run, downloaded as soon as it finishes. Wonder 4 by default; any model and version.
- Finished pictures are WebP q90 (transparency kept), named <name>-Upscaled, same date and albums, stacked over the
  original. Immich tags under "Foto Scale": Downloaded, Downscaled, Upscaled, Finished, Failed.
- Topaz is driven like a person: real mouse movement and clicks, varying pauses. Sign in once through the built-in
  browser view.
