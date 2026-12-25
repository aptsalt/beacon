"""Smoke tests: mock mode, and the live code path against a faked Cohere v2 transport."""
import json

import cohere
import cohere_client
import config
import httpx
import main
import pytest
import rag
from fastapi.testclient import TestClient

client = TestClient(main.app)


def events(response):
    return [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]


@pytest.fixture
def mock_mode(monkeypatch):
    monkeypatch.setattr(config, "HAS_KEY", False)


def test_health_reports_mock_mode(mock_mode):
    assert client.get("/api/health").json() == {"ok": True, "mode": "mock", "chat_model": None}


def test_chat_streams_cited_answer_within_scope(mock_mode):
    out = events(client.post("/api/chat", json={"message": "vacation policy", "connectors": ["wiki"]}))
    by_type = {e["type"]: e for e in out}
    assert by_type["plan"]["connectors"] == ["wiki"]
    assert {s["connector"] for s in by_type["answer_start"]["sources"]} == {"wiki"}
    assert by_type["citations"]["items"][0]["doc_ids"]
    assert out[-1]["type"] == "done"


@pytest.mark.parametrize("scope", [[], ["nope"]])
def test_empty_or_unknown_scope_retrieves_nothing(mock_mode, scope):
    out = events(client.post("/api/chat", json={"message": "vacation policy", "connectors": scope}))
    by_type = {e["type"]: e for e in out}
    assert by_type["plan"]["connectors"] == []
    assert not [e for e in out if e["type"] == "tool_call"]
    assert by_type["answer_start"]["sources"] == []
    assert "citations" not in by_type


SUGGESTIONS = {  # the four prompts on the home screen -> the document that answers them
    "How many vacation days do I get, and how does rollover work?": "wiki-pto",
    "A customer says citations point to the wrong sentence — is that a known issue?": "tic-4821",
    "Why can't we just use any open-source UI library here?": "wiki-onboard",
    "Draft an email to HR asking about my vacation rollover": "wiki-pto",
}


@pytest.mark.parametrize(("question", "doc_id"), SUGGESTIONS.items())
def test_mock_citations_are_verbatim_sentences_of_the_right_document(mock_mode, question, doc_id):
    out = events(client.post("/api/chat", json={"message": question}))
    answer = "".join(e["text"] for e in out if e["type"] == "token")
    source_text = {s["id"]: s["text"] for e in out if e["type"] == "answer_start" for s in e["sources"]}
    cited = next(e["items"] for e in out if e["type"] == "citations")
    assert cited
    for c in cited:
        span = answer[c["start"]:c["end"]]
        assert c["doc_ids"] == [doc_id]
        assert span == c["text"]
    assert " ".join(c["text"] for c in cited) == source_text[doc_id]  # nothing cut or reworded


def test_question_outside_the_sources_is_not_answered(mock_mode):
    out = events(client.post("/api/chat", json={"message": "What is the capital of France?"}))
    answer = "".join(e["text"] for e in out if e["type"] == "token")
    assert "couldn't find anything" in answer
    assert next(e for e in out if e["type"] == "answer_start")["sources"] == []
    assert not [e for e in out if e["type"] == "citations"]


def test_action_is_only_proposed_and_can_be_denied(mock_mode):
    out = events(client.post("/api/chat", json={"message": "Draft an email about vacation"}))
    action = next(e["action"] for e in out if e["type"] == "action_proposal")
    res = client.post("/api/action", json={"action_id": action["id"], "decision": "deny", "reason": "wrong team"})
    assert res.json()["status"] == "declined"
    assert "wrong team" in res.json()["result"]
    assert "not stored" in res.json()["result"]


def test_span_feedback_is_appended(monkeypatch, tmp_path):
    path = tmp_path / "feedback.jsonl"
    monkeypatch.setattr(main, "_FEEDBACK_PATH", str(path))
    monkeypatch.delenv("VERCEL", raising=False)
    item = {"segment_id": "ans-0", "segment_type": "answer_sentence", "text": "x", "rating": "good"}
    res = client.post("/api/feedback", json={"run_id": "r1", "query": "q", "items": [item]})
    assert res.json() == {"ok": True, "stored": 1, "durable": True}
    assert json.loads(path.read_text())["items"] == [item]

    monkeypatch.setenv("VERCEL", "1")
    res = client.post("/api/feedback", json={"run_id": "r2", "query": "q", "items": [item]})
    assert res.json()["durable"] is False


def fake_cohere(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    if request.url.path.endswith("/embed"):
        vectors = [[1.0, 0.0] for _ in body["texts"]]
        return httpx.Response(200, json={"id": "e", "embeddings": {"float": vectors}, "texts": body["texts"]})
    if request.url.path.endswith("/rerank"):
        return httpx.Response(200, json={"id": "r", "results": [{"index": 0, "relevance_score": 0.9}]})
    if not body.get("stream"):
        return httpx.Response(200, json={
            "id": "c", "finish_reason": "COMPLETE",
            "message": {"role": "assistant", "tool_calls": [
                {"id": "t", "type": "function", "function": {"name": "search_wiki", "arguments": "{}"}},
            ]},
        })
    doc_id = body["documents"][0]["id"]
    source = {"type": "document", "id": doc_id, "document": {"id": doc_id}}
    stream = [
        {"type": "content-delta", "index": 0, "delta": {"message": {"content": {"text": "Grounded answer."}}}},
        {"type": "citation-start", "index": 0, "delta": {"message": {"citations": {
            "start": 0, "end": 16, "text": "Grounded answer.", "sources": [source]}}}},
    ]
    sse = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in stream)
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=sse)


def test_live_path_links_citations_to_documents(monkeypatch, tmp_path):
    co = cohere.ClientV2(api_key="test", httpx_client=httpx.Client(transport=httpx.MockTransport(fake_cohere)))
    monkeypatch.setattr(config, "HAS_KEY", True)
    monkeypatch.setattr(cohere_client, "get_client", lambda: co)
    monkeypatch.setattr(rag, "get_client", lambda: co)
    monkeypatch.setattr(rag, "_CACHE_PATH", str(tmp_path / "cache.json"))
    rag._corpus_embeddings.cache_clear()

    out = events(client.post("/api/chat", json={"message": "vacation policy"}))
    rag._corpus_embeddings.cache_clear()

    by_type = {e["type"]: e for e in out}
    source_id = by_type["answer_start"]["sources"][0]["id"]
    assert by_type["plan"]["connectors"] == ["wiki"]
    assert by_type["citations"]["items"][0]["doc_ids"] == [source_id]
