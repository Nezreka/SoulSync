# soulsync 3.8.1: `dev` → `main`

**a small one, mostly for one bad bug:** in 3.8.0 a click on a person in settings > people did nothing, for everybody, so nobody could change what someone is allowed to do.

coming from 3.7.5 or older? the big changes are in [3.8.0](https://github.com/Nezreka/SoulSync/releases/tag/3.8.0), and its "before you update" counts for you too.

## fixed

- **people open again (#3198).** a click on a person in settings > people shows what they may do, on a computer and on a phone. 3.8.0 loads the window for it only when it's needed, and the people page was the one place that didn't say so.
- **songs with names in any alphabet download in music apps (#3200, thanks @Claniel).** a subsonic app got no answer for a file with japanese, chinese, korean or cyrillic letters in its name, or only a curly apostrophe. streaming always worked. old files with broken characters in their name download now too, and so does a playlist export named like that.
- **a friend's server opens for every name (#3202, thanks @Claniel).** with a profile called Иван, 美咲 or Eliška it always said they aren't answering, and their songs in your own library didn't play. it works when the friend hasn't updated yet too.
- **the setup scrolls on a phone**, and its colour dots are round there.

## pairing with a short code

- **settings > devices takes the short code** a tv or phone shows. you see what is asking and let it in or not.
- **a phone you already paired can do it too**, under link a device in the app's settings. it asks for your pin or password each time.
- **the switch that lets everyone pair their own devices** is right beside it.
- a tv opens with that code in the android app 1.0.36.

## languages

- **the setup asks for your language on its first page (#3199).**
- **until somebody picks a language, soulsync uses the one their browser asks for.** if that's not what you want, pick yours in settings > appearance.
- **more of it in russian, thanks @fenihx (#3199):** the setup, released, the label page, server activity, the activity drawer, customize and active sources.

## small things

- a paired phone can delete the social page it made.
- five updates of the tools soulsync is built with (#3195).

## thanks

pull requests from **@Claniel**, whose first two these are, and **@fenihx**, and the report from qfish on discord.

tested: all tests on github, and the people page, the devices page and the setup looked at in a browser on a desktop and a phone size. pairing a roku from a phone tried for real. @Claniel tried the friend names with two real servers. the downloads are not tried with a real music app yet.
