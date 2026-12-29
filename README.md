# Foto Scale

Runs on Harrbor's server: send artwork from your browser or phone to Immich, upscale it with Topaz Gigapixel
on your PC, and reduce its size.

## Install
1. In Harrbor: App store > **Foto Scale** > Install. Immich must be installed.
2. Open Foto Scale > **Settings**: paste an Immich API key (permissions below) > Test connection > Save.
3. On the PC: Topaz Gigapixel installed and signed in, and Harrbor open.

The store entry is in the Harrbor repository, `server/app-store/apps/foto-scale`. The page is behind the Harrbor
sign-in; only `/api/ext/*` skips it, and asks for the Foto Scale token instead. Immich is reached inside the server.

Immich API key permissions: `asset.read`, `asset.view`, `asset.download`, `asset.upload`, `asset.copy`, `album.read`,
`albumAsset.create`, `stack.create`, `tag.read`, `tag.create`, `tag.asset`, `tag.delete`, and for album tags and *Delete original* `album.create`, `albumAsset.delete`, `asset.delete`.

## What it does
- **Save**: the picture goes into Immich as it is, into the library or the album you pick.
- **Upscale**: Gigapixel on the PC makes it larger (Wonder 4, 6x, cloud render by default). The full file is saved.
- **Upscale and reduce size**: the same, saved as WebP q90.
- **Reduce size**: no upscaling.

The result gets the same date and albums and is stacked on top of the original. A tag below one of these, named after an
album, sends both to that album instead; *Foto Scale/Delete original* moves the original to the trash. In Immich, the tags *Foto Scale/Upscale*,
*Upscale and reduce size* and *Reduce size* start the same work on pictures that are already there.

## Development
- Code: `app/fotoscale`. Tests: `cd app && python3 -m pytest -q` (needs Chromium: set `FOTOSCALE_TEST_BROWSER`
  to a Chrome/Chromium path, or `python -m playwright install chromium`).
- Every change: add tests, bump with `python3 tools/set-version.py X.Y.Z`, add a `CHANGELOG.md` entry.
- GitHub Actions runs every test on each push and, when they pass, builds, smoke-tests and publishes
  `ghcr.io/howlesh3347/foto-scale:<version>` for arm64.
- Page looks are checked against saved screenshots (`app/tests/baselines/`); run with `UPDATE_BASELINES=1` to accept
  an intended change.

## Browser extension (Chrome, Edge, Firefox)

Right-click any picture: **Save to Harrbor**, **Upscale with Harrbor** or **Upscale and reduce size with
Harrbor**, each with your albums. Download it from Foto Scale > Devices: it
comes set up with your address and token.

- Chrome and Edge: unzip, open `chrome://extensions` (or `edge://extensions`), switch on Developer mode, Load unpacked,
  choose the `foto-scale-extension` folder.
- Firefox: once the release build has signed it (repository secrets `AMO_JWT_ISSUER`, `AMO_JWT_SECRET`), open the
  `.xpi` in Firefox, press Add, then press **Connect this browser's extension** in Devices. Without a signed copy:
  `about:debugging#/runtime/this-firefox` > Load Temporary Add-on > the `.xpi`. Firefox keeps only add-ons
  signed by Mozilla, so a temporary one goes when Firefox closes (Developer Edition and Nightly can keep it with
  `xpinstall.signatures.required` set to false).

The source is in `app/extension/`; `config.json` there stays empty (the download fills it in).
