"""Tests for update mode (--update), rebuild mode (--rebuild) and the --input/--output arguments."""
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest
from PIL import Image

from utils.config import CoreConfig

NS = {"a": "http://www.loc.gov/standards/alto/ns-v3#"}
PROJECT = "p155_0020_0001_0002_d001"
OTHER = "p155_0035_0001_d001"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def textract_json(text):
    words = [{"BlockType": "WORD", "Id": f"w{i}", "Text": t, "Confidence": 99.0,
              "Geometry": {"BoundingBox": {"Left": 0.1 * (i + 1), "Top": 0.1, "Width": 0.05, "Height": 0.02}}}
             for i, t in enumerate(text.split())]
    line = {"BlockType": "LINE", "Id": "L0", "Text": text, "Confidence": 99.0,
            "Geometry": {"BoundingBox": {"Left": 0.1, "Top": 0.1, "Width": 0.5, "Height": 0.02}},
            "Relationships": [{"Type": "CHILD", "Ids": [w["Id"] for w in words]}]}
    return {"Blocks": [line] + words}


def make_image(path, size=(200, 100)):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGB", size).save(path)


def add_project_page(project_dir, page, text="old text", size=(200, 100)):
    name = f"{os.path.basename(project_dir)}-{page}"
    for sub in ("json", "txt", "jpg"):
        os.makedirs(os.path.join(project_dir, sub), exist_ok=True)
    with open(os.path.join(project_dir, "json", name + ".json"), "w", encoding="utf-8") as f:
        json.dump(textract_json(text), f)
    with open(os.path.join(project_dir, "txt", name + ".txt"), "w", encoding="utf-8") as f:
        f.write(text)
    make_image(os.path.join(project_dir, "jpg", name + ".jpg"), size)


class FakeOCR:
    """Does what TextractOCR.select_image does with the files, without calling AWS."""

    def __init__(self, folders, fail=(), text="new text"):
        self.folders, self.fail, self.text, self.calls = folders, set(fail), text, 0

    def select_image(self, input_folder):
        self.calls += 1
        for root, _, files in os.walk(input_folder):
            for filename in files:
                page = os.path.splitext(filename)[0]
                project = os.path.relpath(root, input_folder)
                src = os.path.join(root, filename)
                if page in self.fail:
                    shutil.move(src, self.folders["failed_ocr_folder"])
                    continue
                for key, ext, content in (("json_sorter", ".json", json.dumps(textract_json(self.text))),
                                          ("text_sorter", ".txt", self.text)):
                    d = os.path.join(self.folders[key], project)
                    os.makedirs(d, exist_ok=True)
                    with open(os.path.join(d, page + ext), "w", encoding="utf-8") as f:
                        f.write(content)
                d = os.path.join(self.folders["images_sorter"], project)
                os.makedirs(d, exist_ok=True)
                shutil.move(src, d)


class NoOCR:
    def select_image(self, input_folder):
        raise AssertionError("OCR must not run")


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Pipeline folders in tmp_path, plus an output folder holding two processed projects."""
    keys = ["local_input_folder", "processed_folder", "core_folders", "logs_folder", "failed_jobs_folder", "text_folder",
            "json_folder", "images_folder", "json_sorter", "text_sorter", "failed_folder", "images_sorter",
            "failed_ocr_folder", "low_confidence_folder"]
    folders = {k: str(tmp_path / "pipeline" / k) for k in keys}
    folders["input_folder"] = str(tmp_path / "new_pages")
    folders["output_folder"] = str(tmp_path / "output")
    values = dict(CoreConfig.requiredValues())
    monkeypatch.setattr(CoreConfig, "requiredFolders", staticmethod(lambda: folders))
    monkeypatch.setattr(CoreConfig, "requiredValues", staticmethod(lambda: values))
    for p in folders.values():
        os.makedirs(p, exist_ok=True)

    from utils.update import ProjectUpdater
    out = tmp_path / "output"
    for project, pages in ((PROJECT, ["0001", "0002", "0004"]), (OTHER, ["0001", "0002"])):
        for page in pages:
            add_project_page(str(out / project), page)
        updater = ProjectUpdater(ocr=NoOCR())
        updater.rebuild_xml(str(out / project), str(out / project / f"{project}.xml"))
        os.remove(str(out / project / f"{project}.xml.bak")) if os.path.exists(str(out / project / f"{project}.xml.bak")) else None
    return {"folders": folders, "values": values, "out": out, "new": tmp_path / "new_pages", "tmp": tmp_path}


def snapshot(folder):
    """{relative path: bytes} for every file under folder."""
    result = {}
    for root, _, files in os.walk(folder):
        for f in files:
            p = os.path.join(root, f)
            with open(p, "rb") as fh:
                result[os.path.relpath(p, folder)] = fh.read()
    return result


def page_ids(xml_file):
    return [p.get("ID") for p in ET.parse(xml_file).getroot().findall("a:Layout/a:Page", NS)]


def strings(xml_file, page_id):
    root = ET.parse(xml_file).getroot()
    page = [p for p in root.findall("a:Layout/a:Page", NS) if p.get("ID") == page_id][0]
    return [s.get("CONTENT") for s in page.iter(f"{{{NS['a']}}}String")]


# ---------------------------------------------------------------- update mode

def test_update_adds_and_replaces_pages_and_rebuilds_xml(env):
    from utils.update import ProjectUpdater
    make_image(str(env["new"] / f"{PROJECT}-0003.jpg"))          # new page
    make_image(str(env["new"] / f"{PROJECT}-0002.jpg"), (300, 150))  # reprocessed page
    other_before = snapshot(env["out"] / OTHER)
    input_before = snapshot(env["new"])

    report = ProjectUpdater(ocr=FakeOCR(env["folders"])).run_update()

    info = report["projects"][PROJECT]
    assert info["added"] == [f"{PROJECT}-0003"]
    assert info["replaced"] == [f"{PROJECT}-0002"]
    xml = env["out"] / PROJECT / f"{PROJECT}.xml"
    assert page_ids(xml) == [f"{PROJECT}-{n}" for n in ("0001", "0002", "0003", "0004")]
    assert strings(xml, f"{PROJECT}-0002") == ["new", "text"]       # replaced page uses the new OCR
    assert strings(xml, f"{PROJECT}-0001") == ["old", "text"]       # other pages unchanged
    assert (env["out"] / PROJECT / f"{PROJECT}.xml.bak").exists()   # previous XML kept
    for sub, ext in (("json", ".json"), ("txt", ".txt"), ("jpg", ".jpg")):
        assert (env["out"] / PROJECT / sub / f"{PROJECT}-0003{ext}").exists()
    assert Image.open(env["out"] / PROJECT / "jpg" / f"{PROJECT}-0002.jpg").size == (300, 150)
    assert info["missing"] == []

    assert snapshot(env["out"] / OTHER) == other_before   # other project not touched
    assert snapshot(env["new"]) == input_before           # input files are never moved or deleted
    assert snapshot(env["folders"]["local_input_folder"]) == {} # local working folders cleaned up
    assert snapshot(env["folders"]["json_sorter"]) == {}


def test_update_leaves_unmatched_files_and_reports_them(env):
    from utils.update import ProjectUpdater
    unmatched = [env["new"] / "p999_unknown-0001.jpg", env["new"] / "no_page_number.jpg"]
    for p in unmatched:
        make_image(str(p))
    ocr = FakeOCR(env["folders"])
    out_before = snapshot(env["out"])

    report = ProjectUpdater(ocr=ocr).run_update()

    assert sorted(report["unmatched"]) == sorted(str(p) for p in unmatched)
    assert all(p.exists() for p in unmatched)
    assert ocr.calls == 0                      # nothing to OCR, so Textract isn't called
    assert snapshot(env["out"]) == out_before


def test_failed_ocr_leaves_project_unchanged(env):
    from utils.update import ProjectUpdater
    make_image(str(env["new"] / f"{PROJECT}-0003.jpg"))
    before = snapshot(env["out"])

    report = ProjectUpdater(ocr=FakeOCR(env["folders"], fail={f"{PROJECT}-0003"})).run_update()

    assert report["failed"] == [str(env["new"] / f"{PROJECT}-0003.jpg")]
    assert report["projects"] == {}
    assert snapshot(env["out"]) == before


def test_dry_run_changes_nothing_and_runs_no_ocr(env, capsys):
    from utils.update import ProjectUpdater
    make_image(str(env["new"] / f"{PROJECT}-0003.jpg"))
    make_image(str(env["new"] / f"{PROJECT}-0001.jpg"))
    before = snapshot(env["tmp"])

    report = ProjectUpdater(ocr=NoOCR(), dry_run=True).run_update()

    assert report["projects"][PROJECT]["added"] == [f"{PROJECT}-0003"]
    assert report["projects"][PROJECT]["replaced"] == [f"{PROJECT}-0001"]
    after = {k: v for k, v in snapshot(env["tmp"]).items() if not k.startswith(os.path.join("pipeline", "logs_folder"))}
    before = {k: v for k, v in before.items() if not k.startswith(os.path.join("pipeline", "logs_folder"))}
    assert after == before
    assert "dry run" in capsys.readouterr().out


def test_local_copy_gives_the_same_result(env):
    from utils.update import ProjectUpdater
    make_image(str(env["new"] / f"{PROJECT}-0003.jpg"))

    report = ProjectUpdater(ocr=FakeOCR(env["folders"]), work_locally=True).run_update()

    assert report["projects"][PROJECT]["added"] == [f"{PROJECT}-0003"]
    xml = env["out"] / PROJECT / f"{PROJECT}.xml"
    assert page_ids(xml)[2] == f"{PROJECT}-0003"
    assert (env["out"] / PROJECT / "json" / f"{PROJECT}-0003.json").exists()
    assert (env["out"] / PROJECT / f"{PROJECT}.xml.bak").exists()
    assert not os.path.exists(os.path.join(env["folders"]["core_folders"], "update_work", PROJECT))


def test_replacing_image_with_other_extension_removes_old_image(env):
    from utils.update import ProjectUpdater
    make_image(str(env["new"] / f"{PROJECT}-0002.png"), (300, 150))

    ProjectUpdater(ocr=FakeOCR(env["folders"])).run_update()

    jpg_dir = env["out"] / PROJECT / "jpg"
    assert (jpg_dir / f"{PROJECT}-0002.png").exists()
    assert not (jpg_dir / f"{PROJECT}-0002.jpg").exists()
    root = ET.parse(env["out"] / PROJECT / f"{PROJECT}.xml").getroot()
    page = [p for p in root.findall("a:Layout/a:Page", NS) if p.get("ID") == f"{PROJECT}-0002"][0]
    assert page.get("WIDTH") == "300"


def test_failed_rebuild_keeps_existing_xml(env):
    from utils.update import ProjectUpdater
    xml = env["out"] / PROJECT / f"{PROJECT}.xml"
    xml_before = xml.read_bytes()
    os.remove(env["out"] / PROJECT / "jpg" / f"{PROJECT}-0004.jpg")   # page without an image
    make_image(str(env["new"] / f"{PROJECT}-0003.jpg"))

    report = ProjectUpdater(ocr=FakeOCR(env["folders"])).run_update()

    assert PROJECT in report["errors"]
    assert xml.read_bytes() == xml_before
    assert not os.path.exists(str(xml) + ".tmp")


def test_update_refuses_to_mix_with_leftover_files(env):
    from utils.update import ProjectUpdater
    make_image(str(env["new"] / f"{PROJECT}-0003.jpg"))
    make_image(os.path.join(env["folders"]["local_input_folder"], "leftover", "x-0001.jpg"))

    with pytest.raises(RuntimeError, match="local working folders"):
        ProjectUpdater(ocr=NoOCR()).run_update()


def test_duplicate_page_in_input_is_skipped(env):
    from utils.update import ProjectUpdater
    make_image(str(env["new"] / "a" / f"{PROJECT}-0003.jpg"))
    make_image(str(env["new"] / "b" / f"{PROJECT}-0003.jpg"))

    report = ProjectUpdater(ocr=FakeOCR(env["folders"])).run_update()

    assert report["projects"][PROJECT]["added"] == [f"{PROJECT}-0003"]
    assert report["duplicates"] == [str(env["new"] / "b" / f"{PROJECT}-0003.jpg")]


# ---------------------------------------------------------------- rebuild mode

def test_rebuild_rebuilds_every_project_and_warns_about_gaps(env):
    from utils.update import ProjectUpdater
    for project in (PROJECT, OTHER):
        (env["out"] / project / f"{project}.xml").write_text("<old/>")

    report = ProjectUpdater(ocr=NoOCR()).run_rebuild()

    assert set(report["projects"]) == {PROJECT, OTHER}
    assert report["projects"][PROJECT]["missing"] == ["0003"]
    assert report["projects"][OTHER]["missing"] == []
    assert page_ids(env["out"] / OTHER / f"{OTHER}.xml") == [f"{OTHER}-0001", f"{OTHER}-0002"]
    assert (env["out"] / OTHER / f"{OTHER}.xml.bak").read_text() == "<old/>"


def test_missing_page_numbers():
    from utils.update import ProjectUpdater
    names = [f"{PROJECT}-{n}" for n in ("0002", "0003", "0006")]
    assert ProjectUpdater.missing_page_numbers(names) == ["0001", "0004", "0005"]


# ---------------------------------------------------------------- command line

def test_path_overrides_and_config_fallback():
    config_folders = CoreConfig.requiredFolders()
    try:
        CoreConfig.set_path_overrides(input_path="/data/in", output_path=None)
        folders = CoreConfig.requiredFolders()
        assert folders["input_folder"] == os.path.abspath("/data/in")
        assert folders["output_folder"] == config_folders["output_folder"]
    finally:
        CoreConfig.set_path_overrides()
    assert CoreConfig.requiredFolders() == config_folders


def run_main(args, cwd):
    return subprocess.run([sys.executable, os.path.join(REPO, "main.py")] + args,
                          cwd=cwd, capture_output=True, text=True)


def test_command_line_rebuild_uses_output_argument(tmp_path):
    out = tmp_path / "projects"
    add_project_page(str(out / PROJECT), "0001")
    add_project_page(str(out / PROJECT), "0002")

    result = run_main(["--rebuild", "--output", str(out)], cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    assert page_ids(out / PROJECT / f"{PROJECT}.xml") == [f"{PROJECT}-0001", f"{PROJECT}-0002"]


def test_command_line_rejects_bad_combinations(tmp_path):
    assert "can only be used with" in run_main(["--dry-run"], cwd=tmp_path).stderr
    assert "unrecognized arguments: --work-locally" in run_main(["--update", "--work-locally"], cwd=tmp_path).stderr
    assert "does not exist" in run_main(["--update", "--output", str(tmp_path / "nope")], cwd=tmp_path).stderr
    assert "not allowed with" in run_main(["--update", "--rebuild"], cwd=tmp_path).stderr


def test_update_with_real_textract_class(env, monkeypatch):
    """Same as the first test, but through the real TextractOCR class; only the AWS call is replaced."""
    import boto3
    from utils.update import ProjectUpdater

    class FakeTextractClient:
        def detect_document_text(self, Document):
            return textract_json("from textract")

    monkeypatch.setattr(boto3, "client", lambda *a, **k: FakeTextractClient())
    monkeypatch.chdir(env["tmp"] / "pipeline")   # TextractOCR uses some paths relative to the working folder
    make_image(str(env["new"] / f"{PROJECT}-0003.jpg"))

    report = ProjectUpdater().run_update()

    assert report["projects"][PROJECT]["added"] == [f"{PROJECT}-0003"], report
    xml = env["out"] / PROJECT / f"{PROJECT}.xml"
    assert strings(xml, f"{PROJECT}-0003") == ["from", "textract"]
    assert (env["out"] / PROJECT / "txt" / f"{PROJECT}-0003.txt").read_text() == "from textract"


# ---------------------------------------------------------------- LibNAS detection

@pytest.mark.parametrize("path, expected", [
    (r"Z:\projects\0026_p155_miller_outputs_2026-12-02", True),
    ("z:/projects", True),
    (r"\\10.80.210.50\ocr\output", True),
    ("//10.80.210.50/ocr/output", True),
    ("smb://10.80.210.50/ocr", True),
    (r"D:\ocr_output", False),
    (r"C:\Users\me\Documents", False),
    (r"\\10.80.210.500\ocr", False),          # a different server
    (r"D:\backup_10.80.210.50\ocr", False),   # only part of a folder name
    ("/home/me/output", False),
])
def test_libnas_detection(env, path, expected):
    from utils.update import ProjectUpdater
    assert ProjectUpdater(ocr=NoOCR()).is_libnas(path) is expected


def test_local_copy_is_chosen_from_projects_path(env):
    from utils.update import ProjectUpdater
    assert ProjectUpdater(ocr=NoOCR()).work_locally is False                      # tmp folder: local
    assert ProjectUpdater(projects_folder=r"Z:\projects", ocr=NoOCR()).work_locally is True
    assert ProjectUpdater(projects_folder=r"\\10.80.210.50\ocr", ocr=NoOCR()).work_locally is True


def test_projects_on_libnas_are_updated_via_local_copy(env, monkeypatch):
    from utils.update import ProjectUpdater
    env["values"]["libnas_locations"] = (os.path.basename(str(env["out"])),)  # treat the test output folder as LibNAS
    make_image(str(env["new"] / f"{PROJECT}-0003.jpg"))
    copies = []
    real_copytree = shutil.copytree

    def recording_copytree(src, dst, *args, **kwargs):
        if os.path.dirname(str(src)) == str(env["out"]):   # record project-level copies, not their subfolders
            copies.append(str(src))
        return real_copytree(src, dst, *args, **kwargs)

    monkeypatch.setattr(shutil, "copytree", recording_copytree)

    updater = ProjectUpdater(ocr=FakeOCR(env["folders"]))
    report = updater.run_update()

    assert updater.work_locally is True
    assert copies == [str(env["out"] / PROJECT)]          # only the project being updated was copied
    assert report["projects"][PROJECT]["added"] == [f"{PROJECT}-0003"]
    assert page_ids(env["out"] / PROJECT / f"{PROJECT}.xml")[2] == f"{PROJECT}-0003"


# ---------------------------------------------------------------- --delete-processed

def test_delete_processed_removes_only_successful_images(env):
    from utils.update import ProjectUpdater
    ok = env["new"] / "batch" / f"{PROJECT}-0003.jpg"
    failed = env["new"] / "batch" / f"{PROJECT}-0005.jpg"
    unmatched = env["new"] / "p999_unknown-0001.jpg"
    duplicate = env["new"] / "zz" / f"{PROJECT}-0003.jpg"
    for p in (ok, failed, unmatched, duplicate):
        make_image(str(p))

    report = ProjectUpdater(ocr=FakeOCR(env["folders"], fail={f"{PROJECT}-0005"}),
                            delete_processed=True).run_update()

    assert report["deleted"] == [str(ok)]
    assert not ok.exists()
    assert failed.exists() and unmatched.exists() and duplicate.exists()
    assert (env["out"] / PROJECT / "jpg" / f"{PROJECT}-0003.jpg").exists()
    assert env["new"].exists()                       # the input folder itself is kept


def test_delete_processed_removes_empty_input_subfolders(env):
    from utils.update import ProjectUpdater
    make_image(str(env["new"] / "batch" / f"{PROJECT}-0003.jpg"))

    ProjectUpdater(ocr=FakeOCR(env["folders"]), delete_processed=True).run_update()

    assert not (env["new"] / "batch").exists()
    assert env["new"].exists()


def test_without_flag_nothing_is_deleted(env):
    from utils.update import ProjectUpdater
    make_image(str(env["new"] / f"{PROJECT}-0003.jpg"))

    report = ProjectUpdater(ocr=FakeOCR(env["folders"])).run_update()

    assert report["deleted"] == []
    assert (env["new"] / f"{PROJECT}-0003.jpg").exists()


def test_delete_processed_keeps_images_when_project_update_fails(env):
    from utils.update import ProjectUpdater
    os.remove(env["out"] / PROJECT / "jpg" / f"{PROJECT}-0004.jpg")   # makes the XML rebuild fail
    new = env["new"] / f"{PROJECT}-0003.jpg"
    make_image(str(new))

    report = ProjectUpdater(ocr=FakeOCR(env["folders"]), delete_processed=True).run_update()

    assert PROJECT in report["errors"]
    assert report["deleted"] == []
    assert new.exists()


def test_delete_processed_with_local_copy(env):
    from utils.update import ProjectUpdater
    new = env["new"] / f"{PROJECT}-0003.jpg"
    make_image(str(new))

    report = ProjectUpdater(ocr=FakeOCR(env["folders"]), work_locally=True, delete_processed=True).run_update()

    assert report["deleted"] == [str(new)] and not new.exists()
    assert (env["out"] / PROJECT / "jpg" / f"{PROJECT}-0003.jpg").exists()


def test_delete_processed_dry_run_deletes_nothing(env, capsys):
    from utils.update import ProjectUpdater
    new = env["new"] / f"{PROJECT}-0003.jpg"
    make_image(str(new))

    report = ProjectUpdater(ocr=NoOCR(), dry_run=True, delete_processed=True).run_update()

    assert report["deleted"] == [str(new)] and new.exists()
    assert "Would be deleted from input" in capsys.readouterr().out


@pytest.mark.parametrize("inside", ["projects_in_input", "input_in_projects", "same"])
def test_update_refuses_overlapping_folders(env, inside):
    from utils.update import ProjectUpdater
    out = str(env["out"])
    folders = {
        "projects_in_input": (str(env["tmp"]), out),
        "input_in_projects": (os.path.join(out, PROJECT, "jpg"), out),
        "same": (out, out),
    }[inside]
    before = snapshot(env["out"])

    with pytest.raises(ValueError, match="separate folders"):
        ProjectUpdater(input_folder=folders[0], projects_folder=folders[1], ocr=NoOCR(),
                       delete_processed=True).run_update()
    assert snapshot(env["out"]) == before


def test_command_line_delete_processed_needs_update(tmp_path):
    assert "can only be used with --update" in run_main(["--delete-processed"], cwd=tmp_path).stderr
    assert "can only be used with --update" in run_main(["--rebuild", "--delete-processed"], cwd=tmp_path).stderr


def test_command_line_update_with_delete_processed(tmp_path):
    """--update --delete-processed through main.py; no new images match, so no OCR is needed."""
    out, new = tmp_path / "projects", tmp_path / "new"
    add_project_page(str(out / PROJECT), "0001")
    make_image(str(new / "p999_unknown-0001.jpg"))

    result = run_main(["--update", "--delete-processed", "--input", str(new), "--output", str(out)], cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    assert (new / "p999_unknown-0001.jpg").exists()
    assert "No matching project, left in input" in result.stdout

    result = run_main(["--update", "--input", str(out / PROJECT), "--output", str(out)], cwd=tmp_path)
    assert result.returncode != 0 and "separate folders" in result.stderr


def test_delete_processed_removes_nested_emptied_folders(env):
    from utils.update import ProjectUpdater
    make_image(str(env["new"] / "batch" / "box1" / "scans" / f"{PROJECT}-0003.jpg"))
    make_image(str(env["new"] / "batch" / "box2" / f"{PROJECT}-0005.jpg"))      # fails OCR, stays

    ProjectUpdater(ocr=FakeOCR(env["folders"], fail={f"{PROJECT}-0005"}), delete_processed=True).run_update()

    assert not (env["new"] / "batch" / "box1").exists()                  # emptied, removed with its subfolder
    assert (env["new"] / "batch" / "box2" / f"{PROJECT}-0005.jpg").exists()
    assert (env["new"] / "batch").exists()                                # still holds box2


def test_delete_processed_treats_system_files_as_empty(env):
    from utils.update import ProjectUpdater
    folder = env["new"] / "batch"
    make_image(str(folder / f"{PROJECT}-0003.jpg"))
    (folder / "Thumbs.db").write_bytes(b"x")
    (folder / "desktop.ini").write_text("x")
    (folder / ".DS_Store").write_bytes(b"x")

    ProjectUpdater(ocr=FakeOCR(env["folders"]), delete_processed=True).run_update()

    assert not folder.exists()


def test_delete_processed_keeps_folders_with_other_files(env):
    from utils.update import ProjectUpdater
    folder = env["new"] / "batch"
    make_image(str(folder / f"{PROJECT}-0003.jpg"))
    (folder / "notes.txt").write_text("keep me")

    ProjectUpdater(ocr=FakeOCR(env["folders"]), delete_processed=True).run_update()

    assert (folder / "notes.txt").exists()


def test_delete_processed_leaves_unrelated_empty_folders(env):
    from utils.update import ProjectUpdater
    (env["new"] / "already_empty").mkdir(parents=True)
    make_image(str(env["new"] / "batch" / f"{PROJECT}-0003.jpg"))

    ProjectUpdater(ocr=FakeOCR(env["folders"]), delete_processed=True).run_update()

    assert not (env["new"] / "batch").exists()
    assert (env["new"] / "already_empty").exists()


# ---------------------------------------------------------------- local folders after a run

def leftover_dirs(folder):
    """Every folder under folder (not folder itself), as relative paths."""
    return sorted(os.path.relpath(os.path.join(r, d), folder) for r, ds, _ in os.walk(folder) for d in ds)


@pytest.mark.parametrize("mode", [["--update"], ["--update", "--dry-run"], ["--rebuild"], ["--rebuild", "--dry-run"]])
def test_no_empty_local_folders_left_after_update_or_rebuild(tmp_path, mode):
    out, new, run = tmp_path / "projects", tmp_path / "new", tmp_path / "run"
    add_project_page(str(out / PROJECT), "0001")
    make_image(str(new / "p999_unknown-0001.jpg"))
    run.mkdir()
    args = mode + (["--input", str(new)] if "--update" in mode else []) + ["--output", str(out)]

    result = run_main(args, cwd=run)

    assert result.returncode == 0, result.stderr
    assert leftover_dirs(run) == ["logs"]           # logs holds the log files; everything else was empty
    assert os.listdir(run / "logs")


def test_no_empty_local_folders_left_after_an_error(tmp_path):
    out, run = tmp_path / "projects", tmp_path / "run"
    add_project_page(str(out / PROJECT), "0001")
    run.mkdir()

    result = run_main(["--update", "--input", str(out / PROJECT), "--output", str(out)], cwd=run)

    assert result.returncode != 0
    assert leftover_dirs(run) == ["logs"]


def test_cleanup_keeps_folders_that_hold_files(env):
    import main
    # Use the real layout from config.py: working folders inside core_folders,
    # failed items in the dated failed_jobs folder next to it
    core, failed_jobs = env["folders"]["core_folders"], env["folders"]["failed_jobs_folder"]
    for key, parent, rel in (("json_sorter", core, "json_sorter"), ("text_sorter", core, "text_sorter"),
                             ("images_sorter", core, "images_sorter"),
                             ("failed_ocr_folder", failed_jobs, "jpg"), ("failed_folder", failed_jobs, "alto")):
        shutil.rmtree(env["folders"][key])
        env["folders"][key] = os.path.join(parent, rel)
        os.makedirs(env["folders"][key], exist_ok=True)
    failed = os.path.join(env["folders"]["failed_ocr_folder"], f"{PROJECT}-0005.jpg")
    make_image(failed)
    os.makedirs(os.path.join(env["folders"]["local_input_folder"], "empty", "nested"))

    main.remove_empty_local_folders()

    assert os.path.exists(failed)                                  # failed image kept
    assert not os.path.exists(env["folders"]["local_input_folder"])
    assert not os.path.exists(env["folders"]["json_sorter"])
    assert not os.path.exists(core)                                  # nothing failed is kept in core_folders now
    assert not os.path.exists(env["folders"]["failed_folder"])       # empty sibling of the kept folder
    assert os.path.exists(failed_jobs)                               # still holds the failed image
