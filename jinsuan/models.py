from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


PositiveNumber = Annotated[Decimal, Field(gt=0, le=1000000, max_digits=12, decimal_places=4)]
PositiveInteger = Annotated[int, Field(gt=0, le=1000000, strict=True)]
SourceKind = Literal["synthetic", "company_provided", "user_entered"]
RecordId = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")]


class Requirement(Record):
    purpose: str | None = None
    gpu_count: PositiveInteger | None = None
    min_vram_gib: PositiveNumber | None = None
    hours_per_day: Annotated[Decimal, Field(gt=0, le=24, max_digits=6, decimal_places=4)] | None = None
    days: Annotated[int, Field(gt=0, le=36500, strict=True)] | None = None
    budget_cny: Annotated[Decimal, Field(ge=0, le=1000000000000, max_digits=15, decimal_places=2)] | None = None
    region: str | None = None
    software: str | None = None

    def missing(self) -> list[str]:
        return [
            field for field in (
                "purpose", "gpu_count", "min_vram_gib", "hours_per_day", "days", "budget_cny"
            ) if getattr(self, field) is None or getattr(self, field) == ""
        ]


RequirementField = Literal[
    "purpose", "gpu_count", "min_vram_gib", "hours_per_day", "days",
    "budget_cny", "region", "software",
]


class Extraction(Record):
    intent: Literal["consultation", "knowledge", "out_of_scope"] = "consultation"
    updates: Requirement = Field(default_factory=Requirement)
    clear_fields: list[RequirementField] = Field(default_factory=list)
    query: str = ""
    notes: list[str] = Field(default_factory=list)


class Offering(Record):
    offering_id: RecordId
    dataset_id: str
    version: str
    name: str
    vram_gib: PositiveNumber
    max_gpu_count: PositiveInteger
    region: str
    source_kind: SourceKind
    active: bool = True


class Price(Record):
    price_id: RecordId
    offering_id: RecordId
    dataset_id: str
    version: str
    amount_cny: Annotated[Decimal, Field(ge=0, le=1000000, max_digits=11, decimal_places=4)]
    unit: Literal["CNY/GPU/hour"]
    effective_from: str
    effective_to: str
    source_kind: SourceKind


class Evidence(Record):
    evidence_id: RecordId
    dataset_id: str
    version: str
    source_file: str
    section: str
    text: str
    source_kind: SourceKind
    page: Annotated[int, Field(gt=0, strict=True)] | None = None
    file_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    category: Literal["background", "guidance", "compatibility"] = "guidance"
    conflict_group: str | None = None


class SearchArgs(Record):
    query: str = Field(min_length=1, max_length=300)


class EmptyArgs(Record):
    pass


class EstimateArgs(Record):
    offering_id: RecordId


class ProposalArgs(Record):
    evidence_ids: list[RecordId] = Field(min_length=1, max_length=5)
