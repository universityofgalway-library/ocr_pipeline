import os
import shutil
from utils.config import CoreConfig
from utils.log import LogActivities

class CheckEmptyFolder:
    """
    A utility class to check if specific folders are empty or contain any files/folders 
    apart from the '.keep' file.

    Attributes:
        folders (dict): A dictionary containing paths to required folders.
        json_folder (str): Path to the JSON folder as specified in the configuration.
        images_folder (str): Path to the images folder as specified in the configuration.
    """

    def __init__(self):
        """
        Initializes the CheckEmptyFolder class by loading folder paths from the configuration file.
        """
         
        core_config = CoreConfig()
        self.folders = core_config.requiredFolders()
        self.parameters = core_config.requiredValues()
        

        # Folders nmaes from config.py
        self.text_folder = self.folders["text_folder"]
        self.json_folder = self.folders["json_folder"]
        self.logs_folder = self.folders["logs_folder"]
        self.core_folders = self.folders["core_folders"]
        self.local_input_folder = self.folders["local_input_folder"]
        self.output_folder = self.folders["output_folder"]
        self.images_folder = self.folders["images_folder"]
        
        
        # Parameters from config.py 
        self.overwrite_files = self.parameters["overwrite_files"]
        self.clean_output_folder = self.parameters["clean_output_folder"]
        self.output_cleanup_folders = self.parameters["output_cleanup_folders"]
    

        # Logging initailisation has to come after logs folder name
        self.log_activity = LogActivities(self.logs_folder)

    def is_json_folder_empty(self) -> bool:
        """
        Checks if the JSON folder is empty or contains any directories other than '.keep'.

        Returns:
            bool: True if there are any directories in the folder (excluding '.keep'), False otherwise.
        """
        
        if os.path.exists(self.json_folder):
            # Check if there are any entries in the folder that are directories and not '.keep'
            folders_present = any(entry.is_dir() and entry.name != '.keep' for entry in os.scandir(self.json_folder))
            
            # Return True if there are only folders (excluding '.keep'), False otherwise
            return folders_present
        return False

    def is_images_folder_empty(self) -> bool:
        """
        Checks if the images folder is empty or contains any directories other than '.keep'.

        Returns:
            bool: True if there are any directories in the folder (excluding '.keep'), False otherwise.
        """
        
        if os.path.exists(self.images_folder):
            # Check if there are any entries in the folder that are directories and not '.keep'
            folders_present = any(entry.is_dir() and entry.name != '.keep' for entry in os.scandir(self.images_folder))
            
            # Return True if there are only folders (excluding '.keep'), False otherwise
            return folders_present
        return False
    
    def is_core_folder_empty(self) -> None:
        """
        Checks if the core folder is empty or contains empty directories other than '.keep'.

        Returns:
            void
        """
        for root, dirs, _ in os.walk(self.core_folders, topdown=False):
            for sub_dir in dirs:
                sub_dir_path = os.path.join(root, sub_dir)
                if self._is_folder_empty_(sub_dir_path):
                    print(f"Deleting empty directory: {sub_dir_path}")
                    self.log_activity.processing(f"Deleting empty directory: {sub_dir_path}")
                    os.rmdir(sub_dir_path)
                    
        # Check if the parent folder "core_folders" is empty or contains on a .keep file
        main_files  = os.listdir(self.core_folders)
        
        if main_files == [".keep"]:
            try:
                shutil.rmtree(self.core_folders)
            except OSError as e:
                print(f"Error deleting {self.core_folders}: {e}")
                self.log_activity.processing(f"Error deleting {self.core_folders}: {e}")
        else:
            try:
                os.rmdir(self.core_folders)         
            except OSError as e:
                print("Core folder contains non empty folder")
                self.log_activity.processing("Core folder contains non empty folder")
                
    def is_input_folder_empty(self) -> None:
        """
        Checks if the input folder is empty or contains empty directories other than '.keep'.

        Returns:
            void
        """
        for root, dirs, _ in os.walk(self.local_input_folder, topdown=False):
            for sub_dir in dirs:
                sub_dir_path = os.path.join(root, sub_dir)
                if self._is_folder_empty_(sub_dir_path):
                    print(f"Deleting empty directory: {sub_dir_path}")
                    self.log_activity.processing(f"Deleting empty directory: {sub_dir_path}")
                    os.rmdir(sub_dir_path)
                    
        # Check if the parent folder "core_folders" is empty or contains on a .keep file
        main_files  = os.listdir(self.local_input_folder)
        
        if main_files == [".keep"]:
            try:
                shutil.rmtree(self.local_input_folder)
            except OSError as e:
                print(f"Error deleting {self.local_input_folder}: {e}")
                self.log_activity.processing(f"Error deleting {self.local_input_folder}: {e}")
        else:
            try:
                os.rmdir(self.local_input_folder)         
            except OSError as e:
                print("Core folder contains non empty folder")
                self.log_activity.processing("Core folder contains non empty folder")
    
    def is_output_folder_structured(self) -> None:
        """
        Moves child directories from subdirectories in the output folder to the output folder,
        and deletes all empty subdirectories.
        
        For example, if you have:
        /output/subdirectory/children
        this moves "children" to /output, and then removes any now-empty directories.
        """
        # Move nested child directories (e.g., /output/subdirectory/child -> /output/child)
        for item in os.listdir(self.output_folder):
            subfolder_path = os.path.join(self.output_folder, item)
            if os.path.isdir(subfolder_path):
                # Look for directories inside each subdirectory
                for child in os.listdir(subfolder_path):
                    child_path = os.path.join(subfolder_path, child)
                    if os.path.isdir(child_path):
                        destination = os.path.join(self.output_folder, child)
                        if os.path.exists(destination):
                            # If the destination already exists, merge the contents
                            print(f"Merging directory: {child_path} into {destination}")
                            self.log_activity.processing(f"Merging directory: {child_path} into {destination}")
                            for child_item in os.listdir(child_path):
                                src_path = os.path.join(child_path, child_item)
                                
                                dest_path = os.path.join(destination, child_item)
                                if os.path.exists(dest_path):
                                    if not self.overwrite_files:
                                        # Without this, shutil.move() raises shutil.Error and stops the run
                                        print(f"Skipping {src_path}: {dest_path} already exists (overwrite turned off)")
                                        self.log_activity.overwrite(
                                            f"Skipped {src_path}: {dest_path} already exists (overwrite turned off)"
                                        )
                                        continue
                                    self._remove_path_(dest_path)
                                    self.log_activity.overwrite(f"Overwrote {dest_path} with {src_path}")

                                shutil.move(src_path, dest_path)

                            # Only remove the source folder if everything was moved out of it
                            if self._is_folder_empty_(child_path):
                                os.rmdir(child_path)
                        else:
                            # Otherwise, move the entire child directory
                            print(f"Moving directory: {child_path} to {destination}")
                            self.log_activity.processing(f"Moving directory: {child_path} to {destination}")
                            shutil.move(child_path, destination)

        # Remove any empty directories left in the output folder (excluding the output folder itself)
        for root, d, _ in os.walk(self.output_folder, topdown=False):
            if root == self.output_folder:
                continue
            if not os.listdir(root):  # If the directory is empty
                print(f"Deleting empty directory: {root}")
                self.log_activity.processing(f"Deleting empty directory: {root}")
                os.rmdir(root)
        
        if self.clean_output_folder:
            self._is_output_folder_clean_()


    """
    Private Methods
    """
    def _is_folder_empty_(self, folder_path) -> bool:
        """Check if a given folder is empty."""
        return not any(os.scandir(folder_path))

    @staticmethod
    def _remove_path_(path) -> None:
        """Delete a file, symlink or folder."""
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)

    def _is_output_folder_clean_(self) -> None:
        """
        Permanently delete the leftover folders listed in config.py
        ("output_cleanup_folders") from the top level of the output folder.
        """
        output_folder = os.path.realpath(self.output_folder)

        # Refuse to run against an obviously wrong output path
        protected = {os.path.realpath(p) for p in ("/", os.path.expanduser("~"), os.getcwd())}
        if output_folder in protected:
            message = f"Output cleanup skipped: refusing to delete inside {output_folder}"
            print(message)
            self.log_activity.error(message)
            return

        for folder in self.output_cleanup_folders:
            folder_path = os.path.realpath(os.path.join(output_folder, folder))

            # Only ever delete a direct child of the output folder
            if os.path.dirname(folder_path) != output_folder:
                self.log_activity.error(f"Output cleanup skipped unsafe entry: {folder!r}")
                continue

            if os.path.isdir(folder_path):
                print(f"Deleting folder: {folder_path}")
                self.log_activity.processing(f"Deleting folder: {folder_path}")
                shutil.rmtree(folder_path)

