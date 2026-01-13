import io
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from docx import Document
from pptx import Presentation
from pypdf import PdfReader


MaterialKind = str


@dataclass
class MaterialChunk:
    id: str
    material_id: str
    material_kind: MaterialKind
    source_label: str  # e.g., "Slides p1-3" or "Book p10-12"
    text: str


@dataclass
class EmbeddedCaseStudy:
    """Represents a case study extracted from a textbook chapter."""
    id: str
    chapter_id: str
    material_id: str
    title: str
    snippet: str  # Concise, discussion-ready excerpt
    context: str  # Brief context about the case
    chunk: MaterialChunk  # Reference to the chunk containing this case study


@dataclass
class BookChapter:
    id: str
    material_id: str
    title: str
    index: int
    text: str
    chunks: List[MaterialChunk] = field(default_factory=list)
    embedded_case_studies: List["EmbeddedCaseStudy"] = field(default_factory=list)


@dataclass
class Material:
    id: str
    name: str
    kind: MaterialKind  # slides | book | case | supplementary
    text: str
    page_spans: List[Tuple[int, int]]
    chunks: List[MaterialChunk]
    chapters: List[BookChapter] = field(default_factory=list)


def _extract_pdf_text(uploaded_file) -> Tuple[str, List[Tuple[int, int]]]:
    reader = PdfReader(io.BytesIO(uploaded_file.read()))
    pages = []
    texts = []
    for idx, page in enumerate(reader.pages):
        txt = page.extract_text() or ""
        texts.append(txt)
        pages.append((idx + 1, idx + 1))
    return "\n".join(texts), pages


def _extract_pptx_text(uploaded_file) -> Tuple[str, List[Tuple[int, int]]]:
    """Extract slide text from PPTX files."""
    prs = Presentation(io.BytesIO(uploaded_file.read()))
    texts: List[str] = []
    slide_spans: List[Tuple[int, int]] = []
    for idx, slide in enumerate(prs.slides):
        slide_text_parts = []
        for shape in slide.shapes:
            if hasattr(shape, "text"):
                slide_text_parts.append(shape.text)
        combined = "\n".join(slide_text_parts)
        texts.append(combined)
        slide_spans.append((idx + 1, idx + 1))
    return "\n\n".join(texts), slide_spans


def _extract_docx_text(uploaded_file) -> Tuple[str, List[Tuple[int, int]]]:
    doc = Document(io.BytesIO(uploaded_file.read()))
    paras = [p.text for p in doc.paragraphs]
    text = "\n".join(paras)
    return text, [(1, 1)]


def _extract_text(uploaded_file) -> Tuple[str, List[Tuple[int, int]]]:
    name = uploaded_file.name.lower()
    if name.endswith(".pdf"):
        return _extract_pdf_text(uploaded_file)
    if name.endswith(".pptx"):
        return _extract_pptx_text(uploaded_file)
    if name.endswith(".docx"):
        return _extract_docx_text(uploaded_file)
    data = uploaded_file.read()
    try:
        text = data.decode("utf-8")
    except Exception:
        text = data.decode("latin-1", errors="ignore")
    return text, [(1, 1)]


def clean_text(text: str) -> str:
    text = text.replace("\r", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunk_text(text: str, max_chars: int = 1800) -> List[str]:
    """
    Simple paragraph-based chunker to keep context bounded.
    """
    if len(text) <= max_chars:
        return [text]
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks, current = [], ""
    for para in paragraphs:
        if len(current) + len(para) + 2 <= max_chars:
            current = f"{current}\n\n{para}" if current else para
        else:
            if current:
                chunks.append(current)
            current = para
    if current:
        chunks.append(current)
    return chunks


def guess_material_kind(filename: str, text: str, default_kind: MaterialKind) -> MaterialKind:
    """Heuristic classification that can be confirmed/overridden by the user."""
    name = filename.lower()
    t = text.lower()
    if any(x in name for x in ["slide", "deck", ".pptx"]):
        return "slides"
    if "case study" in t or "case:" in t or "harvard business school" in t:
        return "case"
    if any(x in name for x in ["case", "hbr"]):
        return "case"
    if any(x in name for x in ["book", "chapter", "textbook"]):
        return "book"
    # fall back to provided group (from upload section)
    return default_kind or "supplementary"


def detect_book_chapters(material: Material) -> List[BookChapter]:
    """
    Very lightweight chapter detector based on headings like 'Chapter 1', 'CHAPTER 2', etc.
    If nothing is detected, treat the whole book as a single chapter.
    """
    lines = material.text.split("\n")
    chapter_indices: List[int] = []
    pattern = re.compile(r"^(chapter\s+\d+|ch\.\s*\d+|\d+\.\s+\S+)", re.IGNORECASE)
    for idx, line in enumerate(lines):
        if pattern.match(line.strip()):
            chapter_indices.append(idx)
    if not chapter_indices:
        # Single coarse chapter
        single_id = str(uuid.uuid4())
        chapter = BookChapter(
            id=single_id,
            material_id=material.id,
            title=f"{material.name} (entire file)",
            index=0,
            text=material.text,
        )
        chapter_chunks = []
        for cidx, chunk in enumerate(chunk_text(material.text)):
            chapter_chunks.append(
                MaterialChunk(
                    id=str(uuid.uuid4()),
                    material_id=material.id,
                    material_kind="book",
                    source_label=f"{material.name} – whole, part {cidx + 1}",
                    text=chunk,
                )
            )
        chapter.chunks = chapter_chunks
        return [chapter]

    chapters: List[BookChapter] = []
    chapter_indices.append(len(lines))
    for i in range(len(chapter_indices) - 1):
        start = chapter_indices[i]
        end = chapter_indices[i + 1]
        title = lines[start].strip()
        text = "\n".join(lines[start:end]).strip()
        chap_id = str(uuid.uuid4())
        chapter = BookChapter(
            id=chap_id,
            material_id=material.id,
            title=title,
            index=i,
            text=text,
        )
        chapter_chunks: List[MaterialChunk] = []
        for cidx, chunk in enumerate(chunk_text(text)):
            chapter_chunks.append(
                MaterialChunk(
                    id=str(uuid.uuid4()),
                    material_id=material.id,
                    material_kind="book",
                    source_label=f"{material.name} – {title} (part {cidx + 1})",
                    text=chunk,
                )
            )
        chapter.chunks = chapter_chunks
        chapters.append(chapter)
    return chapters


def load_materials(uploaded: Dict[MaterialKind, Sequence]) -> List[Material]:
    """
    Build Material objects from uploaded files.
    The initial 'kind' is taken from the upload grouping and can be refined later.
    """
    materials: List[Material] = []
    for kind, files in uploaded.items():
        for f in files:
            raw_text, page_spans = _extract_text(f)
            cleaned = clean_text(raw_text)
            material_id = str(uuid.uuid4())
            initial_kind = guess_material_kind(f.name, cleaned, kind)
            base_chunks = chunk_text(cleaned)
            chunks: List[MaterialChunk] = []
            for idx, chunk in enumerate(base_chunks):
                label = (
                    f"{initial_kind.title()} chunk {idx + 1}"
                    if initial_kind != "slides"
                    else f"Slides segment {idx + 1}"
                )
                chunks.append(
                    MaterialChunk(
                        id=str(uuid.uuid4()),
                        material_id=material_id,
                        material_kind=initial_kind,
                        source_label=label,
                        text=chunk,
                    )
                )
            materials.append(
                Material(
                    id=material_id,
                    name=f.name,
                    kind=initial_kind,
                    text=cleaned,
                    page_spans=page_spans,
                    chunks=chunks,
                )
            )
    # Attach coarse chapter info for any likely book materials
    for mat in materials:
        if mat.kind == "book":
            mat.chapters = detect_book_chapters(mat)
    return materials


def extract_embedded_case_studies(
    chapter: BookChapter,
    gemini_client_call=None,
) -> List[EmbeddedCaseStudy]:
    """
    Use Gemini to identify and extract embedded case studies from a Software Engineering textbook chapter.
    
    Focuses on:
    - Process descriptions (development methodologies, workflows)
    - Real-world project scenarios
    - Decision-making scenarios and trade-offs
    - Organizational/management challenges
    - Requirements evolution stories
    - Risk, quality, and maintenance considerations
    
    Explicitly avoids:
    - Code samples
    - Algorithms
    - Programming exercises
    
    Returns a list of EmbeddedCaseStudy objects with concise, discussion-ready snippets.
    """
    if not gemini_client_call:
        # If no Gemini client is available, return empty list
        # Case studies will be extracted later when API key is available
        return []
    
    # Build prompt for Software Engineering case study extraction
    prompt = f"""Act as a senior Software Engineering educator identifying discussion-worthy case studies embedded in this textbook chapter.

Focus on:
- Software development processes and methodologies
- Requirements engineering scenarios
- Design trade-offs and decision-making
- Project management decisions
- Team and organizational challenges
- Risk, quality, and maintenance considerations

Explicitly avoid:
- Code samples or algorithms
- Programming exercises
- Technical implementation details

Chapter title: {chapter.title}
Chapter content:
{chapter.text[:8000]}  # Limit to avoid token overflow

Identify up to 3 embedded case studies. For each case study, provide:
1. A brief title (3-8 words)
2. A concise snippet (100-300 words) suitable for 5-15 minute classroom discussion
3. Context about what makes it discussion-worthy (process, decision, trade-off, etc.)

Output JSON format:
{
  "case_studies": [
    {
      "title": "Case study title",
      "snippet": "Concise excerpt suitable for discussion...",
      "context": "Why this is discussion-worthy (e.g., 'Trade-off between...', 'Decision about...')"
    }
  ]
}

If no suitable case studies are found, return {"case_studies": []}.
Provide only the JSON object."""
    
    response_text, err = gemini_client_call(prompt=prompt)
    if err or not response_text:
        return []
    
    # Extract JSON from response
    json_match = re.search(r"\{.*\}", response_text, re.DOTALL)
    if not json_match:
        return []
    
    try:
        data = json.loads(json_match.group(0))
        case_studies_data = data.get("case_studies", [])
    except (json.JSONDecodeError, KeyError):
        return []
    
    embedded_cases: List[EmbeddedCaseStudy] = []
    for cs_data in case_studies_data:
        title = cs_data.get("title", "Untitled Case Study")
        snippet = cs_data.get("snippet", "")
        context = cs_data.get("context", "")
        
        if not snippet:
            continue
        
        # Create a MaterialChunk for this case study
        case_chunk = MaterialChunk(
            id=str(uuid.uuid4()),
            material_id=chapter.material_id,
            material_kind="embedded_case",
            source_label=f"Embedded Book Case Study: {chapter.title} – {title}",
            text=f"{context}\n\n{snippet}",
        )
        
        embedded_case = EmbeddedCaseStudy(
            id=str(uuid.uuid4()),
            chapter_id=chapter.id,
            material_id=chapter.material_id,
            title=title,
            snippet=snippet,
            context=context,
            chunk=case_chunk,
        )
        embedded_cases.append(embedded_case)
    
    return embedded_cases


def select_relevant_chunks(
    topic: str,
    materials: List[Material],
    slide_to_chapters: Optional[Dict[str, List[str]]] = None,
    max_chunks: int = 20,
    embedded_case_studies: Optional[List[EmbeddedCaseStudy]] = None,
) -> List[MaterialChunk]:
    """
    Lightweight relevance filter, with slide → chapter mapping support and embedded case studies.

    - If slide_to_chapters is provided, book content is restricted to the mapped chapters.
    - Slides are treated as a primary backbone; book chunks act as supporting context.
    - Embedded case studies from book chapters are included for discussion segments.
    """
    topic_lower = topic.lower().strip()

    slides = [m for m in materials if m.kind == "slides"]
    books = {m.id: m for m in materials if m.kind == "book"}
    other_materials = [m for m in materials if m.kind not in ("slides", "book", "case")]

    relevant: List[MaterialChunk] = []

    # 1) Slides first – primary structure
    for mat in slides:
        for chunk in mat.chunks:
            if not topic_lower or topic_lower in chunk.text.lower():
                relevant.append(chunk)

    used_book_chapters: List[BookChapter] = []
    mapping_active = slide_to_chapters is not None and any(slide_to_chapters.values())

    # 2) Mapped book chapters only (if mapping is provided)
    if mapping_active:
        seen_chapter_ids = set()
        for slide_id, chapter_ids in slide_to_chapters.items():
            for book in books.values():
                for chapter in book.chapters:
                    if chapter.id in chapter_ids and chapter.id not in seen_chapter_ids:
                        seen_chapter_ids.add(chapter.id)
                        used_book_chapters.append(chapter)
        for chapter in used_book_chapters:
            for chunk in chapter.chunks:
                if not topic_lower or topic_lower in chunk.text.lower():
                    relevant.append(chunk)
    else:
        # Fallback: original heuristic over all book chunks if there is no mapping.
        for mat in books.values():
            for chunk in mat.chunks:
                if topic_lower and topic_lower in chunk.text.lower():
                    relevant.append(chunk)

    # 3) Embedded case studies from book chapters (for discussion segments)
    if embedded_case_studies:
        for case in embedded_case_studies:
            # Include case studies if they match the topic or if topic is empty
            if not topic_lower or topic_lower in case.snippet.lower() or topic_lower in case.context.lower():
                relevant.append(case.chunk)

    # 4) Other material types (supplementary) as additional support
    for mat in other_materials:
        for chunk in mat.chunks:
            if topic_lower and topic_lower in chunk.text.lower():
                relevant.append(chunk)

    if not relevant:
        # Back-off: sample first few chunks from everything
        for mat in materials:
            relevant.extend(mat.chunks[:3])
    return relevant[:max_chunks]
