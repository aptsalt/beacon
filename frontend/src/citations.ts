import type { Citation } from "./types";

/**
 * Span hygiene: offsets from the model can drift from the rendered string, so every
 * span is clamped to the text, snapped outward to word boundaries when it lands
 * inside a word (a citation must never slice a word), sorted, and overlaps dropped.
 */
export function cleanSpans(text: string, citations: Citation[]): Citation[] {
  const clamp = (i: number) => Math.max(0, Math.min(i, text.length));
  const insideWord = (i: number) => i > 0 && i < text.length && !/\s/.test(text[i - 1]) && !/\s/.test(text[i]);
  const snap = (i: number, step: 1 | -1) => {
    let j = clamp(i);
    while (insideWord(j)) j += step;
    return j;
  };

  let cursor = 0;
  return citations
    .map((c) => ({ ...c, start: snap(c.start, -1), end: snap(c.end, 1) }))
    .filter((c) => c.end > c.start)
    .sort((a, b) => a.start - b.start)
    .filter((c) => {
      if (c.start < cursor) return false;
      cursor = c.end;
      return true;
    });
}
