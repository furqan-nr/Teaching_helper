import os
from datetime import datetime
from typing import Dict, List

import pandas as pd
import streamlit as st

from drive_ingestion import fetch_drive_files
from gemini_client import init_gemini
from material_processing import (
    Material,
    BookChapter,
    EmbeddedCaseStudy,
    load_materials,
    select_relevant_chunks,
    extract_embedded_case_studies,
)
from planning_engine import LecturePlan, create_lecture_plan, refine_plan


st.set_page_config(
    page_title="Teaching Orchestration Assistant",
    layout="wide",
)


def _init_state():
    if "materials" not in st.session_state:
        st.session_state["materials"]: List[Material] = []
    if "plan" not in st.session_state:
        st.session_state["plan"]: LecturePlan | None = None
    if "api_key" not in st.session_state:
        st.session_state["api_key"] = ""
    if "last_topic" not in st.session_state:
        st.session_state["last_topic"] = ""
    if "slide_to_chapters" not in st.session_state:
        st.session_state["slide_to_chapters"] = {}
    if "embedded_case_studies" not in st.session_state:
        st.session_state["embedded_case_studies"]: List[EmbeddedCaseStudy] = []
    if "activity_log" not in st.session_state:
        st.session_state["activity_log"]: List[str] = []
    if "busy" not in st.session_state:
        st.session_state["busy"] = False


def _log(message: str) -> None:
    timestamp = datetime.now().strftime("%H:%M:%S")
    st.session_state["activity_log"].append(f"[{timestamp}] {message}")


def _render_header():
    st.title("AI Teaching Orchestration Assistant")
    st.caption(
        "Plan how to teach a lecture using your slides and textbook chapters. "
        "Case studies are automatically extracted from book chapters. "
        "Focus on flow, pacing, and interaction—keep the teacher in control."
    )


def _sidebar_api():
    st.sidebar.header("Gemini API")
    api_key = st.sidebar.text_input("Gemini API Key", type="password")
    if api_key:
        st.session_state["api_key"] = api_key
        os.environ["GOOGLE_API_KEY"] = api_key
        err = init_gemini(api_key)
        if err:
            st.sidebar.error(err)
        else:
            st.sidebar.success("API key set.")
    else:
        st.sidebar.info("Enter your Gemini API key to enable planning.")


def _upload_section():
    st.subheader("1) Provide materials")
    slides = st.file_uploader(
        "Slides (PDF / PPTX)", type=["pdf", "pptx"], accept_multiple_files=True
    )
    books = st.file_uploader(
        "Books / chapters (PDF / DOCX / Text)",
        type=["pdf", "docx", "txt", "md"],
        accept_multiple_files=True,
    )
    st.info("💡 Case studies are automatically extracted from textbook chapters—no separate upload needed.")
    st.markdown("Or paste **public Google Drive links** (files or folders), one per line:")
    drive_links_raw = st.text_area(
        "Google Drive links",
        height=100,
        placeholder="https://drive.google.com/file/d/...\nhttps://drive.google.com/drive/folders/...",
    )
    drive_links = [l for l in drive_links_raw.splitlines() if l.strip()]
    return {"slides": slides or [], "book": books or [], "drive_links": drive_links}


def _config_section():
    st.subheader("2) Lecture configuration")
    col1, col2, col3 = st.columns(3)
    with col1:
        course = st.text_input("Course name", value="Course 101")
        topic = st.text_input("Topic for today")
    with col2:
        total_minutes = st.number_input("Total duration (minutes)", min_value=20, max_value=240, value=80, step=5)
        pref = st.selectbox(
            "Teaching preference",
            ["Balanced", "Board-heavy", "Slide-assisted", "Discussion-focused", "Case-study-driven"],
            index=0,
        )
    with col3:
        interaction = st.select_slider(
            "Interaction emphasis",
            options=["more_theory", "balanced", "more_interaction"],
            value="balanced",
        )
        pacing = st.select_slider(
            "Pacing",
            options=["slower", "balanced", "faster"],
            value="balanced",
        )
    lock_case = st.checkbox("Lock case study duration?")
    case_minutes = None
    if lock_case:
        case_minutes = st.number_input("Case study minutes (fixed)", min_value=5, max_value=60, value=15, step=5)

    constraints = {"locks": []}
    if lock_case and case_minutes:
        constraints["locks"].append({"type": "case_study", "minutes": case_minutes})

    style_controls = {"interaction_bias": interaction, "pacing_bias": pacing}

    return course, topic, total_minutes, pref, constraints, style_controls


def _prepare_materials(uploaded_by_kind: Dict[str, list]) -> List[Material]:
    """
    Combine direct uploads and Google Drive files into unified Material objects.
    """
    drive_links = uploaded_by_kind.get("drive_links") or []
    has_uploads = any(uploaded_by_kind.get(k) for k in ["slides", "book"]) or bool(drive_links)
    if not has_uploads:
        return []

    status = st.status("Preparing materials…", state="running")
    _log("Preparing materials")
    files_by_kind: Dict[str, list] = {
        "slides": uploaded_by_kind.get("slides") or [],
        "book": uploaded_by_kind.get("book") or [],
        "supplementary": [],
    }

    if drive_links:
        status.update(label="Downloading Google Drive files…", state="running")
        drive_files, warnings = fetch_drive_files(drive_links)
        for w in warnings:
            st.warning(w)
        # Initially treat all Drive files as supplementary until classified by the teacher.
        files_by_kind["supplementary"].extend(drive_files)

    status.update(label="Parsing and chunking materials…", state="running")
    materials = load_materials(files_by_kind)
    status.update(label="Materials ready.", state="complete")
    _log("Materials prepared")
    return materials


def _material_overview_and_alignment(uploaded_by_kind: Dict[str, list]) -> List[Material]:
    """
    UI for:
    - Confirming / correcting material types.
    - Selecting chapters from books.
    - Mapping slide decks to book chapters.
    """
    materials = _prepare_materials(uploaded_by_kind)
    if not materials:
        return []

    st.subheader("3) Material overview and alignment")

    # 1) Classification (teacher-confirmed)
    st.markdown("**3.1 Material classification** – confirm how each file should be treated.")
    kind_options = ["slides", "book", "supplementary"]
    for mat in materials:
        default_idx = kind_options.index(mat.kind) if mat.kind in kind_options else kind_options.index(
            "supplementary"
        )
        mat.kind = st.selectbox(
            f"{mat.name}",
            options=kind_options,
            index=default_idx,
            key=f"kind_{mat.id}",
        )

    # 2) Book chapter handling
    books = [m for m in materials if m.kind == "book"]
    selected_chapters_by_book: Dict[str, List[str]] = {}
    if books:
        st.markdown("**3.2 Book chapters** – choose which chapters are relevant for today.")
        for book in books:
            if not book.chapters:
                st.info(f"{book.name}: no clear chapters detected; using entire file as one chapter.")
            labels = []
            chapter_ids = []
            for idx, chap in enumerate(book.chapters):
                label = f"{idx + 1}. {chap.title}"
                labels.append(label)
                chapter_ids.append(chap.id)
            if labels:
                default = labels  # by default, use all detected chapters
                chosen_labels = st.multiselect(
                    f"Chapters from {book.name}",
                    options=labels,
                    default=default,
                    key=f"chapters_{book.id}",
                )
                chosen_ids = [
                    chapter_ids[labels.index(lbl)] for lbl in chosen_labels
                ]
                selected_chapters_by_book[book.id] = chosen_ids

    # 3) Slide ↔ chapter mapping
    slides = [m for m in materials if m.kind == "slides"]
    slide_to_chapters: Dict[str, List[str]] = {}
    if slides and books:
        st.markdown(
            "**3.3 Slide ↔ book chapter mapping** – for each slide deck, pick the chapter(s) it follows."
        )
        # Build options from selected chapters
        chapter_label_map: Dict[str, str] = {}
        for book in books:
            for chap in book.chapters:
                if selected_chapters_by_book and chap.id not in selected_chapters_by_book.get(book.id, []):
                    continue
                chapter_label_map[chap.id] = f"{book.name} – {chap.title}"

        for slide in slides:
            if not chapter_label_map:
                st.info(
                    "No chapters selected yet. Use the book chapter selection above first."
                )
                break
            options = list(chapter_label_map.values())
            prev_ids = st.session_state.get("slide_to_chapters", {}).get(slide.id, [])
            prev_labels = [chapter_label_map[cid] for cid in prev_ids if cid in chapter_label_map]
            chosen_labels = st.multiselect(
                f"Book chapters corresponding to slide deck: {slide.name}",
                options=options,
                default=prev_labels,
                key=f"map_{slide.id}",
            )
            chosen_ids = [
                cid
                for cid, label in chapter_label_map.items()
                if label in chosen_labels
            ]
            slide_to_chapters[slide.id] = chosen_ids

    st.session_state["materials"] = materials
    st.session_state["slide_to_chapters"] = slide_to_chapters

    # 4) Extract embedded case studies from selected book chapters
    if books and st.session_state.get("api_key"):
        st.markdown("**3.4 Extracting embedded case studies** from selected book chapters...")
        all_embedded_cases: List[EmbeddedCaseStudy] = []
        selected_chapter_ids = set()
        for book_id, chapter_ids in selected_chapters_by_book.items():
            selected_chapter_ids.update(chapter_ids)
        if not selected_chapter_ids:
            st.info("Select one or more chapters to extract case studies.")
        status = st.status("Identifying embedded case studies…", state="running")
        _log("Identifying embedded case studies")
        
        # Only extract from selected chapters
        for book in books:
            for chapter in book.chapters:
                if chapter.id in selected_chapter_ids:
                    # Use Gemini to extract case studies
                    from gemini_client import generate_with_gemini
                    status.update(label=f"Scanning {book.name} – {chapter.title}", state="running")
                    cases = extract_embedded_case_studies(chapter, gemini_client_call=generate_with_gemini)
                    chapter.embedded_case_studies = cases
                    all_embedded_cases.extend(cases)
        
        st.session_state["embedded_case_studies"] = all_embedded_cases
        if all_embedded_cases:
            st.success(f"Found {len(all_embedded_cases)} embedded case study(s) in selected chapters.")
            status.update(label="Embedded case studies identified.", state="complete")
            _log(f"Embedded case studies found: {len(all_embedded_cases)}")
        else:
            st.info("No embedded case studies detected in selected chapters. This is normal—not all chapters contain case studies.")
            status.update(label="No embedded case studies detected.", state="complete")
            _log("No embedded case studies detected")
    elif books and not st.session_state.get("api_key"):
        st.info("💡 Set your Gemini API key to automatically extract embedded case studies from book chapters.")

    # 5) Confirmation summary
    with st.expander("Material summary and mappings", expanded=False):
        st.write("**Files by type:**")
        summary_rows = []
        for mat in materials:
            summary_rows.append({"File": mat.name, "Type": mat.kind})
        st.table(pd.DataFrame(summary_rows))

        if books:
            st.write("**Selected chapters:**")
            rows = []
            for book in books:
                chosen_ids = selected_chapters_by_book.get(book.id, [])
                titles = [c.title for c in book.chapters if c.id in chosen_ids]
                rows.append({"Book": book.name, "Chapters": "; ".join(titles)})
            st.table(pd.DataFrame(rows))

        if st.session_state["slide_to_chapters"]:
            st.write("**Slide ↔ chapter mappings:**")
            rows = []
            for slide in slides:
                mapped_ids = st.session_state["slide_to_chapters"].get(slide.id, [])
                labels = []
                for book in books:
                    for chap in book.chapters:
                        if chap.id in mapped_ids:
                            labels.append(f"{book.name} – {chap.title}")
                rows.append({"Slide deck": slide.name, "Chapters": "; ".join(labels)})
            st.table(pd.DataFrame(rows))
        
        embedded_cases = st.session_state.get("embedded_case_studies", [])
        if embedded_cases:
            st.write("**Embedded case studies found:**")
            case_rows = []
            for case in embedded_cases:
                # Find which chapter this belongs to
                chapter_title = "Unknown"
                for book in books:
                    for chap in book.chapters:
                        if chap.id == case.chapter_id:
                            chapter_title = f"{book.name} – {chap.title}"
                            break
                case_rows.append({
                    "Chapter": chapter_title,
                    "Case Study Title": case.title,
                    "Context": case.context[:100] + "..." if len(case.context) > 100 else case.context
                })
            st.table(pd.DataFrame(case_rows))

    return materials


def _actions_section(materials_ready: bool):
    st.subheader("4) Orchestrate")
    busy = st.session_state.get("busy", False)
    cols = st.columns([1, 1, 1, 1])
    generate = cols[0].button("Generate plan", type="primary", disabled=not materials_ready or busy)
    regen = cols[1].button("Regenerate", disabled=not materials_ready or busy)
    slower = cols[2].button("Make pacing slower", disabled=not materials_ready or busy)
    faster = cols[3].button("Make pacing faster", disabled=not materials_ready or busy)
    return generate, regen, slower, faster


def _plan_table(plan: LecturePlan):
    data = [
        {
            "Segment": idx + 1,
            "Time": f"{seg.start_minute}–{seg.end_minute}",
            "Mode": seg.teaching_mode,
            "Material": seg.material_reference,
            "Action": seg.suggested_action,
            "Intent": seg.teaching_intent,
        }
        for idx, seg in enumerate(plan.segments)
    ]
    st.dataframe(pd.DataFrame(data))
    with st.expander("Checklist view"):
        for idx, seg in enumerate(plan.segments):
            st.checkbox(
                f"{idx + 1}. {seg.teaching_mode} ({seg.start_minute}–{seg.end_minute} min) – {seg.material_reference}",
                value=False,
                key=f"seg-{idx}",
                help=seg.suggested_action,
            )


def _activity_log_panel():
    with st.expander("Debug / Activity Log", expanded=False):
        logs = st.session_state.get("activity_log", [])
        if not logs:
            st.write("No activity yet.")
            return
        st.code("\n".join(logs), language="text")


def _handle_generation(
    course: str,
    topic: str,
    total_minutes: int,
    pref: str,
    constraints: Dict,
    style_controls: Dict,
):
    if st.session_state.get("busy"):
        st.info("Another task is running. Please wait.")
        return
    if not st.session_state.get("api_key"):
        st.error("Set Gemini API key first.")
        return
    if not topic:
        st.error("Enter a topic for today.")
        return
    materials: List[Material] = st.session_state.get("materials") or []
    if not materials:
        st.error("Upload and confirm materials before generating a plan.")
        return

    st.session_state["busy"] = True
    status = st.status("Designing lecture flow with Gemini…", state="running")
    _log("Generation started")
    try:
        status.update(label="Selecting relevant materials…", state="running")
        slide_to_chapters: Dict[str, List[str]] = st.session_state.get("slide_to_chapters") or {}
        embedded_case_studies: List[EmbeddedCaseStudy] = st.session_state.get("embedded_case_studies") or []
        relevant = select_relevant_chunks(
            topic,
            materials,
            slide_to_chapters=slide_to_chapters,
            embedded_case_studies=embedded_case_studies,
        )
        if not relevant:
            status.update(label="No relevant material chunks found.", state="error")
            st.error("No relevant material chunks found.")
            _log("Generation failed: no relevant chunks")
            return

        status.update(label="Preparing material context…", state="running")
        status.update(label="Sending prompt to Gemini and waiting for response…", state="running")
        plan, err = create_lecture_plan(
            course_name=course,
            topic=topic,
            total_minutes=total_minutes,
            teaching_preference=pref,
            constraints=constraints,
            style_controls=style_controls,
            material_chunks=relevant,
        )
        if err:
            status.update(label=f"Gemini request failed: {err}", state="error")
            st.error(err)
            _log(f"Generation failed: {err}")
            return

        status.update(label="Parsing response and finalizing plan…", state="running")
        st.session_state["plan"] = plan
        st.session_state["last_topic"] = topic
        status.update(label="Lecture plan generated successfully.", state="complete")
        st.success("Lecture plan generated successfully.")
        _log("Lecture plan generated successfully")
    finally:
        st.session_state["busy"] = False


def _handle_refine(adjustment: str, constraints: Dict, style_controls: Dict):
    plan: LecturePlan = st.session_state.get("plan")
    materials: List[Material] = st.session_state.get("materials") or []
    topic = st.session_state.get("last_topic", "")
    if st.session_state.get("busy"):
        st.info("Another task is running. Please wait.")
        return
    if not plan or not materials:
        st.error("Generate a plan first.")
        return
    st.session_state["busy"] = True
    status = st.status("Refining lecture plan…", state="running")
    _log("Refinement started")
    try:
        status.update(label="Refreshing relevant materials…", state="running")
        slide_to_chapters: Dict[str, List[str]] = st.session_state.get("slide_to_chapters") or {}
        embedded_case_studies: List[EmbeddedCaseStudy] = st.session_state.get("embedded_case_studies") or []
        relevant = select_relevant_chunks(
            topic,
            materials,
            slide_to_chapters=slide_to_chapters,
            embedded_case_studies=embedded_case_studies,
        )
        status.update(label="Sending refinement request to Gemini…", state="running")
        refined, err = refine_plan(
            existing_plan=plan,
            adjustment_request=adjustment,
            constraints=constraints,
            style_controls=style_controls,
            material_chunks=relevant,
        )
        if err:
            status.update(label=f"Gemini refinement failed: {err}", state="error")
            st.error(err)
            _log(f"Refinement failed: {err}")
            return
        status.update(label="Applying refined plan…", state="running")
        st.session_state["plan"] = refined
        status.update(label="Plan updated.", state="complete")
        st.success("Plan updated.")
        _log("Plan refined successfully")
    finally:
        st.session_state["busy"] = False


def main():
    _init_state()
    _render_header()
    _sidebar_api()

    uploaded = _upload_section()
    (
        course,
        topic,
        total_minutes,
        pref,
        constraints,
        style_controls,
    ) = _config_section()

    # Build materials + alignment UI (parsing happens within this step)
    materials = _material_overview_and_alignment(uploaded)

    materials_ready = bool(st.session_state.get("materials")) and bool(materials)
    generate, regen, slower, faster = _actions_section(materials_ready=materials_ready)

    if generate:
        _handle_generation(
            course, topic, total_minutes, pref, constraints, style_controls
        )
    if regen:
        _handle_generation(
            course, topic or st.session_state.get("last_topic", ""), total_minutes, pref, constraints, style_controls
        )
    if slower:
        _handle_refine("Make pacing slower but keep sequence.", constraints, style_controls)
    if faster:
        _handle_refine("Make pacing faster but keep sequence.", constraints, style_controls)

    if st.session_state.get("plan"):
        st.subheader("5) Lecture plan")
        _plan_table(st.session_state["plan"])
    else:
        st.info("Upload materials, enter a topic, and click Generate to see a plan.")

    _activity_log_panel()


if __name__ == "__main__":
    main()
