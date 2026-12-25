# Beacon architecture

A two-minute read. Checked against the code at commit `6e13157`, updated for pull request #6.

## What it does

Beacon is a small question-answering workspace: you ask a question, an agent picks which
of three sample sources (wiki, tickets, calendar) to search, retrieves documents, and
streams back an answer with citations that point at those documents.
If the question asks for a side effect (for example drafting an email), the agent only
proposes it and a person allows or denies it; nothing runs on its own. With no Cohere key
(the hosted demo) it runs in mock mode: keyword retrieval and an answer quoted word for
word from the best-matching document, with no model call.

## One chat request

```mermaid
flowchart TD
    UI["frontend/src/App.tsx<br/>question + enabled source toggles"] -->|"POST /api/chat"| API["backend/main.py<br/>wraps agent.run() as an SSE stream"]
    API --> PLAN["agent.py _plan()<br/>Cohere tool selection, or keyword cues without a key"]
    PLAN --> SCOPE["agent.py run()<br/>plan filtered to the allowed connectors"]
    SCOPE --> RET["rag.py retrieve(), once per connector<br/>nothing found: try the other allowed ones<br/>live: embed, cosine top 8, rerank top 4<br/>mock: keyword overlap, zero-score docs dropped"]
    RET --> DOCS[("connectors.py<br/>9 in-memory sample docs")]
    RET --> GROUND["agent.py _ground_stream()<br/>live: Cohere chat with documents, tokens then citations<br/>mock: quotes the best document sentence by sentence"]
    GROUND --> ACT["agent.py _maybe_action()<br/>proposal only, when the question has an action cue"]
    ACT -->|"typed SSE events, sent as each step runs:<br/>status, plan, tool_call, tool_result, answer_start,<br/>token, citations, action_proposal, error, done"| READ["frontend/src/sse.ts readEvents()<br/>hand-written SSE reader over fetch"]
    READ --> SPANS["frontend/src/citations.ts cleanSpans()<br/>clamp, snap to word edges, drop overlaps"]
    SPANS --> UI
    UI -.->|"POST /api/action"| DECIDE["main.py action()<br/>allow or deny; mock executor"]
    UI -.->|"POST /api/feedback"| LOG[("feedback.jsonl<br/>per-segment ratings<br/>/tmp on Vercel")]
```

On Vercel, `vercel.json` builds `frontend/` as static files and rewrites `/api/*` to
`api/index.py`, which imports the same FastAPI app, so the browser calls the API on its
own origin.

## The files that matter

- `backend/agent.py` owns the run: plan, scope filter, one retrieval call per connector,
  the cited answer (live and mock), the action proposal, and the token and cost estimate.
  It yields plain dict events.
- `backend/rag.py` owns retrieval: Cohere embed, cosine similarity, rerank when a key is
  set; keyword overlap scoring when it is not. Corpus embeddings are cached in a local
  JSON file.
- `backend/main.py` owns the HTTP surface: `/api/health`, `/api/connectors`, `/api/chat`
  (SSE), `/api/action`, `/api/feedback`.
- `backend/connectors.py` owns the data: three connectors holding 9 hard-coded sample
  documents.
- `frontend/src/api.ts` owns the wire: the chat request and the three JSON calls;
  `frontend/src/sse.ts` reads the event stream.
- `frontend/src/citations.ts` owns span cleaning before citations are rendered;
  `frontend/src/App.tsx` owns everything on screen (chat, trace, sources, action card,
  feedback panel).

## Design decisions and what each one cost

- **Mock mode is a first-class path, not a stub.** Without `COHERE_API_KEY` the whole
  pipeline still runs, so the demo and CI need no secret. Cost: the public demo shows
  keyword matching and verbatim quotes, not model output, and the live path is tested only
  against a faked Cohere transport.
- **SSE over a POST, parsed by hand.** `EventSource` cannot send a POST body, so
  `readEvents` reads `fetch`'s `ReadableStream` and splits frames itself. Cost: no automatic
  reconnect and no resume; a dropped connection ends the answer, which is then marked as incomplete.
- **Scope is applied before retrieval.** The connector toggles filter the plan before any
  document is fetched, and an empty or unknown scope retrieves nothing. Cost: this is a
  filter on a client-supplied list, not access control. There are no users or permissions
  on the server.
- **One search per source, joined without a final ranking.** Each planned connector is
  searched with the user's question as typed, and the results are concatenated in plan
  order. Cost: there is no ranking across sources, and in live mode the narrower search
  query the model writes for each tool call is ignored.
- **Citation offsets are treated as untrusted.** Spans are clamped, widened to whole words
  and de-overlapped on the client. Cost: a widened span can highlight slightly more than
  the model cited, and an overlapping citation is dropped instead of merged.
- **Actions are proposed, never executed by the agent.** The proposal is triggered by cue
  words in the question and the "allow" branch is a mock that returns a message. Cost: the
  server keeps no record of what was proposed, so `/api/action` does not check the action
  id against a real proposal.
- **Only React and React DOM at runtime.** The SSE reader, citation renderer and
  mini-markdown are written in the repo. Cost: they cover only what this UI needs and have
  to be maintained here.
- **Feedback is an append-only JSONL file.** One record per submission, with a rating per
  plan step, tool call, answer sentence or source. Cost: on Vercel the file is in `/tmp`
  and is lost with the instance (the API reports `durable: false`), and nothing reads the
  file back.

## Not built, not measured

- No authentication, users, rate limiting or per-user permissions. Request sizes are capped.
- No real connectors and no document ingestion: the corpus is 9 documents in a Python file.
- Live retrieval is not selective at this size. No source holds more than 4 documents and
  the reranker keeps 4, so it orders a source's documents but never drops one, and there is
  no relevance threshold. Only mock mode returns nothing when nothing matches.
- No conversation memory: `/api/chat` receives one message and no history.
- No real action executor; nothing is sent anywhere.
- Feedback is collected but never used for training or evaluation.
- Token counts and cost are estimates (characters divided by 4, at hard-coded list rates),
  not usage reported by the API.
- Answer quality, retrieval quality and citation accuracy on the live Cohere path are not
  measured; there is no evaluation set. Tests cover the mock path, a faked live path and
  the span cleaner and the SSE reader; the React UI has no automated tests.
- Latency is shown per run in the UI from client timers; there is no recorded benchmark
  and no load test.
