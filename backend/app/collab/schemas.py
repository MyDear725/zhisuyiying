"""Strict input types for the first round of contracts/collab/v1/openapi.json."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

Text = Annotated[str, Field(min_length=1)]
Index = Annotated[int, Field(ge=0, le=2**63 - 1)]
Positive = Annotated[int, Field(ge=1, le=2**63 - 1)]
Plane = Literal["axial", "sagittal", "coronal"]
State = Literal["assigned", "annotating", "in_review", "revision_requested", "in_final", "finalized"]
Box = Annotated[list[Index], Field(min_length=4, max_length=4)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @model_validator(mode="before")
    @classmethod
    def no_explicit_nulls(cls, data):
        if isinstance(data, dict) and any(v is None for v in data.values()):
            raise ValueError("未指定的字段请省略")
        return data


class Login(Input):
    username: Text
    password: SecretStr = Field(min_length=1)


class Write(Input):
    request_id: Text


class NewProject(Write):
    name: Text
    dataset_id: Text
    task_id: Text
    method_id: Text
    member_ids: list[Text] = Field(min_length=3)


class Assign(Write):
    case_id: Text
    student_id: Text
    reviewer_id: Text
    doctor_id: Text


class Start(Write):
    expected_lock_version: Index
    method_id: Text


class RevisionWrite(Write):
    expected_lock_version: Index
    label_version_id: Positive
    expected_revision: Index


class Patch(Input):
    bbox: Box
    mask: Text


class ManualEdit(RevisionWrite):
    plane: Plane
    slice_index: Index
    label_value: Positive
    manual_add: Patch | None = None
    manual_remove: Patch | None = None


class Region(Input):
    plane: Plane
    slice_index: Index
    label_value: Positive
    box: Box


class NewNote(RevisionWrite):
    kind: Literal["question", "correction", "explanation", "return", "dispute", "resolution", "risk"]
    location: Region
    body: Text
    reply_to: Text | None = None


class Transition(RevisionWrite):
    action: Literal["submit", "return_student", "resubmit", "escalate", "send_doctor",
                    "return_reviewer", "finalize", "reopen"]
    reason: Text | None = None
    location: Region | None = None
    note_ids: Annotated[list[Text], Field(min_length=1)] | None = None
    active_seconds: Index = 0
