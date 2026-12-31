# MetaSync & SoulSync Charts

**[MetaSync](https://github.com/Nezreka/MetaSync)** is an optional companion program that runs next to SoulSync. Its first network is **SIN, the SoulSync Intelligence Network**: SoulSync installs that share small, anonymous taste signals once a week and get shared charts back.

> [!NOTE]
> SoulSync works exactly the same without it. Nothing is shared until you install MetaSync, join a pool **and** turn off Dry run.

## How it flows

1. **Weekly read, on your machine.** Early each Monday your MetaSync node reads last week's activity from SoulSync's local API: what you watchlisted, wishlisted, added and downloaded, plus what you listened to if you turned that on.
2. **One report a week, the only thing that leaves.** The node turns the week into yes/no signals keyed only by MusicBrainz IDs, such as "this install wishlisted album X". No titles, file paths, play counts or library listings.
3. **Counted on arrival.** The pool adds +1 to each album's count for the week and keeps nothing else from the report.
4. **Only crowds count.** An album appears in a chart only once **15 or more different installs** reported it that week. Below that it's never shown to anyone, and those counts are deleted after 3 weeks.
5. **Charts are built once, for everyone.** Each charted album contributes its 2 most popular songs by ListenBrainz's public statistics.
6. **SoulSync shows them.** The *Refresh MetaSync Charts* system automation asks your node for the charts once a day, matches every song in the background, and shows a chart only when every song in it is matched.

## Hear: what's this song?

Hold your phone up to a song and your own library says what it is, in a few seconds. No account and no other company: SoulSync gives every song a small fingerprint, MetaSync keeps them, and the app asks your server. It needs a MetaSync and an app version that have Hear.

- **Settings > Connections > MetaSync > Hear** has the switches and how far along it is. It works through the library in the background, new songs first, and makes room for whoever is playing something.
- It takes about 140 KB a song on MetaSync's computer, so 10,000 songs are 1.4 GB. Up to 50,000 songs it starts by itself. A bigger library waits until you switch it on.
- **Ask other servers too** (off) also asks the other SoulSyncs about a song you don't have. They get the fingerprint of a few seconds, never the sound, and can tell that somebody is hearing that song.
- **Like it or put it on your wishlist** right under the answer. SoulSync looks up the exact recording and its album first, and adds nothing when it isn't sure.
- The sound your phone records goes to your server and nowhere else, and it's dropped as soon as there's an answer.

## The charts

| Chart | What puts an album on it |
|---|---|
| **Trending in SoulSync** | Wishlisted or grabbed this week compared with the 3 weeks before, so a riser beats a steady seller |
| **Most Wanted** | Wishlisted, or still hunted after a week |
| **Just Landed** | Newly added to libraries this week |
| **Loved & Kept** | Kept past 14 days, minus albums people deleted |
| **Rising** | Demand at least doubled since last week |
| **Breakout Artists** | Artists whose watchlist adds at least doubled (20+ installs) |
| **On Repeat** | Played by 15+ installs that share listening signals |
| **Top Tracks · from ListenBrainz** | ListenBrainz's public weekly song chart, at most 2 songs per artist |

Charts are 25 albums and 50 songs, best songs first, and also come in **genre and decade editions** ("Trending: Hip Hop", "Trending: 2020s") once 8 charted albums share a tag. While the network is young, Trending and Just Landed fill empty slots from ListenBrainz's public charts, and the name says so ("Trending · SoulSync + ListenBrainz").

They show as a **SoulSync Charts** tab on the dashboard and a **SoulSync Charts** shelf on Discover. **Charts are offers, never orders**: opening one gives your profile its own playlist on the Sync page with the matches already in it, and nothing reaches your media server, wishlist or downloads until you press **Sync & download** (or turn on Auto-Sync for it). When the chart updates, your copy updates in place and keeps its matches, and if a chart leaves the network your copy stays yours.

<details>
<summary><b>What gets shared</b>: the nine signals and their defaults</summary>

<br>

Nine one-bit signals per album, artist or song per week, covering the last full week. "Played it 40 times" and "played it 3 times" look the same.

| Signal | Means | Default |
|---|---|---|
| `watchlist_add` | You started watching this artist this week | On |
| `wishlist_add` | You wishlisted this album this week | On |
| `hunt_demand` | Wishlisted 7+ days ago and still not downloaded | On |
| `recent_add` | The album landed in your library this week | On |
| `import_keep` | The album reached 14 days in your library (sent once per album, ever) | On |
| `download_grab` | You re-grabbed, upgraded or gap-filled an album you already had | On |
| `download_churn` | Downloaded 14+ days ago, then removed, confirmed by two weekly checks | **Off** (*Share drop signals*) |
| `listen_album` | You played 3+ different songs from the album this week, your 50 most played at most | **Off** (*Share listening signals*) |
| `listen_track` | You played this song on 2+ different days this week, your 50 most played at most | **Off** (*Share track listening signals*) |

- With listening signals off, MetaSync doesn't read your listening history at all.
- With them on, SoulSync only hands over the shared listening history, so a profile with its own listening account is never included.
- If one kind of event happens more than 500 times in a week (a bulk import, a drive remount), that kind isn't reported that week, so a report can never become a copy of your library.
- The node's **Payload preview** page shows the exact report before anything is sent.

</details>

<details>
<summary><b>Privacy, as built</b></summary>

<br>

- **Counted, not stored.** The pool keeps per-week totals per album, never your report and never which installs sent what.
- **No week-to-week tracking.** Each report carries a token that changes every week, only to stop a double send.
- **Keys stay yours.** The portal stores only key hashes, your node signs every request, and your pool key only works from the one node you approved. Revoking the key or unbinding the node cuts access on the very next request.
- **Members can't publish.** Nodes can only send their own signals and read charts. Only the official composer builds them.
- **Honest limits.** The pool sees a request arrive from an IP like any website (it doesn't store it), it briefly holds one week's report while counting it, and counts above 15 are public by design. The full data map is [DATA.md](https://github.com/Nezreka/MetaSync/blob/main/DATA.md) in the MetaSync repository.

</details>

<details>
<summary><b>Setting it up</b></summary>

<br>

1. **Get a pool key** at [metasync.ssync.net](https://metasync.ssync.net). It's shown once, and the portal only stores a hash of it.
2. **Run the node**: with our `docker-compose.yml` it's `docker compose --profile metasync up -d`, without Docker `python3 run.py` from the MetaSync repo. Open `http://localhost:8790` and set an admin password.
3. **Connect it**: **Settings → Connections → MetaSync → Connect**. SoulSync finds the node and shows a pairing code, approve it on the MetaSync dashboard and the two swap keys. Connecting joins nothing, it only lets the two programs on your machine talk.
4. **Join the pool**: paste your pool key into the same section. SoulSync hands it to the node and never contacts the pool itself.
5. **Approve the node** on the portal the first time it shows *waiting for approval*, checking the fingerprint matches the node's dashboard.
6. **Check the report, then send it**: the node starts in **Dry run** and only shows the report on its Payload preview page. Turn Dry run off when you're happy, and it reports once a week on its own.

To leave, **Disconnect** in the same section revokes the key SoulSync gave the node, and revoking your pool key or unbinding the node on the portal leaves the network completely. Help & Docs has a full **MetaSync** section with a flow chart and troubleshooting for every message the charts automation can show.

</details>

---

[All guides](README.md) · [Back to the front page](../../README.md)
