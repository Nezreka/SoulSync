registerDocsSection({
    id: 'import',
    needs: 'music.import',
    title: 'Import Music',
    icon: '📥',
    pages: [
        {
            id: 'imp-setup',
            needs: 'admin',
            title: 'Import Folder',
            lede: 'Drop audio files in a folder — or upload from your browser — and SoulSync identifies and files them.',
            body: `
Set your **import folder path** in Settings → Library → Folders. Drop audio files you want to import into it. Album folders (e.g. \`Artist - Album/\`), loose files that share an album tag, and single files each become one item in the inbox.

You can also **upload from the browser**: drop files or a folder anywhere on the list, or use **Add files** / **Add a folder**. A dropped folder keeps its name, so an album lands as one item.

![Import page header with the import folder path and Add files drop strip](imp-setup.jpg)

The strip under the page header shows the folder, how many items and files are in it, and the auto-import switch.

![Import inbox showing the items waiting in the import folder](imp-staging.jpg)

> [!TIP]
> **Files not showing up?** The page says so when it cannot read a folder. On a bind mount that is nearly always ownership: the folder's owner has to match the container's PUID/PGID (TrueNAS datasets are usually owned by the \`apps\` user, uid 568, while the container defaults to 1000).
`
        },
        {
            id: 'imp-workflow',
            title: 'The Inbox',
            lede: 'One row per item, with its state and the actions it earns.',
            body: `
![Import inbox rows with their states and per-item actions](imp-workflow.jpg)

| State | Meaning |
|-------|---------|
| **Waiting** | Nobody has looked at it yet. Auto-import will, or you can identify it yourself. |
| **Needs review** | A probable match (70–90%). Approve it, fix it in the matcher, or dismiss it. |
| **Needs identifying** | Tags, folder name, and fingerprint all came up empty. Identify it in the matcher. |
| **Importing** | Tagging and moving files, with the live track list. |
| **Failed** | The import did not finish. Retry it, or fix the match. |
| **Imported** / **Dismissed** | History. |

**Needs attention** is the default filter and shows only what needs a person. Tick rows to approve, dismiss or remove them, or to import what has no match straight from its own tags. The bin at the end of a row takes its files out of the import folder; they go to the deleted files, where an admin can put them back. Dismiss leaves the files where they are. The keys \`a\`, \`d\` and \`del\` answer for the ticked rows, or for the row \`j\`/\`k\` stand on. **Show files** opens the per-file list with length, bitrate, and size.

Keyboard: \`j\`/\`k\` move, \`x\` tick, \`a\` approve, \`d\` dismiss, \`Enter\` opens the matcher.

The **Import Needs Attention** automation trigger fires whenever the watcher leaves something for you, so a notification can reach you without opening the page.
`
        },
        {
            id: 'imp-auto',
            needs: 'admin',
            title: 'Auto-import',
            lede: 'Let the watcher identify and import high-confidence matches on its own.',
            body: `
With the switch on, a watcher checks the folder on a timer, identifies each item from its tags, folder name, or AcoustID fingerprint, matches the files to the release's tracklist, and imports anything above the **confidence line** on its own.

![Auto-import switch in the Import page header strip](imp-auto.jpg)

- Between 70% and the confidence line, it **waits for review**
- Below 70%, it **needs identifying**

A folder imports as one album. When the release it picked is missing some of the folder's songs, the same album's other editions are tried first, and the one that holds the most of the folder wins. Files no edition holds stay in the import folder, and **What happened** on the row lists each one with the reason. **Retry** and **Fix match** keep what's left on the release the rest of the folder went to, so the album never ends up split over two releases in your library.

The gear opens the settings: the confidence line, how often the folder is checked, whether matches import without asking, and which quality profile they are checked against.

**Clear finished folders** in there removes a folder from the import folder once every song in it was imported or is in your library already. Covers, cue sheets and logs go with it. Anything else in the folder keeps it.
`
        },
        {
            id: 'imp-cleanup',
            title: 'Clean Up Finished Folders',
            lede: 'Clear away what older imports left in the import folder.',
            body: `
**Clear finished folders** only acts when an import ends. For everything that was finished before you switched it on, open **History** on the Import page and press **Clean up finished folders…** (it's in the settings too).

SoulSync goes over every finished folder and compares each song with your library as it is now. A song can go when your library has the same recording on the same release, in a file that's there, opens, is as long and is at least as good. Open a folder to see its songs, where your library has each one, and why the others stay:

- It isn't in your library, or only on another release
- More than one song in your library could be it
- Your library's file is missing, damaged or not as long
- The one in the import folder is better, or doesn't open

Nothing is picked for you. Tick what should go and press **Delete**. Each song is checked once more right before. **There's no recycle bin for this**: the files are gone for good, your library's own files stay.
`
        },
        {
            id: 'imp-matching',
            title: 'The Matcher',
            lede: 'Match your files to the right release, track by track.',
            body: `
**Identify**, **Fix match**, and the per-file "Open in the matcher" link all open the same page: the release on the left, its tracklist on the right.

- **Release** — the pick, with the other candidates under it. Click one to swap. Search when none fit; pick a specific source to bypass the primary one.
- **Tracks** — each release track beside the file matched to it, with the file's own length and bitrate. A length that differs from the release is flagged.
- **Files without a track** — drag one onto a track, or tap it and then the track. The × takes a file off a track.

Under the table, **before it imports**: where each file will land on your naming template, which tags the release will change, and which tracks your library already has (kept or replaced by quality). **Show details** lists it per track.

**Import** tags the matched files with the release's metadata (title, artist, album, track number, cover art) and moves them into your library on the standard file template. Files without a track stay in the import folder.

![The matcher pairing release tracks with your files](imp-matching.jpg)
`
        },
        {
            id: 'imp-singles',
            title: 'Singles',
            lede: 'Single files get the same matcher with track candidates instead of releases.',
            body: `
A single file gets the same matcher with track candidates instead of releases. Pick the track it is and import, or pick nothing and it imports from its own tags. A song with an album tag opens on releases; **Search for the song instead** switches over.

No catalogue has the release? Pick none: the right side lists the files with the tags they carry, and **Import** takes them in like that, as one album. With a release picked, **Use their own tags** gets you there.

![The matcher in singles mode with track candidates](imp-singles.jpg)
`
        },
        {
            id: 'imp-textfile',
            needs: 'music.playlist_sync',
            title: 'Import from Text File',
            lede: 'Turn a CSV, TSV, TXT, or M3U playlist into a mirrored playlist on the sync page.',
            body: `
The sync page's **Import Playlist from File** tab takes a **CSV**, **TSV**, **TXT**, or **M3U/M3U8** file and mirrors it as a playlist (source \`file\`):

::: steps
1. Drop the file on the tab or browse to select it. It's parsed entirely in the browser — nothing is uploaded.
2. Tune the reading: for **TXT** files pick the line format (**Artist - Title** or **Title - Artist**) and the separator — \` - \` , \` — \`, \`|\`, or \`/\`. For **CSV/TSV**, the column delimiter (tab, semicolon, or comma) is sniffed automatically, then map columns to **Track**, **Artist**, **Album**, **Duration**, or **Skip**.
3. Preview every parsed row, give the playlist a name (M3U files pre-fill it), and import — the playlist lands in your **mirrored playlists** on the sync page, ready to match and download.
:::

![Add a playlist from a CSV, TSV, TXT or M3U file](imp-textfile.jpg)
`
        },
    ]
});

registerDocsSection({
    id: 'player',
    needs: 'music.access',
    title: 'Media Player',
    icon: '▶️',
    pages: [
        {
            id: 'player-controls',
            title: 'Playback Controls',
            lede: 'An always-available sidebar player plus a full-screen Now Playing experience.',
            body: `
The sidebar media player is always visible when a track is loaded. It shows album art, track info, a seekable progress bar, and playback controls (play/pause, previous, next, volume, repeat, shuffle).

![Mini-player pill with album art, progress bar and playback controls](player-sidebar.jpg)

Click the sidebar player to open the **Now Playing modal** — a full-screen experience with large album art, ambient glow (dominant color from cover art), a frequency-driven audio visualizer, and expanded controls.

![Now Playing view with large album art and ambient glow](player-nowplaying.jpg)

**The manager and the web player share the sound.** Music you started in the manager plays on when you open the player (\`/player\`) and has its controls in the bar at the bottom there. Music from the player plays on when you go back, in a small player at the bottom of the manager. Only one of them plays at a time: start a show or a song on one side and the other side stops. **Back to SoulSync** takes you to the page you opened the player from. A film or episode stops when you leave the player and keeps your place.

**Visuals** move to the music behind Now Playing: eighteen of them, in the sidebar player's **Settings** tab and under the visuals button of the web player. **V** goes to the next one.

**MilkDrop** is one of them, the Winamp classic with 470 presets. It moves to another preset by itself on the beat: every 15 or 30 seconds, every minute, with each song, or never. **H** is the next preset and **Shift+H** the one before. Mark the ones you like and turn on **Only favourites** to stay with those. It's downloaded the first time you pick it (about 0.8 MB) and needs WebGL 2; without that you see Aurora. Some presets flash, so pick another visual if that bothers you. With reduced motion on it runs slower and calmer.

**Skins** change what Now Playing looks like in the web player: the disc button at the top, or **S**. There are 47: turntables, cassettes, tape machines, CDs, level meters, radio dials, instant photos, posters, a snow globe, big letters or the plain cover. A click puts one on, and the player beside the list shows it with your song. Most of them can be used: lift the arm and put it down somewhere else on the record, wind the tape, turn the dial. A click beside that plays and pauses, and everything stands still when the music does, or when reduced motion is on.

**Desktop 95** and the four after it turn the whole player into a 1995 window. The tabs are **Picture** (the cover in 2, 16 or 256 colours), **Monitor** (lamps, a scope, stars, a maze, pipes or your covers, all moving to the music; a click on it fills the window), **Lyrics** and **About**. Everything else is in the **Song**, **Sound** and **View** menus. Drag the window by its title bar, double-click it to fill the screen. When you leave the mouse alone the monitor becomes a screen saver, which **View** can turn off.

**Pocket Chalk** and the four after it are a small player with a wheel. Go round it with a finger, a mouse or the mouse wheel: in a list that moves the line, on the song it's the volume, and after a press of the middle key it finds a place in the song. The middle key also goes on to the big cover and the words; hold it for what the song can do, like adding it to a playlist or starting radio. **MENU** goes back, and held it goes to the first list. From there you reach your playlists, artists, albums, mixes and stations, books and podcasts, what's up next, **Extras** (the moving pictures and a game of bricks) and **Settings** (shuffle, repeat, AutoMix, sleep timer, a clicker for the wheel). **Hold** at the top turns the wheel off. On a keyboard the arrows are the wheel, **Enter** is the middle key and **Backspace** is MENU. The last two have the old glass of two colours. These five stay on for audiobooks and podcasts too.

**Silver Stack** and the four after it are a stack of hi-fi. The **disc deck** has the cover going round behind its window and a display you can drag to another place in the song. Click the time for how much is left, **LIKED** to like the song, **SLEEP** for the sleep timer, and press **DISP** for the line being sung, what the file is, or the time of day. The **equalizer** is SoulSync's own: the ten sliders are its bands, the lamps beside them show how loud each part of the song is, the two arrows go through the presets and your own curves, and **MORE** opens all of it. If a curve is on, moving a slider turns its shape into ten sliders; the curve itself stays in your list. On the **amplifier** the needles are the left and right of the song, the small knobs are the effects, and the big one is the volume (the marks after 100% light up in another colour). Pull a knob up or down, turn the mouse wheel over it, or use the arrow keys. **SPEAKERS** plays it on something else, **MENU** has everything a song can do, and **POWER** puts the player away while the music goes on. The triangle on the deck (or **Q**) brings out what's next, and **L** the words.

**Change this one** sets a skin's background, colours, letters, corners and seek bar. The first change to one of ours makes a copy that's yours, kept in this browser. **Save as a file** and **Open a file** take a skin to another browser or to the phone app, and **Share with everyone here** puts it in everybody's list on this server; whoever leaves the list with your skin on keeps a copy. A few skins only work in the app so far, and the list says so when you open the file of one.

**When a video ends with nothing after it**, the player goes back to its page after 10 seconds: an episode to its show, on that season with the episode picked out; a movie to its page; a YouTube video to its channel, on that video. The end screen says where it's going ("Back to Lost in 7"). Press any key, click or tap in that time and it stays on the end screen, so **Watch again** and the stars are still there. A video with no page (a home video, a YouTube video with no channel) just closes and leaves you where you played it. Something queued, or the next episode with autoplay on, plays as before, and the Live Guide never stops. Back from the page goes where you were before you pressed play. It works the same in the web player, the Android phone and TV app, and on Roku.

**Watched or unwatched, at any level.** The **⋯** menu (or a right-click or long press on a card) marks a film, an episode, a season, a whole show, a YouTube video, an audiobook, a podcast episode or a whole podcast, or a home video watched or unwatched; a YouTube channel's page marks all its videos. The label follows the check: something watched offers **Mark unwatched**, and a show part way through offers both. Either way it starts from the beginning next time and leaves Continue Watching, and the resume point on your Plex or Jellyfin account goes too. The phone, TV and Roku apps have the same marks.
`
        },
        {
            id: 'player-streaming',
            title: 'Streaming & Sources',
            lede: 'Audio streams the file on SoulSync disk — with a Navidrome fallback when it is not there.',
            body: `
Playback serves the **local file on SoulSync's disk**: the browser asks \`/api/library/play\` for a track and the audio streams from \`/stream/audio\`.

![Now Playing details pane showing the track's source and format](player-streaming.jpg)

- **Navidrome fallback** — when the file isn't on SoulSync's disk (e.g. the library isn't mounted into the container) and Navidrome is the active media server, playback falls back to streaming via Navidrome's own Subsonic-compatible stream API — no disk mount needed. Plex and Jellyfin have no such fallback, so their files must be reachable on SoulSync's disk.

The browser auto-detects which audio formats it can play. Album art, track metadata, and ambient colors are all pulled from your server in real time.

**Lyrics** in Now Playing come from the first place that has them:

1. the \`.lrc\` (synced) or \`.txt\` (plain) file beside the song
2. lyrics embedded in the file's own tags: ID3 USLT and synced SYLT (MP3), LYRICS or UNSYNCEDLYRICS (FLAC, Ogg, Opus), and the lyrics atom (M4A). Files tagged by beets or Picard often carry these only
3. LRClib

An \`[offset:]\` line in LRC lyrics is honoured, so lyrics that run early or late line up. When LRClib finds lyrics for a song in your library, SoulSync saves them as a \`.lrc\` (or \`.txt\`) beside the file, so the next play needs no lookup. It never overwrites a sidecar you already have, skips locked albums and folders it can't write to, and never changes the audio file. Turn it off in Settings, Library, Post-Processing: **Save lyrics the player finds as .lrc files beside library songs** (it's also off whenever .lrc files are turned off for downloads).

**Lyrics made with Whisper.** When LRClib has nothing for a song, SoulSync can write synced lyrics from the audio itself, on your server (Settings > Library > Tags, off by default). It uses the Whisper models from Library > Subtitles. Singing over a band is harder than speech: **large-v3** hears the most words, while the turbo and distil models are quicker but drop lines. Pick the model and the language for lyrics there too. **Separate the vocals first** splits each song into vocals and music (Sample Studio's separator) and transcribes only the vocals: far more words come through over a band, at the cost of about the song's own length on a server without a graphics card. **Skip the quiet parts first** runs a speech detector before transcribing, which saves time without a graphics card but can miss singing over loud music, so it's off unless you turn it on.
`
        },
        {
            id: 'player-queue',
            title: 'Queue & Smart Radio',
            lede: 'Manage the queue, or let Smart Radio keep the music going.',
            body: `
Add tracks to the queue from the Enhanced Library Manager or download results. Manage the queue in the Now Playing modal: reorder, remove individual tracks, clear what was played, or clear all.

**Play when it's ready.** While a song or an album downloads, its download window has a button: **Play when it's ready**, or **Add to queue when it's ready** while something plays. An album starts with its first song and the rest follow in order as they come in, with the songs you had already in their places. It never cuts off what's playing. Close the window and a note offers it once more; press the button again to take it back.

**Songs you don't have play too.** An album, a playlist or a mix plays all its songs, and an artist's page lists the releases you don't have after the ones you do: a song that isn't in your library is found online when its turn comes, in full when title, artist and length fit, else as a 30 second clip. It says **Not in your library** (or **30 s clip**), and **Get it** downloads it. The next one is looked for while the song before it plays; one nobody has is skipped. Nothing is saved to your library by playing it. It's for profiles that may search music, and a profile that hides explicit songs only hears clips that aren't explicit. **Play songs you don't have** in either player's settings turns it off.

**From your own music services.** When SoulSync is signed in to Qobuz, Tidal or Deezer (each has its sheet under Downloads › Sources), those songs play from that account first, whole and in its quality up to CD, on the web, the apps and the Roku. With more than one, they're asked in that order. The label then names the service, like **Not in your library · Deezer**. A song plays from YouTube as before when none of them has it or the plan ran out, and while a login is downloading or playing for someone else. **A second login, only for playing** in each sheet takes another account, so playing never waits for a download. Only the admin uses the server's logins, unless **Share my connected accounts** is on (System › Security); a profile that hides explicit songs never does. **Play songs you don't own from your music services** under Downloads › Policies › Music turns it off.

**Smart Radio** mode (toggle in the queue header) adds songs when the queue runs out: ones that sound like what just played, by artists like it, weighed by what you play. It follows where you've gone, so skipping about changes where it heads.

It's the same radio everywhere: the sidebar player, \`/player\`, stations and music apps. The songs come in an order that flows, one artist never twice in a row, nobody you blocked, and no Christmas songs in July.

In the player (\`/player\`), the music keeps going: when your queue is about to run out, songs like the last few you heard are added. Turn that off with **Keep the music going** in the player's settings. An album, an artist and a playlist have **Start radio** too, on their page and in their menu: a few of its songs set the direction. Every song's menu (right-click, or its ⋯) and the full-screen now playing have two more ways:

- **Start radio** plays the songs that sound like this one, by artists like its own, and never ends. A song the analysis hasn't reached is analysed on the spot. Started from the song that's playing, it keeps playing and the radio replaces what was queued after it.
- **Sonic adventure** asks for a song to end on and shows the way there first: the songs between sound like the way from one to the other. Pick how long it is, ask for **Another way**, then play it or keep it as a playlist. If one of the two songs can't be analysed, or isn't yours to play, it says so instead.

**The DJ** (the turntable in the player's bar and in full screen) picks what plays next from your library, by how the songs sound. Your own queue stays as it is, its songs go in between and carry a mark with the way they were picked:

- **Bridge**: a song between every two that leads from one to the next.
- **Sound-alikes**: after every song, the one that sounds most like it.
- **Two in a row**: every artist gets a second song.
- **Same mood**, **Same artist** and **Same years** stay with the song that's playing. Your queue waits until you switch them off.
- **Surprise me**: something else after every song.

Change it while it plays, and **Pick other songs** when you don't like the ones waiting. A song you move or bring back yourself is yours from then on. **Off** takes out the ones that haven't played. It only picks songs you may play, never an artist you blocked, and it needs the song analysis for most of its ways. In a listening room there's no DJ: the order belongs to everybody.

**Repeat modes**: Off → Repeat All (loop queue) → Repeat One. In \`/player\` one more press makes it an **endless song**: it jumps between moments of itself that sound alike, on the beat, and never ends. The first time SoulSync has to listen through the song, and it plays on meanwhile. A song that's very short or very long, has no steady beat, or never comes back to anything it played before just repeats, and a note says why. **Shuffle** plays the queue in random order, each song once. The line under the song always says what really comes next, and **Play next** and crossfade work while shuffling.

**Music quality** (Settings, Music) is the size songs are sent in to this browser: **Original** is the file as it is in your library, 320, 256 and 128 kbps are smaller copies your server makes, for a slow connection or one that counts what you use. It starts with the next song. The first time a song is played in a size the server makes the copy, after that it starts at once. A phone browser that can tell has a second choice for mobile data. Now Playing says what you hear and what it was made from, like \`AAC 256k · from FLAC 24/96\`.

**From one song into the next**: the mix button in \`/player\` Now Playing picks how. **Off** is gapless, **Smart Fades** fade where each song really ends and starts, and **Beat mix** mixes: the next song comes in on the beat, at this one's tempo, the bass changes hands halfway, and then it eases back to its own tempo. Songs without a steady beat fade, and songs from one album always run on as they do on the record.

**Shuffling the library** plays everything that matches, not the first few hundred: the whole library, a search, a letter, one artist or only your lossless songs. More songs are added as you go, and none comes back until all of them have played.

![The queue list inside Now Playing](player-queue.jpg)

**Changing what's next** in \`/player\`: open the queue in the bar at the bottom, or Up Next in full screen. Drag a song by its handle, or focus the handle, press Enter and move it with the arrow keys. The × takes a song out, **Clear** empties everything after the song that's playing, and **Flow order** sorts it by sound, key and tempo. A notice offers **Undo** after a removal, a clear or a new order. Songs you add go before the ones SoulSync added by itself to keep the music going. **Save** keeps the queue as a playlist, without the songs that were only added to keep the music going.

**Several songs at once**: every list of songs has **Select** in a song's menu, and a checkbox on each row while you point at it. Tick the ones you want, or hold Shift for a whole stretch, then play them, put them in the queue or add them to a playlist.

**Your playlists in the sidebar**: on a computer they're listed under the pages of \`/player\`, in the order of your shelf and with its folders. Drag a song onto one to add it, all the ticked songs together, or an album by its card. The list comes into view while you drag, and a notice offers **Undo** after. **Settings, Sidebar** hides it.

**A playlist by sound**: pick **By sound** under Sort on a playlist's page and its songs follow each other by sound, key and tempo. A line says how many songs it could go by (songs that aren't in your library, or haven't been analysed yet, stay behind the song they're behind now). **Keep this order** makes it the playlist's own, for playlists you can edit.

**Songs that would fit** are at the bottom of every playlist you can edit, each with its reason. The play button plays one from your library, **Add** puts it in the playlist.

**The sleep timer** gets quieter over its last 30 seconds. Your volume is back where it was the next time you press play. **End of this** stops when the song, film or book is over, without a fade. (Safari on an iPhone or iPad doesn't let a page change the volume, so there it just stops.)

## Your other browsers

Playing something in another tab, or on another computer of yours? The player shows it in a bar at the bottom while nothing plays here, and in the devices menu at any time. Open it to pause, skip, seek, change its volume, see its queue and jump to a song. **Move it here** stops it there and goes on here from the same moment.

You only see your own profile's browsers. A channel or a listening party can't be moved, and the guest profile has none of this.

## Listen together

**Listen together** in the menu of an album, a playlist or a mix, or in the player while music plays, starts a listening party: everyone hears the same song at the same moment, each on their own device. Pick who to invite, and who adds songs: only you, everyone, or others suggest and you take what you like. Who's listening, the queue and a chat are one press away.

For a room with one set of speakers, set **Who hears it** to **One device**. That makes it a jukebox: only the device that started it plays. Everyone else opens it (or scans its code, no account needed) and picks songs, from a song's More menu or the search on the guest page. What people pick comes before the songs it began with, and they take turns, so one person can't fill the queue. If you also open it on your phone, it stays quiet there, and **Play it here** moves the music over. The jukebox ends when the device that plays leaves. This isn't the jukebox in Chat, which plays YouTube.

Music that's running shows under **Listening together** on the watching page, for anyone who may join. Pausing on your own only pauses you: press play and you're back where everyone is. If the host leaves, somebody else takes over. A song a profile isn't allowed to hear stays silent for that profile, without its name.

People without an account can come too. As the host, open the party and press **Make a link** under **People without an account**, then send the link or let them scan the code. They type a name and listen in their browser, on a phone or a computer. They hear the songs of this party and nothing else, they can chat, and where you let others add songs they can search your music or look through your artists and albums, and suggest or add some. If the link might be passed on, press **Ask for a PIN**: then a guest types those four digits too, and **New PIN** makes other ones. Who is in already stays. They can't skip or pause for the others. The × beside someone's name asks them to go, **Turn the link off** takes out everyone who came by it, and the link ends with the party. Making one needs **Share links** in your permissions; admins always have it.
`
        },
        {
            id: 'player-collection',
            title: 'Albums, Artists & Playlists',
            lede: 'Credits, reviews, favorites, folders, and playlists from a setlist or a drive.',
            body: `
## Who made it

Open an album in the player and scroll down: **Credits** names the players, writers, producers and engineers MusicBrainz knows, and what its songs sample or were sampled in. Click a name to see everything that person worked on, the songs and albums you have first. An album MusicBrainz doesn't know yet has no credits.

**Reviews** come from CritiqueBrainz, on albums and artists, with a link to write your own there.

## Explore

**Music › Explore** is for finding something else: a city, a record label, a producer, a year, the artists around one you play. The cards closest to what you play come first, then a step away from it, then new ground, and some fit the time of the day. Pick a genre or how far you want to go at the top.

A card opens as a mix: songs by its artists from your library, and the best known ones of those you don't have. **Who's on it** goes on from there, to an artist's page or to the music around them. **Hide for a month** in a card's menu takes it off the page.

What's close to you is worked out on your server from a map of artists the same people listen to. SoulSync draws it once a month from ListenBrainz's public domain statistics and your server downloads it (about 5 MB); what you play is never sent anywhere. The same map answers who an artist is like for the mixes, before any service is asked.

## Favorites

The star on an album or an artist keeps it under **Music › Favorites**, also when it isn't in your library. Each profile has its own. It's the same star a music app like Symfonium or Feishin sets, so either place shows it. A favorite is only a mark: nothing gets downloaded for it.

## Coming soon and other editions

- An artist's page shows what's announced but not out yet, with the days to go. **Get it when it's out** puts it on your wishlist, or asks an admin if your profile has to
- An album that also exists as a deluxe, an anniversary or another edition shows them as a pick on its page, each saying whether it's in your library

## Playlist folders

**New folder** on the player's Playlists page makes one. Drag a playlist onto it, or use **Move to a folder** in its menu. Folders go in folders, and everyone has their own. Deleting a folder keeps the playlists in it. The manager's Playlists page has the same folders.

## A setlist as a playlist

Copy the address of a show on [setlist.fm](https://www.setlist.fm) and paste it into **Playlists › Add by link**, or into the search field. You see the songs first, and **Make the playlist** makes it, in the order they were played. The address of an artist gives you every song of the tour they're on now, and it's read again whenever your playlists refresh.

An admin adds a free setlist.fm key once, in **Settings › Connections › Concerts**.

## A playlist from SoundCloud

Copy the link of a playlist on SoundCloud (they call it a set) and paste it into **Playlists › Add by link**, into the search field, or on the manager's **Playlists** page under **+ Add playlist**. The link of a private playlist works too when you copy it with SoundCloud's **Share** button.

It's read again whenever your playlists refresh. Songs are looked up like those of any other playlist. One that no catalog knows, like a remix or an edit, is fetched as exactly that upload, when SoundCloud is one of your download sources.

SoundCloud doesn't let SoulSync read your likes. Put them in a playlist there and paste that one.

## A playlist for a drive

In Google Maps, set up driving directions, press **Share** and copy the link. Paste it the same way. You get music by artists who come from the towns along the road, about where you pass them, and it lasts as long as the drive.

It needs no key. The route is worked out by OpenStreetMap's services, so they see where you start and end. SoulSync doesn't keep the link or an address, and the playlist's name has the towns only.

## Open in Picard

For admins: the menu of an album or a song has **Open in Picard**. With MusicBrainz Picard running on the server's computer it opens there right away. For a Picard on another computer you get links it understands.
`
        },
        {
            id: 'player-levelling',
            title: 'Volume Levelling',
            lede: 'Every song at the same loudness, without flattening albums.',
            body: `
**One queue across your devices.** The music queue you play in the browser is kept on the server for your profile, the same place music apps keep theirs. Music opens with **Continue from <device>** when another device (a phone app, a car, another browser) left a queue in the last three days: it plays that queue here from the same song and spot. **Not now** hides it until that device's queue changes. Only songs you may play come back. One browser plays one thing: starting music in one tab pauses the others.

While music plays in the player's full-screen now playing, it rests after 45 seconds with no mouse, key or touch: the controls fade away and the visual, the cover and the title stay, like a screen saver. Any input brings them back. With now playing open and something playing, the screen is kept awake (where the browser allows it) and lets the display sleep again once you pause or close it.

The player at \`/player\` levels songs with the ReplayGain SoulSync already measures and writes on import. Set it in the player's **Settings, You, Music** (saved with your profile, so every screen and the Android app follow):

- **Off**: songs play as they were mastered.
- **Track**: every song at the same loudness.
- **Album**: each album at the same loudness, its quiet and loud songs kept as the artist made them.
- **Smart** (the default): album levelling while an album plays in order, song levelling on shuffle, playlists and mixes. An album run inside a playlist counts as an album.

**Target loudness** is where levelled songs land (Standard is -18 LUFS, the ReplayGain reference; Loud matches streaming apps). **Pre-amp** adds or takes a little on top. **Prevent clipping** never turns a song up past the point its loudest moment would distort.

A song whose file has no ReplayGain is measured in the background (one at a time, lowest priority; a scan or sync pauses it), and straight away the first time it's played. Until then it plays a little quieter rather than louder than the rest. With Write ReplayGain tags on (Settings, Library, Processing), what it measures is also written into the file as ReplayGain tags (R128 for Opus), so other players level it too; a hand-tagged file or album is never touched, and a file that already has ReplayGain keeps its own. Turn it on later and what was measured while it was off goes into the files too, without measuring again, and Write Tags adds it as well. Turn off Measure right after each download under it and new songs wait for this background check too, which follows Background work (System, Tasks), nights only if you pick that. Off, nothing is written into your files: the ReplayGain Filler or the library page's ReplayGain buttons do that when you ask, and the Filler uses what was already measured instead of running ffmpeg again.

To stop the background measuring, turn off **Measure loudness in the background** (Settings, Library, Tags and artwork, Loudness). Songs that weren't measured then play a little quieter, as above.

**Level video loudness** does the same for films and videos: the video Loudness maintenance job measures each file's main audio in the background, and very quiet or very loud videos play at one level. Each file gets a few short looks first, which takes seconds, and is measured whole once every file had its looks. A film you start before its turn is looked at right then.

## Even sound and clear voices

Voices too quiet, explosions too loud? Two switches in a film's **Audio** menu, and in **Settings, You, Picture** for this browser:

- **Even sound** holds loud scenes down and brings quiet ones up while you watch. **Night** does it harder. It works on the sound as it comes, so nothing has to be measured first, and it's there on Live TV and in the breaks of a guide channel too.
- **Clear voices** brings speech up over music and effects. A film in surround has a speaker just for voices, and that one goes up; the server makes that sound (the picture stays as it is), so the film starts again at the same spot when you switch it. A film in stereo has no such speaker, so there it helps less.

Even sound is on by itself. It stays off on a computer with surround speakers, because a browser can only even out two, and in Safari it's there when the server converts the film. What you pick is kept in that browser. Clear voices is off until you switch it on. The file is never changed.

Opus files get their gain as R128 tags (RFC 7845), which Opus players read; older REPLAYGAIN tags in Opus files are still read. Subsonic apps (Symfonium, Feishin and others) get the same gains. Stats for nerds shows the level applied to what's playing. Levelling is off while casting: the TV plays the file as it is.

**The sidebar player levels too.** **Volume levelling** in its settings plays every song at the gain your library measured, with the target you set above. **Compression** beside it is a different thing: it evens out the quiet and loud parts inside a song, handy late at night, and it's off until you turn it on.

## Volume on a TV, a phone and a Roku

The volume goes from 0 to **150%**, for the quiet film at night and the loud room at noon. Video and music each keep their own, on that device.

- **The app on a TV**: **Audio & Subs** while a video plays, **More**, **Volume** while music does. Left and right change it, OK mutes and brings the sound back.
- **The app on a phone**: **Audio & Subs** while a video plays, **EQ** while music does.
- **Roku**: **Audio** while something plays. It's the first row.

100% is the file's own sound. Above it, loud moments are eased off before they'd distort. Dolby and DTS go to your receiver or soundbar as they are at 100%, and no app can turn them up or down on the way. So at any other volume your server sends the sound converted and leaves the picture alone, and back at 100% it's the original again. A change like that takes a few seconds.

A Roku lets an app mute, and nothing else. There your server makes the sound at the volume you pick: about three seconds for a film, under a second for a song. Live TV from a tuner and podcasts can only be muted on a Roku.

A mute ends when you close the player. While it lasts, the small player says **Muted**.

## The equalizer

**EQ**, in \`/player\` and in the sidebar player, opens the equalizer. It's one for both: what you set in one plays in the other. Pick a preset, or move the ten sliders.

**Find your headphones.** Press it and type the model. AutoEq has worked out curves for thousands of headphones from measurements by oratory1990, crinacle, Rtings and others, and the one you pick plays at once. When a model has several, the first is the one AutoEq trusts most. Your server gets the list from AutoEq's page on GitHub, so it has to be online.

**A file of your own.** Sites like AutoEq, PEQdB and squig.link make a text file for a pair of headphones, with a preamp and a list of filters (parametric EQ, the kind Equalizer APO reads). Press **Load a file**, drop the file on the panel, or **Paste one**, and it plays at once: every filter with its own frequency, gain and width. A \`GraphicEQ\` file works too, as ten bands close to its curve.

**Your own bands.** **Set your own bands** starts from what plays now. Drag a dot: sideways for the frequency, up and down for the gain, the mouse wheel on it for the width. Or type the numbers in the list below it. A band is a peak, a low or high shelf, a low or high pass, or a notch, and there can be 32 of them. **Save as a file** gives you the curve for another player.

Your curves are kept with your profile, so they're in the list in every browser you sign in to. Which one is on is each browser's own, and there's a profile each for headphones, speakers, car and studio.

**Preamp** turns the whole song down first, so what the bands turn up has room. **Prevent clipping** does it for you: it turns down by as much as the loudest part of the curve turns up.

**Effects** are the dials at the bottom of the panel, for what bands can't do. They work with the equalizer off too, and each profile keeps its own. Pull a dial up or down, use the mouse wheel or the left and right arrow keys, or click it to turn it off and on.

- **Deep bass**: fuller at the bottom, with overtones, so small speakers let you hear bass they can't play.
- **Punch**: drums and plucks hit harder. Held notes stay as they are.
- **Air**: brings back the shine at the top that small files lose.
- **Width**: spreads the song out. The bass stays in the middle.
- **Room**: puts the song in a room around you.
- **Balance**: which side is louder.

However far you turn them, the song doesn't clip. **All off** puts every dial back.

## Headphones or speakers

**The headphones button** by the volume in \`/player\`, and **Output** in the sidebar player's settings, pick what this browser plays through. One choice counts for both and is kept for your next visit. Unplug the headphones and the default plays, plug them in again and it goes back. The equalizer remembers which profile each one was last heard with. It needs https (or localhost) and a browser that can do it, else it isn't shown; Chrome may ask for the microphone first, that's how it names your outputs.
`
        },
        {
            id: 'player-background-work',
            title: 'Background Work',
            lede: 'Intros, loudness, song analysis and preview thumbnails, worked out while streams have room.',
            body: `
SoulSync prepares a lot in the background: it finds intros and credits, measures loudness, analyses every song and makes video preview thumbnails. All of it steps aside for people watching and listening.

**Smart** (the default) watches the machine rather than waiting for nobody to be playing. A conversion running on the CPU, a player that starts buffering, low memory or a busy CPU pause the heavy work on the spot, mid-file, and it carries on where it was once there has been room for a while. A song playing or a direct play doesn't stop it, and a conversion on the GPU leaves the CPU free. A library scan or a playlist sync holds it too.

The other choices: **When nobody is playing** (waits until every screen has stopped), **Nights only** (1 to 7 am) and **Always** (never steps aside, for a machine with room to spare). Pick one in player setup's **Extras** step, or Settings, System, Tasks, where **Song analysis** can also be turned off for good (a pause there only lasts until a restart).

Analysing a song takes about 500 MB of memory. On a small server, or in a container with a low memory limit, it waits until that much is free, and the strip says how much is missing.

Song analysis skips a song whose file can't be found and tries it again on a later pass; files the library scan already found missing are not asked for at all. It only waits with "the music files aren't reachable right now" when the library folder those files live in can't be reached, like a NAS that is off.

Every job takes what matters first: something someone just played, then what was added lately, then what people watch, then the rest, newest first.

A file it can't reach (a NAS that's switched off) isn't counted as failed: it's looked at again on a later pass, and a run of them rests the job for ten minutes rather than racing through the library. A run of real failures rests it too, longer each time. Stopping or restarting SoulSync ends any work that was paused; a half done file starts over next time.

**See it live:** admins get a **Working in the background** strip at the top of the web UI's notification pane: music, video and enrichment, each with what it is on right now, how far along, how long is left, and why it is waiting when it is. Music and video have a pause button.
`
        },
        {
            id: 'player-auto-quality',
            title: 'Auto Quality',
            lede: 'The right copy and the right quality for each screen and connection.',
            body: `
**Auto** is the default video quality. The player tells the server what it can do (its screen, the formats it plays, whether it shows HDR) and the speed it measured to the server, and the server picks:

1. **A copy that plays as it is**, with no converting at all: the tallest one that fits the screen and the connection, even another library's copy of the same film. A 1080p screen that can play the 4K file plays it and scales it down itself.
2. **Otherwise the least converting**: the smallest copy that is still big enough, converted to 1080p, 720p or 480p to suit the screen and the connection. A device that plays HEVC (a Shield, most TVs, a Roku that says so) gets HEVC when the server's GPU makes it, and then 4K too: a 4K file stays 4K on a 4K screen with a connection that carries about 27 Mbps, with its HDR kept on an HDR screen.

The speed is measured with a 2 MB download from the server, at most every ten minutes, so it covers your server's upload as well as the device's download. If playback keeps stalling, Auto steps down a rung at the same spot (1080p, 720p, then 480p) and stays there for ten minutes. It converts the file that was playing rather than switching to another copy, so a copy on a sleeping drive never makes you wait half a minute.

**Converting 4K**: when the only way to play something is converting a 4K file, and converting it loses something (it comes out smaller, or loses its HDR), the player asks first. A 4K file converted to 4K HEVC with its HDR kept loses nothing, so nothing is asked. The question offers: convert it, play the original (when the device might manage it), or ask for a smaller copy in another movie library so next time nothing needs converting. Tick **Remember for this device** to stop being asked. Admins choose Ask first, Just convert or Never in Settings, Server, Converting. Never means never: a fixed 1080p, 720p or 480p on a 4K file is refused too.

The answer holds for the whole movie: a step-down after stalling never asks again. After **Play the original**, a step-down converts it at the lower rung instead, or stops stepping when the server doesn't convert 4K. A 4K file's first step down is 1080p.

Pick **Original** or a fixed quality in the player's quality menu to turn Auto off on that device.

**Quality badges**: while the controls are up, the top right corner says what's playing: the picture (**4K**, **1080p**, **720p**...), its HDR (**Dolby Vision**, **HDR10+**, **HDR10**, **HLG**), the sound (**Atmos**, then **TrueHD 7.1**, **DTS-HD MA 5.1**, **AAC Stereo**...), and **Direct** when the file plays as it is or **Converted** with what you get (**Converted · 1080p**, **Converted · H.264 · SDR**). They fade with the controls. A fact the library doesn't know is left out rather than guessed, so a YouTube video or a home video may show only some of them. The same badges show in the web player, the Android app (TV and phone) and on Roku.
`
        },
        {
            id: 'player-preview-thumbnails',
            title: 'Preview Thumbnails',
            lede: 'The pictures above the seek bar, made in the background.',
            body: `
A small picture every 10 seconds of a video, shown above the seek bar as you drag. Each library chooses (player setup, Extras): **Off**, **New** (videos added from now on, the default, so a full drive isn't filled by surprise), **New + played** (new ones plus anything someone watches) or **Everything**. YouTube videos have their own row.

Only B-frames are skipped while decoding, so a two-hour film takes under a minute and a few MB, and the pictures are accurate to the second. HDR is tone mapped.

**Where they go:** beside the video, in a folder named like the video with .trickplay on the end (the same layout Jellyfin uses, so each reads the other's). They move with the video when SoulSync renames it. A drive with less than 5% (at least 20 GB) free, or a read-only folder, sends them to SoulSync's own folder instead, which keeps to 10 GB. You can also keep them all in SoulSync's folder, or point that folder at another drive. With no room anywhere a video is skipped, said why in the notification pane, and looked at again a day later.

A video that already has thumbnails (Jellyfin's, at any size) is counted done and not made again, and SoulSync only ever replaces its own 320 set: Jellyfin's other sizes in the same folder are never touched.
`
        },
        {
            id: 'player-song-analysis',
            title: 'Song Analysis',
            lede: 'Tempo, key, waveform and where each song really starts and ends, for the whole library.',
            body: `
Every song is analysed in the background (on by default; it only adds a few KB a song to the database): its tempo, musical key, a waveform, and where it really starts and ends, for smoother transitions. It also learns what each song sounds like, which radio, sound mixes, suggestions and smart playlists go by.

What matters first: new songs, then the songs people here play, the latest first, then the ones in playlists, then the rest. A song you play jumps the queue, and a song whose file was swapped for another is analysed again.

A tempo or key already tagged in the file wins: on a test of 400 songs the tags agreed with the music services 98% of the time, the analysis 67% (87% allowing half and double tempo). The services' tempo comes next, and the analysis fills the rest. Both answers are kept with where each came from.

**Writing tags:** a confident tempo or key can be written into a file that is missing it. By default only files added from now on are written; you can include your whole library or switch it off. A hand-tagged file or album is never touched, and a tag already there is never replaced.

**Analyse now** on a song runs straight away, even while the background work is paused for a stream.
`
        },
        {
            id: 'player-install',
            title: 'On Your Home Screen',
            lede: 'The player or the manager with an icon of its own, straight from the browser.',
            body: `
Open the player in the browser and use the browser's own **Install** (Chrome and Edge: the icon in the address bar, or the menu) or **Add to Home Screen** (Safari: the share button). It gets a window without the browser around it, and its icon opens the player. Do the same on a page of the manager and that icon opens the manager; you can have both.

Chrome and Edge only offer this on a secure address: \`https://\`, or \`localhost\` on the computer SoulSync runs on.

On such an address there's one more thing: when the server doesn't answer, because it restarts or you have no connection, you get a page that says so instead of the browser's error, and it opens what you wanted as soon as the server is back. Pages themselves are never kept on the device, because they have who is signed in and what they may see in them.
`
        },
        {
            id: 'player-desktop',
            title: 'Desktop App',
            lede: 'SoulSync as a program on Windows, Mac and Linux: open the server you have, or run one on the computer.',
            body: `
Get it from the [newest release](https://github.com/Nezreka/SoulSync/releases/latest): \`SoulSync-…-win-x64.exe\`, \`-mac-arm64.dmg\` (Apple silicon), or \`-linux-x86_64.AppImage\` and \`.deb\`. On its first start it asks one thing:

- **Open my server.** Type the address you open SoulSync with. The app remembers that server by its own key, so it can have an address at home and one away and never opens somebody else's.
- **Run it on this computer.** No Docker and no Python to install. The app fetches the server once (250 to 400 MB before the first start and 210 MB of pictures after it; an update only brings what changed), starts it with itself and ends it with itself. Your music goes into **Music/SoulSync**, everything else into the app's own folder.

**Beside the clock.** Close the window and it plays on. A click on the icon opens a small player: the song, its buttons, what comes next, and a search over your library that plays right away. On Windows the taskbar has the buttons too, and the keyboard's media keys work everywhere.

**Settings, This computer** (in the player, only inside the app): another server, the addresses of this one, playing on when the window is closed, starting with the computer, and updates. For a server on this computer also **Open it to your other devices**, with the address phones and TVs type in, and its folder and logs.

> [!NOTE]
> The app isn't signed by Microsoft or Apple, that costs money every year. Windows says it doesn't know the program: **More info**, then **Run anyway**. On a Mac: **System Settings, Privacy & Security, Open Anyway**.

An update never touches your data. On a Mac the app shows you the new file, on Windows and with the AppImage it puts the new one in by itself when you say so.
`
        },
        {
            id: 'player-discord',
            title: 'Discord Status',
            lede: "Show the song you're playing on your Discord profile.",
            body: `
Your Discord profile can say **Listening to** with the song, who it's by, the album's cover and how far in it is. It works for the web player, the sidebar player, the apps and the TVs, and it's off until you turn it on: **Settings, Playback, Discord status** in the player.

Discord only listens to programs on the computer it runs on, so there are two ways:

- **Discord on SoulSync's own computer**: for when you sit at the computer SoulSync runs on. One switch, for an admin. It shows one profile. A SoulSync in Docker can't reach the Discord outside it, so use the other way there.
- **On another computer**: download the file there and run it with \`python soulsync_discord.py\`. It needs Python and nothing else. Leave it running; stop it and the status goes. In the desktop app no file is needed: it tells the Discord on its computer by itself. The file has a link in it that can see what you play, so keep it to yourself. **New file** makes the old one stop working.

**The name it shows.** Discord says SoulSync. An admin who wants another name makes an application with it in [Discord's developer portal](https://discord.com/developers/applications) (it's free) and pastes its **Application ID** in the same settings. Everyone on the server uses it, and an empty box goes back to SoulSync's own.

Nothing shows in a private session, or for songs from a playlist that doesn't count plays (played in a browser). Pausing takes the status off. Another music app (Subsonic) only says when a song starts, so its status stays until the song would be over. The cover comes from Deezer or Apple, never from your server. In Discord, **Settings, Activity Privacy** has to allow sharing your activity.
`
        },
        {
            id: 'player-shortcuts',
            title: 'Keyboard Shortcuts',
            lede: 'Control playback without touching the mouse.',
            body: `
![The always-available mini-player controlled by these shortcuts](player-sidebar.jpg)

| Key | Action |
|-----|--------|
| \`Space\` | Play / Pause |
| \`→\` | Seek forward 5s |
| \`←\` | Seek backward 5s |
| \`N\` | Next track in queue |
| \`P\` | Previous track in queue |
| \`↑\` | Volume up |
| \`↓\` | Volume down |
| \`M\` | Mute / Unmute |
| \`Escape\` | Close Now Playing modal |

With Ctrl, Cmd or Alt held a key is your browser's: Ctrl+F still searches the page. In the player (\`/player\`) the keys are for what plays in the player.

**Media Session API** — SoulSync integrates with your OS media controls (lock screen, system tray) for play/pause, next/previous, and seek.
`
        },
        {
            id: 'player-home-previews',
            title: 'Home previews on the TV',
            lede: 'Rest on a title on the TV home and a muted clip plays where its art is.',
            body: `
On the Android TV app and on Roku, rest on a movie, show, episode or downloaded YouTube video on home for a second and a half and a muted clip starts in the big picture at the top. Which clip depends on where you are:

- **Part way in** (30 seconds or more): the 30 seconds before where you stopped. Press **Play** on the remote and it carries on from the moment on screen, with sound.
- **A show on an episode you haven't started**: the last 30 seconds of the episode you watched before it, marked **Previously** (it stops where the credits start when the server knows them). **Play** starts the next episode from the top.
- **Anything else**: its trailer, when it has one. **Play** starts it from the beginning.
- **No trailer**: the picture stays. It never plays a random scene from something you haven't seen.
- **A YouTube video** you downloaded: part way in, the 30 seconds before where you stopped, and **Play** carries on from there. Otherwise its first 30 seconds, and **Play** starts it from the beginning. A video that isn't downloaded keeps its picture.

The clip stops the moment you move, open the menu, open something else or leave the app, and fades back to the picture. A clip that played to its end doesn't play again until you move away and back.

Clips play the file as it is. One that would need converting is skipped (the picture stays), with one exception: a title in **Continue Watching** that the TV can't play as it is (a 4K AV1 YouTube download on a Shield or a Roku, say) gets just its clip converted, at 720p. That conversion stops when you move on, gives way the moment someone presses Play anywhere and the converter is full, and doesn't start at all while a game is streaming or every converter slot is in use. Play still starts the real stream at your usual quality. Everywhere else on home, a clip that needs converting keeps its picture. On Roku that means fewer clips until you have played something once, which tells the server what the Roku can play. Previews don't show in Server Activity.

**Player settings, Home previews** turns them off. The Android TV app plays them on Wi-Fi and wired connections only, unless you pick **Always**; on Roku it's on or off. The phone app doesn't have them yet.
`
        },
        {
            id: 'player-screensaver',
            title: 'The Screensaver',
            lede: 'Leave the player alone for a while and it drives through a city, or along a shelf of toys.',
            body: `
It starts by itself after 5 minutes without a key, a click or the mouse, or at once with the moon at the top of the web player. It never covers a video. Any key, a click on the picture or a button on a controller takes it away again.

- **SoulSync City** (Soul City on the TVs): a drive through six districts, with a harbour, a steam railway, lit windows and what you're watching on its billboards. It has your local daylight, the real moon, and your weather when it's set up for the sidebar. Snow and autumn leaves come with the season, and the Fourth of July, Halloween, Thanksgiving and Christmas get two weeks each.
- **Toybox '98**: a ride at the height of a toy, along the shelves of a handmade bedroom. About eight minutes, with a marble run, a puppet duet and a tiny arcade.

Move the mouse for its bar at the bottom. The arrows change the scene, the speaker turns its sound on (it's off to start with), the note picks the music or **Rotate all**, and the moon says how soon it starts by itself: 2, 5, 10 or 15 minutes, or **Never**. Each browser keeps its own choice.

**On a TV**: the Android TV app has both scenes, under **Settings, Screensaver**. The Roku app has Soul City, in its own settings, and the Roku itself can use it everywhere: **Settings, Theme, Screensavers, SoulSync Soul City**. On a phone it's off until you turn it on.
`
        },
        {
            id: 'player-favorite-channels',
            title: 'Favorite Channels on Home',
            lede: 'What is on the guide channels you starred, right under On Live TV right now.',
            body: `
Star a channel in the guide (**Add to favorites** beside its name) and home gets a **Favorite channels** row, in the web player and the phone and TV app: one card for each favorite, in the order you starred them, with what is airing now, how far in it is and its artwork. Pick one and it does what the **On Live TV right now** row does: the app tunes the channel, the web player opens the guide on your favorites. Favorites are kept on the server, so every screen of a profile has the same ones.

The row only shows while you have favorites and the video side is on. It is a normal home row: **Customize home** hides it, moves it or makes its cards larger. A home you arranged before it existed gets it switched on, just under the live row.
`
        },
        {
            id: 'player-make-channel',
            title: 'Make a Channel',
            lede: 'Your own guide channel: the shows, films and YouTube channels you pick, airing the way you say.',
            body: `
**Make a channel** at the top of the guide starts with a few starting points: **Pick my own**, **Saturday morning cartoons**, **Movie night**, **Comfort TV**, **Just added** and **One show, start to finish**. Each one fills the form in; change anything after.

**What's on it**: search for a show, a film or a YouTube channel and add it. Mix them however you like. Each one gets:

- **How often**: **Less**, **Normal** or **More**. More airs about twice as often as normal, less about half as often.
- **Choose seasons** (shows): only the seasons you pick. A picked show airs every episode you have, not a sample.
- **×** takes it off.

**Also add everything that matches** adds whole groups on top of your picks: movies, TV or YouTube by genre, decade, studio, network, people (an actor, a director), a film series, a lowest score, only what's new or only what's fine for kids. **Keep off** takes things back out of what the rules match.

**How it airs**:

- **Everything takes turns**: each show, the films and each YouTube channel take turns, so nothing airs twice in a row.
- **Shuffled** or **In order**.
- **Episodes back to back**: one, or 2 to 4 episodes of a show at a time.
- **Films**: any time, or evenings only.

**Coming up** shows the next few hours exactly as the guide will air them, and how much is on it, as you change things. **Make it** saves it. An admin can make a channel for everyone on the server; anyone can make their own.

**Your channels**, next to **Make a channel**, lists every channel you made: **Edit** one to rename it or change what's on it, or **Delete** it. A channel with nothing to air right now isn't in the guide, but it's in this list. The Android and Roku apps have the same button. You can also pick the channel in the guide to change it. **Save a copy** keeps the old one and saves the changes as a new channel. Channels made before picks existed air exactly as they did until you change them.
`
        },
        {
            id: 'player-seasonal-channels',
            title: 'Seasonal Channels',
            lede: 'Holiday channels made from your own library, on the guide around each holiday.',
            body: `
When a holiday comes up, its channels appear at the top of the guide under **In season**, and leave again after it. For Christmas that is every Christmas movie, every Christmas episode from every show, **Hallmark Christmas**, Christmas romance, cartoons and classics, and **Christmas music**: nothing but the Christmas songs you own. You get the ones you have enough for.

The movie channels have a version **for kids**: the same movies without the ones rated above PG. Movies with no rating are left out of those too. They are on the **Kids** tab as well.

| Holiday | On the guide |
|---|---|
| Valentine's Day | February 1 to 15 |
| St. Patrick's Day | March 10 to 18 |
| Easter | two weeks before, to the day after |
| Fourth of July | June 28 to July 5 |
| Halloween | October 1 to November 1 |
| Thanksgiving | two weeks before, to the weekend after |
| Hanukkah | five days before, through the last night |
| Christmas | November 15 to January 6 |
| New Year's | December 27 to January 2 |

**How it knows**: from the title and the description, when an episode first aired, and a list of films that belong without saying so, like Die Hard. A film whose description never mentions the holiday can be missed: make a channel and pick it by hand.

They are numbered from 11, so no other channel's number moves. Everyone sees only what their profile can already see, and you can hide or rename one in **Your lineup** like any other.

**For admins**: **Player > Settings > Live guide > Seasonal channels** keeps them on **All year** or turns them **Off**, for everyone.
`
        },
    ]
});

registerDocsSection({
    id: 'player-home-videos',
    needs: 'everyone',
    title: 'Home Videos',
    icon: '🎥',
    pages: [
        {
            id: 'home-what',
            title: 'Your Home Videos',
            lede: 'Clips from your phone or camera, by the day they were filmed.',
            body: `
**Home videos** is a page of its own in the player's sidebar (on a phone, under **More**). It shows:

- **On this day**: clips filmed on today's date in earlier years, with how long ago.
- **Folders**: each folder your clips sit in is an album, so the way you sorted them on disk carries over. Open one to see it in order, play it all, or download the whole album.
- **The timeline**: every clip by month, newest first, with the day it was filmed, its length and how far you got.

Switch between **Timeline** and **Folders** at the top, or type in **Find a video** to search names, notes and folders.

Home videos are never looked up on TMDB or anywhere else, never matched, renamed or moved. A clip is named from its file: a camera's name like \`VID_20261031_183012\` becomes "Oct 31, 2026, 6:30 PM" until someone names it. The date comes from the clip itself (its own creation time), else a date in the name, else the file's date. The picture is a frame a few seconds in, made in the background.

They play, resume, cast and download like everything else in the player. A clip whose file is gone shows greyed in its album until it comes back.
`
        },
        {
            id: 'home-edit',
            title: 'Naming and Dating a Clip',
            lede: 'Give a clip a name, fix its date, pick a better picture, add notes.',
            body: `
Hover a clip and press the pencil (on a phone, press and hold; with a mouse, right-click). The sheet has:

- **Name**: shows what the file was called. Your name is kept, even after a rescan. **Use the automatic name** goes back.
- **Date filmed**: says where the date came from. Change it if the camera's clock was wrong; the clip moves to the right month and On this day follows.
- **Picture**: four frames from the clip. Pick one and it's the picture at once.
- **Notes**: who's in it, where it was. Notes are searched too.

Admins can edit by default. In Player setup, **Home videos**, an admin can let everyone who can see the clips edit them.
`
        },
        {
            id: 'home-setup',
            title: 'Setting Up Home Videos (Admin)',
            needs: 'admin',
            lede: 'Add your server\'s home video library or a folder, right from the player.',
            body: `
Open **Player setup** (the player's Settings, Libraries) and go to **Home videos**:

- **On Plex or Jellyfin**: a Plex library of the "Other videos" type, or a Jellyfin "Home videos and photos" library, is listed with how many clips it has. **Add it** and it's read at once, with progress on the card.
- **Folders on disk**: type a folder and SoulSync checks it can read it and how many clips are in it before you add it. Works with or without a media server.

The same lists are in Settings: **Connections** (Home videos libraries, a Scan switch each) and **Library, Folders** (Home videos folders). New clips are picked up after every library scan.

Once there are clips, the **Home videos** library appears. Rename it, split folders off into more home libraries (Kids, Grandparents), and choose who sees each one under **Who sees what**: you may want to switch them off for guests. Home libraries start with **Show in the guide** off; switch it on and the guide gets a Home videos channel.
`
        },
    ]
});

registerDocsSection({
    id: 'player-downloads',
    needs: 'everyone',
    title: 'Player Downloads',
    icon: '⬇️',
    pages: [
        {
            id: 'pdl-download',
            title: 'Downloading Something',
            lede: 'Keep a movie, a season, an album or a playlist on your phone, or save it to this computer.',
            body: `
Every movie, episode, season, show, album, playlist, audiobook and podcast in the player has a **Download** button. It also says where the thing already is: **Waiting**, **60%**, **On Pixel 8** or **Downloaded**.

The button opens the download sheet:

- **Download to**: *This computer* (your browser saves the file) or one of your phones and tablets that has the SoulSync app signed in to your profile.
- **Quality**: *Original* is the file as it is on the server. Smaller copies (**1080p**, **720p**, **480p** for video, **320**, **256** or **128 kbps** for music) are made by the server first. Each one shows its real size before you commit, and the quality you pick is remembered for next time. A copy never goes above the source: a 720p file only offers 720p and 480p.
- **Whole things in one go**: a season, a show, an album, a playlist, a book, or a podcast's newest episodes.
- **Fits**: for a phone, the sheet says how much room is left under its storage limit.

**An album is one ZIP** on this computer: the songs named \`01 Title.flac\` and the cover, in the album's folder. It's written while it's sent, so it starts at once. Turn **One ZIP file** off to get the songs as separate files. A smaller copy always comes as separate files, and so does an album whose files only your media server can reach.

When you pick **This computer**, the server gets the file ready (a smaller copy shows its progress while it's made) and then your browser downloads it. When you pick a phone, the download waits for it: the phone picks it up the next time the app is open and online.

Subtitles and chapter marks come along in a smaller copy, so an offline episode plays like a streamed one.
`
        },
        {
            id: 'pdl-smart',
            title: 'Smart Downloads',
            lede: 'Let the phone keep itself topped up.',
            body: `
When you send a show, a playlist or a podcast to a phone, the sheet offers a **Smart download**:

- **Shows**: keep the next 1, 3 or 5 unwatched episodes ready. As you watch, the next ones download on their own. **Delete an episode once it's watched** clears the ones you've seen.
- **Playlists**: **Keep in step with the playlist**. Songs added later download, songs taken out are removed. Works for your own playlists, mirrored ones and your Discover mixes.
- **Podcasts**: keep the newest few episodes ready, and delete the ones you've played.

Change or turn off a smart download from the sheet, or from the Downloads page. Turning it off keeps what it already downloaded.
`
        },
        {
            id: 'pdl-page',
            title: 'The Downloads Page',
            lede: 'See and manage what is on each of your devices, from any screen.',
            body: `
**Downloads** in the player's sidebar lists your devices at the top, each with how much room it uses and when it was last seen. Pick one to see what's on it, grouped by show, movie, album, playlist, book and podcast, with each item's state: on the phone, downloading, waiting, watched.

From there you can **add the rest** of a season, change a group's **smart settings**, **remove** an item or **remove all** of a group, and cancel something still waiting. Changes reach the device the next time it's online.

**This computer** lists the files you saved from this browser. **Download again** gets one in another quality; **Forget** only takes it off the list (the file stays where your browser saved it).

Plays, positions and watched marks made offline on a phone are sent back when it reconnects, so Continue Watching and your listening history stay right.
`
        },
        {
            id: 'pdl-admin',
            title: 'Download Settings (Admin)',
            needs: 'admin',
            lede: 'Who may download, and how much work the server does for smaller copies.',
            body: `
In the player's **Settings**, under **Downloads**:

- **Members may ask for smaller copies**: off means members download originals only. Admins always can.
- **Copies made at once**: how many smaller copies the server makes at the same time. Each one keeps a CPU core or the GPU busy (the same encoder the player uses for streaming, so a GPU is used when it works).
- **Room for smaller copies**: how much disk the copies may use. When it's full, the copies used longest ago go first. A copy is made once per file and quality and shared by everyone who asks for it.

Whether a profile may download at all is set per person on the player's **Users & Downloads** page.
`
        },
        {
            id: 'pconv-admin',
            title: 'Converting and the GPU (Admin)',
            needs: 'admin',
            lede: 'Video a screen can\'t play is converted as it streams, on the GPU when there is one, and songs a browser can\'t play are converted once and kept. Free, no subscription.',
            body: `
In the player's **Settings**, under **Converting**:

- **Converting with** says what the server uses right now: a GPU (NVIDIA, Intel Quick Sync, VA-API for Intel and AMD on Linux, Apple, AMD AMF, or a Raspberry Pi's encoder) or the CPU.
- **GPU**: **Auto** uses the first GPU that passes a real test encode. Pick one to use only that one, or **Off** for the CPU.
- **Conversions at once**: players and casts together. Past it, a screen is told the server is busy.
- **Start sleeping drives early**: when somebody opens a movie or show, the drive it's on starts right away, so Play doesn't wait for it. Off, it starts when they press Play, which can take 20 seconds.
- **Test GPU** finds the GPU again and runs a real 1080p clip through it: decoded, scaled and encoded on the card. Anything marked off gets another go.

**HEVC and 4K**: a device that plays HEVC gets HEVC, not H.264: about half the size for the same picture, up to 4K, and HDR10 or HLG kept as HDR on an HDR screen (NVIDIA, AMD and Apple GPUs; Intel and VA-API tone map HDR as before). The server checks the GPU makes HEVC with a real test encode first; the CPU always makes H.264 at 1080p at most. A 4K conversion is timed as it starts: if the server can't make it as fast as it plays (a 4K AV1 file the GPU can't decode leans on the CPU), it steps down to 1080p and remembers that kind of file for two weeks, so the next one starts at 1080p instead of stuttering first. **Test GPU** forgets that and tries 4K again.

Only what has to change is converted. A picture a screen plays is copied, so an H.264 file with AC3 sound only has its sound converted. The picture is converted when the codec doesn't play, for 10-bit H.264 (anime encodes), when a smaller quality is picked, and when a copied picture is over the quality's bitrate (1080p 8 Mbps, 720p 4 Mbps, 480p 1.5 Mbps).

On a GPU the file is decoded, scaled and encoded on the card. HDR tone mapping and drawn-in subtitles still run on the CPU, with the GPU decoding and encoding. If the GPU fails before a stream starts, that stream runs again on the CPU at once and you only see a slower start. The server tests the GPU again; one that fails is off until you press **Test GPU**, with the reason under **Fell back to the CPU** and on the stream in **Server Activity**. A file the GPU can't decode (10-bit H.264 on NVIDIA) decodes on the CPU from then on, still encoding on the GPU. SoulSync tries the card with a small clip of the same kind first, so one broken file does not count.

**Docker**: Intel and AMD need the card passed in: \`devices: - /dev/dri:/dev/dri\` in docker-compose.yml. The image has the drivers and joins the card's group itself. NVIDIA needs the NVIDIA Container Toolkit on the host and \`runtime: nvidia\` (or the \`deploy\` GPU block); both are in the compose file, commented. On a Raspberry Pi 5 there is no hardware encoder: copies and sound-only conversions are cheap, full conversions are slow.

**Songs a browser can't play**: ALAC, AIFF, WMA, APE, WavPack, DSD and the like are converted once and kept, so they play and seek like any song and start at once next time. Lossless stays lossless (FLAC, same sample rate and bit depth). An AAC .m4a, MP3, FLAC, Opus or WAV is never touched. The first play says **Getting the song ready** for a second or two, and the next songs in the queue are got ready ahead. On an iPhone, an iPad and in Safari a FLAC comes in an MP4, the same sound untouched, because Safari can't find its place in a plain one: skipping to a minute lands on that minute.

- **Songs converted for browsers** says how many are kept and how much room they take. Pick the most it may use (5 GB to start); the songs played longest ago go first.
- **Empty it** removes every converted song. Each is converted again the next time it plays.

The copies are kept in \`player-cache/songs\` next to SoulSync's databases, never in your music folders, so a read only library is fine. Music apps and the phone app still get the file itself.
`
        },
        {
            id: 'player-live-tv',
            needs: 'admin',
            title: 'Live TV',
            lede: 'Watch antenna channels from an HDHomeRun tuner or an M3U playlist with XMLTV guide data.',
            body: `
Open **Player → Settings → Live TV** to add a tuner or playlist:

- **HDHomeRun**: click **Discover HDHomeRun on network** to find tuners on your LAN automatically, or paste the tuner's IP address. Encrypted DRM channels are hidden automatically, and HDHomeRun's free guide feed is loaded when available.
- **M3U playlists**: paste a URL or local file path. Channel numbers, logos, groups, and \`tvg-id\` tags are imported and kept in sync when you refresh.
- **XMLTV guides**: add any \`.xml\` or \`.xml.gz\` guide feed (URL or local file). Channels match automatically by \`tvg-id\`, or you can map them manually.

**Shared tuners**: when several people watch the same channel, SoulSync relays one shared HLS stream instead of taking a second tuner. When the last viewer leaves, the tuner is released automatically.

**In the guide**: live channels have their own **Live TV** rows on the same timeline as SoulSync's channels, with their real listings: Earlier and Later, the find box, Favorites and On Now all reach them. Pick a program and its details open right under its channel, with nothing playing yet: what it's about, **Watch now**, **Record**, a reminder and what's up next. Pick it again or press Esc to close it. Pick the channel's name to tune in at once. **Show** beside the filters picks every channel, Live TV only or SoulSync channels only, remembered on that screen. An admin can hide a whole source from the guide under Live TV settings (playlists, antenna tuners, SoulSync's channels, channels people made); it stays set up.

**Logos, marks and colours**: each live channel shows its station logo (an admin's own, set per channel in Live TV settings, then the playlist's, then the guide's), or its call sign when there is none. Airings carry the guide feed's own marks: **LIVE**, **NEW**, **REPEAT**, **PREMIERE**, **HD** and **4K**, never guessed. **Colour by category** tints sports, movies, kids and news airings, with a legend; switch it off beside the filters. The panel above the grid is the **Program preview**: the airing it shows is outlined in the grid, it has the episode, times, rating, categories and the whole description (behind **More**), and **Hide** folds it away. **Details** opens the full listing without tuning.

**Live TV filters**: **Groups** picks one or more of the playlist's groups (searchable; star one to pin it beside the filters), a genre narrows to airings in that category, and the mark buttons keep channels airing something LIVE, NEW, a REPEAT, a PREMIERE or HD in the guide's window. They work with Favorites and the find box, are kept per profile, and **Reset** clears them.

**Who sees which groups**: in Live TV settings an admin sets, for each permission template (or one profile on its own), which groups it may watch: **Allow** keeps only the allowed groups, **Deny** always wins, and a profile with no rule sees every channel. Each column shows how many channels it leaves. The server applies it everywhere, the stream included, so a hidden channel cannot be tuned from a saved link.

**Playback**: Live TV settings has a **Playback** section. **Video** on Automatic reads each channel's real video when it starts and remembers it: 8-bit progressive H.264 passes straight through, while MPEG-2, HEVC, 10-bit and interlaced video is converted (and deinterlaced). If a browser still gets sound with no picture, the player asks once to convert that channel. Or always pass through, or always convert; converting uses the same GPU as Converting, or the CPU, where **CPU speed**, **Largest size** and **Frame rate** keep a small server up with live. **Browser buffer** is how far a browser reads ahead (not the rewind); **Rewind (timeshift)** is how far back viewers can go, and what each playing channel keeps on disk. **Segment length**, **Channels at once**, **Startup wait** and **Reconnect** tune the relay, and **Cache folder** moves the segments elsewhere (SoulSync checks it can write there before saving). While watching, **Stats** shows the relay on the server (running, direct or converting, the source's codecs, bitrate, how fresh the newest segment is, the last problem it hit), this browser (buffered ahead, how far behind live, dropped frames) and the timeshift, each on its own.

**Guide data**: under the sources, **Guide data** shows each guide feed's last and next refresh, its last error (with any password or token taken out), how many programs it holds and how far the listings run. Feeds refresh on their own every 12 hours; pick another interval there, or **Refresh now**. A feed published in the wrong time zone gets a **Time shift** in half hours, applied at once. Each channel says how it found its listings (its guide id, \`tvg-id\`, number or name) with what's on now and next; tick **Only channels without listings** to see what didn't match and type or pick its guide id from the feed's ids. A guide id you set is kept across refreshes.
`
        },
    ]
});

registerDocsSection({
    id: 'player-social',
    needs: 'everyone',
    title: 'Reactions and Send To',
    icon: '\u{1F525}',
    pages: [
        {
            id: 'psocial-react',
            title: 'Reacting While You Watch',
            lede: 'Tap a reaction at the moment it happens. Everyone else on the server sees it float up when they reach that moment.',
            body: `
Press **React** under the picture (or **R** in the web player) and pick one of 18 animated reactions: the quick six, and the rest behind **+**. Yours bursts up the screen and is kept at that moment. A burst of the same reaction is counted once.

- **Other people's reactions** float up the right edge, small, with their name, as playback passes the moment they reacted. Never more than three at once, and never on a jump.
- **The heat on the seek bar** is a ridge where people reacted. The busiest moments show their reaction above it: click or tap one to go there.
- **Whose reactions you see**: Settings \u2192 Reactions and sharing: **Everyone's**, **Only mine** or **Off**.

Reactions aren't shown during a watch party (it has its own live ones), on the guide or in trailers. The guest profile takes no part.

Animated emoji: Noto Animated Emoji by Google, CC BY 4.0.
`
        },
        {
            id: 'psocial-send',
            title: 'Send To',
            lede: 'Send someone on this server a title, or one moment in it, with a note.',
            body: `
**Send** under the picture sends the moment you're at. **Send to\u2026** in any card's menu sends the whole title (films, shows, episodes, songs, albums, audiobooks, YouTube videos and podcast episodes).

- Pick people, keep **From 1:02:05** or send it **From the start**, add a note (up to 280 characters) and a reaction.
- It arrives as a notification and on their Home under **Sent to you**. Opening it shows a card with your note and **Play from 1:02:05**. They can send a reaction back.
- When they play it through you hear about it, unless they turned **Let people know when I've watched what they sent** off.
- Someone who can't watch it (a rating limit, a hidden library) is left out, and the sheet says so. A kid's profile sends no free text, only the title, the moment and a reaction, and up to 8 sends a day (40 for everyone else). The guest can't send or receive.
`
        },
        {
            id: 'psocial-share-link',
            title: 'One-Time Share Links',
            lede: 'Give someone with no account one title, once, for a day.',
            body: `
Open the \u22ef menu on a film, show, season, episode, album or song (or **One-time link** on an album's page) and pick **Share a one-time link**. Send the link however you like.

A playlist is different: **Share a link** on one of yours, here or on the manager's **Playlists** page, makes a link that keeps working until you end it. It has the picture you gave the playlist. **List only** shows the songs and plays nothing; **Play from here** lets them play it from your server, 24 hours each time they open it. **New link** in Shared links swaps the address for a new one, and the old one stops.

A listening party has a link of its own, made in the party: see **Listen together**.

**Let them download the files** is there for a song, an album and a **Play from here** playlist, when **Downloads from share links** is on in your permissions. The page gets a Download button on every song and one for all of it as a ZIP. It's off until you tick it. You can switch it off again in **Settings \u2192 Shared links**, but what somebody saved is theirs. A playlist that's in the catalog gives no downloads.

Someone with a SoulSync of their own can follow that playlist from there: see **Playlists from Other Servers**.

- **It opens once.** The page shows what you shared and a Play button; whoever presses Play first has it. Looking at the page, or a chat app making a preview, doesn't use it up.
- They have **24 hours to press Play**, then **24 hours to watch** as often as they like. A refresh is fine. Closing the tab ends it.
- The page is this same player with only that title in it, in order: an album's songs, a season's episodes, or a whole show season by season with the specials last. Nothing else on the server can be reached with the link, and nothing they play is recorded.
- They see what **you** can see. A library hidden from you, your age limit and the quality limit for watching away from home all count.
- **Settings \u2192 Shared links** lists your links, says when one was opened and what's playing, and **End** stops it. Admins see everyone's.
- Only people with **Share links** turned on in their permissions can make them; admins always can.
- For someone outside your home the server needs an address that works from outside (Settings \u2192 Devices). The share window says so when it doesn't have one, and warns you when this server doesn't ask anyone to sign in.
`
        },
        {
            id: 'psocial-follow-playlist',
            title: 'Playlists from Other Servers',
            lede: 'Someone sent you a playlist link from their SoulSync. Follow it here.',
            body: `
Open **Playlists** in the player and pick **Shared**, or open **Social** in the manager's sidebar. Press **Add by link** and paste it. You see what it is before anything is added.

- **A list only link** becomes a playlist here. Its songs are matched to your library, it refreshes every day with your other mirrored playlists, and it can download what you don't have, like any of them.
- **A link that plays** keeps nothing here. The songs play from their server, in this player and its queue, for as long as the link works. You need the right to play songs that aren't in your library, and a profile that hides explicit music can't follow one. It plays in the web player only for now.
- **Only for this server** makes yours the only SoulSync that can follow the link. Its page still opens for anyone who has it. Whoever shared it sees this in **Settings \u2192 Shared links** and can let any server follow it again.
- **Copy its files here** is there when whoever made the link lets its files be downloaded, for songs and albums too. They go into your Import folder, whole albums at a time, and what you have already is left out. **Shared** shows how far it is. Auto-import files them if you have it on; if not, they wait on the Import page. You need the right to import.
- When the link has ended, or their server is off, the card says so. A playlist that was copied keeps all its songs.
- **Stop following** in a card's \u22ef menu lets go of the link. A copied playlist stays as one of your own.
- An admin can follow a server at home or on the same Tailscale network. Everyone else needs an address that works from outside.

**The catalog.** With MetaSync connected (a version that has the catalog) you can take playlists other servers published. It's **Catalog** on the manager's **Social** page, and in the player's **Playlists**, right after **Shared**. The newest are there when you open it. Search by playlist, person, artist or song, tap a genre or a tag to see only those, or pick **Fits your library** to have the ones with artists you know first. Open one to see all its songs; the ones you have are ticked. **Mirror it** makes it a playlist here that changes when they change it, **Copy it** makes one of your own with the songs as they are now, and one that plays from their server has **Follow**. To put one of yours in, share it and tick **Publish to the MetaSync catalog**. Give it tags of your own there (workout, christmas); its main genres are added for you. Up to 10 playlists of one server can be in it. It's public then: people see its songs, your name here, and this server's name and address, and a **Play from here** link lets them listen from your server. Untick it or end the link and it's taken out. **Report this playlist** at the bottom of somebody else's tells the people who run MetaSync that something is wrong with it.
`
        },
        {
            id: 'psocial-friends',
            title: 'Friends on Other Servers',
            lede: 'A profile of your own, friends with a SoulSync of theirs, and what you both like.',
            body: `
Open **Friends** in the player, or **Social** in the manager's sidebar: it's on the music, video and games side. With MetaSync connected (a version that has profiles) you can be friends with people on other SoulSync servers. Everybody in your house with a profile shows up without it.

**Your profile.** Pick a name others find you by, a picture, and who can see your page: everybody, people with your friend code, or only friends. Nothing is shared until **Show my profile** is on and saved. **View public profile** then opens it the way others see it, with a card that says who that is.

**How it looks.** Six templates dress your page: **Midnight**, **Sunset Vinyl**, **Clean Light**, **Neon Nights**, **Paper** and **Mono**. Each has its own banner, colours, cards and heading font; what's on the page stays the same. **Accent colour** changes the buttons, bars and small details (Mono stays black and white). You see it in the preview right away, and nobody else does until **Save changes**. Your card on a friend's page wears it too. A MetaSync that doesn't know templates yet keeps everything else and shows others the default one; SoulSync sends yours again once a day.

- **Show what I'm playing** is off at first. Friends then see the song as it plays here. A private session is never shown.
- **Show what I play most** sends your top artists, albums and songs of the last 30 days and 6 months. If your profile has no Last.fm or ListenBrainz of its own, what you play is counted together with the rest of the house, so it isn't sent.
- **Show my playlists** lists the ones you published to the catalog.

**Finding friends.** Search for a name, or give each other your friend code. They see your request on their Friends page and accept it, decline it or block you. 

**The rules.** The first time you share something (your page, a request, a message, a playlist in the catalog) SoulSync shows a few short rules and asks for your yes. It asks each person once, and again only if the rules change.

**Blocking and reporting.** The three dots on somebody's page, or in a conversation, have both. Somebody you **block** can't see your page, ask to be friends or write to you, and nobody tells them. You can let them back in at the bottom of your Friends page. A **report** goes to the people who run MetaSync with the reason you pick; they can take a page or a playlist down. When it's about messages you tick the ones that go along, up to 10. Nobody but you and your friend can read the others.

**A friend's page** shows what they're playing now (**Play it too** starts it here), how close your tastes are with every artist you both play, and their top artists, songs and albums of the last 30 days or 6 months. Songs you have play from your library. Below are the artists they play that you don't have, and their playlists to follow. **Make a blend** makes a playlist from both of you, with the songs you have already in place. Press it again later and the same playlist is made new.

**Messages.** Write to a friend from the bubble on their card, **Message** on their page, or **Messages** beside your friends. What you write is sealed on your server and opened on theirs. MetaSync only carries it, it can't read it, and it forgets it once it arrived.

- Under your last message it says **Sent**, **Delivered** or **Read**. If you'd rather not say when you've read something, switch that off with the cog above the list.
- A message that couldn't go says why and has **Try again**. One that nobody picked up in 30 days says that too.
- **The three dots** in a conversation show a safety code. Your friend sees the same digits; compare them once if you want to be sure nobody is in between. If they make a new key, the conversation says so.
- **Clear my copy** deletes a conversation here. Your friend keeps theirs.
- Text only, up to 4,000 characters, between two friends. When you stop being friends you can still read what's there, but not write.

If you made your profile before messages existed, they're off until you press **Turn on messages**. Both servers need a MetaSync that has them. The phone and TV app has messages too, under Social, from version 1.0.31.

**Leaving.** Switched off, your page is emptied and nobody finds you; friends keep your name. **Delete profile** takes it off MetaSync with all friendships. When MetaSync can't be reached at that moment, SoulSync keeps trying once a day.

An admin can take **Friends on other servers** from a profile in **Settings > People**. Children's profiles start without it.
`
        },
        {
            id: 'psocial-plugins',
            title: 'What Plugins Add',
            lede: 'Rows, menu entries and pages that come from plugins.',
            body: `
When an admin added plugins (see [Plugins](#docs/set-plugins)), what they do stands where it belongs:

- **Rows** on Music, Explore, Movies and TV, and on the pages of artists, albums, playlists, movies and shows, with the plugin's name under the title.
- **Menu entries** when you right-click or long-press a song, album, artist, playlist, movie, show or episode. Some ask something first. Tick several songs, and what a plugin does with all of them is in the bar below.
- **Albums** can have headings between the songs, like the works on a classical one.
- **Search** shows what a plugin found under its own name.
- **Plugins** in the sidebar lists the ones that have a page. **Add to sidebar** on such a page gives it a place of its own there, which you can move like any other under **Settings > Sidebar**.
- **Settings > Plugins** in the player lists them. Switch one off and it's gone for you alone: its rows, its page, its entries in menus and search, and it doesn't hear about your downloads, your playlists or what you play. Or keep it and pick **where you see it**: on Home but not in search, for example. What it hears has switches too. If one wants something from you, like a city or a name, that's there too. Only you see what you type.

Songs a plugin names that aren't in the library say so, and can be asked for like any other.
`
        },
        {
            id: 'psocial-comments',
            title: 'Comments, Replies and Reactions',
            lede: 'Every title page has a conversation.',
            body: `
Comments sit on a title's page, newest first. Each takes reactions (yours is lit; tap one to add or take it back) and replies, one level deep. The author hears about a reply or a reaction. You can delete your own; an admin can take down anyone's. The moments you kept for yourself show under the comments as time chips.

The line above the comments says how many people reacted while watching, with what they reacted most.
`
        },
        {
            id: 'player-watchlist-sync',
            title: 'Watchlist Sync (Plex, Jellyfin, Emby)',
            lede: 'Your watchlist kept in step with your own Plex watchlist or your Jellyfin or Emby favorites.',
            body: `
Open **Settings \u2192 Watchlist sync** in the player. Everyone links their own account, so each person's list stays theirs.

- **Plex**: **Connect Plex** opens Plex's own page to approve SoulSync (your password stays with Plex). Admins can also pick **Use the server's Plex account**. A Plex watchlist holds any title, so titles you don't own come over too.
- **Jellyfin or Emby**: uses the favorites of the user your profile is set to (an admin sets it in Settings \u2192 Profiles). Favorites only hold titles the server has, so a title it doesn't have waits and goes over once it does.
- **Direction**: **Bring in** (the default) brings changes made there here, **Send out** sends changes made here there, **Both ways** does both.
- **Sync on its own** syncs every 30 minutes and soon after you change your watchlist. **Sync now** runs it right away.

How it stays safe:

- Titles match by TMDB id, never by name.
- Only changes move: a title added on one side since the last sync is added on the other, one removed is removed. A title you removed doesn't come back.
- The first sync (and the first after you change the direction) shows what would change first, and a first sync never removes anything.
- If Plex or the server can't be read, nothing changes. If a whole list empties at once, the removals wait for **Sync anyway**.
- A title you don't own sits on your watchlist with a **Not in your library** tag and opens its title page. Saving it never downloads or requests it; **Request** on that page still does that. When the library gets it, it shows as a normal title and you're told it arrived.
- An admin can turn watchlist sync off for everyone in the same section.
`
        },
        {
            id: 'psocial-reviews',
            title: 'Ratings and Reviews',
            lede: 'Half stars on anything you play, and what you thought.',
            body: `
**Your rating** is half stars, from \u00bd to 5, on films, shows, seasons, episodes, albums, songs, audiobooks, podcast episodes and YouTube videos. Set it with **Rate** beside **Watchlist** on the title page (it shows your stars once you've rated, \u2605 4\u00bd; click it to change them, arrow keys move half a star, and the rating you gave again takes it back), with **Rate\u2026** in a song's, album's or card's menu, or on the small **Rate it?** card that shows in the corner when you finish something. Songs and albums share their stars with your music apps: rate an album in Symfonium and the player shows the same stars. A music app shows a half star rounded up.

- Point at a bar under the score (or tap it) to read it: \u201c12 people gave 4\u2605\u201d.
- **On your server** sits beside TMDB, IMDb and the rest: the average of everyone here who rated it. Click it to go to the reviews.
- **Reviews on your server** is a section on the title page: the score, how the stars fall, your review on top, then everyone else's, **Newest**, **Most helpful** or **Friends first** (people you've sent something to, had something from, or watched a party with).
- A review is your stars plus words if you like (up to 5000 characters). Tick **Has spoilers** and it stays blurred until someone taps it. Tick **Only me** and nobody else reads it (your stars still count in the server score). You can change it or delete it any time; an edit says so.
- Reviews take reactions and replies like comments, and a **Helpful** tap from anyone but the author. You hear about replies, reactions and helpful taps, and when someone reviews something you sent them. Both are switches in Settings \u2192 Notifications.
- **Your ratings** in the sidebar lists everything you rated, newest or by your stars, one kind at a time. Movies and TV sort by **My rating** or **Server rating** too.
- Home has a quiet **Reviewed on your server** row with what people said lately. It isn't there when nobody reviewed anything.
- The **Rate it?** card only shows when you played something through, once per title, never when you already rated it, and goes by itself. **Don't ask me** turns it off; Settings \u2192 Reactions and sharing turns it back on.
- Your high ratings of songs and albums count toward your mixes and recommendations; low ones count against the artist.

Only titles you can see show reviews, the same rules as comments. A kid's profile rates with stars only, unless an admin turns on words for kids. The guest reads reviews but can't rate or write. An admin can take down any shared review.
`
        },
    ]
});

registerDocsSection({
    id: 'player-people',
    needs: 'everyone',
    title: 'People Pages',
    icon: '\u{1F3AD}',
    pages: [
        {
            id: 'ppeople-page',
            title: 'An Actor or Director\u2019s Page',
            lede: 'Click anyone in a cast or crew row and their page opens, in the browser, on a phone and on a TV.',
            body: `
What you have of theirs shows first, then the rest fills in from TMDB.

- **Up next for you**: their titles in your library you haven't finished, the ones you're part way through first.
- **Known for**, then **Photos**: every photo TMDB has. Click one and it opens full screen; arrows (or left and right on a remote, or a swipe) go through them.
- **In their films**: scenes they're tagged in on TMDB and the backdrops of their best-known titles you own.
- **Filmography**: a tab per department (Acting, Directing, Writing, Production\u2026), sorted **Newest**, **Oldest**, **Most popular** or **Best rated**, and filtered to **In your library**, **Not yet**, **Movies** or **TV**. Upcoming titles say when they're coming. A title you don't own has **Request** in its menu, the same request as on its own page, with your profile's rules.
- **Works often with**: the people on two or more of their titles in your library, each a link to their own page.
- **Career**: born, age, birthplace, years active, how many movies and shows, their best rated work (on enough votes to mean something) and what's coming up, with links out to IMDb, Wikipedia and their socials.
- **Follow** puts them on your video Watchlist: their new work is added as it's announced. It needs the right to download.

A kid's profile only sees what its rating limit allows, photos from those titles included.
`
        },
    ]
});

registerDocsSection({
    id: 'player-notifications',
    needs: 'everyone',
    title: 'Player Notifications',
    icon: '🔔',
    pages: [
        {
            id: 'pnotify-what',
            title: 'What You Hear About',
            lede: 'The bell at the top of the player, and your phone, tell you what is new for you. Only what is new for you.',
            body: `
The **bell** in the player's header shows how many notifications you haven't read. Click it for the list: each one opens what it's about and counts as read. **Mark all read** clears the count, and the **x** on a row dismisses it.

Each kind is a switch in **Settings → Notifications**, and your phone app reads the same switches:

| Kind | When | On to start |
|---|---|---|
| **New episodes** | A new episode of a show you're watching (you played an episode in the last 120 days, or it's on your watchlist). Never more than one a day per show: a second episode the same day turns it into "3 new episodes of …". | Yes |
| **Featured films** | A well-reviewed film arrives in the library. TMDB has to rate it 7.0 or better and the other scores SoulSync has (IMDb, Rotten Tomatoes, Metacritic) have to agree. Never more than 3 a week. Turn on **Also films not in your library** to hear about the best of what's just out in cinemas too. | Yes |
| **From your watchlist** | Something on your watchlist is ready to play. | Yes |
| **Your requests** | Something you asked for is ready, or it was declined. | Yes |
| **Season premieres** | A new season of a show you've watched starts in the next few days, and again when episode 1 lands. | Yes |
| **Leaving soon** | Something you started is on the server's Shelf Life list to make room. | No |
| **Downloads ready** | A smart download finished on your phone. Each phone can turn this off for itself. | Yes |
| **Watch party invites** | Someone scheduled a watch party, or asked you to one. | Yes |
| **Messages from the admin** | A message sent from Server Activity. These always come through. | Always |
| **New music** | A new album from an artist you've played a lot lately. | No |
| **Memories** | Home videos filmed on this day in past years, once a day at the time you pick. | No |

Nothing is ever about a title your profile can't see: hidden libraries and rating limits apply to notifications too.

> [!TIP]
> **Send test** in Settings → Notifications shows you what one looks like, in the bell and on your phone.
`
        },
        {
            id: 'pnotify-when',
            title: 'Quiet Hours and the Daily Digest',
            lede: 'Hear about things when it suits you.',
            body: `
- **Quiet hours**: nothing arrives between the two times you set, on your own clock. What came in overnight arrives when quiet hours end. Messages from the admin still come through.
- **Daily digest**: one notification a day, at the time you pick, with everything new instead of one each. Watch party invites and messages from the admin still come straight away.

**Browser notifications**: the web player can also pop notifications up while it's in a background tab. Turn them on from **Settings → Notifications → Browser notifications**; your browser asks once. If you said no before, allow notifications for this site in your browser's site settings.

**On your phone**: the SoulSync app checks for new ones every 15 minutes or so, and whenever you open it. Android asks once for permission, from the app's notification settings. Each kind has its own channel, so Android's own notification settings can tune them too.
`
        },
        {
            id: 'pnotify-admin',
            title: 'For Admins',
            lede: 'One automation keeps everyone up to date.',
            body: `
The **Player Notifications** automation runs every 5 minutes. Each run reads only what changed since the last one (new files, new albums, airing dates), so it costs next to nothing. Its first run only marks where it starts: turning it on never sends anyone the whole library.

A message you send to someone's screen from **Server Activity** is kept in their notifications too, so a phone in a pocket sees it later.
`
        },
    ]
});
