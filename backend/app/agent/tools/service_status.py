"""Pydantic contracts and local-only mock catalog for service status queries."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

SoftwareId = Literal["CRM", "BUILD_CONSOLE"]


class ServiceAvailability(StrEnum):
    AVAILABLE = "AVAILABLE"
    DEGRADED = "DEGRADED"
    OUTAGE = "OUTAGE"
    UNKNOWN = "UNKNOWN"


class ServiceStatusCode(StrEnum):
    OPERATIONAL = "OPERATIONAL"
    DEGRADED = "DEGRADED"
    OUTAGE = "OUTAGE"
    UNKNOWN = "UNKNOWN"


class ServiceStatusQuery(BaseModel):
    """Validated request for one service in the fixed local allowlist."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    software_identifier: SoftwareId


class ServiceStatusResult(BaseModel):
    """Validated, explicitly simulated service status data."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    software_identifier: SoftwareId
    service_status: ServiceStatusCode
    availability: ServiceAvailability
    incident_summary: str | None = Field(max_length=500)
    checked_at: datetime

    @model_validator(mode="after")
    def ensure_status_and_availability_agree(self) -> ServiceStatusResult:
        expected = {
            ServiceStatusCode.OPERATIONAL: ServiceAvailability.AVAILABLE,
            ServiceStatusCode.DEGRADED: ServiceAvailability.DEGRADED,
            ServiceStatusCode.OUTAGE: ServiceAvailability.OUTAGE,
            ServiceStatusCode.UNKNOWN: ServiceAvailability.UNKNOWN,
        }
        if expected[self.service_status] is not self.availability:
            raise ValueError("service status and availability are inconsistent")
        return self


class ServiceStatusTool(Protocol):
    def query(self, query: ServiceStatusQuery) -> ServiceStatusResult:
        """Read a local mock catalog; implementations must not perform side effects."""


class MockServiceStatusTool:
    """A deterministic local catalog, not an integration with enterprise systems."""

    def __init__(
        self,
        *,
        catalog: Mapping[SoftwareId, ServiceStatusResult] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._clock = clock
        now = self._now()
        default_catalog: dict[SoftwareId, ServiceStatusResult] = {
            "CRM": ServiceStatusResult(
                software_identifier="CRM",
                service_status=ServiceStatusCode.OPERATIONAL,
                availability=ServiceAvailability.AVAILABLE,
                incident_summary=None,
                checked_at=now,
            ),
            "BUILD_CONSOLE": ServiceStatusResult(
                software_identifier="BUILD_CONSOLE",
                service_status=ServiceStatusCode.DEGRADED,
                availability=ServiceAvailability.DEGRADED,
                incident_summary="模拟目录记录：构建队列存在延迟。",
                checked_at=now,
            ),
        }
        selected = catalog or default_catalog
        self._catalog = dict(selected)
        self.call_count = 0
        self.queried_software: list[SoftwareId] = []

    def _now(self) -> datetime:
        if self._clock is None:
            return datetime.now(UTC)
        value = self._clock()
        return value

    def query(self, query: ServiceStatusQuery) -> ServiceStatusResult:
        validated = ServiceStatusQuery.model_validate(query, strict=True)
        self.call_count += 1
        self.queried_software.append(validated.software_identifier)
        snapshot = self._catalog[validated.software_identifier]
        return snapshot.model_copy(update={"checked_at": self._now()})


def canonical_software_id(value: str | None) -> SoftwareId | None:
    """Resolve only explicit names to the fixed tool allowlist."""
    if not isinstance(value, str):
        return None
    normalized = value.strip().casefold().replace("-", "_").replace(" ", "_")
    allowed: dict[str, SoftwareId] = {"crm": "CRM", "build_console": "BUILD_CONSOLE"}
    return allowed.get(normalized)
