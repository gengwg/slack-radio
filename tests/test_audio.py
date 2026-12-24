import json
import subprocess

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


def test_only_the_message_that_cannot_be_spoken_is_replaced(tmp_path, monkeypatch):
    said = []

    class Recorder(FakeTTS):
        async def save(self, path):
            await super().save(path)
            said.append(self.text)

    monkeypatch.setattr(audio.edge_tts, "Communicate", Recorder)
    monkeypatch.setattr(audio, "RETRIES", 1)
    messages = [Message("U1", "Alice", t) for t in ("One.", "你好。", "Three.")]
    chapters = build_script([Conversation("im", "Alice", messages)], str)
    cast = {NARRATOR: "a", "U1": "b"}
    audio.render(chapters, cast, tmp_path / "ep.mp3", "Test")
    assert [t for t in said if t in ("One.", audio.UNSPEAKABLE, "Three.")] == [
        "One.",
        audio.UNSPEAKABLE,
        "Three.",
    ]


def test_render_with_real_tts(tmp_path):
    """Hits the network: Microsoft Edge TTS."""
    chapters = [Chapter("Intro", [Line(NARRATOR, "Hello."), Line("U1", "Hi there.")])]
    cast = {NARRATOR: "en-US-AndrewNeural", "U1": "en-GB-SoniaNeural"}
    out = tmp_path / "ep.mp3"
    seconds = audio.render(chapters, cast, out, "Test")
    assert 1 < seconds < 10
    assert probe(out)["chapters"][0]["tags"]["title"] == "Intro"
