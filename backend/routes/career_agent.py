import uuid

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from langgraph.types import Command
from starlette.concurrency import run_in_threadpool

from backend.core.config import ALLOWED_EXTENSIONS, MAX_FILE_BYTES
from backend.graphs.career_graph import career_graph, interactive_career_graph
from backend.schemas.skill_gap import HitlReviewFeedbackRequest

router = APIRouter(prefix="/career-agent", tags=["Career Agent"])


def _format_analysis_response(result: dict, fallback_filename: str = "resume", fallback_career: str = "") -> dict:
    """Build the standardized career diagnostic response payload."""
    return {
        "filename": result.get("filename") or fallback_filename,
        "career": result.get("selected_career") or fallback_career,
        "profile": result["profile"],
        "required_skills": result["required_skills"],
        "matched_skills": result["matched_skills"],
        "missing_skills": result["missing_skills"],
        "match_percentage": result["match_percentage"],
        "jd_analysis": result.get("jd_analysis"),
        "match_explanations": result.get("match_explanations", []),
        "scoring_breakdown": result.get("scoring_breakdown", {}),
        "top_impact_gaps": result.get("top_impact_gaps", []),
        "proficiency_assessments": result.get("proficiency_assessments", []),
        "human_reviewed": bool(result.get("human_reviewed", False)),
        "human_verified_skills": result.get("user_confirmed_skills", []),
    }


@router.post("/analyze")
async def analyze_career(
    career: str = Form(""),
    job_description: str | None = Form(None),
    enable_hitl: bool = Form(False),
    file: UploadFile = File(...),
) -> dict:
    clean_career = career.strip()
    clean_jd = (job_description or "").strip()

    if not clean_career and not clean_jd:
        raise HTTPException(
            status_code=400,
            detail="Please select a target career or paste a Job Description.",
        )

    filename = file.filename or "resume"
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail="Upload a PDF or DOCX file.",
        )

    content = await file.read()

    if not content:
        raise HTTPException(
            status_code=400,
            detail="The uploaded file is empty.",
        )

    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(
            status_code=413,
            detail="File is too large. Maximum size is 5 MB.",
        )

    initial_state = {
        "filename": filename,
        "file_content": content,
        "selected_career": clean_career,
        "job_description": clean_jd if clean_jd else None,
        "enable_hitl": enable_hitl,
    }

    try:
        if enable_hitl:
            thread_id = str(uuid.uuid4())
            config = {"configurable": {"thread_id": thread_id}}
            result = await run_in_threadpool(
                interactive_career_graph.invoke,
                initial_state,
                config,
            )
            interrupts = result.get("__interrupt__")
            if interrupts:
                review_data = interrupts[0].value if hasattr(interrupts[0], "value") else interrupts[0]
                return {
                    "status": "awaiting_review",
                    "thread_id": thread_id,
                    "review_data": review_data,
                }
        else:
            result = await run_in_threadpool(
                career_graph.invoke,
                initial_state,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail="Career analysis failed. Check the backend logs.",
        ) from exc

    payload = _format_analysis_response(result, fallback_filename=filename, fallback_career=clean_career)
    payload["status"] = "completed"
    return payload


@router.post("/analyze/resume")
async def resume_career_analysis(request: HitlReviewFeedbackRequest) -> dict:
    """Resume a paused HITL career-analysis workflow with user-verified skill feedback."""
    thread_id = request.thread_id.strip()
    if not thread_id:
        raise HTTPException(status_code=400, detail="A valid thread_id is required.")

    config = {"configurable": {"thread_id": thread_id}}
    snapshot = await run_in_threadpool(interactive_career_graph.get_state, config)

    if not snapshot or not snapshot.values or not snapshot.next:
        raise HTTPException(
            status_code=404,
            detail="Review session not found or already completed. Please run the analysis again.",
        )

    resume_payload = {
        "confirmed_skills": request.confirmed_skills,
        "added_candidate_skills": request.added_candidate_skills,
        "removed_required_skills": request.removed_required_skills,
    }

    try:
        result = await run_in_threadpool(
            interactive_career_graph.invoke,
            Command(resume=resume_payload),
            config,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail="Failed to resume career analysis. Check the backend logs.",
        ) from exc

    payload = _format_analysis_response(result)
    payload["status"] = "completed"
    return payload
