"""知识库切块/嵌入/检索与 demo 的边界分支。"""

from types import SimpleNamespace

import pytest

from facta.knowledge.knowledge_base import (
    EMBED_PROVIDERS,
    BagOfWordsEmbedder,
    KnowledgeBase,
    OpenAICompatibleEmbedder,
    build_vocab,
    chunk_text,
    configured_embed_provider,
    get_embedder,
    text_to_vector,
    tokenize,
)
from facta.knowledge.vector_store import InMemoryVectorStore, SearchHit


def test_tokenize_chunk_and_vector_helpers():
    assert tokenize("Hello 世界 42") == ["hello", "世", "界", "42"]
    assert chunk_text("abcdefghi", size=4, overlap=1) == ["abcd", "defg", "ghi"]
    assert chunk_text("   ", size=4, overlap=1) == []
    with pytest.raises(ValueError, match="overlap"):
        chunk_text("abc", size=2, overlap=2)
    vocab = build_vocab(["a b", "b c"])
    assert vocab == ["a", "b", "c"]
    assert text_to_vector("a b b", vocab) == [1.0, 2.0, 0.0]


def test_get_embedder_and_provider(monkeypatch):
    assert isinstance(get_embedder("bow"), BagOfWordsEmbedder)
    with pytest.raises(ValueError, match="未知的向量化方式"):
        get_embedder("nope")

    monkeypatch.delenv("FACTA_EMBED_PROVIDER", raising=False)
    assert configured_embed_provider() == "siliconflow"
    monkeypatch.setenv("FACTA_EMBED_PROVIDER", "openai")
    assert configured_embed_provider() == "openai"


def test_openai_embedder_requires_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        OpenAICompatibleEmbedder("OPENAI", "url", "model", 0.5)


class _FakeEmbeddings:
    def __init__(self, usage):
        self.usage = usage

    def create(self, model, input):
        return SimpleNamespace(
            data=[SimpleNamespace(embedding=[0.5]) for _ in input],
            usage=self.usage,
        )


class _FakeLedger:
    def __init__(self):
        self.calls = []

    def record_embed(self, tokens, cost):
        self.calls.append((tokens, cost))


def test_openai_embedder_records_usage(monkeypatch):
    import openai

    ledger = _FakeLedger()
    monkeypatch.setenv("OPENAI_API_KEY", "k")

    monkeypatch.setattr(openai, "OpenAI", lambda **kw: SimpleNamespace(
        embeddings=_FakeEmbeddings(SimpleNamespace(prompt_tokens=5))
    ))
    embedder = OpenAICompatibleEmbedder("OPENAI", "url", "model", 0.5, price=2.0, ledger=ledger)
    assert embedder.embed([]) == []
    assert embedder.embed(["a", "b"]) == [[0.5], [0.5]]
    assert ledger.calls == [(5, 5 / 1e6 * 2.0)]

    monkeypatch.setattr(openai, "OpenAI", lambda **kw: SimpleNamespace(
        embeddings=_FakeEmbeddings(None)
    ))
    fallback = OpenAICompatibleEmbedder("OPENAI", "url", "model", 0.5, price=2.0, ledger=ledger)
    fallback.embed(["a", "b", "c"])
    assert ledger.calls[-1][0] == 3


def test_knowledge_base_search_filters_and_blank():
    embedder = BagOfWordsEmbedder()
    embedder.fit(["alpha beta"])
    store = InMemoryVectorStore()
    store.upsert(["1"], ["alpha beta"], embedder.embed(["alpha beta"]), [{"source": "n.md"}])
    kb = KnowledgeBase(embedder, store)

    hits = kb.search("alpha")
    assert hits and hits[0].source == "n.md"
    assert kb.search("   ") == []
    assert kb.search("alpha", min_score=1.01) == []


def test_demo_prints_hits(monkeypatch, capsys):
    import facta.knowledge.knowledge_base as kbmod
    import facta.knowledge.sync as syncmod
    from facta import paths

    monkeypatch.setattr(syncmod, "sync_notes", lambda kb, notes: SimpleNamespace(
        added=1, removed=2, unchanged=3
    ))
    monkeypatch.setattr(paths, "NOTES_DIR", "unused")
    monkeypatch.setattr(
        kbmod.KnowledgeBase, "search",
        lambda self, query, top_k=3: [SearchHit("片段", 0.9, {"source": "n.md"})],
    )
    kbmod.demo()
    out = capsys.readouterr().out
    assert "新增 1 / 删除 2 / 不变 3" in out
    assert "n.md" in out and "0.900" in out
    assert "增强 prompt" in out


def test_embed_provider_table_covers_known_names():
    assert "openai" in EMBED_PROVIDERS
    assert EMBED_PROVIDERS["siliconflow"]["prefix"] == "SILICONFLOW"
