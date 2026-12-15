"""Tests for moving failed items into the day's failed_jobs folder when a copy is already there."""
import os
import re

import pytest
from PIL import Image

from utils.config import CoreConfig
from utils.fileops import move_into


class Log:
    def __init__(self):
        self.messages = []

    def overwrite(self, message):
        self.messages.append(message)


def test_move_into_new(tmp_path):
    src = tmp_path / "a.jpg"
    src.write_text("new")
    dest = move_into(str(src), str(tmp_path / "failed" / "jpg"))
    assert open(dest).read() == "new" and not src.exists()


def test_move_into_replaces_file_and_logs(tmp_path):
    (tmp_path / "failed").mkdir()
    (tmp_path / "failed" / "a.jpg").write_text("old")
    src = tmp_path / "a.jpg"
    src.write_text("new")
    log = Log()

    move_into(str(src), str(tmp_path / "failed"), log)

    assert (tmp_path / "failed" / "a.jpg").read_text() == "new"
    assert len(log.messages) == 1 and "a.jpg" in log.messages[0]


def test_move_into_replaces_folder(tmp_path):
    old = tmp_path / "failed" / "batch"
    old.mkdir(parents=True)
    (old / "old.json").write_text("old")
    src = tmp_path / "batch"
    src.mkdir()
    (src / "new.json").write_text("new")

    move_into(str(src), str(tmp_path / "failed"))

    assert sorted(os.listdir(tmp_path / "failed" / "batch")) == ["new.json"]


def test_move_into_missing_source_keeps_earlier_copy(tmp_path):
    (tmp_path / "failed").mkdir()
    (tmp_path / "failed" / "a.jpg").write_text("old")
    with pytest.raises(FileNotFoundError):
        move_into(str(tmp_path / "a.jpg"), str(tmp_path / "failed"))
    assert (tmp_path / "failed" / "a.jpg").read_text() == "old"


def test_same_image_failing_twice_on_the_same_day(monkeypatch, tmp_path):
    """Real TextractOCR, low confidence twice for the same image: no crash, latest copy kept."""
    import boto3
    from utils.client import TextractOCR

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(CoreConfig, "_path_overrides", {"input_folder": str(tmp_path / "in"),
                                                        "output_folder": str(tmp_path / "out")})

    class LowConfidence:
        def detect_document_text(self, Document):
            return {"Blocks": [{"BlockType": "LINE", "Id": "L", "Text": "x", "Confidence": 5.0,
                                "Geometry": {"BoundingBox": {"Left": 0, "Top": 0, "Width": 1, "Height": 1}}}]}

    monkeypatch.setattr(boto3, "client", lambda *a, **k: LowConfidence())
    CoreConfig().verifyFolders()
    folders = CoreConfig.requiredFolders()
    name = "p155_0020_0001_0002_d001-0001.jpg"

    for size in ((200, 100), (300, 150)):           # the same page fails twice, second scan is different
        batch = os.path.join(folders["local_input_folder"], "batch1")
        os.makedirs(batch, exist_ok=True)
        Image.new("RGB", size).save(os.path.join(batch, name))
        TextractOCR().select_image(folders["local_input_folder"])

    failed = os.path.join(folders["low_confidence_folder"], name)
    assert Image.open(failed).size == (300, 150)
    overwrite_logs = [n for n in os.listdir(folders["logs_folder"]) if n.startswith("overwrite_")]
    assert overwrite_logs
    assert name in open(os.path.join(folders["logs_folder"], overwrite_logs[0]), encoding="utf-8").read()


def test_same_batch_failing_alto_twice_on_the_same_day(monkeypatch, tmp_path):
    """A batch whose JSON and images don't match is moved to failed_jobs/alto twice: no crash."""
    import json
    from utils.alto import AltoGenerator

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(CoreConfig, "_path_overrides", {"input_folder": str(tmp_path / "in"),
                                                        "output_folder": str(tmp_path / "out")})
    CoreConfig().verifyFolders()
    folders = CoreConfig.requiredFolders()
    project = "p155_0020_0001_0002_d001"

    for attempt in (1, 2):
        for key, ext in (("json_folder", ".json"), ("text_folder", ".txt"), ("images_folder", ".jpg")):
            d = os.path.join(folders[key], "batch1", project)
            os.makedirs(d, exist_ok=True)
            pages = ["0001"] if key == "json_folder" else ["0001", "0002"]   # page 0002 has no JSON
            for page in pages:
                path = os.path.join(d, f"{project}-{page}{ext}")
                if ext == ".jpg":
                    Image.new("RGB", (200, 100)).save(path)
                else:
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(json.dumps({"Blocks": []}) if ext == ".json" else "x")
        with pytest.raises(ValueError, match="Mismatch"):
            AltoGenerator()

    failed_batch = os.path.join(folders["failed_folder"], "batch1")
    assert sorted(os.listdir(failed_batch)) == [project, f"{project}_image", f"{project}_text"]
