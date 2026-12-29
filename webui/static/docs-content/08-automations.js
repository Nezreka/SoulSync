registerDocsSection({
    id: 'automations',
    needs: 'automations.personal',
    title: 'Automations',
    icon: '🤖',
    pages: [
        {
            id: 'auto-overview',
            title: 'Overview',
            lede: 'Automations run SoulSync on autopilot — schedule maintenance, react to events, and chain workflows together with a visual builder.',
            body: `
Automations follow a simple **WHEN → DO → THEN** model: a trigger fires, an action runs, and optional follow-up steps (usually notifications) happen after.

![Automations list showing each automation's trigger, action and run status](auto-overview.jpg)

::: cards
### ⏰ Schedules
Run maintenance on a timer — process the wishlist every 30 minutes, scan the watchlist nightly, back up the database every few days.
### ⚡ Events
React the moment something happens — a download finishes, a new release is found, an import needs attention.
### 🔗 Chains
Fire custom signals from one automation and listen for them in another to build multi-step pipelines.
:::

The page has four places, as pills under the title:

- **Overview** opens on the next 24 hours: each dot is a run, in lanes for the pipeline, your own automations and housekeeping. Under it: what runs next, what needs attention, the playlists that sync on a timer (with their covers), and what ran last
- **All automations** lists every one as a row, in sections: Operations, your groups, My Automations, Maintenance. A row shows what it does in words (*Every day → Scan Watchlist*), what the last run did, and when it runs next, with a switch and **Run now**. Click a row to open it: its When, Do and Then, what the last run counted, its last runs, and **Edit**, **Run history**, **Duplicate**, **Move to group** and **Delete**. The chips across the top narrow the list: Needs attention, Scheduled, Event-driven, Switched off
- **Activity** shows the last 24 hours by automation, trouble first, over a week of runs by day. A row opens that automation's run history. Under it, **Notes that didn't go out** lists every note still waiting to retry and every one that gave up, with why, and admins can **Replay** one
- **Guides** holds the Automation Hub

**Needs attention** counts the last day, not only the last run. An automation that failed most of its runs and then worked once still shows there, with what went wrong.

Run history keeps an automation's last 100 runs and everything from the last 7 days.

SoulSync ships with [system automations](#auto-system) that handle routine maintenance out of the box — you can tune them, but you never have to build the basics yourself.

> [!TIP]
> New to automations? Start with a **Notify Only** action on an event trigger (like **Track Downloaded**). You'll see exactly when it fires, then swap in a real action once you're confident.
`
        },
        {
            id: 'auto-builder',
            title: 'Builder',
            lede: 'Build automations visually: pick a trigger, an action, and optional follow-ups.',
            body: `
Click **+ New Automation** to open the builder. Blocks from the sidebar drop into three slots:

::: steps
1. **WHEN** (trigger) — the event or schedule that starts the automation.
2. **DO** (action) — the task to perform. You can add a delay (in minutes) before it executes.
3. **THEN** (follow-ups) — up to 5 post-actions that run after DO completes, typically notifications or signals.
:::

![Automation builder with WHEN, DO and THEN slots](auto-builder.jpg)

## Conditions

Add **conditions** to a trigger to filter which events actually fire the automation. Match mode is **All** (AND) or **Any** (OR), with operators like \`contains\`, \`equals\`, \`starts with\`, and \`not contains\`.

For example, a **Track Downloaded** trigger with the condition \`artist contains "Miles Davis"\` only fires for Miles Davis downloads — perfect for targeted notifications.

## Groups

Automations can be organized into named **groups** (e.g. "Nightly Operations", "Download Alerts") to keep a long list tidy. Groups are just labels — they don't change behavior.

> [!NOTE]
> The same builder drives both music and video automations. On the video side it shows video triggers and actions; the concepts are identical.
`
        },
        {
            id: 'auto-triggers',
            title: 'All Triggers',
            lede: 'Every event and schedule that can start an automation.',
            body: `
![Builder with the trigger picker open](auto-triggers.jpg)

## Time-based

| Trigger | What it does |
|---------|--------------|
| **Schedule** | Repeating interval — every N minutes, hours, or days |
| **Daily Time** | Every day at a specific time |
| **Weekly Schedule** | Specific days of the week at a set time |
| **Monthly Schedule** | Once a month on a chosen day |
| **App Started** | Fires when SoulSync starts up |

## Download events

| Trigger | What it does |
|---------|--------------|
| **Track Downloaded** | A track finishes downloading |
| **Download Failed** | A track permanently fails to download |
| **File Quarantined** | AcoustID verification rejects a download |
| **Batch Complete** | An album or playlist batch download finishes |
| **Soulseek Logged Out** | slskd loses its Soulseek login (a server ban, a reconnect). Once per logout; pair it with a notification to hear about it on your phone |
| **Soulseek Logged Back In** | slskd is logged in again; \`was_out_minutes\` says for how long |

## Library & maintenance

| Trigger | What it does |
|---------|--------------|
| **Library Scan Done** | A media server library scan finishes |
| **Database Updated** | A library database refresh finishes |
| **Quality Scan Done** | Quality scan finishes (includes counts of quality-met vs low-quality) |
| **Duplicate Scan Done** | Duplicate cleaner finishes (files scanned, duplicates found, space freed) |
| **Maintenance Finding Raised** | A library maintenance job raises a new finding |
| **Maintenance Scan Done** | A library maintenance scan finishes |

## Watchlist & wishlist

| Trigger | What it does |
|---------|--------------|
| **New Release Found** | A watchlist scan finds new music |
| **Watchlist Scan Done** | The full watchlist scan completes |
| **Artist Watched** | An artist is added to the watchlist |
| **Artist Unwatched** | An artist is removed from the watchlist |
| **Wishlist Item Added** | A track is added to the wishlist |
| **Wishlist Processed** | Auto-wishlist processing finishes |

## Playlists & discovery

| Trigger | What it does |
|---------|--------------|
| **Playlist Synced** | A playlist sync completes |
| **Playlist Changed** | A mirrored playlist detects changes from the source |
| **Playlist Mirrored** | A playlist is mirrored for the first time |
| **Discovery Complete** | Playlist track discovery finishes |

## Import

| Trigger | What it does |
|---------|--------------|
| **Import Complete** | An album or track import finishes |
| **Import Needs Attention** | The import watcher leaves an item waiting for review |

## Requests & issues

| Trigger | What it does |
|---------|--------------|
| **Music Request Approved** | A music request is approved |
| **Music Request Declined** | A music request is declined |
| **Music Request Arrived** | A requested item becomes available |
| **Issue Reported** | A new issue is filed |
| **Issue Status Changed** | An issue's status changes |
| **Issue Reply** | Someone replies to an issue |

## Special

| Trigger | What it does |
|---------|--------------|
| **Signal Received** | A custom signal fired by another automation's THEN step |
| **Webhook Received** | An external POST hits the automation webhook endpoint |
`
        },
        {
            id: 'auto-actions',
            title: 'All Actions',
            lede: 'Every task an automation can perform.',
            body: `
![Builder with the action picker open](auto-actions.jpg)

## Wishlist & downloads

| Action | What it does |
|--------|--------------|
| **Process Wishlist** | Retry downloads — all (alternating albums and singles), albums only or singles only on every run, and which release types to retry |
| **Clean Up Wishlist** | Remove duplicate or already-owned tracks from the wishlist |
| **Search & Download** | Search for a query and download the result |
| **Seeding Sweep** | Release music torrents once seed goals are met |

## Watchlist & discovery

| Action | What it does |
|--------|--------------|
| **Scan Watchlist** | Check watched artists and followed labels for new releases |
| **Scan Watchlist Podcasts** | Check watchlisted podcasts for new episodes and prune expired ones |
| **Scan Audiobook Library** | Index audiobook folders and loose files |
| **Update Discovery** | Refresh the discovery artist pool |

## Library

| Action | What it does |
|--------|--------------|
| **Scan Library** | Trigger a media server library scan. After downloads, Plex, Jellyfin and Navidrome scan only the album folders that changed; a schedule or a manual run scans everything |
| **Update Database** | Refresh the library database (incremental or full) |
| **Update Database (Hourly)** | Lightweight incremental refresh that catches files added outside SoulSync |
| **Deep Scan Library** | Full library comparison without losing enrichment data |
| **Run Quality Scan** | Scan for low-quality audio files |
| **Run Duplicate Cleaner** | Scan for and remove duplicate files |
| **Clear Quarantine** | Delete all quarantined files |
| **Clear Quarantine + Empty Recycle Bin** | Combined destructive cleanup sweep |

## Playlists

| Action | What it does |
|--------|--------------|
| **Refresh Mirrored Playlist** | Re-fetch playlist tracks from the source (one or all) |
| **Sync Playlist** | Sync a specific playlist to your media server |
| **Discover Playlist** | Find official metadata for playlist tracks |
| **Playlist Pipeline** | Full pipeline for mirrored playlists (refresh → discover → sync) |
| **Personalized Playlist Pipeline** | Sync personalized/generated playlists |

"All mirrored playlists" covers the playlists of the profile that owns the automation. On an admin's own **Playlist Pipeline** or **Refresh Mirrored Playlist**, **For every profile** (under the "all" box) also runs every other profile's mirrored playlists, each one refreshed with its owner's source logins and synced as its owner, so one schedule keeps a household's mirrors up to date. It leaves alone what someone already decided: disabled profiles and the guest profile, a profile with its own "all mirrored playlists" automation (on or paused), and any playlist with its own schedule or with its auto sync paused. The run's log and history line say what happened for each profile. A member's automation never reaches past its owner, whatever it has saved.

## Listening history

| Action | What it does |
|--------|--------------|
| **Import Last.fm Listening** | Pull listening history from Last.fm (supports full backfill) |
| **Import ListenBrainz Listening** | Pull listening history from ListenBrainz |

## Maintenance

| Action | What it does |
|--------|--------------|
| **Refresh Beatport Cache** | Scrape the Beatport homepage and warm the data cache |
| **Clean Search History** | Remove old Soulseek searches (keeps the 50 most recent) |
| **Clean Completed Downloads** | Clear completed downloads and empty directories from the input folder |
| **Full Cleanup** | Quarantine, download queue, import folder, and search history in one sweep |
| **Backup Database** | Create a timestamped, verified backup of the music database, and of the player, audiobook and games databases and the in-game saves with it (the newest ones kept, as many as Settings > System > Backups says: five unless changed) |

## Utility

| Action | What it does |
|--------|--------------|
| **Run Script** | Execute a custom script |
| **Notify Only** | No action — just fire the THEN notifications. Great for testing triggers. |
`
        },
        {
            id: 'auto-then',
            title: 'Then-Actions & Signals',
            lede: 'What happens after the action: notifications, webhooks, and signal chaining.',
            body: `
After the DO action completes, up to **5 THEN actions** run:

![Builder showing the THEN follow-up actions area](auto-then.jpg)

- **Discord Webhook** — post a message to a Discord channel
- **Pushbullet** — push notification to phone or desktop
- **Telegram** — send a message via a Telegram bot. Tick **Send the cover or poster as a photo** and it arrives as a picture with your message under it, on any event that has an \`{image_url}\`. An \`{image_url}\` in the message itself is then left out, the picture is already there
- **ntfy** and **Gotify** — your own push server
- **Webhook** — POST to any URL (feed a dashboard, bot, or your own scripts)
- **Fire Signal** — emit a custom named signal that other automations can listen for via the **Signal Received** trigger

## When a note doesn't go out

Every note is written down before it's sent. If the other end is down, slow or busy (no connection, a timeout, a 5xx, a rate limit) it tries again 1, 2, 4, 8 and 16 minutes later. If it still fails, or it never could work (a 404, a wrong token, a missing URL), it stops and waits on **Activity** under **Notes that didn't go out**, with the reason. Fix the step, then press **Replay** (admins) to send it again.

The run says so too: a note that's waiting to retry shows as *Discord queued, will retry* in the run's result, never as sent.

A member's own automations still send only to public addresses, checked again on every retry.

## Secrets

Webhook URLs, tokens, passwords and custom header values are encrypted where they're saved and show masked in the builder: \`https://discord.com/••••a1b2\`. Leave a masked field alone and the saved value is kept; type over it to change it. **Test** on a saved step uses the saved value.

## Message variables

All notification messages support **variable substitution**: \`{name}\`, \`{status}\`, \`{time}\`, \`{run_count}\`, \`{profile}\` (whose event it was), plus the trigger's own variables (e.g. \`{title}\`, \`{artist}\` on download events). Hover a variable chip, or open **What these mean** under them, for what each one holds. Music and video share one list.

\`{release_type}\` says what it is: Album, EP or Single on **New Release Found**, and Movie, Episode, Season, Show or Video on the video events. \`{releases_typed}\` names each new release with its type, e.g. *Homecoming (Single), Kintsugi (Album)*. It's a condition too, so a step can be for albums only.

Download and import events also tell you where things landed and what they are:

| Variable | What it holds |
|---|---|
| \`{path}\` | The file in your library (the album folder for an album import, the video file on the video side) |
| \`{album_path}\` | The album folder it landed in |
| \`{lib2_track_id}\`, \`{lib2_album_id}\`, \`{lib2_artist_id}\`, \`{lib2_file_id}\` | Its ids in your library |
| \`{musicbrainz_track_id}\`, \`{musicbrainz_album_id}\`, \`{musicbrainz_artist_id}\`, \`{isrc}\` | Its MusicBrainz ids and ISRC, when known |

**Test Notifications**: use the test button next to any notification THEN step to send a test message before saving — it verifies your webhook URL, API key, or bot token actually works.

## Signal chaining

**Fire Signal** + **Signal Received** lets you build multi-step workflows: the first automation finishes its action, fires a signal like \`overlays_done\`, and a second automation listening for that signal picks up where it left off.

**Fire Signal** takes one config field: **Signal Name** (a text input with signal-name validation). When it fires, the automation's action result rides along as the event data — so the listening automation's notification templates can use the original trigger's variables.

> [!NOTE]
> Chains are safe by design: cycle detection (DFS) prevents infinite loops, chains cap at **5 levels** deep, and there's a **10-second cooldown** between signal fires.

## Run Script

**Run Script** executes a shell or Python script from your **scripts folder** (path set by the \`scripts.path\` config, default \`./scripts\`) after the action completes. The builder shows a dropdown of the scripts actually present in that folder.

::: steps
1. Drop scripts (any executable, \`.py\`, or \`.sh\`) into the scripts folder.
2. Add **Run Script** as a THEN step and pick the script from the dropdown.
3. The script runs with a configurable timeout (default 60 seconds, hard-capped at 300).
:::

Scripts receive SoulSync context as environment variables:

| Variable | Contents |
|----------|----------|
| \`SOULSYNC_EVENT\` | The triggering event type (when fired by an event) |
| \`SOULSYNC_AUTOMATION\` | The automation's name |
| \`SOULSYNC_SCRIPTS_DIR\` | Absolute path to the scripts directory |

\`.py\` files run with \`python\`, \`.sh\` with \`bash\`, anything else executes directly — with the scripts folder as the working directory. Stdout (first 2000 chars) and stderr (first 1000) are captured into the run log; exit code 0 marks the step completed, anything else marks it failed.

> [!IMPORTANT]
> Scripts run as the SoulSync process user with no sandbox — only put scripts there you wrote or trust. A path-traversal guard blocks \`..\` and symlink escapes: the resolved script must live under the scripts directory or it refuses to run.
`
        },
        {
            id: 'auto-history',
            title: 'Execution History',
            lede: 'See what ran, when, and what happened.',
            body: `
Each automation card shows its **last run time**, **run count**, and last result. For scheduled automations, a **countdown timer** shows when the next run will occur.

![Automation execution history](auto-history.jpg)

- **Run Now** executes any automation immediately, regardless of schedule. The result updates on the card in real time, and running automations display a glow effect.
- **Stall detection**: if an action runs for more than 2 hours without completing, its progress is marked **Timed out** in the log — nothing is killed, it's just flagged so you can see the run stalled.
- **Run history** — click **N runs** on any automation card to open its **Run History** modal: the last 50 runs, newest first, each with a status badge (completed, failed, running, …), how long ago it started, its duration, a result summary, and expandable log lines. When there are more than 50 runs, the footer shows "Showing X of Y runs".

> [!TIP]
> Debugging a misbehaving automation? Click **N runs** on its card and expand the failed run's log lines — then look at the app logs for the full story.
`
        },
        {
            id: 'auto-system',
            needs: 'admin',
            title: 'System Automations',
            lede: 'Built-in maintenance automations that keep SoulSync healthy out of the box.',
            body: `
SoulSync ships with built-in **system automations** that handle routine maintenance. You can enable/disable them and adjust their schedules, but you can't delete or rename them.

![System automations](auto-system.jpg)

| Automation | Schedule |
|------------|----------|
| Auto-Process Wishlist | Every 30 minutes |
| Auto-Scan Watchlist | Every 24 hours |
| Auto-Scan Podcasts | Every 6 hours |
| Auto-Process Audiobook Wishlist | Every hour |
| Auto-Scan Audiobook Authors | Every 24 hours |
| Auto-Scan Audiobook Library | Every 24 hours |
| Empty Audiobook Recycle Bin | Every 24 hours |
| Auto-Scan After Downloads | On batch complete, and once after files were moved |
| Auto-Update Database After Scan | On library scan completed |
| Auto-Update Database (Hourly) | Every hour |
| Refresh Beatport Cache | Every 24 hours |
| Clean Search History | Every hour |
| Clean Completed Downloads | Every 5 minutes |
| Seeding Sweep | Every 30 minutes |
| Last.fm Listening Sync | Every hour |
| ListenBrainz Listening Sync | Every hour |
| Auto-Deep Scan Library | Every 7 days |
| Auto-Backup Database | Every 3 days |
| Full Cleanup | Every 12 hours |
| Weekly Cleanup | Every 7 days (off by default — it deletes files) |

> [!WARNING]
> **Weekly Cleanup** is seeded switched off because it permanently deletes files (quarantine + recycle bin). Turn it on only if you want fully automatic destructive cleanup.

> [!TIP]
> Don't duplicate what the system rows already do. To get notified about a system run, add a THEN notification to the system automation itself. To change cadence, edit its schedule — no new automation needed.
`
        },
    ]
});
