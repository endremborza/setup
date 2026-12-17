"""Transcribe a recording: every track heard and diarized, lined up on one clock, a hearing per track."""

import dataclasses
import datetime
import itertools
import json
import sys
import tempfile
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

import moac
import numpy as np

from dienpy import _speech
from dienpy._speech import RATE, clock
from dienpy.constants import VOICES_DIR

TOOL = "scribe"
FRAME = 320
HZ = RATE // FRAME
SMOOTH = 2.0
WINDOW = 60.0
STEP = 30.0
BACK = 10.0
AHEAD = 180.0
SETTLE = 15.0
MIN_SCORE = 0.3
HEARINGS = "hearings"
TRACKS = "tracks.json"

type Points = list[tuple[float, float, float]]


@dataclasses.dataclass(frozen=True, eq=False)
class Piece:
    """One file of a track: where its name puts its first sample on the session clock, and
    its loudness envelope, HZ frames a second."""

    path: Path
    start: float
    envelope: np.ndarray

    @property
    def seconds(self) -> float:
        return len(self.envelope) / HZ


@dataclasses.dataclass(frozen=True, eq=False)
class Track:
    label: str
    pieces: tuple[Piece, ...]

    @property
    def seconds(self) -> float:
        return sum(p.seconds for p in self.pieces)

    @property
    def dropped(self) -> float:
        """Seconds of wall clock between its files' names that their audio does not fill:
        audio the capture lost without a gap of its own."""
        return sum(
            max(0.0, b.start - a.start - a.seconds)
            for a, b in itertools.pairwise(self.pieces)
        )


def envelope(pcm: np.ndarray) -> np.ndarray:
    """Log energy per FRAME with its SMOOTH-second moving average taken out, so two mics at
    different distances and gains rise and fall alike; a file shorter than SMOOTH averages
    over its whole length."""
    frames = pcm[: len(pcm) // FRAME * FRAME].reshape(-1, FRAME).astype(np.float32)
    energy = np.log1p(np.mean(frames * frames, axis=1)).astype(np.float32)
    if not (k := min(int(SMOOTH * HZ), len(energy))):
        return energy
    return (energy - np.convolve(energy, np.ones(k) / k, mode="same")).astype(
        np.float32
    )


def _tracks(recording: Path) -> tuple[datetime.datetime, list[Track]]:
    """The recording's files grouped by label, and the time of its earliest file."""
    files: defaultdict[str, list[tuple[datetime.datetime, Path]]] = defaultdict(list)
    for path in recording.iterdir():
        if track := _speech.track_of(path):
            label, stamp = track
            files[label].append((stamp, path))
    if not files:
        raise SystemExit(f"no {_speech.track_file('<label>')} files in {recording}")
    started = min(stamp for named in files.values() for stamp, _ in named)
    tracks = []
    for label, named in sorted(files.items()):
        print(f"{label}: reading {len(named)} files…", file=sys.stderr)
        pieces = (
            Piece(
                path,
                (stamp - started).total_seconds(),
                envelope(np.frombuffer(_speech.pcm(path), dtype=np.int16)),
            )
            for stamp, path in sorted(named)
        )
        tracks.append(Track(label, tuple(pieces)))
    return started, tracks


def timeline(track: Track) -> np.ndarray:
    """The track's envelope laid out on the session clock by its file names alone."""
    end = max(round(p.start * HZ) + len(p.envelope) for p in track.pieces)
    line = np.zeros(end, dtype=np.float32)
    for p in track.pieces:
        at = round(p.start * HZ)
        line[at : at + len(p.envelope)] = p.envelope
    return line


def _best(chunk: np.ndarray, line: np.ndarray, lo: int, hi: int) -> tuple[int, float]:
    """The frame in [lo, hi] where `chunk` sits best in `line` by normalized correlation,
    and that correlation."""
    lo, hi = max(lo, 0), min(hi, len(line) - len(chunk))
    if hi < lo:
        return lo, 0.0
    span = line[lo : hi + len(chunk)]
    dots = np.correlate(span, chunk, mode="valid")
    squares = np.concatenate(([0.0], np.cumsum(span.astype(np.float64) ** 2)))
    norms = np.sqrt(squares[len(chunk) :] - squares[: -len(chunk)]) * np.linalg.norm(
        chunk
    )
    scores = dots / np.maximum(norms, 1e-9)
    i = int(np.argmax(scores))
    return lo + i, float(scores[i])


def align(track: Track, line: np.ndarray) -> Points:
    """Where the track's own audio sits on the clock of `line`: (track second, session
    second, correlation) at the start of every STEP-second window. A file starts where its
    name puts it, within SETTLE seconds; from window to window the offset may fall back BACK
    seconds of jitter or move on AHEAD seconds of audio the track dropped. A window matching
    less than MIN_SCORE (silence, a sound one mic alone heard), or holding less than STEP
    seconds of audio (a file's tail, which matches almost anywhere), keeps the offset before
    it."""
    points: Points = []
    own = 0.0
    window = int(WINDOW * HZ)
    for piece in track.pieces:
        shift = piece.start
        for w in np.arange(0.0, piece.seconds, STEP):
            a = int(w * HZ)
            chunk = piece.envelope[a : a + window]
            back, ahead = (SETTLE, SETTLE) if w == 0 else (BACK, AHEAD)
            at, score = (
                _best(
                    chunk,
                    line,
                    round((shift - back + w) * HZ),
                    round((shift + ahead + w) * HZ),
                )
                if len(chunk) >= STEP * HZ
                else (0, 0.0)
            )
            if score >= MIN_SCORE:
                shift = at / HZ - w
            points.append((own + w, shift + w, score))
        own += piece.seconds
    return points


def placer(points: Points) -> Callable[[float], float]:
    """A track second on the session clock, by the offset of the window it falls in."""
    owns = np.array([p[0] for p in points])
    shifts = np.array([p[1] - p[0] for p in points])
    return lambda at: (
        at + float(shifts[max(int(np.searchsorted(owns, at, "right")) - 1, 0)])
    )


def _hear(
    track: Track, speech: moac.Speech, language: str, clips: list[Path]
) -> list[dict]:
    """The track's files joined into one, heard whole: each segment at its second of the
    track's audio."""
    with tempfile.TemporaryDirectory() as tmp:
        listing, audio = Path(tmp) / "files.txt", Path(tmp) / f"{track.label}.opus"
        listing.write_text("".join(f"file '{_quoted(p.path)}'\n" for p in track.pieces))
        _speech.opus(["-f", "concat", "-safe", "0", "-i", str(listing)], audio)
        said = _speech.hear(speech, audio, clips, language=language)
    return [
        {
            "at": s["start"],
            "length": s["end"] - s["start"],
            "speaker": s["speaker"],
            "text": s["text"],
        }
        for s in said
    ]


def _quoted(path: Path) -> str:
    """`path` inside a concat listing's single quotes, which take a quote as `'\\''`."""
    return str(path).replace("'", "'\\''")


def _write(out: Path, label: str, said: list[dict], points: Points) -> None:
    """hearings/<label>.json, each segment's `at` kept so a new alignment needs no new
    hearing, and hearings/<label>.txt, a line per turn at its session time."""
    place = placer(points)
    placed = sorted(
        ({**s, "start": round(place(s["at"]), 2)} for s in said),
        key=lambda s: s["start"],
    )
    folder = out / HEARINGS
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{label}.json").write_text(json.dumps(placed, ensure_ascii=False) + "\n")
    (folder / f"{label}.txt").write_text("\n".join(_speech.lines(placed)) + "\n")


def main(
    recording: str,
    out: str,
    *,
    language: str = "",
    voices: str = str(VOICES_DIR),
    profile: str = "",
    again: bool = False,
) -> None:
    """Hear every track of a recording, each on the session clock, its voices named or lettered.

    The track whose files leave the least wall clock unfilled sets the clock, seconds from
    the earliest file; every track is matched to it by loudness, which finds the audio a
    capture dropped without a gap. `out` gets tracks.json (where each track's audio sits on
    the clock, how much it dropped) and per track hearings/<label>.txt, a line per turn.

    Args:
        recording: a dir of track files, named as `_speech.track_file` names them, as `hyppy phone record` writes them.
        out: the dir to write into.
        language: the language spoken; empty: the model detects it.
        voices: a roster, dirs of clips `<name>/<clip>.wav`; a voice matching one is named, any other lettered; empty: every voice is.
        profile: the moac speech profile; empty: the one bound to `scribe`.
        again: hear tracks already heard again; otherwise they are only placed again.
    """
    target = Path(out).expanduser()
    started, tracks = _tracks(Path(recording).expanduser().resolve())
    reference = min(tracks, key=lambda t: (t.dropped, -t.seconds))
    line = timeline(reference)
    placed = {t.label: align(t, line) for t in tracks}
    for t in tracks:
        print(
            f"{t.label}: {clock(t.seconds)} of audio, {t.dropped:.0f} s dropped",
            file=sys.stderr,
        )
    saved = {t.label: target / HEARINGS / f"{t.label}.json" for t in tracks}
    todo = [t for t in tracks if again or not saved[t.label].exists()]
    for t in tracks:
        if t not in todo:
            _write(
                target, t.label, json.loads(saved[t.label].read_text()), placed[t.label]
            )
    if todo:
        speech = _speech.backend(TOOL, profile)
        clips = _speech.roster(Path(voices).expanduser()) if voices else []
        with moac.serving(speech.profile):
            for t in todo:
                _write(
                    target,
                    t.label,
                    _hear(t, speech, language, clips),
                    placed[t.label],
                )
    summary = {
        "started": started.isoformat(),
        "reference": reference.label,
        "tracks": {
            t.label: {
                "files": [p.path.name for p in t.pieces],
                "seconds": round(t.seconds, 1),
                "dropped": round(t.dropped, 1),
                "offsets": [
                    [round(a, 1), round(b, 1), round(c, 2)]
                    for a, b, c in placed[t.label]
                ],
            }
            for t in tracks
        },
    }
    (target / TRACKS).write_text(json.dumps(summary, indent=1) + "\n")
    print(f"hearings: {target / HEARINGS}", file=sys.stderr)
