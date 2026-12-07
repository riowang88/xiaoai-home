import asyncio

import pytest

import radio as radio_mod
from radio import Radio, track_info

HOSTS = {"10.0.0.5"}


class FakeSpeaker:
    def __init__(self):
        self.played = []
        self.ready = asyncio.Event()
        self.ready.set()

    async def play_url(self, url, hosts):
        assert hosts == HOSTS
        self.played.append(url)
        return True


def song(title, artist="歌手", seconds=200, id=None):
    return {"title": title, "artist": artist, "platform": "kuwo",
            "id": id or title, "duration_ms": seconds * 1000}


def api_track(title, artist="歌手", id="1"):
    return {"track": {"platform": "kuwo", "id": id, "title": title,
                      "artists": [{"name": artist}], "duration_ms": 180000},
            "source": "online"}


@pytest.fixture()
def radio():
    r = Radio(FakeSpeaker(), "http://10.0.0.5:8080", "k", HOSTS)
    r.posts = []

    def post(body):
        r.posts.append(body)
        return {"tracks": []}

    r._post = post
    r._ensure_loop = lambda: None  # tests drive tick() themselves
    return r


def run(coro_fn):
    """Run inside one loop and let refill tasks finish."""
    async def go():
        out = await coro_fn()
        await asyncio.sleep(0)
        return out
    return asyncio.run(go())


def test_track_info_flattens_artists():
    t = track_info({"platform": "kuwo", "id": 9, "title": "晴天",
                    "artists": [{"name": "周杰伦"}, {"name": "B"}], "duration_ms": 269000})
    assert t == {"title": "晴天", "artist": "周杰伦、B", "platform": "kuwo",
                 "id": "9", "duration_ms": 269000}


def test_play_url_escapes_and_carries_key(radio):
    assert radio.play_url(song("a b", id="x/y")) == "http://10.0.0.5:8080/api/play/kuwo/x%2Fy?key=k"


def test_seed_fetches_similar_songs_excluding_what_played(radio):
    async def go():
        radio.start(song("晴天", "周杰伦"))
        await radio._fetch_task

    run(go)
    body = radio.posts[0]
    assert body["seed"] == {"type": "track", "title": "晴天", "artist": "周杰伦"}
    assert {"title": "晴天", "artist": "周杰伦"} in body["exclude"]


def test_finished_song_plays_the_next_one(radio):
    radio._post = lambda body: {"tracks": [api_track("七里香", "周杰伦", "94237"),
                                           api_track("晴天", "周杰伦", "2")]}  # dup of seed

    async def go():
        radio.start(song("晴天", "周杰伦", seconds=60))
        await radio._fetch_task
        assert [t["title"] for t in radio.queue] == ["七里香"]
        for _ in range(25):  # 50 s of playing, within END_MARGIN of 60 s
            await radio.tick(1, 2.0)
        await radio.tick(0, 2.0)

    run(go)
    assert radio.speaker.played == ["http://10.0.0.5:8080/api/play/kuwo/94237?key=k"]
    assert radio.current["title"] == "七里香" and radio.played_seconds == 0


def test_stop_mid_song_waits(radio):
    async def go():
        radio.start(song("晴天", seconds=200))
        radio.queue = [song("下一首")]
        for _ in range(30):  # 60 s of 200
            await radio.tick(1, 2.0)
        await radio.tick(0, 2.0)  # paused on the device, or ducked for TTS
        await radio.tick(0, 2.0)

    run(go)
    assert radio.speaker.played == [] and radio.active


def test_ducked_then_resumed_still_counts_to_the_end(radio):
    async def go():
        radio.start(song("晴天", seconds=60))
        radio.queue = [song("下一首")]
        for _ in range(10):
            await radio.tick(1, 2.0)
        await radio.tick(0, 2.0)  # an answer was spoken over it
        for _ in range(15):
            await radio.tick(1, 2.0)
        await radio.tick(0, 2.0)

    run(go)
    assert len(radio.speaker.played) == 1


def test_no_skip_during_a_request_or_after_pause(radio):
    async def go():
        radio.start(song("晴天", seconds=30))
        radio.queue = [song("下一首"), song("再下一首")]
        for _ in range(15):
            await radio.tick(1, 2.0)
        with radio.hold():
            await radio.tick(0, 2.0)
        assert radio.speaker.played == []
        radio.pause()
        await radio.tick(0, 2.0)
        assert radio.speaker.played == []
        radio.paused = False
        await radio.tick(0, 2.0)

    run(go)
    assert len(radio.speaker.played) == 1


def test_track_that_never_starts_is_skipped_then_radio_gives_up(radio, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(radio_mod.time, "monotonic", lambda: clock[0])

    async def go():
        radio.start(song("坏的"))
        radio.queue = [song(f"也坏{i}") for i in range(5)]
        for _ in range(radio_mod.MAX_FAILS):
            clock[0] += radio_mod.START_TIMEOUT + 1
            await radio.tick(0, 2.0)

    run(go)
    assert len(radio.speaker.played) == radio_mod.MAX_FAILS - 1
    assert not radio.active


def test_stale_fetch_is_dropped(radio):
    async def go():
        radio.start(song("旧种子"))
        radio.generation += 1  # the user picked another song meanwhile
        radio._post = lambda body: {"tracks": [api_track("旧推荐")]}
        await radio._fetch(radio.generation - 1)

    run(go)
    assert radio.queue == []


def test_stop_turns_it_off(radio):
    async def go():
        radio.start(song("晴天", seconds=10))
        radio.queue = [song("下一首")]
        radio.stop()
        await radio.tick(1, 20.0)
        await radio.tick(0, 2.0)

    run(go)
    assert radio.speaker.played == [] and radio.queue == []
