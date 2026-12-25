# soulsync 3.7.5: `dev` → `main`

**share a film or an album with someone who has no account, link your server with a friend's, listen to music together, one radio everywhere, smart playlists, your pc and ps5 on any screen, music only with one switch, and a long list of repairs to playlists, albums and ids.** soulsync listens to how your library sounds now, and radio, mixes and suggestions all use it. playlists on jellyfin finally change the way you asked. a song from any source lands on the one album it belongs to. and it needs a lot less memory. #2838 to #3001, with android app 1.0.25 and roku 0.3.26.

## before you update

- **the first start looks through your library once.** earlier versions looked albums, songs and artists up by their name alone, so some carry another artist's id. those are checked in the background while you use soulsync, and the bell shows how far it is. my own library (312,000 songs) took about 15 minutes. your files aren't touched by it, and there's no setting to change.
- **if you sync to jellyfin**, let your playlists sync once after the update. the versions from 3.6.6 to 3.7.4 left some of them wrong on the server (see playlists below).

## sharing, friends and signing in

- **one-time share links.** open the menu on a film, show, season, episode, album or song, pick share a one-time link and send it. no account needed. it opens a page with only the player in it, whoever presses play first has it, and a chat app making a preview doesn't use it up. 24 hours to open it, then 24 hours to watch in that tab. nothing they play is recorded, your age limit and quality limit count, and there's no way from that page into the rest of soulsync. an admin decides who can make them.
- **friend servers.** link your soulsync with a friend's: one makes a code, the other types it, and the two servers talk straight to each other. nothing is shared until you tick it. they visit your movies, shows and music from the server switcher on the web, android and roku, inside the age, speed and stream limits you set. their place in a film and their plays stay on their own server, and nobody sees your playlists, likes, wishlist or history.
- **copies between friends**, off until each admin turns it on. copy to our server brings a title over about as fast as it plays (songs at four times that), with daily limits and an upload cap, and your server names and tags it like any download. the wishlist can look at a friend's library too.
- **listen together.** one queue and one clock: everyone hears the same moment, each on their own device. the host says who adds songs and who only suggests them.
- **sign in with a username and password in the player (#2846).** in login mode the player asks for your account and never shows a list of everyone's profiles.
- **watchlist sync (#2845).** each person links their own plex, jellyfin or emby. titles match by tmdb id, in, out or both ways, and the first sync shows what would change before it does anything.
- **link a device with the code on its screen.** a tv shows a short code, you type it into the player on your phone, done. the devices page is new as well: paired, from outside, apps and friends, with a search and unpair several at once.
- **discord status.** the song you're playing with its cover, from every player. off until you turn it on.
- **people here.** what someone else on the server plays, as playlists, only when they said so.

## playing music

- **one radio everywhere.** from a song, album, artist or playlist, in both players and the music apps: similar artists, sound, genre and what you play, in an order that flows. it starts within seconds, also from a song nobody has analysed yet, and it never ends.
- **sonic adventure** shows you the way from one song to another before it plays. pick how long, try another way, or keep it as a playlist.
- **the music keeps going** when your queue runs out (a switch, on by default). **endless song** repeats one song without a seam. **shuffle everything** draws from all that matches, not the first 500, each song once.
- **songs you don't have play too.** a playlist plays its missing songs from the web, in full when title, artist and length fit, else a 30 second clip, with get it beside them.
- **your other browsers.** music playing on another computer of yours shows in the player: pause it, skip, turn it down, or move it here at the same moment. and you can pick the speakers this browser uses.
- **milkdrop**, 470 presets, in the web player and the sidebar player. nothing of it is downloaded until you pick it.
- **play when it's ready.** a song on its way plays the moment it's in.
- **skipping in a flac on an iphone lands where you tapped.** safari guesses the spot from the file's size. it gets the same audio wrapped in an mp4 now, not encoded again.
- **a paired tv or phone counts.** songs played there never reached your history, stats and scrobbles. they do now, and last.fm and listenbrainz get "now playing" from every player.
- **you might also like** under an album has its covers again, and isn't the same dozen albums under every one of a genre.
- **who's in the band and who made the record**, on artist and album pages.
- **the screensaver.** soul city got its motion back on the desktop, android tv and roku: moving water, haze, lanterns, an aurora, lit windows with people behind them, and snow all the way through the railway at christmas (#2924, #2929, #2938). toybox '98 is new, a toy-high ride along the shelves of a bedroom, and sea and voyage are gone (#2945).

## finding music (#2947)

- **sounds of your library.** your own songs sorted into scenes by how they sound, a fresh shelf every week.
- **mixes for right now.** what you play on a tuesday morning, an era you've been in lately, the best of an artist, old favourites, and songs you own but never played. they stay on the shelf in the apps, too (#2964).
- **mixes you build** show their songs and why each is there before you save, and every renewal is new.
- **don't learn my taste from this**, on a song, artist, playlist or mix. more like this and less like this count everywhere now.
- **search finds what you have.** your own albums and songs show up in the results before any source answers. umlauts, accents, names like "!!!", and titles in japanese, hindi or thai are found, and cyrillic titles count as owned everywhere (#2874 to #2882, thanks @kytmanov).

## playlists and sync

- **a playlist changes on jellyfin the way you asked.** every jellyfin version takes a change differently, and soulsync knew one of them. since 3.6.6, a changed playlist lost the songs that were already on it on 10.8, never lost its old songs on 10.9, and didn't change at all on 10.10. 10.11 and 12 worked unless a playlist file had the same name. it's tried on real servers from 10.8 to 12 now, touches as little as possible and reads back what's on the playlist afterwards.
- **renamed files stay on their playlists.** jellyfin makes a song's id from its path, so after an organize or a new naming template soulsync kept adding an id that no longer existed, jellyfin answered "fine" and dropped it. the new id is looked up before every write and in every library update.
- **the server scans after files moved.** organize, an undo or a corrected path now asks your media server for one scan, once everything's in place. two old holes went with it: on windows, new albums could wait for the next full scan when the server spells the library folder in another case, and so could albums that came in while the server was asleep.
- **"no answer" isn't "no playlists".** a server that didn't answer was read as having none, so a second playlist with the same name was made. and deleting one that jellyfin keeps never takes a namesake with it.
- **the editor for server playlists** keeps the order, can take the last song out and says why a change failed. your covers arrive on jellyfin and navidrome now. playlists that come from an .m3u in your music folder are shown but never written or deleted.
- **one song under two names of its cut.** "sandstorm" on a playlist is your "sandstorm (radio edit)" when both are the same length, so it syncs instead of being downloaded again. live versions, remixes and extended mixes stay their own songs.
- **smart playlists.** rules over your library (genre, year, plays, rating, bpm, key, sounds like these songs) that keep a playlist filled, with the songs shown while you write them.
- **several songs at once:** tick, play, move, copy or remove, with one undo for all of it, half an hour long. pin playlists and drag them into your own order, per person.
- **suggestions by sound** that say why, and an order where each song leads into the next.
- **get another copy** of a bad file right from the playlist, delete a playlist with the songs it downloaded, play songs from the import preview, and import straight into my playlists instead of a mirror (#2921).
- **a playlist that's gone says so.** deleted, private or signed out at its service, in words on the card, instead of failing every run. a refresh that only got half of it keeps your songs, their covers stay (#2869, #2871, thanks @yolo-wuyou), and one spotify playlist is mirrored once, whether it came from your account or its link.
- **lidarr can follow a playlist** through a private link for its custom list.

## library, albums and ids

- **one album gets one answer (#2974).** album window, deezer playlist, spotify link, csv, wishlist retry, quarantine or the media server: whichever way a song came in, it used to work out the album and its artist by itself, so one release became several. now they all read the same stored answer: one folder, one album, one credit, also while the source is down. a deluxe you asked for stays a deluxe on every retry. thanks @cremonies for the write-up, its test list runs on every change now.
- **found by its artist too, not only by its title.** tidal, qobuz, deezer, itunes, spotify and amazon were asked for a title and the first hit was believed. on my library 1,905 albums had another artist's release on them and 103,000 songs another recording's code, and playlists, wishes and new downloads followed them. artist, title and length or year have to agree now, and what was wrong is put right once.
- **a musicbrainz artist has to answer to your artist's name.** 2,600 of mine didn't. the ids and links are healed, an act that was split into its words ("earth, wind & fire" as three artists) is one again, and a link you take off stays off.
- **a release belongs to its own artist.** albums split over everyone who sings on them go back together under the artist the source names, re-tag and organize offer to follow with the files, and album tag consistency no longer argues with re-tag about it (#2972, #2975, thanks @nick2000713). a soundtrack is one album, a various artists single goes where various artists go (#2962).
- **two songs of one name stay two.** "run boy run" and its version with a guest are kept apart when the album lists both, and a song you removed isn't brought back by a scan or a playlist (#2946, #2949, #2950).
- **one artist under two names.** move the music here gives an alias' albums, new downloads and tags to the main artist (#2948). artist merge review finds pairs like that and you pick the name to keep (#2868, #2923).
- **an album folder's name is never the artist (#2930).** files without tags turned folders into artists and wrote that into the tags. there's a repair that moves whole albums back.
- **other versions finds a release that's filed under the wrong artist (#2978)** and moves the album there. and on navidrome, new tags and a new place are never changed in one go anymore, so plays, stars and ratings stay.
- **better tags.** files say which release group they belong to and what kind of release it is, also when musicbrainz has no match (#2979, #2982). dates, isrcs, bpm, album loudness, guests and arrangements got twelve fixes from one careful reporter (#2951 to #2962, thanks @PfannkuchenWolf). re-tag findings that wrote style, mood or copyright close (#2935), dismissed ones stay away (#2853), fix all finishes what it can (#2890), and an applied finding leaves the year and genre it only showed (#2965, thanks @chaitanya-y20).
- **duplicates.** two releases with the same recordings are one, whatever their ids say. review merge all really merges. a file the import couldn't confirm stays in review until you've looked at it (#2886).
- **the whole release date in a folder's name (#3001).** `$date` in an album or single template gives 2019-05-17, as picard does, or 2019-05 or 2019 when that's all the source knows.
- **more kinds of files.** wavpack and dsd are found and imported, and an album downloads as one zip.

## downloads

- **every download is checked for damage**, in any format. one with sound missing goes to quarantine and the next candidate is tried, and a bad file isn't tried again for 90 days unless you ask.
- **a longer file acoustid can't confirm tries the next one (#2870)**, and a song acoustid has never heard of can skip review when its musicbrainz id and length agree (#2963, off by default). wrong song no longer leaves its length behind, so the right copy isn't turned down as too short (#2865).
- **force download really replaces the file.** the old one stayed and the new one was thrown away. "delete files too" on several songs deletes them now, too.
- **an upgrade has to be one (#2957).** no swap for a few kbps, no endless tries, no downgrade of a file somebody checked.
- **your own torrents are left alone.** one that was in your client before is never removed or limited, and a private torrent that stalls is not a hit and run.
- **the right song.** a music video isn't a song, a torrent without the song in it is refused, a word that starts with "-" is no longer an exclusion on soulseek (#2885), and japanese songs are searched by their title alone again (#2958, #2971).
- **jackett beside prowlarr (#2860)**, indexers ranked the way prowlarr ranks them (#2858), and yt-dlp can keep itself up to date (off by default).
- **less by accident.** full cleanup leaves quarantine alone until you've looked (#2848), and one song on the wishlist no longer brings the whole album (#2782).

## video and live tv

- **the converter reads facts instead of guessing (#2851, #2863, #2873).** burned-in subtitles, hdr to sdr, dolby vision profiles 5, 7 and 8, surround, bitrate limits and odd files each get the plan that fits, and a device over its limit gets a converted picture instead of an error.
- **hevc stays hevc.** a film passed on as it is turned into h.264 when that had to stop partway, and the picture stood still for seconds. a device that stops at 1080p isn't sent a 4k conversion anymore, and dolby vision with nothing else in it isn't offered as "play the original" where it can't be.
- **packs.** a season pack numbered by a dvd or another country's order is read onto tmdb's (#2861), "s01 - 03" and "07 - title" count as episodes (#2862), extras in a pack are found (#2857), and a library scan follows a file that was converted in place (#2864).
- **collection studio.** groups, a list view, filters, range select and the server's own order (#2912, #2913, #2942), progress while many are adopted (#2939), and a kometa review that starts from your config.yml and reads templates the way kometa does (#2839, #2910, #2943).
- **make channels.** hand-pick exactly what's on: shows, single seasons, films and youtube channels in any mix, how often each airs and when, with a preview of the next hours. a your channels button edits or deletes them, and a paused program plays on from where it was.
- **turn it down to 0 or up to 150% on a tv, a phone and a roku**, in the sound menu, video and music each on their own. at 100% dolby and dts still reach your receiver untouched, at any other volume only the sound is converted. a roku can only mute, so there your server makes the sound at the volume you pick.
- **the languages of the copy that plays.** with a 1080p and a 4k copy of one film, auto could play the one and show the languages, subtitles, chapters and skip markers of the other. fixed in the web player, the app and the roku.
- **roku plays hevc as it is.** it was asked for its codecs in words it doesn't know, so every hevc film was converted for nothing. playing on after a pause no longer starts a film over, a converted one goes on where you left off within seconds, and holding left or right winds faster.
- **skipping in a converted film lands where you meant.** the second of two quick skips counted from the old spot in the web player, and in the app it doubled the time: from 20 minutes to 40. fixed in the app 1.0.25.
- **holiday channels** come and go by themselves: every christmas movie and episode you own, plus halloween, thanksgiving, hanukkah, new year's, valentine's, st. patrick's, easter and the fourth of july.
- **notifications.** new release found says which release (#2932), telegram sends the cover as a photo and says what kind of release it is (#2941), and declining a seerr request takes its wish back off (#2922).
- **fixes.** an episode whose import fails isn't downloaded again every hour until the disk is full (#2838), continue watching really forgets a title you remove (#2841, #2844), saving video settings says so when it failed (#2847), shows with the same name aren't mixed up (#2856), and a show that was listed twice is one (#2855).

## games

- **your pc and playstation on any screen.** pair a pc with sunshine or apollo, or a ps5 or ps4, and play it from the games page, a tv or a phone, with rumble, real triggers, keyboard and mouse, wake on lan and up to four controllers on a pc. pair a console once per psn account and pick who plays as whom. (#2892 to #2894, #2909 to #2918)
- **the picture and sound your pc and ps5 really make (#2995).** a pc comes in at up to 4k with hdr and 5.1 or 7.1 sound, as large as the screen that asks, and a ps5 at 1080p60 with hdr. a stream starts quicker (the ps5's first picture after 1.9 s, was 3.2) and says what it waits for, the sound no longer stays behind after a quiet moment, and a picture too big for the network gets smaller by itself instead of standing still. a ps4 or ps5 goes into rest mode from the game menu, and a paired pc or ps5 is on the games page without a single rom. three settings under settings > quality > games.
- **a playstation controller can be one on a pc (#2999).** pick it in the game menu, and games that know it show its own buttons and use its touchpad, motion and light. xbox stays the default. motion, fingers and light need chrome or edge, or a dualsense on a cable in the android app. both of these come with a new bridge: update it under settings > library > emulation & bios, the old one keeps working without them.
- **every game keeps its own save.** each playstation, ps2 and dreamcast game has its own memory card and each sega cd game its own memory, per profile, so games don't fill up or overwrite each other's (#2977, #2986). the one-file backup holds the games database and everyone's in-game saves, and finds them again on a new server (#2983).
- **nobody loses their place.** when soulsync stops, updates or the pc shuts down, every running game saves first and the page offers start it again. a slow start is waited for, a crash says why, and a newer in-game save is never overwritten by an older one (#2984, #2985, #2988, #2989).
- **play together on one profile (#2981).** four kids on one profile are four players, a second controller is player 2, and end really ends the game.
- **several versions of an emulator side by side.** hold a game to the one it likes, with settings per emulator and per game.
- **the whole side was reviewed line by line (#2970).** super nintendo games start again and aren't black (#2976), playstation games get sticks and rumble, load works in the app, a restored save is what you play next, a connection that suddenly gets slower freezes the picture for 1 second instead of 9, and a wishlist of 300 loads in about a second instead of 5.
- **a dualsense rumbles in every game (#3000).** chrome on windows can't shake one by itself, so most games had none. press connect dualsense for rumble once, and every game after that does it alone.
- **select reaches the game on a shield (app #26).** the shield turns it into back, so no game ever got one. a tap is the game's now, holding it for half a second opens the menu.
- **the rest.** games that take a keyboard get one, each region its own bios, zipped discs play, streaming works through docker's bridge network (#2840, #2852), watching starts when there's a picture to watch and the sound no longer stutters (#2834 to #2837, #2842), a lost key or click is said again on a bad connection, and only libretro's own cores can be installed.

## settings, setup and the rest of the app

- **music only (#2973).** one switch in customize, or SOULSYNC_MUSIC_ONLY=1, turns off movies and tv, audiobooks, podcasts and games for the whole server: no workers, no pages, no settings, no automations. it's off by default and everything comes back when you turn it off again.
- **each job has one place (#2933, thanks @LightD31).** a shorter menu, fewer clicks for the everyday jobs, what needs you first, and undo on most of them.
- **setup keeps what you typed.** going back a step cleared passwords and api keys (#2859, #2872, thanks @yolo-wuyou). picking music only in the guide turns the rest off, and picking a side again turns it back on.
- **progress lives in the bell.** the library upgrade no longer sits in a bar over every page.
- **backups.** a restore can't be crossed by a thread that still has the database open, an audiobook restore no longer takes the server down, and old data files move into the data folder on windows too.
- **sign in.** members of your provider's admin group can become admins when they sign in, if you turn that on (#2903, thanks @crossingdawn007).
- **small things on many pages.** windows on a phone open in front of the menu, addresses open on their own side, a pin is asked once, lists that couldn't load say so instead of "nothing here", the artist list no longer fails with many filters on (#2854), biographies from genius and qobuz are text again, and a deezer silhouette is no artist photo (#2888).
- **russian** for the dashboard, search, discover, charts, news, shows, playlists, podcasts, audiobooks and the sidebar, thanks @fenihx (#2919, #2920, #2934, #2967, #2969, #2990, #2992).

## memory and big libraries

- **memory goes back to the system (#2936).** with 32 busy threads the server kept 575 mb it no longer used. now it's 51.
- **searches on ext.to share one browser.** each one started its own in flaresolverr and left it running, until the pc was out of memory.
- **a killed server leaves nothing behind (#2980).** frozen converters and song analyses of the last run are ended at the next start, song analysis waits for 500 mb of room, and when linux runs out of memory it takes the analysis first and not the server.
- **a busy server answers.** big reads next to busy threads went from 239 s to 0.8 s and the sign-in check from 25 s to 1 s (#2816, #2649). without docker, a page you left counted as still loading, and after about forty of them every request was turned away. saving a quality profile no longer locks the database for minutes (#2937).
- **pairing a phone** no longer fails now and then because the phone before it hung up, and one silent client can't block the port for everybody.
- **search stays quick while the library updates.** an update wrote every name back, changed or not, and search then had tens of thousands of them to read one by one: 41 s for one word on my library. only what really changed is read again now, and next to a busy server the same search went from 76 s to 1.5.
- **the video side and the pictures keep their database open (#2998).** saving a place in a film went from 25 ms to 0.2, eight people clicking around get nearly twice the pages, and the metadata cache page opens in 1.5 s instead of 45. in docker, recently added songs went from 1.5 s to 2 ms.
- **the duplicate review reads in chunks (#2987, thanks @DCFrost).** 13.2 gb down to 2.5 on just under 400,000 files.
- **@rogerr90** kept going on the 1.2 million file library: long repair jobs take turns and go on where they stopped, mismatch checks ask about 100 recordings at once, finished downloads come before background jobs, a wishlist run favours new songs over retries, streaming downloads renew their session and skip 30 second samples, and expensive answers survive a restart (#2895 to #2902, #2904 to #2908, #2926 to #2928, #2968).

## music apps (subsonic)

- **artists you don't own work.** radio, track numbers, playlist links, every artist of a collab as a link, and search pages past the first (#2866, #2867, #2883, #2889).
- **songs start in every app.** a song asked for in one piece was sent with its length twice, and tempus on android tried a few times and gave up (#2996, #2997, thanks @akshaytheflash).
- **a heart** files a song under the artist's real name and not the romanised one (#2868), a song with "(feat. x)" plays when the upload leaves the credit out (#2884), and a missing picture is a 404 so apps show their own (#2887).
- **your own play counts**, the album's artist on every song and a real scan status.

## thanks

pull requests from **@rogerr90**, **@kytmanov**, **@fenihx**, **@nick2000713**, **@LightD31**, **@DCFrost**, **@yolo-wuyou**, **@crossingdawn007**, **@chaitanya-y20** and **@akshaytheflash**, and a test fix from Tuhin Chakrabarty (#2931). reports from @PfannkuchenWolf, who filed more than anyone, @SeadogsBooty, @cremonies, @dotterian, @lozog, @Aroy-Art, @theudebart, @the-hang-man, @TaunGadd, @acarlson33, @mpaugam, @PapaBearDoes, @zimlokks, @gskinner, @Arcturuss and everyone on discord.
