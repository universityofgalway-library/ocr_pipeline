import os
from datetime import datetime

# Set once, when the pipeline starts, so every log file and folder from one run carries the
# same date/time, even if the run continues past midnight.
RUN_STARTED = datetime.now()
RUN_DATE = RUN_STARTED.strftime("%Y-%m-%d")                # used in the failed_jobs folder name
RUN_TIMESTAMP = RUN_STARTED.strftime("%Y-%m-%d_%H-%M-%S")  # used in log file names (no ":" on Windows)


class CoreConfig:
    """
    A class to manage configuration settings and folder paths required for the OCR processing pipeline.
    """

    # Input/output paths given on the command line (see main.py). They take priority over
    # input_folder / output_folder below; when they are not given, the values below are used.
    _path_overrides = {}

    @classmethod
    def set_path_overrides(cls, input_path=None, output_path=None) -> None:
        """
        Use these input/output folders instead of input_folder / output_folder from this file.
        Arguments left as None keep the value from this file.
        """
        cls._path_overrides = {}
        if input_path:
            cls._path_overrides["input_folder"] = os.path.abspath(input_path)
        if output_path:
            cls._path_overrides["output_folder"] = os.path.abspath(output_path)
    def __init__(self):
        """
        Initialises the coreConfig() class and retrieves folder and configuration details.
        """
        self.folders = self.requiredFolders()
        self.config = self.requiredValues()

    def verifyFolders(self) -> None:
        """
        Checks the existence of a list of required folders and creates any that do not exist.

        This function retrieves a dictionary of folder paths from the `requiredFolders` function.
        It iterates over the dictionary, checking each folder path to see if it exists. If a folder
        does not exist, it is created. 

        Returns:
            None: This function does not return any value.
        """
        for _, path in self.folders.items():  # Iterate over key-value pairs
            if not os.path.exists(path):
                os.makedirs(path, exist_ok=True)
                print(f"Created folder: {path}")

    @staticmethod
    def requiredValues() -> dict: 
        """
        Returns a dictionary of required configuration values.

        The dictionary includes:
            - low_confidence_threshold: Integer threshold for low confidence.
            - output_extension_json: File extension for output files.
            - image_extensions: Tuple of supported image file extensions.

        Returns:
            dict: Dictionary with configuration settings.
        """
        return {
            "retry_delay" : 10,
            "max_retries" : 500, 
            "low_confidence_threshold" : 50, # Change to match the prefered avg confidence threshold 
            "rename_failed_json" : "json",
            "rename_failed_image" : "jpg",
            "rename_failed_text" : "txt",
            "output_extension_json" : ".json",
            "output_extension_text" : ".txt",
            "overwrite_files" : True, # False to skip file overwrite

            # Projects with unavailable assets are not sent to Textract: any project whose name ends
            # with this suffix (p183_0002_d081x), and its counterpart without it (p183_0002_d081).
            # They are listed in logs/unavailable_assets_projects_<date>_<time>.log.
            "unavailable_assets_suffix" : "x",

            # DAMS ingest bucket (dams.py and main.py --upload test|prod): the environment variables
            # (or .env entries) holding each environment's credentials, bucket and optional region.
            # For the bucket, the first variable that is set is used. These keys are separate from
            # the Textract ones (AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_REGION).
            "dams_environments" : {
                "prod": {"access_key": "AWS_ACCESS_KEY_ID_PROD", "secret_key": "AWS_SECRET_ACCESS_KEY_PROD",
                         "bucket": ("S3_BUCKET_PROD", "S3_BUCKET"), "region": "AWS_REGION_PROD"},
                "test": {"access_key": "AWS_ACCESS_KEY_ID_PP", "secret_key": "AWS_SECRET_ACCESS_KEY_PP",
                         "bucket": ("S3_BUCKET_PP",), "region": "AWS_REGION_PP"},
            },

            # After restructuring, PERMANENTLY delete these folders from the top level
            # of output_folder. Set clean_output_folder to False to keep them.
            "clean_output_folder" : True,
            "output_cleanup_folders" : ("json", "txt", "jpg"),

            # Update mode (main.py --update / --rebuild): a projects folder on LibNAS is not edited
            # directly. Each affected project is copied to this machine, updated there, and the
            # changes are copied back. A path counts as LibNAS if it starts with one of these
            # drive letters (e.g. "Z:") or contains one of these servers (e.g. \\10.80.210.50\...).
            # Any other path is treated as a local folder and updated directly.
            "libnas_locations" : ("10.80.210.50", "Z:"),
            "image_extensions": ('.TIF', '.png', '.jpg', '.jpeg'),


            # Error messages for logging
            "low_confidence_error_message": "Low confidence score error",
            "exception_save_error_message": "Error saving file",
            "ocr_processing_error_message": "OCR processing error",
            
        }

    @staticmethod
    def requiredFolders() -> dict:
        """
        Returns a dictionary of required folder paths for the project.

        The dictionary includes:
            - local_input_folder: Local working copy of the input images (copied from input_folder), the entry point to the pipeline.
            - input_folder: Folder with the images to process (can be on LibNAS). Can be overridden with --input.
            - output_folder: Folder the results are delivered to (can be on LibNAS). Can be overridden with --output.
            - core_folders: Base path for core folders, all folders below this exists within the core folder.
            - logs_folder: Path for log files.
            - json_folder: Path for JSON files.
            - images_folder: Path for image files.
            - json_sorter: Path for sorted JSON files.
            - failed_folder: Path for failed processing files.
            - images_sorter: Path for sorted image files.
            - failed_ocr_folder: Path for files with failed OCR.
            - processed_folder: Path for successfully processed files.
            - low_confidence_folder: Path for files with low OCR confidence.

        Returns:
            dict: Dictionary mapping folder names to their paths.
        """
        root_folder = "core_folders"
        # FOLDERS BENEATH ARE CREATED AUTOMATICALLY
        # NAMES CAN BE CHANGED IF REQUIRED, KEYS CANNOT
        folders = {
            "local_input_folder": "input",
            "processed_folder": f"{root_folder}/success_alto",
            # core folders below
            "core_folders": root_folder,
            "logs_folder": f"logs",
            # Everything that failed on a given day, outside core_folders so core_folders can
            # always be removed at the end of a run. One folder per day: failed_jobs_YYYY-MM-DD
            "failed_jobs_folder": f"failed_jobs_{RUN_DATE}",
            "text_folder": f"{root_folder}/txt",
            "json_folder": f"{root_folder}/json",
            "images_folder": f"{root_folder}/images",
            "json_sorter" : f"{root_folder}/json_sorter",
            "text_sorter" : f"{root_folder}/text_sorter",
            "failed_folder": f"failed_jobs_{RUN_DATE}/alto",
            "images_sorter" : f"{root_folder}/images_sorter",
            "failed_ocr_folder": f"failed_jobs_{RUN_DATE}/jpg",
            "low_confidence_folder": f"failed_jobs_{RUN_DATE}/jpg",
            
            # Paths to the input and output folders 
            # Сan be on the local machine / server / LibNAS 
            # NB! LibNAS causes timeout issues
            "input_folder" : r"/Users/chidie/Projects/python/ocr_pipeline/bug_test", 
            # OUTPUT MUST BE AN ABSOLUTE PATH!
            "output_folder" : r"/Users/chidie/Projects/python/ocr_pipeline/output", 
        }

        # Command-line --input / --output take priority over the two paths above
        folders.update(CoreConfig._path_overrides)
        return folders







