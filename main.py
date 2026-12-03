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
    python main.py --update [--input IN] [--output PROJECTS] [--dry-run] [--work-locally]
    python main.py --rebuild [--output PROJECTS] [--dry-run] [--work-locally]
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
        epilog="Paths not given on the command line are taken from utils/config.py (libnas_input / libnas_output).",
    )
    parser.add_argument("--input", metavar="FOLDER",
                        help="folder with the images to process (default: libnas_input in config.py)")
    parser.add_argument("--output", metavar="FOLDER",
                        help="folder for the results; with --update or --rebuild, the folder with the processed "
                             "projects (default: libnas_output in config.py)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--update", action="store_true",
                      help="add new or reprocessed pages to existing projects in the output folder and rebuild their ALTO XML")
    mode.add_argument("--rebuild", action="store_true",
                      help="rebuild the ALTO XML of every project in the output folder from its existing files (no OCR)")
    parser.add_argument("--dry-run", action="store_true",
                        help="with --update or --rebuild: only report what would happen")
    parser.add_argument("--work-locally", action="store_true",
                        help="with --update or --rebuild: update a local copy of each project and copy the changes back "
                             "(useful on LibNAS; default: update_work_locally in config.py)")
    args = parser.parse_args(argv)

    if (args.dry_run or args.work_locally) and not (args.update or args.rebuild):
        parser.error("--dry-run and --work-locally can only be used with --update or --rebuild")
    if args.rebuild and args.input:
        parser.error("--rebuild doesn't use --input; it only reads the projects in --output")
    for name in ("input", "output"):
        folder = getattr(args, name)
        if folder and not os.path.isdir(folder):
            parser.error(f"--{name} folder does not exist: {folder}")
    return args


def run_update_mode(args):
    from utils.update import ProjectUpdater

    folders = CoreConfig.requiredFolders()
    projects_folder = folders["libnas_output"]
    if not os.path.isdir(projects_folder):
        sys.exit(f"Projects folder does not exist: {projects_folder}")
    if args.update and not os.path.isdir(folders["libnas_input"]):
        sys.exit(f"Input folder does not exist: {folders['libnas_input']}")

    # Create the local working and log folders (both paths above already exist)
    CoreConfig().verifyFolders()

    updater = ProjectUpdater(work_locally=True if args.work_locally else None, dry_run=args.dry_run)
    report = updater.run_update() if args.update else updater.run_rebuild()
    if report["errors"]:
        sys.exit(1)


def run_pipeline():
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
    input_folder =folders["input_folder"]

    retry_count = 0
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
    textract_ocr.select_image(input_folder)

    sort_ocr.start_sorting()
    

    while retry_count < max_retries:
        try:
            while check.is_json_folder_empty() and check.is_images_folder_empty():
                current_datetime = datetime.now()
                print(f'Grab a cup of coffee, I am still running ... {current_datetime} ') 
                log_activity.processing(f'Grab a cup of coffee, I am still running ... {current_datetime} ')
                
                # Begin ALTO XML generation
                AltoGenerator()  
            
                time.sleep(3)
            else:
                current_datetime = datetime.now()
                log_activity.error(f'The Pipeline failed to run, because the JSON / Images folder is empty ... {current_datetime} ')
                break  # Exit the retry loop if successful
        except (ValueError, FileNotFoundError) as e:
            log_activity.error(f"Error encountered: {e}")
            retry_count += 1
            if retry_count < max_retries:
                log_activity.error(f"Retrying in {retry_delay} seconds...")
                time.sleep(retry_delay)
    else:
        log_activity.error(f"Failed to run after {max_retries} retries. Exiting.")

    # Return processed files to libNas
    libnas.send_to_libnas()
    
    # Clean up core folders & input folder and output folder along with their respective empty sub directories
    check.is_core_folder_empty()
    check.is_input_folder_empty()
    check.is_output_folder_structured()


if __name__ == '__main__':
    args = parse_args()

    # Command-line paths take priority over config.py
    CoreConfig.set_path_overrides(input_path=args.input, output_path=args.output)

    if args.update or args.rebuild:
        run_update_mode(args)
    else:
        run_pipeline()
