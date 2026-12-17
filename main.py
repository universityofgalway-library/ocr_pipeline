"""
Main script to perform OCR processing and file sorting.

This script performs the following steps:
1. Verifies that all required folders are present using the `CoreConfig` class.
2. Initialises the `TextractOCR` class for performing OCR on images located in the input folder.
3. Initialises the `SortOCR` class for organising the processed OCR output files.
4. Selects images from the input folder for OCR processing.
5. Executes the main sorting logic to organise the OCR results.

Classes:
    TextractOCR: Handles OCR operations using AWS Textract.
    CoreConfig: Manages configuration settings and folder paths.
    SortOCR: Organises the output files into appropriate directories.

Usage:
    python main.py                                 # paths from utils/config.py
    python main.py --input IN --output OUT         # paths from the command line
    python main.py --update [--input IN] [--output PROJECTS] [--dry-run] [--delete-processed]
    python main.py --rebuild [--output PROJECTS] [--dry-run]
    python main.py ... --upload test|prod          # also upload this run's results to the DAMS
    python dams.py upload|check|list|status ...    # work with the DAMS bucket directly
    python main.py --help                          # all options
"""
import os
import sys
import time
import argparse
from datetime import datetime
from utils.config import CoreConfig


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="OCR images with AWS Textract and produce TXT, JSON and ALTO XML files.",
        epilog="Paths not given on the command line are taken from utils/config.py (input_folder / output_folder).",
    )
    parser.add_argument("--input", metavar="FOLDER",
                        help="folder with the images to process (default: input_folder in config.py)")
    parser.add_argument("--output", metavar="FOLDER",
                        help="folder for the results, created if it doesn't exist; with --update or --rebuild, "
                             "the existing folder with the processed projects (default: output_folder in config.py)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--update", action="store_true",
                      help="add new or reprocessed pages to existing projects in the output folder and rebuild their ALTO XML")
    mode.add_argument("--rebuild", action="store_true",
                      help="rebuild the ALTO XML of every project in the output folder from its existing files (no OCR)")
    parser.add_argument("--delete-processed", action="store_true",
                        help="with --update: delete each image from the --input folder once its page has been added to "
                             "its project and the project's XML rebuilt. Failed, unmatched and duplicate images are kept")
    parser.add_argument("--dry-run", action="store_true",
                        help="with --update or --rebuild: only report what would happen")
    parser.add_argument("--upload", choices=["test", "prod"], metavar="{test,prod}",
                        help="at the end of the run, upload what it produced to the DAMS ingest bucket of this "
                             "environment: a normal run uploads the delivered projects; --update the rebuilt XML "
                             "and the TXT of new or replaced pages; --rebuild the rebuilt XML. The DAMS credentials "
                             "are checked before any OCR starts")
    args = parser.parse_args(argv)

    if args.delete_processed and not args.update:
        parser.error("--delete-processed can only be used with --update")
    if args.dry_run and not (args.update or args.rebuild):
        parser.error("--dry-run can only be used with --update or --rebuild")
    if args.rebuild and args.input:
        parser.error("--rebuild doesn't use --input; it only reads the projects in --output")
    if args.input and not os.path.isdir(args.input):
        parser.error(f"--input folder does not exist: {args.input}")
    if args.output and os.path.exists(args.output) and not os.path.isdir(args.output):
        parser.error(f"--output is a file, not a folder: {args.output}")
    if args.output and not os.path.exists(args.output) and (args.update or args.rebuild):
        # Here --output must be the existing folder of processed projects; a missing one is most likely a typo
        parser.error(f"--output folder does not exist: {args.output} "
                     "(with --update or --rebuild it must be the folder that holds the processed projects)")
    # In a normal run a missing --output folder is created, like every other folder (CoreConfig.verifyFolders)
    return args


def remove_empty_local_folders():
    """
    Remove every empty local working folder at the end of a run: empty subfolders of
    core_folders, the local input folder and today's failed_jobs folder, then those
    folders themselves, and the logs folder if it is empty. Folders that still hold
    files, such as images that failed OCR, are kept.
    """
    from utils.check import CheckEmptyFolder

    folders = CoreConfig.requiredFolders()
    check = CheckEmptyFolder()
    if os.path.isdir(folders["core_folders"]):
        check.is_core_folder_empty()
    if os.path.isdir(folders["local_input_folder"]):
        check.is_input_folder_empty()
    for key in ("failed_jobs_folder", "logs_folder"):
        path = folders[key]
        if not os.path.isdir(path):
            continue
        for root, _, _ in os.walk(path, topdown=False):   # deepest folders first, then path itself
            if not os.listdir(root):
                os.rmdir(root)


def generate_alto_with_retries(check, log_activity, max_retries, retry_delay, generate=None, sleep=time.sleep):
    """
    Generate ALTO XML for everything in the core JSON / images folders, retrying after errors.

    Returns True if there was something to process, False if the folders were empty from the start.
    Only the second case is logged as an error.

    Note: check.is_json_folder_empty() and check.is_images_folder_empty() return True when the
    folders still HOLD batches to process, despite their names.
    """
    if generate is None:
        from utils.alto import AltoGenerator
        generate = AltoGenerator

    def has_work():
        return check.is_json_folder_empty() and check.is_images_folder_empty()

    had_work = has_work()
    if not had_work:
        log_activity.error(
            f"Nothing to generate ALTO XML from: the JSON / images folders are empty ... {datetime.now()}. "
            "Check that the input folder has images, and see the failed_jobs folder for images that failed OCR."
        )
        return False

    retry_count = 0
    while retry_count < max_retries:
        try:
            while has_work():
                current_datetime = datetime.now()
                print(f'Grab a cup of coffee, I am still running ... {current_datetime} ')
                log_activity.processing(f'Grab a cup of coffee, I am still running ... {current_datetime} ')

                # Begin ALTO XML generation
                generate()

                sleep(3)
            log_activity.processing(f"ALTO XML generation finished ... {datetime.now()}")
            break  # Done
        except (ValueError, FileNotFoundError) as e:
            log_activity.error(f"Error encountered: {e}")
            retry_count += 1
            if retry_count < max_retries:
                log_activity.error(f"Retrying in {retry_delay} seconds...")
                sleep(retry_delay)
    else:
        log_activity.error(f"Failed to run after {max_retries} retries. Exiting.")
    return True


def connect_to_dams(dams_env):
    """
    Connect to the DAMS bucket and check the credentials, before any OCR, so a mistake in .env
    stops the run straight away instead of after a Textract run. Returns (client, bucket).
    """
    from utils import dams
    environments = CoreConfig.requiredValues().get("dams_environments", dams.ENVIRONMENTS)
    try:
        return dams.connect(dams_env, environments=environments)
    except dams.DamsError as e:
        sys.exit(f"Error: DAMS upload ({dams_env}): {e}")


def upload_to_dams(dams_env, connection, grouped) -> bool:
    """
    Upload {project: [files]} to the 'new' folder of the DAMS bucket and log it
    (logs/uploaded_projects_<date>_<time>.log and the processing log). Returns True if all went well.
    """
    from utils import dams
    from utils.config import RUN_TIMESTAMP
    from utils.log import LogActivities

    logs_folder = CoreConfig.requiredFolders()["logs_folder"]
    log_activity = LogActivities(logs_folder)
    grouped = {project: files for project, files in grouped.items() if files}
    if not grouped:
        message = f"DAMS upload ({dams_env}): nothing to upload from this run"
        print(message)
        log_activity.processing(message)
        return True

    client, bucket = connection
    try:
        stats = dams.upload_files(grouped, bucket, client)
    except dams.DamsError as e:
        print(f"Error: {e}")
        log_activity.error(f"DAMS upload ({dams_env}): {e}")
        return False
    dams.print_statistics(stats)
    dams.save_log(stats, logs_folder, RUN_TIMESTAMP)
    log_activity.processing(
        f"DAMS upload ({dams_env}, s3://{bucket}/new): {stats['xml_uploaded'] + stats['txt_uploaded']} file(s), "
        f"{len(stats['projects_uploaded'])} project(s) uploaded completely, {len(stats['errors'])} error(s)")
    for error in stats["errors"]:
        log_activity.error(f"DAMS upload ({dams_env}): {error}")
    return not stats["errors"]


def projects_ready_for_delivery(processed_folder) -> list:
    """(batch, project) for every project folder the ALTO step produced: processed_folder/<batch>/<project>."""
    result = []
    if os.path.isdir(processed_folder):
        for batch in sorted(os.listdir(processed_folder)):
            batch_dir = os.path.join(processed_folder, batch)
            if os.path.isdir(batch_dir):
                result += [(batch, p) for p in sorted(os.listdir(batch_dir)) if os.path.isdir(os.path.join(batch_dir, p))]
    return result


def delivered_files(output_folder, delivered) -> dict:
    """{project: XML/TXT files} for the projects of this run, wherever they ended up in the output folder."""
    from utils import dams
    grouped = {}
    for batch, project in delivered:
        for candidate in (os.path.join(output_folder, project), os.path.join(output_folder, batch, project)):
            if os.path.isdir(candidate):
                grouped[project] = dams.collect_files(candidate)
                break
    return grouped


def run_update_mode(args, dams_connection=None):
    from utils.update import ProjectUpdater

    folders = CoreConfig.requiredFolders()
    projects_folder = folders["output_folder"]
    if not os.path.isdir(projects_folder):
        sys.exit(f"Projects folder does not exist: {projects_folder}")
    if args.update and not os.path.isdir(folders["input_folder"]):
        sys.exit(f"Input folder does not exist: {folders['input_folder']}")

    # Create the local working and log folders (both paths above already exist)
    CoreConfig().verifyFolders()

    # Projects on LibNAS are updated via a local copy automatically (libnas_locations in config.py)
    updater = ProjectUpdater(dry_run=args.dry_run, delete_processed=args.delete_processed)
    try:
        report = updater.run_update() if args.update else updater.run_rebuild()
    except (ValueError, RuntimeError) as e:
        sys.exit(f"Error: {e}")
    finally:
        # Same end-of-run tidy-up as a normal run, also after an error
        remove_empty_local_folders()

    upload_ok = True
    if args.upload:
        changed = updater.changed_files(report)
        if args.dry_run:
            count = sum(len(files) for files in changed.values())
            print(f"DAMS upload ({args.upload}) would send {count} file(s) from {len(changed)} project(s); "
                  "nothing uploaded (dry run).")
        else:
            upload_ok = upload_to_dams(args.upload, dams_connection, changed)
    if report["errors"] or not upload_ok:
        sys.exit(1)


def run_pipeline(upload=None, dams_connection=None):
    from utils.sort import SortOCR
    from utils.client import TextractOCR
    from utils.log import LogActivities
    from utils.alto import AltoGenerator
    from utils.libnas import LibNas
    from utils.check import CheckEmptyFolder

    # Instantiate and verify all required folders
    core_config = CoreConfig()
    core_config.verifyFolders()

    parameters = core_config.requiredValues()
    folders = core_config.requiredFolders()
    logs_folder = folders["logs_folder"]
    local_input_folder = folders["local_input_folder"]

    max_retries = parameters['max_retries']  # Maximum number of retries
    retry_delay = parameters['retry_delay']  # Delay in seconds before retrying

    # Instantiate required classes
    libnas = LibNas()
    sort_ocr = SortOCR()
    check = CheckEmptyFolder()
    textract_ocr = TextractOCR()
    log_activity = LogActivities(logs_folder)

    # Get required folders and files from libnas
    libnas.copy_from_libnas()
    
    # Define the parent input folder
    textract_ocr.select_image(local_input_folder)

    sort_ocr.start_sorting()
    

    # Generate ALTO XML, retrying after errors
    generate_alto_with_retries(check, log_activity, max_retries, retry_delay, generate=AltoGenerator)

    # Projects produced by this run, to upload to the DAMS afterwards (if asked)
    delivered = projects_ready_for_delivery(folders["processed_folder"]) if upload else []

    # Return processed files to libNas
    libnas.send_to_libnas()
    
    # Clean up core folders & input folder and output folder along with their respective empty sub directories
    remove_empty_local_folders()
    check.is_output_folder_structured()

    if upload and not upload_to_dams(upload, dams_connection, delivered_files(folders["output_folder"], delivered)):
        sys.exit(1)


if __name__ == '__main__':
    args = parse_args()

    # Command-line paths take priority over config.py
    CoreConfig.set_path_overrides(input_path=args.input, output_path=args.output)

    # Check the DAMS credentials before any OCR (not needed for a dry run)
    dams_connection = connect_to_dams(args.upload) if args.upload and not args.dry_run else None

    if args.update or args.rebuild:
        run_update_mode(args, dams_connection)
    else:
        run_pipeline(upload=args.upload, dams_connection=dams_connection)
