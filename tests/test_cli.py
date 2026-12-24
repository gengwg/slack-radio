import os
import time

import pytest

import slack_radio
from slack_radio.slack import Conversation, Message


@pytest.fixture
def cli(tmp_path, monkeypatch):
    conversations = [Conversation("im", "Bob", [Message("U2", "Bob", "hi")])]
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SLACK_USER_TOKEN", "x")
    monkeypatch.setenv("SLACK_RADIO_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("SLACK_RADIO_OUT", "out/secret")
    monkeypatch.setattr("sys.argv", ["slack-radio"])
    monkeypatch.setattr(slack_radio, "make_client", lambda token: None)
    monkeypatch.setattr(
        slack_radio, "fetch_unreads", lambda *a: ("T1", conversations, str)
    )
    return tmp_path


def test_the_out_directory_comes_from_the_environment(cli, monkeypatch):
    written = []
    monkeypatch.setattr(
        slack_radio.audio, "render", lambda chapters, cast, mp3, title: 1.0
    )
    monkeypatch.setattr(
        slack_radio.feed, "write_feed", lambda out, url: written.append(str(out))
    )
    slack_radio.main()
    assert set(written) == {"out/secret"}


def test_old_episodes_go_even_when_the_run_fails(cli, monkeypatch):
    episodes = cli / "out/secret/episodes"
    episodes.mkdir(parents=True)
    for name, days in (("old", 30), ("new", 1)):
        (episodes / f"{name}.mp3").write_bytes(b"x")
        then = time.time() - days * 86400
        os.utime(episodes / f"{name}.mp3", (then, then))

    def fail(*args):
        raise RuntimeError("no network")

    monkeypatch.setattr(slack_radio, "fetch_unreads", fail)
    with pytest.raises(RuntimeError):
        slack_radio.main()
    assert [p.name for p in episodes.iterdir()] == ["new.mp3"]
    listed = (cli / "out/secret/feed.xml").read_text()
    assert "new.mp3" in listed and "old.mp3" not in listed
