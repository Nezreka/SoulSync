# SoulSync screensaver rendering

The player serves the art and scene descriptions under `/static/screensaver/`. Resolve paths relative to the configured SoulSync base URL, including any reverse proxy prefix.

* `manifest.json` contains the three scenes, their audio settings, sprites and layer definitions. Keep the active scene's assets in memory and release the previous scene when the replacement is ready.
* `journey.json` version 1 extends that manifest. The web bundle imports this file at build time. Rebuild the web UI after changing it. Native clients can fetch it alongside the main manifest. Use the base manifest alone when the extension is unavailable.
* The city route replaces the base city's generated buildings and traffic. Keep the sky, stars, holiday cast and weather. Sea and Voyage add the listed PNGs to their existing art.

## City

Scale uniform scene units by display height divided by 1080. Use elapsed animation seconds and pause the clock while hidden. The world moves left by `speed * elapsed` units. District number `i` starts at `i * block`. Use the index modulo the route length to select its name. Allow a negative index for the previous district.

For each matching strip, draw `asset + ".png"` with its lower left corner at `((i * block - speed * elapsed) * parallax + left, bottom)`. Preserve the image's aspect ratio at the specified width. Cull by the strip bounds, since a distant strip can remain visible past a district boundary. Draw the coast over the skyline, then the street and traffic. Each fleet entry is a source rectangle in fleet.png measured in pixels as [left, top, width, height]. Vehicles face left. Mirror for a positive lane speed and anchor tires at `1080 - groundOffset`.

The web renderer draws additional geometry, lighting, weather and clues in `journey.ts` and `engine.ts`. A native client must implement those drawing operations. For a low-memory device, load the current and next visible strips at display resolution, recycle offscreen textures, and bake the bridge and road geometry into reusable tiles. Skip the personal marquee when there is no local profile context.

## Roku

Use a standalone SceneGraph screensaver and native image layers. Follow [Roku's screensaver requirements](https://developer.roku.com/dev/docs/screensavers) for publishing and playback restrictions. The web canvas and Web Audio code run in the browser. The JSON and art alone do not constitute an installable Roku channel.
