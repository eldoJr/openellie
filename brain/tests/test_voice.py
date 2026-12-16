import base64
import io
import json
import wave

import httpx
import numpy as np
import pytest
import soundfile as sf

from openellie import speech
from openellie.audio_worker import convert, to_mono_16k
from openellie.config import ConfigError, Settings
from openellie.nim import NimClient, NimError

from .test_telegram import OWNER, make, msg


def make_ogg(seconds=1.0, rate=48000, channels=1) -> bytes:
    t = np.arange(int(rate * seconds)) / rate
    wave_ = (0.3 * np.sin(2 * np.pi * 440 * t)).astype("float32")
    data = np.stack([wave_] * channels, axis=1) if channels > 1 else wave_
    out = io.BytesIO()
    sf.write(out, data, rate, format="OGG", subtype="OPUS")
    return out.getvalue()


def voice_update(file_id="voice1", duration=3, size=1000, update_id=1):
    update = msg(OWNER, update_id=update_id)
    del update["message"]["text"]
    update["message"]["voice"] = {"file_id": file_id, "duration": duration, "file_size": size}
    return update


# ----- decoding -----


def test_convert_makes_16k_mono_wav():
    wav = convert(make_ogg(1.0), max_seconds=10)
    with wave.open(io.BytesIO(wav)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 16000)
        assert abs(w.getnframes() - 16000) < 400


def test_convert_downmixes_stereo():
    wav = convert(make_ogg(0.5, channels=2), max_seconds=10)
    with wave.open(io.BytesIO(wav)) as w:
        assert w.getnchannels() == 1


def test_convert_rejects_long_and_garbage_audio():
    with pytest.raises(ValueError, match="too long"):
        convert(make_ogg(2.0), max_seconds=1)
    with pytest.raises(sf.LibsndfileError):
        convert(b"definitely not audio" * 100, max_seconds=10)


def test_resampler_keeps_length_ratio():
    out = to_mono_16k(np.zeros(48000, dtype="float32"), 48000)
    assert abs(len(out) - 16000) <= 1


async def test_decode_runs_in_a_separate_process_and_reports_bad_input():
    wav = await speech.decode_to_wav(make_ogg(0.5), 10)
    assert wav[:4] == b"RIFF"
    with pytest.raises(speech.AudioError, match="could not read"):
        await speech.decode_to_wav(b"garbage" * 200, 10)
    with pytest.raises(speech.AudioError, match="too long"):
        await speech.decode_to_wav(make_ogg(2.0), 1)


# ----- transcription -----


def nim_for(handler):
    return NimClient(
        "nvapi-KEYKEYKEYKEY",
        "https://example.test/v1",
        "m",
        max_retries=0,
        transport=httpx.MockTransport(handler),
    )


def sse(text):
    chunk = {"choices": [{"delta": {"content": text}}]}
    return httpx.Response(200, content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())


async def test_transcribe_sends_wav_as_input_audio_to_the_stt_model():
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return sse("  hello world  ")

    wav = b"RIFFxxxxWAVE"
    assert await speech.transcribe(nim_for(handler), "the/stt-model", wav) == "hello world"
    body = seen[0]
    assert body["model"] == "the/stt-model" and body["temperature"] == 0.0
    part = body["messages"][0]["content"][1]
    assert part["type"] == "input_audio" and part["input_audio"]["format"] == "wav"
    assert base64.b64decode(part["input_audio"]["data"]) == wav
    assert body["chat_template_kwargs"] == {"enable_thinking": False}


async def test_empty_transcript_is_an_error():
    with pytest.raises(NimError, match="no transcript"):
        await speech.transcribe(nim_for(lambda r: sse("   ")), "m", b"x")


# ----- text to speech -----


def test_speakable_cleans_text_and_trims_at_a_sentence():
    raw = "**Hi!** See https://example.com now. [[rate 900]] `code` # Done."
    out = speech.speakable(raw, 800)
    assert out == "Hi! See a link now. code Done."
    assert "[[" not in out and "http" not in out
    long = ("Sentence one is here. " * 5).strip()
    cut = speech.speakable(long, 60)
    assert cut.endswith(".") and len(cut) <= 60


def test_voice_names_are_validated():
    assert speech.valid_voice("") and speech.valid_voice("Samantha")
    assert speech.valid_voice("Eddy (English (US))")
    for bad in ("-o /etc/passwd", "a;b", "$(x)", "x" * 41, "-v"):
        assert not speech.valid_voice(bad)


async def test_synthesize_passes_text_on_stdin_and_never_on_the_command_line(tmp_path, monkeypatch):
    calls = []

    async def fake_run(*args, stdin=None):
        calls.append((args, stdin))
        if args[0] == "afconvert":
            from pathlib import Path

            Path(args[-1]).write_bytes(b"M4ADATA")

    monkeypatch.setattr(speech, "_run", fake_run)
    monkeypatch.setattr(speech, "tts_available", lambda: True)
    audio = await speech.synthesize("secret words -o /etc/passwd", "Samantha", tmp_path / "tmp")
    assert audio == b"M4ADATA"
    say_args, stdin = calls[0]
    assert say_args[:3] == ("say", "-v", "Samantha") and "-f" in say_args and "-" in say_args
    assert stdin == b"secret words -o /etc/passwd"
    assert not any("secret words" in a for a in say_args)
    assert list((tmp_path / "tmp").iterdir()) == []  # temporary files are removed


async def test_synthesize_refuses_bad_voice_or_missing_tools(tmp_path, monkeypatch):
    monkeypatch.setattr(speech, "tts_available", lambda: True)
    with pytest.raises(speech.AudioError, match="not valid"):
        await speech.synthesize("hi", "-bad", tmp_path)
    monkeypatch.setattr(speech, "tts_available", lambda: False)
    with pytest.raises(speech.AudioError, match="not available"):
        await speech.synthesize("hi", "", tmp_path)


def test_spoken_replies_setting_is_validated():
    Settings(spoken_replies="always").validate()
    with pytest.raises(ConfigError):
        Settings(spoken_replies="sometimes").validate()


# ----- through the Telegram bot -----


@pytest.fixture
def speaking(monkeypatch):
    """Pretend speech synthesis works, and record what would be sent."""
    spoken = []

    async def fake_synthesize(text, voice, work_dir):
        spoken.append(text)
        return b"M4A"

    monkeypatch.setattr(speech, "tts_available", lambda: True)
    monkeypatch.setattr(speech, "synthesize", fake_synthesize)
    return spoken


async def test_voice_note_is_transcribed_answered_and_spoken(tmp_path, speaking):
    bot, fake, _ = make(tmp_path, "Sure thing")
    fake.files["voice1"] = make_ogg(0.5)
    await bot.handle_update(voice_update())
    # 1st model call hears the audio, 2nd answers the transcript
    stt, chat = fake.nim_requests[0], fake.nim_requests[1]
    assert stt["model"] == Settings().stt_model
    assert stt["messages"][0]["content"][1]["type"] == "input_audio"
    assert chat["messages"][-1] == {"role": "user", "content": "Sure thing"}
    texts = [p["text"] for p in fake.sent("sendMessage")]
    assert texts[0] == "🎤 <i>Sure thing</i>"  # transcript shown first
    assert len(fake.sent("sendVoice")) == 1 and speaking == ["Sure thing"]
    assert fake.sent("sendChatAction")[-1]["action"] == "record_voice"
    stored = bot.memory.history(OWNER, 10, 10_000)
    assert stored[0].content == "[voice] Sure thing"


async def test_text_message_is_not_spoken_in_auto_mode(tmp_path, speaking):
    bot, fake, _ = make(tmp_path)
    await bot.handle_update(msg(OWNER, text="hello"))
    assert fake.sent("sendVoice") == [] and speaking == []


async def test_always_mode_speaks_text_replies_and_never_mode_does_not(tmp_path, speaking):
    bot, fake, _ = make(tmp_path, settings=Settings(spoken_replies="always"))
    await bot.handle_update(msg(OWNER, text="hello"))
    assert len(fake.sent("sendVoice")) == 1

    bot2, fake2, _ = make(tmp_path, settings=Settings(spoken_replies="never"))
    fake2.files["voice1"] = make_ogg(0.5)
    await bot2.handle_update(voice_update())
    assert fake2.sent("sendVoice") == []
    assert fake2.sent("sendMessage")  # text still arrives


async def test_voice_synthesis_failure_does_not_lose_the_text_answer(tmp_path, monkeypatch):
    async def boom(*a, **k):
        raise speech.AudioError("Speech synthesis failed.")

    monkeypatch.setattr(speech, "tts_available", lambda: True)
    monkeypatch.setattr(speech, "synthesize", boom)
    bot, fake, _ = make(tmp_path, "answer text")
    fake.files["voice1"] = make_ogg(0.5)
    await bot.handle_update(voice_update())
    assert fake.sent("sendVoice") == []
    last = (fake.sent("editMessageText") or fake.sent("sendMessage"))[-1]["text"]
    assert last == "answer text"


async def test_long_voice_note_is_refused_before_download(tmp_path):
    bot, fake, _ = make(tmp_path)
    await bot.handle_update(voice_update(duration=9999))
    assert "too long" in fake.sent("sendMessage")[-1]["text"]
    assert not [c for c in fake.calls if c[0] in ("getFile", "download")]
    assert fake.nim_requests == []


async def test_oversized_voice_file_is_refused(tmp_path):
    bot, fake, _ = make(tmp_path, settings=Settings(max_voice_bytes=100))
    await bot.handle_update(voice_update(size=5000))
    assert "too long" in fake.sent("sendMessage")[-1]["text"]
    assert fake.nim_requests == []


async def test_unreadable_audio_gets_a_friendly_message(tmp_path):
    bot, fake, _ = make(tmp_path)
    fake.files["voice1"] = b"not an ogg file" * 100
    await bot.handle_update(voice_update())
    assert "could not read" in fake.sent("sendMessage")[-1]["text"]
    assert fake.nim_requests == []
    assert "voice_rejected" in [e["kind"] for e in bot.audit.recent()]


async def test_transcription_failure_is_reported_without_the_key(tmp_path):
    bot, fake, _ = make(tmp_path, nim_status=403)
    fake.files["voice1"] = make_ogg(0.5)
    await bot.handle_update(voice_update())
    text = fake.sent("sendMessage")[-1]["text"]
    assert "could not understand" in text and "nvapi" not in text


async def test_unapproved_sender_cannot_trigger_voice_processing(tmp_path):
    bot, fake, _ = make(tmp_path)
    update = voice_update()
    update["message"]["from"]["id"] = update["message"]["chat"]["id"] = 999
    await bot.handle_update(update)
    assert fake.calls == [] and fake.nim_requests == []


async def test_audit_records_voice_sizes_but_never_the_transcript(tmp_path, speaking):
    bot, fake, _ = make(tmp_path, "private reply words")
    fake.files["voice1"] = make_ogg(0.5)
    await bot.handle_update(voice_update())
    dump = json.dumps(bot.audit.recent(50))
    assert "private reply words" not in dump
    kinds = {e["kind"] for e in bot.audit.recent(50)}
    assert {"voice_in", "voice_out", "reply"} <= kinds
