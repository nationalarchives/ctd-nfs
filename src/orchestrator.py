"""Orchestration of the ETL pipeline for farms and maps 

- extraction from transcription data & transformation into farms/extraction of map data
- storage of farms & maps in persistent cache
- transformation of cached data into Discovery-schema JSON
- rendering of JSONs

This module runs the first stage of the ETL pipeline for the Farm Survey data analysis work. 
The pipeline starts with a csv file of all the transcribed forms for a single county, which is then collated & transformed into individual farms,
and finally output in proof file of the data for each farm that will appear in the catalogue. 
This file will be sent to the CTD team to for review and possible edit.
The data for each farm is also stored in a JSON format in a document store

The ETL stages in this module are:
Extract:
* extract and normalize the transcription csv files
Transform:
* convert each transcription csv row into a Transcription dataclass instance
* collate transcription instances by farm
* create farm instances & map dictionaries from the input data files
* output the farms in an Excel file in a format which allows easy review by the CTD team
Load
* output each farm & map as a Discovery JSON document (without the image size values)

The image size information required to complete the JSON documents is not available to to this application, so the JOSN documents partially complete.
The documents are manually sent to the Digital Archiving team, who will add the image sizes and the drop the final JSONs in an S3 bucket for ingest by Discovery
    
Returns:
    Excel file containing representations of the farm instances. The Excel will serve two purposes:
    1. allow easy review of the resolution of the names & addresses
    2. contain all the data required to create the JSONs for Discovery (this will be used by MAF32_Publisher.py)

Yields:
    the module adds the farm instances to a database (in version 2.01 this is pickled data) and two key-value stores
    a set of JSON documents in the Pipeline/#3-PUBLISH folder
"""
import csv
import json
import shelve
import tomllib
from abc import ABC, abstractmethod
from collections.abc import Generator, Iterator
from functools import singledispatch
from itertools import batched
from pathlib import Path
from shutil import make_archive, rmtree
from time import sleep

from src._dataclasses.farm_combine import FarmForDiscovery, HarvestedFarm
from src._dataclasses.farm_record import DiscoveryMAF32
from src._dataclasses.map_record import DiscoveryMAF73
from src._tools.constants import DB, PATH, REGEX
from src._tools.helpers import (
    clean_excel_data,
    create_uuid_str,
    load_excel_data,
    read_county_data_from_cache,
)
from src._tools.logging_setup import create_logger
from src.harvester.farm_harvester import (
    normalise_csv_data,
    process_transcriptions_for_each_farm,
    transform_row_data_to_farms,
)
from src.harvester.preview_builder import create_html_preview, create_proof_file

logger = create_logger("src._config", "logging.yaml")


@singledispatch
def make_document(item, update_scope):
    pass

@make_document.register(HarvestedFarm) 
def _(item, update_scope) -> DiscoveryMAF32:
    farm_for_discovery = FarmForDiscovery(item)
    discovery_document = DiscoveryMAF32(farm_for_discovery, update_scope)
    logger.info(f"Farm {farm_for_discovery.farm_reference} --> Built record {farm_for_discovery.id} with {len(discovery_document.files)} images")
    return discovery_document

@make_document.register(dict)
def _(item, update_scope) -> DiscoveryMAF73:
    discovery_document = DiscoveryMAF73(item, update_scope)
    logger.info(f"Map {item['Reference']} --> Built record {item['id']} with {len(discovery_document.files)} images")
    return discovery_document


class SurveyProcessor(ABC):
    def __init__(self, update_scope):
        self.update_scope= update_scope
        self.series = None

    # Template method defining the overall process
    def process_survey(self, input_file) -> None:
        self.file_parameters = self.parse_input_file_parameters(input_file)
        if self.file_parameters['county_code'] not in DB.COUNTY_CODES:
            logger.info(f"{input_file.stem} not processed because of invalid county code. County code must be one of:\n\t{', '.join(DB.COUNTY_CODES)}")
            return

        extracted_data = self.extract_data(input_file)
        transformed_data = self.transform_data(extracted_data)
        self.preview_documents(transformed_data, input_file.stem)
        if self.file_parameters['build_version'] != "V0":
            rendered_documents = self.build_catalogue_documents(transformed_data.values())
            self.write_documents(rendered_documents)
            self.zip_documents()
        self.cache_data(transformed_data)

    def _get_existing_items_from_cache(self, county_cache):
        existing_items = {}
        for version_number in county_cache:
            if version_number == "V0":
                continue
            existing_items.update(county_cache[version_number])

        return existing_items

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

    def build_catalogue_documents(self, data_for_documents: Iterator[HarvestedFarm | dict]) -> list[dict]:
        logger.info(" ===== BUILDING DISCOVERY RECORDS ===== ")

        documents = []
        for batch in batched(data_for_documents, 1000):
            for item in batch:
                discovery_document = make_document(item, self.update_scope)
                documents.append(discovery_document.to_dict())
            
            logger.info(" zzzzzzzzzzz 15 SECOND BATCH PAUSE zzzzzzzzzzz")
            sleep(15)

        return documents

    def write_documents(self, documents):
        logger.info(" ===== WRITING DISCOVERY RECORDS ===== ")
        publish_dir = PATH.PUBLISH / f"{self.file_parameters['county_code']}/{self.series}/{self.file_parameters['build_version']}/"

        if publish_dir.exists():
            rmtree(publish_dir)
        publish_dir.mkdir(parents=True)
        for document in documents:
            with open(publish_dir / f"{document['record']['iaid']}.json", 'w') as final_file:
                logger.info(f"Record for farm {document['record']['citableReference']}: {final_file.name} DONE")
                json.dump(document, final_file)   

    def zip_documents(self):
        logger.info(" ===== CREATING ZIP ARCHIVE ===== ")
        
        directory = PATH.PUBLISH / f"{self.file_parameters['county_code']}/"
        archive_name = f"{directory}_{self.series}_{self.file_parameters['file_version']}"
        make_archive(
            archive_name,
            'zip',
            root_dir=PATH.PUBLISH,
            base_dir=f"{self.file_parameters['county_code']}/{self.series}/{self.file_parameters['build_version']}",
        )
    
    def cache_data(self, transformed_data):
        with shelve.open(DB.PRODUCTION, 'c') as farm_db:
            county_store = farm_db[self.file_parameters['county_code']].copy()
            county_store[self.series].update({self.file_parameters['build_version']: transformed_data})
            farm_db[self.file_parameters['county_code']] = county_store.copy()

    @abstractmethod
    def extract_data(self, input_file: Path):
        """extract & transform data from single input file
        """

    @abstractmethod
    def transform_data(self, extracted_data):
        """extract & transform data from single input file
        """

    @abstractmethod
    def preview_documents(self, transformed_data, input_file_name) -> None:
        """extract & transform data from single input file
        """


# Concrete subclass for procesing farm survey forms
class FarmProcessor(SurveyProcessor):
    def __init__(self, update_scope):
        super().__init__(update_scope)
        self.series = 'MAF32'
    
    def extract_data(self, input_file) -> Generator[dict]:
        try:
            with open(input_file, newline='') as file_obj:
                raw_csv_data = csv.DictReader(file_obj, skipinitialspace=True)
                yield from raw_csv_data

        except csv.Error as csv_error_message:
            logger.info(f"!!! ERROR in data loading: {csv_error_message}")

    def transform_data(self, extracted_data) -> dict[str, HarvestedFarm]:
        normalised_farm_data: Iterator[dict] = normalise_csv_data(extracted_data)

        county_cache = read_county_data_from_cache(self.file_parameters['county_code'], 'MAF32')
        existing_farms = self._get_existing_items_from_cache(county_cache)

        initialised_farms: dict = transform_row_data_to_farms(normalised_farm_data, existing_farms, self.file_parameters['build_version'])
 
        logger.info(f"*** PROCESSING TRANSCRIPTIONS for {self.file_parameters['county_code']} ***")
        return process_transcriptions_for_each_farm(initialised_farms)

    def preview_documents(self, transformed_data, input_file_name) -> None:
        farms_generator = iter(transformed_data.values())
        proof_file = create_proof_file(farms_generator, self.file_parameters['county_code'], input_file_name)

        logger.info("*** CREATING HTML PREVIEW ***")
        create_html_preview(proof_file, farms_generator)


# Concrete subclass for map sheet data
class MapProcessor(SurveyProcessor):
    def __init__(self, update_scope):
        super().__init__(update_scope)
        self.series = 'MAF73'

    def extract_data(self, input_file) -> list[dict]:
        return load_excel_data(input_file)

    @staticmethod
    def _add_ids_to_maps(map_data: list[dict], existing_maps: dict) -> list[dict]:
        amended_map_data: list[dict] = []

        for map in map_data:
            if map['Reference'] in existing_maps:
                map['id'] = existing_maps[map['Reference']]['id']
                map['replica_id'] = existing_maps[map['Reference']]['replica_id']
            else:
                map['id'] = create_uuid_str()
                map['replica_id'] = create_uuid_str()

            amended_map_data.append(map)
            logger.info(f"Map {map['Reference']} created")

        return amended_map_data

    # NOTE: nonce code that was used to create V2 of HD maps. 
    # TODO: move this code to scratch or _tools.cache
    """
    Needed because at the time map sheet files did not have an identifier which had been implemented the V1 Transcription files

    @staticmethod
    def _copy_old_reference_keys_for_HD(existing_maps: dict) -> dict:

        old_references = [
            "MAF 73/18/5/[NWandNEandSWandSE]",
            "MAF 73/18/9/[NWandNEandSWandSE]",
            "MAF 73/18/15/[NWandNEandSWandSE]",
        ]

        new_references = [
            "MAF 73/18/5/NW-SE",
            "MAF 73/18/9/NW-SE",
            "MAF 73/18/15/NW-SE",

        ]

        for item in zip(old_references, new_references):
            old_ref, new_ref = item
            existing_maps[new_ref] = existing_maps[old_ref]

        return existing_maps
    """

    def transform_data(self, extracted_data) -> dict[str, dict]:
        map_data = clean_excel_data(extracted_data)
        county_cache = read_county_data_from_cache(self.file_parameters['county_code'], 'MAF73')
        existing_maps = self._get_existing_items_from_cache(county_cache)
        # NOTE: see note above
        """
        if self.file_parameters['county_code'] == 'HD':
            existing_maps = self._copy_old_reference_keys_for_HD(existing_maps)
        """
        map_items = self._add_ids_to_maps(map_data, existing_maps)          

        return {
            item['Reference']: item
            for item in map_items
        }

    def preview_documents(self, transformed_data, input_file_name) -> None:
        pass   


if __name__ == '__main__':
    with open(Path(r"src/run_options.toml"), mode="rb") as fp:
        config = tomllib.load(fp)

    logger.info('\nProcessing forms:')
    farm_processor = FarmProcessor(config['farm_publisher']['update_scope'])
    map_processor = MapProcessor(config['map_publisher']['update_scope'])

    for csv_file in PATH.INPUT.glob("*MAF32_HarvesterIN_V[0-9]-2026[0-9][0-9][0-9][0-9]-0[0-9].csv"):
        logger.info(f"*** HARVESTING TRANSCRIPTIONS from {csv_file.name} ***")
        farm_processor.process_survey(csv_file)
    
    for map_file in PATH.INPUT.glob("*MAF73_V[0-9]-2026[0-9][0-9][0-9][0-9]*.xlsx"):   
        logger.info(f" ===== PROCESSING MAP SHEETS from {map_file.name} ===== ")
        map_processor.process_survey(map_file)

