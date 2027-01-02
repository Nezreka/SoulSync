# soulsync 3.8.1: `dev` → `main`

**this one is first of all for a bad bug:** in 3.8.0 a click on a person in settings > people did nothing, for everybody, so nobody could change what someone is allowed to do. a good pile of reports and pull requests came along with it.

coming from 3.7.5 or older? the big changes are in [3.8.0](https://github.com/Nezreka/SoulSync/releases/tag/3.8.0), and its "before you update" counts for you too.

## fixed

- **people open again (#3198).** a click on a person in settings > people shows what they may do, on a computer and on a phone. 3.8.0 loads the window for it only when it's needed, and the people page was the one place that didn't say so.
- **songs with names in any alphabet download in music apps (#3200, thanks @Claniel).** a subsonic app got no answer for a file with japanese, chinese, korean or cyrillic letters in its name, or only a curly apostrophe. streaming always worked. old files with broken characters in their name download now too, and so does a playlist export named like that.
- **a friend's server opens for every name (#3202, thanks @Claniel).** with a profile called Иван, 美咲 or Eliška it always said they aren't answering, and their songs in your own library didn't play. it works when the friend hasn't updated yet too.
- **the last uploader's folder follows the same rules as a search (#3208).** a retry could bring the slowed, sped up or instrumental version from it. it also went straight back to the uploader who had just said no. and a search for a very short title lost the word "instrumental". the rest of the album still comes from that uploader, until a second song of it fails there too (#3228).
- **a japanese album keeps its itunes match (#3209).** the us store has english titles for it, and that was enough to take the match, the cover and the genre off again. a title in another script is judged by its place and length now, and the log says when a match is taken off.
- **itunes gives albums their genre, and the preferred genre source counts for the workers too (#3211).** the first genres on an album used to stay, whatever you preferred. with no source picked nothing changes.
- **jellyfin comes back by itself (#3221).** when it didn't answer once while soulsync was connecting, it stayed on offline until a restart, with jellyfin running fine.
- **musicbrainz being down isn't "not found" anymore (#3213).** every song asked during an outage was written off for a month. the worker waits until it's back and asks again now, and the ones it wrote off in the last month without an answer are asked once more after the update. the other sources follow the same rule.
- **the right artist of several with the same name (#3216).** musicbrainz was asked by the name alone, and a namesake's id and genres ended up in the file. the album or the song says who is meant now.
- **a show that's left under your other video server no longer decides what's anime (#3204, thanks @PapaBearDoes).** with plex and jellyfin both connected, a normal show could end up in the anime folder. the main tv library has its own anime switch now.
- **episodes named by their title import (#3206).** a file whose own title is the episode's name was refused as another show, and so was one that's only called `S05E01.mkv`.
- **grab whole show looks for a pack for every show (#3225).** it never did for anime and for shows with one season, those went episode by episode. a batch that names its episodes, like `001-148`, counts as the whole show now too.
- **packs in another order land on the right episodes (#3224).** when your library has a show's seasons the way tvdb cuts them, an order you picked under packs numbered by could be off: hunter x hunter was four episodes off after episode 58. every file goes by the day its episode aired now, and an order that moves no file says so.
- **a processync machine doesn't keep the server busy when there's nothing to do (#3223).** every time it asked for work, soulsync went over the whole library again. on a big library that was most of a cpu core all day.
- **background work doesn't get stuck on "the server is busy" (#3223).** after one busy moment the intros and credits job waited until the server was almost idle, which some servers never are. five calm minutes are enough now. services you have no login for (tidal, qobuz…) aren't in the background work list anymore.
- **channel logos show on an https page** in the guide, when the playlist only gives a plain http address.
- **the setup scrolls on a phone**, and its colour dots are round there.

- **films and the big player can be read in a light theme.** the buttons, the title, the time and the subtitles were dark on top of the film. on a phone the small film window doesn't cover the play button anymore.

## a dj in the player (#3194)

- **one button picks what plays next** from your own library, by how the songs sound. switch it while you listen.
- **bridge** puts a song between every two that leads from one to the next, **sound-alikes** follows each song with the one most like it, **two in a row** gives every artist a second song.
- **same mood, same artist and same years** stay where you are while your queue waits, and **surprise me** takes something else every time.
- its songs are marked in the queue. move one or bring one back and it's yours, ask for others when you don't like them, and off takes them out again.
- it's in the web player now. the phone app, the tv and the roku get it with their next update.
- automix's old "dj" is called beat mix now.

## a show in another season order (#3224)

- **keep a show the way its dvds or tvdb cut it.** futurama is 8 seasons on tmdb and 7 on its dvds. open the show in the library manager and pick under **season order**. it's every order tmdb and tvdb have for the show.
- **you see every new file name first.** then the files are renamed, the seasons in your library change, and plex or jellyfin is set to the same order. wishes, requests and watched marks go along.
- **it goes back too.** pick the usual order and everything gets its old name again. if a file is in the way nothing starts, and if something goes wrong in the middle it's all put back.
- **search still works**, because releases keep their usual numbers: each episode is looked for by the one it came out with, and a pack's files land where your order has them.
- plex can only show the orders it knows itself, and jellyfin only the ones of the source it asks first for episodes. the ones that don't work are greyed out and say why.

## soundcloud playlists (#3207)

- **paste a playlist's link** under playlists > add playlist, or in the player under add by link. it's mirrored and refreshed like the others, private share links too.
- **remixes and edits no catalog knows** are fetched as that exact upload, when soundcloud is one of your download sources.
- likes can't be read, soundcloud keeps those for browsers. put them in a playlist and paste that one.
- a page you share of a playlist doesn't show the link it was made from anymore. a private soundcloud link would have been in there.

## downloads

- **sizes of anime's own (#3205, thanks @PapaBearDoes).** a quality profile can hold separate episode and season pack sizes for anime, so tv and anime can share one. it's a switch in the profile, off by default.
- **the same bad file isn't downloaded again from somebody else (#3210).** when a soulseek file was the wrong length or the wrong song, its copies from other users are skipped for that song. approving one lets them back in, and a file you pick by hand is always downloaded.

- **a title soulseek never answers (#3212).** some titles get no results at all, whoever shares the song. a song by two or more artists is then searched once more by the artists alone.
- **wrong songs can replace themselves (#3219, #3222, #3227, thanks @rogerr90).** the acoustid scanner can download a song again when the file is clearly another song by the same artist, at most 25 a day. it's off by default, the wrong file goes to the deleted-files folder, and locked or hand-tagged files and ones you approved are never touched. when the new copy is heard as the same other song again, acoustid is the one that's wrong: your old file comes back and it stops looking. a scan that a restart cut off goes on where it was.

## tags

- **one genre for an album, the same in soulsync and in your files (#3217).** a new download decides it once, and the library and every song of the album get that one. a genre source you prefer answers alone when it knows the album, the artist's own genres only count when nobody knows the album's, and compilations keep one per song. if your preferred source finds the album later, the files follow.
- **for the music you already have there's a tool, one genre per album (#3217).** nothing changes by itself: it's off, and when you run it on the tools page it lists the albums whose library and files don't say the same, with a new genre for both. you apply the ones you want, and undo puts both back.
- **a blank isrc and blank source ids fill themselves (#3218)**, like a genre or a year does. your tag embedding switches decide which, one that's already in the file is never replaced, and an undo takes them out again.
- **a genre or year difference isn't filed when those two are switched off (#3215).** the findings that held nothing else close by themselves on the next run.
- **what's found after a file was right again is filed at once (#3214)** and doesn't wait a week anymore.
- **a re-tag finding stays until all of it is right (#3229).** one fixed genre closed it while the bpm or the original date was still wrong.

## pairing with a short code

- **settings > devices takes the short code** a tv or phone shows. you see what is asking and let it in or not.
- **a phone you already paired can do it too**, under link a device in the app's settings. it asks for your pin or password each time.
- **the switch that lets everyone pair their own devices** is right beside it.
- a tv opens with that code in the android app 1.0.36.

## languages

- **the setup asks for your language on its first page (#3199).**
- **until somebody picks a language, soulsync uses the one their browser asks for.** if that's not what you want, pick yours in settings > appearance.
- **more of it in russian, thanks @fenihx (#3199):** the setup, released, the label page, server activity, the activity drawer, customize and active sources.
- **a language pack you upload keeps its settings texts (#3231, thanks @fenihx).** downloaded and uploaded again it lost all of them. one you uploaded to 3.8.0 is read right now too.
- **and all the shell's windows, thanks @fenihx (#3203):** my account, the track details, signing in, the pages behind a share link, tag health and more.

## for timesync

- **a song as an mp3** for an app that plays nothing else, with `?format=mp3`, and **its beats** for a rhythm game: an even grid, the hits in three bands and how much energy each part has. both are made once and kept (#3226).
- **the beats know who plays them** now: drums, bass, vocals and lead each get their own notes, with how loud each one is (#3230). when sample studio has the song splitter, the songs you play are split properly later on, while nobody needs the computer, and have better notes the next time (#3232).
- **timesync never gets explicit songs**, whatever the profile allows.

## small things

- a paired phone can delete the social page it made.
- less waiting for the database after a start, and artists nobody has a photo of aren't searched again on every pass, thanks @rogerr90 (#3220).
- five updates of the tools soulsync is built with (#3195).

## thanks

pull requests from **@Claniel**, whose first two these are, **@fenihx**, **@PapaBearDoes** and **@rogerr90**. reports from **@PfannkuchenWolf**, who found thirteen of these and wrote down why, **@PapaBearDoes**, **@Jadua1010**, **@Darkcere**, and Thibs and qfish on discord.

tested: all tests on github, and the people page, the devices page, the setup, the dj and the film player looked at in a browser on a desktop and a phone size. pairing a roku from a phone tried for real. @Claniel tried the friend names with two real servers. one public soundcloud playlist read for real. not tried for real yet: the downloads in a music app, a private soundcloud link, and the fixes for #3206, #3208 to #3219, #3221, #3224, #3225, #3228 and #3229, those ran with made-up files, albums, shows and answers. that goes for the season order too: no real plex or jellyfin has been switched yet, so try it on one show first. the four parts of a beat map were only measured on made-up songs. the beats were measured on real songs, where a steady one stays within about 10 ms to its end. the dj's picks were read through on a real library, nobody has listened to a whole evening of it yet.
