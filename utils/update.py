"""
Update mode: add new or reprocessed pages to projects that have already been processed,
and rebuild their ALTO XML from scratch.

A page belongs to the project named by everything before the last "-" in its file name,
e.g. p155_0020_0001_0002_d001-0002.jpg belongs to the project folder p155_0020_0001_0002_d001.
Project folders have the layout the normal pipeline produces:

    <projects folder>/<project>/jpg/   page images
    <projects folder>/<project>/json/  Textract JSON, one per page
    <projects folder>/<project>/txt/   plain text, one per page
    <projects folder>/<project>/<project>.xml

Used by main.py --update and main.py --rebuild.
"""
import os
import re
import shutil
from datetime import datetime

from utils.alto import AltoGenerator
from utils.config import CoreConfig
from utils.log import LogActivities
from utils.unavailable_assets import split_unavailable, report_unavailable


class ProjectUpdater:

    def __init__(self, input_folder=None, projects_folder=None, work_locally=None, dry_run=False, ocr=None,
                 delete_processed=False):
        """
        Args:
            input_folder (str): Folder with the new page images. Defaults to input_folder from config.py.
            projects_folder (str): Folder with the processed projects. Defaults to output_folder from config.py.
            work_locally (bool): Update a local copy of each project and copy the changes back.
                By default this is decided from the projects folder's path: on for LibNAS
                (see libnas_locations in config.py), off for local folders.
            dry_run (bool): Only report what would happen; change nothing and run no OCR.
            ocr: Object with a select_image(folder) method. Defaults to TextractOCR (created only when needed).
            delete_processed (bool): Delete each image from the input folder once its page has been added
                to its project and the project's XML has been rebuilt. Images that failed OCR, have no
                matching project, are duplicates, or belong to a project whose update failed are kept.
        """
        core_config = CoreConfig()
        self.folders = core_config.requiredFolders()
        self.parameters = core_config.requiredValues()

        self.input_folder = input_folder or self.folders["input_folder"]
        self.projects_folder = projects_folder or self.folders["output_folder"]
        self.libnas_locations = self.parameters["libnas_locations"]
        self.work_locally = self.is_libnas(self.projects_folder) if work_locally is None else work_locally
        self.dry_run = dry_run
        self.delete_processed = delete_processed
        self._ocr = ocr

        # Local pipeline folders the OCR step reads from and writes to
        self.local_input = self.folders["local_input_folder"]
        self.json_sorter = self.folders["json_sorter"]
        self.text_sorter = self.folders["text_sorter"]
        self.images_sorter = self.folders["images_sorter"]
        self.work_folder = os.path.join(self.folders["core_folders"], "update_work")

        self.image_extensions = self.parameters["image_extensions"]
        self.unavailable_assets_suffix = self.parameters.get("unavailable_assets_suffix", "x")
        self.json_ext = self.parameters["output_extension_json"]
        self.text_ext = self.parameters["output_extension_text"]
        self.subfolders = {
            "json": self.parameters["rename_failed_json"],
            "txt": self.parameters["rename_failed_text"],
            "jpg": self.parameters["rename_failed_image"],
        }

        self.log_activity = LogActivities(self.folders["logs_folder"])
        self.alto = None  # created when first needed

    # ------------------------------------------------------------------ helpers

    def is_libnas(self, path: str) -> bool:
        """
        True if path is on LibNAS: it starts with one of the drive letters in libnas_locations
        (e.g. Z:\\projects) or contains one of the servers as a whole path part
        (e.g. \\\\10.80.210.50\\share or smb://10.80.210.50/share).
        """
        path = str(path).strip()
        for location in self.libnas_locations:
            if re.fullmatch(r"[A-Za-z]:", location):
                if path[:2].upper() == location.upper():
                    return True
            elif re.search(r"(^|[\\/])" + re.escape(location) + r"($|[\\/])", path, re.IGNORECASE):
                return True
        return False

    @staticmethod
    def project_of(page_name: str):
        """Project name for a page file name (without extension), or None if it has no "-"."""
        project, sep, _ = page_name.rpartition("-")
        return project if sep and project else None

    def _say(self, message: str) -> None:
        print(message)
        self.log_activity.processing(message)

    def _is_image(self, filename: str) -> bool:
        return os.path.splitext(filename)[1] in self.image_extensions

    def project_dirs(self) -> dict:
        """Project folders in the projects folder: {name: path}. A project folder has a json/ subfolder."""
        result = {}
        for name in sorted(os.listdir(self.projects_folder)):
            path = os.path.join(self.projects_folder, name)
            if os.path.isdir(os.path.join(path, self.subfolders["json"])):
                result[name] = path
        return result

    def page_names(self, project_dir: str) -> list:
        json_dir = os.path.join(project_dir, self.subfolders["json"])
        if not os.path.isdir(json_dir):
            return []
        return sorted(
            (os.path.splitext(f)[0] for f in os.listdir(json_dir) if f.endswith(self.json_ext)),
            key=AltoGenerator.page_sort_key,
        )

    @staticmethod
    def missing_page_numbers(page_names: list) -> list:
        """Page numbers missing between 1 and the highest page number, keeping the zero padding."""
        numbers = [n.rpartition("-")[2] for n in page_names]
        numbers = [n for n in numbers if n.isdigit()]
        if not numbers:
            return []
        width = max(len(n) for n in numbers)
        present = {int(n) for n in numbers}
        return [str(i).zfill(width) for i in range(1, max(present) + 1) if i not in present]

    def xml_path(self, project_dir: str) -> str:
        """The project's existing XML file, or <project>.xml if it has none yet."""
        name = os.path.basename(os.path.normpath(project_dir))
        xmls = sorted(f for f in os.listdir(project_dir) if f.endswith(".xml"))
        if f"{name}.xml" in xmls or not xmls:
            return os.path.join(project_dir, f"{name}.xml")
        return os.path.join(project_dir, xmls[0])

    def rebuild_xml(self, project_dir: str, xml_file: str) -> list:
        """
        Rebuild the XML from every page in project_dir. The new file is written next to the old
        one first; the old one is kept as <name>.xml.bak and only then replaced, so a failed
        rebuild leaves the existing XML untouched.
        """
        if self.alto is None:
            self.alto = AltoGenerator(run=False)
        tmp = xml_file + ".tmp"
        try:
            pages = self.alto.build_project_alto(project_dir, tmp)
        except Exception:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        if os.path.exists(xml_file):
            os.replace(xml_file, xml_file + ".bak")
        os.replace(tmp, xml_file)
        return pages

    def _local_folders_with_files(self) -> list:
        busy = []
        for folder in (self.local_input, self.json_sorter, self.text_sorter, self.images_sorter):
            if os.path.isdir(folder) and any(files for _, _, files in os.walk(folder)):
                busy.append(folder)
        return busy

    @staticmethod
    def _remove_empty_dirs(folder: str) -> None:
        for root, _, _ in os.walk(folder, topdown=False):
            if root != folder and os.path.isdir(root) and not os.listdir(root):
                os.rmdir(root)

    # ------------------------------------------------------------------ planning

    def scan_input(self) -> dict:
        """
        Find the new page images and match them to projects.

        Returns a dict with:
            matched:    {project: [(page name, image path), ...]}
            unmatched:  [image path, ...]  (no "-" in the name, or no such project folder)
            duplicates: [image path, ...]  (same page name seen twice; the first one is used)
            unavailable: {project name without "x": [image path, ...]}  (unavailable assets, not OCRed;
                         see utils/unavailable_assets.py)
        """
        projects = self.project_dirs()
        images = []
        for root, dirs, files in os.walk(self.input_folder):
            dirs.sort()  # walk folders in name order, so "the first one" is predictable
            images += [os.path.join(root, f) for f in sorted(files) if self._is_image(f)]
        images, unavailable = split_unavailable(images, self.unavailable_assets_suffix)

        matched, unmatched, duplicates, seen = {}, [], [], set()
        for path in images:
            page = os.path.splitext(os.path.basename(path))[0]
            project = self.project_of(page)
            if project not in projects:
                unmatched.append(path)
            elif page in seen:
                duplicates.append(path)
            else:
                seen.add(page)
                matched.setdefault(project, []).append((page, path))
        for pages in matched.values():
            pages.sort(key=lambda p: AltoGenerator.page_sort_key(p[0]))
        return {"matched": matched, "unmatched": unmatched, "duplicates": duplicates, "projects": projects,
                "unavailable": unavailable}

    # ------------------------------------------------------------------ placing files

    def _place_page(self, project_dir: str, page: str, sources: dict) -> list:
        """
        Copy one page's jpg/json/txt into the project, overwriting the old version.
        An old image of the same page with a different extension is removed, so the
        XML is always built from the new image.

        Returns the paths written or removed, relative to project_dir.
        """
        changed = []
        for kind, src in sources.items():
            dest_dir = os.path.join(project_dir, self.subfolders[kind])
            os.makedirs(dest_dir, exist_ok=True)
            if kind == "jpg":
                for ext in self.image_extensions:
                    old = os.path.join(dest_dir, page + ext)
                    if os.path.exists(old) and os.path.basename(old) != os.path.basename(src):
                        os.remove(old)
                        changed.append(("removed", os.path.relpath(old, project_dir)))
            dest = os.path.join(dest_dir, os.path.basename(src))
            shutil.copy2(src, dest)
            changed.append(("written", os.path.relpath(dest, project_dir)))
        return changed

    def _apply(self, project: str, project_dir: str, pages: dict) -> dict:
        """
        Put the pages into project_dir and rebuild its XML there.
        With work_locally, project_dir is a local copy and the changes are copied back afterwards.
        """
        target_dir = project_dir
        if self.work_locally:
            target_dir = os.path.join(self.work_folder, project)
            if os.path.exists(target_dir):
                shutil.rmtree(target_dir)
            shutil.copytree(project_dir, target_dir)

        existing = set(self.page_names(target_dir))
        changed = []
        for page, sources in pages.items():
            changed += self._place_page(target_dir, page, sources)

        xml_file = self.xml_path(target_dir)
        all_pages = self.rebuild_xml(target_dir, xml_file)

        if self.work_locally:
            # Copy the changed files back, then replace the XML the same safe way as above
            for action, rel in changed:
                dest = os.path.join(project_dir, rel)
                if action == "removed":
                    if os.path.exists(dest):
                        os.remove(dest)
                else:
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copy2(os.path.join(target_dir, rel), dest)
            remote_xml = os.path.join(project_dir, os.path.basename(xml_file))
            shutil.copy2(xml_file, remote_xml + ".tmp")
            if os.path.exists(remote_xml):
                os.replace(remote_xml, remote_xml + ".bak")
            os.replace(remote_xml + ".tmp", remote_xml)
            shutil.rmtree(target_dir)
            xml_file = remote_xml

        return {
            "added": sorted((p for p in pages if p not in existing), key=AltoGenerator.page_sort_key),
            "replaced": sorted((p for p in pages if p in existing), key=AltoGenerator.page_sort_key),
            "xml": xml_file,
            "pages": len(all_pages),
            "missing": self.missing_page_numbers(all_pages),
        }

    # ------------------------------------------------------------------ modes

    def run_update(self) -> dict:
        """OCR the new pages, add them to their projects and rebuild those projects' XML."""
        report = {"projects": {}, "failed": [], "unmatched": [], "duplicates": [], "errors": {}, "deleted": [],
                  "unavailable": {}}
        self._check_folders_separate()
        plan = self.scan_input()
        report["unmatched"], report["duplicates"] = plan["unmatched"], plan["duplicates"]
        report["unavailable"] = plan["unavailable"]
        if not self.dry_run:
            report_unavailable(plan["unavailable"], self.log_activity, self.folders["logs_folder"])

        if self.dry_run:
            for project, pages in plan["matched"].items():
                existing = set(self.page_names(plan["projects"][project]))
                names = [p for p, _ in pages]
                report["projects"][project] = {
                    "added": [p for p in names if p not in existing],
                    "replaced": [p for p in names if p in existing],
                    "xml": self.xml_path(plan["projects"][project]),
                }
                if self.delete_processed:
                    report["deleted"] += [path for _, path in pages]
            self.print_report(report, "update")
            return report

        if not plan["matched"]:
            self.print_report(report, "update")
            return report

        busy = self._local_folders_with_files()
        if busy:
            raise RuntimeError(
                "Update mode needs the pipeline's local working folders to be empty, so pages from "
                f"another run don't get mixed in. These still contain files: {', '.join(busy)}"
            )

        # Copy only the matched images into the local input folder, one subfolder per project
        for project, pages in plan["matched"].items():
            os.makedirs(os.path.join(self.local_input, project), exist_ok=True)
            for _, path in pages:
                shutil.copy2(path, os.path.join(self.local_input, project))

        if self._ocr is None:
            from utils.client import TextractOCR  # imported here so dry runs don't need AWS
            self._ocr = TextractOCR()
        self._ocr.select_image(self.local_input)

        for project, pages in plan["matched"].items():
            ready, originals = {}, {}
            for page, src in pages:
                sources = {
                    "json": os.path.join(self.json_sorter, project, page + self.json_ext),
                    "txt": os.path.join(self.text_sorter, project, page + self.text_ext),
                    "jpg": os.path.join(self.images_sorter, project, os.path.basename(src)),
                }
                if all(os.path.exists(p) for p in sources.values()):
                    ready[page] = sources
                    originals[page] = src
                else:
                    report["failed"].append(src)
            if not ready:
                continue
            try:
                report["projects"][project] = self._apply(project, plan["projects"][project], ready)
                if self.delete_processed:
                    report["deleted"] += self._delete_originals(plan["projects"][project], originals)
            except Exception as e:
                report["errors"][project] = str(e)
                self.log_activity.error(f"Update of {project} failed: {e}")
            finally:
                for sources in ready.values():
                    for p in sources.values():
                        if os.path.exists(p):
                            os.remove(p)

        for folder in (self.local_input, self.json_sorter, self.text_sorter, self.images_sorter):
            if os.path.isdir(folder):
                self._remove_empty_dirs(folder)

        self.print_report(report, "update")
        return report

    def _check_folders_separate(self) -> None:
        """
        The input folder and the projects folder must not overlap. Otherwise the project's own
        images would be treated as new pages (and, with delete_processed, deleted).
        """
        a = os.path.normcase(os.path.realpath(self.input_folder))
        b = os.path.normcase(os.path.realpath(self.projects_folder))
        if a == b or a.startswith(b + os.sep) or b.startswith(a + os.sep):
            raise ValueError(
                f"The input folder and the projects folder must be separate folders, neither inside the other: "
                f"{self.input_folder} / {self.projects_folder}"
            )

    def _delete_originals(self, project_dir: str, originals: dict) -> list:
        """
        Delete input images whose pages are now in the project. Each image is only deleted if
        its copy is in the project's jpg folder with the same size. Empty folders left behind in
        the input folder are removed; the input folder itself is kept.
        """
        deleted = []
        image_dir = os.path.join(project_dir, self.subfolders["jpg"])
        for page, src in originals.items():
            copy = os.path.join(image_dir, os.path.basename(src))
            try:
                same_file = os.path.exists(copy) and os.path.samefile(copy, src)
                if os.path.isfile(copy) and not same_file and os.path.getsize(copy) == os.path.getsize(src):
                    os.remove(src)
                    deleted.append(src)
                else:
                    self.log_activity.error(f"Not deleted from input, no matching copy in the project: {src}")
            except OSError as e:
                self.log_activity.error(f"Could not delete {src} from input: {e}")
        self._remove_emptied_folders(deleted)
        return deleted

    # Files that operating systems create by themselves; a folder holding only these counts as empty
    SYSTEM_FILES = {"thumbs.db", "desktop.ini", ".ds_store", "ehthumbs.db"}

    def _remove_emptied_folders(self, deleted_files: list) -> None:
        """
        Remove input subfolders that are empty after deleting deleted_files, working up from the
        deepest folder. Only folders that held a deleted file, and their parents, are checked, so
        folders that were already empty before the run are left alone. The input folder itself is kept.
        """
        input_root = os.path.normcase(os.path.realpath(self.input_folder))
        candidates = set()
        for path in deleted_files:
            folder = os.path.dirname(os.path.realpath(path))
            while os.path.normcase(folder).startswith(input_root + os.sep):
                candidates.add(folder)
                folder = os.path.dirname(folder)
        for folder in sorted(candidates, key=len, reverse=True):   # deepest first
            try:
                entries = os.listdir(folder)
                if any(e.lower() not in self.SYSTEM_FILES for e in entries):
                    continue
                for e in entries:
                    os.remove(os.path.join(folder, e))
                os.rmdir(folder)
            except OSError as e:
                self.log_activity.error(f"Could not remove empty input folder {folder}: {e}")

    def run_rebuild(self) -> dict:
        """Rebuild the XML of every project in the projects folder from its existing files. No OCR."""
        report = {"projects": {}, "failed": [], "unmatched": [], "duplicates": [], "errors": {}, "deleted": [],
                  "unavailable": {}}
        for project, project_dir in self.project_dirs().items():
            if self.dry_run:
                names = self.page_names(project_dir)
                report["projects"][project] = {
                    "added": [], "replaced": [], "xml": self.xml_path(project_dir),
                    "pages": len(names), "missing": self.missing_page_numbers(names),
                }
                continue
            try:
                report["projects"][project] = self._apply(project, project_dir, {})
            except Exception as e:
                report["errors"][project] = str(e)
                self.log_activity.error(f"Rebuild of {project} failed: {e}")
        self.print_report(report, "rebuild")
        return report

    def changed_files(self, report: dict) -> dict:
        """
        Files to send to the DAMS after a run: for each updated or rebuilt project, its XML and the
        TXT of every page that was added or replaced. {project: [paths]}
        """
        result = {}
        for project, info in report["projects"].items():
            txt_dir = os.path.join(self.projects_folder, project, self.subfolders["txt"])
            pages = list(info.get("added", [])) + list(info.get("replaced", []))
            result[project] = [info["xml"]] + [os.path.join(txt_dir, page + self.text_ext) for page in pages]
        return result

    # ------------------------------------------------------------------ report

    def print_report(self, report: dict, mode: str) -> None:
        title = f"{mode.capitalize()} {'(dry run, nothing changed) ' if self.dry_run else ''}- {datetime.now():%Y-%m-%d %H:%M}"
        self._say(title)
        where = " (LibNAS: each project is updated in a local copy, then copied back)" if self.work_locally else ""
        if mode == "update":
            self._say(f"  Input:    {self.input_folder}")
        self._say(f"  Projects: {self.projects_folder}{where}")
        verb = "would be rebuilt" if self.dry_run else "rebuilt"

        if not report["projects"] and not report["errors"]:
            self._say("  No projects to update." if mode == "update" else "  No project folders found.")
        for project, info in report["projects"].items():
            self._say(f"  {project}")
            if info.get("added"):
                self._say(f"    added:    {len(info['added'])} page(s): {', '.join(info['added'])}")
            if info.get("replaced"):
                self._say(f"    replaced: {len(info['replaced'])} page(s): {', '.join(info['replaced'])}")
            self._say(f"    XML {verb}: {info['xml']}" + (f" ({info['pages']} pages)" if "pages" in info else ""))
            if info.get("missing"):
                self._say(f"    WARNING missing page numbers: {', '.join(info['missing'])}")
        for project, error in report["errors"].items():
            self._say(f"  {project}: FAILED, existing files left as they were ({error})")
        if report["failed"]:
            self._say(f"  OCR failed or low confidence, see {self.folders['failed_jobs_folder']} ({len(report['failed'])}): {', '.join(report['failed'])}")
        if report["unmatched"]:
            self._say(f"  No matching project, left in input ({len(report['unmatched'])}): {', '.join(report['unmatched'])}")
        if report.get("deleted"):
            label = "Would be deleted from input if OCR succeeds" if self.dry_run else "Deleted from input"
            self._say(f"  {label} ({len(report['deleted'])}): {', '.join(report['deleted'])}")
        if report.get("unavailable"):
            names = sorted(report["unavailable"])
            files = sum(len(v) for v in report["unavailable"].values())
            label = "would not be sent to Textract" if self.dry_run else "not sent to Textract, left in input"
            self._say(f"  Unavailable assets, {label} ({len(names)} project(s), {files} file(s)): {', '.join(names)}")
        if report["duplicates"]:
            self._say(f"  Same page found twice, skipped ({len(report['duplicates'])}): {', '.join(report['duplicates'])}")
