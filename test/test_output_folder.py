"""Tests for a --output folder that doesn't exist yet."""
import os
import subprocess
import sys
import textwrap

from PIL import Image

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT = "p155_0035_0001_d001"


def run_main(args, cwd, tmp_path, fake_textract=False):
    """Run main.py; with fake_textract, boto3's Textract client is replaced by a stub."""
    if not fake_textract:
        cmd = [sys.executable, os.path.join(REPO, "main.py")] + args
    else:
        runner = tmp_path / "runner.py"
        runner.write_text(textwrap.dedent(f"""
            import sys, runpy, boto3
            sys.path.insert(0, {REPO!r})
            response = {{"Blocks": [{{"BlockType": "LINE", "Id": "L", "Text": "Hi", "Confidence": 99.0,
                "Geometry": {{"BoundingBox": {{"Left": 0.1, "Top": 0.1, "Width": 0.5, "Height": 0.02}}}},
                "Relationships": [{{"Type": "CHILD", "Ids": ["w"]}}]}},
                {{"BlockType": "WORD", "Id": "w", "Text": "Hi", "Confidence": 99.0,
                "Geometry": {{"BoundingBox": {{"Left": 0.1, "Top": 0.1, "Width": 0.05, "Height": 0.02}}}}}}]}}
            class Stub:
                def detect_document_text(self, Document):
                    return response
            boto3.client = lambda *a, **k: Stub()
            sys.argv = [{os.path.join(REPO, "main.py")!r}] + {args!r}
            runpy.run_path(sys.argv[0], run_name="__main__")
        """))
        cmd = [sys.executable, str(runner)]
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=120)


def test_normal_run_creates_missing_output_folder(tmp_path):
    in_, run = tmp_path / "in" / "batch1", tmp_path / "run"
    in_.mkdir(parents=True)
    run.mkdir()
    for n in ("0001", "0002"):
        Image.new("RGB", (200, 100)).save(in_ / f"{PROJECT}-{n}.jpg")
    out = tmp_path / "results" / "2026-12-15"          # neither folder exists yet

    result = run_main(["--input", str(tmp_path / "in"), "--output", str(out)], run, tmp_path, fake_textract=True)

    assert result.returncode == 0, result.stderr[-2000:]
    assert f"Created folder: {out}" in result.stdout
    assert sorted(os.listdir(out)) == [PROJECT]
    assert (out / PROJECT / f"{PROJECT}.xml").exists()


def test_update_and_rebuild_still_require_existing_output(tmp_path):
    (tmp_path / "in").mkdir()
    missing = tmp_path / "no_such_projects"
    for args in (["--update", "--input", str(tmp_path / "in")], ["--rebuild"]):
        result = run_main(args + ["--output", str(missing)], tmp_path, tmp_path)
        assert result.returncode != 0
        assert "--output folder does not exist" in result.stderr
        assert not missing.exists()


def test_output_that_is_a_file_is_rejected(tmp_path):
    (tmp_path / "in").mkdir()
    a_file = tmp_path / "out.txt"
    a_file.write_text("x")
    result = run_main(["--input", str(tmp_path / "in"), "--output", str(a_file)], tmp_path, tmp_path)
    assert result.returncode != 0 and "is a file, not a folder" in result.stderr


def test_missing_input_folder_is_still_an_error(tmp_path):
    result = run_main(["--input", str(tmp_path / "nope"), "--output", str(tmp_path / "out")], tmp_path, tmp_path)
    assert result.returncode != 0 and "--input folder does not exist" in result.stderr
    assert not (tmp_path / "out").exists()
