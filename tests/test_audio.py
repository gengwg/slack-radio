import json
import subprocess
from pathlib import Path

import pytest
from edge_tts.exceptions import NoAudioReceived

from slack_radio import audio
from slack_radio.slack import Conversation, Message
from slack_radio.speech import NARRATOR, Chapter, Line, build_script


def probe(path):
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_chapters",
            "-show_format",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
    ).stdout
    return json.loads(out)


def tone(path, seconds):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=duration={seconds}",
            str(path),
        ],
        check=True,
    )
    return path


def test_assemble_writes_chapters(tmp_path):
    a, b = tone(tmp_path / "a.mp3", 1), tone(tmp_path / "b.mp3", 2)
    out = tmp_path / "ep.mp3"
    seconds = audio.assemble([("Intro", [a]), ("#deploys = ops", [a, b])], out, "Ep")
    info = probe(out)
    chapters = [(c["tags"]["title"], float(c["start_time"])) for c in info["chapters"]]
    assert chapters == [("Intro", 0.0), ("#deploys = ops", 2.35)]
    assert abs(float(info["format"]["duration"]) - seconds) < 0.2


class FakeTTS:
    """Speaks a tone, except for text in a script the voice does not know."""

    down = False

    def __init__(self, text, voice):
        self.text = text

    async def save(self, path):
        if self.down or not self.text.isascii():
            raise NoAudioReceived("No audio was received.")
        tone(path, 1)


def test_a_line_the_voice_cannot_speak_does_not_stop_the_episode(tmp_path, monkeypatch):
    monkeypatch.setattr(audio.edge_tts, "Communicate", FakeTTS)
    monkeypatch.setattr(audio, "RETRIES", 1)
    chapters = [Chapter("Intro", [Line(NARRATOR, "Hello."), Line("U1", "你好")])]
    out = tmp_path / "ep.mp3"
    seconds = audio.render(chapters, {NARRATOR: "a", "U1": "b"}, out, "Test")
    assert seconds == pytest.approx(2 + 2 * audio.LINE_GAP + audio.CHAPTER_GAP, abs=0.2)

    monkeypatch.setattr(FakeTTS, "down", True)
    with pytest.raises(NoAudioReceived):
        audio.render(chapters, {NARRATOR: "a", "U1": "b"}, out, "Test")


def played(texts, tmp_path, monkeypatch):
    """What the listener hears for one person's messages, in playing order."""

    class Text(FakeTTS):
        async def save(self, path):
            if not self.text.isascii():
                raise NoAudioReceived("No audio was received.")
            Path(path).write_text(self.text + "|")

    heard = []

    def assemble(chapters, out, title):
        for _, segments in chapters:
            heard.extend("".join(p.read_text() for p in segments).split("|")[:-1])

    monkeypatch.setattr(audio.edge_tts, "Communicate", Text)
    monkeypatch.setattr(audio, "RETRIES", 1)
    monkeypatch.setattr(audio, "assemble", assemble)
    messages = [Message("U1", "Alice", t) for t in texts]
    chapters = build_script([Conversation("im", "Alice", messages)], str)
    audio.render(chapters, {NARRATOR: "a", "U1": "b"}, tmp_path / "ep.mp3", "Test")
    return heard[2:]  # after the two introductions


def test_only_the_message_that_cannot_be_spoken_is_replaced(tmp_path, monkeypatch):
    assert played(["One.", "你好。", "Three."], tmp_path, monkeypatch) == [
        "One.",
        audio.UNSPEAKABLE,
        "Three.",
    ]


def test_messages_in_a_row_that_cannot_be_spoken_share_one_notice(
    tmp_path, monkeypatch
):
    texts = ["One.", "你好。", "再见。", "谢谢。", "Five.", "好。"]
    assert played(texts, tmp_path, monkeypatch) == [
        "One.",
        audio.UNSPEAKABLE_RUN,
        "Five.",
        audio.UNSPEAKABLE,
    ]


def test_a_shared_notice_keeps_chapter_times_right(tmp_path, monkeypatch):
    monkeypatch.setattr(audio.edge_tts, "Communicate", FakeTTS)
    monkeypatch.setattr(audio, "RETRIES", 1)
    parts = ["One.", "你好。", "再见。"]
    chapters = [
        Chapter("First", [Line("U1", " ".join(parts), parts)]),
        Chapter("Next", [Line(NARRATOR, "Next.")]),
    ]
    out = tmp_path / "ep.mp3"
    seconds = audio.render(chapters, {NARRATOR: "a", "U1": "b"}, out, "Test")
    first = 2 + audio.LINE_GAP + audio.CHAPTER_GAP
    start = float(probe(out)["chapters"][1]["start_time"])
    assert start == pytest.approx(first, abs=0.2)
    assert seconds == pytest.approx(
        first + 1 + audio.LINE_GAP + audio.CHAPTER_GAP, abs=0.2
    )


def test_a_service_that_fails_midway_stops_the_run(tmp_path, monkeypatch):
    class Failing(FakeTTS):
        async def save(self, path):
            if self.text == "Two.":
                monkeypatch.setattr(FakeTTS, "down", True)
            await super().save(path)

    monkeypatch.setattr(audio.edge_tts, "Communicate", Failing)
    monkeypatch.setattr(audio, "RETRIES", 1)
    texts = ("你好。", "One.", "Two.", "Three.")
    messages = [Message("U1", "Alice", t) for t in texts]
    chapters = build_script([Conversation("im", "Alice", messages)], str)
    with pytest.raises(NoAudioReceived):
        audio.render(chapters, {NARRATOR: "a", "U1": "b"}, tmp_path / "ep.mp3", "Test")


def test_a_short_outage_stops_the_run_instead_of_dropping_messages(
    tmp_path, monkeypatch
):
    calls = []

    class Recovering(FakeTTS):
        async def save(self, path):
            calls.append(self.text)
            if len(calls) in (3, 4, 5):  # after both introductions
                raise NoAudioReceived("No audio was received.")
            await super().save(path)

    monkeypatch.setattr(audio.edge_tts, "Communicate", Recovering)
    monkeypatch.setattr(audio, "RETRIES", 1)
    monkeypatch.setattr(audio, "CONCURRENCY", 1)
    parts = ["One.", "Two.", "Three."]
    chapters = [
        Chapter("Intro", [Line(NARRATOR, "Hello."), Line(NARRATOR, "Alice.")]),
        Chapter("Alice", [Line("U1", " ".join(parts), parts)]),
    ]
    with pytest.raises(NoAudioReceived):
        audio.render(chapters, {NARRATOR: "a", "U1": "b"}, tmp_path / "e.mp3", "Test")


def test_render_with_real_tts(tmp_path):
    """Hits the network: Microsoft Edge TTS."""
    chapters = [Chapter("Intro", [Line(NARRATOR, "Hello."), Line("U1", "Hi there.")])]
    cast = {NARRATOR: "en-US-AndrewNeural", "U1": "en-GB-SoniaNeural"}
    out = tmp_path / "ep.mp3"
    seconds = audio.render(chapters, cast, out, "Test")
    assert 1 < seconds < 10
    assert probe(out)["chapters"][0]["tags"]["title"] == "Intro"
