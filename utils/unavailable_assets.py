"""
Projects with unavailable assets are not sent to Textract.

Such a project comes as two copies whose names differ only by a trailing "x":
    p183_0002_d081x   all original images, never made public
    p183_0002_d081    the public copy, with placeholders for the unavailable assets
Neither copy is worth OCRing. Any project whose name ends in the suffix is skipped, together with
its counterpart without the suffix if that is present too. A project is always reported under the
name without the suffix (p183_0002_d081), once, however many files or copies it has.

A page's project is everything before the last "-" in its file name:
p183_0002_d081x-0001.jpg belongs to p183_0002_d081x.
"""
import os

from utils.log import log_file_name


def project_of(path: str):
    """Project name of an image file, or None if its name has no "-"."""
    stem = os.path.splitext(os.path.basename(path))[0]
    project, sep, _ = stem.rpartition("-")
    return project if sep and project else None


def unavailable_projects(paths, suffix: str = "x") -> dict:
    """
    Find the projects with unavailable assets among image files.

    Returns {project name without suffix: set of project names found, with and/or without suffix}.
    """
    found = {p for p in (project_of(path) for path in paths) if p}
    result = {}
    for project in found:
        if suffix and project.endswith(suffix) and len(project) > len(suffix):
            base = project[: -len(suffix)]
            result.setdefault(base, set()).add(project)
            if base in found:
                result[base].add(base)
    return result


def split_unavailable(paths, suffix: str = "x"):
    """
    Split image files into those to process and those to skip.

    Returns (paths to process, {project name without suffix: [skipped paths]}).
    """
    paths = list(paths)
    unavailable = unavailable_projects(paths, suffix)
    skip_names = {name: base for base, names in unavailable.items() for name in names}
    keep, skipped = [], {}
    for path in paths:
        base = skip_names.get(project_of(path))
        if base is None:
            keep.append(path)
        else:
            skipped.setdefault(base, []).append(path)
    return keep, skipped


def report_unavailable(skipped: dict, log_activity, logs_folder: str) -> None:
    """
    Record skipped projects: one line per project in the processing log (and on screen), and the
    project names, one per line, in logs/unavailable_assets_projects_<date>_<time>.log.
    Nothing is written when nothing was skipped.
    """
    if not skipped:
        return
    for base in sorted(skipped):
        copies = sorted({project_of(p) for p in skipped[base]})
        message = (f"Skipped project {base}: unavailable assets, not sent to Textract "
                   f"({len(skipped[base])} file(s) in {', '.join(copies)})")
        print(message)
        log_activity.processing(message)

    os.makedirs(logs_folder, exist_ok=True)
    log_path = os.path.join(logs_folder, log_file_name("unavailable_assets_projects.log"))
    existing = set()
    if os.path.exists(log_path):
        with open(log_path, encoding="utf-8") as f:
            existing = {line.strip() for line in f if line.strip()}
    with open(log_path, "w", encoding="utf-8") as f:
        for base in sorted(existing | set(skipped)):
            f.write(base + "\n")
