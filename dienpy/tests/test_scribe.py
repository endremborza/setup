from pathlib import Path

import numpy as np

from dienpy import scribe


def _track(label: str, *pieces: tuple[np.ndarray, float]) -> scribe.Track:
    return scribe.Track(
        label,
        tuple(scribe.Piece(Path(f"{label}.flac"), start, env) for env, start in pieces),
    )


def test_align_follows_audio_a_track_dropped():
    hz, lost = scribe.HZ, scribe.AHEAD / 4
    loud = np.random.default_rng(0).standard_normal(600 * hz).astype(np.float32)
    cut = 200
    heard = np.concatenate([loud[: cut * hz], loud[int((cut + lost) * hz) :]])
    reference = _track("room", (loud, 0.0))
    place = scribe.placer(
        scribe.align(_track("phone", (heard, 0.0)), scribe.timeline(reference))
    )
    assert abs(place(cut / 2) - cut / 2) < 1
    assert abs(place(cut * 2) - (cut * 2 + lost)) < 1


def test_dropped_is_wall_clock_the_files_leave_unfilled():
    second = np.zeros(scribe.HZ, dtype=np.float32)
    minute = np.tile(second, 60)
    track = _track("phone", (minute, 0.0), (minute, 90.0), (minute, 150.0))
    assert track.dropped == 30.0


def test_a_file_shorter_than_the_smoothing_has_an_envelope():
    for samples in (0, scribe.FRAME, scribe.RATE):
        pcm = np.ones(samples, dtype=np.int16)
        assert len(scribe.envelope(pcm)) == samples // scribe.FRAME


def test_a_files_short_tail_keeps_the_offset_before_it():
    hz, at = scribe.HZ, 100
    loud = np.random.default_rng(0).standard_normal(600 * hz).astype(np.float32)
    piece = loud[at * hz : (at + int(scribe.STEP)) * hz + 1]
    points = scribe.align(
        _track("phone", (piece, at)), scribe.timeline(_track("room", (loud, 0.0)))
    )
    assert all(abs(session - own - at) < 1 for own, session, _ in points)
