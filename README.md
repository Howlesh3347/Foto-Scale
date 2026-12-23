# Foto Scale

Runs on Harrbor's server: send artwork from your browser to Immich, and optionally upscale it with the Topaz web app
and optimise it.

## Install
1. In Harrbor: App store > **Foto Scale** > Install. Immich must be installed.
2. Open Foto Scale > **Settings**: paste an Immich API key (permissions below) > Test connection > Save.
3. **Topaz** tab > *Open Topaz browser* > sign in to Topaz once > *Check sign-in*.

The store entry is in the Harrbor repository, `server/app-store/apps/foto-scale`. The page is behind the Harrbor
sign-in; only `/api/ext/*` skips it, and asks for the Foto Scale token instead. Immich is reached inside the server.

Immich API key permissions: `asset.read`, `asset.view`, `asset.download`, `asset.upload`, `asset.copy`, `album.read`,
`albumAsset.create`, `stack.create`, `tag.read`, `tag.create`, `tag.asset`.

## What it does
- **Download and Send**: the picture goes into Immich (library or the album you pick), tagged *Foto Scale/Finished*.
- **Download and Process**: the picture goes into Immich (tag *Downloaded*), is shrunk with Lanczos3 just enough for
  Topaz to land at 30–32 MP with 2x, 4x or 6x (*Downscaled*), runs through Topaz one picture per run
  (*Upscaled*), and is saved as WebP q90 next to the original with `-Upscaled` in the name, same date and albums,
  stacked on top of the original (*Finished*). Pictures already at 30 MP or more skip Topaz.

## Development
- Code: `app/fotoscale`. Tests: `cd app && python3 -m pytest -q` (needs Chromium: set `FOTOSCALE_TEST_BROWSER`
  to a Chrome/Chromium path, or `python -m playwright install chromium`).
- Every change: add tests, bump with `python3 tools/set-version.py X.Y.Z`, add a `CHANGELOG.md` entry.
- GitHub Actions runs every test on each push and, when they pass, builds, smoke-tests and publishes
  `ghcr.io/howlesh3347/foto-scale:<version>` for arm64.
- Page looks are checked against saved screenshots (`app/tests/baselines/`); run with `UPDATE_BASELINES=1` to accept
  an intended change.

## Browser extension (Chrome, Edge, Firefox)

Right-click any picture: **Download and Send to Harrbor** (into Immich as it is) or **Download and Process with
Harrbor** (Topaz, WebP, stacked with the original), each with your albums. Download it from Foto Scale > Devices: it
comes set up with your address and token.

- Chrome and Edge: unzip, open `chrome://extensions` (or `edge://extensions`), switch on Developer mode, Load unpacked,
  choose the `foto-scale-extension` folder.
- Firefox: once the release build has signed it (repository secrets `AMO_JWT_ISSUER`, `AMO_JWT_SECRET`), open the
  `.xpi` in Firefox, press Add, then press **Connect this browser's extension** in Devices. Without a signed copy:
  `about:debugging#/runtime/this-firefox` > Load Temporary Add-on > the `.xpi`. Firefox keeps only add-ons
  signed by Mozilla, so a temporary one goes when Firefox closes (Developer Edition and Nightly can keep it with
  `xpinstall.signatures.required` set to false).

The source is in `app/extension/`; `config.json` there stays empty (the download fills it in).
