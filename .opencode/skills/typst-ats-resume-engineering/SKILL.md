---
name: typst-ats-resume-engineering
description: Single-column ATS-safe Typst resume generation, Jinja2 character escaping, and zero-fabrication track tailoring.
---

# Typst ATS Resume Engineering

Use this skill for the track-aware resume compiler and template work.

## Template Rules

- `ats_clean.typ.j2` must be strictly single-column.
- Use standard ASCII headings only:
  - Education
  - Technical Skills
  - Experience
  - Projects
  - Competitive Programming & Certifications
- Zero tables, zero icons, zero SVGs, zero multi-column layouts.
- Use selectable text layers and deterministic spacing.

## Escaping

- Implement an `escape_typst` Jinja2 filter that escapes:

```text
\  #  $  @  *  _  <  >  [  ]
```

- Emails, `C#`, and metric expressions must compile cleanly after escaping.

## Zero Fabrication

- Always render `profile_json.degree_legal_title` verbatim, e.g. `B.Tech in Artificial Intelligence and Data Science`.
- Only include skills, coursework, projects, coding profiles, dates, and metrics stored in `user_vault` and `experience_chunks`.
- Track presets (`swe_backend`, `fullstack`, `ai_ml_agentic`, `data_engineering`) may only:
  - reorder verified skills,
  - select verified coursework,
  - toggle verified coding profiles,
  - rank real `experience_chunks`.
- Never invent years of experience, metrics, employers, or skills.

## Output

- Compile with local `typst.compile()` via `asyncio.to_thread`.
- Verify the PDF contains the exact legal degree title before upload.
- Target sub-100 ms compilation for a single resume.
