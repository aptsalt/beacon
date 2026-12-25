import assert from "node:assert/strict";
import { test } from "node:test";
import { cleanSpans } from "../src/citations.ts";

const text = "Vacation days roll over each year.";
const spans = (...pairs: [number, number][]) =>
  cleanSpans(text, pairs.map(([start, end]) => ({ start, end, text: "", doc_ids: ["d"] })))
    .map((c) => text.slice(c.start, c.end));

test("a span that cuts a word grows to the whole word", () => {
  assert.deepEqual(spans([2, 11]), ["Vacation days"]);
});

test("a span already on word boundaries is left alone", () => {
  assert.deepEqual(spans([9, 13]), ["days"]);
  assert.deepEqual(spans([9, 14]), ["days "]); // does not swallow the next word
  assert.deepEqual(spans([8, 13]), [" days"]); // does not swallow the previous word
});

test("out-of-range offsets are clamped", () => {
  assert.deepEqual(spans([-5, 500]), [text]);
});

test("empty and inverted spans are dropped", () => {
  assert.deepEqual(spans([9, 9], [13, 9]), []);
});

test("spans are sorted and overlaps dropped", () => {
  assert.deepEqual(spans([19, 23], [0, 13], [9, 18]), ["Vacation days", "over"]);
});
