# Remote streaming

Watch and listen away from home for free. There is no paid tier, no account to buy, and your media never passes through anyone's cloud.

To report abuse involving a `connect.ssync.net` address, email admin@ssync.net (see [ssync.net/privacy](https://ssync.net/privacy)).

<p align="center">
  <img src="https://raw.githubusercontent.com/Nezreka/soulsync-mobile-app/main/docs/soulsync-connect-architecture.jpg" alt="How SoulSync Connect pairs the app and then streams directly" width="820">
</p>

## How pairing works

1. **Your server checks in.** SoulSync keeps one outgoing connection to the pairing service at `connect.ssync.net`, and gets itself a free Let's Encrypt certificate for its own name there. No port is opened for this.
2. **Add a device.** In **Settings > Devices > Add a device**, SoulSync shows a one-time code (`XXXX-XXXX-XXXX-XXXX`, 10 minutes, used once) and a QR. A phone's camera opens the app with the code filled in. On a TV, or anywhere typing a long code is a chore, choose **Sign in with a code** in the app instead: it shows a short code (`ABC-123`) and you type that into **Settings > Link a device** in the player on your phone or computer. Admins can let everyone link their own devices there; the device then joins as whoever approved it.
3. **The app finds your server.** The pairing service only ever sees a hash of the code. Your server answers with its addresses and certificate fingerprint sealed for that one app (HPKE, RFC 9180) and signed with the server's own key, so the service can't read or change them.
4. **Check the fingerprint.** The app shows the server's 12-character fingerprint, the same one shown under **This server** in Settings > Devices > Reach from outside. Pick a profile (with its PIN or password), and the app pins the server's certificate.
5. **Then it's direct.** Browsing, artwork and every stream go straight between the app and your server over HTTPS, home addresses first, your public address when you're out. If the pairing service is down, playback carries on.

## What you need away from home

At home, nothing: the app uses your home network address. Outside, your router has to let the app reach SoulSync's streaming port (TCP `8443`). Pick one:

- **Automatic remote access (UPnP / NAT-PMP)** in Settings > Devices > Reach from outside. Off by default. When your router answers, SoulSync opens the port, renews it and says which one is active (it steps to another port if the router's own admin page sits on 8443).
- **Forward TCP 8443** on your router to the SoulSync machine yourself.

In Docker, publish the port as well (`- "8443:8443"` under `ports:`); the default compose file only publishes 8008. Publishing it on another host port (`- "28443:8443"`)? Tell SoulSync with `SOULSYNC_CONNECT_PUBLISHED_PORT=28443` under `environment:`, so the app is told to dial 28443, not 8443.

**Check reachability** in Settings > Devices > Reach from outside fetches a one-time link through your remote address, and shows the same link as a QR to open on your phone with Wi-Fi off, so you see it reach the server from outside. If your internet provider gives you no public address of your own (CGNAT), no port forward will work; Tailscale or a Cloudflare Tunnel (below) still does, for the app too.

<a id="remote-access-blocked"></a>

## When your internet provider blocks incoming connections

**Settings > Devices > Reach from outside** says whether the outside can get to your server, and if not, why, in plain words: your provider shares one public address between many homes (CGNAT), a second router sits in front of yours, or no port is open yet. SoulSync works this out on its own: it asks your router for its internet address (read only, nothing is opened) and compares it with the address the pairing service sees. Then it offers two free ways around it, each a short guide with live checks:

- **Tailscale** (best for most people, video included): a private network between your own devices. SoulSync spots Tailscale on the server by itself (its `100.x` address, and the MagicDNS name when the `tailscale` command is there), checks your phone or TV shows up on the same account, and gives you a test link to open on your phone with Wi-Fi off. The SoulSync app then tries the server's Tailscale address whenever home doesn't answer, under the same pinned certificate as at home, so nothing else changes. In Docker, install Tailscale on the host (simplest), or run it as a sidecar with SoulSync on `network_mode: service:tailscale`.
- **Cloudflare Tunnel**: a public https address through your own free Cloudflare account and a domain you own. `cloudflared` runs next to SoulSync, and a public hostname points at SoulSync's web port (`localhost:8008`, or `soulsync:8008` in Docker). Paste the address into the card: SoulSync fetches it and only saves it once the answer is signed with this server's own key, so a typo or someone else's server can't slip in. Cloudflare's terms don't allow streaming video through a free tunnel, so use it for music, audiobooks and browsing, and Tailscale for movies and shows. The app uses the tunnel last, after home, the direct address and Tailscale.

Through a tunnel, SoulSync treats every request as coming from the internet: with **Require login** off, a browser gets a short notice instead of the profile picker (paired apps and music apps work as normal), and home pairing doesn't answer there. Nothing here talks to Tailscale's or Cloudflare's servers, and nothing costs money.

## Friend servers

Link your SoulSync with a friend's in **Settings > Devices > Friend servers**: one of you makes a code, the other types it, and the two servers talk straight to each other. Linking shares nothing until you tick it.

- **Visit each other's libraries** from the server switcher on the web, in the app, on Android TV and on Roku: the movie, TV and music libraries you each picked, under the age, speed and stream limits you set. Your place in a movie and your play counts stay on your own server, and a friend never sees your playlists, likes, wishlists or history.
- **Their music in your lists.** Switch it on per friend and the artists, albums and songs you don't have stand among your own in Music, search and shuffle, marked with their name, in music apps too. They play straight from the friend, nothing is copied, your own copy always comes first, and what a friend shows you is never passed on to anyone else.
- **Keep a copy** (off until the friend turns it on): **Copy to our server** on a friend's title asks their admin, or starts on its own if they allow that. Movies come in about as fast as they play and songs at four times that, inside daily limits and one upload cap the friend sets, then your server names, tags and files them like any download.
- **Let the wishlist look there too.** Tick a friend and the wishlist searches what they have after all your own sources, or wherever you put them in the order.

## Workers

A spare computer at home can take heavy work off your server: song analysis (bpm, key, waveform, how a song sounds), measuring loudness, finding intros, recaps and credits, making preview thumbnails, and fingerprinting songs for Hear (several at once). Run [**Processync**](https://github.com/Nezreka/processync) on it and point it at SoulSync: it shows a short code, you approve it in **Settings > Devices > Workers**, compare the fingerprint, and switch it on.

- A worker borrows one song, film or episode at a time and hands back what it worked out. It keeps nothing of your library, and its key opens nothing else on the server.
- Each kind of work has its own switch there. What you turned off for the server itself, or for a library, workers leave alone too.
- Workers keep going while somebody watches or listens, and outside the hours you gave the server's own background work: that's what they're for. Only the bytes of a whole film go out slower then.
- The server goes on working too, and the two never take the same file. When a worker goes away in the middle of one, it's back in the pile after a few minutes. A file one worker can't do is left to the others and the server.

## Remote access certificates

Home pairing works right away, and so does the app away from home. Until your server has its public certificate it serves a local one it made itself. The app is fine with that: it never trusts a certificate because a CA signed it, it pins exactly the one your server's signed answer names, and keeps trusting that key when the public certificate shows up.

A browser away from home needs two things: **Require sign-in** turned on in Settings > Security (without it SoulSync turns browsers away on that port), and the public certificate from Let's Encrypt (until then the browser shows a certificate warning). Settings > Devices says which one is missing. Casting to a Chromecast uses your home address until the public certificate is there.

Every SoulSync server gets its name under the shared ssync.net, so they share one Let's Encrypt allowance for new certificates. That allowance is several thousand a week now, so a new server gets its certificate in a few minutes. If a limit is ever hit, SoulSync waits it out by itself and Settings > Devices says how long. Renewals don't count against it, so once a server has its certificate it keeps it.

Later each server will count on its own, once ssync.net is on the Public Suffix List: [publicsuffix/list#3703](https://github.com/publicsuffix/list/pull/3703).

## Browsers and music apps

The web player and the manager are ordinary web pages, so outside your home they need an address you give them:

- Your own domain with a reverse proxy (Caddy, nginx, Traefik) and a certificate, a forwarded port behind https, a **Cloudflare Tunnel**, or **Tailscale** (see [above](#remote-access-blocked); Tailscale addresses are listed by themselves).
- Put it in **Settings > Devices > Reach from outside** as the **Remote address**, and any others (a Tailscale name, say) as **Extra addresses**. A plain `http://` remote address gets a loud warning.

<a id="music-apps-subsonic"></a>

**Music apps** (Subsonic / OpenSubsonic API at `/rest`): **Settings > Devices > Music apps** gives one profile its own app password and API key (shown once, with a QR). Browsing, search, album lists, streaming with on-the-fly MP3, Opus or AAC conversion (and FLAC from ALAC, WAV or AIFF files), top songs ranked by your own plays, offline downloads, lyrics, cover art, stars (they are Liked Songs), ratings, playlists (yours editable, mirrored ones and Daily Mixes read-only, Daily Mixes can be switched off), the play queue, and plays recorded like the web player's. Each app sees only its own profile, hidden explicit music stays hidden, and files SoulSync can't read can be played through your media server if you turn that on.

## What a paired device can do

- It acts as the profile it picked, **only to play**: browse, stream, lyrics, artwork, plays, favorites, playlists, the queue, and games (play, watch, save states, co-op). Never settings, downloads admin, people or API keys, even on an admin's profile.
- **Use music apps** is a permission, off on the Kids template, and turning it off stops a device that already picked that profile.
- **Unpair** any device at once. Signing out everywhere, a new password or turning a profile off unpairs its devices too.
- Codes and device tokens are never stored as themselves, only their hashes.

---

[All guides](README.md) · [Back to the front page](../../README.md)
