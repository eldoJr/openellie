"""Decode an audio file to 16 kHz mono WAV. Runs as a separate short-lived process.

    python -m openellie.audio_worker <max_seconds>   (audio bytes on stdin, WAV on stdout)

Why a separate process: decoding untrusted audio uses a C library (libsndfile). A crash,
hang or memory blow-up there should never take down the assistant. The parent applies a
timeout and CPU limit. This is crash isolation, not a security sandbox.
"""

from __future__ import annotations

import io
import sys
import wave

import numpy as np
import soundfile as sf

TARGET_RATE = 16_000
EXIT_REJECTED = 3  # the audio was refused; stderr has a message that is safe to show


def to_mono_16k(samples: np.ndarray, rate: int) -> np.ndarray:
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    if rate == TARGET_RATE:
        return samples
    ratio = rate / TARGET_RATE
    width = round(ratio)
    if width > 1:  # crude low-pass before dropping samples, enough for speech recognition
        samples = np.convolve(samples, np.ones(width) / width, mode="same")
    count = int(len(samples) / ratio)
    return np.interp(np.arange(count) * ratio, np.arange(len(samples)), samples)


def convert(data: bytes, max_seconds: float) -> bytes:
    with sf.SoundFile(io.BytesIO(data)) as handle:
        seconds = handle.frames / handle.samplerate if handle.samplerate else 0
        if seconds <= 0:
            raise ValueError("that audio is empty")
        if seconds > max_seconds:
            raise ValueError(f"that voice note is too long (limit {max_seconds:g} seconds)")
        samples = handle.read(dtype="float32")
        rate = handle.samplerate
    pcm = np.clip(to_mono_16k(samples, rate), -1.0, 1.0)
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(TARGET_RATE)
        wav.writeframes((pcm * 32767).astype("<i2").tobytes())
    return out.getvalue()


def main() -> int:
    try:
        max_seconds = float(sys.argv[1])
        wav = convert(sys.stdin.buffer.read(), max_seconds)
    except ValueError as exc:
        sys.stderr.write(str(exc))
        return EXIT_REJECTED
    except (sf.LibsndfileError, RuntimeError, EOFError):
        sys.stderr.write("I could not read that audio file.")
        return EXIT_REJECTED
    sys.stdout.buffer.write(wav)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
