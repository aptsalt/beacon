import assert from "node:assert/strict";
import { test } from "node:test";
import { undecided, withRunError } from "../src/failures.ts";
import { readEvents } from "../src/sse.ts";

const body = (...chunks: string[]) => new Blob(chunks).stream() as ReadableStream<Uint8Array>;
const token = 'data: {"type":"token","text":"Half an ans"}\n\n';

test("a stream that ends with done resolves and delivers every event", async () => {
  const seen: string[] = [];
  await readEvents(body(token, 'data: {"type":"done"}\n\n'), (e) => seen.push(e.type));
  assert.deepEqual(seen, ["token", "done"]);
});

test("a stream that closes without done is reported as cut off", async () => {
  const seen: string[] = [];
  await assert.rejects(readEvents(body(token), (e) => seen.push(e.type)), /before the answer finished/);
  assert.deepEqual(seen, ["token"]); // what did arrive is still shown
});

test("a partial answer keeps its text and shows the error", () => {
  assert.equal(withRunError("Half an ans", "network error"), "Half an ans\n\n⚠️ network error");
  assert.equal(withRunError("", "network error"), "⚠️ network error");
});

test("a decision that failed to send stays pending instead of reading as denied", () => {
  assert.equal(undecided("Action failed (HTTP 503)").status, "pending");
});
