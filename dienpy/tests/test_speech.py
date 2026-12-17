import datetime
from pathlib import Path

from dienpy import _speech


def _said(start: float, speaker: str, text: str) -> dict:
    return {"start": start, "end": start + 1, "speaker": speaker, "text": text}


def test_a_line_is_a_turn_at_its_first_segments_offset() -> None:
    said = [_said(3599, "A", "jó"), _said(3601, "A", "estét"), _said(3605, "Márk", "!")]
    assert _speech.lines(said) == ["[0:59:59] A: jó estét", "[1:00:05] Márk: !"]


def test_a_track_files_name_gives_back_its_label_and_start() -> None:
    start = datetime.datetime(2026, 12, 2, 18, 52, 31)
    name = start.strftime(_speech.track_file("mic-2"))
    assert _speech.track_of(Path(name)) == ("mic-2", start)
    assert _speech.track_of(Path("mic-2.log")) is None
