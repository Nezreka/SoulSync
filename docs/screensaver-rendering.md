# SoulSync screensaver rendering

The player serves the art and scene descriptions under `/static/screensaver/`. Resolve paths relative to the configured SoulSync base URL, including any reverse proxy prefix.

* `manifest.json` contains the two scenes, City and Toybox '98, their audio settings, sprites and layer definitions. Keep the active scene's assets in memory and release the previous scene when the replacement is ready.
* `journey.json` version 1 extends that manifest. The web bundle imports this file at build time. Rebuild the web UI after changing it. Native clients can fetch it alongside the main manifest. Use the base manifest alone when the extension is unavailable.
* The city route replaces the base city's generated buildings and traffic. Keep the sky, stars, holiday cast and weather. Toybox draws its own ten `toy-*.webp` sheets (`toybox.ts`) and has no weather, holidays or finds.

## City

Each block pairs a district with its own transition scene. Draw the main district over the first `block - buffer` units (4,320 or two minutes), then the corresponding entry in `transitions` over the next `buffer` units (2,160 or one minute). The six pairs take 18 minutes. Keep the railway and bridge geometry local to the main district. Retain adjacent scenery for 190 units of overlap. See `city-life.ts` for placement and encounter timing.

The first six City finds use `curios`, and the next six use `keepsakes` starting at rectangle 3. The rectangles in `county`, `lamps`, `greenways`, `waysides`, `terraces`, `landings` and `cameos` use the same pixel coordinates as `fleet`.

Scale uniform scene units by display height divided by 1080. Use elapsed animation seconds and pause the clock while hidden. The world moves left by `speed * elapsed` units. District number `i` starts at `i * block`. Use the index modulo the route length to select its name. Allow a negative index for the previous district.

For each matching strip, draw `asset + ".png"` with its lower left corner at `((i * block - speed * elapsed) * parallax + left, bottom)`. Preserve the image's aspect ratio at the specified width. Cull by the strip bounds, since a distant strip can remain visible past a district boundary. Draw the coast over the skyline, then the street and traffic. Each fleet entry is a source rectangle in fleet.png measured in pixels as [left, top, width, height]. Vehicles face left. Mirror for a positive lane speed and anchor tires at `1080 - groundOffset`.

The web renderer draws additional geometry, lighting, weather and clues in `journey.ts` and `engine.ts`. A native client must implement those drawing operations. For a low-memory device, load the current and next visible strips at display resolution, recycle offscreen textures, and bake the bridge and road geometry into reusable tiles. Skip the personal marquee when there is no local profile context.

## Traffic and signs

The additional vehicle sheets are `commuters.png`, `workday.png` and `visitors.png`. Each matching array in the journey file contains source rectangles in the same format as `fleet`. Multiply the lane width by the corresponding entry in `sizes`. Use a stable choice for each moving slot so the vehicle keeps its appearance through its whole pass. The far coastline extends `coastOverlap` units behind adjacent buildings on either side of a bridge. Paint the water after distant strips and before street-level buildings. For a strip with an `alternate`, swap that image on alternate laps.

Continue Watching artwork is profile-specific. The player reads up to six distinct backdrops or posters from its existing Continue Watching query when City starts. Keep those images in the active renderer only. Never write them to the shared manifest. The rooftop sign disappears and highway signs show directions if artwork is unavailable.

## The apps

The Android app and its TV mode show this same screensaver rather than drawing their own: `/player/screensaver-embed` is a page of just the screensaver, served to anyone (it shows nothing personal) and loaded in a web view through the paired connection. `?scene=<id>` picks the scene and `audio=1` turns its sound on. The page asks the app for its preferences and closes itself through `window.SoulSyncHost` (`prefs()`, `close()`) when the app provides it. An older server without the page answers 404, and the app then keeps the screensaver off.

## The TV apps' pack

The Roku app (`soulsync-roku`, `components/city`) and the Shield's native screensaver draw City themselves, without a browser. They don't redraw the street from `journey.json`: they read a pack baked from this renderer, served at `/static/screensaver/roku/` (Support/API.md, "Soul City for the TV apps"). The layout is a contract between the server and both apps. Add to it; don't rename or move what's there.

How it's made (`scripts/screensaver_pack`):

* `bake_world.mjs` bundles `journey.ts` and `city-life.ts` with checked patches that leave out everything that moves on its own: walkers, the pony, lamp light, the castle hill and the cove cabin, the express, the lighthouse and the liner, and the saucer and its cow. A patch that no longer matches fails the bake. It freezes the clock and draws one lap (6 districts, 38,880 units) into 36 tiles of 1,080 units in a headless browser. There are two layers in draw order: `water` (the bays, night and day variants) and `world` (the street plane, night). Every tile is drawn at the same frozen moment, so tile edges meet.
* `pack.py` crops the tiles to their content and cuts every sprite the apps draw from the sheets at the width this renderer draws it. That covers vehicles with their lights and road glow (per lane, mirrored for a positive speed), sky traffic, the banner pass, the saucer, the cows, finds, the express, the castle hill, the cove, the lighthouse, the liner, towers, ridges and cirrus. It writes each at 1:1 (`fhd/`) and 2/3 (`hd/`). A light mask (`emit-<parent>-N`) covers its parent's whole box but only a few percent of it is lit, so it is also written trimmed, with its place in the box as fractions (`sprites[key].lit`). Draw that one: five whole masks a tile, screen high, halved the Roku's frame rate. It renders the mood (manifest `audio`, without the score's motifs) to a WAV and writes `city.json`, the index, and `pack.json`, the manifest with every file's sha256.
* `city.json` `events.herd` is the saucer's visit as the bake rolled it. The apps fly the same cow the bake left out.
* The pack version is `core/screensaver/roku_pack.source_fingerprint()`: a hash over the renderer files, the bake, `journey.json`, `manifest.json` and every art file the bake reads. It changes only when the city does.

Where it comes from:

* Docker: the image builds it in (`Dockerfile` stages `roku-city-bake` and `roku-city-pack`) at `webui/static/screensaver/roku`.
* CI: `.github/workflows/screensaver-pack.yml` bakes it on every change to its inputs, in the same images as the Docker stages (the Playwright image for the bake, `python:3.11-slim` for the pack; `tests/test_playwright_versions_agree.py` keeps the Playwright versions in step), so CI's pack and the image's match. On `dev` and `main` it publishes the prerelease `roku-city-<version>` (`soulsync-roku-city.zip` plus `soulsync-roku-city.json`, the manifest with the zip's sha256). Elsewhere it uploads a workflow artifact only. Only the publish job can write. Publishing is safe to repeat: the release is made as a draft, filled, checked (the json names the version, the zip matches its sha256) and only then published; a draft left by a cut-off run is finished, and a complete release is left alone. A tagged Docker publish attaches the same two files to the version release.
* A source install checks for the matching pack in the background at startup and on demand. If CI is still building the release, the startup worker retries every ten minutes while the last verified pack stays available. The server logs the requested and served versions under `soulsync.screensaver.roku_pack`. It verifies every SHA-256 checksum before installing the files in `<data folder>/screensaver-roku`. The pack is never committed.

To bake one by hand (Node 24, `webui/node_modules` with Playwright's Chromium, Python with Pillow and numpy):

```
node scripts/screensaver_pack/bake_world.mjs . /tmp/city-bake
python scripts/screensaver_pack/pack.py . /tmp/city-bake webui/static/screensaver/roku
```

A pack in `webui/static/screensaver/roku` (gitignored) is served while its version is the server's own: bake again after the city changes, or the server goes back to downloading. In a checkout without its own `webui/node_modules` (a worktree), set `SOULSYNC_NODE_MODULES` to another checkout's `webui/node_modules`.

## Roku

The channel is a standalone SceneGraph app with native image layers. Follow [Roku's screensaver requirements](https://developer.roku.com/dev/docs/screensavers) for publishing and playback restrictions. It draws City from the pack above. It ships only its own small effects: gradients, glows, the sun and moon, lamp light, beams, hills and stars. With no pack yet it shows its sky and hills with a line saying why.
