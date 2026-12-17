#!/usr/bin/env python3
"""
Upload OCR results to the DAMS ingest bucket on S3, and check what has been ingested.

    python dams.py upload <output folder> --dams test [--dry-run]
    python dams.py check p183_0002_d081.xml --folder ingested --dams prod
    python dams.py list --folder failed --from-date 2026-12-01 --dams prod
    python dams.py status <output folder> --dams prod
    python dams.py --help

The same as the standalone uploader (utils/dams.py), but with the environment-variable names from
utils/config.py (dams_environments) and upload logs in the pipeline's logs folder.
To upload straight after an OCR run, use main.py --upload test|prod instead.
"""
import sys

from utils import dams
from utils.config import CoreConfig, RUN_TIMESTAMP

if __name__ == "__main__":
    sys.exit(dams.main(
        log_dir=CoreConfig.requiredFolders()["logs_folder"],
        stamp=RUN_TIMESTAMP,
        environments=CoreConfig.requiredValues().get("dams_environments", dams.ENVIRONMENTS),
        prog="dams.py",
    ))
