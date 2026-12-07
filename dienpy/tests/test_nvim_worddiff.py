"""regroup's word diff over a unified-diff preview: no -/+ block makes it error, and it marks only the changed words of a block's lines."""

import itertools
import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from dienpy.constants import DIENCEPHALON_ROOT
from dienpy.nvim._shared import ARGS_ENV, run_headless

_PREFIX = "WORDDIFF:"
# cases go through a file: an env var holding the sweep would exceed the kernel's per-string cap
_LUA = rf"""
local args = vim.json.decode(vim.env.{ARGS_ENV})
vim.opt.rtp:prepend(args.rtp)
local wd = require('regroup.worddiff')
local out = {{}}
for i, lines in ipairs(vim.json.decode(table.concat(vim.fn.readfile(args.cases), '\n'))) do
  local buf = vim.api.nvim_create_buf(false, true)
  vim.api.nvim_buf_set_lines(buf, 0, -1, false, lines)
  local ok, err = pcall(wd.highlight, buf)
  local marks = {{}}
  for _, m in ipairs(vim.api.nvim_buf_get_extmarks(buf, -1, 0, -1, {{ details = true }})) do
    table.insert(marks, {{ m[2], m[3], m[4].end_col, m[4].hl_group }})
  end
  out[i] = {{ err = not ok and tostring(err) or '', marks = marks }}
end
io.write('{_PREFIX}' .. vim.json.encode(out) .. '\n')
vim.cmd('qa!')
"""

HEADER = ["diff --git a/f b/f", "--- a/f", "+++ b/f", "@@ -1,2 +1,2 @@"]
NO_EOL = "\\ No newline at end of file"
HL = {"-": "DiffDelete", "+": "DiffAdd"}
BODIES = ("", "  ", "foo", "foo bar", "foo\tbaz", "(x);", "árvíz tűrő")


@dataclass(frozen=True)
class Mark:
    row: int
    col: int
    end: int
    hl: str


def _highlight(
    tmp_path: Path, buffers: list[list[str]]
) -> list[tuple[str, list[Mark]]]:
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps(buffers))
    rtp = DIENCEPHALON_ROOT / "dotfiles/.config/nvim"
    h = run_headless(
        _LUA, {"rtp": str(rtp), "cases": str(cases)}, _PREFIX, 60, flags=("--clean",)
    )
    assert h.data is not None, h.output
    return [(r["err"], [Mark(*m) for m in r["marks"]]) for r in h.data]


def _marked(lines: list[str], marks: list[Mark]) -> set[tuple[str, str]]:
    return {
        (lines[m.row][0], lines[m.row].encode()[m.col : m.end].decode()) for m in marks
    }


def _sides(n: int) -> list[tuple[str, ...]]:
    return [s for k in range(n + 1) for s in itertools.product(BODIES, repeat=k)]


def test_sweep_never_errors_and_marks_words_on_block_lines(tmp_path: Path) -> None:
    buffers = [
        HEADER
        + [" ctx"]
        + ["-" + b for b in dels]
        + [NO_EOL] * eol
        + ["+" + b for b in adds]
        + [NO_EOL] * eol
        for dels, adds in itertools.product(_sides(2), repeat=2)
        for eol in (0, 1)
    ]
    for lines, (err, marks) in zip(buffers, _highlight(tmp_path, buffers), strict=True):
        assert err == "", (lines, err)
        for m in marks:
            line = lines[m.row].encode()
            assert m.row >= len(HEADER), (lines, m)
            assert m.hl == HL[lines[m.row][0]], (lines, m)
            assert 1 <= m.col < m.end <= len(line), (lines, m)
            word = line[m.col : m.end]
            assert word == word.strip(), (lines, m)


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        (["-local x = 1", "+local x = 2"], {("-", "1"), ("+", "2")}),
        (["-local x = 1", NO_EOL, "+local x = 2", NO_EOL], {("-", "1"), ("+", "2")}),
        (
            ["-keep this b c here", "+keep this x y here"],
            {("-", "b c"), ("+", "x y")},
        ),
        (["-foo bar", "+foo   bar"], set()),
        (["-alpha beta", "+gamma delta"], set()),
        (["-", "+foo bar"], set()),
        (["-foo bar", "+"], set()),
    ],
    ids=[
        "word",
        "no-eol",
        "adjacent",
        "whitespace",
        "rewrite",
        "blank-del",
        "blank-add",
    ],
)
def test_marks(tmp_path: Path, block: list[str], expected: set) -> None:
    lines = HEADER + block
    ((err, marks),) = _highlight(tmp_path, [lines])
    assert err == ""
    assert _marked(lines, marks) == expected
