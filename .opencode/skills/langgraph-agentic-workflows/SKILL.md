---
name: langgraph-agentic-workflows
description: LangGraph StateGraph architecture, Postgres checkpointing, HITL interrupts, deterministic safety critics, and JSONL tracing.
---

# LangGraph Agentic Workflows

Use this skill for the application state machine, checkpointing, HITL interrupts, safety gates, and trace logging.

## State Discipline

- `ApplicationState` may contain only JSON/msgpack-serializable primitives, dicts, and lists.
- Convert Pydantic models with `.model_dump(mode="json")` before storing them in state.
- Never place live browser `Page` objects, Playwright handles, DB sessions, clients, or file handles in state; pass them through dependency injection.
- Always enforce `LANGGRAPH_STRICT_MSGPACK=true` before constructing `AsyncPostgresSaver`.

## Graph Flow & Safety Gate

- Route creative work as:

```text
plan_creative_qa -> safety_critic_gate -> act_and_verify
```

- Any submit action must be blocked when `critic_report.passed is False`.
- The critic is deterministic and must not call an LLM, network, database, browser, or clock.
- Re-check `run_mode` (`DRY_RUN`, `CO_PILOT`, `AUTO_SUBMIT`) at the submit boundary.

## HITL Interrupts

- Use `from langgraph.types import interrupt, Command`.
- Supported interrupt reasons:
  - `CO_PILOT_SUBMIT_APPROVAL`
  - `CAPTCHA`
  - `OTP`
  - `MAJOR_DROPDOWN_HITL_REQUIRED`
  - `LOW_CONFIDENCE_REVIEW`
  - `QUOTA_EXHAUSTED_MANUAL_FINISH`
- Persist `langgraph_thread_id` on `jobs_catalog` so a paused run can be resumed with `Command(resume=...)`.

## Drift Abort

- Abort with `ApplyErrorCode.ATS_SELECTOR_DRIFT` when:
  - `step_count > 12`, or
  - `dom_state_hash` repeats 3 times consecutively without progress.

## Tracing

- Write one JSONL trace event per node transition with `run_id`, `job_id`, `node`, `tier`, `resume_track`, `provider`, `tokens_in`, `tokens_out`, and `latency_ms`.
- Never write API keys, OAuth tokens, cookies, OTP codes, or raw email bodies to traces.
