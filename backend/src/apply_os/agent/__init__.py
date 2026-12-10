"""Typed LangGraph application agent for ApplyOS.

The package exposes only msgpack-safe state models, the injected runtime
container, HITL contracts, the checkpoint helpers, and the orchestration facade.
"""

from __future__ import annotations

from apply_os.agent.checkpointing import (
    ThreadedPostgresCheckpointer,
    build_postgres_checkpointer,
    build_unit_checkpointer,
    configure_strict_msgpack,
    use_thread_backed_checkpointer,
)
from apply_os.agent.graph import (
    MAX_STEPS,
    STALL_REPEAT_LIMIT,
    AgentRunResult,
    ApplicationAgent,
    build_application_graph,
)
from apply_os.agent.hitl import (
    HitlReason,
    HitlRequest,
    HitlResolution,
    ensure_primitive_payload,
    pause_error_code,
    pause_status,
)
from apply_os.agent.prompts import POSITIONING_HINTS, positioning_hint
from apply_os.agent.runtime import (
    AgentRuntime,
    CreativeAnswer,
    JsonlTraceSink,
    QAMemoryCache,
    QAMemoryMatch,
    QuotaProbe,
    ResumeArtifact,
    ResumeService,
    StructuredLLM,
    TraceSink,
)
from apply_os.agent.service import (
    ApplicationRunner,
    ApplicationRunNotFoundError,
    ApplicationRunService,
)
from apply_os.agent.state import (
    ApplicationState,
    ApplicationStateModel,
    AuditEntry,
    CreativeQuestion,
    ObservedControl,
    SerializedSnapshot,
    new_application_state,
    validate_application_state,
)

__all__ = [
    "MAX_STEPS",
    "POSITIONING_HINTS",
    "STALL_REPEAT_LIMIT",
    "AgentRunResult",
    "AgentRuntime",
    "ApplicationAgent",
    "ApplicationRunNotFoundError",
    "ApplicationRunService",
    "ApplicationRunner",
    "ApplicationState",
    "ApplicationStateModel",
    "AuditEntry",
    "CreativeAnswer",
    "CreativeQuestion",
    "HitlReason",
    "HitlRequest",
    "HitlResolution",
    "JsonlTraceSink",
    "ObservedControl",
    "QAMemoryCache",
    "QAMemoryMatch",
    "QuotaProbe",
    "ResumeArtifact",
    "ResumeService",
    "SerializedSnapshot",
    "StructuredLLM",
    "ThreadedPostgresCheckpointer",
    "TraceSink",
    "build_application_graph",
    "build_postgres_checkpointer",
    "build_unit_checkpointer",
    "configure_strict_msgpack",
    "ensure_primitive_payload",
    "new_application_state",
    "pause_error_code",
    "pause_status",
    "positioning_hint",
    "use_thread_backed_checkpointer",
    "validate_application_state",
]
