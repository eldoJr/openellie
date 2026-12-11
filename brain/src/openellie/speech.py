"""Speech in and out.

Speech to text: the omni model accepts audio through the normal chat endpoint, so it
needs no extra key. Telegram voice notes (OGG/Opus) are first converted to 16 kHz WAV in
a separate process (see audio_worker.py).

Text to speech: NVIDIA's hosted API has no plain REST speech endpoint, so replies are
spoken with the macOS `say` command and converted to M4A with `afconvert`. Nothing
leaves the Mac for this step.
"""

from __future__ import annotations

import asyncio
import base64
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from .audio_worker import EXIT_REJECTED
from .nim import Message, NimClient, NimError

DECODE_TIMEOUT_S = 20
CPU_LIMIT_S = 15
SAY_TIMEOUT_S = 30
VOICE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ()._-]{0,39}")
TRANSCRIBE_PROMPT = "Transcribe this audio exactly. Reply with only the transcript."


class AudioError(Exception):
    """Audio problem with a message that is safe to show to the user."""


# ----- speech to text -----


def _limit_cpu() -> None:  # runs in the child process, before exec
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (CPU_LIMIT_S, CPU_LIMIT_S))


async def decode_to_wav(data: bytes, max_seconds: float) -> bytes:
    """Convert untrusted audio to 16 kHz mono WAV in a separate, time-limited process."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-P",  # do not put the working folder on the module path
        "-m",
        "openellie.audio_worker",
        str(max_seconds),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={"PATH": os.defpath},  # nothing from our environment, such as API keys
        cwd=tempfile.gettempdir(),
        preexec_fn=_limit_cpu,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(data), timeout=DECODE_TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise AudioError("Decoding that audio took too long.") from None
    if proc.returncode == EXIT_REJECTED:
        raise AudioError(err.decode("utf-8", "replace")[:200] or "I could not read that audio.")
    if proc.returncode != 0:
        raise AudioError("I could not read that audio file.")
    return out


async def transcribe(nim: NimClient, model: str, wav: bytes) -> str:
    """Return the transcript. Raises NimError if the model call fails."""
    audio = {"data": base64.b64encode(wav).decode("ascii"), "format": "wav"}
    message = Message(
        "user",
        [
            {"type": "text", "text": TRANSCRIBE_PROMPT},
            {"type": "input_audio", "input_audio": audio},
        ],
    )
    # The client's default turns thinking off, which is what makes transcription fast.
    parts = [
        d async for d in nim.stream_chat([message], model=model, temperature=0.0, max_tokens=800)
    ]
    text = "".join(parts).strip()
    if not text:
        raise NimError("the model returned no transcript", None)
    return text


# ----- text to speech -----


def tts_available() -> bool:
    return sys.platform == "darwin" and bool(shutil.which("say") and shutil.which("afconvert"))


def valid_voice(name: str) -> bool:
    """Empty means the system voice. Anything else must look like a plain voice name."""
    return name == "" or VOICE_NAME.fullmatch(name) is not None


_URL = re.compile(r"https?://\S+")
_MARKUP = re.compile(r"[*_`#>~|]+")
_SPEECH_COMMANDS = re.compile(r"\[\[.*?]]", re.DOTALL)


def speakable(text: str, max_chars: int) -> str:
    """Make reply text pleasant and safe to read aloud, and keep it short."""
    text = _SPEECH_COMMANDS.sub(" ", text).replace("[[", " ").replace("]]", " ")
    text = _URL.sub("a link", text)
    text = _MARKUP.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return (cut[: end + 1] if end > max_chars // 2 else cut).strip()


def _tool_env() -> dict[str, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "")}
    if "LANG" in os.environ:
        env["LANG"] = os.environ["LANG"]
    return env


async def _run(*args: str, stdin: bytes | None = None) -> None:
    proc = await asyncio.create_subprocess_exec(
        *args,
        env=_tool_env(),  # not ours: no keys or tokens for system tools either
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(proc.communicate(stdin), timeout=SAY_TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise AudioError("Speech synthesis took too long.") from None
    if proc.returncode != 0:
        raise AudioError("Speech synthesis failed.")


async def synthesize(text: str, voice: str, work_dir: Path) -> bytes:
    """Speak `text` and return M4A bytes. The text goes in on stdin, never on the command line."""
    if not tts_available():
        raise AudioError("Speech synthesis is not available on this machine.")
    if not valid_voice(voice):
        raise AudioError("The configured voice name is not valid.")
    work_dir.mkdir(parents=True, exist_ok=True)
    work_dir.chmod(0o700)
    with tempfile.TemporaryDirectory(dir=work_dir) as tmp:
        aiff, m4a = Path(tmp, "speech.aiff"), Path(tmp, "speech.m4a")
        say = ["say", *(["-v", voice] if voice else []), "-o", str(aiff), "-f", "-"]
        await _run(*say, stdin=text.encode("utf-8"))
        await _run("afconvert", "-f", "m4af", "-d", "aac", str(aiff), str(m4a))
        return await asyncio.to_thread(m4a.read_bytes)
