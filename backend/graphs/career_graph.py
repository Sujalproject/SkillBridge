from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from backend.graphs.nodes import (
    extract_resume_node,
    analyze_resume_node,
    route_skill_source,
    extract_jd_skills_node,
    load_predefined_skills_node,
    analyze_skill_gap_node,
    human_review_node,
    reconcile_skill_gap_node,
)
from backend.graphs.state import CareerState


def build_career_graph(checkpointer=None):
    """Build and compile the SkillBridge career-analysis graph with optional HITL checkpointer."""
    graph = StateGraph(CareerState)

    graph.add_node("extract_resume", extract_resume_node)
    graph.add_node("analyze_resume", analyze_resume_node)
    graph.add_node("extract_jd_skills", extract_jd_skills_node)
    graph.add_node("load_predefined_skills", load_predefined_skills_node)
    graph.add_node("analyze_skill_gap", analyze_skill_gap_node)
    graph.add_node("human_review", human_review_node)
    graph.add_node("reconcile_skill_gap", reconcile_skill_gap_node)

    graph.add_edge(START, "extract_resume")
    graph.add_edge("extract_resume", "analyze_resume")

    # Conditional Branch: route based on whether a Job Description was provided
    graph.add_conditional_edges(
        "analyze_resume",
        route_skill_source,
        {
            "extract_jd_skills": "extract_jd_skills",
            "load_predefined_skills": "load_predefined_skills",
        },
    )

    # Both branches converge to skill gap analysis, optional human review, and reconciliation
    graph.add_edge("extract_jd_skills", "analyze_skill_gap")
    graph.add_edge("load_predefined_skills", "analyze_skill_gap")
    graph.add_edge("analyze_skill_gap", "human_review")
    graph.add_edge("human_review", "reconcile_skill_gap")
    graph.add_edge("reconcile_skill_gap", END)

    return graph.compile(checkpointer=checkpointer)


career_graph = build_career_graph()
interactive_career_graph = build_career_graph(checkpointer=MemorySaver())
