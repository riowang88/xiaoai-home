"""Keep the music going: when a song ends, play a similar one.

Suggestions come from MusicNest's AI radio (``POST /api/radio/next``),
seeded with the song the user asked for. Every track it returns has already
passed MusicNest's "can this actually play" check.

The speaker tells us almost nothing about a URL stream: ``player_play_status``
is 1 while it plays and 0 otherwise — a finished song, a paused one and one
ducked under a TTS answer all look the same, and there is no position.
So we count the seconds we saw it playing and call it finished only when
that comes close to the track's duration. A stop well before the end
(paused on the device, cut off for an answer) waits instead of skipping.
"""

import asyncio
import contextlib
import logging
import time
from urllib.parse import quote

import requests

log = logging.getLogger("radio")

POLL_SECONDS = 2.0
END_MARGIN_SECONDS = 15  # status polling and buffering eat a few seconds
UNKNOWN_DURATION_MIN = 120  # no duration known: a stop after this counts as the end
START_TIMEOUT = 20  # never seen playing this long after play_url: next
MAX_FAILS = 3  # this many tracks in a row that would not play: stop the radio
BATCH = 5
REFILL_AT = 1  # fetch more when this few are left
FETCH_TIMEOUT = 95  # MusicNest caps one radio call at 85 s
MEMORY = 30  # recently played songs sent as "exclude"


def track_info(track, platform="", track_id=""):
    """Reduce a MusicNest Track to what the radio needs."""
    track = track or {}
    artists = "、".join(
        a.get("name", "") for a in (track.get("artists") or []) if isinstance(a, dict)
    )
    return {
        "title": track.get("title") or track.get("name") or "",
        "artist": artists,
        "platform": track.get("platform") or platform,
        "id": str(track.get("id") or track_id),
        "duration_ms": int(track.get("duration_ms") or 0),
    }


def _key(t):
    return (t.get("title", ""), t.get("artist", ""))


class Radio:
    def __init__(self, speaker, music_url, music_key, allowed_hosts):
        self.speaker = speaker
        self.music_url = music_url
        self.music_key = music_key
        self.allowed_hosts = allowed_hosts

        self.active = False
        self.paused = False
        self.seed = None
        self.current = None
        self.queue = []
        self.played = []
        self.fails = 0
        self.holds = 0
        self.generation = 0  # bumped on every new seed; stale fetches are dropped

        self.seen_playing = False
        self.played_seconds = 0.0
        self.started_at = 0.0

        self._loop_task = None
        self._fetch_task = None

    # -- what the agent tells us --

    def start(self, track):
        """The user asked for this song and it is now playing: radio on it."""
        self.generation += 1
        self.seed = track
        self.queue = []
        self.fails = 0
        self.active = True
        if self._fetch_task and not self._fetch_task.done():
            self._fetch_task.cancel()
        self._fetch_task = None
        self.now_playing(track)
        self._refill()
        self._ensure_loop()

    def skipped_to(self, track):
        """The user asked for the next one: same seed, radio (back) on."""
        self.fails = 0
        self.active = True
        self.now_playing(track)
        self._ensure_loop()

    def now_playing(self, track):
        self.current = track
        self.played = (self.played + [{"title": track["title"], "artist": track["artist"]}])[-MEMORY:]
        self.restarted()

    def restarted(self):
        """The current song starts over (``resume`` replays it from the top)."""
        self.paused = False
        self.seen_playing = False
        self.played_seconds = 0.0
        self.started_at = time.monotonic()

    def pause(self):
        self.paused = True

    def stop(self):
        self.active = False
        self.queue = []
        if self._fetch_task and not self._fetch_task.done():
            self._fetch_task.cancel()
        self._fetch_task = None

    @contextlib.contextmanager
    def hold(self):
        """No automatic skip while a request is being handled."""
        self.holds += 1
        try:
            yield
        finally:
            self.holds -= 1

    def play_url(self, track):
        return (
            f"{self.music_url}/api/play/{quote(track['platform'], safe='')}/"
            f"{quote(track['id'], safe='')}?key={quote(self.music_key, safe='')}"
        )

    async def take_next(self):
        """The next track, waiting for MusicNest if the queue is empty."""
        if not self.queue:
            task = self._refill()
            if task:
                with contextlib.suppress(Exception, asyncio.CancelledError):
                    await asyncio.wait_for(asyncio.shield(task), FETCH_TIMEOUT)
        if not self.queue:
            return None
        track = self.queue.pop(0)
        if len(self.queue) <= REFILL_AT:
            self._refill()
        return track

    # -- the loop --

    def _ensure_loop(self):
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._run())

    async def _run(self):
        last = time.monotonic()
        while self.active:
            await asyncio.sleep(POLL_SECONDS)
            now = time.monotonic()
            dt, last = now - last, now
            if not self.speaker.ready.is_set():
                continue  # the stock assistant is restarting; ubus may hang
            try:
                status = await self.speaker.play_status()
            except Exception:
                log.exception("读播放状态失败")
                continue
            try:
                await self.tick(status, dt)
            except Exception:
                log.exception("电台出错")

    async def tick(self, status, dt):
        if not self.active:
            return
        if status == 1:
            # Counted during requests too: a long answer must not make the
            # song look unfinished when it ends.
            self.seen_playing = True
            self.played_seconds += dt
            return
        if status != 0 or self.holds or self.paused:
            return
        if not self.seen_playing:
            if time.monotonic() - self.started_at > START_TIMEOUT:
                log.warning("没播起来: %s", self.current and self.current["title"])
                await self.advance(failed=True)
            return
        if self._finished():
            await self.advance()
        # Otherwise it stopped mid-song (paused on the device, ducked): wait.

    def _finished(self):
        duration = (self.current or {}).get("duration_ms", 0) / 1000
        if duration > 0:
            return self.played_seconds >= duration - END_MARGIN_SECONDS
        return self.played_seconds >= UNKNOWN_DURATION_MIN

    async def advance(self, failed=False):
        self.fails = self.fails + 1 if failed else 0
        if self.fails >= MAX_FAILS:
            log.warning("连续 %d 首没播起来，电台停止", self.fails)
            self.stop()
            return
        generation = self.generation
        track = await self.take_next()
        if not self.active or generation != self.generation:
            return  # stopped, or the user picked a song while we waited
        if not track:
            log.warning("电台没有拿到下一首，停止")
            self.stop()
            return
        try:
            ok = await self.speaker.play_url(self.play_url(track), self.allowed_hosts)
        except ValueError as e:
            log.warning("下一首地址不可用: %s", e)
            ok = False
        log.info("电台下一首: %s - %s (%s)", track["title"], track["artist"], "ok" if ok else "失败")
        self.now_playing(track)
        # A failed play_url is caught by START_TIMEOUT on a later tick.

    # -- MusicNest --

    def _refill(self):
        if not (self.seed and self.music_url and self.music_key):
            return None
        if self._fetch_task is None or self._fetch_task.done():
            self._fetch_task = asyncio.create_task(self._fetch(self.generation))
        return self._fetch_task

    async def _fetch(self, generation):
        exclude = self.played + [{"title": t["title"], "artist": t["artist"]} for t in self.queue]
        body = {
            "seed": {"type": "track", "title": self.seed["title"], "artist": self.seed["artist"]},
            "count": BATCH,
            "exclude": exclude,
        }
        try:
            data = await asyncio.to_thread(self._post, body)
        except Exception as e:
            log.warning("电台取歌失败: %s", type(e).__name__)
            return
        if generation != self.generation:
            return  # the user picked another song meanwhile
        known = {_key(t) for t in exclude}
        added = 0
        for item in data.get("tracks") or []:
            t = track_info(item.get("track"))
            if t["platform"] and t["id"] and _key(t) not in known:
                known.add(_key(t))
                self.queue.append(t)
                added += 1
        log.info("电台补了 %d 首（种子 %s）", added, self.seed["title"])

    def _post(self, body):
        r = requests.post(
            f"{self.music_url}/api/radio/next",
            json=body,
            headers={"X-API-Key": self.music_key},
            timeout=FETCH_TIMEOUT,
        )
        r.raise_for_status()
        return r.json()
