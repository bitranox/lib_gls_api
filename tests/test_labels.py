"""Saving labels: names, no overwriting, nothing half done."""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING

import pytest

from lib_gls_api import CreatedShipment, PrintedDocument, ProofOfDelivery, clean_text, save_document, save_labels

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.os_agnostic

PDF = b"%PDF-1.4 sample"
PNG = b"\x89PNG\r\n\x1a\nsample"
ZPL = b"\r\n ^XA^XZ"
EPL = b"~JR"


def _created(*files: bytes, track_id: str = "ABCD1234") -> CreatedShipment:
    documents = [{"Data": base64.b64encode(data).decode(), "LabelFormat": "PDF"} for data in files]
    return CreatedShipment.model_validate({"ParcelData": [{"TrackID": track_id}], "PrintData": documents})


def test_each_file_gets_a_number_and_the_suffix_of_its_content(tmp_path: Path) -> None:
    paths = save_labels(_created(PDF, PNG, ZPL, EPL, b"what"), tmp_path / "new" / "labels")

    assert [path.name for path in paths] == ["ABCD1234-1.pdf", "ABCD1234-2.png", "ABCD1234-3.zpl", "ABCD1234-4.zpl", "ABCD1234-5.bin"]
    assert [path.read_bytes() for path in paths] == [PDF, PNG, ZPL, EPL, b"what"]
    assert sorted(path.name for path in (tmp_path / "new" / "labels").iterdir()) == sorted(path.name for path in paths)


def test_one_existing_target_stops_everything(tmp_path: Path) -> None:
    (tmp_path / "order-2.pdf").write_bytes(b"old")

    with pytest.raises(FileExistsError, match=r"order-2\.pdf"):
        save_labels(_created(PDF, PDF), str(tmp_path), stem="order")

    assert [path.name for path in tmp_path.iterdir()] == ["order-2.pdf"]
    save_labels(_created(PDF, PDF), tmp_path, stem="order", overwrite=True)
    assert (tmp_path / "order-2.pdf").read_bytes() == PDF


@pytest.mark.parametrize("stem", ["", "../x", "a/b", "a\\b", "a.b", "a\n", "x" * 101, chr(0xE4)])
def test_a_stem_that_is_no_plain_name_is_refused(stem: str, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="stem"):
        save_labels(_created(PDF), tmp_path / "labels", stem=stem)

    assert not (tmp_path / "labels").exists()


def test_a_track_id_from_outside_never_leaves_the_directory(tmp_path: Path) -> None:
    (path,) = save_labels(_created(PDF, track_id="../../A:B"), tmp_path)

    assert path == tmp_path / "______A_B-1.pdf"


def test_a_shipment_without_files_writes_nothing(tmp_path: Path) -> None:
    assert save_labels(_created(), tmp_path / "labels") == ()
    assert not (tmp_path / "labels").exists()


def test_a_document_goes_where_it_is_told(tmp_path: Path) -> None:
    target = tmp_path / "proof" / "any name.pdf"

    assert save_document(ProofOfDelivery(data=PDF), target) == target
    assert target.read_bytes() == PDF
    with pytest.raises(FileExistsError):
        save_document(PrintedDocument(data=PNG), str(target))
    save_document(PrintedDocument(data=PNG), str(target), overwrite=True)
    assert target.read_bytes() == PNG


def test_clean_text_is_public() -> None:
    assert clean_text("Example, Erika") == "Example Erika"
