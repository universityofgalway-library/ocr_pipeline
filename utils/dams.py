#!/usr/bin/env python3
"""
Upload OCR results (XML and TXT files) to the DAMS ingest bucket on S3, and check what was ingested.

The DAMS picks up files from the bucket's 'new' folder and moves each one to 'ingested' or 'failed'.
Uploading a file again replaces the DAMS copy (the DAMS keeps a backup of the old one).

Commands:
  upload   Upload a local file or folder to the 'new' folder.
  check    Check whether a file name exists in one of the folders.
  list     List the XML/TXT files in a folder, modified on or after a date.
  status   For each project in a local output folder: ingested, failed, waiting in 'new', or not found.

This file does not depend on the rest of the OCR pipeline, so it also works as a standalone script:
    python dams_uploader.py upload <folder> --dams test
Inside the pipeline it is used by dams.py (same commands, logs in the pipeline's logs folder) and by
main.py --upload test|prod (uploads what a pipeline run produced).

Credentials come from environment variables or a .env file (see ENVIRONMENTS below).
"""

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
from dotenv import load_dotenv

ACCEPTED_EXTENSIONS = {".xml", ".txt"}
S3_FOLDERS = ("new", "ingested", "failed")

# Environment variables read for each DAMS environment. For the bucket name, the first one that
# is set is used; S3_BUCKET is still accepted for prod, as in earlier versions of the uploader.
# The region is optional; without it, boto3's default region lookup is used.
ENVIRONMENTS = {
    "prod": {
        "access_key": "AWS_ACCESS_KEY_ID_PROD",
        "secret_key": "AWS_SECRET_ACCESS_KEY_PROD",
        "bucket": ("S3_BUCKET_PROD", "S3_BUCKET"),
        "region": "AWS_REGION_PROD",
    },
    "test": {
        "access_key": "AWS_ACCESS_KEY_ID_PP",
        "secret_key": "AWS_SECRET_ACCESS_KEY_PP",
        "bucket": ("S3_BUCKET_PP",),
        "region": "AWS_REGION_PP",
    },
}

LOG_NAME = "uploaded_projects"


class DamsError(Exception):
    """A problem that stops a DAMS operation. The message is meant for the user."""


def timestamp() -> str:
    """Date and time for log file names: 2026-12-17_15-18-02 (no ':' because of Windows)."""
    return datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


# ---------------------------------------------------------------- local files

def collect_files(root_folder, file_types=ACCEPTED_EXTENSIONS) -> list:
    """All files of the given types under root_folder, at any depth, sorted."""
    root = Path(root_folder)
    if not root.is_dir():
        raise DamsError(f"Folder '{root_folder}' does not exist.")
    return sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in file_types)


def files_by_project(root_folder, file_types=ACCEPTED_EXTENSIONS) -> dict:
    """
    Group the files under root_folder by project, i.e. by first-level subfolder:
    {project name: [files]}. Files directly in root_folder are grouped under "".
    """
    root = Path(root_folder)
    grouped = {}
    for path in collect_files(root, file_types):
        parts = path.relative_to(root).parts
        project = parts[0] if len(parts) > 1 else ""
        grouped.setdefault(project, []).append(path)
    return grouped


def collect_single_file(file_path) -> list:
    """A single .xml or .txt file to upload, as a one-item list."""
    path = Path(file_path)
    if not path.exists():
        raise DamsError(f"File '{file_path}' does not exist.")
    if not path.is_file():
        raise DamsError(f"'{file_path}' is not a file.")
    if path.suffix.lower() not in ACCEPTED_EXTENSIONS:
        raise DamsError(f"Unsupported file type '{path.suffix.lower()}'. Only .xml and .txt files are accepted.")
    return [path]


def duplicate_names(files) -> dict:
    """File names that occur more than once: {name: [paths]}. Uploads are flat, so these would collide."""
    seen = {}
    for path in files:
        seen.setdefault(Path(path).name, []).append(Path(path))
    return {name: paths for name, paths in seen.items() if len(paths) > 1}


# ---------------------------------------------------------------- S3 connection

def _first_set(names):
    for name in names:
        if os.getenv(name):
            return os.getenv(name)
    return None


def resolve_bucket(dams: str, bucket=None, environments=ENVIRONMENTS) -> str:
    """The bucket name: from --bucket if given, otherwise from the environment's variables."""
    if bucket:
        return bucket
    load_dotenv()
    names = environments[dams]["bucket"]
    name = _first_set(names)
    if not name:
        raise DamsError(f"S3 bucket name for '{dams}' not provided. Use --bucket or set {' or '.join(names)}.")
    return name


def make_client(dams: str, environments=ENVIRONMENTS):
    """An S3 client with the credentials (and optional region) of the given DAMS environment."""
    load_dotenv()
    env = environments[dams]
    key_id, key = os.getenv(env["access_key"]), os.getenv(env["secret_key"])
    if not key_id or not key:
        raise DamsError(f"AWS credentials for '{dams}' not found. Set {env['access_key']} and {env['secret_key']}.")
    kwargs = {"aws_access_key_id": key_id, "aws_secret_access_key": key}
    region = os.getenv(env.get("region") or "")
    if region:
        kwargs["region_name"] = region
    return boto3.client("s3", **kwargs)


def check_access(client, bucket: str, dams: str = "", environments=ENVIRONMENTS) -> None:
    """
    Check that the credentials work and the bucket exists, before doing anything else.
    Creating a client doesn't check the credentials, so without this, bad keys would only show up
    as an error on every single file.
    """
    keys = ""
    if dams in environments:
        keys = f" Check {environments[dams]['access_key']} and {environments[dams]['secret_key']}."
    try:
        client.head_bucket(Bucket=bucket)
    except NoCredentialsError:
        raise DamsError(f"No AWS credentials found.{keys}")
    except ClientError as e:
        code = str(e.response.get("Error", {}).get("Code", ""))
        if code in ("403", "AccessDenied", "Forbidden", "InvalidAccessKeyId", "SignatureDoesNotMatch"):
            raise DamsError(f"Access to bucket '{bucket}' denied ({code}).{keys}")
        if code in ("404", "NoSuchBucket", "NotFound"):
            raise DamsError(f"Bucket '{bucket}' not found.")
        raise DamsError(f"Could not access bucket '{bucket}': {e}")
    except BotoCoreError as e:
        raise DamsError(f"Could not connect to S3: {e}")


def connect(dams: str, bucket=None, environments=ENVIRONMENTS):
    """Client + bucket name, with access checked. Raises DamsError with a clear message."""
    bucket_name = resolve_bucket(dams, bucket, environments)
    client = make_client(dams, environments)
    check_access(client, bucket_name, dams, environments)
    return client, bucket_name


# ---------------------------------------------------------------- upload

def upload_files(grouped: dict, bucket: str, client, dry_run: bool = False, folder: str = "new") -> dict:
    """
    Upload files, flat, into <folder>/ in the bucket.

    Args:
        grouped: {project name: [files]}; use "" for files that don't belong to a project.
        dry_run: only report what would be uploaded; client may then be None.
    Returns statistics: counts per type, errors, and which projects were uploaded completely.
    Raises DamsError, before uploading anything, if two files have the same name.
    """
    all_files = [path for paths in grouped.values() for path in paths]
    duplicates = duplicate_names(all_files)
    if duplicates:
        details = "; ".join(f"{name}: {', '.join(str(p) for p in paths)}" for name, paths in sorted(duplicates.items()))
        raise DamsError(f"Nothing uploaded: these file names occur more than once and would overwrite each other "
                        f"in s3://{bucket}/{folder}/ -- {details}")

    stats = {"xml_uploaded": 0, "txt_uploaded": 0, "errors": [], "projects_uploaded": [],
             "projects_with_errors": [], "dry_run": dry_run, "bucket": bucket}
    for project in sorted(grouped):
        project_ok = True
        for path in grouped[project]:
            key = f"{folder}/{Path(path).name}"
            try:
                if dry_run:
                    print(f"Would upload {path} to s3://{bucket}/{key}")
                else:
                    print(f"Uploading {path} to s3://{bucket}/{key}")
                    client.upload_file(str(path), bucket, key)
                ext = Path(path).suffix.lower()
                if ext == ".xml":
                    stats["xml_uploaded"] += 1
                elif ext == ".txt":
                    stats["txt_uploaded"] += 1
            except FileNotFoundError:
                stats["errors"].append(f"File not found: {path}")
                project_ok = False
            except (ClientError, BotoCoreError) as e:
                stats["errors"].append(f"S3 error uploading {path}: {e}")
                project_ok = False
            except Exception as e:
                stats["errors"].append(f"Unexpected error uploading {path}: {e}")
                project_ok = False
        if project:
            (stats["projects_uploaded"] if project_ok else stats["projects_with_errors"]).append(project)
    for error in stats["errors"]:
        print(f"Error: {error}")
    return stats


def report_lines(stats: dict) -> list:
    """The upload statistics and project lists, as lines of text."""
    verb = "to upload (dry run, nothing uploaded)" if stats["dry_run"] else "uploaded"
    line = "=" * 50
    lines = [line, "UPLOAD STATISTICS" + (" (DRY RUN)" if stats["dry_run"] else ""), line,
             f"Bucket: {stats['bucket']}",
             f"XML files {verb}: {stats['xml_uploaded']}",
             f"TXT files {verb}: {stats['txt_uploaded']}",
             f"Total files {verb}: {stats['xml_uploaded'] + stats['txt_uploaded']}",
             f"Errors encountered: {len(stats['errors'])}"]
    lines += [f"  {i}. {e}" for i, e in enumerate(stats["errors"], 1)]
    lines += [line, "", line, "UPLOADED PROJECTS" + (" (DRY RUN)" if stats["dry_run"] else ""), line]
    lines += stats["projects_uploaded"] or ["(none)"]
    if stats["projects_with_errors"]:
        lines += [line, "PROJECTS WITH UPLOAD ERRORS (not completely uploaded)", line]
        lines += stats["projects_with_errors"]
    lines.append(line)
    return lines


def print_statistics(stats: dict) -> None:
    print("\n" + "\n".join(report_lines(stats)))


def save_log(stats: dict, log_dir=".", stamp=None):
    """
    Write the statistics and the completely uploaded projects (one per line) to
    <log_dir>/uploaded_projects_<date>_<time>.log. Appends if the file already exists.
    """
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{LOG_NAME}_{stamp or timestamp()}.log"
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write("\n".join(report_lines(stats)) + "\n")
        print(f"\nLog file saved: {log_path}")
        return log_path
    except OSError as e:
        print(f"Warning: Could not save log file: {e}")
        return None


# ---------------------------------------------------------------- check / list / status

def check_file_in_folder(client, bucket: str, folder: str, filename: str) -> bool:
    """Whether <folder>/<filename> exists in the bucket (exact name)."""
    key = f"{folder}/{filename}"
    try:
        client.head_object(Bucket=bucket, Key=key)
        print(f"✓ Found: s3://{bucket}/{key}")
        return True
    except ClientError as e:
        if str(e.response.get("Error", {}).get("Code")) in ("404", "NoSuchKey", "NotFound"):
            print(f"✗ Not found: s3://{bucket}/{key}")
            return False
        raise


def list_folder(client, bucket: str, folder: str) -> list:
    """All XML/TXT objects in <folder>/ (each a dict with Key, LastModified, Size)."""
    paginator = client.get_paginator("list_objects_v2")
    objects = []
    for page in paginator.paginate(Bucket=bucket, Prefix=f"{folder}/"):
        for obj in page.get("Contents", []):
            if Path(obj["Key"]).suffix.lower() in ACCEPTED_EXTENSIONS:
                objects.append(obj)
    return objects


def list_folder_from_date(client, bucket: str, folder: str, from_date) -> list:
    """Print the XML/TXT files in <folder>/ modified on or after from_date (a date), oldest first."""
    cutoff = datetime(from_date.year, from_date.month, from_date.day, tzinfo=timezone.utc)
    matches = sorted((o for o in list_folder(client, bucket, folder) if o["LastModified"] >= cutoff),
                     key=lambda o: o["LastModified"])
    if not matches:
        print(f"No XML/TXT files found in '{folder}/' modified on or after {from_date}.")
        return matches
    line = "=" * 60
    print(f"\n{line}\nFiles in '{folder}/' modified on or after {from_date}  ({len(matches)} file(s))\n{line}")
    for obj in matches:
        ts = obj["LastModified"].strftime("%Y-%m-%d %H:%M:%S UTC")
        print(f"  {Path(obj['Key']).name:<50}  {obj['Size'] / 1024:>8.1f} KB   {ts}")
    print(f"{line}\n")
    return matches


def project_status(root_folder, client, bucket: str) -> dict:
    """
    For each project (first-level subfolder) under root_folder, where its XML/TXT files are in the bucket.

    A file's place is the folder where its most recent copy is ('new', 'ingested' or 'failed'), or
    'missing'. A project is:
        failed            at least one file is in 'failed'
        waiting           at least one file is still in 'new'
        ingested          all files are in 'ingested'
        partly ingested   some files ingested, the others not found
        not found         no files found (not uploaded, or already cleaned out of the DAMS folders)
    Returns {project: {"state": ..., "files": n, "new": n, "ingested": n, "failed": n, "missing": n,
                       "latest": datetime or None}}.
    """
    latest = {}   # file name -> (LastModified, folder)
    for folder in S3_FOLDERS:
        for obj in list_folder(client, bucket, folder):
            name = Path(obj["Key"]).name
            if name not in latest or obj["LastModified"] > latest[name][0]:
                latest[name] = (obj["LastModified"], folder)

    result = {}
    for project, paths in files_by_project(root_folder).items():
        if not project:
            continue
        counts = {"new": 0, "ingested": 0, "failed": 0, "missing": 0}
        dates = []
        for path in paths:
            found = latest.get(path.name)
            if found:
                counts[found[1]] += 1
                dates.append(found[0])
            else:
                counts["missing"] += 1
        if counts["failed"]:
            state = "failed"
        elif counts["new"]:
            state = "waiting"
        elif counts["ingested"] and not counts["missing"]:
            state = "ingested"
        elif counts["ingested"]:
            state = "partly ingested"
        else:
            state = "not found"
        result[project] = dict(state=state, files=len(paths), latest=max(dates) if dates else None, **counts)
    return result


def print_status(status: dict, bucket: str) -> None:
    line = "=" * 100
    print(f"\n{line}\nDAMS status in s3://{bucket}  ({len(status)} project(s))\n{line}")
    print(f"  {'PROJECT':<40} {'STATE':<16} {'FILES':>5} {'INGESTED':>8} {'FAILED':>6} {'NEW':>4} {'MISSING':>7}  LATEST")
    for project, s in sorted(status.items()):
        when = s["latest"].strftime("%Y-%m-%d %H:%M") if s["latest"] else "-"
        print(f"  {project:<40} {s['state']:<16} {s['files']:>5} {s['ingested']:>8} {s['failed']:>6} "
              f"{s['new']:>4} {s['missing']:>7}  {when}")
    totals = {}
    for s in status.values():
        totals[s["state"]] = totals.get(s["state"], 0) + 1
    print(line)
    print("  " + ", ".join(f"{state}: {n}" for state, n in sorted(totals.items())))
    print("  'not found' can also mean the files were ingested and have since been cleaned out of the DAMS folders.")
    print(f"{line}\n")


# ---------------------------------------------------------------- command line

def main(argv=None, log_dir=".", stamp=None, environments=ENVIRONMENTS, prog=None) -> int:
    """
    Command-line entry point. Returns the exit code.

    log_dir / stamp: where upload logs go and the date/time in their names (the pipeline passes
    its logs folder and run timestamp). environments: environment-variable names (see ENVIRONMENTS).
    """
    parser = argparse.ArgumentParser(prog=prog, description="Upload XML/TXT files to the DAMS ingest bucket "
                                                            "on S3 and check what has been ingested.")
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--dams", choices=sorted(environments), default="test",
                        help="target environment (default: test)")
    shared.add_argument("--bucket", help="S3 bucket name (overrides the bucket environment variable)")

    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    up = sub.add_parser("upload", parents=[shared], help="upload a local file or folder to the 'new' folder")
    up.add_argument("path", help="local .xml/.txt file, or a folder (all .xml/.txt files in it, at any depth)")
    up.add_argument("--type", choices=["xml", "txt", "both"], default="both",
                    help="file types to upload from a folder (default: both); ignored for a single file")
    up.add_argument("--dry-run", action="store_true", help="only show what would be uploaded")

    ch = sub.add_parser("check", parents=[shared], help="check whether a file name exists in a folder")
    ch.add_argument("filename", help="bare file name, e.g. p183_0002_d081.xml")
    ch.add_argument("--folder", choices=S3_FOLDERS, default="new", help="folder to search (default: new)")

    ls = sub.add_parser("list", parents=[shared], help="list XML/TXT files in a folder modified on or after a date")
    ls.add_argument("--folder", choices=S3_FOLDERS, default="new", help="folder to list (default: new)")
    ls.add_argument("--from-date", metavar="YYYY-MM-DD", help="show files modified on or after this date "
                                                               "(default: today)")

    st = sub.add_parser("status", parents=[shared],
                        help="for each project in a local output folder: ingested, failed, waiting or not found")
    st.add_argument("path", help="local output folder with one subfolder per project")

    args = parser.parse_args(argv)
    try:
        if args.command == "upload":
            path = Path(args.path)
            if path.is_file():
                grouped = {"": collect_single_file(path)}
                print(f"Single file mode: detected type '{path.suffix.lower().lstrip('.')}'")
            elif path.is_dir():
                types = {"xml": {".xml"}, "txt": {".txt"}, "both": ACCEPTED_EXTENSIONS}[args.type]
                print(f"Searching for {args.type} files in '{args.path}'...")
                grouped = files_by_project(path, types)
            else:
                raise DamsError(f"'{args.path}' does not exist or is not a file or folder.")
            count = sum(len(v) for v in grouped.values())
            if not count:
                print(f"No matching files found at '{args.path}'")
                return 0
            print(f"Found {count} file(s) to upload\n")
            if args.dry_run:
                try:
                    bucket = resolve_bucket(args.dams, args.bucket, environments)
                except DamsError:
                    bucket = f"<{args.dams} bucket>"
                client = None
            else:
                client, bucket = connect(args.dams, args.bucket, environments)
            stats = upload_files(grouped, bucket, client, dry_run=args.dry_run)
            print_statistics(stats)
            if not args.dry_run:
                save_log(stats, log_dir, stamp)
            return 1 if stats["errors"] else 0

        client, bucket = connect(args.dams, args.bucket, environments)
        if args.command == "check":
            return 0 if check_file_in_folder(client, bucket, args.folder, args.filename) else 1
        if args.command == "list":
            if args.from_date:
                try:
                    from_date = datetime.strptime(args.from_date, "%Y-%m-%d").date()
                except ValueError:
                    raise DamsError(f"--from-date must be in YYYY-MM-DD format, got '{args.from_date}'")
            else:
                from_date = datetime.now().date()
            list_folder_from_date(client, bucket, args.folder, from_date)
            return 0
        if args.command == "status":
            print_status(project_status(args.path, client, bucket), bucket)
            return 0
    except DamsError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
