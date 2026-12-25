import { readEvents } from "./sse";
import type { BeaconEvent, Rating } from "./types";

// Same-origin by default in production (frontend + API behind one host);
// VITE_API_BASE overrides for split hosting; localhost:8000 for dev.
const BASE = import.meta.env.VITE_API_BASE ?? (import.meta.env.DEV ? "http://localhost:8000" : "");

export async function decideAction(
  action_id: string,
  decision: "allow" | "deny",
  reason?: string,
): Promise<{ status: "executed" | "declined"; result: string }> {
  const r = await fetch(`${BASE}/api/action`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action_id, decision, reason }),
  });
  if (!r.ok) throw new Error(`Action failed (HTTP ${r.status})`);
  return r.json();
}

export async function sendFeedback(payload: {
  run_id: string;
  query: string;
  mode?: string;
  items: { segment_id: string; segment_type: string; text: string; rating: Rating }[];
  comment?: string;
}): Promise<{ ok: boolean; stored: number; durable: boolean }> {
  const r = await fetch(`${BASE}/api/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!r.ok) throw new Error(`Feedback failed (HTTP ${r.status})`);
  return r.json();
}

export async function getHealth(): Promise<{ mode: string; chat_model: string | null }> {
  const r = await fetch(`${BASE}/api/health`);
  if (!r.ok) throw new Error(`Health check failed (HTTP ${r.status})`);
  return r.json();
}

/**
 * Stream a chat turn. Parses the SSE response by hand (no EventSource — we need POST)
 * and dispatches each typed event (see sse.ts). This is one of the deliberately hand-built
 * primitives: a minimal, dependency-free SSE reader over fetch + ReadableStream.
 */
export async function streamChat(
  message: string,
  connectors: string[] | undefined,
  onEvent: (e: BeaconEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${BASE}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message, connectors }),
    signal,
  });
  if (!res.ok) throw new Error(`Request failed (HTTP ${res.status})`);
  if (!res.body) throw new Error("No response stream");
  await readEvents(res.body, onEvent);
}
