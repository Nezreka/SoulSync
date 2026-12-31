registerDocsSection({
    id: 'discover',
    needs: 'music.discover',
    title: 'Discover Artists',
    icon: '✨',
    pages: [
        {
            id: 'disc-hero',
            title: 'Featured Artists',
            lede: 'A rotating showcase of recommended artists based on your watchlist — jump into any of them with one click.',
            body: `
The hero showcases **recommended artists** based on your library. Each slide says why it was picked (the artists of yours that point to it), how well known the artist is, its genres, and whether you own anything by them. The row of faces along the bottom is the whole rotation: click one to jump to it. The rotation pauses while your pointer is on the hero.

- **Add to Watchlist**: follow this artist for new release scanning
- **View discography**: browse the artist's albums and download
- **Watch all**: add every featured artist to your watchlist at once
- **See all picks**: see 50+ similar artists with enrichment data

![Featured artist hero slider](disc-hero.jpg)

**Adventurousness dial**: drag it from safe to deep cuts and the recommended artists re-rank live. The dial is yours alone: on a shared server, turning it changes your Discover and nobody else's. A profile that never touched it follows the default an admin sets in Settings, Discovery.

**Further out**: artists one step past your recommendations, each labelled with the recommendations that lead there ("Via Soen, Karnivool"). On the safe end of the dial it only shows artists two or more of your recommendations point to; turned up, it reaches into the long tail, least popular first, and shows more. Artists you own, watch or are already recommended never show, and neither do blocked artists or genres. It builds in the background from your strongest recommendations, using the same lookup as the Similar Artists worker (and pauses with it), and refreshes weekly.
`
        },
        {
            id: 'disc-new-profile',
            title: 'A New Profile',
            lede: 'Discover is full on day one, and five artists you pick make it yours right away.',
            body: `
Until a profile has told SoulSync about **five artists** (played a couple of times each, on its watchlist, or picked by hand), Discover doesn't wait for a watchlist scan to have something to show:

- **Trending picks**: the hero and Recommended Artists fill from charts SoulSync already reads, Deezer's genre charts, SoulSync Charts from the network, and Beatport when it has been opened. Every pick says where it came from, for example *Trending from Deezer's Rock chart*. Artists you already own are left out.
- **Make Discover yours**: a banner at the top offers the quickest ways in. **Pick artists you love** opens a picker: search, or browse what's popular by genre, and choose five or more. **Connect ListenBrainz** and **Connect Last.fm** open My Accounts (an account you already linked isn't offered again). **Import Spotify history** shows up once that import is on your server.

Picked artists count as artists you chose, exactly like your library and watchlist. Their similar artists are fetched the moment you save, the banner shows the progress, and the hero and Recommended Artists fill as each one lands, with the reason *Because you picked …*. The next watchlist scan builds on them like any other seed.

The banner is per profile. Hide it with **×** and it stays hidden; once a profile has enough history it never shows again.
`
        },
        {
            id: 'disc-playlists',
            title: 'Discovery Playlists',
            lede: 'Auto-generated playlists from your discovery pool and your own listening data.',
            body: `
SoulSync auto-generates playlists from your **discovery pool** (similar artists found during watchlist scans) and your **listening data**:

| Playlist | Description |
|----------|-------------|
| **The Archives** | Your Discover Weekly — curated discovery picks |
| **Daily Mix** | Up to six mixes of the artists you play together, mostly songs you own, new every day |
| **Discovery Shuffle** | A shuffle of the discovery pool with a gentle lean toward artists near what you play — different every refresh |
| **Fresh Tape** | Release Radar — new releases from artists you follow |
| **Genre — X** | Discovery picks within one genre, leaning toward artists near what you play. Only genres your pool has music for are listed |
| **Hidden Gems** | Low-popularity picks, chosen from artists near what you play |
| **Your Listening Mix** | Tracks from artists matched to what you actually listen to |
| **Popular Picks** | Popular tracks from the discovery pool, chosen for your taste |
| **Seasonal — X** | Holiday / season-themed picks |
| **Time Machine — X** | A decade, as you would hear it. Only decades your pool has music for are listed |

![Discovery playlist cards](disc-playlists.jpg)

Each playlist can be played in the media player, downloaded, or synced to your media server.

The pool playlists (Popular Picks, Hidden Gems, Discovery Shuffle, Genre and Time Machine) draw mostly from artists near what you actually play, with some room left for strangers, and each refresh is a fresh draw. One version of each song, no audiobook chapters or compilation credits, no live recordings unless little else fits, and no artist twice in a row. Artists you blocked or set aside never reach a synced playlist.

On the Sync page, **Add playlist → Discovery playlists → SoulSync Discovery** lists every one of these, grouped, including the ones not built yet. That's the Daily Mixes and the built-in mixes, plus **On Repeat**, **Repeat Rewind**, your **blends**, the **mood mixes** and one per **Because You Listen To** artist, so a music app gets them as playlists that renew every day. In a music app, rating one of the songs recommendations added on the fly 1 or 2 stars counts as **less like this** for its artist, and 4 or 5 as **more like this**. **Import** builds one (when it isn't built yet), adds it to your playlists and opens it under **Mirrored**; **Import all** does every one not in yet.

## Daily Mixes

Each Daily Mix is one corner of your taste. SoulSync groups the artists you play most by how they actually go together: the ones you play in the same sittings, the ones listed as similar to each other, and the ones that share similar artists. A genre only counts when it is a rare one in your top artists, so a tag like "pop" can no longer glue unrelated artists into one mix. A big artist that fits no group still gets a mix of its own.

A mix is mostly songs you own (so it plays straight away): your artists first, a few owned artists that sit next to them and that you play less, and a handful of discovery picks from their similar artists, spread across several artists. One copy of each song, no short skits, and Christmas songs wait for November.

The mixes are rebuilt every day, shortly after midnight. Favourites usually make the cut and deep cuts sometimes do, and anything a mix played in the last three days is less likely to come back, so each day sounds like the same taste with different songs. Mix numbers stay with their artists, so a synced Daily Mix 2 keeps its flavour on your server. Blocking an artist, or saying more or less like this, rebuilds them straight away.

## What you love counts too

Your taste isn't only what you play. Three things you said you love feed the same seeds, per profile:

- **Liked Songs**: every song you hearted counts for its artist (up to four songs' worth per artist).
- **Server favourites**: songs you starred or rated 4 or 5 on Plex or Navidrome (and Jellyfin users linked to a profile), as read for the Expired Download Cleaner's keep list.
- **Your Watchlist**: an artist you follow, more so in the first three months after you add them.

Each one is weighed against your own play counts, so a liked artist sits among the artists you play rather than above your real favourites, and someone with few plays still gets seeds from what they liked. Artists you love but never play add at most 25 seeds, strongest first, so a long Watchlist can't crowd out what you actually listen to. Daily Mixes, Discover recommendations, Recommended Stations and the taste behind the Discover playlists all use them.

## Jump back in

The top of Discover greets you and puts what you go back to in one grid: **Flow**, On Repeat, your first Daily Mixes, the mood that suits the hour, and Repeat Rewind.

- **Flow** is one tap for endless-feeling listening: your favourites woven with the tracks of theirs you never play and their neighbours in your library. Every press is a fresh draw, and every track is one you own.
- **On Repeat** is what you've played most in the last 30 days. **Repeat Rewind** is what you had on repeat 2 to 12 months ago and then stopped playing.
- **Blend** mixes two people's listening into one playlist, leading with what you both play. It needs both of you to have your own listening history and **Share my listening** on (My Account → Your listening; Discover asks once). You get up to three, with the people whose taste is closest to yours.

## Mixes for right now

Under Made for you, mixes read straight off what you play. Every song is one you own.

- **The time of the week** ("Tuesday morning", "Saturday night"): what you play at this hour of this day, and as many again that go with it. When the habit is a weekday or a weekend one rather than a single day, it says so instead. It shows once you've played enough at that time on a few different days.
- **Eras** ("90s trip hop"): a style and a decade you've been in lately, with the songs of it you haven't got to. The decade is when the album first came out, not the reissue.
- **Best of** an artist you're on right now: their biggest songs, your own favourites moved up.
- **Rediscover**: songs you loved and haven't played in a year.
- **Never played**: songs you own by the artists you love and have never heard.

The time of the week changes through the day, the others hold for the week.

## Sounds of your library

Your own songs sorted into scenes by how they sound and what style they are: a mix per scene, up to 18 on the shelf. The ones nearest what you play come first and say why, the rest take turns, and every Monday there's a fresh draw. Two songs per artist at most, in an order that flows from one to the next.

It needs [Song analysis](#docs/player-song-analysis) to have got through enough of the library; until then the shelf stays away. Synced as a playlist, one keeps renewing after the shelf has moved on.

## Moods

Chill, Focus, Energy, Feel Good and Late Night mixes, built from **your own albums**: an album whose Last.fm tags (or AudioDB mood) say chill puts its tracks in the chill pool. Every track is one you own, so a mood plays straight away. Picks lean on what you play, spread across artists, and change once a day. Moods fill out as more of your albums get Last.fm tags.

## Your week, and what your collection is missing

Under the hero, **Your week in music** shows your plays over the last 7 days (and the change on the week before), a bar per day, your streak, and who was on repeat, with one tap to play your top tracks. **Your collection is missing** names the genre you play most out of proportion to what you own, with a button into that genre.

Further down, a **spotlight** puts one new release from the artist you've played most this week across the full width of the page.

## Charts

**Top in <your country>** on Discover shows the top ten of the country's most played songs today, and **Full chart** opens all 100 (or \`/charts\`). Songs come from Deezer's own chart for the country (Apple Music's when Deezer has none), albums from Apple Music's most played.

Beside the country (pick **Worldwide** at the top of the list for the whole world, from Deezer) there's a **style**: rap, rock, electronic, jazz and more, for songs and albums. A style worldwide is Deezer's chart of it. For one country nobody lists plays per style, so there it's what sells most on iTunes, and a small country's list can be short. **Add as playlist** is there for the charts Deezer keeps a list of: a country's or the world's, all styles.

The chart page shows the #1 large, 2 to 10 as cards, then the rest as a numbered list (20 at first, **Show all 100** for the rest). Every entry says how it moved since the day before (up, down, **New**, or **Back** for a song returning), its peak, how many of the last 14 days it spent at #1, and a check when it's in your library. The play button on a song starts the chart from there: songs you have play from your library, missing ones only join when the queue's auto-download is on. With it off, play on a missing song plays just that song from **Settings > Downloads > Stream and preview source** (the Deezer 30s clip, YouTube or your download source). Each song (the #1, the cards and every row) also has **add to playlist**, and for a song you don't have **add to wishlist** and **download** (the same download window search uses). Both file it under its real album; a song the chart names no album for (the Apple feed) skips the wishlist and goes through the download window, which matches it first. The star turns to **In wishlist** once it's added. A profile that asks first gets one **Request** instead, and one that can't get music sees neither. A clean (kids) profile plays only songs in your library, and explicit songs drop off the chart for it. The chart is fetched again every 5 hours and kept for 30 days, which is where the movement comes from.

A country nobody has opened yet is fetched the moment you pick it, ahead of any background Deezer work, so it shows in a second or two (when Deezer is too busy, Apple Music's list stands in and Deezer's replaces it a few minutes later). If a chart can't be fetched, the page says so with **Try again**.

Pick your country on the chart page; it's kept for your profile only. **Add as playlist · get N missing** keeps a song chart as one of your playlists, kept up to date like any Deezer playlist, and opens it, where you can download only what you don't have. Blocked artists are left out, as everywhere on Discover.

## Music news

**Music news** on Discover shows the newest stories about your artists, and **All news** opens the full page (or \`/news\`). The stories come from 72 music sites' feeds, in groups: Major, Indie, Hip-hop & R&B, Pop, Electronic, Rock & punk, Metal, Country & roots, Jazz, Classical, Latin, Live and Industry.

Every artist page has an **In the news** list with that artist's newest stories (any artist, not only yours), matched with the same rules. **Tell me about artists I watch** on the News page sends you a notification when a new story is about an artist on your watchlist: only stories from the last two days, at most three at a time, off until you turn it on.

**For you** is the stories that name an artist on your Watchlist, one you play a lot, or one in your library (their other names count too). **Top stories** is everything, newest first. Pick a group to see one kind of site. A name that's one word or a common phrase (Tool, Low, The National) only counts when the site tagged the story with it, or the summary clearly means the band, so a story about "the best tool for the job" stays out.

Each story shows its picture, the site, when, the headline, a line of summary and which of your artists it's about. The headline opens the story on the site; SoulSync never copies the article. The bookmark saves it to your inbox. Stories about artists you watch or play a lot land in your inbox on their own, with the site's name. Stories are kept 30 days. Blocked artists never show.

Admins get **Feeds**: music news on or off for the server, each group and feed with how it's doing (answered, or didn't answer and why), **Check now**, and **Add a feed** (any rss or atom address). A feed that stops answering is asked less often, up to once a day, and its stories stay meanwhile; the page says which feeds are showing cached stories. A built-in feed can be turned off, one you added can be removed.

## Tell it what you think

The **⋯** on anything Discover recommends takes your answer:

- **Save for later**: keeps it in your inbox.
- **More like this**: that artist ranks higher, and so does everything else the same artists of yours lead to.
- **Less like this**: that artist ranks lower everywhere, and lowest where the same artist of yours would bring it back.
- **Not now**: gone for 30 days.
- **Block**: that artist is never recommended or downloaded, until you unblock them.

More and less also add up by kind of music. One "less like this" on a country singer changes little; after three or four, country ranks lower in the recommendations, the radio, the mixes' discovery songs and the pool playlists. What you play a lot is left alone, so saying no to one metal band isn't saying no to metal.

## What your taste is learned from

Some of what you play isn't your taste: the kids' songs, a sleep playlist, one bad week. **Don't learn my taste from this** on a song, an artist, a playlist or a mix stops its plays from shaping your mixes, radio and recommendations. Those plays still count in your history, stats and scrobbles. Old plays go too, and **Learn my taste from this again** brings them all back.

It's in every song's menu, on the artist page, in a playlist's **Settings** and in a mix's **⋯** menu. The Blocked Artists window lists everything you left out. It's yours alone; nobody else's recommendations change. For an artist you never want to see at all, block them instead.

## Blocked genres

The Blocked Artists window (the Blocked artists button at the top of Discover) also holds **Blocked genres**: type one, or pick from the genres your library uses most. A blocked genre is never recommended: shelves, mixes, recipes, stations and generated playlists skip it, and its sub-genres too (blocking metal takes black metal and heavy metal, not metalcore). Music you already own stays everywhere, and playlists made from your own listening (Daily Mixes, your genre playlists) keep theirs. An artist with no genre information isn't caught.

## Release calendar

**Release calendar** (on the New Releases For You shelf, or \`/releases\`, for a profile with the Library) puts every release of your artists, out lately and coming, on a month, week or agenda: the same views as the video calendar. **My artists** is every artist you have something by plus your watchlist; **Watchlist** only the ones you watch.

Each release says where it stands: **Owned**, **Wanted** (it's monitored, so the wishlist gets it, on release day for one that isn't out yet), **Upcoming** or **Missing** (out, and you don't have it). Open one for its cover, date and artist; **Get it when it's out** (or **Want it** for one already out) wants it from there, and **Don't want it** takes that back.

The releases come from your library's catalogue (every library artist's discography) and from ListenBrainz's list of everything announced or just out, 90 days either way. That list is read once a day in one go, so nothing about your artists is sent for it. Once a week MusicBrainz is asked about your artists too, for the few the list leaves out; only their MusicBrainz ids are sent. Opening the calendar starts that day's check when the last one is a day old, and **Check now** asks straight away. A release your library doesn't list yet links to MusicBrainz; your library adds it when the artist's discography refreshes, and it can be wanted from there.

## Genre Explorer

A row of genre pills in the **Explore & Build** zone near the bottom of the Discover page. Each pill shows an artist count and whether the genre has been explored — click one to open a **Genre Deep Dive** of that genre's artists.

![The Genre Map graph with its genre clusters and top-artists panel](disc-genre-browser.jpg)

## Because You Listen To

One shelf per seed artist — "Because You Listen To X" shows tracks related to artists you actually play, each shelf carrying its seed identity, a truthful reason, and resolved/unavailable counts so you know exactly what's playable.

## Recommended Stations

Stations turn an artist into endless radio. **Library Radio**, the first card, does the same for your whole collection.

- **The play button on the photo**: starts non-stop playback that keeps refilling itself
- **The name**: opens a finite snapshot (up to 40 library tracks) that stays fixed, so you can Download or Sync it without the track list shifting under you

## Inbox

New & Missing opens with your inbox: new releases from artists you watch, what's coming out, concerts, and news about artists you watch or play a lot (see Music news). Concerts need a Ticketmaster key; set **Concerts near you** in Settings, Connections (the Concerts service) (two letters, like US) to keep them to your country.

## Upcoming concerts

**Upcoming concerts** in New & Missing is where concerts live. With your area set it shows the next shows near you, your own artists (the ones you watch or own) first. **See all** opens the full list (/shows): every concert in your area by an artist you care about, the ones you watch, own, play and are recommended. Your artists come first and stand out, the rest follow under More you might like, each soonest first. Every show says why it's there, how far it is, and links to tickets. Filter by reason, add one show to your calendar with its calendar button, or **Add all to calendar** for the whole list.

Set your area once: type a city or postal code, pick the place (or press Enter for the first one), and choose how far you'll go (25 to 400 km). The place and the distance stay at the top of the list, so you can change either any time. Only what you type is looked up (by the Open-Meteo geocoder), never your location or IP address. The area is yours alone on a shared server.

The list always says what's going on: looking up your place, searching Ticketmaster, a missing key (and where to add it), a search that failed (with Try again), or nothing from your artists nearby (with a button to look further out).

SoulSync makes one Ticketmaster search for the whole area (a point and a radius) every 12 hours, in the background, instead of one search per artist, so every artist counts. A show only counts when the artist is on its bill, so tribute nights and festivals that merely mention them stay out. The Discover shelf, the full list and the inbox all read that one search: once you set an area, the inbox's concerts and the poster's "Live near you" come from it too, and the older dates from elsewhere go. Without an area the shelf shows what the inbox found for the artists you watch, like before. Needs a Ticketmaster key (Settings, Connections, the Concerts service).

## ListenBrainz Playlists

If ListenBrainz is configured, the Discover page also shows personalized playlists generated from your listening history: Created For You, Your Playlists, and Collaborative playlists.

**From listeners like you** is among them. ListenBrainz knows which of its listeners share your taste. This playlist holds what those people played most last month, without the songs you've heard already, and says who they are. A song two of them play comes first, and no artist gets more than two places. It's made new with the other ListenBrainz playlists, is in the player's Discover too, and can be synced like any playlist. Only their public pages are read, and they aren't told.
`
        },
        {
            id: 'disc-build',
            title: 'Build a Mix (recipes)',
            lede: 'A mix you describe once, that renews on its own schedule.',
            body: `
**Build a mix** on Discover opens the recipe editor. A recipe says what the mix is made of; SoulSync builds it, and builds it again when it's due. One song per artist, a source that comes up short hands its share to the others, and spare tracks stand in for any that won't download.

The songs show as you change the recipe, and each says why it's there. What you see is what gets saved.

![The Build a mix modal with seed artists, genres, tags and mix sliders](disc-build-playlist.jpg)

**Start from** cards at the top fill the form in from your own listening: Discover weekly, Release radar, Deep cuts, Recent favourites, Library blend and Top in your country. Change anything before you build it.

What a recipe can hold:

- **Seed artists, genres, tags, related artists**: what it draws on. Artists, songs and genres are found as you type. The seeds' own songs and the artists nearest them lead. Start from anybody: an artist you don't have yet is looked up. Tags only let in tracks tagged that way.
- **Sounds like**: up to five songs from your library. The library part of the mix is then the songs that sound closest to them.
- **Tempo**: from and to, in beats a minute. Only songs the analysis has listened to have one, so a tempo keeps the mix to your library.
- **Never these**: genres the mix never has. A genre takes its sub-genres too (metal takes black metal, not metalcore). This is never loosened to fill a short mix.
- **Years**: narrows every source. A mix that can't fill widens the years first, then tags, then genres, and says so on the card.
- **Deep cuts**: the songs an artist isn't known for. From your library it skips the song of theirs you play most; from discovery it prefers the less popular.
- **What it's made of**: shares of six sources.
  - *Your library*: tracks you have.
  - *Discovery*: new tracks by artists like your seeds.
  - *Trending*: the most popular new tracks that fit.
  - *New releases*: out in the last 60 days.
  - *Recent listening*: artists you've played in the last 30 days, a song of theirs you haven't played lately.
  - *Charts*: your country's most played today (the chart country is set on the Charts page).
- **Length and Renews**: every day, every week, or only when you ask. A daily mix can renew at a set hour; a weekly one on the days you pick (at 06:00 unless you pick an hour). Times are the server's clock.

A recipe built from recent listening or the charts alone needs no seeds.

Every renewal is a new mix. Songs from the last four rest, and the artists of the last one wait until the others have had a turn. An artist you haven't played comes in with one of their best known songs, and a live take or a remix only when there's nothing else.

On a mix card: **New tracks** builds it again now, **Edit mix** reopens the recipe, and there are three ways to keep it:

- **Keep as a playlist**: one playlist that always has the mix's current songs, so it syncs to your server, downloads what's missing and plays in every app. **Stop renewing the playlist** leaves it with the songs it has.
- **Playlist outside the library**: the same, but what it downloads stays out of your library until you like a song or press **Add to library** on it. A song the mix dropped is deleted a day later.
- **Save just these songs**: a copy of today's songs that never changes.

> [!TIP]
> To renew mixes on something other than a clock, use the **Renew Mix Recipes** automation action: after a library scan, after a playlist sync, or any trigger you like.
`
        },
        {
            id: 'disc-seasonal',
            title: 'Seasonal & Curated',
            lede: 'Time-of-year content plus two curated sections that refresh on their own.',
            body: `
The Discover page includes auto-generated seasonal content based on the current time of year, plus two curated sections:

- **Fresh Tape** (Release Radar) — latest drops from recent releases
- **The Archives** (Spotify Discover Weekly) — discovery picks sourced from your Spotify Discover Weekly

Both can be synced to your media server with live progress tracking.
`
        },
        {
            id: 'disc-holiday',
            title: 'Holiday Music',
            lede: 'Christmas songs only when it is the season, in every mix.',
            body: `
Christmas songs usually carry everyday genres (pop, soul, jazz), so they used to turn up in genre mixes and daily mixes all year. SoulSync now knows which songs are holiday music and keeps them to their season.

**What counts as holiday music**
- a holiday genre or mood on the song or its album: Christmas, Holiday, Xmas, Navidad, Hanukkah. A genre that only names someone (Billie Holiday) or is the song's own title doesn't count. The artist's genres never count: many services tag Mariah Carey or Weezer as Holiday for one Christmas record. For an artist who only makes holiday music, set the artist to On
- a holiday phrase in the track or album title: Jingle Bells, Silent Night, Feliz Navidad, Noël, Hanukkah, "A Charlie Brown Christmas" and so on. The bare word Holiday never counts (Madonna's and Green Day's Holiday stay everyday songs), and neither does an artist's name: Billie Holiday, Noel Gallagher or someone called Christmas
- what you set yourself: an artist, album or track has a **Holiday music** picker (Automatic, On, Off) in its settings or edit form. Your choice wins, a track over its album over its artist, and a rescan or a retag never undoes it

**Settings > Discovery > Holiday music**
- **In season** (the default): holiday songs play only between two dates you pick, November 15 to January 6 to begin with. In season a **Holiday** mix of the holiday music you own shows up on Discover and in the player
- **Always**: holiday songs can play in any mix, all year
- **Never**: they stay out of every mix and radio, and there is no Holiday mix

It covers daily mixes, genre and decade mixes, discovery playlists, recipe mixes, stations, library radio, Last.fm radio, the player's music rows and a music app's shuffle. Radio started from a Christmas song still plays Christmas songs, the Christmas seasonal playlist keeps its songs, and so does a recipe that asks for Christmas.

**For other apps**: turn on **Write a Holiday genre to your files** and holiday music gets a Holiday genre tag (new downloads, Write Tags and retags), so Navidrome, AudioMuse and others can filter it too.

**In the library**: the album list's filter has **Hide holiday** and **Only holiday**.

**A library of its own**: Settings > Library > Folders > **Secondary library** files holiday albums (or albums by a genre or album title you pick) in a separate folder, so your media server can show it as its own library and hide it from listeners off season. See the Library guide.
`
        },
        {
            id: 'disc-timemachine',
            title: 'Time Machine',
            lede: 'Browse your discovery pool by decade, from the 1950s to today.',
            body: `
Browse discovery pool content by **decade** — a **Decades** shelf of mix cards from the 1950s through the 2020s. Each decade is up to 50 songs from your discovery pool that you **don't have yet**, so it says nothing about how many you own from those years. The number on a card is how many songs its mix opens with.

> [!TIP]
> Time Machine is perfect for themed listening — throw on the 70s mix for a dinner party or the 90s mix for a nostalgia trip.
`
        },
        {
            id: 'disc-artist-map',
            title: 'Artist Map & Artist Web',
            lede: 'Your library as a map of who sounds like whom, in six views.',
            body: `
![The cards for the Artist Map and the Artist Web on Discover](disc-artist-map.jpg)

The cards under **Artist Map** and **Artist Web** on the Discover page open one full-screen map. Every circle is an artist, the bigger the better known, and a ring marks who's on your Watchlist. Switch between the views at the top:

- **Taste Map**: your library by genre. Artists who sound alike stand close together
- **Communities**: the scenes in your library, found by who sounds like whom, whatever their genre says
- **Discovery Web**: the same scenes with the artists you **don't have yet** standing around them, by the ones of yours they sound like
- **Watchlist**: the artists you watch, with others like them
- **Genres**: everybody SoulSync knows who plays one genre, in your library or not
- **Explorer**: one artist in the middle, who sounds like them around, and who those lead on to

![An artist picked on the Communities map, with who they sound like (made-up artists)](disc-artist-map-open.jpg)

**Click an artist** for their songs in your library, who's closest to them and who else sounds like them. From there you can watch them, start their radio, hear a preview, open their page, or make them the middle of the Explorer. A right-click (hold on a phone) has the same in a menu. **Connect to…** shows who lies between two artists.

At the bottom you pick what the size of a circle means (how well known they are, how much of them you have, how many connections, who joins groups), which lines are drawn, and whether only the ones you watch stay bright.

**Keys:** **S** finds an artist, **F** or **0** shows everything, **+** / **-** zoom, **←** / **→** go from group to group, **?** opens the guide, **Esc** goes one step back.

> [!NOTE]
> The first time, the map of a big library takes a little to draw and shows how far it is. After that it's kept ready and brought up to date in the background when your library changes.
`
        },
        {
            id: 'disc-stats',
            needs: 'music.stats',
            title: 'Listening Stats',
            lede: 'Analytics about your library and listening activity.',
            body: `
The Stats page shows analytics about your music library and listening activity, split into two tabs: **Listening** and **Library**.

![Listening Stats with the activity chart, listening heatmap and top artists, albums and tracks](disc-stats.jpg)

Listening data requires **Listening Stats** to be enabled in Settings → Discovery → Recommendations ("Collect listening stats from your media server") — it polls play history from your active media server (Plex, Jellyfin, or Navidrome).

- **Overview** — total plays, listening time, and unique artists, albums, and tracks
- **Top artists, albums, and tracks** — ranked by play count
- **Genre breakdown** — visual distribution of genres across your listening
- **Recently played** — your latest plays
- **Listening timeline** — activity over time

The **Library** tab shows operational facts instead: Library Health, Library Disk Usage, and Database Storage.
`
        },
    ]
});

registerDocsSection({
    id: 'chat-jukebox',
    needs: 'chat.use',
    title: 'Chat & Jukebox',
    icon: '💬',
    pages: [
        {
            id: 'chat-rooms',
            title: 'Chat Rooms',
            lede: 'Soulseek chat rooms and the community room, proxied through your slskd connection.',
            body: `
Open **Chat** in the sidebar — "Soulseek rooms & private messages". Everything here rides on your Soulseek connection: if slskd isn't configured, the page says **"Soulseek (slskd) isn't configured — set it up in Settings to join the chat."** and there is nothing to join yet.

![The Chat page with its Friends, Blocklist and Bookmarks entries and the Direct Messages section](chat-rooms.jpg)

## Layout

- **Guild rail** (left edge) — every Soulseek room you've joined is an icon button. The community room uses the SoulSync logo; other rooms show two-letter initials with the room name as tooltip. Click to switch rooms. Below a divider: the **✉ Direct Messages** puck with an unread-count badge (caps at "99+"), and a **+** button ("Browse Soulseek rooms").
- **Sidebar** — the current room name with a ⌄ caret, the channel list, three social buttons (**⭐ Friends**, **🚫 Blocklist**, **📚 Bookmarks**, each with a count badge), the **Direct Messages** conversation list, and your user panel at the bottom (avatar, name, "Online" or "Read-only").
- **Main area** — the room head, message list, and composer.
- **Right rail** — the ♫ Jukebox panel card, the 🎬 Watch Together card, and the user list with a "Find a user…" filter.

The room head shows, in order: **#channel-or-room** title, the room topic as subtitle, **✎** topic edit, **🔍** history search, **📌** pins (with pinned count), **♫ Jukebox**, **🎬 Watch Together**, a **SoulSync only / All messages** filter toggle, and **⚙ Chat settings** (admin only).

## Browsing and joining rooms

::: steps
1. Click the **+** button in the guild rail to open **Browse Soulseek Rooms**.
2. Filter with **Search rooms…** (client-side, first 200 rooms shown).
3. Each room shows **# name** plus **N online** and either a **joined** badge or a **Join** button. Private rooms never appear in this list.
4. Click **Join** — you switch to the room immediately and get a "Joined # name" toast.
:::

Room data refreshes on a 4-second poll, but only while the Chat page is visible and the browser tab is foregrounded — the timer stops when you navigate away.

## Leaving rooms

Hover a non-home room icon in the rail to reveal its **×** ("Leave …"), then confirm in the dialog (**Leave Room** / "Leave # X? You can rejoin any time from Browse rooms." / **Leave**). Leaving the room you're viewing drops you back into the home room. The home room itself is left by turning off **Auto-join** in Chat settings — then the page shows a join gate ("You've left the X room." plus a **Join room** button that flips auto-join back on). If you're not joined, the composer is hidden.

> [!NOTE]
> Managing the room set (browse/join/leave) is admin-only. The server reports \`can_manage\`, and room membership is visible to the whole Soulseek network.

## Sending messages

Type in the composer (**Message…**, 1000 characters max) and hit Enter or **Send**. Messages send via \`POST /api/chat/room/message\` and render instantly as an optimistic echo. Multi-line text is flattened to a single line on the wire because slskd drops messages containing newlines.

Two message modes, toggled in the room head:

| Mode | What it means |
|------|---------------|
| **SoulSync only** | Rich envelope format: formatting, replies, reactions, embeds, polls. Only SoulSync clients render it richly. |
| **All messages** | Plain text every Soulseek client in the room can read — no formatting, replies, or attachments. |

The composer toolbar: **bold / italic / strike / code / code-block / quote / spoiler** (hints: \`**bold** · *italic* · \`code\` · ||spoiler||\`), now-playing ♪ (**Share what you're playing (/np)**), wanted 🔍+ (**In Search Of: Post a Wanted card (/want)**), emoji, attach (**Share a file (filepost.dev)**), poll (**Start a room poll**), **GIF**, and **Send**. A reply bar ("↩ Replying to …") appears when you reply; a **New messages ↓** pill appears when you're scrolled up; files can be drag-dropped onto the message list ("Drop file to share in chat").

**Slash commands:** \`/np\`, \`/want\`, \`/iso\`, \`/friends\`, \`/blocklist\`, \`/bookmarks\`, \`/browse <user>\`, \`/upload\`, \`/shrug\`, \`/skip\`, \`/tune\`, \`/topic <text>\`, \`/play <text>\`, \`/poll\`, \`/pin\`, \`/gif\`. An unknown \`/word\` just posts as a plain message.

## Who can send

Admins can always send. Non-admin profiles can only send when **Let other profiles send** (\`soulseek.chat_member_send\`) is enabled in Chat settings. Without sending rights the composer locks ("Read-only — chat sending is admin-only on this server"), your user panel reads "Read-only", and room-management buttons disappear.

## Moderation

A moderator hover action (**🚫 Hidden for the room**) collapses a message for every SoulSync client into a stub — "🚫 Message from **X** hidden by a moderator" — which anyone can click to reveal locally; moderators get an **unhide** button. Moderators can also end any poll or trivia game, close threads, and kill Arcade games.

## Chat settings (⚙, admin only)

| Tab | Controls |
|-----|----------|
| **Profile** | Avatar picker — saves as soon as you pick one. |
| **Notifications** | **Mention sound** — "Play a sound when someone mentions or replies to you. This browser only." |
| **Privacy** | **Share what I'm playing** — "Everyone in the Soulseek room can see it. This browser only." |
| **Room** | **Room name** ("Soulseek room names are case-sensitive."), **Auto-join** ("Join the community room when SoulSync connects."), **Let other profiles send** ("Non-admin profiles can post as this Soulseek account."), **Answer "prove you're human"** ("Auto-answer the challenges some users send before a download.") |
| **Integrations** | **GIPHY API key** ("Free at developers.giphy.com. Enables GIF search."), **filepost.dev API key** ("Free at filepost.dev. Enables file sharing in chat."), **Shared files expire after** (Never / 24 hours / 7 days / 30 days) |

Room and profile settings save to the server; mention sound and now-playing sharing are per-browser.

> [!TIP]
> Click any username to open their user card: **⭐ Add Friend**, **🚫 Block**, **⭐ Bookmark**, **Mute**, **⚔ Challenge**, **Browse files**, **Message**. The peer file browser shows upload speed, queue length, free slots, and shared folders, with format filter pills (All / FLAC / Lossless / MP3 320k / VBR / Other) and a download dock ("N files selected" / size / **Clear** / **Download Selected**).
`
        },
        {
            id: 'chat-pm',
            title: 'Private Messages',
            lede: 'One-to-one Soulseek conversations, with unread tracking that follows you around the app.',
            body: `
![The Chat sidebar's Direct Messages section, where private conversations are listed](chat-pm.jpg)

## Starting a conversation

- Click a username anywhere → user card → **Message**
- The Social drawer's **💬 Message** buttons, or the peer file browser's **💬 Message**
- Clicking the ✉ puck in the guild rail opens your most recent conversation

## The conversation list

The sidebar's **Direct Messages** section lists every conversation: username, an unread dot, and a **×** ("Close conversation"). Empty state: "No conversations". Closing a conversation hides it locally (remembered per browser); the next unread message from that user un-hides it automatically.

The open-PM head shows the username (plus a ⭐ Friend badge when applicable), the words "private message", **📁 Browse Files**, and **✕ Close Chat**. Closing a conversation you were viewing returns you to the room.

## Unread indicators

- Unread dot on the conversation row
- Count badge on the ✉ puck (caps at "99+")
- A nav badge total across the app
- A rising PM count fires a toast: "New Soulseek message from X — open Chat to reply"
- Room mentions ping you app-wide too: "💬 X mentioned you in # Y" fires even when you're off the Chat page

## PM composer limits

PMs are **plain-text only** — the formatting toolbar, GIF, poll, now-playing, and wanted buttons are room-only. Emoji and file attach still work in PMs.

> [!NOTE]
> PMs use the same Soulseek connection as rooms, so the slskd prerequisite and the admin / "Let other profiles send" rules apply identically. The same rule decides who reads them: without "Let other profiles send", other profiles see no Direct Messages and no private notes on users.
`
        },
        {
            id: 'jukebox',
            title: 'Jukebox Auto-DJ',
            lede: 'A room-wide YouTube jukebox: queue tracks, vote on what plays next, and let Auto-DJ keep it fed.',
            body: `
The Jukebox lives in the Chat page header and the right-rail panel (toggled by the room-head **♫ Jukebox** button — "Room jukebox — listen together, vote on what plays next"). Everything is YouTube-based, and jukebox state is derived from the room's protocol events, so every SoulSync client in the room agrees on the queue.

![The community room head with the Jukebox and Watch Together buttons](chat-jukebox.jpg)

The headbar shows the **♫ Jukebox** brand, **♪ N listening**, the **📻 Auto-DJ** toggle ("Auto-DJ: when the queue runs dry, keep the music going with related tracks"), an **Add a song or paste a YouTube link…** input (200 chars) with an **Add** button, and a results dropdown.

## Tuning in and playback controls

- **▶ Tune in** / **Tune out** — tuning in announces you as a listener; tuning out destroys the player. The player follows the **room, not the panel**: a tuned-in listener keeps hearing while reading PMs or with the panel closed.
- **⏭ Skip N/M** — vote to skip ("Vote to skip this track (majority of listeners)"). Skipping needs a majority of tuned-in listeners (minimum 1).
- **🎧 Audio only ⇄ 🎬 Video** — persisted per browser.
- **Volume slider** (0–100) — persisted per browser, applied live.

There is no pause button — skip is the control.

## The queue

Add via the headbar input or **\`/play <text>\`** in chat. A pasted YouTube link goes straight into the queue; text goes through search and opens the **♫ Add to the jukebox** modal with video cards (thumbnail, title, channel, views, duration) to pick from.

| Rule | Detail |
|------|--------|
| **Cap** | 25 tracks |
| **Dedupe** | By video id — first submitter keeps attribution |
| **Ordering** | Vote winner plays first, otherwise FIFO — there is no drag-to-reorder |
| **Voting** | **▲ N** per row ("Vote to play this next"); your latest vote counts; the leader is marked "up next" |
| **Removal** | Your own submissions get a **×** ("Remove your submission") — only the submitter can remove |
| **History** | **Recently played (N)** expands the last 10 tracks, each with a **↻** ("Queue it again") button |

## DJ election

The DJ is the lexicographically-smallest protocol-capable SoulSync username in the room — clients that only speak the envelope format can never be elected. The DJ advances the queue when a track ends (detected via the player's ended state, elapsed-vs-duration, or a 15-minute cap for unknown durations, with a 15-second double-fire guard). If the DJ vanishes, any capable client takes over after 45 seconds. The watchdog runs on the 4-second room refresh even with the panel closed.

## Auto-DJ

Flip the **📻 Auto-DJ** headbar toggle (a shared room toggle — latest sender wins; toast: "📻 Auto-DJ on — the queue keeps itself fed"). When the queue runs dry and at least one listener is tuned in, the DJ requests a pick with the seed title and an avoid-list of recently played tracks: Last.fm similar tracks first, then similar artists, then your local similar-artist graph, falling back to searching the seed title. Auto picks queue marked **📻 auto** with a "why" credit ("similar to X") and stay vote- and skip-able. Cooldown is 25 seconds, and it never runs in an empty, unwatched room — "Auto-DJ is on, but it needs a starting point — add one song and it takes over from there."

> [!TIP]
> Jukebox needs the same Soulseek connection as chat. If the page shows the "slskd isn't configured" notice, neither rooms nor the Jukebox will work until Soulseek is set up under Settings → Downloads → Sources.
`
        },
    ]
});
