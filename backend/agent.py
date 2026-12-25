"""The agent: plan which connectors to consult → retrieve (tool calls) → ground the
answer in the retrieved docs with citations. Streams typed events so the UI can show
the agent 'thinking' transparently. Works with real Cohere or in mock mode."""
import re
from collections.abc import Iterator

import config
from connectors import CONNECTORS, Doc
from rag import keyword_score, retrieve

# Tool surface the agent can use — one retrieval tool per connector.
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": f"search_{key}",
            "description": f"Search the {meta['label']} for information relevant to the user's question.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "A focused search query."}},
                "required": ["query"],
            },
        },
    }
    for key, meta in CONNECTORS.items()
]
_CONNECTOR_BY_TOOL = {f"search_{k}": k for k in CONNECTORS}


def _heuristic_plan(query: str) -> list[str]:
    q = query.lower()
    hits = []
    cues = {
        "wiki": ["policy", "onboard", "deploy", "release", "security", "vacation", "pto", "leave", "library", "bundle"],
        "tickets": ["bug", "ticket", "issue", "error", "stall", "citation", "permission", "broke", "fix", "regression"],
        "calendar": ["meeting", "standup", "review", "schedule", "calendar", "when", "event", "offsite"],
    }
    for c, words in cues.items():
        if any(w in q for w in words):
            hits.append(c)
    return hits or ["wiki", "tickets", "calendar"]


def _plan(query: str) -> list[str]:
    """Decide which connectors to consult. Uses Cohere tool-selection when a key is
    present; falls back to a keyword heuristic so the agent always has a plan."""
    if not config.HAS_KEY:
        return _heuristic_plan(query)
    try:
        from cohere_client import get_client
        co = get_client()
        res = co.chat(
            model=config.CHAT_MODEL,
            messages=[{"role": "user", "content": query}],
            tools=TOOLS,
        )
        calls = getattr(res.message, "tool_calls", None) or []
        chosen = []
        for c in calls:
            name = c.function.name
            if name in _CONNECTOR_BY_TOOL and _CONNECTOR_BY_TOOL[name] not in chosen:
                chosen.append(_CONNECTOR_BY_TOOL[name])
        return chosen or _heuristic_plan(query)
    except Exception:
        return _heuristic_plan(query)


def _doc_id(source) -> str | None:
    """Document id behind a Cohere v2 citation source (`source.document` is a dict)."""
    document = getattr(source, "document", None) or {}
    return document.get("id") or getattr(source, "id", None)


def _mock_answer(query: str, docs: list[Doc]) -> tuple[str, list[dict]]:
    """Without a model: quote the best-matching document, one citation per quoted sentence."""
    lead = max(docs, key=lambda d: keyword_score(query, d["title"] + " " + d["text"]))
    answer = f"From **{lead['title']}**:"
    citations = []
    for sentence in re.split(r"(?<=[.!?])\s+", lead["text"]):
        start = len(answer) + 1
        answer += f" {sentence}"
        citations.append({"start": start, "end": len(answer), "text": sentence, "doc_ids": [lead["id"]]})
    related = [f"**{d['title']}**" for d in docs if d is not lead][:2]
    if related:
        answer += f" Also retrieved: {', '.join(related)}."
    return answer, citations


def _ground_stream(query: str, docs: list[Doc]) -> Iterator[dict]:
    """Generate the final answer grounded in `docs`, streaming tokens then citations."""
    if not docs:
        yield {"type": "token", "text": "I couldn't find anything about that in the connected sources."}
        return

    if not config.HAS_KEY:
        answer, cited = _mock_answer(query, docs)
        for word in answer.split(" "):
            yield {"type": "token", "text": word + " "}
        yield {"type": "citations", "items": cited}
        return

    from cohere_client import get_client
    co = get_client()
    documents = [{"id": d["id"], "data": {"title": d["title"], "text": d["text"]}} for d in docs]
    full = []
    citations = []
    try:
        stream = co.chat_stream(
            model=config.CHAT_MODEL,
            messages=[{
                "role": "user",
                "content": (f"{query}\n\nAnswer concisely using ONLY the connected sources. "
                            f"Cite the sources you use."),
            }],
            documents=documents,
        )
        for event in stream:
            etype = getattr(event, "type", "")
            if etype == "content-delta":
                text = event.delta.message.content.text
                full.append(text)
                yield {"type": "token", "text": text}
            elif etype in ("citation-start", "citation"):
                cit = event.delta.message.citations
                start, end = getattr(cit, "start", 0), getattr(cit, "end", 0)
                sources = getattr(cit, "sources", []) or []
                doc_ids = [d for d in (_doc_id(s) for s in sources) if d]
                citations.append({"start": start, "end": end,
                                  "text": getattr(cit, "text", ""), "doc_ids": doc_ids})
    except Exception as e:
        if full:
            # Part of the answer is already on screen. Re-asking would append a second
            # answer after it and leave citation offsets pointing at the wrong text,
            # so stop here and keep the citations that belong to what was streamed.
            yield {"type": "token", "text": "\n\n(stream interrupted before the answer finished)"}
            if citations:
                yield {"type": "citations", "items": citations}
            return
        # Nothing streamed yet: fall back to a non-streaming grounded call
        citations = []
        try:
            res = co.chat(
                model=config.CHAT_MODEL,
                messages=[{"role": "user", "content": f"{query}\n\nAnswer using ONLY the connected sources and cite them."}],
                documents=documents,
            )
            text = res.message.content[0].text if res.message.content else ""
            for word in text.split(" "):
                yield {"type": "token", "text": word + " "}
            for cit in (getattr(res.message, "citations", None) or []):
                doc_ids = [_doc_id(s) for s in (getattr(cit, "sources", []) or [])]
                citations.append({"start": getattr(cit, "start", 0), "end": getattr(cit, "end", 0),
                                  "text": getattr(cit, "text", ""), "doc_ids": [d for d in doc_ids if d]})
        except Exception:
            yield {"type": "token", "text": f"(model error: {e})"}
            return

    if citations:
        yield {"type": "citations", "items": citations}


ACTION_CUES = ("draft", "email", "compose", "write to", "send", "schedule", "book")
# Whole words only: "handbook" and "scheduled" are not requests to act.
_ACTION_RE = re.compile(r"\b(?:" + "|".join(re.escape(c) for c in ACTION_CUES) + r")\b")


def _maybe_action(query: str, docs: list[Doc]) -> dict | None:
    """Propose a side-effecting action when the query asks for one. The agent never
    executes it — it emits a proposal and the human allows or denies it (the same
    human-in-the-loop approval pattern North's Agent Studio uses)."""
    if not _ACTION_RE.search(query.lower()):
        return None
    lead = docs[0] if docs else None
    context = f"Grounded on: {lead['title']}.\n" if lead else ""
    return {
        "id": "act-draft-email",
        "kind": "draft_email",
        "title": "Draft an email",
        "summary": "The agent wants to create an email draft from this answer. Nothing is sent without your approval.",
        "detail": (f"To: hr@beacon.example\n"
                   f"Subject: {query.strip().rstrip('?')[:64]}\n\n"
                   f"Hi team,\n\n{context}"
                   f"Following up on the above — could you confirm the details for my records?\n\n"
                   f"Thanks!"),
    }


def run(query: str, allowed: list[str] | None = None) -> Iterator[dict]:
    """Full agent run as a stream of typed events.

    `allowed` scopes the agent to a subset of connectors (the user's toggle state in
    the UI). The plan is filtered to that set — mirroring TIC-5110's requirement that
    unauthorized sources are excluded BEFORE retrieval, never after."""
    yield {"type": "status", "text": "Planning which sources to consult…"}
    # None = no restriction; an empty or unknown scope means no sources
    scope = list(CONNECTORS) if allowed is None else [c for c in dict.fromkeys(allowed) if c in CONNECTORS]
    connectors = [c for c in _plan(query) if c in scope] or scope
    yield {"type": "plan", "connectors": connectors,
           "labels": [CONNECTORS[c]["label"] for c in connectors]}

    seen: dict[str, Doc] = {}
    # The plan is a guess ("when" suggests the calendar). If it finds nothing, search the
    # other allowed sources before telling the user that nothing covers the question.
    for batch in (connectors, [c for c in scope if c not in connectors]):
        if seen:
            break
        for c in batch:
            yield {"type": "tool_call", "name": f"search_{c}", "connector": c,
                   "label": CONNECTORS[c]["label"], "query": query}
            docs = retrieve(query, connector=c)
            yield {"type": "tool_result", "connector": c, "count": len(docs),
                   "docs": [{"id": d["id"], "title": d["title"], "url": d["url"], "connector": d["connector"]} for d in docs]}
            for d in docs:
                seen[d["id"]] = d

    ranked = list(seen.values())
    yield {"type": "answer_start", "sources": [
        {"id": d["id"], "title": d["title"], "url": d["url"], "connector": d["connector"], "text": d["text"]}
        for d in ranked]}

    out_chars = 0
    for ev in _ground_stream(query, ranked):
        if ev["type"] == "token":
            out_chars += len(ev["text"])
        yield ev

    action = _maybe_action(query, ranked)
    if action:
        yield {"type": "action_proposal", "action": action}

    # Token/cost estimate (~4 chars/token; Command A list rates $2.50/$10.00 per 1M).
    # Surfacing spend per run matters in agentic UIs: on self-hosted GPUs every
    # wasted token is felt as latency, and on metered APIs as cost.
    in_tokens = max(1, (len(query) + sum(len(d["text"]) for d in ranked)) // 4)
    out_tokens = max(1, out_chars // 4)
    yield {"type": "done", "usage": {
        "input_tokens": in_tokens,
        "output_tokens": out_tokens,
        "est_cost_usd": round(in_tokens * 2.50 / 1e6 + out_tokens * 10.00 / 1e6, 6),
    }}
