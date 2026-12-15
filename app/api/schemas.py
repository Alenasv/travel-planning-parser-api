from typing import Annotated, Any, List, Literal, Optional
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


MAX_INTERACTION_BATCH_SIZE = 100


def validate_event_text(value: str) -> str:
    if not value.strip() or "\x00" in value:
        raise ValueError("Expected nonblank text without null characters")
    value.encode("utf-8")
    return value


EventText = Annotated[str, Field(min_length=1, max_length=512), AfterValidator(validate_event_text)]


class InteractionEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    installation_id: UUID
    type: Literal[
        "category_opened", "category_filtered", "place_added",
        "recommendation_excluded", "place_removed",
    ]
    category: EventText
    place_id: EventText | None = None
    occurred_at: int = Field(strict=True, ge=0, le=2**63 - 1)

    @model_validator(mode="after")
    def validate_place_id(self):
        if (self.type in {"place_added", "recommendation_excluded", "place_removed"}) != (self.place_id is not None):
            raise ValueError("place_id is required for place events and must be absent for category events")
        return self


class InteractionBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[Any] = Field(min_length=1)


class InteractionRejection(BaseModel):
    index: int
    id: UUID | None = None
    code: Literal["invalid_event", "event_id_conflict"]


class InteractionBatchResponse(BaseModel):
    accepted_ids: list[UUID]
    rejected: list[InteractionRejection]


class UserLocation(BaseModel):
    lat: float = Field(ge=-90, le=90, allow_inf_nan=False)
    lon: float = Field(ge=-180, le=180, allow_inf_nan=False)


class RecommendRequest(BaseModel):
    user_preferences: List[str]
    top_k: int = Field(default=10, ge=1, le=10, strict=True)
    start_metro: Optional[str] = None
    user_location: Optional[UserLocation] = None
    installation_id: UUID | None = None


class RecommendedPlace(BaseModel):
    id: str
    name: str
    category: str
    metro: Optional[str] = None
    address: Optional[str] = None
    work_time: Optional[str] = None


class RecommendResponse(BaseModel):
    places: List[RecommendedPlace]
