import json
import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from gemini_client import generate_with_gemini
from material_processing import MaterialChunk


@dataclass
class LectureSegment:
    start_minute: int
    end_minute: int
    teaching_mode: str
    material_reference: str
    suggested_action: str
    teaching_intent: str


@dataclass
class LecturePlan:
    segments: List[LectureSegment] = field(default_factory=list)
    total_minutes: int = 0
    notes: Optional[str] = None


def _build_material_context(chunks: Sequence[MaterialChunk]) -> str:
    parts = []
    for chunk in chunks:
        snippet = chunk.text[:700]
        parts.append(
            f"[{chunk.source_label} | {chunk.material_kind}] {snippet}"
        )
    return "\n\n".join(parts)


def build_initial_plan_prompt(
    course_name: str,
    topic: str,
    total_minutes: int,
    teaching_preference: str,
    constraints: Dict,
    style_controls: Dict,
    material_chunks: Sequence[MaterialChunk],
) -> str:
    material_context = _build_material_context(material_chunks)
    locks_text = constraints.get("locks") or []
    pacing_bias = style_controls.get("pacing_bias", "balanced")
    interaction_bias = style_controls.get("interaction_bias", "balanced")

    return f"""
You are an experienced university professor and teaching coach. You design engaging, time-bound lecture flows using provided materials. You focus on how to teach, not what to teach. Avoid inventing new subject-matter content beyond short labels.

Course: {course_name}
Topic today: {topic}
Total duration (minutes): {total_minutes}
Teaching preference: {teaching_preference}
Pacing bias: {pacing_bias}  (slower/faster/balanced)
Interaction vs theory bias: {interaction_bias} (more_interaction/more_theory/balanced)
Locked constraints: {locks_text}

Available material excerpts (reuse them; do not fabricate new content):
{material_context}

Output a JSON object with a list field "segments". Each segment must include:
- start_minute (int)
- end_minute (int)
- teaching_mode (one of: explanation, board_work, slide_walkthrough, interactive_question, discussion, case_discussion, recap)
- material_reference (slide/page/section labels from the provided excerpts; for embedded case studies, use "Embedded Book Case Study: [chapter] – [title]"; otherwise "general explanation / board work")
- suggested_action (e.g., "pause and ask students", "discuss the trade-off decision", "evaluate the process choice", "compare with real-world experience", "2-minute peer discussion")
- teaching_intent (concept introduction, reinforcement, application, reflection)

IMPORTANT for Software Engineering case studies:
- When using embedded case studies (labeled as "Embedded Book Case Study"), focus on process, decision-making, and trade-offs
- Suggest discussion actions that explore: development processes, requirements decisions, design trade-offs, project management choices, organizational challenges
- Do NOT turn case studies into coding tasks or programming exercises
- Case study segments should encourage reflection and evaluation, not implementation

Rules:
- Do not change the topic.
- Respect locked constraints and total time budget.
- Interleave interaction checkpoints naturally.
- Keep the sequence coherent and practical for a live class.
- When case studies are present, integrate them at pedagogically appropriate moments (after concept introduction, for application/reinforcement).
- For Software Engineering: emphasize process, requirements, design trade-offs, project management, and organizational aspects—NOT code implementation.
Provide only the JSON object.
"""


def _extract_json_block(text: str) -> Optional[str]:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    return match.group(0) if match else None


def _normalize_timings(segments: List[LectureSegment], target_total: int) -> List[LectureSegment]:
    if not segments:
        return []
    current_total = segments[-1].end_minute
    if current_total == target_total or current_total == 0:
        return segments
    scale = target_total / current_total
    normalized = []
    start = 0
    for seg in segments:
        duration = max(1, round((seg.end_minute - seg.start_minute) * scale))
        end = start + duration
        normalized.append(
            LectureSegment(
                start_minute=start,
                end_minute=end,
                teaching_mode=seg.teaching_mode,
                material_reference=seg.material_reference,
                suggested_action=seg.suggested_action,
                teaching_intent=seg.teaching_intent,
            )
        )
        start = end
    # Adjust final segment to hit target precisely
    if normalized:
        delta = target_total - normalized[-1].end_minute
        normalized[-1].end_minute += delta
    return normalized


def _parse_plan_json(json_text: str) -> List[LectureSegment]:
    data = json.loads(json_text)
    raw_segments = data.get("segments", [])
    segments: List[LectureSegment] = []
    for seg in raw_segments:
        segments.append(
            LectureSegment(
                start_minute=int(seg.get("start_minute", 0)),
                end_minute=int(seg.get("end_minute", 0)),
                teaching_mode=seg.get("teaching_mode", "").strip(),
                material_reference=seg.get("material_reference", "").strip(),
                suggested_action=seg.get("suggested_action", "").strip(),
                teaching_intent=seg.get("teaching_intent", "").strip(),
            )
        )
    return segments


def create_lecture_plan(
    course_name: str,
    topic: str,
    total_minutes: int,
    teaching_preference: str,
    constraints: Dict,
    style_controls: Dict,
    material_chunks: Sequence[MaterialChunk],
) -> Tuple[Optional[LecturePlan], Optional[str]]:
    prompt = build_initial_plan_prompt(
        course_name=course_name,
        topic=topic,
        total_minutes=total_minutes,
        teaching_preference=teaching_preference,
        constraints=constraints,
        style_controls=style_controls,
        material_chunks=material_chunks,
    )

    response_text, err = generate_with_gemini(prompt=prompt)
    if err:
        return None, err

    json_block = _extract_json_block(response_text or "")
    if not json_block:
        return None, "Gemini response did not contain JSON."

    try:
        segments = _parse_plan_json(json_block)
    except Exception as exc:
        return None, f"Failed to parse plan JSON: {exc}"

    normalized_segments = _normalize_timings(segments, target_total=total_minutes)
    plan = LecturePlan(segments=normalized_segments, total_minutes=total_minutes)
    return plan, None


def refine_plan(
    existing_plan: LecturePlan,
    adjustment_request: str,
    constraints: Dict,
    style_controls: Dict,
    material_chunks: Sequence[MaterialChunk],
) -> Tuple[Optional[LecturePlan], Optional[str]]:
    """
    Lightweight refinement: send previous plan plus adjustment request back to Gemini.
    """
    prior_segments = [
        {
            "start_minute": seg.start_minute,
            "end_minute": seg.end_minute,
            "teaching_mode": seg.teaching_mode,
            "material_reference": seg.material_reference,
            "suggested_action": seg.suggested_action,
            "teaching_intent": seg.teaching_intent,
        }
        for seg in existing_plan.segments
    ]
    material_context = _build_material_context(material_chunks)
    prompt = f"""
You previously created this lecture plan (JSON below). Please adjust it according to the request, without inventing new subject content and keeping material references grounded in the provided excerpts.

Adjustment request: {adjustment_request}
Constraints: {constraints}
Interaction/theory bias: {style_controls.get("interaction_bias", "balanced")}
Pacing bias: {style_controls.get("pacing_bias", "balanced")}

Available material excerpts (reuse them; do not fabricate new content):
{material_context}

Existing plan JSON:
{json.dumps({"segments": prior_segments}, indent=2)}

Return only the updated JSON with the same schema.
"""
    response_text, err = generate_with_gemini(prompt=prompt)
    if err:
        return None, err
    json_block = _extract_json_block(response_text or "")
    if not json_block:
        return None, "Gemini refinement response did not contain JSON."
    try:
        segments = _parse_plan_json(json_block)
    except Exception as exc:
        return None, f"Failed to parse refined plan JSON: {exc}"

    normalized_segments = _normalize_timings(
        segments, target_total=existing_plan.total_minutes
    )
    plan = LecturePlan(segments=normalized_segments, total_minutes=existing_plan.total_minutes)
    return plan, None
