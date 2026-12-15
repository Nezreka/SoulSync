# SoulSync screensaver rendering

The player serves the art and scene descriptions under `/static/screensaver/`. Resolve paths relative to the configured SoulSync base URL, including any reverse proxy prefix.

* `manifest.json` contains the three scenes, their audio settings, sprites and layer definitions. Keep the active scene's assets in memory and release the previous scene when the replacement is ready.
* `journey.json` version 1 extends that manifest. The web bundle imports this file at build time. Rebuild the web UI after changing it. Native clients can fetch it alongside the main manifest. Use the base manifest alone when the extension is unavailable.
* The city route replaces the base city's generated buildings and traffic. Keep the sky, stars, holiday cast and weather. Sea and Voyage add the listed PNGs to their existing art.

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

## Roku

Use a standalone SceneGraph screensaver and native image layers. Follow [Roku's screensaver requirements](https://developer.roku.com/dev/docs/screensavers) for publishing and playback restrictions. The web canvas and Web Audio code run in the browser. The JSON and art alone do not constitute an installable Roku channel.
