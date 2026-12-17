import pprint
from collections.abc import Generator
from pathlib import Path
from shutil import copy

from jinja2 import Environment, FileSystemLoader, select_autoescape

from src._dataclasses.farm_combine import FarmForReview, HarvestedFarm
from src._tools.constants import CSVEXCEL, PATH
from src._tools.logging_setup import create_logger
from src._tools.xlwriter import ExcelWriter

logger = create_logger("src._config", "logging.yaml")


pretty = pprint.PrettyPrinter(indent=4)


def write_html_page(context: dict, county: str, previews_file: Path) -> None:
    environment = Environment(
        loader=FileSystemLoader("src/_html/"),
        autoescape=select_autoescape(enabled_extensions=('html', 'xml'),
                                     default_for_string=True,)
        )
    previews_template = environment.get_template("previews.html")
    with open(PATH.HARVEST / previews_file, mode="w", encoding="utf-8") as results:
        results.write(previews_template.render(context))
        logger.info(f"... wrote {previews_file}")


def create_html_preview_context(harvested_farms: Generator[HarvestedFarm], county: str) -> dict:
    """This will build a WYSIWYG preview page of the description portion of the Discovery record for each farm in the county

    Arguments:
        farm_instances -- farm instances retrieved from the farms db
        county -- name of the county in format <CODE> <Name> e.g., "RD Rutland"
    """

    farms_for_preview = [
        FarmForReview(farm=harvested_farm)
        for harvested_farm in harvested_farms
    ]

    descriptions = [
        {
            'catalogue_reference': preview_farm.catalogue_reference,
            'farm_reference': preview_farm.farm_reference,
            'farm_name': preview_farm.all_farm_names,
            'addressee': preview_farm.all_addressees,
            'farmer': preview_farm.all_farmers,
            'landowner': preview_farm.all_landowners,
            'acreage': preview_farm.all_acreages,
            'OS_map_sheet': preview_farm.all_os_sheet_numbers,
            'field_info_date': preview_farm.all_field_info_dates,
            'primary_record_date': preview_farm.all_primary_record_dates,
            'forms': preview_farm.all_forms,
        }
        for preview_farm in farms_for_preview
    ]

    catalogue_references = [
        preview_farm.catalogue_reference
        for preview_farm in farms_for_preview
    ]

    return {
        'descriptions_list': descriptions,
        'county': county,
        'references': catalogue_references,
    }
           
            
def create_html_preview(proof_file: Path, harvested_farms: Generator[HarvestedFarm]) -> None:
    logger.info("*** CREATING HTML PREVIEW ***")
    county, _ = proof_file.name.split("_", maxsplit=1)
    
    context = create_html_preview_context(harvested_farms, county)

    previews_file_name = f"{proof_file.name.replace('_HarvesterOUT_', '_DiscoveryPreviews_').replace('xlsx', 'html')}"
    write_html_page(context, county, Path(proof_file.parent/ previews_file_name))
    copy(Path("src/_html/descriptions.js"), Path(proof_file.parent / "descriptions.js"))
    copy(Path("src/_html/style.css"), Path(proof_file.parent / "style.css"))


def create_proof_file(harvested_farms: Generator[HarvestedFarm], county: str, input_file_name: str, test_mode: bool = False) -> Path:
    """_summary_

    Arguments:
        farms_store -- _description_
        county -- _description_
        input_file_name -- _description_

    Keyword Arguments:
        test_mode -- _description_ (default: {False})
    """

    farms_in_proof_format = []
    for harvested_farm in harvested_farms:
        farm_for_output = FarmForReview(farm=harvested_farm)
        farms_in_proof_format.append(farm_for_output.output_for_review_file())

    excel_data = [{
        'sheet_name': "Sheet1",
        'row_data': farms_in_proof_format,
        'column_settings': CSVEXCEL.PROOF_COLUMNS,
    }]
    county, _ = input_file_name.split("_", maxsplit=1)
    harvest_dir = PATH.HARVEST / "TEST" / f"{county}" if test_mode else PATH.HARVEST / f"{county}"
    harvest_dir.mkdir(exist_ok=True, parents=True)

    proof_file_name = harvest_dir / f"{input_file_name.replace('_HarvesterIN_', '_HarvesterOUT_')}.xlsx"
    xlwriter = ExcelWriter()
    xlwriter.write_excel(excel_data, proof_file_name)

    return proof_file_name


