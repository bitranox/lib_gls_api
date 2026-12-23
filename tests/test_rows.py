"""The scanner that reads a long JSON list row by row."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from lib_gls_api.models._base import AnswerFormatError
from lib_gls_api.models._rows import read_rows

if TYPE_CHECKING:
    from collections.abc import Iterable

pytestmark = pytest.mark.os_agnostic

ROWS: list[object] = [{"id": "1", "text": 'a "quoted\\" ] } , text', "list": [1, [2, {"x": "}"}]]}, {"id": chr(0xE4) + chr(0x1F4E6)}, 7, None, {}]
LIST = json.dumps({"More": [1, {"Shop": ["not these"]}], "Shop": ROWS, "After": {"a": "]"}}, ensure_ascii=False).encode()


def _rows(pieces: Iterable[bytes], *, most: int = 10_000) -> list[object]:
    return [json.loads(row) for row in read_rows(pieces, key="Shop", max_row_bytes=most)]


def test_the_rows_do_not_depend_on_where_the_pieces_are_cut() -> None:
    for cut in range(len(LIST) + 1):
        assert _rows([LIST[:cut], LIST[cut:]]) == ROWS, cut


def test_single_bytes_are_enough() -> None:
    assert _rows(LIST[index : index + 1] for index in range(len(LIST))) == ROWS


@pytest.mark.parametrize("text", [b' { "Shop" : [ ] } ', b'{"Shop": null}', b'{"SHOP": []}'], ids=repr)
def test_an_empty_list(text: bytes) -> None:
    assert _rows([text]) == []


def test_a_single_object_is_one_row() -> None:
    assert _rows([b'{"Shop": {"id": "1", "in": {"a": []}}}']) == [{"id": "1", "in": {"a": []}}]


def test_a_cut_list_raises_after_its_complete_rows_wherever_it_is_cut() -> None:
    text = json.dumps({"Shop": [{"a": "x]"}, {"b": 2}]}).encode()
    for cut in range(len(text)):
        seen: list[bytes] = []
        with pytest.raises(AnswerFormatError):
            seen.extend(read_rows([text[:cut]], key="Shop", max_row_bytes=100))


def test_the_rows_before_a_cut_are_handed_out() -> None:
    seen: list[bytes] = []
    with pytest.raises(AnswerFormatError, match="ends early"):
        for row in read_rows([b'{"Shop": [{"a": 1}, {"b": 2}'], key="Shop", max_row_bytes=100):
            seen.append(row)  # noqa: PERF402 - extend() would lose the rows when the generator raises

    assert seen == [b'{"a": 1}']


@pytest.mark.parametrize(
    "text",
    [
        b"",
        b"[]",
        b"<html>",
        b'{"Shop": [1,]}',
        b'{"Shop": [,1]}',
        b'{"Shop": [1}',
        b'{"Shop": [1]} more',
        b'{"Shop" [1]}',
        b'{"Shop": [1]]',
        b"null",
        b'{"Shop": [1],}',
        b"{}",
        b'{"Other": [1]}',
        b'{"Shop": "text"}',
        b'{"Shop": false}',
    ],
    ids=repr,
)
def test_what_is_no_such_list_raises(text: bytes) -> None:
    with pytest.raises(AnswerFormatError):
        _rows([text])


def test_a_row_may_have_the_maximum_and_no_more() -> None:
    row = b'{"a": "' + b"x" * 91 + b'"}'
    assert len(row) == 100

    assert len(_rows([b'{"Shop": [' + row + b"]}"], most=100)) == 1
    with pytest.raises(AnswerFormatError, match="larger than 99 bytes"):
        _rows([b'{"Shop": [' + row + b"]}"], most=99)


def test_a_row_without_an_end_is_refused_before_it_is_read_whole() -> None:
    taken = 0

    def endless() -> Iterable[bytes]:
        nonlocal taken
        yield b'{"Shop": ["'
        for _ in range(1000):
            taken += 1
            yield b"x" * 100

    with pytest.raises(AnswerFormatError, match="larger than 1000 bytes"):
        _rows(endless(), most=1000)
    assert taken < 20


def test_the_text_around_the_list_is_limited_too() -> None:
    with pytest.raises(AnswerFormatError, match="larger than"):
        _rows([b'{"Other": "' + b"x" * 2000 + b'", "Shop": []}'], most=1000)
