from datetime import date
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Modality = Literal["text", "table", "ocr", "caption", "audio", "db_row"]


class MetadataFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    modality: Modality | None = None
    document_name: str | None = Field(default=None, min_length=1, max_length=255)
    date_from: date | None = None
    date_to: date | None = None

    @model_validator(mode="after")
    def check_range(self) -> Self:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must be on or before date_to")
        return self

    def _range(self) -> dict[str, int]:
        bounds = {}
        if self.date_from:
            bounds["gte"] = self.date_from.toordinal()
        if self.date_to:
            bounds["lte"] = self.date_to.toordinal()
        return bounds

    def conditions(self) -> list[dict[str, object]]:
        rules: list[dict[str, object]] = []
        if self.modality is not None:
            rules.append({"key": "modality", "match": {"value": self.modality}})
        if self.document_name is not None:
            rules.append({"key": "source_name", "match": {"value": self.document_name}})
        if bounds := self._range():
            rules.append({"key": "source_date", "range": bounds})
        return rules

    def matches(self, payload: dict[str, object]) -> bool:
        if self.modality is not None and payload.get("modality") != self.modality:
            return False
        if self.document_name is not None and payload.get("source_name") != self.document_name:
            return False
        day = payload.get("source_date")
        bounds = self._range()
        return not bounds or (
            type(day) is int and bounds.get("gte", day) <= day <= bounds.get("lte", day)
        )
