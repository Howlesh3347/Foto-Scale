# Changelog

## 0.7.0
- Is now Harrbor's photos worker: no page and no app of its own, everything shows in Harrbor's Photos.
- Works with Photos instead of Immich, so it needs no key and no tags. Photos orders the work.
- The browser extension is called Harrbor Photos, connects with one code and runs nothing inside the pages you open.

## 0.6.4 — 2026-12-30 — Both sizes
- The step for the size says both: "Reduced from 88.9 MB to 3.0 MB". Also on pictures that were finished before.

## 0.6.3 — 2026-12-30 — Whole thumbnails
- The queue shows the whole picture, upright or wide, instead of a square cut out of its middle.
- Reducing the size is a step of its own, and says how small the file became.

## 0.6.2 — 2026-12-30 — Never the wrong picture
- A result from the PC is only taken when it shows the same picture as the original, not only when its size fits.

## 0.6.1 — 2026-12-30 — What Gigapixel works on
- With the whole queue in Gigapixel, the two pictures that Topaz works on say "Upscaling" and the others "In Gigapixel's
  queue".

## 0.6.0 — 2026-12-30 — Pages, and nothing gets lost
- The queue has three lists: To do, Finished and Failed, each in pages with buttons above and below. Pictures per page is
  a setting (50). To do shows what is worked on first, then the rest in the order Gigapixel gets it.
- Finished pictures keep their preview and details, however many there are.
- A picture that Gigapixel did not upscale is tried once more by itself. If that fails too, it is under Failed.
- A picture can be removed while Gigapixel has it. Harrbor on the PC cancels it there.
- "Remind me on the phone after": Harrbor on the phone says how many pictures are left when nothing moved for that long.

## 0.5.4 — 2026-12-29 — The whole queue
- The queue shows every picture that is still to do, not only the newest 60 pictures. What is worked on comes first, then
  the rest in the order it is done, then what failed and the last 60 finished ones.

## 0.5.3 — 2026-12-29 — Up to 100 megapixels
- An upscaled picture gets as close to 100 MP as Gigapixel's scale allows, such as 4.94x, and never more. Gigapixel does
  not render much larger ones in the cloud. The limit is in Settings, and also counts for what already waits.
- A picture that is that large already is only reduced in size.

## 0.5.2 — 2026-12-29 — Steps that say what is true
- In the queue a step is grey while it is still to do, pulses while it is being done or next in line ("Waiting to
  upscale", "Upscaling"), and turns green once it is done.
- The queue is drawn again only when something changed.

## 0.5.1 — 2026-12-29 — Every album has its tag
- Each album in Immich gets its "Upscale and reduce size" tag by itself. New, renamed and deleted albums are followed.
  A tag removed in Settings stays away; the switch there turns this off.

## 0.5.0 — 2026-12-29 — Tags that lead to an album
- A tag in Immich can name an album: "Foto Scale/Upscale and reduce size/Wallpapers" upscales and reduces the picture,
  then puts it into Wallpapers with its original, and takes it out of the album it was saved in. Add such tags in
  Settings or in Immich itself; an album that does not exist yet is made.
- New tag "Delete original": moves the original to Immich's trash, only once the finished picture is there. Works
  together with the other tags or afterwards.
- Settings has what pressing Harrbor in the phone's share menu does: which work, which album, or ask each time.

## 0.4.2 — 2026-12-27 — Always cloud render
- The Cloud render switch is gone: Harrbor on the PC always uses it.

## 0.4.1 — 2026-12-27 — Old tags cleared away
- Downloaded, Downscaled and Upscaled, which nothing uses any more, are removed from Immich. The pictures stay.

## 0.4.0 — 2026-12-27 — Gigapixel on the PC
- Four choices everywhere: Save, Upscale, Upscale and reduce size, Reduce size. Extensions from before go on working.
- Upscaling is done by Topaz Gigapixel on your PC, worked by Harrbor there: Wonder 4, 6x and cloud render unless you
  change it. The 32 MP limit, the shrinking before it and the Topaz website are gone, and with them the browser that ran
  on the server.
- Pictures already in Immich: the tags Upscale, Upscale and reduce size, and Reduce size start the work, on the web and
  in the phone app.
- "Upscale" keeps Gigapixel's own file; the other two save a small one. A file that would not get smaller stays as it is.
- Tests: the flow with a stand-in for Gigapixel, results that do not fit, tags taken once, old jobs and extensions.

## 0.3.1 — 2026-12-24 — Topaz sign-in is read right
- Topaz now shows its tools to visitors, so Foto Scale said "signed in" when it was not. It looks for Topaz's Log in
  button and sign-up window, and asks you to sign in before it starts a picture.
- Tests: the tools shown without a sign-in, for the check, the model list and a picture.

## 0.3.0 — 2026-12-24 — On Harrbor's server
- Runs on Harrbor's new server (arm64) and installs from Harrbor's App store. The Umbrel store package is gone.
- Finds Immich by itself inside the server; `FOTOSCALE_IMMICH_URL` changes that.
- cjpegli is built from source, as Google publishes it for Intel processors only.
- The "share pictures to Harrbor" card is gone: it was for the previous Harrbor for Android.
- Tests: the image is arm64, cjpegli and the Topaz browser run in it, the Immich address, versions in step.

## 0.2.6 — 2026-12-05 — Previews of each picture
- Each card in the queue shows a small preview of its picture, enough to recognise it (a quiet placeholder until
  there is one). Made when the picture comes in (480 px, upright, about 20 KB) and kept after it is finished; pictures
  from before 0.2.6 get theirs once from Immich's own preview. The page keeps each preview while the queue refreshes,
  so nothing flickers; a phone gives the name a line of its own.
- For Harrbor's notifications (kit 2.18.25), with the device token: /api/ext/jobs?ids=... says how each picture is
  getting on (state, Topaz's percent, problem) and /api/ext/jobs/<id>/thumb gives its preview.
- Removing a picture removes its preview.
- Tests: the preview (upright, small, any kind of picture, a broken file leaves nothing), made on upload and for links
  when fetched, from Immich once for older pictures, token required, the job status Harrbor reads (nothing private in
  it), the queue cards with and without previews (kept across refreshes, a failed one leaves the placeholder), the
  phone layout.

## 0.2.5 — 2026-12-04 — Finished pictures download again
- A picture could get stuck after Topaz finished it ("Retrying: TargetClosedError: Mouse.move ..." and then Failed with
  "Download.save_as"): on the server Chromium crashed (signal 11) a moment after any download began, which closed the
  whole browser. The browser now never downloads anything itself: pressing Download tells Foto Scale the picture's
  address and name, and Foto Scale fetches it with the browser's own Topaz sign-in and writes it. Checked on the real
  server: the 7200x4050 picture (27 MB) that failed came through and finished.
- A browser that closed or crashed is started afresh for the next try; before, every retry reused the dead one and
  failed the same way.
- tools/set-version.py also sets the extension's version.
- Tests: the download never uses the browser's downloader and keeps the page usable (twice in a row), is fetched with
  the sign-in cookie, a refused picture is an error and the next try works, a Download that offers nothing times out;
  a browser that dies while downloading is replaced and the retry finishes the picture (fails on 0.2.4).

## 0.2.4 — 2026-12-04 — Share to Harrbor
- Devices has a "Your phone: share pictures to Harrbor" card. Inside Harrbor for Android (2.18.24 or newer) its
  Connect Harrbor button hands Harrbor this address and the device token (Harrbor checks the address is on its own
  dashboard and asks you to confirm); Disconnect turns it off. Then share pictures (one or many) or a link from any
  app to Harrbor and pick Send to Immich or Process and an album. Older Harrbor and other phones are told what to do.
- New token: the message says to connect the extension and Harrbor again.
- Tests: Connect Harrbor hands over this address and the current token (also after New token), Disconnect, and the
  card's message for new Harrbor, too-old Harrbor, Harrbor on Windows and other phones.

## 0.2.3 — 2026-12-04 — Topaz models read right
- "Read models from Topaz" saved Wonder with only "Wonder" as its version (and made "Wonder" the chosen version, which
  the next run would have failed on): the real page's version list holds plain rows, not buttons. The driver now
  finds Topaz's controls by their own data-testid labels (the layout as a fallback), reads the rows' text, treats
  models without a version chip (Bloom 2) as their own only version, and reads the models under More too (with their
  versions), so all of them can be chosen.
- Settings repair themselves: a family saved with only its own name gets the known versions back, and the chosen
  version always belongs to the chosen model (else its first version: Wonder 4).
- The Topaz tab says "Reading models from Topaz…" while it reads, and shows the new list when done.
- Desktop Firefox: the Firefox button starts Firefox's own install (no file to open). Devices says the extension is
  for computers: phone browsers cannot add extension entries to the long-press menu.
- The scale (2×, 4×, 6×) could silently stay at 1×: on the real page a click made while the scale list was still
  sliding in did nothing, and the chip shows the new number a moment later. The driver now lets the list settle,
  checks the chip actually changed, tries once more, and stops the run with an error rather than sending at the wrong
  scale.
- Tests: the fake Topaz now has the real page's labels, plain version rows, Bloom 2 without versions and the More
  menu with descriptions; the settings repair with the exact data from the real server; a scale chip that updates
  late, a missed scale pick, and a scale that never changes.

## 0.2.2 — 2026-12-04 — Extension seen inside the dashboard
- Foto Scale opened inside the dashboard (a window in its page) said the extension was "not in this browser yet"
  even when it was installed and connected: the extension only marked top-level pages. It now marks frames too, so
  Connect works from there as well.
- The Devices page says "This browser's extension is connected" when the extension in this browser already points
  at this Foto Scale (it only learns yes or no, never the token).
- Tests: Connect from Foto Scale inside a dashboard-like page, the connected message, the token never in the page.

## 0.2.1 — 2026-12-04 — Signed Firefox extension; connect from Devices
- The release build has Mozilla sign the Firefox copy of the extension (unlisted: private, no review wait) with the
  AMO_JWT_ISSUER / AMO_JWT_SECRET repository secrets (tools/firefox-sign.py). Each version is signed once and kept in
  a GitHub release; the image carries it and Devices offers it, so Firefox keeps it installed. Without the secrets
  nothing changes.
- A signed file cannot carry your settings, so Devices has "Connect this browser's extension": the extension then
  asks you to confirm in its own settings page, showing the address. Requests from any other site are ignored; a page
  at its own address can only ask, never save. Works in Chrome and Edge too.
- Fixed: on its first start the extension could put its preset settings over ones saved a moment earlier.
- Tests: the connect flow in a real Chromium (connect, ignore, other sites), the signing script with stand-ins for
  Mozilla, gh and web-ext, the signed copy served unchanged, the release workflow.

## 0.2.0 — 2026-12-04 — Browser extension for Chrome, Edge and Firefox
- New: the Foto Scale extension. Right-click a picture: Download and Send to Harrbor, or Download and Process with
  Harrbor, each with your Immich albums ("Library" puts it in no album). X and Pixiv pictures go as links (Foto Scale
  fetches the full-size original); others are read in your browser, so sites that need your sign-in work, with the
  link as the fallback. A tick on the icon and a notification say where it went, or what went wrong.
- Foto Scale > Devices has the downloads (Chrome and Edge .zip, Firefox .xpi), set up with the address the page is
  open at and your token, and the install steps for each browser. The downloads need your Umbrel login; the extension
  itself uses only the token, and only /api/ext/*.
- One extension for all three browsers (Manifest V3, background for both Chrome's and Firefox's way).
- Tests: the real background.js in Node against a real Foto Scale with Chrome's and Firefox's APIs (menu, albums,
  file or link, data: and blob: pictures, wrong token, unreachable, settings refresh); the downloaded extension in a
  real Chromium (menu, a real send from a web page, its settings page at desktop and phone size); the downloads.

## 0.1.6 — 2026-12-04 — First real run through Topaz
- The first real picture (Hokusai's Great Wave) went all the way: downscaled to 3395x2282, Wonder 4 at 2x on the real
  Topaz, WebP at 6790x4564 (31.0 MP), stacked over the original in Immich, tagged Finished. Fixed on the way:
  - Topaz writes "1\n image attached" with a line break between the words; the driver waited for "1 image attached"
    with one space and gave up after two minutes. Text matching now allows any spacing, and only counts what is
    visible on the page.
  - The send button is found by Topaz's own marker (data-testid="submit-button"), with the old way as a fallback.
  - Topaz's "Proceed without final credit estimates?" question is answered (go ahead), as a person would.
- Both Immich copies get the date the picture was taken (from its photo information): the finished WebP used to get
  the day it was made and sort away from its original.
- The Topaz browser closes after 5 minutes without use (it kept a processor core about 60% busy, the server has no
  graphics card), unless pictures are waiting for Topaz or the view is open; it opens again when needed, signed in.
- The browser view streams lighter pictures (noVNC quality and compression 6), so it lags less.
- Tests: the fake Topaz now has the real page's quirks (hidden copies, the line break, the marker, the question).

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
