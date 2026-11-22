"""Strict structured understanding schemas for software access reports."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class ImpactScope(StrEnum):
    SELF = "SELF"
    TEAM = "TEAM"
    ORGANIZATION = "ORGANIZATION"
    UNKNOWN = "UNKNOWN"


SoftwareIdentifier = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=120),
]
ErrorDescription = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=1000),
]
Confidence = Annotated[float, Field(strict=True, ge=0.0, le=1.0)]


class AccessIssueUnderstanding(BaseModel):
    """Untrusted model-extracted facts; never an authorization decision."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    software_identifier: SoftwareIdentifier | None = Field(
        description="Candidate product identifier from the employee report, or null if unknown."
    )
    error_description: ErrorDescription | None = Field(
        description="Reported error in the employee's words, or null if not stated."
    )
    impact_scope: ImpactScope = Field(
        description="Reported impact only; UNKNOWN means the employee did not establish scope."
    )
    permission_change_required: bool = Field(
        description=(
            "Whether the report appears to involve access permissions; this grants no authority."
        )
    )
    confidence: Confidence = Field(description="Model confidence between 0 and 1, inclusive.")
    clarification_required: bool = Field(
        description="True when key information is missing; do not infer missing software or errors."
    )
