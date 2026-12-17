"""Tests for the DAMS uploader (utils/dams.py), dams.py and main.py --upload. S3 is faked in memory."""
import os
import re
import shutil
import subprocess
import sys
import textwrap
from datetime import datetime, timedelta, timezone

import pytest
from botocore.exceptions import ClientError, NoCredentialsError
from PIL import Image

from utils import dams

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIMESTAMP = r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}"
A, B = "p183_0002_d081", "p155_0035_0001_d001"


class FakeS3:
    """Just enough of boto3's S3 client, backed by a dict: key -> (bytes, LastModified)."""

    def __init__(self, bucket="dams-test", deny=None, fail_on=()):
        self.bucket, self.deny, self.fail_on = bucket, deny, set(fail_on)
        self.objects, self.uploads = {}, []

    def head_bucket(self, Bucket):
        if self.deny == "nocreds":
            raise NoCredentialsError()
        if self.deny:
            raise ClientError({"Error": {"Code": self.deny}}, "HeadBucket")
        if Bucket != self.bucket:
            raise ClientError({"Error": {"Code": "404"}}, "HeadBucket")

    def upload_file(self, filename, bucket, key):
        if os.path.basename(filename) in self.fail_on:
            raise ClientError({"Error": {"Code": "500", "Message": "boom"}}, "PutObject")
        with open(filename, "rb") as f:
            self.put(key, f.read())
        self.uploads.append(key)

    def put(self, key, data=b"x", when=None):
        self.objects[key] = (data, when or datetime.now(timezone.utc))

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return {}

    def get_paginator(self, name):
        store = self

        class Paginator:
            def paginate(self, Bucket, Prefix):
                items = [{"Key": k, "LastModified": t, "Size": len(d)}
                         for k, (d, t) in sorted(store.objects.items()) if k.startswith(Prefix)]
                for i in range(0, max(len(items), 1), 2):        # 2 per page, to exercise paging
                    yield {"Contents": items[i:i + 2]} if items else {}

        return Paginator()


def make_project(root, project, pages=2, extra=True):
    """A project folder as the pipeline delivers it."""
    d = os.path.join(root, project)
    for sub in ("txt", "json", "jpg"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    with open(os.path.join(d, f"{project}.xml"), "w") as f:
        f.write("<alto/>")
    for n in range(1, pages + 1):
        name = f"{project}-{n:04d}"
        with open(os.path.join(d, "txt", name + ".txt"), "w") as f:
            f.write("text")
        if extra:
            with open(os.path.join(d, "json", name + ".json"), "w") as f:
                f.write("{}")
            Image.new("RGB", (10, 10)).save(os.path.join(d, "jpg", name + ".jpg"))
    if extra:
        with open(os.path.join(d, f"{project}.xml.bak"), "w") as f:
            f.write("old")
    return d


@pytest.fixture
def env_vars(monkeypatch):
    for var in ("AWS_ACCESS_KEY_ID_PROD", "AWS_SECRET_ACCESS_KEY_PROD", "S3_BUCKET_PROD", "S3_BUCKET",
                "AWS_REGION_PROD", "AWS_ACCESS_KEY_ID_PP", "AWS_SECRET_ACCESS_KEY_PP", "S3_BUCKET_PP", "AWS_REGION_PP"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(dams, "load_dotenv", lambda *a, **k: None)   # don't read a real .env in tests
    return monkeypatch


# ---------------------------------------------------------------- settings

def test_bucket_names(env_vars):
    env_vars.setenv("S3_BUCKET", "legacy-prod")
    assert dams.resolve_bucket("prod") == "legacy-prod"           # old name still works for prod
    env_vars.setenv("S3_BUCKET_PROD", "prod-bucket")
    assert dams.resolve_bucket("prod") == "prod-bucket"           # consistent name wins
    env_vars.setenv("S3_BUCKET_PP", "test-bucket")
    assert dams.resolve_bucket("test") == "test-bucket"
    assert dams.resolve_bucket("test", bucket="given") == "given"


def test_missing_bucket_error_names_the_right_variables(env_vars):
    with pytest.raises(dams.DamsError, match="S3_BUCKET_PP"):
        dams.resolve_bucket("test")
    with pytest.raises(dams.DamsError, match="S3_BUCKET_PROD or S3_BUCKET"):
        dams.resolve_bucket("prod")


def test_client_uses_environment_keys_and_region(env_vars):
    calls = []
    env_vars.setattr(dams.boto3, "client", lambda *a, **k: calls.append((a, k)) or "client")
    with pytest.raises(dams.DamsError, match="AWS_ACCESS_KEY_ID_PP and AWS_SECRET_ACCESS_KEY_PP"):
        dams.make_client("test")
    env_vars.setenv("AWS_ACCESS_KEY_ID_PP", "id")
    env_vars.setenv("AWS_SECRET_ACCESS_KEY_PP", "secret")
    dams.make_client("test")
    env_vars.setenv("AWS_REGION_PP", "eu-west-1")
    dams.make_client("test")
    assert calls[0] == (("s3",), {"aws_access_key_id": "id", "aws_secret_access_key": "secret"})
    assert calls[1][1]["region_name"] == "eu-west-1"


@pytest.mark.parametrize("deny, message", [
    ("403", "denied"), ("InvalidAccessKeyId", "denied"), ("nocreds", "No AWS credentials"),
])
def test_bad_credentials_fail_fast(deny, message):
    with pytest.raises(dams.DamsError, match=message):
        dams.check_access(FakeS3(deny=deny), "dams-test", "test")


def test_unknown_bucket():
    with pytest.raises(dams.DamsError, match="not found"):
        dams.check_access(FakeS3(), "no-such-bucket")


# ---------------------------------------------------------------- collecting and uploading

def test_collects_xml_and_txt_per_project(tmp_path):
    make_project(tmp_path, A)
    make_project(tmp_path, B, pages=1)
    grouped = dams.files_by_project(tmp_path)
    assert sorted(grouped) == [B, A]
    assert sorted(p.name for p in grouped[A]) == [f"{A}-0001.txt", f"{A}-0002.txt", f"{A}.xml"]  # no json/jpg/.bak


def test_upload_and_log(tmp_path):
    make_project(tmp_path / "out", A)
    s3 = FakeS3()

    stats = dams.upload_files(dams.files_by_project(tmp_path / "out"), "dams-test", s3)
    log = dams.save_log(stats, tmp_path / "logs", "2026-12-17_15-18-02")

    assert sorted(s3.uploads) == [f"new/{A}-0001.txt", f"new/{A}-0002.txt", f"new/{A}.xml"]
    assert (stats["xml_uploaded"], stats["txt_uploaded"], stats["errors"]) == (1, 2, [])
    assert log.name == "uploaded_projects_2026-12-17_15-18-02.log"
    assert A in log.read_text().splitlines()


def test_project_with_upload_error_is_not_listed_as_uploaded(tmp_path):
    make_project(tmp_path / "out", A)
    make_project(tmp_path / "out", B)
    s3 = FakeS3(fail_on={f"{B}-0002.txt"})

    stats = dams.upload_files(dams.files_by_project(tmp_path / "out"), "dams-test", s3)

    assert stats["projects_uploaded"] == [A]
    assert stats["projects_with_errors"] == [B]
    assert len(stats["errors"]) == 1
    lines = "\n".join(dams.report_lines(stats))
    assert lines.index(A) < lines.index("PROJECTS WITH UPLOAD ERRORS") < lines.rindex(B)


def test_duplicate_file_names_upload_nothing(tmp_path):
    make_project(tmp_path / "out", A)
    os.makedirs(tmp_path / "out" / "copy")
    shutil.copy(tmp_path / "out" / A / f"{A}.xml", tmp_path / "out" / "copy")
    s3 = FakeS3()
    with pytest.raises(dams.DamsError, match=f"{A}.xml"):
        dams.upload_files(dams.files_by_project(tmp_path / "out"), "dams-test", s3)
    assert s3.uploads == []


def test_dry_run_uploads_nothing(tmp_path):
    make_project(tmp_path / "out", A)
    stats = dams.upload_files(dams.files_by_project(tmp_path / "out"), "dams-test", None, dry_run=True)
    assert stats["xml_uploaded"] == 1 and stats["projects_uploaded"] == [A]


def test_two_logs_on_the_same_day_are_kept(tmp_path):
    stats = {"xml_uploaded": 1, "txt_uploaded": 0, "errors": [], "projects_uploaded": [A],
             "projects_with_errors": [], "dry_run": False, "bucket": "b"}
    dams.save_log(stats, tmp_path, "2026-12-17_09-00-00")
    dams.save_log(stats, tmp_path, "2026-12-17_15-00-00")
    assert len(os.listdir(tmp_path)) == 2


# ---------------------------------------------------------------- check / list / status

def test_check_and_list(capsys):
    s3 = FakeS3()
    old = datetime(2026, 11, 1, tzinfo=timezone.utc)
    s3.put(f"ingested/{A}.xml", when=old)
    s3.put(f"ingested/{B}.xml")
    s3.put("ingested/readme.md")
    assert dams.check_file_in_folder(s3, "dams-test", "ingested", f"{A}.xml") is True
    assert dams.check_file_in_folder(s3, "dams-test", "new", f"{A}.xml") is False
    found = dams.list_folder_from_date(s3, "dams-test", "ingested", datetime(2026, 12, 1).date())
    assert [o["Key"] for o in found] == [f"ingested/{B}.xml"]


def test_status_per_project(tmp_path):
    for project in ("ingested_p", "failed_p", "waiting_p", "partly_p", "missing_p", "reup_p"):
        make_project(tmp_path, project, pages=1, extra=False)
    s3 = FakeS3()
    t = datetime(2026, 12, 1, tzinfo=timezone.utc)
    for name in ("ingested_p.xml", "ingested_p-0001.txt", "partly_p.xml"):
        s3.put(f"ingested/{name}", when=t)
    s3.put("failed/failed_p.xml", when=t)
    s3.put("ingested/failed_p-0001.txt", when=t)
    s3.put("new/waiting_p.xml", when=t)
    s3.put("ingested/waiting_p-0001.txt", when=t)
    # failed once, then re-uploaded and ingested: the most recent copy counts
    s3.put("failed/reup_p.xml", when=t)
    s3.put("ingested/reup_p.xml", when=t + timedelta(days=1))
    s3.put("ingested/reup_p-0001.txt", when=t + timedelta(days=1))

    status = dams.project_status(tmp_path, s3, "dams-test")

    assert {p: s["state"] for p, s in status.items()} == {
        "ingested_p": "ingested", "failed_p": "failed", "waiting_p": "waiting",
        "partly_p": "partly ingested", "missing_p": "not found", "reup_p": "ingested"}
    assert status["failed_p"]["failed"] == 1 and status["failed_p"]["ingested"] == 1


# ---------------------------------------------------------------- command line (standalone and dams.py)

def test_standalone_copy_works_outside_the_pipeline(tmp_path):
    """The same file is the standalone uploader: it must run without the rest of the repo."""
    script = tmp_path / "elsewhere" / "dams_uploader.py"
    script.parent.mkdir()
    shutil.copy(os.path.join(REPO, "utils", "dams.py"), script)
    make_project(tmp_path / "out", A)

    help_text = subprocess.run([sys.executable, "-I", str(script), "--help"], capture_output=True, text=True)
    dry = subprocess.run([sys.executable, "-I", str(script), "upload", str(tmp_path / "out"), "--dry-run"],
                         cwd=script.parent, capture_output=True, text=True)

    assert help_text.returncode == 0 and "status" in help_text.stdout
    assert dry.returncode == 0, dry.stderr
    assert f"Would upload" in dry.stdout and "UPLOADED PROJECTS (DRY RUN)" in dry.stdout
    assert os.listdir(script.parent) == ["dams_uploader.py"]   # dry run writes no log


def test_cli_upload_without_credentials_fails_clearly(tmp_path, env_vars):
    make_project(tmp_path / "out", A)
    code = dams.main(["upload", str(tmp_path / "out"), "--dams", "prod"], log_dir=str(tmp_path / "logs"))
    assert code == 1
    assert not (tmp_path / "logs").exists()


def test_cli_upload_end_to_end(tmp_path, env_vars):
    make_project(tmp_path / "out", A)
    s3 = FakeS3(bucket="pp-bucket")
    env_vars.setenv("AWS_ACCESS_KEY_ID_PP", "id")
    env_vars.setenv("AWS_SECRET_ACCESS_KEY_PP", "secret")
    env_vars.setenv("S3_BUCKET_PP", "pp-bucket")
    env_vars.setattr(dams.boto3, "client", lambda *a, **k: s3)

    code = dams.main(["upload", str(tmp_path / "out")], log_dir=str(tmp_path / "logs"), stamp="2026-12-17_15-18-02")
    assert code == 0
    assert len(s3.uploads) == 3
    assert os.listdir(tmp_path / "logs") == ["uploaded_projects_2026-12-17_15-18-02.log"]
    assert dams.main(["check", f"{A}.xml"]) == 0
    assert dams.main(["status", str(tmp_path / "out")]) == 0


def test_pipeline_dams_py_entry_point(tmp_path):
    result = subprocess.run([sys.executable, os.path.join(REPO, "dams.py"), "upload", str(tmp_path), "--dry-run"],
                            cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "No matching files found" in result.stdout


# ---------------------------------------------------------------- main.py --upload

RUNNER = '''
import sys, runpy, boto3, json, os
sys.path.insert(0, {repo!r})
uploads = {uploads!r}
deny = {deny!r}
textract_calls = {textract_calls!r}
from botocore.exceptions import ClientError
response = {{"Blocks": [{{"BlockType": "LINE", "Id": "L", "Text": "Hi", "Confidence": 99.0,
    "Geometry": {{"BoundingBox": {{"Left": 0.1, "Top": 0.1, "Width": 0.5, "Height": 0.02}}}},
    "Relationships": [{{"Type": "CHILD", "Ids": ["w"]}}]}},
    {{"BlockType": "WORD", "Id": "w", "Text": "Hi", "Confidence": 99.0,
    "Geometry": {{"BoundingBox": {{"Left": 0.1, "Top": 0.1, "Width": 0.05, "Height": 0.02}}}}}}]}}
class Textract:
    def detect_document_text(self, Document):
        open(textract_calls, "a").write("call\\n")
        return response
class S3:
    def head_bucket(self, Bucket):
        if deny:
            raise ClientError({{"Error": {{"Code": "403"}}}}, "HeadBucket")
    def upload_file(self, filename, bucket, key):
        open(uploads, "a").write(bucket + " " + key + "\\n")
boto3.client = lambda service, **k: S3() if service == "s3" else Textract()
os.environ.update({{"AWS_ACCESS_KEY_ID_PP": "id", "AWS_SECRET_ACCESS_KEY_PP": "s", "S3_BUCKET_PP": "pp-bucket"}})
sys.argv = [{main!r}] + {args!r}
runpy.run_path(sys.argv[0], run_name="__main__")
'''


def run_main(tmp_path, args, deny=False):
    uploads, calls = tmp_path / "uploads.txt", tmp_path / "textract.txt"
    runner = tmp_path / "runner.py"
    runner.write_text(RUNNER.format(repo=REPO, uploads=str(uploads), deny=deny, textract_calls=str(calls),
                                    main=os.path.join(REPO, "main.py"), args=args))
    run = tmp_path / "run"
    run.mkdir(exist_ok=True)
    result = subprocess.run([sys.executable, str(runner)], cwd=run, capture_output=True, text=True, timeout=120)
    sent = sorted(uploads.read_text().split("\n")[:-1]) if uploads.exists() else []
    return result, sent, (calls.read_text().count("call") if calls.exists() else 0), run


def test_normal_run_uploads_only_this_runs_projects(tmp_path):
    in_ = tmp_path / "in" / "batch1"
    in_.mkdir(parents=True)
    for n in ("0001", "0002"):
        Image.new("RGB", (200, 100)).save(in_ / f"{B}-{n}.jpg")
    out = tmp_path / "out"
    make_project(out, A)                                     # an older project already in the output

    result, sent, ocr_calls, run = run_main(tmp_path, ["--input", str(tmp_path / "in"), "--output", str(out),
                                                       "--upload", "test"])

    assert result.returncode == 0, result.stderr[-2000:]
    assert ocr_calls == 2
    assert sent == [f"pp-bucket new/{B}-0001.txt", f"pp-bucket new/{B}-0002.txt", f"pp-bucket new/{B}.xml"]
    logs = os.listdir(run / "logs")
    upload_log = [n for n in logs if n.startswith("uploaded_projects_")]
    assert len(upload_log) == 1 and re.fullmatch(rf"uploaded_projects_{TIMESTAMP}\.log", upload_log[0])
    assert B in (run / "logs" / upload_log[0]).read_text().splitlines()


def test_bad_dams_credentials_stop_before_ocr(tmp_path):
    in_ = tmp_path / "in"
    in_.mkdir()
    Image.new("RGB", (200, 100)).save(in_ / f"{B}-0001.jpg")

    result, sent, ocr_calls, _ = run_main(tmp_path, ["--input", str(in_), "--output", str(tmp_path / "out"),
                                                     "--upload", "test"], deny=True)

    assert result.returncode != 0 and "denied" in result.stderr
    assert ocr_calls == 0 and sent == []


def test_rebuild_uploads_rebuilt_xml_only(tmp_path):
    out = tmp_path / "out"
    d = make_project(out, A, pages=1, extra=False)
    os.makedirs(os.path.join(d, "jpg"), exist_ok=True)
    Image.new("RGB", (200, 100)).save(os.path.join(d, "jpg", f"{A}-0001.jpg"))
    with open(os.path.join(d, "json", f"{A}-0001.json"), "w") as f:
        f.write('{"Blocks": []}')

    result, sent, _, _ = run_main(tmp_path, ["--rebuild", "--output", str(out), "--upload", "test"])

    assert result.returncode == 0, result.stderr[-2000:]
    assert sent == [f"pp-bucket new/{A}.xml"]


def test_update_dry_run_uploads_nothing(tmp_path):
    out, new = tmp_path / "out", tmp_path / "new"
    make_project(out, A, pages=1)
    new.mkdir()
    Image.new("RGB", (200, 100)).save(new / f"{A}-0002.jpg")

    result, sent, ocr_calls, _ = run_main(tmp_path, ["--update", "--input", str(new), "--output", str(out),
                                                     "--dry-run", "--upload", "prod"])

    assert result.returncode == 0, result.stderr[-2000:]
    assert sent == [] and ocr_calls == 0
    assert "nothing uploaded (dry run)" in result.stdout


def test_update_uploads_xml_and_new_page_text(tmp_path):
    out, new = tmp_path / "out", tmp_path / "new"
    d = make_project(out, A, pages=1, extra=False)
    Image.new("RGB", (200, 100)).save(os.path.join(d, "jpg", f"{A}-0001.jpg"))
    with open(os.path.join(d, "json", f"{A}-0001.json"), "w") as f:
        f.write('{"Blocks": []}')
    new.mkdir()
    Image.new("RGB", (200, 100)).save(new / f"{A}-0002.jpg")

    result, sent, ocr_calls, _ = run_main(tmp_path, ["--update", "--input", str(new), "--output", str(out),
                                                     "--upload", "test"])

    assert result.returncode == 0, result.stderr[-2000:]
    assert ocr_calls == 1
    assert sent == [f"pp-bucket new/{A}-0002.txt", f"pp-bucket new/{A}.xml"]   # not the unchanged page 0001


def test_changed_files_helper(tmp_path):
    from utils.update import ProjectUpdater
    u = ProjectUpdater.__new__(ProjectUpdater)
    u.projects_folder, u.subfolders, u.text_ext = str(tmp_path), {"txt": "txt"}, ".txt"
    report = {"projects": {A: {"xml": "x.xml", "added": [f"{A}-0003"], "replaced": [f"{A}-0001"]}}}
    assert u.changed_files(report) == {A: ["x.xml", os.path.join(str(tmp_path), A, "txt", f"{A}-0003.txt"),
                                           os.path.join(str(tmp_path), A, "txt", f"{A}-0001.txt")]}
