from langgraph.types import interrupt

from backend.graphs.state import CareerState
from backend.services.career_service import get_required_skills
from backend.services.jd_service import extract_skills_from_jd
from backend.services.proficiency_service import assess_all_skills, assess_skill_proficiency
from backend.services.resume_service import analyze_resume_text
from backend.services.semantic_skill_gap_service import (
    analyze_skill_gap,
    normalize_skill,
    reconcile_skill_gap_with_feedback,
)
from backend.utils.resume_parser import extract_resume_text


def extract_resume_node(state: CareerState) -> dict:
    """Extract text from the uploaded resume."""
    resume_text = extract_resume_text(
        state["filename"],
        state["file_content"],
    )

    if len(resume_text.strip()) < 40:
        raise ValueError(
            "Very little text was found in the resume. "
            "The PDF may be scanned or contain no readable text."
        )

    return {"resume_text": resume_text}


def analyze_resume_node(state: CareerState) -> dict:
    """Analyze extracted resume text and save the candidate profile."""
    profile = analyze_resume_text(state["resume_text"])

    return {
        "profile": profile.model_dump(mode="json"),
    }


def route_skill_source(state: CareerState) -> str:
    """Conditional router: decide whether to extract skills from custom JD or load from catalog."""
    jd = state.get("job_description")
    if jd and isinstance(jd, str) and len(jd.strip()) >= 30:
        return "extract_jd_skills"
    return "load_predefined_skills"


def extract_jd_skills_node(state: CareerState) -> dict:
    """Extract skills dynamically from a user-supplied Job Description."""
    jd_text = state.get("job_description", "")
    analysis = extract_skills_from_jd(jd_text)

    detected_career = analysis.get("job_title") or state.get("selected_career") or "Target Role"

    return {
        "jd_analysis": analysis,
        "required_skills": analysis["required_skills"],
        "mandatory_skills": analysis.get("mandatory_skills", []),
        "preferred_skills": analysis.get("preferred_skills", []),
        "selected_career": detected_career,
    }


def load_predefined_skills_node(state: CareerState) -> dict:
    """Load required skills from the predefined career catalog."""
    career = state.get("selected_career", "")
    required_skills = get_required_skills(career)

    return {
        "required_skills": required_skills,
    }


def analyze_skill_gap_node(state: CareerState) -> dict:
    """Compare candidate skills with the required skills (from either branch)."""
    profile = state.get("profile", {})
    student_skills = profile.get("skills", [])
    required_skills = state.get("required_skills", [])
    career = state.get("selected_career", "")
    mandatory_skills = state.get("mandatory_skills")
    preferred_skills = state.get("preferred_skills")

    result = analyze_skill_gap(
        student_skills=student_skills,
        required_skills=required_skills,
        career=career,
        mandatory_skills=mandatory_skills,
        preferred_skills=preferred_skills,
    )

    proficiency_assessments = assess_all_skills(
        skills=result["matched_skills"],
        resume_text=state.get("resume_text", ""),
        experience_list=profile.get("experience", []),
        projects_list=profile.get("projects", []),
        education_list=profile.get("education", []),
    )

    return {
        "matched_skills": result["matched_skills"],
        "missing_skills": result["missing_skills"],
        "match_percentage": result["match_percentage"],
        "match_explanations": result.get("match_explanations", []),
        "scoring_breakdown": result.get("scoring_breakdown", {}),
        "top_impact_gaps": result.get("top_impact_gaps", []),
        "proficiency_assessments": proficiency_assessments,
    }


def human_review_node(state: CareerState) -> dict:
    """Pause the workflow for human-in-the-loop verification when enabled."""
    if not state.get("enable_hitl", False):
        return {"human_reviewed": False}

    feedback = interrupt(
        {
            "filename": state["filename"],
            "career": state.get("selected_career", ""),
            "profile": state.get("profile", {}),
            "required_skills": state.get("required_skills", []),
            "mandatory_skills": state.get("mandatory_skills"),
            "preferred_skills": state.get("preferred_skills"),
            "jd_analysis": state.get("jd_analysis"),
            "matched_skills": state.get("matched_skills", []),
            "missing_skills": state.get("missing_skills", []),
            "match_percentage": state.get("match_percentage", 0),
            "match_explanations": state.get("match_explanations", []),
            "scoring_breakdown": state.get("scoring_breakdown", {}),
            "top_impact_gaps": state.get("top_impact_gaps", []),
            "proficiency_assessments": state.get("proficiency_assessments", []),
        }
    )

    if not isinstance(feedback, dict):
        feedback = {}

    return {
        "human_reviewed": True,
        "user_confirmed_skills": [
            str(s).strip() for s in feedback.get("confirmed_skills", []) if str(s).strip()
        ],
        "user_added_candidate_skills": [
            str(s).strip() for s in feedback.get("added_candidate_skills", []) if str(s).strip()
        ],
        "user_removed_required_skills": [
            str(s).strip() for s in feedback.get("removed_required_skills", []) if str(s).strip()
        ],
    }


def _dedupe_skills(skills: list[str]) -> list[str]:
    """Deduplicate skill strings case-insensitively while preserving order."""
    seen: set[str] = set()
    result: list[str] = []
    for raw in skills:
        clean = str(raw).strip()
        if not clean:
            continue
        key = clean.lower()
        if key not in seen:
            seen.add(key)
            result.append(clean)
    return result


def reconcile_skill_gap_node(state: CareerState) -> dict:
    """Recompute matched/missing skills and score if the human adjusted skills."""
    if not state.get("human_reviewed", False):
        return {}

    confirmed_skills = state.get("user_confirmed_skills", [])
    added_candidate_skills = state.get("user_added_candidate_skills", [])
    removed_required_skills = state.get("user_removed_required_skills", [])

    if not confirmed_skills and not added_candidate_skills and not removed_required_skills:
        return {}

    profile = dict(state.get("profile", {}))
    merged_candidate_skills = _dedupe_skills(
        list(profile.get("skills", [])) + added_candidate_skills + confirmed_skills
    )
    profile["skills"] = merged_candidate_skills

    removed_norm = {normalize_skill(s) for s in removed_required_skills if s.strip()}
    required_skills = [
        s for s in state.get("required_skills", []) if normalize_skill(s) not in removed_norm
    ]

    mandatory_skills = state.get("mandatory_skills")
    if mandatory_skills is not None:
        mandatory_skills = [s for s in mandatory_skills if normalize_skill(s) not in removed_norm]

    preferred_skills = state.get("preferred_skills")
    if preferred_skills is not None:
        preferred_skills = [s for s in preferred_skills if normalize_skill(s) not in removed_norm]

    reconciled = reconcile_skill_gap_with_feedback(
        student_skills=merged_candidate_skills,
        required_skills=required_skills,
        prior_matched_skills=state.get("matched_skills", []),
        prior_match_explanations=state.get("match_explanations", []),
        confirmed_skills=confirmed_skills,
        career=state.get("selected_career", ""),
        mandatory_skills=mandatory_skills,
        preferred_skills=preferred_skills,
    )

    prior_prof_map = {
        normalize_skill(item["skill"]): item
        for item in state.get("proficiency_assessments", [])
        if item and item.get("skill")
    }
    confirmed_norm_set = reconciled["confirmed_norm_set"]
    updated_proficiency: list[dict] = []

    for skill in reconciled["matched_skills"]:
        k = normalize_skill(skill)
        if k in confirmed_norm_set:
            updated_proficiency.append(
                {
                    "skill": skill,
                    "evidence_tier": "user_confirmed",
                    "confidence": "confirmed",
                    "supporting_evidence": "Confirmed by candidate during Human-in-the-Loop review.",
                }
            )
        elif k in prior_prof_map:
            updated_proficiency.append(prior_prof_map[k])
        else:
            assessment = assess_skill_proficiency(
                skill=skill,
                resume_text=state.get("resume_text", ""),
                experience_list=profile.get("experience", []),
                projects_list=profile.get("projects", []),
                education_list=profile.get("education", []),
            )
            if assessment.get("evidence_tier") == "insufficient_evidence":
                assessment = {
                    "skill": skill,
                    "evidence_tier": "user_confirmed",
                    "confidence": "confirmed",
                    "supporting_evidence": "Added and verified by candidate during Human-in-the-Loop review.",
                }
            updated_proficiency.append(assessment)

    updates: dict = {
        "profile": profile,
        "required_skills": required_skills,
        "matched_skills": reconciled["matched_skills"],
        "missing_skills": reconciled["missing_skills"],
        "match_percentage": reconciled["match_percentage"],
        "match_explanations": reconciled["match_explanations"],
        "scoring_breakdown": reconciled["scoring_breakdown"],
        "top_impact_gaps": reconciled["top_impact_gaps"],
        "proficiency_assessments": updated_proficiency,
    }
    if mandatory_skills is not None:
        updates["mandatory_skills"] = mandatory_skills
    if preferred_skills is not None:
        updates["preferred_skills"] = preferred_skills

    return updates
