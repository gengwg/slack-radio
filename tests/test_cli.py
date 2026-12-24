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
    assert written == ["out/secret"]


def test_a_failed_run_keeps_the_episodes_the_feed_lists(cli, monkeypatch):
    pruned = []
    monkeypatch.setattr(slack_radio.feed, "prune", pruned.append)

    def fail(*args):
        raise RuntimeError("no network")

    monkeypatch.setattr(slack_radio.audio, "render", fail)
    with pytest.raises(RuntimeError):
        slack_radio.main()
    assert pruned == []
