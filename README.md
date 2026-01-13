## Teaching Orchestration Assistant

This Streamlit app helps university teachers turn existing materials (slides, books, case studies) into a time-bound, interaction-aware lecture plan using the Gemini API.

### Key Features
- **Multi-source material ingestion**
  - Direct uploads: `PDF`, `PPTX`, `DOCX`, `TXT`, `MD`
  - Public Google Drive links (files; folder links are surfaced with guidance)
- **Material classification**
  - Each file is classified as slides, book/textbook, case study, or supplementary material.
  - Teachers can always override the automatic guess.
- **Book chapter handling**
  - Lightweight chapter detection for book-like materials.
  - Manual chapter selection per book before planning.
- **Slide ↔ chapter alignment**
  - For each slide deck, teachers choose which book chapter(s) it corresponds to.
  - The planning engine then:
    - Uses slides as the **primary backbone**.
    - Uses only the mapped chapter chunks as supporting context (deeper explanations, definitions, board-work suggestions).
- **Lecture planning**
  - Gemini designs a time-bounded flow with segments:
    - Time range, teaching mode, material reference, suggested action, and teaching intent.
  - Pacing and interaction bias controls.
  - Regeneration and refinement (slower/faster pacing) while keeping the teacher in control.

### How It Works (High Level)
1. **Configure API**
   - Enter your Gemini API key in the sidebar.
2. **Provide materials**
   - Upload local files (slides, books, cases).
   - Optionally paste public Google Drive links (files or folders).
3. **Material processing**
   - Files are loaded, cleaned, and chunked.
   - Book-like files get simple chapter detection.
4. **Confirm classification & mapping**
   - Confirm each file’s type (slides/book/case/supplementary).
   - Select the relevant chapters from each book.
   - Map each slide deck to one or more chapters.
   - Review a summary of files, chapters, and mappings.
5. **Configure lecture**
   - Set course name, today’s topic, duration, and teaching preference.
   - Choose interaction and pacing bias.
6. **Generate & refine plan**
   - Click **Generate plan** to create a lecture flow.
   - Use **Regenerate**, **Make pacing slower**, or **Make pacing faster** to adjust.

Throughout, the app:
- Focuses on **how to teach**, not generating new subject-matter content.
- Keeps the teacher in charge of which materials guide the lecture.

### Running the App

```bash
pip install -r requirements.txt
streamlit run app.py
```

Set your Gemini key via the sidebar when the app starts.

