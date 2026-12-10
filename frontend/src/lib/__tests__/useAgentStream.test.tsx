import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  agentFieldFilledPayloadFixture,
  agentStepPayloadFixture,
  jobDiscoveredPayloadFixture,
  quotaUpdatedPayloadFixture,
} from "@/test/fixtures";
import { must } from "@/test/utils";
import { useAgentStream } from "@/lib/useAgentStream";

class MockEventSource {
  static instances: MockEventSource[] = [];

  readonly url: string;
  onopen: ((event: Event) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  closed = false;

  private readonly listeners = new Map<string, Array<(event: Event) => void>>();

  constructor(url: string | URL) {
    this.url = String(url);
    MockEventSource.instances.push(this);
  }

  addEventListener(name: string, listener: (event: Event) => void): void {
    const bucket = this.listeners.get(name) ?? [];
    bucket.push(listener);
    this.listeners.set(name, bucket);
  }

  close(): void {
    this.closed = true;
  }

  open(): void {
    this.onopen?.(new Event("open"));
  }

  fail(): void {
    this.onerror?.(new Event("error"));
  }

  emit(name: string, payload: unknown): void {
    this.emitRaw(name, JSON.stringify(payload));
  }

  emitRaw(name: string, raw: string): void {
    for (const listener of this.listeners.get(name) ?? []) {
      listener(new MessageEvent(name, { data: raw }));
    }
  }
}

const eventSourceImpl = MockEventSource as unknown as typeof EventSource;

afterEach(() => {
  vi.useRealTimers();
  MockEventSource.instances = [];
});

describe("useAgentStream", () => {
  it("connects to the documented stream endpoint and parses typed events", () => {
    const { result } = renderHook(() => useAgentStream({ eventSourceImpl }));
    const source = must(MockEventSource.instances[0]);

    expect(source.url).toBe("http://127.0.0.1:8000/api/v1/stream/events");
    expect(result.current.status).toBe("connecting");

    act(() => source.open());
    expect(result.current.status).toBe("open");
    expect(result.current.lastError).toBeNull();

    act(() => source.emit("job.discovered", jobDiscoveredPayloadFixture));
    act(() => source.emit("agent.step", agentStepPayloadFixture));

    expect(result.current.events).toHaveLength(2);
    expect(result.current.events[0]?.event).toBe("job.discovered");
    expect(result.current.events[1]?.event).toBe("agent.step");
  });

  it("keeps a bounded event log, dropping the oldest frames", () => {
    const { result } = renderHook(() => useAgentStream({ eventSourceImpl, maxEvents: 2 }));
    const source = must(MockEventSource.instances[0]);
    act(() => source.open());

    act(() => source.emit("job.discovered", jobDiscoveredPayloadFixture));
    act(() => source.emit("agent.field_filled", agentFieldFilledPayloadFixture));
    act(() => source.emit("quota.updated", quotaUpdatedPayloadFixture));

    expect(result.current.events.map((event) => event.event)).toEqual([
      "agent.field_filled",
      "quota.updated",
    ]);
  });

  it("ignores malformed frames without corrupting the log", () => {
    const { result } = renderHook(() => useAgentStream({ eventSourceImpl }));
    const source = must(MockEventSource.instances[0]);
    act(() => source.open());

    act(() => source.emitRaw("agent.step", "{broken"));
    act(() => source.emit("agent.step", { node: "missing-everything-else" }));

    expect(result.current.events).toHaveLength(0);
    expect(result.current.lastError).toContain("malformed");
  });

  it("reconnects with exponential backoff after an error", () => {
    vi.useFakeTimers();
    const { result, unmount } = renderHook(() => useAgentStream({ eventSourceImpl }));
    const first = must(MockEventSource.instances[0]);
    act(() => first.open());

    act(() => first.fail());
    expect(result.current.status).toBe("reconnecting");
    expect(result.current.lastError).toContain("Reconnecting in 1s");

    act(() => {
      vi.advanceTimersByTime(1_000);
    });
    expect(MockEventSource.instances).toHaveLength(2);
    const second = must(MockEventSource.instances[1]);

    act(() => second.open());
    expect(result.current.status).toBe("open");
    expect(result.current.lastError).toBeNull();

    unmount();
  });

  it("closes the EventSource on unmount and stays idle when disabled", () => {
    const { unmount } = renderHook(() => useAgentStream({ eventSourceImpl }));
    const source = must(MockEventSource.instances[0]);
    unmount();
    expect(source.closed).toBe(true);

    const disabled = renderHook(() => useAgentStream({ eventSourceImpl, enabled: false }));
    expect(disabled.result.current.status).toBe("idle");
    expect(MockEventSource.instances).toHaveLength(1);
  });
});
