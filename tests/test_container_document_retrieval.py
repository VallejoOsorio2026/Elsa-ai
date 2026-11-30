"""Arranque de la recuperación documental en el contenedor (A05.1), sin PostgreSQL real.

Fija tres garantías: el canal semántico está apagado por defecto, BGE-M3 no se carga si la RAM
no llega al umbral (y nunca dentro de una petición), y un almacén caído no impide arrancar.
"""

import pytest

from elsa import container as container_module
from elsa.config import PermissionsBackend, Settings
from elsa.container import Container
from elsa.services.hybrid_retrieval import HybridRetrievalService
from tests.conftest import make_test_settings

pytestmark = pytest.mark.anyio


class DummyLexical:
    async def close(self) -> None:
        return None


def postgres_settings() -> Settings:
    settings = make_test_settings()
    settings.permissions_backend = PermissionsBackend.POSTGRES
    return settings


async def test_semantic_is_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    async def connect(dsn: str, *, min_size: int = 1, max_size: int = 10) -> DummyLexical:
        return DummyLexical()

    monkeypatch.setattr(container_module.PostgresLexicalSearch, "connect", connect)
    c = Container(postgres_settings())
    await c._start_document_retrieval("postgresql://unused")
    assert isinstance(c.document_retrieval, HybridRetrievalService)
    assert c.semantic_status == "disabled"
    assert c.document_retrieval._embeddings is None and c.document_retrieval._vectors is None


async def test_low_memory_keeps_bge_m3_unloaded(monkeypatch: pytest.MonkeyPatch) -> None:
    async def connect(dsn: str, *, min_size: int = 1, max_size: int = 10) -> DummyLexical:
        return DummyLexical()

    loaded: list[str] = []
    monkeypatch.setattr(container_module.PostgresLexicalSearch, "connect", connect)
    monkeypatch.setattr(container_module, "available_mb", lambda: 3000)
    monkeypatch.setattr(
        container_module.PostgresVectorStore, "connect", lambda *a, **k: loaded.append("vectors")
    )
    c = Container(postgres_settings())
    c.settings.assistant_semantic_enabled = True
    await c._start_document_retrieval("postgresql://unused")
    assert c.semantic_status == "unavailable"
    assert isinstance(c.document_retrieval, HybridRetrievalService)
    assert c.semantic_detail is not None and c.semantic_detail.startswith("memory_low")
    assert loaded == [], "sin RAM suficiente no se toca ni el almacén vectorial"
    assert c.document_retrieval is not None and c.document_retrieval._embeddings is None


async def test_unknown_memory_is_treated_as_not_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    async def connect(dsn: str, *, min_size: int = 1, max_size: int = 10) -> DummyLexical:
        return DummyLexical()

    monkeypatch.setattr(container_module.PostgresLexicalSearch, "connect", connect)
    monkeypatch.setattr(container_module, "available_mb", lambda: None)
    c = Container(postgres_settings())
    c.settings.assistant_semantic_enabled = True
    await c._start_document_retrieval("postgresql://unused")
    assert c.semantic_status == "unavailable"


async def test_a_down_store_does_not_prevent_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    async def connect(dsn: str, *, min_size: int = 1, max_size: int = 10) -> DummyLexical:
        raise OSError("connection refused")

    monkeypatch.setattr(container_module.PostgresLexicalSearch, "connect", connect)
    c = Container(postgres_settings())
    await c._start_document_retrieval("postgresql://unused")
    assert c.document_retrieval is None
