# token stream urls for header-less players (roku)

## the problem

a roku plays from a bare url: the video node loads the address it is
given, and that is the whole interaction. its documented way of
sending headers with the fetch (the `HttpHeaders` content attribute)
is unreliable in practice — developer reports have it ignored as
often as honoured — and it has no session cookie. so the credential a
stream fetch carries has to ride in the url itself, and the port
deliberately makes that credential a scoped, expiring token rather
than the paired device's long-lived token: a url is the thing most
likely to be logged, cached and handed around, and a device token
should travel as little as possible.

without that, a roku could pair, browse and ask
`GET /api/player/playable/<type>/<id>` how to play something — and
then could not fetch the bytes: the `url` playable answers is the
plain `/api/player/stream/...` address, which a request with no
header credential and no profile never reaches (the profile gate
turns a request with no profile away by path before any view runs).

## the precedent

chromecast had the same shape of problem and solved it in this same
file: `POST /api/player/cast-token` mints a signed token
(`_sign_cast_token`): HMAC-SHA256 over the app secret, payload
`{p: profile_id, t: item_type, i: item_id, r: part, e: expiry}`,
base64url, six-hour life, scoped to exactly one profile, one item and
one part. dedicated `@public` routes (`cast-stream`, `cast-hls`) check
it with `_verify_cast_token`, set the request's profile from the token,
resolve the item again (so a profile that may not play it is still
refused), and serve. the profile gate exempts those two path prefixes
by name in `core/security/session_profile.py`
(`no_profile_request_is_blocked`): the token is the credential there.
the other gates took longer to learn the same lesson — see gate
coverage under "the change".

the cast routes are not reusable as they stand: they serve the
chromecast plan (h264/aac, 1080p at most, the picture converted when it
isn't that). a roku plays the file as it is, like the plain stream.

## the change

* `playable` gains one field when the answer is a stream:
  `stream_url` — the item's stream address on the new route below,
  with a freshly minted token in `?ct=`. a song whose plain `url` was
  given `convert=1` keeps `convert=1` on `stream_url` too. relative,
  like every other address in the playable answer (the roku resolves
  it against the server it is paired with, the way it already
  resolves `url`). nothing else in the answer changes; `url` stays
  the plain header/session address.
* new route `GET /api/player/token-stream/<item_type>/<item_id>`:
  `@public`, verifies `?ct=` exactly as the cast routes do
  (`_resolve_cast_source`: signature, expiry, item match, profile
  context from the token, resolve again), applies the admin stop the
  plain stream applies, then serves through the same `_send_source`
  the plain stream route uses — file with ranges, converted song,
  media-server relay. no cast plan, no picture conversion.
* `no_profile_request_is_blocked` exempts the new prefix beside the
  cast ones, with the same reasoning in the comment.
* gate coverage, completed after review: a stream fetch carries no
  session, so every gate that can meet one has to leave the signed
  routes open, not just the profile gate. `is_open_profile_path`
  (the open list the launch-PIN gate and the Require-login gate both
  consult) now names all three signed prefixes — cast-stream,
  cast-hls, token-stream — for GET/HEAD/OPTIONS. that also un-breaks
  casting under those two gates, where a cast fetch was refused
  before this change for the same reason. and the remote-access gate
  (the Connect port, and the Cloudflare tunnel that shares its list)
  names token-stream in `_CONNECT_OPEN_PREFIXES` beside the cast
  prefixes, so a roku away from home reaches it too. every one of
  these exemptions is for the routes that check the `?ct=` token
  themselves; nothing else about the gates changes.

## what is preserved

* the token is unguessable (HMAC over the app secret), scoped to one
  (profile, item type, item id, part), and dies in six hours — the
  cast token's exact properties, because it is the cast token. one
  accepted consequence: cast and token-stream tokens are
  interchangeable by design — same token, same scope — so one minted
  for either route verifies on the other, and neither route serves
  anything the other wouldn't resolve again under its profile.
* minting needs what playable already needs: a caller admitted by the
  session or a paired device token with playback scope, for an item
  `resolve` admits for that profile. a token never widens that: the
  stream is resolved again under the token's profile.
* minting names a profile or doesn't happen. both mint sites
  (playable's `stream_url` and `cast-token`) used to fall back to
  profile 1 when the request carried none, and profile 1 is the
  admin's. now a profile-less request gets no `stream_url` in its
  playable answer, and `cast-token` refuses it with `no_profile`.
* the header path is untouched: `/api/player/stream` keeps its
  declarations and checks, and requests without `?ct=` behave as
  before everywhere.
* converted video, added after review: when the playable answer
  converts (its `url` is the converter's, for a file the screen can't
  play), `stream_url` follows it to the signed converter,
  `GET /api/player/token-transcode/<item_type>/<item_id>` with the
  same `q`/`part`/`audio`/`burn`/`delay` and the token, and
  `/start` beside it for the keyframe seek. `fallback_url` and
  `transcode_url` get signed twins too (`stream_fallback_url`,
  `stream_transcode_url`), so a roku can switch audio track or seek
  (`&t=`) without a header. one rule makes all of them: every plain
  stream or converter address in the answer is rewritten onto its
  token route, its token minted for the address's own part.
* a token minted for a paired device names the device (`d`), and
  works only while that device does: not revoked or removed, still
  on the profile it was minted for. revoking a roku ends its links at
  once, not six hours later. a browser's token names no device and
  keeps the cast rules.

## the token in logs

a token rides in a query string, and query strings get logged. the
app's own slow-request log blanks the `ct` value, but the gunicorn
access log in front of the app does not: its format (`%(r)s`) is the
whole request line, query included. that exposure is inherited from
the cast design, not new here, and it is bounded by what the token
is — one profile, one item, one part, six hours — with the stream
resolved again under the token's profile before a byte moves.
