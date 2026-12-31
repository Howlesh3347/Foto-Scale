# Harrbor's photos worker

Runs beside Harrbor's server, without a page of its own. What it does shows in Harrbor: **Photos > Automation**.

- Adds pictures from the browser extension, the phone's share sheet and links to Photos.
- Has them upscaled by Topaz Gigapixel on your PC, which Harrbor there works.
- Makes files smaller (WebP, or JPG with jpegli).

It is set up by `server/harrbor-api/docker-compose.yml` in the Harrbor repository. It reaches pictures only through
Harrbor's server (`/api/v1/worker`), with a token that the server makes.

## Development
- Code: `app/photos_worker`. Tests: `cd app && python3 -m pytest -q`; the ones in a real browser need
  `PHOTOS_WORKER_TEST_BROWSER` set to a Chromium.
- Every change: add tests, bump with `python3 tools/set-version.py X.Y.Z`, add a `CHANGELOG.md` entry.
- GitHub Actions runs every test and publishes `ghcr.io/howlesh3347/photos-worker:<version>` for arm64.

## Browser extension
Harrbor offers it in Photos > Automation > settings. The Chrome and Edge download comes set up; Firefox's copy is signed
by Mozilla (secrets `AMO_JWT_ISSUER`, `AMO_JWT_SECRET`) and asks for the connection code from the same page. Its id
stays `foto-scale@howlesh`, so Firefox takes a new version as an update.
