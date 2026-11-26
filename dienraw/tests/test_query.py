"""A query's data and the sentence made from it."""

import json

import pytest

from dienraw.query import Query, show

CO2 = {
    "co2": Query(
        "CO2 per room",
        lambda: {"living": 633, "bedroom": 538},
        "CO2 is {living} ppm in the living room, {bedroom} in the bedroom.",
    )
}


def test_the_sentence_is_the_template_over_the_data() -> None:
    answer = CO2["co2"].answer()
    assert answer.data == {"living": 633, "bedroom": 538}
    assert answer.sentence == "CO2 is 633 ppm in the living room, 538 in the bedroom."


def test_show_prints_the_sentence_or_the_data(
    capsys: pytest.CaptureFixture[str],
) -> None:
    show(CO2, "co2")
    show(CO2, "co2", as_json=True)
    sentence, data = capsys.readouterr().out.splitlines()
    assert sentence.startswith("CO2 is 633")
    assert json.loads(data) == {"living": 633, "bedroom": 538}


def test_an_unknown_query_is_refused() -> None:
    with pytest.raises(SystemExit, match="known: co2"):
        show(CO2, "co3")
