"""Tell YouTube's failures apart, because they are not the same failure.

The drain gives a video three attempts and then stops re-queueing it forever. That
budget is right for a download that *might* work next time and wrong for the two
cases either side of it, and Boulder's live database has one of each:

* A video that had not been released yet — *"Premieres in 3 days"* — burned all
  three attempts inside two hours on the day it was queued and is now permanently
  skipped. It premiered days ago. Nothing will ever fetch it. Counting "not out
  yet" as "broken" is the bug.
* Four members-only videos each took three attempts over several hours to learn
  something the very first attempt already knew. Paywalled is paywalled.

And the case in the middle, which is the one that actually matters right now:
five ``HTTP Error 403: Forbidden`` failures in two days, all different channels.
That is the signature of YouTube's bot-detection moving on while yt-dlp stays
still. It is genuinely retryable — but only after yt-dlp is updated, so the
message has to SAY that instead of leaving five identical mysteries.

Classification reads the stored error text, which means it applies to history
already on disk: the premiere above un-sticks itself the next time the drain runs,
with no migration.

Pure: no DB, no network, no yt-dlp import.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

# Never coming back on its own — one attempt is enough to know.
GONE = "gone"
# Not released yet. Not a failure at all; the video simply does not exist yet.
NOT_YET = "not_yet"
# YouTube refused us specifically. Retryable, but usually needs yt-dlp updating.
BLOCKED = "blocked"
# Needs a signed-in adult account. Retryable, but only once cookies exist.
AGE_GATED = "age_gated"
# YouTube wants to see a logged-in browser session. Same shape, different fix.
COOKIES = "cookies"
# We are being rate-limited. Says nothing about the video.
THROTTLED = "throttled"
# The download itself worked; merging/remuxing it did not (usually ffmpeg).
POSTPROCESS = "postprocess"
# Out of disk. Ours to fix, and nothing to do with this video.
DISK = "disk"
# Another program had the file open while yt-dlp renamed or replaced it
# (Windows WinError 32). On Boulder's server that was a SECOND download of the
# same video writing the same name, plus Plex/scanners reading the SMB share.
# Says nothing about the video and nothing about ffmpeg.
FILE_IN_USE = "file_in_use"
# The download finished but the file is not whole (its container doesn't add
# up, or it runs far longer/shorter than the video). Checked before filing.
BROKEN_FILE = "broken_file"
# Network hiccup, timeout — the ordinary case the three-strike budget is for.
TRANSIENT = "transient"

# yt-dlp colours its output; the raw string lands in the DB with the escapes intact.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")

_GONE_PATTERNS = (
    "available to this channel's members",
    "join this channel",
    "members-only",
    "members only",
    "private video",
    "video unavailable",
    # yt-dlp's other wording for it: "[youtube] <id>: This video is not available"
    "video is not available",
    "has been removed",
    "removed by the uploader",
    "account associated with this video has been terminated",
    "violating youtube's terms of service",
    "no longer available",
    "not available in your country",
    "blocked it on copyright grounds",
    "who has blocked it",
)

_NOT_YET_PATTERNS = (
    "premieres in",
    "premiere will begin",
    "this live event will begin in",
    "live event will begin",
    "begins in",
    "is upcoming",
    "upcoming video",
    "scheduled for",
)

# Ordered before BLOCKED because yt-dlp says "sign in to confirm your age" for
# age gates and "sign in to confirm you're not a bot" for cookie problems, and the
# generic 403 read would swallow both into one useless "update yt-dlp" message.
_AGE_GATED_PATTERNS = (
    "sign in to confirm your age",
    "confirm your age",
    "age-restricted",
    "age restricted",
    "inappropriate for some users",
)

# Deliberately NARROW. The bot gate — "Sign in to confirm you're not a bot. Use
# --cookies-from-browser ..." — reads like a cookie problem and is not one: #1126
# was a datacenter-IP block where the reporter re-exported cookies twice and it
# changed nothing. That message stays BLOCKED, whose advice (update yt-dlp) is the
# lever that actually moves. Only unambiguous "your cookies are the problem"
# signals belong here.
_COOKIES_PATTERNS = (
    "cookies are no longer valid",
    "invalid cookies",
    "could not copy cookie",
    "cookie file",
    "login required",
    "account authentication is required",
    # yt-dlp failing to READ the configured cookie source. Not the same thing as
    # YouTube rejecting us, and it classified as TRANSIENT — so the settings
    # test said "the probe failed without a reason yt-dlp could classify, check
    # app.log" about a fully explained, entirely fixable problem.
    "cookies database",
    "unsupported browser",
    "failed to decrypt",
    "could not decrypt",
    "dpapi",
)

_THROTTLED_PATTERNS = (
    "http error 429",
    "429: too many requests",
    "too many requests",
    "rate limit",
    "rate-limit",
    "temporarily blocked",
    "try again later",
)

# The bytes arrived. Something after that failed — almost always a missing or
# broken ffmpeg, which is a local install problem, not a bad video.
_POSTPROCESS_PATTERNS = (
    "postprocessing:",
    "ffmpeg not found",
    "ffprobe and ffmpeg not found",
    "you have requested merging",
    "error opening output files",
    "conversion failed",
    "unable to rename file",
    "audio conversion failed",
)

_FILE_IN_USE_PATTERNS = (
    "winerror 32",
    "being used by another process",
    "sharing violation",
    "device or resource busy",
    "text file busy",
)

_DISK_PATTERNS = (
    "no space left on device",
    "errno 28",
    "disk quota exceeded",
    "insufficient disk space",
    "not enough space",
)

_BLOCKED_PATTERNS = (
    "http error 403",
    "403: forbidden",
    "sign in to confirm you're not a bot",
    "sign in to confirm your age",
    "confirm you're not a bot",
    "please sign in",
    "unable to download video data",
    "requested format is not available",
    "nsig extraction failed",
    "unable to extract",
)


def plain_error(error: Any) -> str:
    """the raw yt-dlp line as a person reads it: no colour escapes (they reached
    the downloads page as "[0;31mERROR:[0m"), no leading ERROR:"""
    text = _ANSI.sub("", str(error or "")).strip()
    return re.sub(r"^ERROR:\s*", "", text, flags=re.I)


def _clean(error: Any) -> str:
    return _ANSI.sub("", str(error or "")).strip().lower()


def classify(error: Any) -> str:
    """Which kind of failure this is. Order matters: a members-only video also
    says 'unable to download', so the permanent read has to win."""
    low = _clean(error)
    if not low:
        return TRANSIENT
    if low.startswith("broken download:"):
        return BROKEN_FILE
    if any(p in low for p in _GONE_PATTERNS):
        return GONE
    if any(p in low for p in _NOT_YET_PATTERNS):
        return NOT_YET
    # Our-side problems next: a full disk reported as "the video is blocked"
    # sends the user to fix YouTube when the fix is on their own machine.
    if any(p in low for p in _DISK_PATTERNS):
        return DISK
    # Before POSTPROCESS: yt-dlp says "Unable to rename file: [WinError 32] ...",
    # and calling that an ffmpeg problem sent the operator to fix a working
    # ffmpeg while two downloads fought over one file name.
    if any(p in low for p in _FILE_IN_USE_PATTERNS):
        return FILE_IN_USE
    if any(p in low for p in _POSTPROCESS_PATTERNS):
        return POSTPROCESS
    if any(p in low for p in _THROTTLED_PATTERNS):
        return THROTTLED
    # An age gate before the generic 403 read: yt-dlp phrases it as a sign-in
    # prompt, and "update yt-dlp" does nothing for it.
    if any(p in low for p in _AGE_GATED_PATTERNS):
        return AGE_GATED
    if any(p in low for p in _COOKIES_PATTERNS):
        return COOKIES
    if any(p in low for p in _BLOCKED_PATTERNS):
        return BLOCKED
    return TRANSIENT


# What human_reason said for POSTPROCESS before it could tell a working ffmpeg
# from a broken one. Rows failed before then still carry it as their error.
OLD_POSTPROCESS_REASON = ("The video downloaded but couldn't be assembled — this is usually a "
                          "missing or broken ffmpeg on the server, not a problem with the video.")


FILE_IN_USE_REASON = ("The video downloaded, but another program had its file open while it "
                      "was being saved (a second download of the same video, or a media server "
                      "or scanner reading the folder). Not an ffmpeg problem; SoulSync will "
                      "retry it.")


def human_reason(error: Any, *, has_cookies: Optional[bool] = None,
                 cookie_source: Optional[str] = None,
                 ffmpeg_ok: Optional[bool] = None) -> Optional[str]:
    """What to show the user instead of a raw yt-dlp traceback, or None when we
    have nothing better to say than the original. The 403 message names yt-dlp on
    purpose — five identical 'Forbidden' rows tell you nothing actionable.

    ``has_cookies`` is whether cookies are actually configured, when the caller
    knows. It changes the BLOCKED advice, and it has to: "update yt-dlp" is the
    right lever for a server with no cookies at all and the WRONG one for
    somebody who has already pasted them. fabian42069 was told to update yt-dlp
    (#1126), re-exported his cookies twice instead, and came back a fortnight
    later with #1233 saying it had worked for a couple of days and then stopped
    again — which is the signature of the export itself going stale, not of an
    old yt-dlp. Left as ``None`` the wording is unchanged, so every existing
    caller keeps the message it already had.

    ``ffmpeg_ok`` does the same for POSTPROCESS: only a missing or broken
    ffmpeg gets the "fix ffmpeg" message. With ffmpeg probed and working the
    message says so and blames the step, not the install (175 failures on
    Boulder's server told him to fix an ffmpeg that worked).
    """
    low = _clean(error)
    kind = classify(error)
    if kind == GONE:
        if "member" in low or "join this channel" in low:
            return "Members-only — this needs a paid membership to that channel."
        if "private" in low:
            return "Private on YouTube."
        if "terminated" in low or "terms of service" in low:
            return "The channel or video was taken down by YouTube."
        if "country" in low:
            return "Not available in your region."
        if "copyright" in low:
            return "Blocked on copyright grounds."
        return "Gone from YouTube — removed, private or deleted."
    if kind == NOT_YET:
        return "Hasn't been released yet — SoulSync will keep checking."
    if kind == AGE_GATED:
        return ("Age-restricted — YouTube wants a signed-in adult account. Add browser "
                "cookies in Settings to fetch this one.")
    if kind == COOKIES:
        # Reading the cookie SOURCE failed, which is a different problem from
        # YouTube refusing the request and has a different fix.
        if "cookies database" in low or "unsupported browser" in low or "decrypt" in low:
            # Deliberately does NOT pick a cause. The first version of this
            # asserted "SoulSync is running under WSL and your browser is a
            # Windows install", which was a guess dressed as a diagnosis and
            # was wrong for the first person who read it — he was running on
            # Windows with Chrome open in front of him. List what it can be and
            # let the raw yt-dlp line, which the caller appends, decide.
            # Prefer what the user CONFIGURED over sniffing the error text: the
            # DPAPI failure names no browser at all, so sniffing produced "the
            # browser's cookies" for somebody who had plainly picked Chrome.
            named = (str(cookie_source).strip().lower() or None) if cookie_source else None
            if not named:
                named = next((b for b in ("chrome", "firefox", "edge", "brave", "opera",
                                          "chromium", "vivaldi", "safari") if b in low), None)
            whose = f"{named.title()}'s" if named else "the browser's"

            # A DPAPI failure is not one of three maybes. It IS Chromium's
            # App-Bound Encryption, it cannot be configured around, and closing
            # the browser does not help — so say that instead of a shrug.
            if "dpapi" in low:
                subject = f"{named.title()}'s" if named else "Those"
                return (f"{subject} cookies are sealed with App-Bound Encryption, which "
                        f"yt-dlp cannot read (yt-dlp issue 10927). Closing the browser will "
                        f"not help and there is no setting that changes it. Use "
                        f"'Paste cookies.txt' in Settings instead — export it with a "
                        f"'Get cookies.txt LOCALLY' extension.")
            return (f"SoulSync could not read {whose} cookies. Usually one of: the browser "
                    f"is open and holding its cookie database (close it and retry); "
                    f"Chrome and Edge 127+ encrypt cookies in a way yt-dlp cannot read at "
                    f"all; or the browser is not reachable from wherever SoulSync itself "
                    f"runs — a container, a headless box, or a Windows browser when "
                    f"SoulSync runs under WSL. 'Paste cookies.txt' sidesteps all three.")
        return ("YouTube asked us to prove we're not a bot. Add browser cookies in "
                "Settings; updating yt-dlp alone won't clear this.")
    if kind == THROTTLED:
        return "YouTube is rate-limiting us. SoulSync will back off and try later."
    if kind == FILE_IN_USE:
        return FILE_IN_USE_REASON
    if kind == BROKEN_FILE:
        return ("The download came out broken, twice, so it was not put in the library. "
                "SoulSync will try it again later.")
    if kind == POSTPROCESS:
        if ffmpeg_ok is True:
            return ("The video downloaded but the final ffmpeg step (merge, SponsorBlock "
                    "cut or metadata) failed. ffmpeg itself is installed and working, so "
                    "this is not an install problem; SoulSync will retry it.")
        if ffmpeg_ok is False:
            return ("The video downloaded but couldn't be assembled: ffmpeg is missing or "
                    "won't run on the server. Install ffmpeg (or put it on PATH) and "
                    "restart SoulSync.")
        return OLD_POSTPROCESS_REASON
    if kind == DISK:
        return "Out of disk space. Free some room and this will go straight through."
    if kind == BLOCKED:
        if has_cookies:
            # Do NOT drop the yt-dlp line here. I removed it this morning on the
            # reasoning that somebody who already has cookies has been sent to
            # the wrong lever — and then Boulder's own 403s turned out to be a
            # 92-day-old yt-dlp plus cookies that YouTube wanted a PO token for.
            # Both mattered, and the advice that would have fixed it was the one
            # I had just taken away. "Has cookies" says nothing about whether
            # yt-dlp is current.
            return ("YouTube refused the download even though cookies are configured. "
                    "Two things do this. An out-of-date yt-dlp is the common one — "
                    "update it in Settings -> Advanced -> yt-dlp, and RESTART SoulSync "
                    "afterwards, because the running process keeps the version it "
                    "started with. The other is the cookies themselves: signed-in "
                    "requests need a PO token that YouTube will not always issue, so "
                    "setting cookies back to None often fixes downloads outright. On a "
                    "server or VPS it can also simply be the IP being refused.")
        return ("YouTube refused the download. This is almost always an out-of-date "
                "yt-dlp — update it with: pip install -U yt-dlp")
    return None


def failure_weight(error: Any, *, max_fail: int) -> int:
    """How much this failure counts against the give-up budget.

    ``GONE`` spends the whole budget at once — retrying a paywalled video hourly
    learns nothing. ``NOT_YET`` spends none of it, because the video not existing
    yet is not a failure to download it."""
    kind = classify(error)
    if kind == GONE:
        return max(1, int(max_fail))
    # Zero-weight failures say nothing about the video, so they must not spend its
    # give-up budget. A full disk or a rate-limit window would otherwise blacklist
    # everything queued while it lasted — permanently, long after the disk was
    # cleared. strikes_for still counts them once they are older than the grace
    # period, so a row that is STILL saying this a month later stops costing searches.
    if kind in (NOT_YET, DISK, THROTTLED, FILE_IN_USE):
        return 0
    return 1


def strikes_for(rows: Iterable[Any], *, max_fail: int, not_yet_grace_days: int = 30) -> int:
    """Total strikes for one video's failure history.

    ``rows`` = [{"error", "days_ago"}]. The grace period is what stops a NOT_YET
    from retrying forever: a premiere resolves in days, so anything still saying
    "not released yet" a month later was cancelled or mis-detected and should stop
    costing hourly searches."""
    total = 0
    for r in rows or []:
        if isinstance(r, dict):
            err, age = r.get("error"), r.get("days_ago")
        else:
            err, age = r, None
        w = failure_weight(err, max_fail=max_fail)
        if w == 0:
            try:
                if age is not None and float(age) > float(not_yet_grace_days):
                    w = 1      # waited long enough; it isn't coming
            except (TypeError, ValueError):
                pass
        total += w
    return total


# The kinds nothing will fix on its own: retrying changes nothing until a person
# adds cookies, installs ffmpeg or frees disk. The UI uses this to separate "still
# trying" from "waiting on you".
_NEEDS_USER = frozenset({AGE_GATED, COOKIES, POSTPROCESS, DISK})


def needs_user_action(error: Any, *, ffmpeg_ok: Optional[bool] = None) -> bool:
    """Whether this failure is waiting on the operator rather than on time.
    A POSTPROCESS failure with a working ffmpeg is not: there is nothing to
    install."""
    kind = classify(error)
    if kind == POSTPROCESS and ffmpeg_ok is True:
        return False
    return kind in _NEEDS_USER


def looks_like_stale_ytdlp(errors: Iterable[Any], *, threshold: int = 3) -> bool:
    """Whether a batch of failures reads as 'yt-dlp needs updating' rather than
    a scatter of unrelated problems. Used to say it once, loudly, instead of once
    per video.

    Age gates and cookie prompts are deliberately NOT counted here any more: they
    also produce a sign-in message, but updating yt-dlp fixes neither, and sending
    the user to do that is how a cookie problem stays a cookie problem. Those get
    their own cluster read below."""
    n = sum(1 for e in (errors or []) if classify(e) == BLOCKED)
    return n >= max(1, int(threshold))


def dominant_failure(errors: Iterable[Any], *, ffmpeg_ok: Optional[bool] = None) -> Optional[str]:
    """The kind most worth naming out of a batch, or None for an empty batch.

    'Most worth naming' is not 'most common': one full disk or one missing ffmpeg
    is a standing problem the operator must act on, and it should not be drowned
    out by a dozen ordinary timeouts. So the actionable kinds win, and only then
    does frequency decide."""
    kinds = [classify(e) for e in (errors or [])]
    if not kinds:
        return None
    order = (DISK, POSTPROCESS, COOKIES, AGE_GATED, BLOCKED, THROTTLED, FILE_IN_USE,
             GONE, NOT_YET)
    if ffmpeg_ok is True:
        # a working ffmpeg: a failed merge is not a standing install problem,
        # so it does not get to drown out the rest
        order = (DISK, COOKIES, AGE_GATED, BLOCKED, FILE_IN_USE, POSTPROCESS, THROTTLED,
                 GONE, NOT_YET)
    for kind in order:
        if kind in kinds:
            return kind
    return TRANSIENT


def failure_summary(errors: Iterable[Any], *, ffmpeg_ok: Optional[bool] = None) -> dict:
    """``{kind: count}`` for a batch, plus what to tell the user about it.

    Callers were each counting kinds by hand against a list that has since grown,
    which is how the health tile ended up claiming it reported age and cookie
    blocks while only ever counting the generic one."""
    kinds: dict = {}
    first_of: dict = {}
    for e in (errors or []):
        k = classify(e)
        kinds[k] = kinds.get(k, 0) + 1
        first_of.setdefault(k, e)
    top = dominant_failure(errors, ffmpeg_ok=ffmpeg_ok)
    return {
        "counts": kinds,
        "total": sum(kinds.values()),
        "dominant": top,
        "reason": human_reason(first_of[top], ffmpeg_ok=ffmpeg_ok) if top in first_of else None,
        "needs_user_action": any(needs_user_action(first_of[k], ffmpeg_ok=ffmpeg_ok)
                                 for k in kinds),
    }


def retry_after_fix(error: Any) -> bool:
    """Whether a failed row's stored error is one the concurrent-download bug
    produced: a file-in-use rename, a failed ffmpeg step (two ffmpegs writing
    one .temp.mp4 fail as "Conversion failed!"), or the old blanket ffmpeg
    message those were stored under. Those rows get one automatic retry once
    the collision fix is in."""
    text = _ANSI.sub("", str(error or "")).strip()
    if not text:
        return False
    # the row's error column holds the HUMAN reason, not yt-dlp's line
    if text in (OLD_POSTPROCESS_REASON, FILE_IN_USE_REASON) or "couldn't be assembled" in text.lower():
        return True
    return classify(text) in (FILE_IN_USE, POSTPROCESS)


__all__ = ["classify", "human_reason", "failure_weight", "strikes_for",
           "looks_like_stale_ytdlp", "needs_user_action", "dominant_failure",
           "failure_summary",
           "GONE", "NOT_YET", "BLOCKED", "TRANSIENT",
           "AGE_GATED", "COOKIES", "THROTTLED", "POSTPROCESS", "DISK", "FILE_IN_USE",
           "OLD_POSTPROCESS_REASON", "FILE_IN_USE_REASON", "retry_after_fix",
           "BROKEN_FILE"]
