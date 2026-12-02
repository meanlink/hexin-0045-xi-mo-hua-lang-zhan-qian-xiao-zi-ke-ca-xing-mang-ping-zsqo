from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

Code = Annotated[str, Field(min_length=3, max_length=28, pattern=r"^[A-Z0-9]+(?:-[A-Z0-9]+)*$")]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=160)]


class StripIn(BaseModel):
    strip_code: Code
    medium: Literal["chalk", "dry"]
    passes: int = Field(ge=1, le=5)


class CaseIn(BaseModel):
    case_ref: Code
    face_code: Code
    strips: list[StripIn] = Field(min_length=3, max_length=8)

    @model_validator(mode="after")
    def check_labels(self):
        if len({s.strip_code for s in self.strips}) != len(self.strips):
            raise ValueError("Use one unique code per wipe strip")
        return self


class MarkIn(BaseModel):
    judge: Code
    ordinal: int = Field(ge=1, le=4)


class StockIn(BaseModel):
    cabinet_slot: Code
    note: Note


class IssueIn(BaseModel):
    display_ref: Code


class JudgeRecheckIn(BaseModel):
    judge: Code
    note: Note
