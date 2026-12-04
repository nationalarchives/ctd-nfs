import shelve

import pytest

from src._dataclasses.farm_combine import FarmForDiscovery
from src._tools.constants import DB
from src._tools.logging_setup import create_logger
from src.harvester.preview_builder import create_proof_file

logger = create_logger("src._config", "logging.yaml")


# @pytest.mark.skip(reason="awaiting refactoring of file_processor")
def test_file_processor():
    # TODO: fix test
    run_pipeline(test_mode=True)

    with shelve.open(DB.TEST, 'r') as test_db:
        for reference in test_db.values():
            for farm in reference.values(): 
                assert isinstance(farm['farm'], FarmForDiscovery)
                # assert farm['source']


@pytest.mark.skip(reason="names and address distillation functions have been changed")
def test_proof_creation():
    # TODO: fix test
    create_proof_file(test_mode=True)



