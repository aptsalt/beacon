import type { BeaconEvent } from "./types";

/**
 * Read a run's SSE body and dispatch each typed event. Every run ends with a "done"
 * event, so a body that closes without one was cut off: throw, or the UI would show
 * half an answer as if it were still coming.
 */
export async function readEvents(
  body: ReadableStream<Uint8Array>,
  onEvent: (e: BeaconEvent) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finished = false;

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    // SSE frames are separated by a blank line; each "data:" line carries one JSON event.
    let sep: number;
    while ((sep = buffer.indexOf("\n\n")) !== -1) {
      const frame = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      for (const line of frame.split("\n")) {
        if (line.startsWith("data:")) {
          const json = line.slice(5).trim();
          if (json) {
            try {
              const event = JSON.parse(json) as BeaconEvent;
              if (event.type === "done") finished = true;
              onEvent(event);
            } catch { /* ignore partial */ }
          }
        }
      }
    }
  }
  if (!finished) throw new Error("Connection closed before the answer finished");
}
