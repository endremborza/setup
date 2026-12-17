"""Speech heard whole, shared by `dienpy scribe` and `hyppy phone`: the audio formats, the one
diarized call over a file, the roster that names its voices, and the lines a transcript reads as."""

import contextlib
import dataclasses
import datetime
import itertools
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

import moac

from dienpy.constants import VOICES_DIR

# mono s16le at the rate Whisper works at
RATE = 16_000
WIDTH = 2
OPUS_BITRATE = "32k"
# the wall-clock time in a recording's, its files' and a session's name
STAMP = "%Y-%m-%d_%H%M%S"
TRACK_SUFFIX = ".flac"
# seconds the call over a whole file may take
TIMEOUT = 3600


def track_file(label: str) -> str:
    """The name of a recording track's files: its label, then STAMP for the wall-clock time
    of the file's first sample, as strftime fills it in."""
    return f"{label}-{STAMP}{TRACK_SUFFIX}"


def track_of(path: Path) -> tuple[str, datetime.datetime] | None:
    """The label and start time in a name `track_file` made, else None."""
    if path.suffix != TRACK_SUFFIX:
        return None
    stem = path.stem
    for cut in (n for n, c in enumerate(stem) if c == "-"):
        with contextlib.suppress(ValueError):
            return stem[:cut], datetime.datetime.strptime(stem[cut + 1 :], STAMP)
    return None


def clock(seconds: float) -> str:
    """An offset into a transcript, h:mm:ss."""
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def pcm(path: Path, *cut: str) -> bytes:
    """A file's audio as PCM at RATE; `cut` holds ffmpeg's input options (-ss, -to)."""
    return subprocess.run(
        [
            *("ffmpeg", "-nostdin", "-loglevel", "error", *cut, "-i", str(path)),
            *("-f", "s16le", "-ac", "1", "-ar", str(RATE), "pipe:1"),
        ],
        capture_output=True,
        check=True,
    ).stdout


def opus(source: Sequence[str], out: Path) -> None:
    """The audio of ffmpeg's inputs `source` as one mono opus file."""
    subprocess.run(
        [
            *("ffmpeg", "-nostdin", "-loglevel", "error", "-y", *source),
            *("-ac", "1", "-ar", str(RATE), "-c:a", "libopus", "-b:a", OPUS_BITRATE),
            *("-f", "ogg", str(out)),
        ],
        check=True,
    )


def backend(tool: str, profile: str) -> moac.Speech:
    """The speech profile given, else the one bound to `tool`."""
    resolved = moac.resolve(tool, moac.Need(audio=True), profile=profile)
    assert isinstance(resolved, moac.Speech)
    return resolved


def roster(voices: Path = VOICES_DIR) -> list[Path]:
    """A roster's clips, `<name>/<clip>.wav`, in name order."""
    return sorted(voices.glob("*/*.wav"))


def hear(
    speech: moac.Speech,
    audio: Path,
    clips: Sequence[Path],
    *,
    language: str = "",
    prompt: str = "",
) -> list[dict]:
    """A file's speech as {start, end, text, speaker}, diarized in one call so a voice keeps
    its name or letter throughout, the name being that of the roster clip it matches."""
    heard = moac.transcribe(
        dataclasses.replace(speech, timeout=TIMEOUT),
        audio.read_bytes(),
        filename=audio.name,
        language=language,
        prompt=prompt,
        diarize=True,
        speakers=[(c.parent.name, c) for c in clips],
    )
    said = [dataclasses.asdict(s) for s in heard.segments if s.text]
    voices = ", ".join(sorted({s["speaker"] for s in said})) or "none"
    print(
        f"{audio.stem}: heard in {heard.usage.seconds:.0f} s, voices: {voices}",
        file=sys.stderr,
    )
    return said


def turns(segments: Iterable[dict]) -> list[tuple[str, list[dict]]]:
    """Each run of segments one voice spoke in a row, with that voice."""
    return [
        (who, list(said))
        for who, said in itertools.groupby(segments, key=lambda s: s["speaker"])
    ]


def lines(segments: Iterable[dict]) -> list[str]:
    """A transcript's lines, one a turn: `[h:mm:ss] <voice>: <text>`."""
    return [
        f"[{clock(said[0]['start'])}] {who}: {' '.join(s['text'] for s in said)}"
        for who, said in turns(segments)
    ]
