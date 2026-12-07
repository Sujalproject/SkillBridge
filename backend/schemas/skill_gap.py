
from pydantic import BaseModel, Field


class SkillGapRequest(BaseModel):
    student_skills: list[str]
    career: str


class SkillGapResponse(BaseModel):
    matched_skills: list[str]
    missing_skills: list[str]
    match_percentage: int


class HitlReviewFeedbackRequest(BaseModel):
    """Human-in-the-loop skill verification payload to resume a paused career graph."""

    thread_id: str
    confirmed_skills: list[str] = Field(default_factory=list)
    added_candidate_skills: list[str] = Field(default_factory=list)
    removed_required_skills: list[str] = Field(default_factory=list)
