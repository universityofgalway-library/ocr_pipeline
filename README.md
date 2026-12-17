# Textract OCR Processing and File Sorting Script

This script automates the process of Optical Character Recognition (OCR) on images and organises the resulting files into appropriate directories. The script utilises AWS Textract for OCR and performs several key steps including configuration setup, image selection, OCR processing, and file sorting.

## Features

- **Folder Verification:** Ensures that all required folders are present and configured correctly using the `CoreConfig` class.
- **OCR Processing:** Performs OCR on images located in the input folder using the `TextractOCR` class.
- **File Sorting:** Organises the processed OCR output files into appropriate directories using the `SortOCR` class.
- **Error Handling:** Implements retry logic for robust execution, with logging of any errors encountered during the process in either Json or Txt format.
- **ALTO XML Generation:** Generates ALTO XML files post-OCR processing.

## Classes

- **`CoreConfig`:** Manages configuration settings and folder paths. Ensures all necessary folders are available.
- **`TextractOCR`:** Handles OCR operations using AWS Textract.
- **`SortOCR`:** Organises OCR output files into the correct directories.
- **`LogActivities`:** Manages logging activities, capturing both routine operations and errors.
- **`AltoGenerator`:** Generates ALTO XML files from OCR output.
- **`LibNas`:** Manages file transfers to and from a network-attached storage (NAS) system, this can also serve as just the output and input, and does not have to be used with LibNas.
- **`CheckEmptyFolder`:** Monitors the status of folders to ensure they are not empty before processing.
- **`JsonLogger`:** Generates logs in Json format.


## Usage

1. **Run the Script:**
   - The script can be executed directly. It will automatically verify the necessary folders, process images using OCR, sort the results, and handle any errors with retry logic.

2. **OCR Process:**
   - The script selects images from the input folder and processes them using AWS Textract.
   - The results are sorted and organised into folders as per the configuration.

3. **Retry Logic:**
   - If errors are encountered, the script will log the error, wait for a specified delay, and retry the process up to a maximum number of retries.

4. **Finalisation:**
   - After processing, the script returns the processed files to the NAS storage.

## To run script: 
- Optionally, set up a virtual environment before running the installer to avoid conflicts with other projects.
- Ensure you have all the libraries listed in the requirements.txt file installed by running:

```bash
pip install -r requirements.txt

```bash
python main.py
```

## Command-line options

Input and output folders can be given on the command line. Anything not given is taken from `utils/config.py` (`input_folder` / `output_folder`), so running without options works as before. In a normal run, an `--output` folder that doesn't exist yet is created. With `--update` or `--rebuild`, `--output` must be an existing folder of processed projects.

```bash
python main.py                                        # folders from config.py
python main.py --input "D:/scans/batch_26" --output "D:/ocr_output/batch_26"
python main.py --help                                 # all options
```

## Adding pages to existing projects (`--update`)

Use this when new images are added to a project, or when previously failed images have been reprocessed.

```bash
python main.py --update --input "D:/new_pages" --output "D:/ocr_output/0026_p155_miller_outputs_2026-12-02" --dry-run
python main.py --update --input "D:/new_pages" --output "D:/ocr_output/0026_p155_miller_outputs_2026-12-02"
python main.py --update --input "D:/new_pages" --output "D:/ocr_output/0026_p155_miller_outputs_2026-12-02" --delete-processed
```

- `--output` is the folder that holds the processed projects (one folder per project, each with `jpg/`, `json/`, `txt/` and the project's XML).
- A page belongs to the project named by everything before the last `-` in its file name: `p155_0020_0001_0002_d001-0003.jpg` goes into the project folder `p155_0020_0001_0002_d001`.
- Each new page is OCRed, its `jpg`, `json` and `txt` are added to the project, and the project's ALTO XML is rebuilt from scratch from all of its pages, in page order.
- A page that already exists (e.g. a reprocessed failed image) is overwritten. If the new image has a different extension, the old image is removed.
- The previous XML is kept as `<project>.xml.bak`. If the rebuild fails, the existing XML is left as it was.
- Images whose name doesn't match a project folder are not processed; they stay in the input folder and are listed in the report.
- By default, images in the input folder are never moved or deleted. Add `--delete-processed` to delete each image from the input folder once its page has been added to its project and the project's XML has been rebuilt; any subfolder left empty by the deletions is removed too, including nested ones (a folder holding only system files such as `Thumbs.db`, `desktop.ini` or `.DS_Store` counts as empty). Folders that were already empty before the run, and the input folder itself, are kept. Images that failed OCR, have no matching project, are duplicates (the same page name found twice in the input; only the first one, in folder and file name order, is used), or belong to a project whose update failed are kept, so after the run the input folder holds only what still needs attention. An image is only deleted if its copy is in the project's `jpg` folder with the same size. With `--dry-run`, the report lists what would be deleted. `--delete-processed` only works with `--update`.
- The input folder and the projects folder must be separate (neither inside the other); update mode stops with an error otherwise.
- Pages that fail OCR or have low confidence go to `failed_jobs_YYYY-MM-DD/jpg`, as in a normal run.
- At the end, a report lists the pages added and replaced in each project, the XMLs rebuilt, any gaps in page numbers, and any skipped files. It is also written to the run's `logs/processing_YYYY-MM-DD_HH-MM-SS.log`.
- `--dry-run` shows what would happen without running OCR or changing anything in the input or project folders.
- **Projects on LibNAS are updated via a local copy, automatically.** If the projects folder path starts with `Z:` or contains `10.80.210.50` (e.g. `\\10.80.210.50\...`), each project being updated is copied to this machine (into `core_folders/update_work`), updated there, and the changed files and new XML are copied back; the local copy is then deleted. Any other path is treated as a local folder and updated directly. The list of LibNAS locations is `libnas_locations` in `config.py`. With `--rebuild`, this means every project in the folder is copied down and back, one at a time.
- Update mode never runs the output reorganising or cleanup steps of a normal run, so other projects in the folder are not touched.
- At the end of every run (normal, `--update` or `--rebuild`, including dry runs and runs that stop with an error), all empty local working folders are removed: `core_folders` and its subfolders, `input`, and the day's `failed_jobs_YYYY-MM-DD` folder. Folders that still hold files, such as images that failed OCR, are kept.

## Rebuilding XML for existing projects (`--rebuild`)

Rebuilds the ALTO XML of every project in the output folder from the files already there. No OCR is run, so there is no Textract cost. Use it to bring older projects up to the current XML format (element IDs, space positions).

```bash
python main.py --rebuild --output "D:/ocr_output/0026_p155_miller_outputs_2026-12-02" --dry-run
python main.py --rebuild --output "D:/ocr_output/0026_p155_miller_outputs_2026-12-02"
```

## Uploading to the DAMS

The XML and TXT files the pipeline produces can be uploaded to the DAMS ingest bucket on S3. The DAMS picks up files from the bucket's `new` folder and moves each one to `ingested` or `failed`. Uploading a file again replaces the DAMS copy (the DAMS keeps a backup of the old one).

### Straight after a run (`--upload`)

```bash
python main.py --input "D:/scans/batch_26" --output "D:/ocr_output/batch_26" --upload test
python main.py --update --input "D:/new_pages" --output "D:/ocr_output/batch_26" --upload prod
python main.py --rebuild --output "D:/ocr_output/batch_26" --upload prod
```

- A normal run uploads the projects delivered by that run: each project's XML and its page TXT files. Older projects already in the output folder are not uploaded.
- `--update` uploads each updated project's rebuilt XML, plus the TXT of every page that was added or replaced.
- `--rebuild` uploads the rebuilt XML of every project.
- Projects that failed, or were skipped for unavailable assets, are never uploaded.
- The DAMS credentials are checked before any OCR starts, so a mistake in `.env` stops the run straight away.
- With `--dry-run` nothing is uploaded; the run reports how many files would be.
- There is no default environment: nothing goes to prod unless you type `--upload prod`.

### Working with the bucket directly (`dams.py`)

```bash
python dams.py upload "D:/ocr_output/batch_26" --dams test [--dry-run] [--type xml|txt|both]
python dams.py check p183_0002_d081.xml --folder ingested --dams prod
python dams.py list --folder failed --from-date 2026-12-01 --dams prod
python dams.py status "D:/ocr_output/batch_26" --dams prod
```

- `status` shows, for each project in a local output folder, whether its files were ingested, failed, are still waiting in `new`, or weren't found. If a file is in several folders (e.g. it failed, then was re-uploaded and ingested), its most recent copy counts. "Not found" can also mean the files were ingested and have since been cleaned out of the DAMS folders.
- `--dams` defaults to `test`.
- `utils/dams.py` doesn't depend on the rest of the pipeline, so a copy of it also works as a standalone script (`python dams_uploader.py upload ...`); standalone, it writes its logs to the folder it's run from.

### Credentials

The DAMS uses its own keys, separate from Textract's. Set them as environment variables or in `.env`:

| | Access key | Secret key | Bucket | Region (optional) |
|---|---|---|---|---|
| `test` | `AWS_ACCESS_KEY_ID_PP` | `AWS_SECRET_ACCESS_KEY_PP` | `S3_BUCKET_PP` | `AWS_REGION_PP` |
| `prod` | `AWS_ACCESS_KEY_ID_PROD` | `AWS_SECRET_ACCESS_KEY_PROD` | `S3_BUCKET_PROD` (or `S3_BUCKET`) | `AWS_REGION_PROD` |

The names can be changed in `dams_environments` in `config.py`. `--bucket` overrides the bucket name.

### Upload log

Each upload writes `logs/uploaded_projects_YYYY-MM-DD_HH-MM-SS.log`, with the file counts, any errors, and the projects that were uploaded completely, one per line. A project with an upload error is listed separately and not counted as uploaded.

## CoreConfig Class

## Overview

The `CoreConfig` class is designed to manage the configuration settings and folder paths required for the OCR processing pipeline. This class handles the creation of necessary folders and provides configuration values used throughout the pipeline.

`make changes to it with caution`

## Key Features

- **`Folder Verification`**: Ensures that all required folders exist and creates them if necessary.
- **`Configuration Management`**: Provides essential configuration settings such as retry limits, file extensions, and confidence thresholds.
- **`Customisable Paths`**: Allows customisation of input and output paths to suit your project's needs.

## Folder Paths

The `CoreConfig` class defines a set of folder paths required for the OCR process. These paths are returned as a dictionary by the `requiredFolders` method. 

### Default Folder Structure

Below is the default folder structure created and managed by the `CoreConfig` class:

- `local_input_folder`: Local working copy of the input images (copied from `input_folder`), the entry point to the pipeline.
- `core_folders`: Base path for core folders, containing all subsequent folders.
- `logs_folder`: Path for log files (see [Logs and failed jobs](#logs-and-failed-jobs)).
- `json_folder`: Path for JSON files.
- `images_folder`: Path for image files.
- `json_sorter`: Path for sorted JSON files.
- `failed_jobs_folder`: Everything that failed on a given day: `failed_jobs_YYYY-MM-DD`.
- `failed_folder`: Batches whose ALTO generation failed (`failed_jobs_YYYY-MM-DD/alto`).
- `images_sorter`: Path for sorted image files.
- `failed_ocr_folder`: Images that failed OCR (`failed_jobs_YYYY-MM-DD/jpg`).
- `processed_folder`: Path for successfully processed files.
- `low_confidence_folder`: Images with low OCR confidence (`failed_jobs_YYYY-MM-DD/jpg`).

### Projects with unavailable assets

Projects with unavailable assets are not sent to Textract. Such a project usually comes as two copies whose names differ only by a trailing `x`:

- `p183_0002_d081x`: all the original images; never made public.
- `p183_0002_d081`: the public copy, with placeholders for the unavailable assets.

Neither copy is worth OCRing. The pipeline skips any project whose name ends in `x`, together with its copy without the `x` if that is in the input too. A page's project is everything before the last `-` in its file name, so `p183_0002_d081x-0001.jpg` belongs to `p183_0002_d081x`. This applies to normal runs and to `--update`:

- The skipped images are left where they are in the input folder (`--delete-processed` doesn't delete them).
- Each skipped project gets one line in the run's processing log, e.g. `Skipped project p183_0002_d081: unavailable assets, not sent to Textract (6 file(s) in p183_0002_d081, p183_0002_d081x)`. Update mode also lists them in its end-of-run report.
- The project names are listed, one per line and without the `x`, in `logs/unavailable_assets_projects_YYYY-MM-DD_HH-MM-SS.log`. Only projects are listed, not individual pages. The file is only written when something was skipped.

The suffix is `unavailable_assets_suffix` in `config.py` (default `"x"`, lowercase).

### Logs and failed jobs

Each run writes its own set of log files to `logs/`, named with the date and time the run started, just before the extension:

```
logs/
├── processing_2026-12-09_17-22-05.log
├── errors_2026-12-09_17-22-05.log
├── sorting_2026-12-09_17-22-05.log
├── avg_confidence_score_2026-12-09_17-22-05.log
├── overwrite_2026-12-09_17-22-05.log
├── failed_jobs_log_2026-12-09_17-22-05.json   # which files failed, and why
├── uploaded_projects_2026-12-09_17-22-05.log   # DAMS uploads (with --upload or dams.py upload)
└── unavailable_assets_projects_2026-12-09_17-22-05.log   # projects skipped for unavailable assets
```

Anything that fails goes into one folder per day, named with the date the run started, next to `logs/`:

```
failed_jobs_2026-12-09/
├── alto/   # batches whose ALTO XML could not be generated
└── jpg/    # images that failed OCR or had low confidence
```

Empty folders are removed at the end of each run, so `failed_jobs_YYYY-MM-DD` only remains on days when something failed.

### Customising Input and Output Paths

The `CoreConfig` class also includes the paths of the input and output folders, which can be on the LibNAS system (`input_folder` and `output_folder`; called `libnas_input` and `libnas_output` before). They can also be given on the command line with `--input` and `--output`. For example:

```python
"input_folder": r"z:\\OCR outputs\\p155_kerby_miller\\Letters\\ocr_test\\input",
"output_folder": r"z:\\OCR outputs\\p155_kerby_miller\\Letters\\ocr_test\\output",
```
Make changes to match your desire path on LIBNAS.