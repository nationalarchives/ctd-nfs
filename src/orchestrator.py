"""Orchestration of the ETL pipeline for farms and maps 

- extraction from transcription data & transformation into farms/extraction of map data
- storage of farms & maps in persistent cache
- transformation of cached data into Discovery-schema JSON
- rendering of JSONs
"""
import csv
from abc import ABC, abstractmethod
from collections.abc import Generator, Iterator
from pathlib import Path

from src._tools.constants import DB, PATH, REGEX
from src._tools.helpers import (
    clean_excel_data,
    load_excel_data,
    read_county_data_from_cache,
)
from src.farm_harvester import (
    create_proof_file,
    normalise_csv_data,
    process_transcriptions_for_each_farm,
    transform_row_data_to_farms,
)
from src.preview_builder import create_html_preview


class SurveyProcessor(ABC):
    # Template method defining the overall process
    def process_survey(self, input_file) -> None:
        self.file_parameters = self.parse_input_file_parameters(input_file)
        if self.file_parameters['county_code'] not in DB.COUNTY_CODES:
            print(f"{csv_file.stem} not processed because of invalid county code. County code must be one of:\n\t{', '.join(DB.COUNTY_CODES)}")
            return

        extracted_data = self.extract_data(input_file)
        transformed_data = self.transform_data(extracted_data)
        self.preview_documents(transformed_data)
        rendered_documents = self.build_documents(transformed_data)
        self.write_documents(rendered_documents)
        self.zip_documents()
        self.cache_data(extracted_data)

    # Common methods
    def parse_input_file_parameters(self, input_file: Path) -> dict:
        county_code, _ = input_file.name.split(" ", maxsplit=1)
        # ty: ignore[not-subscriptable] pattern covered by path glob so version must be present 
        file_version = REGEX.FILE_VERSION.match(input_file.stem)['version']
        build_version, _ = file_version.split("-")
        return {
            'county_code': county_code,
            'file_version': file_version,
            'build_version': build_version,
            }

    def cache_data(self, extracted_data):
        print(f"{extracted_data} saved to cache")

    def write_documents(self, documents):
        print(f"{documents} and written to JSONs")

    def zip_documents(self):
        print("Zipping the JSONs")

    @abstractmethod
    def extract_data(self, input_file: Path):
        """extract & transform data from single input file
        """

    @abstractmethod
    def transform_data(self, extracted_data):
        """extract & transform data from single input file
        """

    @abstractmethod
    def preview_documents(self, transformed_data) -> None:
        """extract & transform data from single input file
        """

    @abstractmethod
    def build_documents(self, value):
        """retrieve data from cache corresponding to input file and transform into JSONs
        """

# Concrete subclass for procesing farm survey forms
class FarmProcessor(SurveyProcessor):
    def extract_data(self, input_file) -> Generator[dict]:
        try:
            with open(csv_file, newline='') as file_obj:
                raw_csv_data = csv.DictReader(file_obj, skipinitialspace=True)
                yield from raw_csv_data

        except csv.Error as csv_error_message:
            print(f"!!! ERROR in data loading: {csv_error_message}")

    def transform_data(self, extracted_data):
        normalised_farm_data: Iterator[dict] = normalise_csv_data(extracted_data)

        county_cache = read_county_data_from_cache(self.file_parameters['county_code'], 'MAF32')
        existing_farms = {}
        for version_number in county_cache:
            existing_farms.update(county_cache[version_number])

        initialised_farms: dict = transform_row_data_to_farms(normalised_farm_data, existing_farms, self.file_parameters['build_version'])
 
        print(f"*** PROCESSING TRANSCRIPTIONS for {self.file_parameters['county_code']} ***")
        return process_transcriptions_for_each_farm(initialised_farms)

    def preview_documents(self, transformed_data) -> None:
        proof_file = create_proof_file(transformed_data, self.file_parameters['county_code'], csv_file.stem)

        print("*** CREATING HTML PREVIEW ***")
        create_html_preview(proof_file, transformed_data)

    def build_documents(self, value):
        print("Run src.farm_publisher.build_catalogue_documents")
        return "Harvested farms rendered to farm documents"


# Concrete subclass for map sheet data
class MapProcessor(SurveyProcessor):
    def extract_data(self, input_file) -> list[dict]:
        return load_excel_data(input_file)

    def transform_data(self, extracted_data) -> list[dict]:
        return clean_excel_data(extracted_data)

    def preview_documents(self, transformed_data) -> None:
        pass   

    def build_documents(self, value):
        print("Run src.map_publisher.build_catalogue_documents")
        return f"{value}: rendered to map documents"

if __name__ == '__main__':
    print('\nProcessing forms:')
    farm_processor = FarmProcessor()
    map_processor = MapProcessor()

    for csv_file in PATH.INPUT.glob("*MAF32_HarvesterIN_V[0-9]-2026[0-9][0-9][0-9][0-9]-0[0-9].csv"):
        farm_processor.process_survey(csv_file)
    
    for map_file in PATH.INPUT.glob("*MAF73_V[0-9]-2026[0-9][0-9][0-9][0-9]*.xlsx"):   
        map_processor.process_survey(map_file)