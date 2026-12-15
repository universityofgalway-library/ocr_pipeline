import os
import json
import math
import shutil
from PIL import Image
from utils.config import CoreConfig
from utils.log import LogActivities
from utils.fileops import move_into
from xml.dom.minidom import parseString
from xml.etree.ElementTree import Element, SubElement, tostring


class AltoGenerator():

    def __init__(self, run: bool = True):

        """
        Initialise the AltoGenerator class with required folder paths and parameters from the config file.

        Args:
            run (bool): Process the core JSON folder straight away (the normal pipeline).
                Set to False to only use build_project_alto(), as update mode does.
        """

        # Initialisation of required folders and parameters
        core_config = CoreConfig()
        self.folders = core_config.requiredFolders()
        self.parameters = core_config.requiredValues()
        
        # Folders names from config.py
        self.logs_folder = self.folders["logs_folder"]
        self.json_folder = self.folders["json_folder"]
        self.text_folder = self.folders["text_folder"]
        self.failed_folder = self.folders["failed_folder"]
        self.images_folder = self.folders["images_folder"]
        self.processed_folder = self.folders["processed_folder"]
        
        # Parameters from config.py 
        self.overwrite_files = self.parameters["overwrite_files"]
        self.image_extensions = self.parameters["image_extensions"]
        self.output_extension_json = self.parameters["output_extension_json"]
        self.output_extension_text = self.parameters["output_extension_text"]
        self.rename_failed_json = self.parameters["rename_failed_json"]
        self.rename_failed_image = self.parameters["rename_failed_image"]
        self.rename_failed_text = self.parameters["rename_failed_text"]
        self.low_confidence_threshold = self.parameters["low_confidence_threshold"]

        # Logging initailisation has to come after logs folder name
        self.log_activity = LogActivities(self.logs_folder)


        if run:
            self.process_files(self.json_folder, self.failed_folder, self.images_folder, self.text_folder, self.image_extensions, self.processed_folder)

    def process_files(self, json_folder, failed_folder, images_folder, text_folder, image_extensions, processed_folder):
   
            # List all folders in the json folder sorted in alphabetical order
            json_folders = sorted([d for d in os.listdir(json_folder) if os.path.isdir(os.path.join(json_folder, d))], reverse=True)
            
            # Throw an Exception and stop script if the json folder is empty
            if not json_folders:
                raise FileNotFoundError("No folders found in the json directory.")
                # return
            
            # Get the top folder from the sorted json folder
            top_json_folder = json_folders[0]
            top_json_folder_path = os.path.join(json_folder, top_json_folder) 
            top_images_folder_path = os.path.join(images_folder, top_json_folder) 
            top_text_folder_path = os.path.join(text_folder, top_json_folder) 
        
            
            subfolder_top_json_folder =  sorted([subfolders for subfolders in os.listdir(top_json_folder_path) if os.path.isdir(os.path.join(top_json_folder_path, subfolders))], reverse=True)
        
            for subfolder in subfolder_top_json_folder:
                text_subfolder_path = os.path.join(top_text_folder_path, subfolder)
                json_subfolder_path = os.path.join(top_json_folder_path, subfolder)
                image_subfolder_path = os.path.join(top_images_folder_path, subfolder)

                # Path to the new failed folder based on the subdirectory
                new_failed_folder = os.path.join(failed_folder, top_json_folder)
            
                # Check if the sub directories directory match
                image_subdirs = os.listdir(top_images_folder_path)
                json_subdirs =os.listdir(top_json_folder_path)
                # text_subdirs =os.listdir(top_text_folder_path)
                missing_dir = set(image_subdirs) ^ set(json_subdirs)

                # Move missing subfolder to failed folder
                if missing_dir:
                    for folder in missing_dir:
                        os.makedirs(new_failed_folder, exist_ok=True)
                        if os.path.exists(os.path.join(top_images_folder_path, folder)):              
                            old_path = os.path.join(top_images_folder_path,folder)
                            new_path = old_path + '_image'
                            os.rename(old_path, new_path)
                            move_into(new_path, new_failed_folder, self.log_activity)

                        if os.path.exists(os.path.join(top_text_folder_path, folder)):
                            move_into(os.path.join(top_text_folder_path,folder), new_failed_folder, self.log_activity)

                        if os.path.exists(os.path.join(top_json_folder_path, folder)):
                            move_into(os.path.join(top_json_folder_path,folder), new_failed_folder, self.log_activity)

                # Extract all JSON file names (without extension) from the current subfolder
                json_files = sorted((os.path.splitext(f)[0] for f in os.listdir(json_subfolder_path) if f.endswith(self.output_extension_json)), key=self.page_sort_key)

                # Code to move JSON and images to failed folder if either fails
                if not json_files:

                    # create a parent folder in the failed folder if it does not exist
                    os.makedirs(new_failed_folder, exist_ok=True)
                    move_into(os.path.join(json_folder, top_json_folder), new_failed_folder, self.log_activity)

                    # check the images folders if the same folder exist and move its
                    if os.path.exists(image_subfolder_path):
                        new_image_folder_name = os.path.join(image_subfolder_path + '_image')
                        move_into(new_image_folder_name, new_failed_folder, self.log_activity)

                    # check the text folders if the same folder exist and move its
                    if os.path.exists(text_subfolder_path):
                        new_text_folder_name = os.path.join(text_subfolder_path + '_text')
                        move_into(new_text_folder_name, new_failed_folder, self.log_activity)


                    raise FileNotFoundError("No JSON files found in the sub folder.")
                else:
                    # If no equivalent image file is found, move the exisiting json and text folder to failed folder
                    if not os.path.exists(image_subfolder_path):
                        # create a parent folder in the failed folder if it does not exist
                        os.makedirs(new_failed_folder, exist_ok=True)

                        move_into(os.path.join(image_subfolder_path, '_images'), new_failed_folder, self.log_activity)
                        move_into(os.path.join(text_subfolder_path, '_text'), new_failed_folder, self.log_activity)
                        move_into(os.path.join(json_folder, top_json_folder), new_failed_folder, self.log_activity) # Move the JSON folder

                        raise FileNotFoundError("No corresponding folder found in the images directory.") 
                    else:
                        # Creates a list of images from the images folders for further extraction
                        image_files = [os.path.splitext(f)[0] for f in os.listdir(image_subfolder_path) if f.endswith(image_extensions)]
                        text_files = [os.path.splitext(f)[0] for f in os.listdir(text_subfolder_path) if f.endswith(self.output_extension_text)]
        
                        
                        # Splits the files/images name from the extension for comparison
                        json_file_names = {os.path.splitext(f)[0] for f in json_files}
                        image_file_names = {os.path.splitext(f)[0] for f in image_files}
                        text_file_names = {os.path.splitext(f)[0] for f in text_files}
                    
                                
                        # Stops the script and move the json/image/text folder to the failed folder
                        if len(json_files) != len(image_files) or json_file_names != image_file_names:
                            # Create parant folder in sub directory
                            os.makedirs(new_failed_folder, exist_ok=True)
                            old_path = os.path.join(top_json_folder_path, subfolder)
                            # Move content for subdirectory to failed folder
                            move_into(old_path, new_failed_folder, self.log_activity)

                            # os.rename(os.path.join(new_failed_folder, top_json_folder_path), new_path)
                            old_path = os.path.join(top_images_folder_path, subfolder)
                            new_path = old_path +  '_image'
                            os.rename(old_path, new_path)  
                            move_into(new_path, new_failed_folder, self.log_activity)

                            old_path = os.path.join(top_text_folder_path, subfolder)
                            new_path = old_path +  '_text'
                            os.rename(old_path, new_path)  
                            move_into(new_path, new_failed_folder, self.log_activity)
                            

                            raise ValueError("Mismatch in number of files or names between JSON and images folder.")
            
                        # Generate the ALTO XML file
                        stripped_subfolder_name = subfolder.replace("(", "").replace(")", "")
                        
                        # Create the output directory if it doesn't exist
                        output_dir = os.path.join(processed_folder, top_json_folder, subfolder)
                        if not os.path.exists(output_dir):
                            os.makedirs(output_dir)
                    
                        output_file = os.path.join(processed_folder, top_json_folder,subfolder,f"{stripped_subfolder_name.split('-')[0].replace(' ','')}.xml")
                        
                        
                        # Begin generating the ALTO XML file
                        self.generate_alto_xml(json_files, output_file, top_json_folder, subfolder)
                        # return 
                    
                        # Create a new folder in the success directory with the original JSON folder name
                        processed_json_folder = os.path.join(processed_folder, top_json_folder, subfolder)
                        os.makedirs(processed_json_folder, exist_ok=True)

                        # Rename and move the JSON, Text and image folders
                        json_renamed_folder = os.path.join(processed_json_folder, self.rename_failed_json)
                        image_renamed_folder = os.path.join(processed_json_folder, self.rename_failed_image)
                        text_renamed_folder = os.path.join(processed_json_folder, self.rename_failed_text)

                        # try:
                        os.rename(json_subfolder_path, json_renamed_folder)
                        os.rename(image_subfolder_path, image_renamed_folder)
                        os.rename(text_subfolder_path, text_renamed_folder) 
                        # except FileExistsError:
                        #     if self.overwrite_files:
                        #         os.remove(os.join(output_directory, filename))
                        #         self.log_activity.overwrite(f"File {filename} was overwritten input folder: {output_directory}")
                        #     else:
                        #         self.log_activity.overwrite(f"File {filename} already exist in pipeline input folder, (overwrite turned off): {output_directory}")  
                        # except Exception as e:
                        #     self.log_activity.error(f"An error occurred while moving {filename} : {str(e)}")

                        print(f"Processing completed successfully for {top_json_folder}")
                        self.log_activity.processing(f"Processing completed successfully for {top_json_folder}")
                        

            # Check if the folder exists and is empty
            if os.path.exists(top_json_folder_path) and len(os.listdir(top_json_folder_path)) == 0:
                os.rmdir(top_json_folder_path)

            if os.path.exists(top_images_folder_path) and len(os.listdir(top_images_folder_path)) == 0:
                os.rmdir(top_images_folder_path)

            if os.path.exists(top_text_folder_path) and len(os.listdir(top_text_folder_path)) == 0:
                os.rmdir(top_text_folder_path)


    def generate_alto_xml(self, json_files, output_file, top_json_folder, subfolder):
        """
        Build the ALTO XML for one project from the pipeline's core JSON and images folders.
        """
        json_dir = os.path.join(self.json_folder, top_json_folder, subfolder)
        image_dir = os.path.join(self.images_folder, top_json_folder, subfolder)
        pages = [
            (json_file, os.path.join(json_dir, json_file + self.output_extension_json), self.find_image(image_dir, json_file))
            for json_file in json_files
        ]
        self.write_alto(pages, output_file)

    def build_project_alto(self, project_dir: str, output_file: str) -> list:
        """
        Build the ALTO XML for a finished project folder, from scratch, using every page in its
        json/ folder and the matching images in its jpg/ folder (folder names from config.py).

        Args:
            project_dir (str): The project folder, e.g. <output>/p155_0020_0001_0002_d001.
            output_file (str): Where to write the XML.
        Returns:
            list: The page names written, in page order.
        """
        json_dir = os.path.join(project_dir, self.rename_failed_json)
        image_dir = os.path.join(project_dir, self.rename_failed_image)
        names = sorted(
            (os.path.splitext(f)[0] for f in os.listdir(json_dir) if f.endswith(self.output_extension_json)),
            key=self.page_sort_key,
        )
        if not names:
            raise FileNotFoundError(f"No JSON files found in {json_dir}")
        pages = [(name, os.path.join(json_dir, name + self.output_extension_json), self.find_image(image_dir, name)) for name in names]
        self.write_alto(pages, output_file)
        return names

    def find_image(self, image_dir: str, page_name: str) -> str:
        """Return the image file for a page, trying each configured image extension."""
        for ext in self.image_extensions:
            full_path = os.path.join(image_dir, page_name + ext)
            if os.path.exists(full_path):
                return full_path
        raise FileNotFoundError(f"Image file corresponding to {page_name} not found in {image_dir}.")

    def write_alto(self, pages, output_file):
        """
        Write an ALTO XML file.

        Args:
            pages: (page name, JSON path, image path) for each page, in the order they should appear.
            output_file (str): Where to write the XML.
        """
        root = Element("alto", attrib={
            'xmlns': "http://www.loc.gov/standards/alto/ns-v3#",
            'xmlns:xlink': "http://www.w3.org/1999/xlink",
            'xmlns:xsi': "http://www.w3.org/2001/XMLSchema-instance",
            'xsi:schemaLocation': "http://www.loc.gov/standards/alto/ns-v3# http://www.loc.gov/alto/v3/alto-3-0.xsd"
        })

    # Create the description section of the ALTO XML 
        description = SubElement(root, "Description")
        measurement_unit = SubElement(description, "MeasurementUnit")
        measurement_unit.text = "pixel" # Measurement unit in pixel 
        SubElement(description, "sourceImageInformation")
        ocr_processing = SubElement(description, "OCRProcessing", attrib={'ID': "OCR_0"})
        ocr_processing_step = SubElement(ocr_processing, "ocrProcessingStep")
        processing_software = SubElement(ocr_processing_step, "processingSoftware")
        software_name = SubElement(processing_software, "softwareName")
        software_name.text = "Textract"

        layout = SubElement(root, "Layout")

        for page_name, json_file_path, image_file_path in pages:
            self.add_page(layout, page_name, json_file_path, image_file_path)

        xml_string = tostring(root, encoding='utf-8')
        parsed_xml = parseString(xml_string)
        xml_string_pretty = parsed_xml.toprettyxml()

        with open(output_file, 'w',encoding='utf-8') as f:
            f.write(xml_string_pretty)   

    @staticmethod
    def get_image_size(image_path):
        with Image.open(image_path) as img:
            return img.size

    def add_page(self, layout, page_name, json_file_path, image_file_path):
        """Add one <Page> to the layout, from its Textract JSON and its image."""
        image_width, image_height = self.get_image_size(image_file_path)

        # Load JSON data
        with open(json_file_path, 'r',encoding='utf-8') as f:
            data = json.load(f)

        page = SubElement(layout, "Page", attrib={
            'WIDTH': str(image_width), 'HEIGHT': str(image_height),
            'PHYSICAL_IMG_NR': "0", 'ID': page_name
        })
        print_space = SubElement(page, "PrintSpace", attrib={
            'HPOS': "0", 'VPOS': "0",
            'WIDTH': str(image_width), 'HEIGHT': str(image_height)
        })

        line_count = 0
        string_count = -1
        cblock_count = 0

        # Calculate the VPOS, HPOS, Width and Height.
        # Element IDs are built on the page ID, so they are unique across the whole file.
        self.calculate_positions(data, image_width, image_height, print_space, line_count, string_count, cblock_count, page_name)

    @staticmethod
    def page_sort_key(page_name: str):
        """
        Sort key that orders pages by their page number as a number, not as text,
        so 0999 < 1000 < 10000 on every operating system. Names without a numeric
        page number sort after numbered ones, alphabetically.
        """
        project, _, page_number = page_name.rpartition("-")
        if page_number.isdigit():
            return (project, 0, int(page_number), page_name)
        return (project, 1, 0, page_name)

    def calculate_positions(self, data, image_width, image_height, print_space, line_count, string_count, cblock_count, page_id):
        """
        Add the ComposedBlock / TextBlock / TextLine / String elements for one page.

        Each element's ID is its parent's ID plus its own short ID, joined with "_", e.g.
            page:          p155_0020_0001_0002_d001-0002
            ComposedBlock: p155_0020_0001_0002_d001-0002_cb1
            TextBlock:     p155_0020_0001_0002_d001-0002_cb1_b1
            TextLine:      p155_0020_0001_0002_d001-0002_cb1_b1_l1
            String:        p155_0020_0001_0002_d001-0002_cb1_b1_l1_s14
        The numbers are the same per-page counters as before.
        """
        for block in data['Blocks']:
                if block['BlockType'] == 'LINE':
                    cblock_id = f"{page_id}_cb{cblock_count}"
                    text_block_id = f"{cblock_id}_b{line_count}"
                    text_line_id = f"{text_block_id}_l{line_count}"

                    composed_block = SubElement(print_space, "ComposedBlock", attrib={
                        'ID': cblock_id,
                        'HPOS': str(math.ceil(block['Geometry']['BoundingBox']['Left'] * image_width) ),
                        'VPOS': str(math.ceil(block['Geometry']['BoundingBox']['Top'] * image_height) ),
                        'WIDTH': str(math.ceil(block['Geometry']['BoundingBox']['Width'] * image_width) ),
                        'HEIGHT': str(math.ceil(block['Geometry']['BoundingBox']['Height'] * image_height) )
                    })
                    cblock_count += 1

                    text_block = SubElement(composed_block, "TextBlock", attrib={
                        'ID': text_block_id,
                        'HPOS': str(math.ceil(block['Geometry']['BoundingBox']['Left'] * image_width) ),
                        'VPOS': str(math.ceil(block['Geometry']['BoundingBox']['Top'] * image_height) ),
                        'WIDTH': str(math.ceil(block['Geometry']['BoundingBox']['Width'] * image_width) ),
                        'HEIGHT': str(math.ceil(block['Geometry']['BoundingBox']['Height'] * image_height) )
                    })

                    text_line = SubElement(text_block, "TextLine", attrib={
                        'ID': text_line_id,
                        'HPOS': str(math.ceil(block['Geometry']['BoundingBox']['Left'] * image_width) ),
                        'VPOS': str(math.ceil(block['Geometry']['BoundingBox']['Top'] * image_height) ),
                        'WIDTH': str(math.ceil(block['Geometry']['BoundingBox']['Width'] * image_width) ),
                        'HEIGHT': str(math.ceil(block['Geometry']['BoundingBox']['Height'] * image_height) )
                    })
                    line_count += 1

                    for index, word_id in enumerate(block['Relationships'][0]['Ids']):
                        word = next((word for word in data['Blocks'] if word['Id'] == word_id), None)
                        if word:
                            string_count += 1

                            string = SubElement(text_line, "String", attrib={
                                'ID': f"{text_line_id}_s{string_count}",
                                'HPOS': str(math.ceil(word['Geometry']['BoundingBox']['Left'] * image_width)),
                                'VPOS': str(math.ceil(word['Geometry']['BoundingBox']['Top'] * image_height)),
                                'WIDTH': str(math.ceil(word['Geometry']['BoundingBox']['Width'] * image_width)),
                                'HEIGHT': str(math.ceil(word['Geometry']['BoundingBox']['Height'] * image_height)),
                                'CONTENT': word['Text'],
                                'WC': str(round(word['Confidence'] / 100, 2))
                            })

                            if index < len(block['Relationships'][0]['Ids']) - 1:
                                next_word = next((word for word in data['Blocks'] if word['Id'] == block['Relationships'][0]['Ids'][index + 1]), None)
                                if next_word:
                                    # The space starts where this word ends and runs to where the next word
                                    # starts, using the same pixel values written on the String elements.
                                    word_end = int(string.get('HPOS')) + int(string.get('WIDTH'))
                                    next_word_start = math.ceil(next_word['Geometry']['BoundingBox']['Left'] * image_width)
                                    sp_width = max(0, next_word_start - word_end)  # 0 if the words overlap
                                    sp = SubElement(text_line, "SP", attrib={
                                        'WIDTH': str(sp_width),
                                        'VPOS': str(math.ceil(word['Geometry']['BoundingBox']['Top'] * image_height)),
                                        'HPOS': str(word_end)
                                    })