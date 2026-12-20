from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class AdminLogin(BaseModel):
    password: str


class RefereeLogin(BaseModel):
    match_id: int
    pin: str


class TeamIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class PlayerIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class MatchIn(BaseModel):
    round: int = Field(ge=1)
    starts_at: datetime
    venue: str = ""
    home_team_id: int
    away_team_id: int


class MatchUpdate(BaseModel):
    round: int | None = Field(default=None, ge=1)
    starts_at: datetime | None = None
    venue: str | None = None
    home_team_id: int | None = None
    away_team_id: int | None = None


class StatusIn(BaseModel):
    status: Literal["scheduled", "postponed"]


class ParticipantsIn(BaseModel):
    player_ids: list[int]


class GoalIn(BaseModel):
    player_id: int
    own_goal: bool = False


class CardIn(BaseModel):
    player_id: int
    type: Literal["yellow", "red"]
