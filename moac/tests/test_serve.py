"""`serving`: a profile's unit up while blocks need it, started and stopped only when it was
down, and left up when `moac up` owns it."""

import pytest

import moac
from moac import _profiles, _serve, up


@pytest.fixture
def units(monkeypatch) -> list[str]:
    """The systemctl verbs run, against a unit that is up from a start to a stop."""
    _profiles.PATH.write_text(
        '[profile.ears]\nkind = "speech"\nurl = "http://localhost:9/v1/audio/transcriptions"\n'
        'model = "w"\nserve = "ears.service"\n'
    )
    run: list[str] = []
    monkeypatch.setattr(_serve, "active", lambda served: run[-1:] == ["start"])
    monkeypatch.setattr(_serve, "systemctl", lambda verb, served: run.append(verb))
    monkeypatch.setattr(_serve, "wait_ready", lambda name, spec, served: {})
    return run


def test_a_unit_that_was_down_is_up_for_the_block_and_stopped_after_it(units) -> None:
    with pytest.raises(KeyboardInterrupt), moac.serving("ears"):
        assert units == ["start"]
        raise KeyboardInterrupt
    assert units == ["start", "stop"]


def test_a_unit_already_up_is_left_up(units) -> None:
    units.append("start")
    with moac.serving("ears"):
        pass
    assert units == ["start"]


def test_the_last_block_to_end_stops_the_unit_whichever_started_it(units) -> None:
    first, second = moac.serving("ears"), moac.serving("ears")
    first.__enter__()
    second.__enter__()
    first.__exit__(None, None, None)
    assert units == ["start"]
    second.__exit__(None, None, None)
    assert units == ["start", "stop"]


def test_moac_up_inside_a_block_keeps_the_unit_up_after_it(units) -> None:
    with moac.serving("ears"):
        up.main("ears")
    assert units == ["start", "start"]
