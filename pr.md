# soulsync 3.7.6: `dev` → `main`

**47 skins for now playing, a jukebox and guests in your listening party, playlists you can share by link, films that start in your language, anime as a library of its own, songs that go over into each other on the beat, and a history of every change to your library's metadata, with a way back.** songs you don't own play from your own qobuz, tidal or deezer login. a source can't turn a song into its remix anymore. and every side, music too, can be turned off for the whole server. #3004 to #3103, with android app 1.0.27 and roku 0.3.27.

## before you update

- **anime.** if you've set an anime folder, anime is a library of its own now, with its own tab, counts, approval and quality. it starts with exactly the settings it used before, and a member's tv access is copied to it once, so nothing changes until you change it.
- **your listening history is cleaned once.** plays that came back from listenbrainz or last.fm as a second play are put into the first one at the first start. both listening tables are backed up before that.
- **if you ever gave somebody a settings export "without credentials", make new keys.** up to 3.7.5 it could still hold the video side's plex token and metadata keys, and a few on the music side (ticketmaster, the chat's). a file from this version has none.
- **if you only let files in that acoustid confirmed**, one it couldn't be asked about, because it was down or too busy, waits in quarantine now instead of coming in unchecked. the next try of the song asks again.

## skins for now playing

- **47 looks in the web player**, the same ones the phone and the tv have: a turntable, a cassette, a tape machine, level meters, a radio dial, a snow globe, or just the cover. they turn and move with the song, in the colours of its cover.
- **fifteen of them are a whole player.** a desktop from 1995 with menus and a monitor that plays a maze, pipes or lamps to the music. a pocket player with a click wheel that goes through your whole library. a stack of hi-fi where nothing is painted on: the sliders are the equalizer, the knobs its effects.
- **make one and share it** with everyone on your server.
- 32 of them are on the roku too.

## listening together and sharing

- **jukebox.** one phone, tv or computer plays, everybody else picks the songs from their own. people take turns, and the host plays, pauses and skips.
- **let someone in by link, without an account.** the host makes a link or shows its code. a guest gives a name, hears the party's songs, chats and asks for songs, nothing else. turn the link off and they're out.
- **share a playlist for as long as you like (#3066).** list only, or play from here. it shows the playlist as it is now, and new link ends the old one.
- **follow a playlist from someone else's soulsync.** paste its link under playlists > shared. a list becomes a playlist here that refreshes every day and can get what you don't have. one that plays from the other server keeps nothing on yours.
- **invite more people** while a party is on.

## playing music

- **one song goes over into the next on the beat.** in dj mode the server lays the second song's beats and bars on the first one's, the bass changes hands halfway, and the pitch stays. songs that don't fit fade.
- **gapless is gapless.** the first third of a second of the next song was heard twice.
- **the equalizer.** find your headphones by name out of thousands autoeq has measured, load a parametric curve, or drag up to 32 bands of your own (#3059). beside it are effects: deep bass, punch, air, width, room and balance.
- **songs you don't have play from your own login (#2994).** qobuz, tidal, then deezer, whole and up to cd quality, before the web is asked. on album and artist pages too, not only on playlists. a login that's downloading is left alone, and you can add a second one that only plays.
- **the queue** can be dragged, cleared and undone, in the bar and in full screen. songs you add play before the ones the player found.
- **your playlists sort by sound** and show songs that would fit, with why.
- **pick the sound quality** for this browser: the original, or 320, 256 or 128 kbps, with its own pick for mobile data.
- **the manager and the player share one sound.** starting a film in the player stops the manager's music, the music plays on when you go back to soulsync, and each side has the small player for the other.
- **on an iphone** music goes on with the screen locked, and the lock screen has previous and next, thanks @edy80 (#3071).
- **your year in listening** is there for the apps, and every song of it plays.
- **browse by folder**, for the players and apps.
- **the sleep timer fades out**, and pause stops a song that's fading out.

## films and shows start in your language

- **english, until you pick another one** (settings > you > languages). the player took the first track in the file, so a film with a dub in front of the english one started dubbed. commentary tracks are passed over.
- **subtitles come on by themselves** when it's spoken in a language that isn't yours. always and never are there too.
- **a track you pick is kept** for that film or show, on every device.
- **a film that plays as it is stays that way.** three minutes in, and after every skip, the rest was converted for no reason.
- **the better picture wins.** a 1080p copy was passed over for the 720p one when only its sound had to be converted.

## anime (thanks @PapaBearDoes, #3015 to #3024)

- **a library of its own** beside tv, and an anime 4k one. its own quality profile, sources, indexers and category.
- **its own tab** in the library, on the watchlist and the wishlist, its own group in search, a top 10 in discover, and its own numbers on the dashboard.
- **its own permissions**: access, age limit, how many somebody may ask for, and whether an admin approves it.
- on the way he found that a wish with no profile of its own was judged by the wrong one, and a member with tv or movies off still saw request. both are fixed for everybody.

## movies, shows and live tv

- **a season you picked stays just that season (#3082).** soulsync watched every show you had a part of, so the next seasons came by themselves. the dialog asks now, also when somebody requests a show.
- **grab a whole show (#3006)** as one pack, else season by season, and grab season takes the pack when you prefer packs (#3005).
- **packs.** a show you don't have yet gets its episode list from tmdb (#3010), "s2 - 05" is an episode and not seasons 2 to 5, thanks @alex00010 (#3096), and picking another order moves the files that are in already (#3036).
- **continue watching** has one card a show again. a title you left in its credits is finished, and doesn't sit there for good.
- **move from kometa (#2966).** a tab in the kometa review pairs every collection on your plex with something soulsync can follow, says what each one gains, and moves the ones you pick: same collection, same poster, title and order. each one can be undone.
- **christmas music has a channel**, and so do hanukkah, new year's, valentine's, st. patrick's, the fourth of july and halloween when you have 12 songs for them. every holiday film channel has one for kids, pg and under.
- **a film that's also in your 4k library** doesn't stop its collection from syncing.
- episode counts leave the specials out (#3031), and converted films show picture subtitles from the first second.

## every change is written down, and can be taken back (thanks @nick2000713, #3056, #3090)

- **a history of your metadata.** what a title, year, length or id was before, who changed it and from which source. undo is in the history of a song, album or artist, and for a whole run. nothing goes in without a trace anymore, whatever part of soulsync writes it.
- **a source can't turn a song into its remix.** the scheduled re-tag gave songs the title and length of the artist's own remix or live take. the recording on your disk decides now, a source may spell a title another way but never give it another name, and an album's year doesn't move to a later one.
- **metadata check** finds what went wrong that way before and puts it right.
- **one rule for "is this the same recording"**: three seconds, everywhere. there were a dozen, up to thirty seconds.
- **which page is this artist's** is decided by their releases, not by the name. deezer alone has a dozen artists with the same one.

## downloads, imports and tags

- **"song 2" isn't "song".** artist and length can't make up for another title anymore, and "ultra slowed" isn't "slowed". a title in another alphabet or with "pt. 2" for "part two" is still taken.
- **lidarr (#3097, thanks @savemosca).** it judged a manual import as one whole album, so a part of one was refused for good. it's settled song by song now, and a better copy, or your only one, is never given up.
- **usenet (thanks @Randomname653, #3087, #3089).** sabnzbd's history is cleaned up after an import, a release that several indexers list is sent once, and only jobs soulsync sent itself are touched.
- **a finished soulseek download says how it really ended (#3058)**, and a file slskd owns under another user is tagged as a copy instead of coming in without tags.
- **the wrong file is never deleted.** delete in review took the copy that had replaced it, thanks @Aarpit688 (#3030, #3043).
- **a song you own goes on the playlist**, whatever found it. a song on a soundtrack could be in your library and still be left off at every sync. and you can pick the right song from its own row, a refresh keeps your pick.
- **hearting an album you don't have** puts its songs on the wishlist as soon as its track list is in, not an hour later.
- **a slash in a podcast's or audiobook's title** no longer makes folders, thanks @DaniilPak (#3004), and audiobook folders can carry the language with `$lang` and `$language` (#3098).
- **a lossless copy that only has less silence at the end** isn't too short (#3028), a flac with a damaged last frame isn't downloaded over and over (#3029), and approving a song you have by now asks which copy stays (#3040).
- **guests, brackets and two artists in one name.** (feat. x) and [feat. x] are left out of a search, a guest isn't added twice, and a name with a bracket in it isn't cut in half, thanks @dchaudhari7177 (#3033, #3038, #3041, #3042).
- **ids that were right stay (#3032, thanks @lucifer-135)**, a radio edit isn't a wrong version (#3039), and the bpm is the real one: 140 came out as 143.6 (#3034, thanks @zuromu).
- **artist pictures** come from the source you put first (#3027), and one that couldn't be read is asked for again (#3062).
- **an album a scan found has its year (#3099)**, thanks @ds1s1s1 (#3100).

## charts and discover

- **charts for the whole world, or one style of music (#3044).**
- **a decade's card says how many songs its mix opens with (#3061).** 115 on the card could open as nothing.
- **how long the discovery pool keeps a song** is a setting now, thanks @savemosca (#3068).
- **no music yet?** the dashboard says how to get some: search, paste a playlist, bring in files.

## stats

- **a play counts once.** plex scrobbles on its own and so do we, so everything came back twice.
- **7 days is seven whole days (#3065).** the oldest bar got shorter by the hour and looked like something had deleted your plays.
- **recently played has its covers**, and a song by several people is found in your top songs.

## ai and apps

- **an ai client can look after your library over mcp (#3086, thanks @nick2000713).** find out what went wrong, run a check on one album, take a change back, search for a file and pick the hit, or change a setting. it needs an admin key, says what it would do before it does it, never sees a password or a key, and can't delete a file unless you switch that on.
- **your own key for your own lists (#3064).** a member's api key shows and changes their own wishlist and watchlist, so an app doesn't need an admin's.
- **another computer can do the song analysis (#3093).** settings > devices > workers is where it's paired. the program for that computer isn't out yet.

## settings and signing in

- **turn a side off for everyone (#3051)**: movies & tv, games, audiobooks, podcasts, and music too. one switch each at the top of customize. a side that's off runs nothing and shows nowhere, and it's all as it was when you turn it on again. one side always stays on.
- **spotify signs in again (#3060, #992).** after you made a new app at spotify, the old token was sent with the new keys and every sign in failed. a refused one says which key is wrong now.
- **a last.fm key without pro (#3054)** keeps scrobbling, and the rest is asked elsewhere.
- **live updates behind an https proxy work (#3025)** with the newest engineio.
- **the library upgrade (#2542).** a finished one stays finished, one unreadable file doesn't fail it, and it says what it's doing at the end.
- **the managed preset really switches its jobs on (#3035)**, thanks @zuromu and @adityaanikam.
- **fix all safe counts what it takes (#3085).**
- **the diagnostics file** hides where you live, your account names and open sign-in links. it gets posted in public.
- on a phone, eight pages line up again and rows fade on the side that has more (#3037, #3045, #3046). in the light themes an off switch, the dock and the main buttons can be read.
- **russian** for the library, artist, wishlist, blocklist, downloads, import, stats and sample studio pages, thanks @fenihx (#3008, #3013, #3070, #3081, #3088, #3092, #3095).

## memory and speed

- **checks read a chunk at a time (#2936).** thirteen of them held every song's details until they were done: 6 gb for days on 312,000 songs.
- **plex's played songs, not all of them.** every half hour every song was loaded to find the ones with a play, which took the server from 0.7 to 2.9 gb. the guide, chapter pictures and skip markers hold a fraction of what they did, and song analysis 135 mb between songs instead of 300 to 440.
- **things that were never let go.** album groups, download locks, export jobs and more stayed in memory until a restart, thanks @Randomname653 (#3074 to #3080).
- **rust where it counts.** matching, waveforms, tempo, key and skip markers run natively in docker, and everything still works without it (#3057, #3063, #3072).
- **backups run in the background (#3091)** and make room for whoever is playing something, and so do scans and the guide (#3094, #3102). counting a big library and finding what to analyse next take a fraction of the time (#3103).
- **quicker pages.** a genre row on the music page took 2 to 5 seconds on 74,000 releases and takes 0.1 now, continue watching a fifth of its time, and the count of your formats, every half hour, about a second instead of 30.
- **a library update** writes less, thanks @DCFrost (#3009, #3014), and **@rogerr90** keeps long jobs moving when musicbrainz doesn't answer (#3011, #3012).

## thanks

pull requests from **@PapaBearDoes**, **@nick2000713**, **@Randomname653**, **@fenihx**, **@savemosca**, **@rogerr90**, **@DCFrost**, **@dchaudhari7177**, **@edy80**, **@alex00010**, **@Aarpit688**, **@zuromu**, **@adityaanikam**, **@lucifer-135**, **@DaniilPak**, **@ds1s1s1** and **@imanhaikal**. reports from @PfannkuchenWolf, who filed more than anyone again, @the-hang-man, @acarlson33, @QT3496, @jeanpantaleon, @Aroy-Art, @MFMiki, @SeadogsBooty and everyone on discord.
