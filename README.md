# Beacon — a grounded agentic workspace

A working miniature of a secure enterprise AI workspace (an homage to
[Cohere North](https://cohere.com/north)): an agent that plans, searches connected
workplace sources, answers **grounded in citations you can verify**, proposes
actions **you approve**, and collects **span-level feedback** structured for training and evaluation.

**Zero runtime UI/markdown/streaming libraries (the only runtime dependencies are
React and React DOM). About 74 KB of gzipped JavaScript, as reported by `vite build`.** Built for the
constraint that defines this product category: frontends that ship into
air-gapped, low-resource environments where you can't just `npm install` your way out.
(That constraint shapes the frontend. Live mode still calls Cohere's hosted API, and
the connected sources are in-memory sample data.)

**[Live demo](https://beacon-ten-sigma.vercel.app)** (runs in mock mode: keyword retrieval,
answers that quote the best-matching document word for word, no model call).

![An answer with every sentence cited, and the hovered citation highlighting its source](docs/img/answer.png)

## What it does

| Pillar | In Beacon |
|---|---|
| **Discover** | Plan → scoped tool calls → embed/rerank retrieval → grounded answer with inline citation spans. Hover a citation ⇄ its source highlights. |
| **Automate** | The agent *proposes* side-effecting actions (draft an email); a human allows or denies — with an optional reason (echoed back in the reply; not stored or fed to a model). |
| **Improve** | Every reply decomposes into ratable segments (plan / tool calls / answer sentences / sources). Each 👍👌👎 is appended as a run-scoped JSONL record (in the hosted demo this is temporary storage that is not kept; only a self-hosted run saves it). |

![Home screen with suggested questions and source toggles](docs/img/home.png)
![An email draft waiting for the user to allow or deny it](docs/img/action-approval.png)
![Rating separate parts of one answer](docs/img/span-feedback.png)

## Architecture

```
frontend/  React 19 + Vite   POST /api/chat, reads the SSE stream from scratch
    |
backend/   FastAPI           main.py    routes: health, connectors, chat, action, feedback
                             agent.py   plan -> scoped retrieval -> cited answer -> action proposal
                             rag.py     Cohere embed + cosine + rerank (keyword scoring without a key)
                             connectors.py  in-memory mock wiki, tickets and calendar
api/index.py                 Vercel entry point that serves the same FastAPI app
```

Two-minute tour, with design trade-offs and what is not built: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Run it (no API key needed)

Needs Python 3.12 and Node 22.18+ (CI uses Node 26).

```bash
# backend: mock mode works fully offline
cd backend
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --port 8000

# frontend, in a second terminal
cd frontend
npm ci && npm run dev   # http://localhost:5173
```

Copy `backend/.env.example` to `backend/.env` and add a Cohere key to switch from
mock to live Command + Embed + Rerank. The live path is tested in CI against a faked Cohere
transport, not against the real API.

## Checks

```bash
pip install -r backend/requirements-dev.txt
ruff check backend api
pytest backend/tests        # includes the live code path against a faked Cohere transport
cd frontend && npm ci && npm run lint && npm test && npm run build   # build also type-checks
```

## The engineering story

- **Citation spans are untrusted input.** Model offsets drift from rendered text
  (markdown stripped, bold rendered). The from-scratch renderer clamps every span,
  snaps to word boundaries, and drops overlaps — a citation must never slice a word
  ([`citations.ts`](frontend/src/citations.ts), [tests](frontend/tests/citations.test.ts)).
- **No match, no answer.** In mock mode a question that shares no content word with any source
  gets "I couldn't find anything about that", and every citation is a whole sentence copied from
  its source ([tests](backend/tests/test_api.py)). The match is by keyword only: one shared word
  ("year", "first") is enough to quote a document, so an off-topic question can still get one.
- **Tokens outpace paint.** Streamed tokens are batched with `requestAnimationFrame`
  — one React commit per frame, not per token.
- **Permission before retrieval.** Connector toggles filter the agent's plan
  *before* documents are fetched — excluded sources never enter the prompt, and an
  empty or unknown scope retrieves nothing.
- **Cost is part of the interface.** Every run renders its own latency trace and
  estimated token spend (about 4 characters per token at Command A list rates; in mock mode
  it is what the run would have cost).
- **Primitives built from scratch:** SSE reader over `fetch`, citation renderer,
  mini-markdown, all dependency-free — because in this product category, sometimes
  you can't use the popular library.

Deep dives: [How it was built](docs/how-it-was-built.md) ·
[62-second demo video](demo/beacon-demo.mp4) (recorded before the React 19.3 upgrade, so its
"65 KB" caption and answer wording are out of date; the bundle is now about 74 KB gzipped)
([the demo records itself](demo/record-demo.mjs) — a Playwright script drives the
live deployment with on-screen captions)

## Stack

FastAPI 0.168 + Cohere Python SDK 7 (`ClientV2`) · React 19.3 + TypeScript 6 + Vite 8 ·
SSE streaming of 10 typed event kinds · deployed as a single Vercel project.

---

*Deepak Singh Kandari — built as the portfolio centerpiece for Cohere's
Senior Full-Stack (Front-End Leaning), Agentic Platform role.*
