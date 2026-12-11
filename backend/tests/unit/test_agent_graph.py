"""Offline end-to-end tests for the T5.1 LangGraph application graph."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import ormsgpack
import pytest
import structlog
from langgraph.checkpoint.memory import InMemorySaver

from apply_os.agent import (
    MAX_STEPS,
    AgentRuntime,
    ApplicationAgent,
    CreativeAnswer,
    HitlReason,
    JsonlTraceSink,
    QAMemoryMatch,
    ResumeArtifact,
    new_application_state,
)
from apply_os.browser.adapters import FixtureBrowserSession
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    CodingProfile,
    DomainTag,
    ExperienceCategory,
    ExperienceChunkModel,
    MajorDropdownPriority,
    PreferencesJson,
    ProfileJson,
    ProfileLinks,
    ResumeTrack,
    RunMode,
    UserVaultModel,
)
from apply_os.llm.router import LLMRequest, QuotaExhaustedError

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ats"
_DEGREE_TITLE = "B.Tech in Artificial Intelligence and Data Science"
_CHUNK_A = UUID("00000000-0000-0000-0000-000000000001")
_CHUNK_B = UUID("00000000-0000-0000-0000-000000000002")


def _fixture_html(name: str) -> str:
    return (_FIXTURES / name).read_text(encoding="utf-8")


def _fixed_clock() -> datetime:
    return datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _vault(
    *,
    degree_legal_title: str = _DEGREE_TITLE,
    ai_data_priority: list[str] | None = None,
    cse_swe_priority: list[str] | None = None,
) -> UserVaultModel:
    return UserVaultModel(
        full_name="Thowfiq Rahman A",
        email="thowfiq@example.com",
        phone="+919876543210",
        location_city="Chennai",
        location_country="India",
        profile_json=ProfileJson(
            degree_legal_title=degree_legal_title,
            degree_level="B.Tech",
            institution="Anna University",
            cgpa=8.7,
            cgpa_scale=10.0,
            expected_graduation_year=2027,
            is_current_student=True,
            available_for_full_time_now=True,
            notice_period_days=0,
            requires_sponsorship=False,
            work_authorized_countries=["India"],
            links=ProfileLinks(
                github="https://github.com/thowfiq",
                linkedin="https://linkedin.com/in/thowfiq",
            ),
            coding_profiles=[CodingProfile(platform="LeetCode", handle="thowfiq", rating=1900)],
            major_dropdown_priority=MajorDropdownPriority(
                ai_data=ai_data_priority
                if ai_data_priority is not None
                else [
                    "Artificial Intelligence and Data Science",
                    "Data Science",
                    "Artificial Intelligence",
                    "Computer Science and Engineering",
                    "Computer Science",
                ],
                cse_swe=cse_swe_priority
                if cse_swe_priority is not None
                else [
                    "Artificial Intelligence and Data Science",
                    "Computer Science and Engineering",
                    "Computer Science",
                    "Data Science",
                    "Information Technology",
                ],
            ),
            track_coursework={track: ["Data Structures", "Databases"] for track in ResumeTrack},
            track_skill_order={track: ["Python", "SQL"] for track in ResumeTrack},
            skills_by_category={"languages": ["Python", "SQL"]},
        ),
        preferences_json=PreferencesJson(
            target_domains=[DomainTag.SWE_BACKEND, DomainTag.AI_ML_AGENTIC],
            min_ctc_lpa=6.0,
            max_yoe_required=2,
            accepted_degree_patterns=["B.Tech", "Computer Science"],
            rejected_degree_patterns=[],
            blocked_companies=[],
            preferred_locations=["Chennai", "Bengaluru"],
            remote_ok=True,
            min_fit_score=50.0,
        ),
        base_typst_template="",
    )


def _chunks() -> list[ExperienceChunkModel]:
    return [
        ExperienceChunkModel(
            id=_CHUNK_A,
            category=ExperienceCategory.PROJECT,
            title="Agentic RAG Platform",
            content="Built a deterministic agentic retrieval platform with evaluation metrics.",
            tech_stack=["Python", "LangGraph"],
            track_tags=[ResumeTrack.AI_ML_AGENTIC, ResumeTrack.SWE_BACKEND],
        ),
        ExperienceChunkModel(
            id=_CHUNK_B,
            category=ExperienceCategory.PROJECT,
            title="Backend API",
            content="Reduced API latency with indexed PostgreSQL queries and automated tests.",
            tech_stack=["FastAPI", "PostgreSQL"],
            track_tags=[ResumeTrack.SWE_BACKEND, ResumeTrack.FULLSTACK],
        ),
    ]


class _FakeResumeService:
    def __init__(self) -> None:
        self.calls = 0
        self.jd_texts: list[str] = []

    async def tailor(
        self,
        *,
        vault: UserVaultModel,
        track: ResumeTrack,
        chunks: list[ExperienceChunkModel],
        output_dir: Path,
        jd_text: str = "",
    ) -> ResumeArtifact:
        self.calls += 1
        self.jd_texts.append(jd_text)
        digest = hashlib.sha256(f"{track.value}:{vault.full_name}".encode()).hexdigest()
        path = Path(output_dir) / f"{digest[:16]}_{track.value}.pdf"
        await asyncio.to_thread(path.write_bytes, b"%PDF-1.4\nApplyOS offline resume\n")
        return ResumeArtifact(
            resume_track=track,
            resume_variant_hash=digest,
            pdf_path=str(path),
            resume_text=f"{vault.profile_json.degree_legal_title}\nGrounded resume body.",
            selected_chunk_ids=[chunk.id for chunk in chunks[:2]],
        )


class _FakeQACache:
    def __init__(self, matches: dict[str, QAMemoryMatch] | None = None) -> None:
        self._matches = matches or {}

    async def lookup(
        self,
        *,
        question: str,
        track: ResumeTrack,
        min_similarity: float = 0.90,
    ) -> QAMemoryMatch | None:
        del track
        match = self._matches.get(question)
        if match is not None and match.similarity >= min_similarity:
            return match
        return None


class _FakeQuotaProbe:
    def __init__(self, available: bool = True) -> None:
        self.available = available

    async def can_spend(self, *, is_critical: bool = False) -> bool:
        del is_critical
        return self.available


class _FakeOtpProvider:
    def __init__(self, code: str | None) -> None:
        self.code = code
        self.calls = 0

    async def fetch_otp(self) -> str | None:
        self.calls += 1
        return self.code


class _FakeLLM:
    def __init__(
        self,
        answer: CreativeAnswer | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.answer = answer or CreativeAnswer(
            angle="Grounded engineering impact",
            answer="I build deterministic agent systems grounded in verified project work.",
            cited_chunk_ids=[_CHUNK_A],
            confidence=0.93,
        )
        self.error = error
        self.requests: list[LLMRequest] = []

    async def complete_json(
        self,
        request: LLMRequest,
        response_model: type[Any],
    ) -> Any:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return response_model.model_validate(self.answer.model_dump())


class _RecordingSession(FixtureBrowserSession):
    def __init__(self, html: str) -> None:
        super().__init__(html)
        self.clicked: list[str] = []

    async def click_and_settle(self, field_id: str, settle_ms: int = 400) -> Any:
        self.clicked.append(field_id)
        return await super().click_and_settle(field_id, settle_ms)


class _StalledSession(_RecordingSession):
    async def fill_text(self, field_id: str, value: str) -> None:
        del field_id, value

    async def select_option(self, field_id: str, option_text: str) -> None:
        del field_id, option_text

    async def fill_combobox(self, field_id: str, query: str, option_text: str) -> None:
        del field_id, query, option_text

    async def set_checked(self, field_id: str, checked: bool) -> None:
        del field_id, checked

    async def upload_file(self, field_id: str, file_path: str) -> None:
        del field_id, file_path


def _runtime(
    tmp_path: Path,
    *,
    html_name: str = "greenhouse_standard.html",
    html: str | None = None,
    session: _RecordingSession | None = None,
    llm: _FakeLLM | None = None,
    qa_cache: _FakeQACache | None = None,
    vault: UserVaultModel | None = None,
    quota_available: bool = True,
    resume_service: _FakeResumeService | None = None,
    otp_provider: Any = None,
    screenshot_dir: Path | None = None,
) -> AgentRuntime:
    source = html if html is not None else _fixture_html(html_name)
    resolved_session = session if session is not None else _RecordingSession(source)
    return AgentRuntime(
        vault=vault or _vault(),
        chunks=_chunks(),
        resume_service=resume_service or _FakeResumeService(),
        qa_cache=qa_cache or _FakeQACache(),
        llm=llm or _FakeLLM(),
        quota_probe=_FakeQuotaProbe(quota_available),
        browser=resolved_session,
        trace_sink=JsonlTraceSink(tmp_path / "trace.jsonl"),
        artifact_dir=tmp_path,
        screenshot_dir=screenshot_dir,
        otp_provider=otp_provider,
        clock=_fixed_clock,
    )


def _state(
    *,
    run_mode: RunMode = RunMode.DRY_RUN,
    ats_provider: AtsProvider = AtsProvider.GREENHOUSE,
    apply_url: str = "https://replay.local/greenhouse_standard.html",
    domain_tag: DomainTag = DomainTag.SWE_BACKEND,
    resume_track: ResumeTrack = ResumeTrack.SWE_BACKEND,
    jd_text: str = "",
) -> dict[str, Any]:
    return dict(
        new_application_state(
            run_id="run-1",
            job_id="job-1",
            thread_id="thread-1",
            run_mode=run_mode,
            ats_provider=ats_provider,
            apply_url=apply_url,
            domain_tag=domain_tag,
            resume_track=resume_track,
            jd_text=jd_text,
        )
    )


def _agent(runtime: AgentRuntime) -> ApplicationAgent:
    return ApplicationAgent(runtime, checkpointer=InMemorySaver())


async def test_dry_run_greenhouse_captures_audit_and_never_submits(tmp_path: Path) -> None:
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session)
    result = await _agent(runtime).start(_state())

    assert result.interrupt is None
    state = result.state
    assert state["submitted"] is False
    assert state["dry_run_completed"] is True
    assert state["critic_report"] is not None
    assert state["critic_report"]["passed"] is True
    assert len(state["qa_transcript"]) == 1
    assert state["qa_transcript"][0]["field_label"] == "Why do you want to join?"
    assert state["resume_variant_hash"]
    assert state["critic_report"]["resume_track"] == ResumeTrack.SWE_BACKEND.value
    assert "#submit_application" not in session.clicked

    screenshot = base64.b64decode(state["screenshot_webp_b64"])
    assert screenshot.startswith(b"RIFF")

    audit_path = tmp_path / f"{state['run_id']}_audit.json"
    screenshot_path = tmp_path / f"{state['run_id']}_final.webp"
    assert audit_path.is_file()
    assert screenshot_path.is_file()
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    assert audit["run_id"] == "run-1"
    assert audit["qa_transcript"][0]["field_label"] == "Why do you want to join?"
    assert audit["screenshot_sha256"] == hashlib.sha256(screenshot).hexdigest()

    trace_lines = [
        json.loads(line)
        for line in (tmp_path / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert any(line["node"] == "finalize_log" for line in trace_lines)
    assert trace_lines[-1]["resume_track"] == ResumeTrack.SWE_BACKEND.value
    assert all(line["run_id"] == "run-1" for line in trace_lines)
    ormsgpack.packb(state)


async def test_dry_run_logs_never_leak_pii(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path)
    with structlog.testing.capture_logs() as logs:
        result = await _agent(runtime).start(_state())

    assert result.interrupt is None
    rendered = json.dumps(logs, default=str)
    assert "thowfiq@example.com" not in rendered
    assert "+919876543210" not in rendered
    assert "Thowfiq Rahman A" not in rendered


async def test_copilot_interrupt_approve_submits(tmp_path: Path) -> None:
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session)
    agent = _agent(runtime)

    paused = await agent.start(_state(run_mode=RunMode.CO_PILOT))
    assert paused.interrupt is not None
    assert paused.interrupt["reason"] == HitlReason.CO_PILOT_SUBMIT_APPROVAL.value
    assert "#submit_application" not in session.clicked

    resumed = await agent.resume("thread-1", {"approved": True})
    assert resumed.interrupt is None
    assert resumed.state["submitted"] is True
    assert "#submit_application" in session.clicked


async def test_copilot_interrupt_reject_never_submits(tmp_path: Path) -> None:
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session)
    agent = _agent(runtime)

    paused = await agent.start(_state(run_mode=RunMode.CO_PILOT))
    assert paused.interrupt is not None
    assert paused.interrupt["reason"] == HitlReason.CO_PILOT_SUBMIT_APPROVAL.value

    resumed = await agent.resume("thread-1", {"approved": False})
    assert resumed.interrupt is None
    assert resumed.state["submitted"] is False
    assert resumed.state["hitl_reason"] == "CO_PILOT_REJECTED"
    assert "#submit_application" not in session.clicked


async def test_auto_submit_happy_path_submits_after_critic_passes(tmp_path: Path) -> None:
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session)

    result = await _agent(runtime).start(_state(run_mode=RunMode.AUTO_SUBMIT))

    assert result.interrupt is None
    assert result.state["submitted"] is True
    assert result.state["critic_report"]["passed"] is True
    assert result.state["error_code"] is None
    assert "#submit_application" in session.clicked


async def test_auto_submit_blocks_when_qa_citation_is_ungrounded(tmp_path: Path) -> None:
    llm = _FakeLLM(
        CreativeAnswer(
            angle="Invented",
            answer="I have ten years of distributed systems experience.",
            cited_chunk_ids=[uuid4()],
            confidence=0.96,
        )
    )
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session, llm=llm)

    result = await _agent(runtime).start(_state(run_mode=RunMode.AUTO_SUBMIT))

    assert result.interrupt is None
    assert result.state["submitted"] is False
    assert result.state["error_code"] == ApplyErrorCode.CRITIC_VALIDATION_FAILED.value
    assert result.state["critic_report"]["passed"] is False
    assert "#submit_application" not in session.clicked


async def test_low_confidence_interrupt_reject_blocks_submit(tmp_path: Path) -> None:
    llm = _FakeLLM(
        CreativeAnswer(
            angle="Weak",
            answer="I might be interested in this role.",
            cited_chunk_ids=[_CHUNK_A],
            confidence=0.42,
        )
    )
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session, llm=llm)
    agent = _agent(runtime)

    paused = await agent.start(_state(run_mode=RunMode.AUTO_SUBMIT))
    assert paused.interrupt is not None
    assert paused.interrupt["reason"] == HitlReason.LOW_CONFIDENCE_REVIEW.value
    assert "#submit_application" not in session.clicked

    resumed = await agent.resume("thread-1", {"approved": False})
    assert resumed.interrupt is None
    assert resumed.state["submitted"] is False
    assert resumed.state["error_code"] == ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED.value
    assert "#submit_application" not in session.clicked


async def test_low_confidence_interrupt_accepts_replacement_answer(tmp_path: Path) -> None:
    llm = _FakeLLM(
        CreativeAnswer(
            angle="Weak",
            answer="I might be interested in this role.",
            cited_chunk_ids=[_CHUNK_A],
            confidence=0.42,
        )
    )
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session, llm=llm)
    agent = _agent(runtime)

    paused = await agent.start(_state(run_mode=RunMode.AUTO_SUBMIT))
    assert paused.interrupt is not None

    resumed = await agent.resume(
        "thread-1",
        {"answers": {"Why do you want to join?": "I build grounded agent systems."}},
    )

    assert resumed.interrupt is None
    assert resumed.state["submitted"] is True
    assert resumed.state["qa_transcript"][0]["confidence"] == 1.0
    assert resumed.state["qa_transcript"][0]["answer"] == "I build grounded agent systems."
    assert "#submit_application" in session.clicked


async def test_low_confidence_interrupt_lists_every_auditable_draft(tmp_path: Path) -> None:
    llm = _FakeLLM(
        CreativeAnswer(
            angle="Weak",
            answer="I might be interested in this role.",
            cited_chunk_ids=[_CHUNK_A],
            confidence=0.42,
        )
    )
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session, llm=llm)

    paused = await _agent(runtime).start(_state(run_mode=RunMode.AUTO_SUBMIT))

    assert paused.interrupt is not None
    assert paused.interrupt["drafts"] == [
        {
            "field_id": "#why_join",
            "field_label": "Why do you want to join?",
            "draft_answer": "I might be interested in this role.",
        }
    ]
    assert paused.interrupt["field_labels"] == ["Why do you want to join?"]
    assert "#submit_application" not in session.clicked


async def test_low_confidence_approve_promotes_drafts_without_edits(tmp_path: Path) -> None:
    llm = _FakeLLM(
        CreativeAnswer(
            angle="Weak",
            answer="I might be interested in this role.",
            cited_chunk_ids=[_CHUNK_A],
            confidence=0.42,
        )
    )
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session, llm=llm)
    agent = _agent(runtime)

    paused = await agent.start(_state(run_mode=RunMode.AUTO_SUBMIT))
    assert paused.interrupt is not None

    resumed = await agent.resume("thread-1", {"approved": True})

    assert resumed.interrupt is None
    assert resumed.state["submitted"] is True
    assert resumed.state["qa_transcript"][0]["confidence"] == 1.0
    assert resumed.state["qa_transcript"][0]["answer"] == "I might be interested in this role."
    approved_fill = resumed.state["planned_fills"][-1]
    assert approved_fill["field_id"] == "#why_join"
    assert approved_fill["source"] == "user:low_confidence_approved"
    assert approved_fill["tier_used"] == 0
    assert "#submit_application" in session.clicked


async def test_low_confidence_edit_by_field_id_updates_the_planned_fill(tmp_path: Path) -> None:
    llm = _FakeLLM(
        CreativeAnswer(
            angle="Weak",
            answer="I might be interested in this role.",
            cited_chunk_ids=[_CHUNK_A],
            confidence=0.42,
        )
    )
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session, llm=llm)
    agent = _agent(runtime)

    paused = await agent.start(_state(run_mode=RunMode.AUTO_SUBMIT))
    assert paused.interrupt is not None

    resumed = await agent.resume(
        "thread-1",
        {
            "approved": True,
            "answers": {"#why_join": "Grounded replacement answer."},
        },
    )

    assert resumed.interrupt is None
    assert resumed.state["submitted"] is True
    assert resumed.state["qa_transcript"][0]["field_id"] == "#why_join"
    assert resumed.state["qa_transcript"][0]["answer"] == "Grounded replacement answer."
    edited_fill = resumed.state["planned_fills"][-1]
    assert edited_fill["field_id"] == "#why_join"
    assert edited_fill["value"] == "Grounded replacement answer."
    assert edited_fill["source"] == "user:low_confidence_edit"
    assert edited_fill["tier_used"] == 0


async def test_optional_dropdowns_never_reach_the_llm(tmp_path: Path) -> None:
    html = """
    <html><head><title>Acme - Application</title></head><body>
      <form>
        <label for="first_name">First Name *</label>
        <input id="first_name" name="first_name" type="text" required>
        <label for="last_name">Last Name *</label>
        <input id="last_name" name="last_name" type="text" required>
        <label for="email">Email *</label>
        <input id="email" name="email" type="email" required>
        <label for="why_join">Why do you want to join? *</label>
        <textarea id="why_join" name="why_join" required></textarea>
        <label for="referral_source">How did you hear about us?</label>
        <select id="referral_source" name="referral_source">
          <option value="">Select an option</option>
          <option>LinkedIn</option>
          <option>Referral</option>
        </select>
        <button id="submit_application" type="submit">Submit application</button>
      </form>
    </body></html>
    """
    llm = _FakeLLM()
    session = _RecordingSession(html)
    runtime = _runtime(tmp_path, html=html, session=session, llm=llm)
    agent = _agent(runtime)

    result = await agent.start(_state())

    assert result.interrupt is None
    assert result.state["error_code"] is None
    assert len(llm.requests) == 1
    assert "why do you want to join" in llm.requests[0].user_prompt.casefold()
    assert "hear about us" not in llm.requests[0].user_prompt.casefold()
    assert [q["field_id"] for q in result.state["creative_questions"]] == ["#why_join"]


async def test_resume_uploads_only_to_the_resume_field(tmp_path: Path) -> None:
    html = """
    <html><head><title>Acme - Application</title></head><body>
      <form>
        <label for="first_name">First Name *</label>
        <input id="first_name" name="first_name" type="text" required>
        <label for="last_name">Last Name *</label>
        <input id="last_name" name="last_name" type="text" required>
        <label for="email">Email *</label>
        <input id="email" name="email" type="email" required>
        <label for="resume">Resume/CV *</label>
        <input id="resume" name="resume" type="file" accept=".pdf" required>
        <label for="cover_letter">Cover Letter</label>
        <input id="cover_letter" name="cover_letter" type="file" accept=".pdf">
        <button id="submit_application" type="submit">Submit application</button>
      </form>
    </body></html>
    """
    session = _RecordingSession(html)
    runtime = _runtime(tmp_path, html=html, session=session)

    result = await _agent(runtime).start(_state())

    assert result.interrupt is None
    assert result.state["dry_run_completed"] is True
    assert "#resume" in session.uploaded_files
    assert "#cover_letter" not in session.uploaded_files


async def test_jd_text_is_passed_to_resume_tailoring(tmp_path: Path) -> None:
    jd_text = "Build FastAPI services backed by PostgreSQL and automated tests."
    resume_service = _FakeResumeService()
    runtime = _runtime(tmp_path, resume_service=resume_service)

    result = await _agent(runtime).start(_state(jd_text=jd_text))

    assert result.interrupt is None
    assert resume_service.calls == 1
    assert resume_service.jd_texts == [jd_text]


async def test_noncritical_quota_shortfall_parks_without_tailoring(tmp_path: Path) -> None:
    resume_service = _FakeResumeService()
    runtime = _runtime(tmp_path, quota_available=False, resume_service=resume_service)

    result = await _agent(runtime).start(_state())

    assert result.interrupt is None
    assert result.state["quota_paused"] is True
    assert result.state["error_code"] == ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED.value
    assert result.state["hitl_reason"] == "QUOTA_PAUSED"
    assert result.state["submitted"] is False
    assert resume_service.calls == 0


async def test_dry_run_without_a_final_submit_reports_selector_drift(tmp_path: Path) -> None:
    html = """
    <html><head><title>Acme - Application</title></head><body>
      <form>
        <label for="first_name">First Name *</label>
        <input id="first_name" name="first_name" type="text" required>
        <label for="last_name">Last Name *</label>
        <input id="last_name" name="last_name" type="text" required>
        <label for="email">Email *</label>
        <input id="email" name="email" type="email" required>
      </form>
    </body></html>
    """
    session = _RecordingSession(html)
    runtime = _runtime(tmp_path, html=html, session=session)

    result = await _agent(runtime).start(_state())

    assert result.interrupt is None
    assert result.state["dry_run_completed"] is False
    assert result.state["submitted"] is False
    assert result.state["error_code"] == ApplyErrorCode.ATS_SELECTOR_DRIFT.value


async def test_final_screenshot_uses_the_configured_directory(tmp_path: Path) -> None:
    screenshot_dir = tmp_path / "screenshots"
    screenshot_dir.mkdir()
    runtime = _runtime(tmp_path, screenshot_dir=screenshot_dir)

    result = await _agent(runtime).start(_state())

    assert result.interrupt is None
    assert (screenshot_dir / "run-1_final.webp").is_file()
    assert not (tmp_path / "run-1_final.webp").exists()
    assert (tmp_path / "run-1_audit.json").is_file()


async def test_required_password_gate_fails_critic_without_llm(tmp_path: Path) -> None:
    html = """
    <html><head><title>Career Opportunities: Sign In</title></head><body>
      <form>
        <label for="username">Email Address</label>
        <input id="username" name="username" type="email" required>
        <label for="password">Password</label>
        <input id="password" name="password" type="password" required>
        <button id="signin" type="submit">Sign In</button>
      </form>
    </body></html>
    """
    llm = _FakeLLM()
    session = _RecordingSession(html)
    runtime = _runtime(tmp_path, html=html, session=session, llm=llm)
    agent = _agent(runtime)

    result = await agent.start(
        _state(
            ats_provider=AtsProvider.SUCCESSFACTORS,
            apply_url="https://replay.local/signin.html",
        )
    )

    assert result.interrupt is None
    assert result.state["error_code"] == ApplyErrorCode.CRITIC_VALIDATION_FAILED.value
    assert result.state["submitted"] is False
    assert llm.requests == []
    assert all(
        "password" not in str(fill["field_id"]).casefold() for fill in result.state["planned_fills"]
    )
    assert "#signin" not in session.clicked
    audit = json.loads((tmp_path / "run-1_audit.json").read_text(encoding="utf-8"))
    assert audit["error_code"] == ApplyErrorCode.CRITIC_VALIDATION_FAILED.value
    assert audit["submitted"] is False


async def test_captcha_then_otp_interrupts_resume_sequentially(tmp_path: Path) -> None:
    session = _RecordingSession(_fixture_html("workday_captcha_otp.html"))
    runtime = _runtime(tmp_path, session=session)
    agent = _agent(runtime)

    first = await agent.start(
        _state(
            ats_provider=AtsProvider.WORKDAY,
            apply_url="https://replay.local/workday_captcha_otp.html",
        )
    )
    assert first.interrupt is not None
    assert first.interrupt["reason"] == HitlReason.CAPTCHA.value

    second = await agent.resume("thread-1", {"completed": True})
    assert second.interrupt is not None
    assert second.interrupt["reason"] == HitlReason.OTP.value

    third = await agent.resume("thread-1", {"completed": True})
    assert third.interrupt is None
    assert set(third.state["cleared_challenges"]) == {"captcha", "otp"}
    assert third.state["hitl_blockers"] == []
    assert "#verificationCode" in third.state["human_owned_field_ids"]
    assert third.state["submitted"] is False


async def test_otp_provider_auto_fills_without_a_manual_interrupt(tmp_path: Path) -> None:
    provider = _FakeOtpProvider("778899")
    session = _RecordingSession(_fixture_html("workday_captcha_otp.html"))
    runtime = _runtime(tmp_path, session=session, otp_provider=provider)
    agent = _agent(runtime)

    with structlog.testing.capture_logs() as logs:
        first = await agent.start(
            _state(
                ats_provider=AtsProvider.WORKDAY,
                apply_url="https://replay.local/workday_captcha_otp.html",
            )
        )
        assert first.interrupt is not None
        assert first.interrupt["reason"] == HitlReason.CAPTCHA.value

        second = await agent.resume("thread-1", {"completed": True})

    assert second.interrupt is None
    assert provider.calls == 1
    assert "otp" in second.state["cleared_challenges"]
    rendered = json.dumps(logs, default=str)
    assert "778899" not in rendered


async def test_manual_otp_code_is_filled_and_never_logged(tmp_path: Path) -> None:
    session = _RecordingSession(_fixture_html("workday_captcha_otp.html"))
    runtime = _runtime(tmp_path, session=session)
    agent = _agent(runtime)

    with structlog.testing.capture_logs() as logs:
        first = await agent.start(
            _state(
                ats_provider=AtsProvider.WORKDAY,
                apply_url="https://replay.local/workday_captcha_otp.html",
            )
        )
        assert first.interrupt is not None
        second = await agent.resume("thread-1", {"completed": True})
        assert second.interrupt is not None
        assert second.interrupt["reason"] == HitlReason.OTP.value

        third = await agent.resume("thread-1", {"otp_code": "246810"})

    assert third.interrupt is None
    assert "otp" in third.state["cleared_challenges"]
    rendered = json.dumps(logs, default=str)
    assert "246810" not in rendered


async def test_unresolvable_major_interrupt_resumes_with_user_choice(tmp_path: Path) -> None:
    vault = _vault(
        degree_legal_title="B.Tech / B.E.",
        ai_data_priority=["Underwater Basket Weaving"],
        cse_swe_priority=["Underwater Basket Weaving"],
    )
    session = _RecordingSession(_fixture_html("successfactors_major_dropdown.html"))
    runtime = _runtime(tmp_path, session=session, vault=vault)
    agent = _agent(runtime)

    paused = await agent.start(
        _state(
            ats_provider=AtsProvider.SUCCESSFACTORS,
            apply_url="https://replay.local/successfactors_major_dropdown.html",
        )
    )
    assert paused.interrupt is not None
    assert paused.interrupt["reason"] == HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED.value
    assert paused.interrupt["field_id"] == "#major"

    resumed = await agent.resume(
        "thread-1",
        {"field_id": "#major", "option": "Artificial Intelligence and Data Science"},
    )

    assert resumed.interrupt is None
    major_fills = [fill for fill in resumed.state["planned_fills"] if fill["field_id"] == "#major"]
    assert major_fills[-1]["value"] == "Artificial Intelligence and Data Science"
    assert major_fills[-1]["source"] == "user_vault:major_override"
    assert HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED.value not in resumed.state["hitl_blockers"]


async def test_quota_exhausted_interrupt_accepts_manual_answers(tmp_path: Path) -> None:
    llm = _FakeLLM(error=QuotaExhaustedError(detail="offline fixture"))
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session, llm=llm)
    agent = _agent(runtime)

    paused = await agent.start(_state())
    assert paused.interrupt is not None
    assert paused.interrupt["reason"] == HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH.value

    resumed = await agent.resume(
        "thread-1",
        {"answers": {"Why do you want to join?": "Manual grounded answer."}},
    )

    assert resumed.interrupt is None
    assert resumed.state["qa_transcript"][-1]["answer"] == "Manual grounded answer."
    assert resumed.state["qa_transcript"][-1]["confidence"] == 1.0
    assert resumed.state["submitted"] is False
    assert HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH.value not in resumed.state["hitl_blockers"]


async def test_stall_guard_aborts_with_selector_drift(tmp_path: Path) -> None:
    session = _StalledSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session)

    result = await _agent(runtime).start(_state(run_mode=RunMode.AUTO_SUBMIT))

    assert result.interrupt is None
    assert result.state["error_code"] == ApplyErrorCode.ATS_SELECTOR_DRIFT.value
    assert result.state["submitted"] is False
    assert "#submit_application" not in session.clicked


async def test_step_budget_aborts_with_selector_drift(tmp_path: Path) -> None:
    fields = "".join(
        f'<label for="first_name_{index}">First Name</label>'
        f'<input id="first_name_{index}" name="first_name_{index}" type="text" required />'
        for index in range(13)
    )
    html = (
        "<html><head><title>Budget fixture</title></head><body><form>"
        f"{fields}"
        '<button id="submit_application" type="submit">Submit Application</button>'
        "</form></body></html>"
    )
    session = _RecordingSession(html)
    runtime = _runtime(tmp_path, html=html, session=session)

    result = await _agent(runtime).start(_state(run_mode=RunMode.AUTO_SUBMIT))

    assert result.interrupt is None
    assert result.state["error_code"] == ApplyErrorCode.ATS_SELECTOR_DRIFT.value
    assert result.state["step_count"] == MAX_STEPS
    assert result.state["submitted"] is False
    assert "#submit_application" not in session.clicked


async def test_qa_memory_cache_short_circuits_llm(tmp_path: Path) -> None:
    cache = _FakeQACache(
        {
            "Why do you want to join?": QAMemoryMatch(
                canonical_question="Why do you want to join?",
                answer_text="Cached grounded answer from a prior approved run.",
                similarity=0.92,
                cited_chunk_ids=[str(_CHUNK_B)],
            )
        }
    )
    llm = _FakeLLM(error=AssertionError("LLM must not be called on a qa_memory cache hit"))
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session, llm=llm, qa_cache=cache)

    result = await _agent(runtime).start(_state())

    assert result.interrupt is None
    assert result.state["qa_cache_hits"] == 1
    assert result.state["qa_transcript"][0]["cache_hit"] is True
    assert result.state["qa_transcript"][0]["answer"].startswith("Cached grounded answer")
    assert result.state["planned_fills"][-1]["source"] == "qa_memory"
    assert llm.requests == []


@pytest.mark.parametrize(
    ("track", "domain_tag", "expected_hint"),
    [
        (
            ResumeTrack.SWE_BACKEND,
            DomainTag.SWE_BACKEND,
            "API latency, concurrency, schema design",
        ),
        (
            ResumeTrack.AI_ML_AGENTIC,
            DomainTag.AI_ML_AGENTIC,
            "evaluation metrics, retrieval accuracy, data pipeline integrity",
        ),
    ],
)
async def test_track_positioning_hint_is_injected_into_llm_prompt(
    tmp_path: Path,
    track: ResumeTrack,
    domain_tag: DomainTag,
    expected_hint: str,
) -> None:
    llm = _FakeLLM()
    session = _RecordingSession(_fixture_html("greenhouse_standard.html"))
    runtime = _runtime(tmp_path, session=session, llm=llm)

    result = await _agent(runtime).start(_state(resume_track=track, domain_tag=domain_tag))

    assert result.interrupt is None
    assert len(llm.requests) == 1
    assert expected_hint in llm.requests[0].system_prompt
    assert expected_hint in result.state["positioning_hint"]
