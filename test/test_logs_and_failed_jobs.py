"""Tests for timestamped log files and the dated failed_jobs folder."""
import json
import os
import re
import subprocess
import sys

import pytest
from PIL import Image

from utils import config
from utils.config import CoreConfig

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIMESTAMP = r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}"
PROJECT = "p155_0020_0001_0002_d001"


# ---------------------------------------------------------------- names

def test_run_date_and_timestamp_format():
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", config.RUN_DATE)
    assert re.fullmatch(TIMESTAMP, config.RUN_TIMESTAMP)
    assert config.RUN_TIMESTAMP.startswith(config.RUN_DATE + "_")


@pytest.mark.parametrize("name, base, ext", [
    ("processing.log", "processing", ".log"),
    ("avg_confidence_score.log", "avg_confidence_score", ".log"),
    ("failed_jobs_log.json", "failed_jobs_log", ".json"),
])
def test_log_file_name_puts_timestamp_before_extension(name, base, ext):
    from utils.log import log_file_name
    assert re.fullmatch(rf"{base}_{TIMESTAMP}{re.escape(ext)}", log_file_name(name))


def test_failed_jobs_folders_are_dated_and_outside_core_folders():
    folders = CoreConfig.requiredFolders()
    failed_jobs = folders["failed_jobs_folder"]
    assert failed_jobs == f"failed_jobs_{config.RUN_DATE}"
    # Same structure as before (alto/ and jpg/), now inside the dated folder
    assert folders["failed_folder"] == f"{failed_jobs}/alto"
    assert folders["failed_ocr_folder"] == f"{failed_jobs}/jpg"
    assert folders["low_confidence_folder"] == f"{failed_jobs}/jpg"
    for key in ("failed_folder", "failed_ocr_folder", "low_confidence_folder"):
        assert not folders[key].startswith(folders["core_folders"] + "/")
    assert "json_log_path" not in folders


# ---------------------------------------------------------------- writing

def test_every_log_file_is_timestamped(tmp_path):
    from utils.log import LogActivities
    log = LogActivities(str(tmp_path))
    log.confidence("page.jpg", 95.0)
    log.sorting("sorted")
    log.error("error")
    log.overwrite("overwritten")
    log.processing("processing")

    names = sorted(os.listdir(tmp_path))
    assert len(names) == 5
    for name in names:
        assert re.fullmatch(rf"[a-z_]+_{TIMESTAMP}\.log", name), name
    assert {n.rsplit("_", 2)[0] for n in names} == {"avg_confidence_score", "sorting", "errors", "overwrite", "processing"}


def test_failed_jobs_json_log_goes_to_logs(monkeypatch, tmp_path):
    folders = {"logs_folder": str(tmp_path / "logs"), "failed_jobs_folder": str(tmp_path / "failed_jobs")}
    monkeypatch.setattr(CoreConfig, "requiredFolders", staticmethod(lambda: folders))
    from utils.json_logger import JsonLogger
    from utils.log import log_file_name

    logger = JsonLogger()
    logger.log_error_as_json("Low confidence", "page-0001.jpg")
    logger.log_error_as_json("Low confidence", "page-0002.jpg")

    log_file = tmp_path / "logs" / log_file_name("failed_jobs_log.json")
    data = json.loads(log_file.read_text(encoding="utf-8"))
    assert data[config.RUN_DATE]["Low confidence"] == ["page-0001.jpg", "page-0002.jpg"]
    assert not (tmp_path / "failed_jobs").exists()


# ---------------------------------------------------------------- end-of-run cleanup

def test_cleanup_removes_empty_dated_failed_jobs_folder(monkeypatch, tmp_path):
    import main
    monkeypatch.chdir(tmp_path)              # the real config's folders are relative to the working folder
    monkeypatch.setattr(CoreConfig, "_path_overrides", {"input_folder": str(tmp_path / "in"),
                                                        "output_folder": str(tmp_path / "out")})
    CoreConfig().verifyFolders()
    folders = CoreConfig.requiredFolders()
    assert os.path.isdir(os.path.join(folders["failed_jobs_folder"], "jpg"))
    old_day = tmp_path / "failed_jobs_2000-01-01" / "jpg"
    old_day.mkdir(parents=True)              # an earlier day's folder is not touched

    main.remove_empty_local_folders()

    assert not os.path.exists(folders["failed_jobs_folder"])
    assert not os.path.exists(folders["core_folders"])
    assert old_day.exists()


# ---------------------------------------------------------------- a real failure, end to end

def test_low_confidence_page_goes_to_dated_failed_jobs(monkeypatch, tmp_path):
    """Update run through the real TextractOCR class with a low-confidence result."""
    import boto3
    from utils.update import ProjectUpdater

    run = tmp_path / "run"
    run.mkdir()
    monkeypatch.chdir(run)
    new, out = tmp_path / "new", tmp_path / "out"
    (out / PROJECT / "json").mkdir(parents=True)
    new.mkdir()
    Image.new("RGB", (200, 100)).save(new / f"{PROJECT}-0003.jpg")
    monkeypatch.setattr(CoreConfig, "_path_overrides", {"input_folder": str(new), "output_folder": str(out)})

    class LowConfidenceTextract:
        def detect_document_text(self, Document):
            word = {"BlockType": "WORD", "Id": "w0", "Text": "blurry", "Confidence": 5.0,
                    "Geometry": {"BoundingBox": {"Left": 0.1, "Top": 0.1, "Width": 0.1, "Height": 0.02}}}
            line = {"BlockType": "LINE", "Id": "L", "Text": "blurry", "Confidence": 5.0,
                    "Geometry": {"BoundingBox": {"Left": 0.1, "Top": 0.1, "Width": 0.5, "Height": 0.02}},
                    "Relationships": [{"Type": "CHILD", "Ids": ["w0"]}]}
            return {"Blocks": [line, word]}

    monkeypatch.setattr(boto3, "client", lambda *a, **k: LowConfidenceTextract())
    CoreConfig().verifyFolders()

    report = ProjectUpdater().run_update()

    failed_jobs = run / f"failed_jobs_{config.RUN_DATE}"
    assert report["failed"] == [str(new / f"{PROJECT}-0003.jpg")]
    assert (failed_jobs / "jpg" / f"{PROJECT}-0003.jpg").exists()
    assert not (run / "core_folders" / "failed_jobs").exists()

    json_logs = [n for n in os.listdir(run / "logs") if n.startswith("failed_jobs_log_")]
    assert len(json_logs) == 1 and re.fullmatch(rf"failed_jobs_log_{TIMESTAMP}\.json", json_logs[0])
    assert all(re.search(TIMESTAMP, n) for n in os.listdir(run / "logs"))


def test_command_line_run_leaves_only_timestamped_logs(tmp_path):
    out, new, run = tmp_path / "projects", tmp_path / "new", tmp_path / "run"
    (out / PROJECT / "json").mkdir(parents=True)
    new.mkdir()
    Image.new("RGB", (200, 100)).save(new / "p999_unknown-0001.jpg")
    run.mkdir()

    result = subprocess.run([sys.executable, os.path.join(REPO, "main.py"), "--update",
                             "--input", str(new), "--output", str(out)], cwd=run, capture_output=True, text=True)

    assert result.returncode == 0, result.stderr
    assert sorted(os.listdir(run)) == ["logs"]
    logs = os.listdir(run / "logs")
    assert logs and all(re.fullmatch(rf"[a-z_]+_{TIMESTAMP}\.(log|json)", n) for n in logs), logs
