"""Tests for skipping projects with unavailable assets (p183_0002_d081 / p183_0002_d081x)."""
import json
import os
import re
import subprocess
import sys
import textwrap

import pytest
from PIL import Image

from utils.config import CoreConfig
from utils.log import log_file_name
from utils.unavailable_assets import project_of, unavailable_projects, split_unavailable, report_unavailable

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIMESTAMP = r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}"
BASE, X = "p183_0002_d081", "p183_0002_d081x"
LONE_X = "p183_0005_d002x"            # x copy without a public copy
NORMAL = "p155_0035_0001_d001"
LOG_NAME = "unavailable_assets_projects"


def image(path, size=(200, 100)):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGB", size).save(path)


def make_input(folder):
    """Input folder as it arrives for OCR: each project in its own folder, pages named <project>-<page>."""
    for project, pages in ((BASE, 3), (X, 3), (LONE_X, 2), (NORMAL, 2)):
        for n in range(1, pages + 1):
            image(os.path.join(folder, "batch1", project, f"{project}-{n:04d}.jpg"))


def unavailable_log(logs_folder):
    names = [n for n in os.listdir(logs_folder) if n.startswith(LOG_NAME)]
    assert len(names) == 1, names
    assert re.fullmatch(rf"{LOG_NAME}_{TIMESTAMP}\.log", names[0])
    with open(os.path.join(logs_folder, names[0]), encoding="utf-8") as f:
        return f.read()


# ---------------------------------------------------------------- detection rules

def test_project_of():
    assert project_of("/in/batch/p183_0002_d081x-0001.jpg") == X
    assert project_of("p183_0002_d081-0012.TIF") == BASE
    assert project_of("no_page_number.jpg") is None


def test_pair_is_unavailable_under_name_without_x():
    paths = [f"{BASE}-0001.jpg", f"{X}-0001.jpg", f"{NORMAL}-0001.jpg"]
    assert unavailable_projects(paths) == {BASE: {BASE, X}}


def test_lone_x_copy_is_unavailable():
    assert unavailable_projects([f"{LONE_X}-0001.jpg"]) == {"p183_0005_d002": {LONE_X}}


def test_projects_without_x_are_not_affected():
    paths = [f"{BASE}-0001.jpg", f"{NORMAL}-0001.jpg", "p183_0002_d08-0001.jpg", "p183_0002_d0811-0001.jpg"]
    assert unavailable_projects(paths) == {}


def test_similar_names_are_not_caught():
    # p183_0002_d08 is a different project from p183_0002_d081x's public copy p183_0002_d081
    keep, skipped = split_unavailable([f"{X}-0001.jpg", "p183_0002_d08-0001.jpg", "p183_0002_d0811-0001.jpg"])
    assert keep == ["p183_0002_d08-0001.jpg", "p183_0002_d0811-0001.jpg"]
    assert skipped == {BASE: [f"{X}-0001.jpg"]}


def test_split_groups_every_file_of_both_copies():
    paths = [f"{BASE}-0001.jpg", f"{BASE}-0002.jpg", f"{X}-0001.jpg", f"{NORMAL}-0001.jpg"]
    keep, skipped = split_unavailable(paths)
    assert keep == [f"{NORMAL}-0001.jpg"]
    assert sorted(skipped[BASE]) == sorted(paths[:3])


# ---------------------------------------------------------------- log file

class Log:
    def __init__(self):
        self.messages = []

    def processing(self, message):
        self.messages.append(message)


def test_log_lists_project_names_once_one_per_line(tmp_path):
    keep, skipped = split_unavailable(
        [f"{BASE}-000{n}.jpg" for n in range(1, 4)] + [f"{X}-000{n}.jpg" for n in range(1, 4)] +
        [f"{LONE_X}-0001.jpg", f"{NORMAL}-0001.jpg"])
    log = Log()

    report_unavailable(skipped, log, str(tmp_path))

    assert unavailable_log(tmp_path) == f"{BASE}\np183_0005_d002\n"     # projects only, no pages, no "x"
    assert len(log.messages) == 2
    assert any(BASE in m and "6 file(s)" in m and X in m for m in log.messages)


def test_log_not_written_when_nothing_skipped(tmp_path):
    report_unavailable({}, Log(), str(tmp_path))
    assert os.listdir(tmp_path) == []


def test_log_merges_without_duplicates(tmp_path):
    report_unavailable({BASE: [f"{X}-0001.jpg"]}, Log(), str(tmp_path))
    report_unavailable({BASE: [f"{BASE}-0001.jpg"], "p183_0005_d002": [f"{LONE_X}-0001.jpg"]}, Log(), str(tmp_path))
    assert unavailable_log(tmp_path) == f"{BASE}\np183_0005_d002\n"


# ---------------------------------------------------------------- normal mode

@pytest.fixture
def real_config(monkeypatch, tmp_path):
    """The real config.py folders, in a temporary working folder."""
    run = tmp_path / "run"
    run.mkdir()
    monkeypatch.chdir(run)
    monkeypatch.setattr(CoreConfig, "_path_overrides", {"input_folder": str(tmp_path / "in"),
                                                        "output_folder": str(tmp_path / "out")})
    (tmp_path / "in").mkdir()
    (tmp_path / "out").mkdir()
    CoreConfig().verifyFolders()
    return CoreConfig.requiredFolders()


def test_copy_from_libnas_skips_unavailable_projects(real_config):
    from utils.libnas import LibNas
    make_input(real_config["input_folder"])

    LibNas().copy_from_libnas()

    copied = sorted(f for _, _, files in os.walk(real_config["local_input_folder"]) for f in files)
    assert copied == [f"{NORMAL}-0001.jpg", f"{NORMAL}-0002.jpg"]
    assert unavailable_log(real_config["logs_folder"]) == f"{BASE}\np183_0005_d002\n"
    # the input folder itself is untouched
    assert sum(len(f) for _, _, f in os.walk(real_config["input_folder"])) == 10


def test_normal_run_never_sends_unavailable_projects_to_textract(tmp_path):
    """A full run through main.py; Textract is replaced by a stub that records every file it receives."""
    in_, out, run = tmp_path / "in", tmp_path / "out", tmp_path / "run"
    make_input(str(in_))
    out.mkdir()
    run.mkdir()
    calls = tmp_path / "textract_calls.txt"
    runner = tmp_path / "runner.py"
    runner.write_text(textwrap.dedent(f"""
        import sys, runpy, boto3
        sys.path.insert(0, {REPO!r})
        import utils.client as client
        response = {{"Blocks": [{{"BlockType": "LINE", "Id": "L", "Text": "Hi", "Confidence": 99.0,
            "Geometry": {{"BoundingBox": {{"Left": 0.1, "Top": 0.1, "Width": 0.5, "Height": 0.02}}}},
            "Relationships": [{{"Type": "CHILD", "Ids": ["w"]}}]}},
            {{"BlockType": "WORD", "Id": "w", "Text": "Hi", "Confidence": 99.0,
            "Geometry": {{"BoundingBox": {{"Left": 0.1, "Top": 0.1, "Width": 0.05, "Height": 0.02}}}}}}]}}
        original = client.TextractOCR.extract_from_image
        def recording(self, input_file, *args):
            with open({str(calls)!r}, "a") as f:
                f.write(input_file + "\\n")
            return original(self, input_file, *args)
        client.TextractOCR.extract_from_image = recording
        class Stub:
            def detect_document_text(self, Document):
                return response
        boto3.client = lambda *a, **k: Stub()
        sys.argv = [{os.path.join(REPO, "main.py")!r}, "--input", {str(in_)!r}, "--output", {str(out)!r}]
        runpy.run_path(sys.argv[0], run_name="__main__")
    """))

    result = subprocess.run([sys.executable, str(runner)], cwd=run, capture_output=True, text=True, timeout=120)

    assert result.returncode == 0, result.stderr[-2000:]
    sent = sorted(os.path.basename(l) for l in calls.read_text().split())
    assert sent == [f"{NORMAL}-0001.jpg", f"{NORMAL}-0002.jpg"]
    assert sorted(os.listdir(out)) == [NORMAL]
    assert unavailable_log(run / "logs") == f"{BASE}\np183_0005_d002\n"
    processing = [n for n in os.listdir(run / "logs") if n.startswith("processing_")][0]
    text = (run / "logs" / processing).read_text(encoding="utf-8")
    assert f"Skipped project {BASE}: unavailable assets" in text
    assert "Skipped project p183_0005_d002: unavailable assets" in text


# ---------------------------------------------------------------- update mode

def test_update_mode_skips_unavailable_projects(real_config, tmp_path):
    from utils.update import ProjectUpdater

    class NoOCR:
        def select_image(self, folder):
            raise AssertionError("nothing should be OCRed")

    out = real_config["output_folder"]
    for project in (BASE, X):                       # even if such projects exist in the output
        os.makedirs(os.path.join(out, project, "json"))
    new = real_config["input_folder"]
    for project in (BASE, X, LONE_X):
        image(os.path.join(new, f"{project}-0004.jpg"))

    report = ProjectUpdater(ocr=NoOCR(), delete_processed=True).run_update()

    assert sorted(report["unavailable"]) == [BASE, "p183_0005_d002"]
    assert report["unmatched"] == [] and report["projects"] == {} and report["deleted"] == []
    assert len(os.listdir(new)) == 3                # left in the input folder, even with --delete-processed
    assert unavailable_log(real_config["logs_folder"]) == f"{BASE}\np183_0005_d002\n"


def test_update_dry_run_reports_but_writes_no_list(real_config, capsys):
    from utils.update import ProjectUpdater
    image(os.path.join(real_config["input_folder"], f"{X}-0001.jpg"))

    report = ProjectUpdater(dry_run=True).run_update()

    assert list(report["unavailable"]) == [BASE]
    assert "Unavailable assets, would not be sent to Textract" in capsys.readouterr().out
    assert not any(n.startswith(LOG_NAME) for n in os.listdir(real_config["logs_folder"]))


def test_update_mode_still_processes_normal_pages(real_config):
    """Normal pages next to unavailable ones are still added."""
    from utils.update import ProjectUpdater
    import shutil

    class FakeOCR:
        def select_image(self, folder):
            for root, _, files in os.walk(folder):
                for f in files:
                    project, stem = os.path.relpath(root, folder), os.path.splitext(f)[0]
                    for key, ext, content in (("json_sorter", ".json", json.dumps({"Blocks": []})),
                                              ("text_sorter", ".txt", "x")):
                        d = os.path.join(real_config[key], project)
                        os.makedirs(d, exist_ok=True)
                        with open(os.path.join(d, stem + ext), "w") as fh:
                            fh.write(content)
                    d = os.path.join(real_config["images_sorter"], project)
                    os.makedirs(d, exist_ok=True)
                    shutil.move(os.path.join(root, f), d)

    out = real_config["output_folder"]
    os.makedirs(os.path.join(out, NORMAL, "json"))
    image(os.path.join(real_config["input_folder"], f"{NORMAL}-0001.jpg"))
    image(os.path.join(real_config["input_folder"], f"{X}-0001.jpg"))

    report = ProjectUpdater(ocr=FakeOCR()).run_update()

    assert report["projects"][NORMAL]["added"] == [f"{NORMAL}-0001"]
    assert list(report["unavailable"]) == [BASE]
