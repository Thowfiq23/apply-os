"""Unit tests for the pure domain contracts and canonical JSON schemas."""

from __future__ import annotations

import copy
import json
from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    BrowserTier,
    CodingProfile,
    CriticReport,
    CriticViolation,
    DomainTag,
    ExperienceCategory,
    ExperienceChunkModel,
    FormFieldSnapshot,
    JobRecordModel,
    JobStatus,
    LlmProvider,
    MajorDropdownPriority,
    ModelTier,
    PlannedFieldFill,
    PreferencesJson,
    ProfileJson,
    ProfileLinks,
    QAMemoryModel,
    QATranscriptEntry,
    ResumeTrack,
    RunMode,
    TrackScope,
    UserVaultModel,
)


def _profile_payload() -> dict[str, Any]:
    return cast(
        "dict[str, Any]",
        json.loads(
            """
            {
              "degree_legal_title": "B.Tech in Artificial Intelligence and Data Science",
              "degree_level": "Bachelor of Technology",
              "institution": "Example Institute of Technology",
              "cgpa": 8.5,
              "cgpa_scale": 10.0,
              "expected_graduation_year": 2027,
              "is_current_student": true,
              "available_for_full_time_now": true,
              "notice_period_days": 0,
              "requires_sponsorship": false,
              "work_authorized_countries": ["India"],
              "links": {
                "github": "https://github.com/username",
                "linkedin": "https://linkedin.com/in/username",
                "portfolio": "https://example.dev"
              },
              "coding_profiles": [
                {
                  "platform": "LeetCode",
                  "handle": "username",
                  "rating": 2100,
                  "badge": "Knight",
                  "solved_count": 260
                },
                {
                  "platform": "Codeforces",
                  "handle": "username",
                  "rating": 1450,
                  "badge": "Specialist",
                  "solved_count": null
                }
              ],
              "major_dropdown_priority": {
                "ai_data": [
                  "Artificial Intelligence and Data Science",
                  "Data Science",
                  "Artificial Intelligence",
                  "Computer Science and Engineering",
                  "Computer Science"
                ],
                "cse_swe": [
                  "Artificial Intelligence and Data Science",
                  "Computer Science and Engineering",
                  "Computer Science",
                  "Data Science",
                  "Information Technology"
                ]
              },
              "track_coursework": {
                "swe_backend": [
                  "Data Structures & Algorithms",
                  "Database Management Systems",
                  "Operating Systems",
                  "Computer Networks"
                ],
                "fullstack": [
                  "Data Structures & Algorithms",
                  "Database Management Systems",
                  "Software Engineering",
                  "Computer Networks"
                ],
                "ai_ml_agentic": [
                  "Machine Learning",
                  "Deep Learning",
                  "Probability & Statistics",
                  "Data Structures & Algorithms"
                ],
                "data_engineering": [
                  "Database Management Systems",
                  "Data Modeling & Warehousing",
                  "Probability & Statistics",
                  "Cloud Data Analytics"
                ]
              },
              "track_skill_order": {
                "swe_backend": ["Languages", "Backend & APIs", "Databases & Vector", "Cloud & DevOps", "AI & Agentic Systems"],
                "fullstack": ["Frontend", "Backend & APIs", "Languages", "Databases & Vector", "Cloud & DevOps"],
                "ai_ml_agentic": ["AI & Agentic Systems", "Languages", "Databases & Vector", "Backend & APIs", "Cloud & DevOps"],
                "data_engineering": ["Databases & Vector", "Languages", "AI & Agentic Systems", "Cloud & DevOps", "Backend & APIs"]
              },
              "skills_by_category": {
                "Languages": ["Python", "Java", "SQL", "TypeScript", "JavaScript"],
                "Backend & APIs": ["FastAPI", "Flask", "Node.js", "Express.js", "REST APIs"],
                "Frontend": ["React", "Next.js", "Tailwind CSS"],
                "Databases & Vector": ["PostgreSQL", "pgvector", "Supabase", "MongoDB", "Firebase"],
                "AI & Agentic Systems": ["LangGraph", "RAG", "MCP", "LLMs", "TensorFlow", "Keras", "Scikit-learn"],
                "Cloud & DevOps": ["Docker", "Git", "GitHub", "Railway", "Vercel"]
              }
            }
            """
        ),
    )


def _preferences_payload() -> dict[str, Any]:
    return cast(
        "dict[str, Any]",
        json.loads(
            """
            {
              "target_domains": ["swe_backend", "fullstack", "ai_ml_agentic", "data_engineering", "swe_general"],
              "min_ctc_lpa": 10.0,
              "max_yoe_required": 1,
              "accepted_degree_patterns": [
                "computer science",
                "cse",
                "cs/it",
                "information technology",
                "data science",
                "artificial intelligence",
                "allied",
                "related field",
                "quantitative"
              ],
              "rejected_degree_patterns": [
                "phd required",
                "doctorate required",
                "mechanical engineering only",
                "civil engineering only"
              ],
              "blocked_companies": [],
              "preferred_locations": ["Chennai", "Bengaluru", "Hyderabad", "Remote"],
              "remote_ok": true,
              "min_fit_score": 72.0
            }
            """
        ),
    )


@pytest.mark.unit
def test_canonical_enums_match_documented_values() -> None:
    assert {item.value for item in ApplyErrorCode} == {
        "HARD_FILTER_DISQUALIFIED",
        "JOB_EXPIRED",
        "QUOTA_ALL_PROVIDERS_EXHAUSTED",
        "BROWSER_LIGHTPANDA_UNAVAILABLE",
        "ATS_IFRAME_ESCALATION_NEEDED",
        "ATS_SELECTOR_DRIFT",
        "MAJOR_DROPDOWN_HITL_REQUIRED",
        "CAPTCHA_HITL_REQUIRED",
        "OTP_HITL_REQUIRED",
        "CRITIC_VALIDATION_FAILED",
        "LOW_CONFIDENCE_HITL_REQUIRED",
        "TYPST_COMPILE_ERROR",
        "NETWORK_TIMEOUT",
        "ATS_RATE_LIMITED",
    }
    assert {item.value for item in DomainTag} == {
        "swe_backend",
        "fullstack",
        "ai_ml_agentic",
        "data_engineering",
        "swe_general",
    }
    assert {item.value for item in ResumeTrack} == {
        "swe_backend",
        "fullstack",
        "ai_ml_agentic",
        "data_engineering",
    }
    assert {item.value for item in AtsProvider} == {
        "greenhouse",
        "lever",
        "ashby",
        "workday",
        "icims",
        "successfactors",
        "smartrecruiters",
        "oracle_hcm",
        "linkedin",
        "other",
    }
    assert {item.value for item in RunMode} == {"DRY_RUN", "CO_PILOT", "AUTO_SUBMIT"}
    assert {item.value for item in BrowserTier} == {
        "TIER_0_HTTP",
        "TIER_1_LIGHTPANDA",
        "TIER_2_PATCHRIGHT",
    }
    assert {item.value for item in JobStatus} == {
        "discovered",
        "rejected_filter",
        "queued",
        "running",
        "paused_quota",
        "needs_hitl",
        "needs_manual_finish",
        "applied",
        "dry_run_passed",
        "failed",
        "expired",
        "oa_received",
        "interview",
        "rejected_company",
        "offer",
    }
    assert {item.value for item in ExperienceCategory} == {
        "project",
        "internship",
        "work",
        "achievement",
        "skill_story",
        "certification",
    }
    assert {item.value for item in TrackScope} == {
        "all",
        "swe_backend",
        "fullstack",
        "ai_ml_agentic",
        "data_engineering",
    }
    assert {item.value for item in LlmProvider} == {"groq", "nvidia", "gemini", "openrouter"}
    assert {item.value for item in ModelTier} == {"small", "large", "vision"}


@pytest.mark.unit
def test_profile_json_parses_exact_schema_contract() -> None:
    payload = _profile_payload()

    profile = ProfileJson.model_validate_json(json.dumps(payload))

    assert profile.degree_legal_title == "B.Tech in Artificial Intelligence and Data Science"
    assert profile.is_current_student is True
    assert profile.available_for_full_time_now is True
    assert profile.cgpa == pytest.approx(8.5)
    assert profile.links.github == "https://github.com/username"
    assert profile.coding_profiles[0].solved_count == 260
    assert profile.coding_profiles[1].solved_count is None
    assert profile.major_dropdown_priority.ai_data[0] == (
        "Artificial Intelligence and Data Science"
    )
    assert set(profile.track_coursework) == set(ResumeTrack)
    assert set(profile.track_skill_order) == set(ResumeTrack)
    assert profile.track_coursework[ResumeTrack.AI_ML_AGENTIC][0] == "Machine Learning"
    assert profile.skills_by_category["Languages"][0] == "Python"


@pytest.mark.unit
def test_preferences_json_parses_exact_schema_contract() -> None:
    preferences = PreferencesJson.model_validate_json(json.dumps(_preferences_payload()))

    assert preferences.target_domains == list(DomainTag)
    assert preferences.min_ctc_lpa == pytest.approx(10.0)
    assert preferences.max_yoe_required == 1
    assert preferences.remote_ok is True
    assert preferences.min_fit_score == pytest.approx(72.0)
    assert "cse" in preferences.accepted_degree_patterns
    assert preferences.blocked_companies == []


@pytest.mark.unit
def test_profile_rejects_extra_fields_at_any_level() -> None:
    payload = _profile_payload()
    payload["unexpected"] = "nope"
    with pytest.raises(ValidationError):
        ProfileJson.model_validate(payload)

    nested_payload = _profile_payload()
    links = cast("dict[str, Any]", nested_payload["links"])
    links["twitter"] = "https://x.com/username"
    with pytest.raises(ValidationError):
        ProfileJson.model_validate(nested_payload)


@pytest.mark.unit
def test_profile_strictly_rejects_coerced_scalar_types() -> None:
    wrong_cgpa = _profile_payload()
    wrong_cgpa["cgpa"] = "8.5"
    with pytest.raises(ValidationError):
        ProfileJson.model_validate(wrong_cgpa)

    wrong_student_flag = _profile_payload()
    wrong_student_flag["is_current_student"] = 1
    with pytest.raises(ValidationError):
        ProfileJson.model_validate(wrong_student_flag)


@pytest.mark.unit
def test_major_dropdown_priority_requires_both_non_empty_lists() -> None:
    payload = _profile_payload()
    priority = cast("dict[str, Any]", payload["major_dropdown_priority"])
    priority["ai_data"] = []
    with pytest.raises(ValidationError):
        ProfileJson.model_validate(payload)

    missing = _profile_payload()
    priority = cast("dict[str, Any]", missing["major_dropdown_priority"])
    del priority["cse_swe"]
    with pytest.raises(ValidationError):
        ProfileJson.model_validate(missing)


@pytest.mark.unit
def test_track_maps_must_cover_all_four_resume_tracks() -> None:
    missing_track = _profile_payload()
    coursework = cast("dict[str, Any]", missing_track["track_coursework"])
    del coursework["data_engineering"]
    with pytest.raises(ValidationError):
        ProfileJson.model_validate(missing_track)

    unknown_track = _profile_payload()
    skill_order = cast("dict[str, Any]", unknown_track["track_skill_order"])
    skill_order["devops"] = ["Docker"]
    with pytest.raises(ValidationError):
        ProfileJson.model_validate(unknown_track)


@pytest.mark.unit
def test_preferences_reject_unknown_domains_and_extra_fields() -> None:
    invalid_domain = _preferences_payload()
    invalid_domain["target_domains"] = ["swe_backend", "marketing"]
    with pytest.raises(ValidationError):
        PreferencesJson.model_validate(invalid_domain)

    extra = _preferences_payload()
    extra["unknown_preference"] = True
    with pytest.raises(ValidationError):
        PreferencesJson.model_validate(extra)

    loose_int = _preferences_payload()
    loose_int["max_yoe_required"] = "1"
    with pytest.raises(ValidationError):
        PreferencesJson.model_validate(loose_int)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("field_name", "value"),
    [("min_ctc_lpa", -1.0), ("min_fit_score", 101.0), ("max_yoe_required", -1)],
)
def test_preferences_reject_out_of_range_values(field_name: str, value: float) -> None:
    payload = _preferences_payload()
    payload[field_name] = value
    with pytest.raises(ValidationError):
        PreferencesJson.model_validate(payload)


@pytest.mark.unit
def test_user_vault_model_carries_validated_nested_contracts() -> None:
    vault = UserVaultModel.model_validate(
        {
            "full_name": "Thowfiq Test",
            "email": "thowfiq@example.dev",
            "phone": "+91-9000000000",
            "location_city": "Chennai",
            "location_country": "India",
            "profile_json": _profile_payload(),
            "preferences_json": _preferences_payload(),
            "base_typst_template": "#let title = [Resume]",
        }
    )

    assert isinstance(vault.id, UUID)
    assert vault.profile_json.degree_legal_title == (
        "B.Tech in Artificial Intelligence and Data Science"
    )
    assert vault.preferences_json.target_domains[-1] is DomainTag.SWE_GENERAL
    assert vault.updated_at is None


@pytest.mark.unit
def test_experience_chunk_and_qa_memory_models_are_strict_and_typed() -> None:
    chunk = ExperienceChunkModel.model_validate(
        {
            "category": "project",
            "title": "Agentic Resume Tailor",
            "organization": "Personal",
            "date_range": "2025-01 to 2025-06",
            "tech_stack": ["Python", "FastAPI"],
            "track_tags": ["ai_ml_agentic", "swe_backend"],
            "content": "Built a local-first LangGraph agent.",
            "metrics_json": [{"metric": "latency_ms", "value": 120}],
            "embedding": [0.01, 0.02],
        }
    )
    assert chunk.category is ExperienceCategory.PROJECT
    assert chunk.track_tags == [ResumeTrack.AI_ML_AGENTIC, ResumeTrack.SWE_BACKEND]
    assert chunk.is_active is True

    qa_entry = QAMemoryModel.model_validate(
        {
            "canonical_question": "Why do you want to work here?",
            "answer_text": "I want to build reliable backend systems.",
            "question_category": "motivation",
            "track_scope": "all",
            "cited_chunk_ids": [str(uuid4())],
        }
    )
    assert qa_entry.track_scope is TrackScope.ALL
    assert qa_entry.usage_count == 1
    assert qa_entry.approved_by_user is True

    with pytest.raises(ValidationError):
        ExperienceChunkModel.model_validate(
            {
                "category": "volunteering",
                "title": "Unknown category",
                "content": "Should fail.",
            }
        )


@pytest.mark.unit
def test_job_record_model_parses_db_status_and_error_enums() -> None:
    job = JobRecordModel.model_validate(
        {
            "external_hash": "a" * 64,
            "source": "greenhouse",
            "ats_provider": "greenhouse",
            "company": "Example Corp",
            "title": "Backend Engineer",
            "domain_tag": "swe_backend",
            "location": "Chennai, India",
            "is_remote": False,
            "apply_url": "https://boards.greenhouse.io/example/jobs/123",
            "jd_text": "Build Python services.",
            "fit_score": 87.5,
            "status": "queued",
            "langgraph_thread_id": "thread-1",
            "last_error_code": "NETWORK_TIMEOUT",
            "created_at": "2026-01-02T03:04:05Z",
        }
    )

    assert job.ats_provider is AtsProvider.GREENHOUSE
    assert job.domain_tag is DomainTag.SWE_BACKEND
    assert job.status is JobStatus.QUEUED
    assert job.last_error_code is ApplyErrorCode.NETWORK_TIMEOUT
    assert job.estimated_tokens == 1500
    assert isinstance(job.created_at, datetime)
    assert job.created_at is not None
    assert job.created_at.tzinfo is not None

    with pytest.raises(ValidationError):
        JobRecordModel.model_validate(
            {
                "external_hash": "b" * 64,
                "source": "manual",
                "ats_provider": "greenhouse",
                "company": "Example Corp",
                "title": "Backend Engineer",
                "domain_tag": "swe_backend",
                "apply_url": "https://example.dev/jobs/1",
                "jd_text": "Build things.",
                "status": "pending_everything",
            }
        )


@pytest.mark.unit
def test_form_fill_qa_and_critic_models() -> None:
    snapshot = FormFieldSnapshot.model_validate(
        {
            "field_id": "candidate_email",
            "label": "Email Address",
            "field_type": "email",
            "required": True,
            "options": [],
            "selector": "#email",
            "confidence": 0.99,
        }
    )
    assert snapshot.field_id == "candidate_email"
    assert snapshot.disabled is False

    fill = PlannedFieldFill.model_validate(
        {
            "field_id": "candidate_email",
            "value": "thowfiq@example.dev",
            "tier_used": 0,
            "confidence": 0.99,
        }
    )
    assert fill.value == "thowfiq@example.dev"
    assert fill.requires_hitl is False

    transcript = QATranscriptEntry.model_validate(
        {
            "field_label": "Why do you want this role?",
            "tier_used": 1,
            "retrieved_chunk_ids": [],
            "answer": "Grounded answer only.",
            "confidence": 0.82,
            "cache_hit": False,
        }
    )
    assert transcript.confidence == pytest.approx(0.82)

    violation = CriticViolation.model_validate(
        {
            "code": "CRITIC_VALIDATION_FAILED",
            "rule": "legal_degree_title",
            "message": "Resume PDF is missing the legal degree title.",
            "field_label": "resume",
        }
    )
    report = CriticReport(passed=False, violations=[violation])
    assert report.passed is False
    assert report.violations[0].code is ApplyErrorCode.CRITIC_VALIDATION_FAILED

    with pytest.raises(ValidationError):
        FormFieldSnapshot.model_validate(
            {
                "field_id": "bad_confidence",
                "label": "Bad",
                "field_type": "text",
                "confidence": 1.5,
            }
        )


@pytest.mark.unit
def test_all_strict_models_declare_extra_forbid_and_strict() -> None:
    models = (
        CodingProfile,
        ProfileLinks,
        MajorDropdownPriority,
        ProfileJson,
        PreferencesJson,
        UserVaultModel,
        ExperienceChunkModel,
        QAMemoryModel,
        JobRecordModel,
        FormFieldSnapshot,
        PlannedFieldFill,
        QATranscriptEntry,
        CriticViolation,
        CriticReport,
    )

    for model in models:
        assert model.model_config.get("extra") == "forbid", model.__name__
        assert model.model_config.get("strict") is True, model.__name__


@pytest.mark.unit
def test_profile_round_trips_without_losing_legal_degree_title() -> None:
    profile = ProfileJson.model_validate(_profile_payload())
    round_tripped = ProfileJson.model_validate(copy.deepcopy(profile.model_dump()))

    assert round_tripped.degree_legal_title == profile.degree_legal_title
    assert round_tripped == profile
