"""
farm_Publisher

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
* create farm instances using the transcription data
Load
* load the farm instances, farm ids and image ids into databases
* output the farms in an Excel file in a format which allows easy review by the CTD team
    
Returns:
    Excel file containing representations of the farm instances. The Excel will serve two purposes:
    1. allow easy review of the resolution of the names & addresses
    2. contain all the data required to create the JSONs for Discovery (this will be used by MAF32_Publisher.py)

Yields:
    the module adds the farm instances to a database (in version 2.01 this is pickled data) and two key-value stores
    1. Farm_IDs maps each farm's catalogue reference to its iaID & replicaID
    2. File_IDs maps each form image file name to its image id
"""
import sys
from collections.abc import Generator, Iterator

from src._dataclasses.farm_combine import HarvestedFarm
from src._dataclasses.transcription_model import Image, Transcription
from src._tools.constants import CSVEXCEL
from src._tools.helpers import TranscriptionDataError
from src._tools.logging_setup import create_logger
from src.harvester.farm_attributiser import set_farm_attributes
from src.harvester.transcription_checker import TranscriptionChecker
from src.harvester.transcriptions_processor import TranscriptionsProcessor

logger = create_logger("src._config", "logging.yaml")


def process_transcriptions_for_each_farm(farms_store: dict[str, HarvestedFarm]) -> dict[str, HarvestedFarm]:
    """_summary_

    Arguments:
        farms_store -- _description_

    Returns:
        _description_
    """    
    total_farms = len(farms_store)

    for index, farm in enumerate(farms_store.values(), start=1):

        transcriptions = [
            item
            for element in farm.source_data.values()
            for item in element
        ]
        processor = TranscriptionsProcessor(transcriptions)
        farm = set_farm_attributes(farm, processor.process_transcriptions())
        farms_store[farm.catalogue_reference] = farm
        logger.info(f"Processed {index: 5d} of {total_farms: 5d}: {farm.farm_reference} ({farm.catalogue_reference})")

    return farms_store


def collate_transcription_by_farm(candidate_farm: HarvestedFarm, transcription: Transcription, farms_store: dict, row_number: int) -> HarvestedFarm:
    """_summary_

    Arguments:
        candidate_farm -- _description_
        transcription -- _description_
        farms_store -- _description_

    Returns:
        _description_
    """    
    form_type = transcription.document_type
    if candidate_farm.catalogue_reference not in farms_store:
        candidate_farm.source_data[form_type].append(transcription)
        logger.info(f"NEW FARM {candidate_farm.farm_reference} ({candidate_farm.catalogue_reference}) created from transcription instance {row_number} (form {form_type})")
        return candidate_farm

    else:
        existing_farm = farms_store[candidate_farm.catalogue_reference]
        existing_farm.source_data[form_type].append(transcription)
        logger.info(f"{'='*8} {candidate_farm.farm_reference} ({candidate_farm.catalogue_reference}) updated {'.'*4} from transcription instance {row_number} (form {form_type})")
        return existing_farm


def update_farm_with_amended_transcription(existing_farm: HarvestedFarm, transcription: Transcription, farms_store: dict, row_number: int) -> HarvestedFarm:
    for index, item in enumerate(existing_farm.source_data[transcription.document_type]):
        if transcription.tr_id == item.tr_id:
            existing_farm.source_data[transcription.document_type][index] = transcription
            break
    else:
        existing_farm.source_data[transcription.document_type].append(transcription)

    logger.info(f"{'='*8} {existing_farm.farm_reference} ({existing_farm.catalogue_reference}) updated {'.'*4} from transcription instance {row_number} (form {transcription.document_type})")
    return existing_farm


def transform_row_to_transcription(row_data: dict, row_number: int) -> Transcription | None:
    """_summary_

    Arguments:
        farm_data_row -- _description_
        row_number -- _description_

    Returns:
        _description_
    """    
    try:
        transcription = Transcription(
            image1=Image(filename=row_data['image1']),
            image2=Image(filename=row_data['image2']),
            **{
                key: value 
                for key, value in row_data.items() 
                if key not in ['image1', 'image2']
                }
        )
        if transcription.tr_id != "_null_" and transcription.tr_id in Transcription.all_ids:
            raise TranscriptionDataError(f"ID {transcription.tr_id} is duplicated - each row must have a unique ID value")
        else:
            Transcription.all_ids.add(transcription.tr_id)

        if transcription.is_cover_page:
            msg = f"Row {row_number} is a cover so will not be processed."
            logger.info(f"{'!'*17} {msg}")
            return

        checker = TranscriptionChecker(transcription, row_number)
        transcription.warnings = checker.run_validation_checks()
        return transcription

    except TranscriptionDataError as error_message:
        if error_message.args[0].startswith("ID"):
            logger.info(f"Processing aborted at row {row_number} because {error_message}")
            sys.exit(1)
        logger.error(f"Row {row_number} not processed because {error_message}")
        return


def transform_row_data_to_farms(csv_data: Iterator[dict], cached_farms: dict, build_version: str) -> dict[str, HarvestedFarm]:
    """_summary_

    Arguments:
        csv_data -- _description_

    Returns:
        _description_
    """    
    """ rownumber is 1-indexed to match Excel row numbers, so start=2 to account for header row """
    initialised_farms = {}   
    for row_number, farm_data_row in enumerate(csv_data, start=2):
        if not (transcription := transform_row_to_transcription(farm_data_row, row_number)):
            continue

        candidate_farm = HarvestedFarm(
            county=transcription.county, 
            parish=transcription.parish, 
            primary_farm_number=transcription.primary_farm_number
            )
        if candidate_farm.catalogue_reference in cached_farms:
            existing_farm = cached_farms[candidate_farm.catalogue_reference]

            if build_version in ["V0", "V1"]:
                candidate_farm.id = existing_farm.id
                candidate_farm.replica_id = existing_farm.replica_id
                candidate_farm = collate_transcription_by_farm(candidate_farm, transcription, initialised_farms, row_number)
            else:
                candidate_farm = update_farm_with_amended_transcription(existing_farm, transcription, initialised_farms, row_number)
        else:
            candidate_farm = collate_transcription_by_farm(candidate_farm, transcription, initialised_farms, row_number)

        initialised_farms[candidate_farm.catalogue_reference] = candidate_farm

    return initialised_farms
        

def normalise_csv_data(raw_csv_data: Iterator[dict]) -> Generator[dict]:
    """_summary_

    Arguments:
        raw_csv_data -- _description_

    Yields:
        _description_
    """    
    """Utility method to normalise raw csv data by setting default values, splitting fields with multiple entries and stripping whitespace."""
    for row in raw_csv_data:
        normalised_data_row = {}
        for key, value in row.items():
            if key not in CSVEXCEL.CSV_HEADERS:
                continue

            if key == "filename_2" and value == "":
                normalised_data_row[key] = None
                continue

            if value == "":
                normalised_data_row[key] = "_null_"

            elif "*" in value:
                normalised_data_row[key] = value.replace("*", "_not transcribed_")

            else:
                normalised_data_row[key] = value.strip()

        yield normalised_data_row

