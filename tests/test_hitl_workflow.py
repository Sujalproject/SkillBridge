"""Tests for the LangGraph Human-in-the-Loop (HITL) skill verification workflow."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from langgraph.types import Command

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.graphs.career_graph import interactive_career_graph
from backend.main import app
from tests.conftest import make_mock_groq_completion

client = TestClient(app)

MOCK_RESUME_PARSED = {
    "full_name": "Alex Rivera",
    "email": "alex.rivera@example.com",
    "education": ["BS in Computer Science"],
    "skills": ["Python", "FastAPI", "Git"],
    "projects": ["Career Agent API built with FastAPI"],
    "experience": ["Backend Developer using Python"],
    "certifications": [],
    "target_role": "Backend Engineer",
    "summary": "Backend engineer focused on Python APIs.",
}

MOCK_JD_PARSED = {
    "job_title": "Backend Engineer",
    "seniority_level": "Mid",
    "mandatory_skills": ["Python", "FastAPI", "Docker", "PostgreSQL"],
    "preferred_skills": ["Kubernetes"],
    "summary": "Build and containerize Python APIs.",
}

MOCK_ROADMAP_JSON = {
    "career": "Backend Engineer",
    "total_estimated_weeks": 4,
    "milestones": [
        {
            "skill_name": "PostgreSQL",
            "week_label": "Week 1 - 2",
            "estimated_hours": 10,
            "difficulty": "Beginner",
            "topics_to_learn": ["SQL Joins", "Indexing"],
            "hands_on_project": "Build a normalized schema",
            "resources": [],
        },
        {
            "skill_name": "Kubernetes",
            "week_label": "Week 3 - 4",
            "estimated_hours": 12,
            "difficulty": "Intermediate",
            "topics_to_learn": ["Pods", "Deployments"],
            "hands_on_project": "Deploy an API pod",
            "resources": [],
        },
    ],
}


@patch("backend.services.semantic_skill_gap_service._semantic_match_with_llm", return_value=set())
@patch("backend.services.jd_service.Groq")
@patch("backend.services.resume_service.Groq")
def test_hitl_graph_interrupt_and_resume_with_confirmed_skill(
    mock_resume_groq,
    mock_jd_groq,
    mock_semantic_match,
    sample_pdf_bytes,
):
    """Verify interactive_career_graph pauses at human_review and updates gaps on resume."""
    mock_res_client = MagicMock()
    mock_res_client.chat.completions.create.return_value = make_mock_groq_completion(MOCK_RESUME_PARSED)
    mock_resume_groq.return_value = mock_res_client

    mock_jd_client = MagicMock()
    mock_jd_client.chat.completions.create.return_value = make_mock_groq_completion(MOCK_JD_PARSED)
    mock_jd_groq.return_value = mock_jd_client

    sample_jd = (
        "Backend Engineer requiring Python, FastAPI, Docker, PostgreSQL, and preferred Kubernetes."
    )
    config = {"configurable": {"thread_id": "test-hitl-thread-1"}}

    with patch("backend.services.resume_service.GROQ_API_KEY", "mock_key"), \
         patch("backend.services.jd_service.GROQ_API_KEY", "mock_key"):
        paused = interactive_career_graph.invoke(
            {
                "filename": "alex_resume.pdf",
                "file_content": sample_pdf_bytes,
                "selected_career": "",
                "job_description": sample_jd,
                "enable_hitl": True,
            },
            config=config,
        )

    assert "__interrupt__" in paused
    review_payload = paused["__interrupt__"][0].value
    assert "Docker" in review_payload["missing_skills"]
    assert "PostgreSQL" in review_payload["missing_skills"]
    initial_score = review_payload["match_percentage"]

    # Human confirms they already know Docker (mandatory) and adds Kubernetes via candidate skills
    final_state = interactive_career_graph.invoke(
        Command(
            resume={
                "confirmed_skills": ["Docker"],
                "added_candidate_skills": ["Kubernetes"],
                "removed_required_skills": [],
            }
        ),
        config=config,
    )

    assert final_state["human_reviewed"] is True
    assert "Docker" in final_state["matched_skills"]
    assert "Kubernetes" in final_state["matched_skills"]
    assert "Docker" not in final_state["missing_skills"]
    assert "Kubernetes" not in final_state["missing_skills"]
    assert "PostgreSQL" in final_state["missing_skills"]
    assert final_state["match_percentage"] > initial_score

    docker_prof = next(
        p for p in final_state["proficiency_assessments"] if p["skill"] == "Docker"
    )
    assert docker_prof["evidence_tier"] == "user_confirmed"
    assert docker_prof["confidence"] == "confirmed"


@patch("backend.services.roadmap_service.Groq")
@patch("backend.services.semantic_skill_gap_service._semantic_match_with_llm", return_value=set())
@patch("backend.services.jd_service.Groq")
@patch("backend.services.resume_service.Groq")
def test_hitl_api_end_to_end_excludes_confirmed_skill_from_roadmap(
    mock_resume_groq,
    mock_jd_groq,
    mock_semantic_match,
    mock_roadmap_groq,
    sample_pdf_bytes,
):
    """Verify /analyze -> /analyze/resume -> /roadmap/generate skips confirmed skills."""
    mock_res_client = MagicMock()
    mock_res_client.chat.completions.create.return_value = make_mock_groq_completion(MOCK_RESUME_PARSED)
    mock_resume_groq.return_value = mock_res_client

    mock_jd_client = MagicMock()
    mock_jd_client.chat.completions.create.return_value = make_mock_groq_completion(MOCK_JD_PARSED)
    mock_jd_groq.return_value = mock_jd_client

    mock_road_client = MagicMock()
    mock_road_client.chat.completions.create.return_value = make_mock_groq_completion(MOCK_ROADMAP_JSON)
    mock_roadmap_groq.return_value = mock_road_client

    with patch("backend.services.resume_service.GROQ_API_KEY", "mock_key"), \
         patch("backend.services.jd_service.GROQ_API_KEY", "mock_key"), \
         patch("backend.services.roadmap_service.GROQ_API_KEY", "mock_key"), \
         patch("backend.services.roadmap_service.TAVILY_API_KEY", None):
        analyze_resp = client.post(
            "/career-agent/analyze",
            data={
                "career": "",
                "job_description": "Backend Engineer requiring Python, FastAPI, Docker, PostgreSQL, Kubernetes.",
                "enable_hitl": "true",
            },
            files={"file": ("alex_resume.pdf", sample_pdf_bytes, "application/pdf")},
        )

        assert analyze_resp.status_code == 200
        analyze_data = analyze_resp.json()
        assert analyze_data["status"] == "awaiting_review"
        thread_id = analyze_data["thread_id"]
        assert "Docker" in analyze_data["review_data"]["missing_skills"]

        resume_resp = client.post(
            "/career-agent/analyze/resume",
            json={
                "thread_id": thread_id,
                "confirmed_skills": ["Docker"],
                "added_candidate_skills": [],
                "removed_required_skills": [],
            },
        )
        assert resume_resp.status_code == 200
        final_data = resume_resp.json()
        assert final_data["status"] == "completed"
        assert final_data["human_reviewed"] is True
        assert "Docker" in final_data["matched_skills"]
        assert "Docker" not in final_data["missing_skills"]

        roadmap_resp = client.post(
            "/roadmap/generate",
            json={
                "career": final_data["career"],
                "missing_skills": final_data["missing_skills"],
                "student_skills": final_data["profile"]["skills"],
            },
        )
        assert roadmap_resp.status_code == 200
        milestone_skills = [m["skill_name"] for m in roadmap_resp.json()["milestones"]]
        assert "Docker" not in milestone_skills


def test_hitl_resume_unknown_thread_returns_404():
    """Verify resuming an unknown or expired thread_id returns 404."""
    resp = client.post(
        "/career-agent/analyze/resume",
        json={
            "thread_id": "nonexistent-thread-id",
            "confirmed_skills": ["Docker"],
        },
    )
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"].lower()
