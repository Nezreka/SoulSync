# soulsync on umbrel

`soulsync/` is an umbrel app in the layout of
[getumbrel/umbrel-apps](https://github.com/getumbrel/umbrel-apps): the same
`docker-compose.yml` + `umbrel-app.yml` every app there has.

## what's different from the normal compose file

- the web ui is on port **8108** (8008 belongs to synapse on umbrel)
- the player app's port is **18443**, set with `SOULSYNC_CONNECT_TLS_PORT` so the
  port soulsync tells the app is the one that's open (8443 is taken)
- the spotify and tidal sign-in callbacks are **8518** and **8528**; use
  `http://<umbrel ip>:8518/callback` as the spotify redirect uri, in soulsync's
  settings and in the spotify developer dashboard
- music goes to **Storage > Downloads > music**, the folder navidrome on umbrel
  reads, mounted at `/app/Transfer`. downloads land in `Downloads/soulsync`
- the rest of Downloads is at `/media` for movie and show folders
- PUID/PGID 1000, umbrel's own user

## getting it into the umbrel app store

1. open a pull request on getumbrel/umbrel-apps adding the `soulsync/` folder
2. their template asks for a 256x256 svg icon and 3 to 5 gallery images
   (1440x900); those go in the pull request description, umbrel hosts them
3. on each release, bump `version` and the image tag + digest in the compose file

until it's in the store, a community app store can carry it: a github repo
with an `umbrel-app-store.yml` (`id`, `name`) and this folder renamed to
`<store id>-soulsync` (the app id too). people add the repo's url in the
umbrel app store, three dots at the top right > Community App Stores.
