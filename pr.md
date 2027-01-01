# soulsync 3.8.1: `dev` → `main`

**this one is first of all for a bad bug:** in 3.8.0 a click on a person in settings > people did nothing, for everybody, so nobody could change what someone is allowed to do. a good pile of reports and pull requests came along with it.

coming from 3.7.5 or older? the big changes are in [3.8.0](https://github.com/Nezreka/SoulSync/releases/tag/3.8.0), and its "before you update" counts for you too.

## fixed

- **people open again (#3198).** a click on a person in settings > people shows what they may do, on a computer and on a phone. 3.8.0 loads the window for it only when it's needed, and the people page was the one place that didn't say so.
- **songs with names in any alphabet download in music apps (#3200, thanks @Claniel).** a subsonic app got no answer for a file with japanese, chinese, korean or cyrillic letters in its name, or only a curly apostrophe. streaming always worked. old files with broken characters in their name download now too, and so does a playlist export named like that.
- **a friend's server opens for every name (#3202, thanks @Claniel).** with a profile called Иван, 美咲 or Eliška it always said they aren't answering, and their songs in your own library didn't play. it works when the friend hasn't updated yet too.
- **the last uploader's folder follows the same rules as a search (#3208).** a retry could bring the slowed, sped up or instrumental version from it. it also went straight back to the uploader who had just said no. and a search for a very short title lost the word "instrumental".
- **a japanese album keeps its itunes match (#3209).** the us store has english titles for it, and that was enough to take the match, the cover and the genre off again. a title in another script is judged by its place and length now, and the log says when a match is taken off.
- **itunes gives albums their genre, and the preferred genre source counts for the workers too (#3211).** the first genres on an album used to stay, whatever you preferred. with no source picked nothing changes.
- **a show that's left under your other video server no longer decides what's anime (#3204, thanks @PapaBearDoes).** with plex and jellyfin both connected, a normal show could end up in the anime folder. the main tv library has its own anime switch now.
- **episodes named by their title import (#3206).** a file whose own title is the episode's name was refused as another show, and so was one that's only called `S05E01.mkv`.
- **channel logos show on an https page** in the guide, when the playlist only gives a plain http address.
- **the setup scrolls on a phone**, and its colour dots are round there.

## soundcloud playlists (#3207)

- **paste a playlist's link** under playlists > add playlist, or in the player under add by link. it's mirrored and refreshed like the others, private share links too.
- **remixes and edits no catalog knows** are fetched as that exact upload, when soundcloud is one of your download sources.
- likes can't be read, soundcloud keeps those for browsers. put them in a playlist and paste that one.
- a page you share of a playlist doesn't show the link it was made from anymore. a private soundcloud link would have been in there.

## downloads

- **sizes of anime's own (#3205, thanks @PapaBearDoes).** a quality profile can hold separate episode and season pack sizes for anime, so tv and anime can share one. it's a switch in the profile, off by default.
- **the same bad file isn't downloaded again from somebody else (#3210).** when a soulseek file was the wrong length or the wrong song, its copies from other users are skipped for that song. approving one lets them back in, and a file you pick by hand is always downloaded.

## pairing with a short code

- **settings > devices takes the short code** a tv or phone shows. you see what is asking and let it in or not.
- **a phone you already paired can do it too**, under link a device in the app's settings. it asks for your pin or password each time.
- **the switch that lets everyone pair their own devices** is right beside it.
- a tv opens with that code in the android app 1.0.36.

## languages

- **the setup asks for your language on its first page (#3199).**
- **until somebody picks a language, soulsync uses the one their browser asks for.** if that's not what you want, pick yours in settings > appearance.
- **more of it in russian, thanks @fenihx (#3199):** the setup, released, the label page, server activity, the activity drawer, customize and active sources.
- **and all the shell's windows, thanks @fenihx (#3203):** my account, the track details, signing in, the pages behind a share link, tag health and more.

## small things

- a paired phone can delete the social page it made.
- five updates of the tools soulsync is built with (#3195).

## thanks

pull requests from **@Claniel**, whose first two these are, **@fenihx** and **@PapaBearDoes**. reports from **@PfannkuchenWolf**, who found four of these in one day and wrote down why, **@PapaBearDoes**, **@Jadua1010** and qfish on discord.

tested: all tests on github, and the people page, the devices page and the setup looked at in a browser on a desktop and a phone size. pairing a roku from a phone tried for real. @Claniel tried the friend names with two real servers. one public soundcloud playlist read for real. not tried for real yet: the downloads in a music app, a private soundcloud link, and the fixes for #3206 and #3208 to #3211, those ran with made-up files and albums.
