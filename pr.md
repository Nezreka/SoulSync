# soulsync 3.8.0: `dev` → `main`

this one was going to be 3.7.6, and many answers on issues still say so.

**47 skins for now playing, a jukebox and guests in your listening party, playlists you can share by link, films that start in your language, anime as a library of its own, songs that go over into each other on the beat, and a history of every change to your library's metadata, with a way back.** songs you don't own play from your own qobuz, tidal or deezer login. a source can't turn a song into its remix. every side, music too, can be turned off. and it's faster and lighter everywhere, with the numbers below. #3004 to #3191.

## before you update

- **anime.** if you've set an anime folder, anime is a library of its own now, with its own tab, counts, approval and quality. it starts with the settings it used before, and a member's tv access is copied once, so nothing changes until you do.
- **your listening history is cleaned once.** plays that came back from listenbrainz or last.fm as a second play are put into the first one at the first start. both listening tables are backed up before that.
- **if you ever gave somebody a settings export "without credentials", make new keys.** up to 3.7.5 it could still hold the video side's plex token and metadata keys, and a few on the music side (ticketmaster, the chat's). a file from this version has none.
- **if you only let files in that acoustid confirmed**, one it couldn't be asked about, because it was down or too busy, waits in quarantine now instead of coming in unchecked. the next try of the song asks again.
- **what belongs together:** android app 1.0.33, roku 0.3.31, metasync 0.5.0 and processync 0.3.2.

## skins for now playing

- **47 looks in the web player**, the same ones the phone and the tv have: a turntable, a cassette, a tape machine, level meters, a radio dial, a snow globe, or just the cover. they turn and move with the song, in the colours of its cover.
- **fifteen of them are a whole player.** a desktop from 1995 with menus and a monitor that plays a maze, pipes or lamps to the music. a pocket player with a click wheel that goes through your whole library. a stack of hi-fi where nothing is painted on: the sliders are the equalizer, the knobs its effects.
- **make one and share it** with everyone on your server.
- 32 of them are on the roku too.

## listening together and sharing

- **jukebox.** one phone, tv or computer plays, everybody else picks the songs from their own. people take turns, and the host plays, pauses and skips.
- **let someone in by link, without an account.** the host makes a link or shows its code. a guest gives a name, hears the songs, chats and asks for some, nothing else. turn the link off and they're out. the link can ask for a four digit pin, and guests who may add songs can look through your artists and albums (#3121).
- **a party reacts at once (#3121).** a chat line, a new song or somebody joining shows up right away on the web, not on the next look a few seconds later.
- **share a playlist for as long as you like (#3066).** list only, or play from here. it shows the playlist as it is now, and new link ends the old one.
- **let people keep what you share (#3121).** tick it when you make the link, and its page has a download for each song and one for all of it. somebody with a soulsync of their own pastes the link and gets the files into their import folder, without the songs they have. it's off by default, and a right of its own for members.
- **follow a playlist from someone else's soulsync.** paste its link under playlists > shared. a list becomes a playlist here that refreshes every day and can get what you don't have. one that plays from the other server keeps nothing on yours.
- **a catalog of shared playlists (#3107, #3110).** tick publish when you share one, and other soulsync servers find it by playlist, person, artist, song, genre or your own tags. it shows every song before you take it. **mirror it** and it stays up to date here, **copy it**, or the songs you tick, and it's yours to change. it needs metasync, joined to the network.
- **the picture you gave a playlist goes along** with its link: on the link's page, in the preview a chat shows, in the catalog and for everybody who follows it.
- **a social page beside chat**, on the music, video and games side: friends, the catalog, what you follow, the links you gave out and your profile. all of that was only in the player before. a playlist's own window has "share a link" too.
- **songs you don't own count for metasync's charts too (#3113).** soulsync keeps which recording listenbrainz and last.fm say a play was, and looks up the missing ones on musicbrainz. only while you're connected to metasync, and only ids and counts leave your server.
- **invite more people** while a party is on.
- **hear (#3126).** hold your phone up to a song and your server says what it is, from your own library first, without asking another company. like it or put it on your wishlist right there: soulsync looks up the exact recording and album first, and adds nothing when it isn't sure. it needs the android app and metasync.

## playing music

- **one song goes over into the next on the beat.** in dj mode the server lays the second song's beats and bars on the first one's, the bass changes hands halfway, and the pitch stays. songs that don't fit fade.
- **gapless is gapless.** the first third of a second of the next song was heard twice.
- **the equalizer.** find your headphones by name out of thousands autoeq has measured, load a parametric curve, or drag up to 32 bands of your own (#3059). beside it are effects: deep bass, punch, air, width, room and balance.
- **songs you don't have play from your own login (#2994).** qobuz, tidal, then deezer, whole and up to cd quality, before the web is asked. on album and artist pages too, not only on playlists. a login that's downloading is left alone, and you can add a second one that only plays.
- **the queue** can be dragged, cleared and undone, in the bar and in full screen. songs you add play before the ones the player found.
- **the city with fireworks** is the fourth of july's screensaver now, not new year's.
- **your playlists sort by sound** and show songs that would fit, with why.
- **pick the sound quality** for this browser: the original, or 320, 256 or 128 kbps, with its own pick for mobile data.
- **the manager and the player share one sound.** starting a film in the player stops the manager's music, the music plays on when you go back to soulsync, and each side has the small player for the other.
- **on an iphone** music goes on with the screen locked, and the lock screen has previous and next, thanks @edy80 (#3071).
- **films that have to be converted play on an iphone, an ipad and in safari.** they stopped with "this couldn't be played", also for somebody who opened a link you shared. going forward and back is as quick as in a file.
- **your year in listening** is there for the apps, and every song of it plays.
- **browse by folder**, for the players and apps.
- **the sleep timer fades out**, and pause stops a song that's fading out.
- **now playing says what you hear** and what it was made from, like "aac 256k, from flac 24/96". it only ever said "flac".
- **one equalizer.** the small player's ten sliders are gone, its button opens the player's equalizer. what you had set there comes along (#3059).

## albums, artists and playlists in the player (#3114)

- **who made it.** an album's page names its players, writers, producers and engineers, and shows what its songs sample and who sampled them. click a name and you see everything they worked on, yours first.
- **reviews** of albums and artists from critiquebrainz, with a link to write one.
- **favorites.** a star on any album or artist, yours or not, and a favorites tab. it's the same star your music apps set.
- **coming soon.** an artist's page counts down to what's announced, and one click gets it on release day.
- **other editions** of an album are a pick on its page.
- **playlist folders**, and folders in folders, in the player and on the playlists page. drag a playlist in.
- **several songs at once.** tick songs in any list, then play them, queue them or put them on a playlist.
- **your playlists are in the player's sidebar.** drag a song, the ticked ones or a whole album onto one to add it, with an undo.
- **a queue you like is a playlist with a click**, and an artist's page shows which of your playlists they're on.
- **a setlist becomes a playlist.** paste a show from setlist.fm, or an artist's page for everything on their current tour.
- **a public spotify or apple music playlist link** pasted into the search works without a login.
- **a playlist for a drive.** paste driving directions from google maps. you get artists from the towns on the way, for as long as the drive takes.
- **new covers for your playlists.** five looks made from their own album covers, no key needed. click the cover in the player to change it.
- **a playlist can stay out of your library (#3121).** turn on keep out of the library in its settings, or keep a mix from discover that way. its downloads play from the playlist, in the player and in music apps, and stand in no artist, album or song list. like a song or press add to library and it comes in like any download. one that left the playlist is deleted a day later. plex, jellyfin and navidrome don't see them.
- **watch an endless song.** a ring shows every place it can jump to, and lights up as it goes round.
- **open in picard** from an album or a song, for admins.
- setlists need a free setlist.fm key. an admin adds it once in settings > connections > concerts.

## explore (#3120)

- **somewhere else to go.** the music page has an explore tab: cities, record labels, producers, movements, years, and the artists around one you play. what's close to you comes first, then a step away, then new ground.
- **every card plays.** it opens as a mix with your songs, and the best known ones by artists you don't have.
- **from listeners like you.** with listenbrainz connected, a playlist of what people with your taste played most last month and you haven't heard. it says who they are, sits with the other listenbrainz playlists and in the player's discover, and can be synced.
- **it's worked out at home.** a map of 73,000 artists, drawn from listenbrainz's public domain statistics, comes down once a month (5 mb). nothing about what you play is sent anywhere.
- **the same map** says who an artist is like for the mixes, so it no longer waits for last.fm or anybody else.
- **a page with no genres or label** shows what metasync knows, marked as such.
- **artists you don't know yet** hit more often. tried on 2,000 listenbrainz listeners the map had never seen, with their last weeks hidden: of the first ten, 24% more are ones they went on to play, twice as many as with a list of what's popular. the dial for how adventurous takes you further out.

## friends (#3133, #3121)

- **a friend's music in your own library.** for a linked server, tick show their music in our library (settings > devices > friend servers > sharing). what you don't have stands between yours with their name on it, in lists, search, shuffle, playlists and music apps. it plays from their server, nothing is copied, and your own copy comes first.
- **your friend still decides.** their server checks every song, and it never goes on to your other friends.
- **metasync starts with one command.** `docker compose --profile metasync up -d` with our compose file, and the dashboard's setup card offers to connect it once it runs.
- **friends on other servers.** make a profile, in the apps too, swap friend codes, and see what they're playing. your page has a banner, your top artists, songs and albums, how close your tastes are, and six looks with your own accent colour. view public profile shows what they get. it needs metasync 0.5.0. everybody in your house is there without it.
- **messages between friends**, sealed on your server and opened on theirs, so nobody in between can read them. sent, delivered, read, unread numbers in every menu, and a safety code to compare. your history stays on your server. needs metasync 0.5.0 on both sides.
- **report, block, and a few rules.** a person, messages you tick or a playlist in the catalog can be reported, and somebody you block can't see your page, ask or write. the first time you share something you're asked to agree to four short rules. on the web, in the apps and on the roku.
- **one odd id doesn't keep your profile off metasync.** some artists held several musicbrainz ids in one. they're taken off once and looked up again.
- **how close you are.** a match in percent, and the artists they play that you don't have.
- **a blend**: one playlist from both of you. their published playlists can be followed from their page.
- **on the phone, the tv and the roku too** (app 1.0.33, roku 0.3.31): who's listening right now, friends and their pages, a blend, the catalog with mirror and copy, and what you follow. the page is only there while your server is connected to metasync.
- **nothing leaves until you say so.** no profile until you make one, what you're playing is its own switch and off at first, and if your plays are counted with the rest of the house they aren't sent as yours. deleting the profile takes it off metasync too.
- **children's profiles don't have it**, and an admin can take it from anybody.

## films and shows start in your language

- **english, until you pick another one** (settings > you > languages). the player took the first track in the file, so a film with a dub in front of the english one started dubbed. commentary tracks are passed over.
- **subtitles come on by themselves** when it's spoken in a language that isn't yours. always and never are there too.
- **a track you pick is kept** for that film or show, on every device.
- **a film that plays as it is stays that way.** three minutes in, and after every skip, the rest was converted for no reason.
- **a film or show joined halfway has its sound on a roku.** a guide show with dolby sound played silent until you picked its track again.
- **the better picture wins.** a 1080p copy was passed over for the 720p one when only its sound had to be converted.

## anime (thanks @PapaBearDoes, #3015 to #3024)

- **a library of its own** beside tv, and an anime 4k one. its own quality profile, sources, indexers and category.
- **its own tab** in the library, on the watchlist and the wishlist, its own group in search, a top 10 in discover, and its own numbers on the dashboard.
- **its own permissions**: access, age limit, how many somebody may ask for, and whether an admin approves it.
- on the way he found that a wish with no profile of its own was judged by the wrong one, and a member with tv or movies off still saw request. both are fixed for everybody.
- **counted apart everywhere**: server activity, scans, what automations report and the public stats too. the health check watches the anime folder like the others.
- also from him: a title your profile can't have says why, not "isn't in your library any more". the library only shows tabs you can use (#3018). somebody without music starts on movies & tv, not on help (#3019). and the approval settings are in downloads > policies too (#3020).

## movies, shows and live tv

- **an episode you finished shows as watched** when you're back on its list, and one you left part way shows how far you got.
- **a season you picked stays just that season (#3082).** soulsync watched every show you had a part of, so the next seasons came by themselves. the dialog asks now, also when somebody requests a show.
- **grab a whole show (#3006)** as one pack, else season by season, and grab season takes the pack when you prefer packs (#3005).
- **packs.** a show you don't have yet gets its episode list from tmdb (#3010), "s2 - 05" is an episode and not seasons 2 to 5, thanks @alex00010 (#3096), and picking another order moves the files that are in already (#3036).
- **continue watching** has one card a show again. a title you left in its credits is finished.
- **plex and jellyfin know where you stopped.** stop a film or episode halfway in the player and your place goes to the server, on your own account, so its other apps go on from there.
- **plex and jellyfin side by side, thanks @PapaBearDoes.** connect the second one without switching to it. both hear about new and deleted files (#3177), and comparing what's watched no longer holds up everything that wants to save (#3174). a switch stops a library read first instead of filing shows twice and says what stays behind, and another jellyfin user takes no marks off plex (#3176).
- **move from kometa (#2966).** five steps, from your config.yml to what's left to take out of kometa. each says whether it only reads or can change plex. it pairs every collection with something soulsync can follow and moves the ones you pick, with poster, title and order. each can be undone.
- **imdb doesn't let programs read its lists any more.** soulsync says so now instead of calling them empty, and offers tmdb's films for marvel, star wars, star trek, x-men, alien and predator, and fast & furious (#2966).
- **what a sync did stays on the page**, and put back shows you the line that says it worked (#2966).
- **christmas music has a channel**, and so do hanukkah, new year's, valentine's, st. patrick's, the fourth of july and halloween when you have 12 songs for them. every holiday film channel has one for kids, pg and under.
- **a film that's also in your 4k library** doesn't stop its collection from syncing.
- episode counts leave the specials out (#3031), and converted films show picture subtitles from the first second.
- **tvdb fills in what tmdb doesn't have yet.** its worker stopped with an error at every season, so titles and descriptions of new episodes only came when you opened the show.
- **a show tmdb and tvdb cut at different places** comes in as one, not half one way and half the other. tvdb's own orders are in the list (#3036).
- **live tv is in server activity**, from the apps, the roku and the browser, and heavy background work steps aside for it.
- **a program's details open under its channel (#3190)** in the web guide. the channel's name tunes in.
- **an advert that's gone** no longer stops its channel, and old ones stay while the guide plans to show them.
- **subtitles nobody has** no longer hold up the search for newer ones (#3067, thanks @Randomname653).
- **a show that ended** keeps looking for the last episodes you wished for (#3082).
- **keep up to date** gives a collection with a fixed list something to follow, also without kometa. public mdblist lists work without a key (#2966).

## every change is written down, and can be taken back (thanks @nick2000713, #3056, #3090, #3166)

- **a history of your metadata.** what a title, year, length or id was before, who changed it and from which source. undo is in the history of a song, album or artist, and for a whole run. nothing goes in without a trace, whatever part of soulsync writes it. undoing a run twice no longer takes a value you typed in since.
- **a source can't turn a song into its remix.** the scheduled re-tag gave songs the title and length of the artist's own remix or live take. the recording on your disk decides now, a source may spell a title another way but never give it another name, and an album's year doesn't move to a later one.
- **metadata check** finds what went wrong that way before and puts it right.
- **the metadata gap filler asks for your recording (#3166).** it took the first hit on musicbrainz, and of 58 ids it wanted to fill in 23 were a live take, a remix or another song. it goes by isrc, singer and length now, only fills what is empty, and closes the wrong findings you already have.
- **one rule for "is this the same recording"**: three seconds, everywhere. there were a dozen, up to thirty seconds.
- **deezer lists some albums twice over (#3145, thanks @rafaelcga).** the second half ended up on discs that don't exist and stayed wanted. each song is there once now.
- **which page is this artist's** is decided by their releases, not by the name. deezer alone has a dozen artists with the same one.
- **it reaches back.** one of soulsync's own backups can be read into the history, over the api or mcp, so changes from before this version can be undone too.
- **an album stays the release you imported (#3026).** spotify's worker could move it to another one of the same name. "(tv ver.)" and a remix don't pass for the same song anymore either.
- **a re-tag finding about nothing but the cover** closes when no source has one, and stays closed (#2890).

## playing games

- **a game keeps its own speed (#3128).** whatever else the server was asked for used to push an emulated game a frame ahead: in a test with busy menus a 60 fps game ran at 180. now it's 60. a quick tap between two frames counts, and a dualsense on bluetooth sends its buttons the moment they're pressed.
- **weak networks (#3127).** a pc's stream steps down when the delay grows, not only once pictures get lost, and a game's picture comes back up as soon as a slow guest has left. what a network carries is remembered for each screen, home and away apart.
- **a longer way isn't a slow line (#3143).** when the network takes another route the picture keeps its quality, and a line that really is slower is noticed after four seconds. on a bad connection a lost tap still counts, and a frozen picture is asked for again.
- **playstation (#3127, #3128).** the console hears about lost packets again, and its pictures arrive evenly spaced.
- **somebody watching on a slow line** no longer holds the game up for the player (#3127), and has the picture up to two seconds sooner (#3143).
- **playing together on slow lines (#3164).** every guest gets the picture at their own pace, so a slow one can't make the others wait. somebody joining no longer holds the live picture up, and a picture that stops is only asked for again when the host says it's still sending.
- **f9** also says whether the stream runs direct or over a relay, how even the pictures come, and how many were dropped (#3127).
- **how long a press takes until you see it** is measured from your press to the first picture that has it, and f9 shows how many pictures reach your screen next to how many your browser drew. somebody joining halfway gets at most six pictures of the past before the live one (#3170).

## downloads, imports and tags

- **"song 2" isn't "song".** artist and length can't make up for another title anymore, and "ultra slowed" isn't "slowed". a title in another alphabet or with "pt. 2" for "part two" is still taken.
- **an album's files go to the right songs together (#3112).** every pair is weighed at once, so a file no longer takes a better one's place, and a bonus track or another edition leaves the rest alone. in 780 made-up messy folders wrong files went from 1,366 to 1,087. soulseek's album picks work the same way.
- **fake albums and holes (#3112).** a soulseek folder of flacs that hold only silence is passed over, an album with short silent tracks isn't one. and a youtube upload by the artist's own topic channel is preferred.
- **your own file for a song.** "use a file i have" takes one from the computer you're at, dropped in or chosen, and you can listen first. a song that has a file can swap it: both are shown side by side, and the old one goes to the recycle bin. it's in a song's interactive search too.
- **lidarr (#3097, thanks @savemosca).** it judged a manual import as one whole album, so a part of one was refused for good. it's settled song by song now, and a better copy, or your only one, is never given up.
- **usenet.** an album whose release is broken takes the next that fits, up to three, then the next source (#3192). sabnzbd's history is cleaned up after an import, a release on several indexers is sent once, and only soulsync's own jobs are touched, thanks @Randomname653 (#3087, #3089).
- **an album isn't fetched nine times for one better song (#3175).** an upgrade downloads it to see how good it is. that's remembered now, for its other songs and for reposts. thanks @PapaBearDoes.
- **only take whole albums**, a switch for soulseek: a folder missing a song of it is passed over.
- **a finished soulseek download says how it really ended (#3058)**, and a file slskd owns under another user is tagged as a copy instead of coming in without tags.
- **a power cut in the middle of an album upgrade (#3142)** can't mix the old album with the new one anymore. it also cleans up the copies a killed import leaves next to your music, and a song that was just being put in place no longer shows as missing.
- **a restart in the middle of a download (#3140)** doesn't lose the rest of it anymore. the songs that hadn't come yet go on your wishlist when SoulSync starts again, for whoever asked for them, and Activity says how many. what you cancelled stays cancelled.
- **compacting the database (#3140)** writes its temp copy next to the database now and says beforehand how much room it needs. a 12 gb one could fill another drive.
- **a container with a cpu limit (#3140)** steps aside for your streams in time. with 2 of 16 cores both full it still read 12%.
- **one dead network share (#3140)** can't stop the watch over your other music folders anymore.
- **an album name in another script is recognised (#3150, thanks @rogerr90).** with duplicates allowed, a watched single called "東京" or "÷" was wishlisted and downloaded again on every scan.
- **a hundred playlist files at once (#3156).** drop csv, tsv, txt and m3u files, or a zip, and tick what you want. or put them into the watched folder: each moves to `processed`, or to `failed` with the reason beside it. exportify, tunemymusic and soundiiz files work as they are, and their ids find the exact song.
- **clean up finished folders (#3159).** history on the import page goes over everything finished before too, says why the rest stays, and deletes what you tick, each song checked once more.
- **the import page, thanks @lozog.** waiting files can be taken out, one ticked row is enough to start (#3184), and a song no catalogue has goes in with its own tags (#3183).
- **a search that couldn't happen says so (#3185).** a source without a key, or a busy one, no longer reads "no results", and a new discogs token counts at once, thanks @Naveen-chava (#3186, #3191).
- **the wishlist's artist panel** shows whole song titles (#3189) and opens from the name too (#3188).
- **an m3u export** never holds a path navidrome made up (#3187).
- **the wrong file is never deleted.** delete in review took the copy that had replaced it, thanks @Aarpit688 (#3030, #3043).
- **a song you own goes on the playlist**, whatever found it. a song on a soundtrack could be in your library and still be left off at every sync. and you can pick the right song from its own row, a refresh keeps your pick.
- **"not downloaded" goes away when the song arrives (#3155).** a playlist kept saying it until the next sync.
- **lyric timing is saved beside its own song (#3154, thanks @alex00010).** for "01. Song.flac" it went to "01.lrc", so nothing found it, and a second song with a 01 wrote over it.
- **hearting an album you don't have** puts its songs on the wishlist right away, not an hour later.
- **quarantine, thanks @lozog.** playing or approving one file no longer reads all of them: with 500 held that took a small machine 10 seconds (#3182). "delete all in your library" opens right away and counts (#3104), the covers line up, and attempts hang under their song (#3105).
- **a slash in a podcast's or audiobook's title** no longer makes folders, thanks @DaniilPak (#3004), and audiobook folders can carry the language with `$lang` and `$language` (#3098).
- **a lossless copy that only has less silence at the end** isn't too short (#3028), a flac with a damaged last frame isn't downloaded over and over (#3029), and approving a song you have by now asks which copy stays (#3040).
- **guests, brackets and two artists in one name.** (feat. x) and [feat. x] are left out of a search, a guest isn't added twice, and a name with a bracket in it isn't cut in half, thanks @dchaudhari7177 (#3033, #3038, #3041, #3042).
- **ids that were right stay (#3032, thanks @lucifer-135)**, a radio edit isn't a wrong version (#3039), and the bpm is the real one: 140 came out as 143.6 (#3034, thanks @zuromu).
- **an album's id is never its artist's (#3172).** an album added from a musicbrainz search gave its id to the artist, and "make it perfect" wrote that over the right one. ids stored that way come off at the next start, and a file that names another artist keeps its own. thanks @Aroy-Art.
- **artist pictures** come from the source you put first (#3027), and one that couldn't be read is asked for again (#3062).
- **an album a scan found has its year (#3099)**, thanks @ds1s1s1 (#3100).
- **an album you cancel stays cancelled.** it started again while its torrent was coming down.
- **"a • b" is two artists (#3038, thanks @the-hang-man).** navidrome writes them that way, and it became one artist, in the files too. split artists offers the ones you have. "use file tags" is no edit by hand anymore, so keep best works there, and a download is never linked to a file known as another song.
- **"not this one" on a playlist counts everywhere.** the wishlist and download missing took the refused song again, so the right one never came. and a song you own under another name isn't fetched twice.
- **a file acoustid couldn't be asked about** shows in review as unverified when you don't insist on acoustid (#3090).
- **update discography by a member** no longer hides new releases. they were marked as known and never downloaded. and "also download existing releases" works for a member too (#3082).
- **a deluxe download** doesn't turn the next plain copy of that album into a "(deluxe edition)" (#3076, thanks @Randomname653).
- "double-edged" stays one word when a file's name is read (#3083, thanks @alex00010), an audiobook with a long russian or korean title gets its folder on linux, and a playlist request says how many songs arrived, not 0.
- **another song from a finished torrent comes down.** the torrent had stopped by then and nobody started it again.

## charts and discover

- **the artist map and the artist web are one page now.** your library as islands, by genre or by who sounds like whom. the artists you're missing, your watchlist, any genre, or outward from one artist. find somebody, see who connects two artists, hear a preview, watch them, start their radio, also on a phone. the explorer found nobody for names like daft punk before.
- **charts for the whole world, or one style of music (#3044).**
- **a decade's card says how many songs its mix opens with (#3061).** 115 on the card could open as nothing.
- **how long the discovery pool keeps a song** is a setting now, thanks @savemosca (#3068).
- **no music yet?** the dashboard says how to get some: search, paste a playlist, bring in files.
- **one christmas record doesn't make a christmas artist.** services tag weezer as holiday music, so 7,191 ordinary songs of a real library were missing from mixes and radio most of the year. only the song, its album or your own flag counts now.
- **artists you like all get looked up (#3074, #3075, thanks @Randomname653).** 200 names no source knows kept every newer one waiting.
- a podcast topic or a label's list that failed once isn't kept empty or short.

## stats

- **a play counts once.** plex scrobbles on its own and so do we, so everything came back twice.
- **7 days is seven whole days (#3065).** the oldest bar got shorter by the hour and looked like something had deleted your plays.
- **recently played has its covers**, and a song by several people is found in your top songs.
- **a song by several people counts for each of them (#3119).** listenbrainz sends "A, B, C" as one name, so one artist was four entries in your top list. "tyler, the creator" stays one name. a song heard through two sources is one song now, an album with a guest one album.
- **your old jellyfin plays.** jellyfin only remembers a song's last play. with its playback reporting plugin soulsync reads every one, also from before you had soulsync, for each linked user, and none of them twice.
- **plays find their song.** a collab from listenbrainz, last.fm or spotify is looked up by its first name too, and once a day plays that came in before you had the song are tried again.
- two albums of one name, like "greatest hits", keep their own covers.

## plugins (#3138)

- **small programs that add something.** rows on the player's pages, a page of their own, entries in menus, results in search, playlists out of links that stay up to date, songs for a radio, or a source to download songs and whole albums from. an admin puts one in from github or a zip in settings > plugins.
- **you say what it may do.** soulsync shows what it wants first, and it gets only that. every plugin runs in a process of its own without your keys, one that breaks three times in a row is switched off, and safe mode switches all of them off at once. everybody can switch one off just for themselves, or only in some places, and put its page in their sidebar.
- **it is still a program on your server** and can do what a program there can do, so only put in ones from people you trust. your profile needs a pin or a password before it can add somebody else's. children and guests start without them.
- **five come with soulsync**, one click each, no account and no key. **artist news**: what music magazines write about the artists you play. **film music**: the soundtrack on a movie's page, and the movie on its soundtrack. **lights and webhooks**: home assistant hears when a movie starts, pauses and ends, so the lights follow. **movie night** picks one you haven't seen for the mood you're in. **album birthdays**: records that turn 10, 25 or 50 this year.
- **they reach movies, shows and your players.** a plugin can put rows on movie and show pages, look through what you have and haven't watched, start something on your tv or in your browser, and hear what plays. that last one is its own switch, and a private session is never told.
- **their pages can be real pages**, with a picture and a play button on top, forms, facts, sets of songs and suggestions while you type. one can put headings into an album, like the works on a classical one, and add buttons for the songs you ticked.
- **writing one** is two small files, [the guide](https://github.com/Nezreka/SoulSync/blob/main/Support/PLUGINS.md) has the first to copy. an ai client can write and try them with a key that lasts a day. what it writes stays off until you switch it on.

## the desktop app (#3141)

- **soulsync as a program for windows, mac and linux.** it opens the server you have, at home and away, and knows it by its own key. or it runs a whole soulsync right there: no docker, no python, one click.
- **it plays on beside the clock.** a click on the icon opens a small player with the song, what comes next and a search that plays right away. windows has the buttons in the taskbar.
- **discord without a file to run.** the app shows your song on your profile by itself.
- **settings > this computer** in the player: change server, start with the computer, open it to your phones and tvs, updates.
- windows and macs ask on the first start, the app isn't signed.
- **or straight from the browser.** installed from there, the player gets an icon of its own that opens the player, not the manager. when the server doesn't answer you get a page that says so and goes on by itself once it's back (on https).
- **an update only brings what changed.**

## the android app, 1.0.25 to 1.0.33

for phones and tvs. an older server works too, the app leaves out what it doesn't know.

**on the lock screen and home screen**

- **what's this song, without unlocking.** one tap on a standing notification and hear listens over the lock screen and shows the song. like it or put it on your wishlist right there. playing or opening it asks for your pin or finger. it's off until you switch it on.
- **more ways in:** a quick settings tile (android 14 asks for the unlock first), a small widget, and "identify a song" when you hold the app's icon.
- **the microphone** runs from your tap, 12 seconds at most, and stops when the screen goes dark. another app can't start it.

**on a phone**

- **a new player with skins that move.** lift the tonearm to pause, swipe for the queue or the lyrics. three are a whole player, and turned sideways there's a classic one. change one, make your own, share it with your server.
- **sonos and dlna speakers**, with equalizer, effects and the phone's volume buttons. or straight to a usb dac, each song at its own rate (android 14).
- **android auto has your whole library**: artists, albums, playlists, radios, moods, downloads, audiobooks and podcasts.
- **playlists**: make one, sort it, drag songs, swipe one out, see what would fit.
- **music goes on when you leave the house.** it stopped a few songs after the wi-fi. the last queue is there after a restart, and your place in a book or podcast is saved with the app closed.
- back goes home first and doesn't close the app, and sharing a music link to soulsync works again.

**on a tv**

- **all skins**, with the remote.
- **a pc comes in at up to 4k with hdr and 5.1 or 7.1 sound, a ps5 in hdr at 1080p60**, as far as your tv can. a slow network lowers the picture instead of stopping it, and a controller can be a playstation one on a pc.
- **select works on a shield.** a tap goes to the game, holding it opens the menu.
- **the remote stays where you are.** back returns to the card you left, clicking left fast stops at the first card, and buttons, side panels and seasons no longer throw you somewhere else.
- **a finished episode shows as watched** when you're back on its list, and the end of a film is no "slow connection" anymore.
- pause works under the screensaver, and long lyrics can be read to the end.

**on both**

- **listen together and the jukebox**, a queue you can change and undo, your year in listening, browsing by folder, genre, mood and label.
- **sound:** about 8,850 measured headphones, up to 32 bands of your own, effects, one loudness for all songs, mixes on the beat, 320, 256 or 128 kbps, and volume from 0 to 150 %, films and music each their own.
- **songs you don't have** play on album and artist pages, each looked for when its turn comes.
- **films** start in your language. a converted one goes on where it was after a break, two quick skips are two skips, and languages and subtitles are those of the copy that plays.
- **continue watching** is right as soon as the app opens, and what you take off stays off (on a tv, hold ok on the card). home is there right after the logo.
- **requesting a show asks which seasons.** a half finished download is skipped, it could freeze the player for good.
- **a demo** with free films and music, without a server.

**new in 1.0.30:** social on phones and tvs, and a new hear page: a button that moves with the music around you, the song on a page in its cover's colours with the line being sung, "play from here", and a list of what you heard before.

**new in 1.0.31:** messages with friends, and your own page made in the app, on a tv too. the tv finds people and searches the catalog.

**new in 1.0.33:** report, block and the rules, side panels on a tv open at their top, and the last searches keep "bluey", not "bl" and "blu" too.

## the roku channel, 0.3.26 to 0.3.31

- **films and shows** start in your language, and a track you pick is kept. hevc films play as they are, every one was converted before.
- **your place is safe.** playing on after a pause could start a film over, and leaving while it loaded could save the beginning. a converted film goes on within seconds.
- **the 4k copy you pick is the one that plays**, with its own languages, subtitles and chapters.
- **volume from 0 to 150 %**, films and music each their own. press audio while something plays.
- **the equalizer is heard now**, songs can play at one loudness, and there's a smaller size for slow lines. your server makes the sound.
- **the queue**: the options key on a song has play next, move and remove, with clear, order by sound and undo. songs you don't have play on album and artist pages.
- **32 skins**, and the ones people share on your server.
- **new pages for books and podcasts**, with chapters. podcasts play on a server that asks for a sign in, and many shows no longer close the app.
- **faster.** home is there in 4 seconds, its cards were black for about 15. pictures on youtube, podcasts and audiobooks take 2 seconds, not 12 to 17 on a stick. after a power cut home fills by itself.
- **continue watching**: the options key takes a card off or marks it watched. a finished episode shows as watched when you're back, and one that hung on its last second ends.
- **remote:** clicking left fast stops at the first card, and holding left or right winds faster.
- requesting a show asks which seasons. titles and lyrics in russian, greek and vietnamese show, they were blank.
- crossfade, gapless and preload left the settings: a roku can't do them.
- **a demo** without a server.

**new in 0.3.29:** social with the catalog, guide channels that go on at night, error pages that say what the server said, and a roku you took off in the settings asks to be connected again.

**new in 0.3.30:** messages with friends, your own page, music by genre, mood, label and folder, and searches with accents ("beyoncé") find something.

**new in 0.3.31:** report, block and the rules, tidier film pages, and leaving the demo goes back to your server.

## metasync 0.5.0

the program beside soulsync that connects it with other people's servers: charts, shared playlists, friends and hear. optional, and joining the network is a step of its own.

- **hear.** it keeps a fingerprint of each of your songs and answers when your server asks what's playing. they stay on your computer, in a folder you pick. asking other people's servers is off until you switch it on, and answering them is a switch of its own. up to 50,000 songs it begins by itself, a bigger library waits for your yes.
- **the playlist catalog** takes what you publish, ten playlists a key at most, and searches what others did. one nobody refreshed for 90 days isn't shown.
- **profiles and friends** by handle or private code, with requests and blocks. what you play now is off at first and gone after five minutes. your handle belongs to a key on your soulsync, so a new metasync key doesn't lose it.
- **top tracks from the network.** a song you played on two days of a week can count, as one yes. it's off by default, and a song needs 15 servers to show up.
- **easier to start**: no folder to set first, and a start.bat to double click on windows.
- the website where you make your key has a new look, and its menu is there on a phone too.

**new in 0.5.0:**

- **messages between friends**, sealed, and reports the people who run it read.
- **hear with a big library.** 0.4.0 could need seconds with a few hundred songs. now it's 0.15 with 40,000, 2.4 for the first after a start, and one more song goes in in 0.03 (made up songs, on a hard drive).
- **less than a quarter of the room**, about 140 kb a song and not 630. what you have is converted by itself, and checked before the old one goes.
- a hear page that shows live what comes in and what's asked, and your profile's look and colour for friends on other servers.
- hear says where in the song it was, so it can go on playing from there and show the line being sung.
- without docker, run `pip install -r requirements.txt` once after that update.

## processync 0.3.2

new: a program for a computer that stands around. it does soulsync's heavy work there: song analysis, loudness, intros and credits, preview thumbnails, and hear's fingerprints, several songs at once. for windows, mac, linux and docker.

- **it's a good guest.** it starts after ten minutes without anybody at the computer, stops within seconds when you're back, and leaves a battery alone. pause it for an hour, a day or until you say so.
- **it keeps nothing.** a song is deleted after its turn, a film is only read. you approve it with a code, and it starts switched off.
- **a fair turn for everything (0.3.0)**, so a big music library doesn't keep your films waiting.
- **the computer stays awake while there's work (0.3.2)**, on windows, macos, kde and gnome. the screen still goes off.
- **linux with wayland (0.3.1, 0.3.2).** it worked a minute or two and then waited ten, over and over. a short busy moment costs two minutes now, not ten, and its own work isn't counted. after a restart of your server it's back in seconds.
- **a film that breaks off halfway (0.2.1)** isn't taken for done, so no black thumbnails. and films its ffmpeg can't read go to a computer that can.

## ai and apps

- **an ai client can look after your library over mcp (#3086, thanks @nick2000713).** find out what went wrong, run a check on one album, take a change back, search for a file and pick the hit, or change a setting. it needs an admin key, says what it would do first, never sees a password or key, and can't delete a file unless you switch that on.
- **an app can ask what your server can do (#3142)**, by name, instead of guessing it from the version.
- **your own key for your own lists (#3064).** a member's api key shows and changes their own wishlist and watchlist, so an app doesn't need an admin's.
- **another computer can do the heavy work (#3093, #3108).** song analysis, loudness, intros and credits, preview thumbnails, and the fingerprints for hear, several songs at once. run [processync](https://github.com/Nezreka/processync) on it and pair it in settings > devices > workers. it works while nobody uses that computer and goes on while somebody streams, and every kind of work has its own switch.
- **music apps and songs you don't own (thanks @PfannkuchenWolf).** starting a song in feishin no longer counts as hearing it, so nothing lands on the wishlist by itself (#3115). a song goes on after a pause instead of stopping (#3116), one you own with a guest isn't listed twice (#3117), and every artist stays on it (#3118). a search goes on past 50 songs (#3124), an album you don't own shows its year (#3122), artist radio works for somebody you don't own (#3125), and a song nobody played yet says m4a instead of mp3 (#3123). the songs of a big artist's albums are there on the next visit instead of being asked for again (#3129), and an artist without a picture isn't searched for on every look (#3130). albums and songs you don't own have their genres, and a song links its guests (#3162). a slow request says in the log which one it was (#3161).
- **music apps, searched songs (thanks @PfannkuchenWolf, @rdxrahul12 and @manojLuffy).** a song you own is recognised when the source writes the guest into the title (#3132) or joins the artists with "&" (#3137), so it isn't listed twice. and a search no longer waits for each song's album in turn (#3136).

## settings and signing in

- **turn a side off for everyone (#3051)**: movies & tv, games, audiobooks, podcasts, and music too. one switch each at the top of customize. a side that's off runs nothing and shows nowhere, and it's all as it was when you turn it on again. one side always stays on.
- **save can't clear a connection anymore (#3173).** pressed before the page had loaded, save and test wrote blanks over the plex and jellyfin address and key of the video side, and save over nine more keys. thanks @PapaBearDoes and @iAmR4j35h (#3179). and a jellyfin without music says so instead of "check the key" (#3178).
- **navidrome only scans the folders that changed (#3147, thanks @rogerr90)**, as plex and jellyfin did already. on 1.2 million files every download asked for a scan of 45 minutes to 3 hours, now it's a couple of folders. new tags go in with the next scan too, the list survives a restart, and you can set a least time between scans. navidrome 0.58 or newer.
- **a navidrome scan that takes hours is waited for (#3146, thanks @rogerr90).** at 30 minutes soulsync took it for done and went to work on a server that was still scanning.
- **a spotify ban outlives a restart (#3144, thanks @rafaelcga).** soulsync asked again right after a restart, and that made the ban longer. and most day long bans weren't one: spotify allows few artist album lists a day, and running out of those pauses only those now.
- **spotify signs in again (#3060, #992).** after you made a new app at spotify, the old token was sent with the new keys and every sign in failed. a refused one says which key is wrong now.
- **your playlists stay on the page when spotify doesn't answer (#3157, #3158).** a request that was turned down looked like an account without playlists. it's asked again now, or you see the last list and what the service said. and one check that timed out no longer reads as signed out for 15 minutes.
- **a last.fm key without pro (#3054)** keeps scrobbling, and the rest is asked elsewhere.
- **live updates behind an https proxy work (#3025)** with the newest engineio.
- **the library upgrade (#2542).** a finished one stays finished, and one unreadable file doesn't fail it.
- **the managed preset really switches its jobs on (#3035)**, thanks @zuromu and @adityaanikam.
- **fix all safe counts what it takes (#3085).**
- **libraries with known holes are out.** pillow, which opens every cover, aiohttp, brotli, cryptography and three smaller ones are on versions without them. they're checked every week now, and so is every pull request. [SECURITY.md](https://github.com/Nezreka/SoulSync/blob/main/SECURITY.md) says how to report one.
- **old release images stay on github's registry.** the weekly cleanup of dev builds took the oldest images whatever they were, 2.33 went that way. docker hub was never touched.
- **the diagnostics file** hides where you live, your account names and open sign-in links. it gets posted in public.
- on a phone, eight pages line up again and rows fade on the side that has more (#3037, #3045, #3046). in the light themes switches, picked tabs, thin bars, the dock and the main buttons can be seen.
- **russian** for the library, artist, wishlist, blocklist, downloads, import, stats, issues, tools, automations, sample studio and chat pages and all of settings, thanks @fenihx (#3008, #3013, #3070, #3081, #3088, #3092, #3095, #3135, #3153, #3160, #3163, #3168, #3169, #3171). the job list on tools fits a phone now: names don't break or run under the switch.
- **the chat shows everybody's face again.** the rebuilt page only knew somebody's picture while one of their messages was on screen. yours comes from your settings now, others keep theirs once seen, also in the member list, on their card and in the @ list.
- **the health check** says when saved logins can't be unlocked anymore because their key file is lost. and keys belong in settings: our docker and unraid guides named config.json, which is only read on the very first start (#3060).
- **a failed automation** no longer shows or sends the address it failed on with your api key in it.
- **the bell (#2936)**: a finished job isn't "waiting", a finished automation leaves, and titles can be read on a phone.

## speed and memory

**(real)** means measured on a real library: 350,000 songs, 74,000 releases and 226,000 episodes, or 430,000 songs for the plex updates. the other numbers come from generated test data, so yours will differ. matching, song analysis, markers and stats were compared with the old way and give the same answers.

**pages**

- **every page is lighter.** each one brought all the words along, 410 kb packed in english and 530 in russian. a browser keeps them now, so from the second page on it's 64 kb.
- **a genre row on the music page** opens in 0.1 seconds, it was 2 to 5 (real). search and the letter bar ask the library once instead of twice.
- **continue watching** takes a fifth of its time (real). it looked through every episode twice for the few you had started.
- **stats.** they were counted again from the whole library every half hour, minutes of disk each time. now that happens when something was played (real). counting your file formats takes a second instead of half a minute (real). genres you own and the listening heatmaps take half the time, unplayed albums a third less (#3102, #3103).
- **the artists on your server** are counted in 21 ms instead of 242 (real, #3103).
- **the first page** is 1.3 mb instead of 4.8. settings, help and the big windows come when you open them, and what the movies & tv side runs on comes after the first page, or never while that side is off.
- **the player comes first.** thirty small answers come as one now, and thirty of the manager's files wait for the covers. on a slow line its home is full after 1.2 seconds instead of 2.3.
- **the second visit is there at once.** the player's home, discover and the library start with what they showed last and ask again behind it. on a slow line home stands after 0.5 seconds instead of 2.3, discover after 1.1 instead of 8.2. kept in your browser per profile, never for a guest, gone when you sign out.
- **no page waits for the download bubbles.** they were asked for one after the other before any page was shown.
- **the artist map** is there in under a second. it was a black page for 35 seconds, every time (real). it's worked out in the background now and kept.
- **no page waits for another server any more**, and 23 of a page's 29 first answers were asked for twice.
- **/player** starts before the rest of soulsync is there. on a slow line (30 mbit) you see your music after 1 second, it was 2.7. the dashboard, library, discover and settings are there in 2.1 to 2.5 seconds, they took 2.7 to 3.2.
- **popular picks** on discover finds what you own through an index. it read every song before.
- **an artist page** added up its albums by walking every song you have. on 312,000 songs its main lookup takes 1 to 15 ms, it was 25 to 50 (real).
- **your list of playlists** counts what's on the wishlist three times faster: 42 ms instead of 126 (real, on 312,000 songs).
- **requests** reads how far the searches are for the whole page at once, 45 ms instead of 125 for 300 requests (#3103).
- **the games pages** ask the database once a page, not once a game (#3109). on a catalog of 74,000 titles a page of 200 games takes 76 ms instead of 155, the dashboard 197 instead of 344, and matching 100 igdb results 4 instead of 296.
- **every page while the server is busy.** each row could wait its turn behind background work. next to two busy jobs 300 rows took 4 seconds on linux and up to 16 on windows, now it's about half a second.
- **hidden gems** no longer keep the first visitor after a restart waiting. on 1.2 million files that was 27 to 48 seconds, thanks @SeadogsBooty (#2816).
- **the release calendar** reads one list a day instead of asking musicbrainz artist by artist. for 5,800 artists that's 1 request, not 146 or more (#3120).
- **playlists on the web** only redraw the row that changed (#3102), and a cover that several devices ask for at once is made once.
- **a picture server that's down** no longer slows the rest. every picture waited up to 50 seconds for it. it's asked once now and left alone for 30 seconds, and pictures you had stay.
- **the bell** shows the last count at once and counts behind it. somebody waited 2 to 16 seconds for it every minute (real).
- **the discover shelf** on the music page and the tv's home took 2 to 5 seconds on a big library, half a minute right after a restart. it looks up only the cards it shows now.
- **the manager rests while the player is open.** its animations, clocks and questions went on under it, with up to twenty messages a second from the server. that stops now, and the numbers are right as soon as you're back.
- **no page waits for your media server.** each one asked how it's doing first.
- **every question to another server** is 0.4 seconds shorter (real): film and artist pages, pictures, all workers. each one read a list of 113 certificates from the disk first.
- **the player's home** finds your newest films and episodes through an index, 1 ms instead of 190 (real).
- **no tv or phone waits for "last seen".** once a minute that was saved before the answer, and with a busy database a piece of video, a lyric or a playlist came 1 to 2.5 seconds late (real).
- **the quarantine list** computed for 4 to 6 seconds, now 1.6 once and then nothing (real).
- **podcasts in the apps** ask for the newest episodes only. the page read 56 mb at once (real).

**the guide and music channels**

- **top tracks** are found about 88 times faster, the rows of the guide 18 times and playlist matches 1.3 times (on a copy of a library, #3091).
- **nobody waits for a refresh.** a channel you use is made new shortly before it runs out, and the saved answer is there until the new one is (#3091, #3094).
- **the guide asks for less.** a show with 1,000 episodes is 88 kb instead of 299 and there in a third of the time, and a refresh with nothing new is noticed in 1 ms instead of 26 (#3102).
- **mood channels** group their songs in 1 ms instead of 9 (#3094).
- **it stays small.** a day points at its titles instead of copying 265,000 of them for one profile (#2936), a channel keeps eight days and not every day you looked at, and what discover saves is held to 32 mb (#3094).

**playing**

- **a song that has to be converted** starts in seconds on a busy drive, one took 33 (real).
- **a film that can play as it is** is no longer converted after three minutes or a skip, so the server does next to nothing for it.
- **a converted show has its next three minutes ready.** a roku waited 4 to 13 seconds for them, up to 32 (real).
- **resume and skip** on a network drive: up to 6 seconds less. four minutes of the film were read to find the spot.
- **a film with picture subtitles** doesn't start its converter twice.
- **two devices on one song** look at the file once, and a full cache makes room 15 times faster (#3084).
- **a stream nobody watches** is closed right away, and slow shares can't pile up read ahead (#3094).
- **a slow or metered connection** can get a song in a smaller size, made once and kept.
- **sleeping drives start when you open a movie or show**, not when you press play. one that had gone to sleep made play wait 13 to 19 seconds. switch it off in the player's settings, under converting.
- **your graphics card keeps decoding.** one broken file and every film of that kind was decoded on the processor from then on. the card gets a small test first now, and old marks are checked once.

**library updates and scans**

- **an update with nothing new in plex** read 121 artists and 6,997 songs again and wrote 600 mb, every time. now it reads none and writes nothing (real), thanks @DCFrost (#3009, #3014).
- **plex plays.** every half hour every song was loaded to find the ones with a play, which took the server from 0.7 to 2.9 gb. plex picks them out now, a page at a time (real, #2936).
- **a rescan** opens a file once for its tags and loudness and asks the database less for each song, and the tag queue after an import holds 38 mb instead of 248 for 100,000 files (#3057, #3063).
- **watching folders** takes 40 % less time, and a repeat look waits while the server is busy, an hour at most (#3063).
- **artist pictures** use one connection for a whole round instead of a new one each time, with a fraction of the cpu (#3084).
- **a match that was refused** isn't asked for again every few seconds.
- **updates of a very large library (#3149, #3151, thanks @rogerr90).** counting the server's songs first took 80 to 280 seconds with a cold disk, and the check after a navidrome update up to 90. both only look at what they need now.

**search and matching**

- **rust where it counts.** 2,500 soulseek results are scored in 1.1 seconds instead of 2.1. inside that, cleaning up 5,000 names went from 105 ms to 2, comparing 5,000 titles from 257 to 13 and 5,000 artists from 276 to 12 (#3057, #3063). it's in the docker image and optional everywhere else.
- **holiday music** is found with one search a word, not 34 a song.
- **checking a long flac, mp3 or m4a for damage** listens to both halves at the same time, and a good file isn't listened to again while the server runs (#3112).

**song analysis**

- **what to analyse next** is found in 0.5 seconds instead of 4.8 (real, #3103).
- **it holds 135 mb between songs** instead of 300 to 440, and the first song after an update takes 4 seconds, not 49 (real, #2936).
- **a waveform** of a ten minute song takes 0.6 seconds instead of 1, and 50 mb instead of 453. a 15 minute song is analysed with 426 mb instead of 575 (#3057).
- **comparing a song with every key** is several hundred times faster, and tempo has a native part too (#3063).
- **songs that sound alike** need 13 % less memory to line up (#3103).

**skip markers, thumbnails and subtitles**

- **finding a shared intro** is 5 times faster, recaps 3.5, credits 7 and picking subtitles 4 (#3072).
- **a 45 minute episode** needs 168 mb instead of 364 while its recap is looked for (#3072), and 7 instead of 228 for its loudness (#2936).
- **thumbnails and chapter pictures.** seeing that nothing is left takes 0.3 seconds instead of 2.7 with 20,000 films (#3072), and the library isn't listed again every minute while somebody watches.
- **the video workers** find what's next in 0.14 seconds instead of 1.4 on 9,000 films (real).
- **a song for another computer** is found right away. it took 1 to 36 seconds each on 312,000 songs (real), because the search began at the newest one every time and went past all that were done.

**maintenance and backups**

- **thirteen checks** held every song's details until they were done, 6 gb for days on 312,000 songs. they read a few thousand at a time now (real, #2936).
- **the same checks again, a third of the memory (#3167, thanks @nick2000713).** 500 songs at a time and not 5,000. on 5,800 songs the album year check peaks at 72 mb instead of 278, missing lyrics 27 instead of 178, the quality check 83 instead of 232. the metadata check needs a third less cpu, and rust reads the tags of a flac without loading its cover.
- **backups run in the background**, with their progress, and make room for whoever is playing something (#3091). they're quicker when nobody is, and moving a file to another drive takes half the memory (#3094).
- **scans and discover's preparing** wait for somebody who's playing something (#3094, #3102).
- **older music backups can be compressed (#3148, thanks @rogerr90).** a switch in settings > system > backups, off by default. each one is read back before the plain copy goes. three backups of a 29 gb database went from 87 gb to about 37.
- **nobody waits minutes for the database (#3149, thanks @rogerr90).** seven places held it while they were still reading, one for 26 minutes on 1.2 million files, and everything that wanted to save failed.
- **the check after a navidrome update (#3151, thanks @rogerr90)** never got through a very large library, so songs that were gone stayed listed. it only asks about the few it isn't sure of now.
- **an acoustid scan takes turns (#3152, thanks @rogerr90).** a big library's first takes weeks, and hourly jobs get in between now. a dash in one title and brackets in the other isn't a wrong song anymore.
- **long jobs keep moving** when musicbrainz doesn't answer, and short ones don't wait for hours behind them, thanks @rogerr90 (#3011, #3012).

**things that were never let go**

- **listenbrainz is asked whose token it is once in ten minutes.** discover asked it 12 times to open. when it or musicbrainz checks for a browser instead of answering, soulsync leaves them alone for a while and you no longer look signed out.
- **your browser's store** kept every script and cover soulsync ever showed. old ones go now, and a file that can't change isn't asked for again.
- album groups, download locks, finished exports, beatport lookups, processed downloads and settled usenet jobs stayed in memory until a restart, thanks @Randomname653 (#3076 to #3080, #3087).
- beatport saves each track once instead of twice, and a shorter discovery pool makes backups smaller too, thanks @savemosca (#3068, #3069).

**to see it yourself**, the debug info has timings for playing, the guide and the database, a slow database names who waited, and `docs/server-performance.md` says how to measure (#3084, #3091, #3102).

## thanks

pull requests from **@PapaBearDoes**, **@nick2000713**, **@Randomname653**, **@fenihx**, **@savemosca**, **@rogerr90**, **@DCFrost**, **@dchaudhari7177**, **@edy80**, **@alex00010**, **@Aarpit688**, **@zuromu**, **@adityaanikam**, **@lucifer-135**, **@DaniilPak**, **@ds1s1s1**, **@imanhaikal**, **@rafaelcga**, **@rdxrahul12**, **@manojLuffy**, **@iAmR4j35h** and **@Naveen-chava**. reports from @PfannkuchenWolf, who filed more than anyone again, @the-hang-man, @acarlson33, @QT3496, @Xeno1215, @jeanpantaleon, @Aroy-Art, @MFMiki, @SeadogsBooty, @lozog and everyone on discord.
