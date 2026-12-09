"""Tests for overwrite handling and output-folder cleanup."""
import os

import pytest

from utils.config import CoreConfig


def make_config(monkeypatch, tmp_path, overwrite=True, clean=True, output=None):
    folders = {
        "local_input_folder": str(tmp_path / "input"),
        "processed_folder": str(tmp_path / "core/success_alto"),
        "core_folders": str(tmp_path / "core"),
        "logs_folder": str(tmp_path / "logs"),
        "json_log_path": str(tmp_path / "failed_jobs"),
        "text_folder": str(tmp_path / "core/txt"),
        "json_folder": str(tmp_path / "core/json"),
        "images_folder": str(tmp_path / "core/images"),
        "json_sorter": str(tmp_path / "core/json_sorter"),
        "text_sorter": str(tmp_path / "core/text_sorter"),
        "failed_folder": str(tmp_path / "core/failed_jobs/alto"),
        "images_sorter": str(tmp_path / "core/images_sorter"),
        "failed_ocr_folder": str(tmp_path / "core/failed_jobs/jpg"),
        "low_confidence_folder": str(tmp_path / "core/failed_jobs/jpg"),
        "input_folder": str(tmp_path / "input_folder"),
        "output_folder": output or str(tmp_path / "out"),
    }
    values = dict(CoreConfig.requiredValues())
    values["overwrite_files"] = overwrite
    values["clean_output_folder"] = clean
    monkeypatch.setattr(CoreConfig, "requiredFolders", staticmethod(lambda: folders))
    monkeypatch.setattr(CoreConfig, "requiredValues", staticmethod(lambda: values))
    for p in folders.values():
        os.makedirs(p, exist_ok=True)
    return folders


def textract(monkeypatch):
    import boto3
    monkeypatch.setattr(boto3, "client", lambda *a, **k: object())
    from utils.client import TextractOCR
    return TextractOCR()


@pytest.mark.parametrize("overwrite", [True, False])
def test_move_image_when_target_exists(monkeypatch, tmp_path, overwrite):
    f = make_config(monkeypatch, tmp_path, overwrite=overwrite)
    monkeypatch.chdir(tmp_path)
    ocr = textract(monkeypatch)
    src = tmp_path / "input/book1/page1.jpg"
    src.parent.mkdir(parents=True)
    src.write_text("new")
    dest = tmp_path / "core/images_sorter/book1/page1.jpg"
    dest.parent.mkdir(parents=True)
    dest.write_text("old")

    ocr.move_extracted_images("book1", str(src))

    if overwrite:
        assert dest.read_text() == "new" and not src.exists()
    else:
        assert dest.read_text() == "old" and src.exists()
    assert "error" not in " ".join(os.listdir(f["logs_folder"]))


def test_move_image_new_target(monkeypatch, tmp_path):
    make_config(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    ocr = textract(monkeypatch)
    src = tmp_path / "input/book1/page1.jpg"
    src.parent.mkdir(parents=True)
    src.write_text("new")
    ocr.move_extracted_images("book1", str(src))
    assert (tmp_path / "core/images_sorter/book1/page1.jpg").read_text() == "new"


@pytest.mark.parametrize("overwrite", [True, False])
def test_merge_with_existing_file(monkeypatch, tmp_path, overwrite):
    f = make_config(monkeypatch, tmp_path, overwrite=overwrite)
    from utils.check import CheckEmptyFolder
    out = tmp_path / "out"
    (out / "book1").mkdir()
    (out / "book1/a.xml").write_text("old")
    (out / "batch/book1").mkdir(parents=True)
    (out / "batch/book1/a.xml").write_text("new")
    (out / "batch/book1/b.xml").write_text("b")

    CheckEmptyFolder().is_output_folder_structured()  # must not raise

    assert (out / "book1/b.xml").exists()
    assert (out / "book1/a.xml").read_text() == ("new" if overwrite else "old")
    assert (out / "batch").exists() is (not overwrite)  # skipped file stays behind


@pytest.mark.parametrize("clean", [True, False])
def test_cleanup_toggle(monkeypatch, tmp_path, clean):
    make_config(monkeypatch, tmp_path, clean=clean)
    from utils.check import CheckEmptyFolder
    out = tmp_path / "out"
    for d in ("json", "txt", "jpg", "book1"):
        (out / d).mkdir()
        (out / d / "x").write_text("x")
    CheckEmptyFolder().is_output_folder_structured()
    assert (out / "book1/x").exists()
    for d in ("json", "txt", "jpg"):
        assert (out / d).exists() is (not clean)


def test_cleanup_refuses_cwd(monkeypatch, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "json").mkdir()
    make_config(monkeypatch, tmp_path, output=str(work))
    monkeypatch.chdir(work)
    from utils.check import CheckEmptyFolder
    CheckEmptyFolder()._is_output_folder_clean_()
    assert (work / "json").exists()


def test_cleanup_ignores_unsafe_names(monkeypatch, tmp_path):
    make_config(monkeypatch, tmp_path)
    from utils.check import CheckEmptyFolder
    (tmp_path / "precious").mkdir()
    c = CheckEmptyFolder()
    c.output_cleanup_folders = ("../precious", "")
    c._is_output_folder_clean_()
    assert (tmp_path / "precious").exists() and (tmp_path / "out").exists()
