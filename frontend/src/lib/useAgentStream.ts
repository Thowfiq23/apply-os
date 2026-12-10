"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { API_BASE_URL } from "./api";
import {
  parseAgentStreamEvent,
  sseEventNameSchema,
  type AgentStreamEvent,
} from "./schemas";

export const AGENT_STREAM_URL = `${API_BASE_URL}/api/v1/stream/events`;

export type AgentStreamStatus = "idle" | "connecting" | "open" | "reconnecting" | "closed";

export interface UseAgentStreamOptions {
  enabled?: boolean | undefined;
  url?: string | undefined;
  maxEvents?: number | undefined;
  eventSourceImpl?: typeof EventSource | undefined;
}

export interface UseAgentStreamResult {
  events: AgentStreamEvent[];
  status: AgentStreamStatus;
  lastError: string | null;
}

const MAX_EVENTS = 200;
const BASE_RETRY_MS = 1_000;
const MAX_RETRY_MS = 30_000;

export function useAgentStream(options: UseAgentStreamOptions = {}): UseAgentStreamResult {
  const {
    enabled = true,
    url = AGENT_STREAM_URL,
    maxEvents = MAX_EVENTS,
    eventSourceImpl,
  } = options;

  const [events, setEvents] = useState<AgentStreamEvent[]>([]);
  const [status, setStatus] = useState<AgentStreamStatus>(enabled ? "connecting" : "idle");
  const [lastError, setLastError] = useState<string | null>(null);

  const maxEventsRef = useRef(maxEvents);
  maxEventsRef.current = maxEvents;
  const attemptsRef = useRef(0);
  const sourceRef = useRef<EventSource | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const disposedRef = useRef(false);

  const connect = useCallback(() => {
    if (disposedRef.current) {
      return;
    }
    const constructorImpl =
      eventSourceImpl ??
      (typeof window === "undefined" ? undefined : window.EventSource);
    if (constructorImpl === undefined) {
      setStatus("closed");
      setLastError("EventSource is unavailable in this environment.");
      return;
    }

    sourceRef.current?.close();
    setStatus(attemptsRef.current === 0 ? "connecting" : "reconnecting");

    const source = new constructorImpl(url);
    sourceRef.current = source;

    source.onopen = () => {
      attemptsRef.current = 0;
      setStatus("open");
      setLastError(null);
    };

    for (const eventName of sseEventNameSchema.options) {
      source.addEventListener(eventName, (raw: Event) => {
        const data = (raw as MessageEvent<unknown>).data;
        if (typeof data !== "string") {
          return;
        }
        const parsed = parseAgentStreamEvent(eventName, data);
        if (parsed === null) {
          setLastError(`Ignored a malformed "${eventName}" event.`);
          return;
        }
        setEvents((current) => {
          const next = [...current, parsed];
          return next.length > maxEventsRef.current
            ? next.slice(next.length - maxEventsRef.current)
            : next;
        });
      });
    }

    source.onerror = () => {
      source.close();
      if (sourceRef.current === source) {
        sourceRef.current = null;
      }
      if (disposedRef.current) {
        return;
      }
      const attempt = attemptsRef.current + 1;
      attemptsRef.current = attempt;
      const delay = Math.min(BASE_RETRY_MS * 2 ** Math.min(attempt - 1, 5), MAX_RETRY_MS);
      setStatus("reconnecting");
      setLastError(`Stream disconnected. Reconnecting in ${Math.round(delay / 1_000)}s.`);
      timerRef.current = setTimeout(connect, delay);
    };
  }, [eventSourceImpl, url]);

  useEffect(() => {
    if (!enabled) {
      setStatus("idle");
      return;
    }
    disposedRef.current = false;
    attemptsRef.current = 0;
    connect();
    return () => {
      disposedRef.current = true;
      sourceRef.current?.close();
      sourceRef.current = null;
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [connect, enabled]);

  return { events, status, lastError };
}
