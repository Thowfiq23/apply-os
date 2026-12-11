"""HITL-aware application orchestration for queue workers and resume endpoints.

The service is the imperative bridge between the LangGraph runtime and the
durable queue/audit storage. Paused runs persist ``needs_hitl`` (or
``needs_manual_finish`` for quota exhaustion) plus the LangGraph thread id so a
later ``Command(resume=...)`` call can continue from the checkpoint.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol, cast
from uuid import UUID, uuid4

import structlog

from apply_os.agent.hitl import (
    HitlRequest,
    HitlResolution,
    pause_error_code,
    pause_status,
)
from apply_os.agent.state import ApplicationState, new_application_state
from apply_os.db.application_repo import (
    ApplicationLogStore,
    ApplicationLogStoreError,
    ApplicationOutcome,
    ApplicationRunRecord,
)
from apply_os.domain.models import (
    ApplyErrorCode,
    BrowserTier,
    CriticReport,
    JobStatus,
    QATranscriptEntry,
    ResumeTrack,
    RunMode,
)
from apply_os.scheduler.worker import JobExecutionOutcome
from apply_os.storage import (
    ArtifactStore,
    ArtifactStoreError,
    PersistedArtifacts,
    persist_run_artifacts,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from apply_os.agent.graph import AgentRunResult
    from apply_os.db.jobs_repo import JobQueueStore
    from apply_os.domain.models import JobRecordModel

__all__ = [
    "ApplicationRunNotFoundError",
    "ApplicationRunService",
    "ApplicationRunner",
]

logger = structlog.get_logger(__name__)


class ApplicationRunNotFoundError(LookupError):
    """Raised when a resume targets a job that no longer exists."""


class ApplicationRunner(Protocol):
    """Minimal graph surface consumed by the orchestration service."""

    async def start(self, state: dict[str, Any]) -> AgentRunResult: ...

    async def resume(self, thread_id: str, value: Any) -> AgentRunResult: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _elapsed_ms(started_at: datetime, ended_at: datetime) -> int:
    return max(0, int((ended_at - started_at).total_seconds() * 1000))


class ApplicationRunService:
    """Start, pause, resume, archive, and audit one application run."""

    def __init__(
        self,
        *,
        runner: ApplicationRunner,
        job_store: JobQueueStore,
        artifact_store: ArtifactStore,
        application_logs: ApplicationLogStore,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._runner = runner
        self._job_store = job_store
        self._artifact_store = artifact_store
        self._application_logs = application_logs
        self._clock = clock

    async def execute_job(
        self,
        job: JobRecordModel,
        *,
        run_mode: RunMode = RunMode.DRY_RUN,
    ) -> JobExecutionOutcome:
        """Start one graph run and persist its pause or terminal outcome."""
        started_at = self._clock()
        run_id = uuid4().hex
        state = new_application_state(
            run_id=run_id,
            job_id=str(job.id),
            thread_id=f"{job.id}_{run_id}",
            run_mode=run_mode,
            ats_provider=job.ats_provider,
            apply_url=job.apply_url,
            domain_tag=job.domain_tag,
            apply_deadline=job.apply_deadline,
            jd_text=job.jd_text,
        )
        logger.info(
            "application_run_started",
            job_id=str(job.id),
            run_id=run_id,
            run_mode=run_mode.value,
            ats_provider=job.ats_provider.value,
        )
        result = await self._runner.start(cast("dict[str, Any]", state))
        return await self._handle_result(job, result, started_at)

    async def resume_job(
        self,
        job_id: UUID,
        resolution: HitlResolution | Mapping[str, Any],
    ) -> JobExecutionOutcome:
        """Resume a paused checkpoint with a validated operator reply."""
        job = await self._job_store.get_job(job_id)
        if job is None:
            raise ApplicationRunNotFoundError(f"job {job_id} does not exist")

        started_at = self._clock()
        thread_id = job.langgraph_thread_id
        if not thread_id:
            logger.warning(
                "application_resume_missing_thread",
                job_id=str(job.id),
                error_code=ApplyErrorCode.ATS_SELECTOR_DRIFT.value,
            )
            outcome = JobExecutionOutcome(
                status=JobStatus.FAILED,
                error_code=ApplyErrorCode.ATS_SELECTOR_DRIFT,
            )
            await self._transition(job, outcome, self._clock())
            return outcome

        parsed = (
            resolution
            if isinstance(resolution, HitlResolution)
            else HitlResolution.model_validate(dict(resolution))
        )
        logger.info(
            "application_run_resumed",
            job_id=str(job.id),
            thread_id=thread_id,
            reason=parsed.reason.value,
        )
        result = await self._runner.resume(thread_id, parsed.to_resume_value())
        return await self._handle_result(job, result, started_at)

    async def _handle_result(
        self,
        job: JobRecordModel,
        result: AgentRunResult,
        started_at: datetime,
    ) -> JobExecutionOutcome:
        if result.interrupt is not None:
            return await self._pause(job, result, started_at)
        if bool(result.state.get("quota_paused", False)):
            return await self._park_quota(job, result, started_at)
        return await self._complete(job, result, started_at)

    async def _park_quota(
        self,
        job: JobRecordModel,
        result: AgentRunResult,
        started_at: datetime,
    ) -> JobExecutionOutcome:
        """Park a quota-blocked run without writing a failed application audit row."""
        now = self._clock()
        outcome = JobExecutionOutcome(
            status=JobStatus.PAUSED_QUOTA,
            error_code=ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED,
            langgraph_thread_id=str(result.state.get("thread_id", "")) or job.langgraph_thread_id,
            resume_track_used=self._resume_track(result.state),
            resume_variant_hash=self._variant_hash(result.state),
        )
        await self._transition(job, outcome, now)
        logger.info(
            "application_run_quota_paused",
            job_id=str(job.id),
            status=outcome.status.value,
            duration_ms=_elapsed_ms(started_at, now),
        )
        return outcome

    async def _pause(
        self,
        job: JobRecordModel,
        result: AgentRunResult,
        started_at: datetime,
    ) -> JobExecutionOutcome:
        try:
            request = HitlRequest.from_interrupt(result.interrupt or {})
        except (TypeError, ValueError) as exc:
            logger.warning(
                "application_hitl_payload_invalid",
                job_id=str(job.id),
                error_type=type(exc).__name__,
                error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED.value,
            )
            outcome = JobExecutionOutcome(
                status=JobStatus.FAILED,
                error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            )
            await self._transition(job, outcome, self._clock())
            return outcome

        thread_id = str(result.state.get("thread_id", ""))
        outcome = JobExecutionOutcome(
            status=pause_status(request.reason),
            error_code=pause_error_code(request.reason),
            langgraph_thread_id=thread_id or job.langgraph_thread_id,
            resume_track_used=self._resume_track(result.state),
            resume_variant_hash=self._variant_hash(result.state),
        )
        now = self._clock()
        await self._transition(job, outcome, now)
        logger.info(
            "application_run_paused",
            job_id=str(job.id),
            thread_id=thread_id,
            reason=request.reason.value,
            status=outcome.status.value,
            duration_ms=_elapsed_ms(started_at, now),
        )
        return outcome

    async def _complete(
        self,
        job: JobRecordModel,
        result: AgentRunResult,
        started_at: datetime,
    ) -> JobExecutionOutcome:
        state = result.state
        status, application_outcome, error_code = self._terminal_outcome(state)
        now = self._clock()
        artifacts = await self._archive_artifacts(job, state)
        record = self._build_record(
            job,
            state,
            application_outcome=application_outcome,
            duration_ms=_elapsed_ms(started_at, now),
            artifacts=artifacts,
            applied_at=now,
        )
        await self._write_application_log(job, record)

        outcome = JobExecutionOutcome(
            status=status,
            error_code=error_code,
            langgraph_thread_id=str(state.get("thread_id", "")) or job.langgraph_thread_id,
            resume_track_used=self._resume_track(state),
            resume_variant_hash=self._variant_hash(state),
        )
        await self._transition(job, outcome, now)
        logger.info(
            "application_run_completed",
            job_id=str(job.id),
            status=status.value,
            outcome=application_outcome.value,
            error_code=None if error_code is None else error_code.value,
            submitted=bool(state.get("submitted", False)),
            dry_run_completed=bool(state.get("dry_run_completed", False)),
            tokens=int(state.get("total_tokens_used", 0)),
            duration_ms=_elapsed_ms(started_at, now),
        )
        return outcome

    async def _archive_artifacts(
        self,
        job: JobRecordModel,
        state: ApplicationState,
    ) -> PersistedArtifacts:
        try:
            return await persist_run_artifacts(
                store=self._artifact_store,
                run_id=str(state.get("run_id", "")),
                resume_path=str(state.get("resume_path", "")),
                resume_variant_hash=str(state.get("resume_variant_hash", "")),
                screenshot_webp_b64=state.get("screenshot_webp_b64"),
            )
        except ArtifactStoreError as exc:
            logger.warning(
                "application_artifact_upload_failed",
                job_id=str(job.id),
                run_id=str(state.get("run_id", "")),
                error_type=type(exc).__name__,
                error_code=ApplyErrorCode.NETWORK_TIMEOUT.value,
            )
            return PersistedArtifacts()

    async def _write_application_log(
        self,
        job: JobRecordModel,
        record: ApplicationRunRecord,
    ) -> None:
        try:
            await self._application_logs.record_run(record)
        except ApplicationLogStoreError as exc:
            logger.warning(
                "application_log_write_failed",
                job_id=str(job.id),
                run_id=str(record.id),
                error_type=type(exc).__name__,
                error_code=ApplyErrorCode.NETWORK_TIMEOUT.value,
            )

    def _build_record(
        self,
        job: JobRecordModel,
        state: ApplicationState,
        *,
        application_outcome: ApplicationOutcome,
        duration_ms: int,
        artifacts: PersistedArtifacts,
        applied_at: datetime,
    ) -> ApplicationRunRecord:
        final_snapshot = state.get("final_snapshot")
        browser_tier = BrowserTier.TIER_2_PATCHRIGHT.value
        if isinstance(final_snapshot, dict):
            raw_tier = final_snapshot.get("tier_used")
            if isinstance(raw_tier, str):
                try:
                    browser_tier = BrowserTier(raw_tier.upper()).value
                except ValueError:
                    browser_tier = BrowserTier.TIER_2_PATCHRIGHT.value

        critic_raw = state.get("critic_report")
        critic = CriticReport.model_validate(critic_raw) if isinstance(critic_raw, dict) else None
        transcript = [
            QATranscriptEntry.model_validate(entry) for entry in state.get("qa_transcript", [])
        ]
        return ApplicationRunRecord(
            job_id=job.id,
            run_mode=str(state.get("run_mode", RunMode.DRY_RUN.value)),
            browser_tier_used=browser_tier,
            resume_track=str(state.get("resume_track", ResumeTrack.SWE_BACKEND.value)),
            resume_variant_hash=str(state.get("resume_variant_hash", "")),
            selected_chunk_ids=[UUID(chunk_id) for chunk_id in state.get("selected_chunk_ids", [])],
            resume_storage_path=None if artifacts.resume is None else artifacts.resume.path,
            screenshot_storage_path=(
                None if artifacts.screenshot is None else artifacts.screenshot.path
            ),
            qa_transcript=transcript,
            critic_report=critic,
            total_tokens_used=int(state.get("total_tokens_used", 0)),
            duration_ms=duration_ms,
            outcome=application_outcome,
            trace_file_path=None,
            applied_at=applied_at,
        )

    def _terminal_outcome(
        self,
        state: ApplicationState,
    ) -> tuple[JobStatus, ApplicationOutcome, ApplyErrorCode | None]:
        raw_error = state.get("error_code")
        error_code = ApplyErrorCode(str(raw_error)) if raw_error else None
        if error_code is not None:
            return JobStatus.FAILED, ApplicationOutcome.FAILED, error_code
        if bool(state.get("submitted", False)):
            return JobStatus.APPLIED, ApplicationOutcome.APPLIED, None
        if bool(state.get("dry_run_completed", False)):
            return JobStatus.DRY_RUN_PASSED, ApplicationOutcome.DRY_RUN_PASSED, None
        if state.get("hitl_reason") == "CO_PILOT_REJECTED":
            return JobStatus.FAILED, ApplicationOutcome.FAILED, None
        return (
            JobStatus.FAILED,
            ApplicationOutcome.FAILED,
            ApplyErrorCode.ATS_SELECTOR_DRIFT,
        )

    async def _transition(
        self,
        job: JobRecordModel,
        outcome: JobExecutionOutcome,
        now: datetime,
    ) -> None:
        await self._job_store.transition_job_status(
            job.id,
            outcome.status,
            error_code=outcome.error_code,
            langgraph_thread_id=outcome.langgraph_thread_id,
            resume_track_used=outcome.resume_track_used,
            resume_variant_hash=outcome.resume_variant_hash,
            now=now,
        )

    @staticmethod
    def _resume_track(state: ApplicationState) -> ResumeTrack | None:
        raw_track = state.get("resume_track")
        if not raw_track:
            return None
        try:
            return ResumeTrack(str(raw_track))
        except ValueError:
            return None

    @staticmethod
    def _variant_hash(state: ApplicationState) -> str | None:
        value = state.get("resume_variant_hash")
        return value if isinstance(value, str) and value else None
