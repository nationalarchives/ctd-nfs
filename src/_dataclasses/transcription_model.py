import re
import typing
import uuid
from dataclasses import dataclass
from typing import Self

from pydantic import BaseModel, Field, computed_field, model_validator

from src._tools.constants import DATA, REGEX
from src._tools.helpers import (
    TranscriptionDataError,
    ValueObject,
    create_uuid_str,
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
    id_: uuid.UUID = Field(default_factory=create_uuid_str) 

    @model_validator(mode="after")
    def check_filename_pattern(self) -> Self:
        if not (_page_pattern_match(self.filename) or _cover_pattern_match(self.filename)):
            raise TranscriptionDataError(f"{self.filename} does not match expected pattern for form images or cover.")
        return self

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


# @dataclass(frozen=True)
# class FormType(ValueObject):
#     name: str
# 
#     def __post_init__(self):
#         if self.name not in DATA.FORM_TYPES:
#             raise TranscriptionDataError(f"Form type '{self.name}' is not a recognised form.")


@dataclass(frozen=True)
class TranscriptionID(ValueObject):
    value: str

    def __post_init__(self):
        if self.value != "_null_" and not _transcription_id_pattern_match(self.value):
            raise TranscriptionDataError(f"{self.value} does not match expected ID pattern <county_code><zero-padded 6-digit number> e.g., 'RD012345'")


type FormType = typing.Literal["C 47/SSY", "C 49/SSY", "C51/SSY", "SF", "SF C69/SSY", "B496/EI", "Other", "Cover"]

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
    ID: str

    all_ids: typing.ClassVar = set() 

    @property
    def has_data(self) -> bool:
        return any(getattr(self, field_name) != "_null_"
            for field_name in self.__dataclass_fields__
            if field_name in DATA.FARM_DATA_FIELDS)
    
    @property
    def is_cover_page(self) -> bool:
        return self.file1.is_cover and self.document_type == "Cover" and not self.has_data
 
    @property
    def is_form(self) -> bool:
        standard_form: bool = self.document_type not in ["Other", "Cover"] and self.has_data
        other_form: bool = self.document_type == "Other"
        return (not self.is_cover_page) and (standard_form or other_form)
    
    def __post_init__(self):
        """
        abbreviated attributes
        """
        self.file1 = Filename(self.filename_1)
        self.file2 = Filename(self.filename_2) if self.filename_2 else None
        self.trid = TranscriptionID(self.ID)
        self.warnings: dict | None = None
        self.county_code, *_ = self.county.split()
        self.parish_number, *_ = self.parish.split()
        self.piece = get_piece_value(self.county_code, self.parish_number)

        if not (self.is_form or self.is_cover_page):
            raise TranscriptionDataError(f"{self.image1.filename} and {self.image2.filename if self.image2 else 'No file 2'} have valid file patterns but no farm data provided.")

    def to_dict(self) -> dict:
        return {
            'ID': self.trid.value,
            'filename_1': self.file1.name,
            'filename_2': self.file2.name,
            'document_type': self.document_type,
            'county': self.county,
            'parish': self.parish,
            'primary_farm_number': self.primary_farm_number,
            'additional_farms': self.additional_farms,
            'farm_name': self.farm_name,
            'addressee_title': self.addressee_title,
            'addressee_individual_name': self.addressee_individual_name,
            'addressee_group_names': self.addressee_group_names,
            'address': self.address,
            'owner_title': self.owner_title,
            'owner_individual_name': self.owner_individual_name,
            'owner_group_names': self.owner_group_names,
            'owner_address': self.owner_address,
            'farmer_title': self.farmer_title,
            'farmer_individual_name': self.farmer_individual_name,
            'farmer_group_names': self.farmer_group_names,
            'farmer_address': self.farmer_address,
            'acreage': self.acreage,
            'OS_map_sheet': self.OS_map_sheet,
            'field_info_date': self.field_info_date,
            'primary_record_date': self.primary_record_date,
            'notes': self.notes,
            'warnings': self.warnings,
        }

