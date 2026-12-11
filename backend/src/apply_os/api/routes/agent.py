"""Agent runtime status, scheduler control, manual runs, and HITL resumes."""

from __future__ import annotations

from uuid import UUID  # noqa: TC003  # FastAPI resolves path annotations at runtime

from fastapi import APIRouter, status

from apply_os.agent.hitl import HitlReason, HitlResolution
from apply_os.agent.service import ApplicationRunNotFoundError
from apply_os.db.application_repo import utc_day_start
from apply_os.domain.models import (
    ApplyErrorCode,
    JobRecordModel,
    JobStatus,
    QAMemoryModel,
    RunMode,
    TrackScope,
)
from apply_os.scheduler.worker import JobExecutionOutcome

from ..deps import ApiContainer, ContainerDep  # noqa: TC001  # FastAPI resolves these at runtime
from ..errors import ApiError
from ..schemas import (
    AgentControlRequest,
    AgentControlResponse,
    AgentStatusResponse,
    HitlResumeRequest,
    QuotaSummaryItem,
)

__all__ = ["router"]

router = APIRouter(prefix="/agent", tags=["agent"])

_HITL_STATUSES = frozenset(
    {JobStatus.NEEDS_HITL, JobStatus.NEEDS_MANUAL_FINISH, JobStatus.PAUSED_QUOTA}
)


def _validation_error(detail: str) -> ApiError:
    return ApiError(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
        detail=detail,
    )


async def _quota_summary(container: ApiContainer) -> list[QuotaSummaryItem]:
    buckets = await container.quota_store.list_all()
    ordered = sorted(buckets, key=lambda bucket: (bucket.provider.value, bucket.model_tier.value))
    summary: list[QuotaSummaryItem] = []
    for bucket in ordered:
        used_ratio = bucket.usage_ratio()
        summary.append(
            QuotaSummaryItem(
                provider=bucket.provider,
                model_tier=bucket.model_tier,
                daily_budget_tokens=bucket.daily_budget_tokens,
                tokens_used_today=bucket.tokens_used_today,
                used_ratio=used_ratio,
                reserve_mode_active=used_ratio >= container.quota_ledger.ceiling_ratio,
                resets_at=bucket.resets_at,
            )
        )
    return summary


def _count_submit(container: ApiContainer, outcome: JobExecutionOutcome) -> None:
    if outcome.status is JobStatus.APPLIED:
        container.agent.daily_submits_used += 1


def _daily_cap_error() -> ApiError:
    return ApiError(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        error_code=ApplyErrorCode.ATS_RATE_LIMITED,
        detail="daily application cap reached; wait for the next UTC day",
    )


async def _persisted_daily_submits(container: ApiContainer) -> int:
    return await container.applications.count_applied_since(utc_day_start(container.clock()))


@router.get("/status", response_model=AgentStatusResponse)
async def agent_status(container: ContainerDep) -> AgentStatusResponse:
    """Return scheduler state, active mode, quota usage, and submit counters."""
    return AgentStatusResponse(
        scheduler_running=container.scheduler.running,
        run_mode=container.agent.run_mode,
        active_job_id=container.agent.active_job_id,
        quota_summary=await _quota_summary(container),
        daily_submits_used=await _persisted_daily_submits(container),
        daily_submits_cap=container.daily_submits_cap,
    )


@router.post("/control", response_model=AgentControlResponse)
async def control_agent(
    payload: AgentControlRequest,
    container: ContainerDep,
) -> AgentControlResponse:
    """Start or pause the scheduler, or switch the active run mode."""
    if payload.action == "start":
        container.scheduler.start()
    elif payload.action == "pause":
        container.scheduler.pause()
    else:
        if payload.run_mode is None:  # pragma: no cover - validated by the request model
            raise _validation_error("run_mode is required when action is set_mode")
        container.agent.run_mode = payload.run_mode
    return AgentControlResponse(
        scheduler_running=container.scheduler.running,
        run_mode=container.agent.run_mode,
    )


@router.post("/jobs/{job_id}/run", response_model=JobExecutionOutcome)
async def run_job_now(job_id: UUID, container: ContainerDep) -> JobExecutionOutcome:
    """Execute one job immediately using the currently selected run mode."""
    job = await container.jobs.get_job(job_id)
    if job is None:
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="job not found",
        )
    if container.agent.run_mode is RunMode.AUTO_SUBMIT:
        used = await _persisted_daily_submits(container)
        if used >= container.daily_submits_cap:
            raise _daily_cap_error()
    container.agent.active_job_id = job_id
    try:
        outcome = await container.run_service.execute_job(
            job,
            run_mode=container.agent.run_mode,
        )
    except ApplicationRunNotFoundError as exc:
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="job not found",
        ) from exc
    finally:
        container.agent.active_job_id = None
    _count_submit(container, outcome)
    return outcome


def _resolution_for_job(job: JobRecordModel, payload: HitlResumeRequest) -> HitlResolution:
    error_code = job.last_error_code
    answers = {item.field_id: item.answer for item in payload.edited_answers}

    if error_code is ApplyErrorCode.OTP_HITL_REQUIRED:
        if payload.decision == "abort":
            return HitlResolution(reason=HitlReason.OTP, completed=False)
        if payload.otp_code is None:
            raise _validation_error("otp_code is required to complete this HITL pause")
        return HitlResolution(
            reason=HitlReason.OTP,
            completed=True,
            otp_code=payload.otp_code,
        )

    if error_code is ApplyErrorCode.CAPTCHA_HITL_REQUIRED:
        if payload.decision == "abort":
            return HitlResolution(reason=HitlReason.CAPTCHA, completed=False)
        if payload.captcha_solved is not True:
            raise _validation_error("captcha_solved must be true to complete this HITL pause")
        return HitlResolution(reason=HitlReason.CAPTCHA, completed=True)

    if error_code is ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED:
        if payload.selected_major_option is None:
            raise _validation_error("selected_major_option is required to complete this HITL pause")
        return HitlResolution(
            reason=HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED,
            option=payload.selected_major_option,
        )

    if error_code is ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED:
        return HitlResolution(
            reason=HitlReason.LOW_CONFIDENCE_REVIEW,
            approved=payload.decision != "abort",
            answers=answers,
        )

    if error_code is ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED:
        return HitlResolution(
            reason=HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH,
            answers=answers,
        )

    return HitlResolution(
        reason=HitlReason.CO_PILOT_SUBMIT_APPROVAL,
        approved=payload.decision != "abort",
    )


async def _persist_approved_answers(
    container: ApiContainer,
    payload: HitlResumeRequest,
) -> None:
    now = container.clock()
    for edited in payload.edited_answers:
        if not edited.save_to_qa_memory:
            continue
        canonical_question = (
            edited.field_label.strip()
            if edited.field_label is not None and edited.field_label.strip()
            else edited.field_id
        )
        scope = edited.track_scope if edited.track_scope is not None else TrackScope.ALL
        memories = await container.vault.list_qa_memory()
        existing = next(
            (memory for memory in memories if memory.canonical_question == canonical_question),
            None,
        )
        if existing is None:
            memory = QAMemoryModel(
                canonical_question=canonical_question,
                answer_text=edited.answer,
                question_category="edited_answer",
                track_scope=scope,
                approved_by_user=True,
                created_at=now,
                updated_at=now,
            )
        else:
            memory = existing.model_copy(
                update={
                    "answer_text": edited.answer,
                    "track_scope": scope,
                    "approved_by_user": True,
                    "updated_at": now,
                },
                deep=True,
            )
        await container.vault.upsert_qa_memory(memory)


@router.post("/jobs/{job_id}/resume", response_model=JobExecutionOutcome)
async def resume_job(
    job_id: UUID,
    payload: HitlResumeRequest,
    container: ContainerDep,
) -> JobExecutionOutcome:
    """Resume a paused LangGraph checkpoint with an operator resolution."""
    job = await container.jobs.get_job(job_id)
    if job is None:
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="job not found",
        )
    if job.status not in _HITL_STATUSES:
        raise _validation_error("job is not paused for human review")
    if job.status is JobStatus.PAUSED_QUOTA:
        raise ApiError(
            status_code=status.HTTP_409_CONFLICT,
            error_code=ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED,
            detail="quota-paused runs resume automatically after the next provider reset",
        )
    if container.agent.run_mode is RunMode.AUTO_SUBMIT:
        used = await _persisted_daily_submits(container)
        if used >= container.daily_submits_cap:
            raise _daily_cap_error()

    resolution = _resolution_for_job(job, payload)
    container.agent.active_job_id = job_id
    try:
        outcome = await container.run_service.resume_job(job_id, resolution)
    except ApplicationRunNotFoundError as exc:
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="job not found",
        ) from exc
    finally:
        container.agent.active_job_id = None

    await _persist_approved_answers(container, payload)
    _count_submit(container, outcome)
    return outcome
