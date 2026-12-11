# token stream urls for header-less players (roku)

## the problem

the roku video node loads a url and nothing else: it cannot send the
paired device's token as a header (`X-Device-Token`), and it has no
session cookie. every playback route in `api/player_stream.py` is
reached through one of those two, so a roku could pair, browse and ask
`GET /api/player/playable/<type>/<id>` how to play something — and then
could not fetch the bytes: the `url` playable answers is the plain
`/api/player/stream/...` address, which a header-less, session-less
request never reaches (the profile gate turns a request with no
profile away by path before any view runs).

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
* the header path is untouched: `/api/player/stream` keeps its
  declarations and checks, and requests without `?ct=` behave as
  before everywhere.
* known limit, on purpose: the transcode addresses in a playable
  answer (`transcode_url`, `fallback_url`, a converted `url`) are
  still header/session only. a roku direct-plays through
  `stream_url`; a token transcode route can follow this same shape
  later if a roku model needs one. and when a playable answer offers
  a transcode, `stream_url` still points at the item's original
  bytes — that is intentional, it exists for direct-play clients —
  so a client must not pair `stream_url` with the answer's
  transcode mime: the bytes behind it are the item as it is.

## the token in logs

a token rides in a query string, and query strings get logged. the
app's own slow-request log blanks the `ct` value, but the gunicorn
access log in front of the app does not: its format (`%(r)s`) is the
whole request line, query included. that exposure is inherited from
the cast design, not new here, and it is bounded by what the token
is — one profile, one item, one part, six hours — with the stream
resolved again under the token's profile before a byte moves.
