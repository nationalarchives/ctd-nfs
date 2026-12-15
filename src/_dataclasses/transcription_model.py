import re
import uuid
from typing import ClassVar, Literal, Self

from pydantic import BaseModel, Field, computed_field, field_validator, model_validator

from src._tools.constants import DATA, REGEX
from src._tools.helpers import (
    TranscriptionDataError,
    confirm_county_corresponds_to_parish,
    get_piece_value,
)


def _page_pattern_match(filename: str) -> re.Match[str] | None:
    return REGEX.FORM.match(filename)


def _cover_pattern_match(filename: str) -> re.Match[str] | None:
    return REGEX.COVER.match(filename)


def _transcription_id_pattern_match(ID: str) -> re.Match[str] | None:
    return REGEX.TRANSCRIPTION_ID.match(ID)


class Image(BaseModel):
    filename: str 
    id_: uuid.UUID = Field(default_factory=uuid.uuid4) 

    @field_validator('filename')
    @classmethod
    def check_filename_pattern(cls, filename) -> str:
        if not (_page_pattern_match(filename) or _cover_pattern_match(filename)):
            raise TranscriptionDataError(f"{filename} does not match expected pattern for form images or cover.")
        return filename

    @computed_field
    @property
    def id(self) -> uuid.UUID:
        return self.id_

    @id.setter
    def id(self, value: uuid.UUID):
        self.id_: uuid.UUID = value

    @computed_field
    @property
    def is_cover(self) -> bool:
        return bool(_cover_pattern_match(self.filename))
    
    @computed_field
    @property
    def number(self) -> str | None:
        if match := _page_pattern_match(self.filename):
            return match['image_number']
    
    @computed_field
    @property
    def piece(self) -> str | None:
        if match := (_page_pattern_match(self.filename) or _cover_pattern_match(self.filename)):
            return match['piece']
    
    @computed_field
    @property
    def parish_number(self) -> str | None:
        if match := (_page_pattern_match(self.filename) or _cover_pattern_match(self.filename)):
            return match['parish_number']

type ImageSet = list[Image]


type FormType = Literal["C 47/SSY", "C 49/SSY", "C51/SSY", "SF", "SF C69/SSY", "B496/EI", "Other", "Cover"]

class Transcription(BaseModel):
    """
    all values except catalogue_reference will be instantiated from the raw csv data and then validated in a later step
    all fields after primary_farm_number are lists to accomodate variation in names and addresses when original forms were filled out 
    e.g., "Mr D. Smith", "D. Smith", "Dennis Smith Esq" entered as names for same person
    These fields will be merged later to create a single name/address so are declared as either lists of strings or single strings
    """
    image1: Image = Field(alias='filename_1')
    image2: Image | None = Field(alias='filename_2')
    document_type: FormType
    county: str
    parish: str
    primary_farm_number: str
    additional_farms: str
    farm_name: str
    addressee_title: str
    addressee_individual_name: str
    addressee_group_names: str
    address: str
    owner_title: str
    owner_individual_name: str
    owner_group_names: str
    owner_address: str
    farmer_title: str
    farmer_individual_name: str
    farmer_group_names: str
    farmer_address: str
    acreage: str
    OS_map_sheet: str
    field_info_date: str
    primary_record_date: str
    notes: str
    tr_id: str= Field(alias='ID')

    all_ids: ClassVar = set() 

    @computed_field
    @property
    def has_data(self) -> bool:
        return any(getattr(self, field_name) != "_null_"
            for field_name in self
            if field_name in DATA.FARM_DATA_FIELDS)
    
    @computed_field
    @property
    def is_cover_page(self) -> bool:
        return self.image1.is_cover and self.document_type == "Cover" and not self.has_data
 
    @computed_field
    @property
    def is_form(self) -> bool:
        standard_form: bool = self.document_type not in ["Other", "Cover"] and self.has_data
        other_form: bool = self.document_type == "Other"
        return (not self.is_cover_page) and (standard_form or other_form)

    @model_validator(mode="after")
    def check_transcription_id(self) -> Self:
        if self.tr_id != "_null_" and not _transcription_id_pattern_match(self.tr_id):
            raise TranscriptionDataError(f"{self.tr_id} does not match expected ID pattern <county_code><zero-padded 6-digit number> e.g., 'RD012345'")
        return self            

    @model_validator(mode="after")
    def check_row_has_transcription_data(self) -> Self:
        if not (self.is_form or self.is_cover_page):
            raise TranscriptionDataError(f"{self.image1.filename} and {self.image2.filename if self.image2 else 'No file 2'} have valid file patterns but no farm data provided.")
        return self

    @model_validator(mode="after")
    def confirm_county_corresponds_to_parish(self) -> Self:
        if not confirm_county_corresponds_to_parish(self.county, self.parish):
            raise TranscriptionDataError(f"{self.county} does not correspond to {self.parish}")
        return self
    
    def __post_init__(self):
        self.warnings: dict | None = None
        self.county_code, self.county_name = self.county.split(maxsplit=1)
        self.parish_number, self.parish_name = self.parish.split(maxsplit=1)
        self.piece = get_piece_value(self.county_code, self.parish_number)

