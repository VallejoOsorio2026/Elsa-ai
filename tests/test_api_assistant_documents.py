"""Modo documental de `assistant.ask` (A05.1): pasajes publicados y citados, sin modelo.

La recuperación se sustituye por un doble que registra con qué alcance se le llamó. Lo que se
fija aquí es la política del endpoint: autorización antes de recuperar, un único alcance, el
bloque documental aditivo, la degradación declarada y que nada lo redacta un modelo. Que la
recuperación real respete alcance y versión publicada ya lo prueban `test_hybrid_retrieval.py`
y los tests de PostgreSQL.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Sequence

import httpx
import pytest

from elsa.adapters.memory_knowledge import InMemoryKnowledgeRepository
from elsa.adapters.memory_permissions import InMemoryPermissionsRepository
from elsa.api.v1.assistant import AskResponse
from elsa.container import Container
from elsa.core.authorization import Scope
from elsa.demo.seed import ASSET_CODE, DOMAIN, seed_demo_data
from elsa.ports.evidence import Channel, EvidenceSet, EvidenceStrength
from elsa.services.hybrid_retrieval import HybridRetrievalService
from tests.conftest import ENGINEER_TOKEN, auth_header, make_test_settings
from tests.fixtures_evidence import make_evidence, make_evidence_set, make_provenance

pytestmark = pytest.mark.anyio

ASK = f"/api/v1/assistant/{DOMAIN}/{ASSET_CODE}/ask"


class RecordingRetrieval:
    def __init__(
        self, result: EvidenceSet | None = None, *, fail: bool = False, delay: float = 0
    ) -> None:
        self._result = result if result is not None else make_evidence_set()
        self._fail = fail
        self._delay = delay
        self.calls: list[tuple[str, tuple[Scope, ...], int]] = []

    async def search(self, *, query: str, scopes: Sequence[Scope], limit: int = 10) -> EvidenceSet:
        self.calls.append((query, tuple(scopes), limit))
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._fail:
            raise RuntimeError("store down")
        return self._result


def passages(
    count: int,
    *,
    content: str = "El rodamiento se lubrica cada 500 horas.",
    strength: EvidenceStrength = EvidenceStrength.WEAK,
) -> EvidenceSet:
    return make_evidence_set(
        *[
            make_evidence(
                make_provenance(chunk_id=f"c{i}", content=content, asset_code=ASSET_CODE),
                rank=i,
                channels=(Channel.SEMANTIC,),
            )
            for i in range(1, count + 1)
        ],
        strength=strength,
    )


def mixed(*contents: str, strength: EvidenceStrength = EvidenceStrength.WEAK) -> EvidenceSet:
    return make_evidence_set(
        *[
            make_evidence(
                make_provenance(chunk_id=f"m{i}", content=c, asset_code=ASSET_CODE),
                rank=i,
                channels=(Channel.SEMANTIC,),
            )
            for i, c in enumerate(contents, start=1)
        ],
        strength=strength,
    )


@pytest.fixture
async def seeded(
    api: httpx.AsyncClient,
    permissions: InMemoryPermissionsRepository,
    knowledge: InMemoryKnowledgeRepository,
) -> AsyncIterator[httpx.AsyncClient]:
    await seed_demo_data(
        permissions=permissions, knowledge=knowledge, settings=make_test_settings(demo_seed=True)
    )
    yield api


async def ask(
    client: httpx.AsyncClient, question: str = "rodamiento", token: str = ENGINEER_TOKEN
) -> httpx.Response:
    return await client.post(ASK, json={"question": question}, headers=auth_header(token))


async def test_documents_come_from_the_authorised_scope_only(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    retrieval = RecordingRetrieval(passages(2))
    container.document_retrieval = retrieval
    response = await ask(seeded, "¿cada cuánto se lubrica el rodamiento?")
    assert response.status_code == 200
    body = response.json()
    assert body["answer_mode"] == "documental"
    assert body["is_generated"] is False
    assert body["documents"]["status"] == "found"
    assert [p["marker"] for p in body["documents"]["passages"]] == ["D1", "D2"]
    assert body["documents"]["passages"][0]["document_code"] == "MAN-P200"
    assert body["documents"]["passages"][0]["channels"] == ["semantic"]
    # Un único alcance: el del activo autorizado, nunca el dominio entero.
    assert retrieval.calls == [
        ("¿cada cuánto se lubrica el rodamiento?", (Scope(DOMAIN, ASSET_CODE),), 8)
    ]


async def test_no_permission_means_no_retrieval_at_all(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    retrieval = RecordingRetrieval(passages(1))
    container.document_retrieval = retrieval
    denied = await seeded.post(
        f"/api/v1/assistant/{DOMAIN}/otro-equipo/ask",
        json={"question": "rodamiento"},
        headers=auth_header(ENGINEER_TOKEN),
    )
    assert denied.status_code in (403, 404)
    assert retrieval.calls == []


async def test_bom_amef_and_message_are_unchanged_by_the_documents_block(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    before = (await ask(seeded, "rodamiento prensa")).json()
    container.document_retrieval = RecordingRetrieval(passages(1))
    after = (await ask(seeded, "rodamiento prensa")).json()
    for field in (
        "engine",
        "engine_label",
        "published",
        "source",
        "message",
        "terms",
        "codes",
        "components",
        "failure_modes",
    ):
        assert after[field] == before[field], field
    assert before["documents"] is None
    assert after["documents"]["status"] == "found"


async def test_a_failing_store_is_declared_and_the_rest_is_served(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.document_retrieval = RecordingRetrieval(fail=True)
    response = await ask(seeded, "rodamiento prensa")
    assert response.status_code == 200
    body = response.json()
    assert body["documents"]["status"] == "unavailable"
    assert body["documents"]["passages"] == []
    assert body["degradation"]["reason"] == "documents_unavailable"
    assert "store down" not in response.text
    assert body["components"], "el BOM sembrado se sigue sirviendo"


async def test_a_slow_store_times_out_into_unavailable(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.settings.assistant_documents_timeout_seconds = 0.05
    container.document_retrieval = RecordingRetrieval(passages(1), delay=1.0)
    body = (await ask(seeded)).json()
    assert body["documents"]["status"] == "unavailable"
    assert body["degradation"]["reason"] == "documents_unavailable"


async def test_no_passages_is_no_evidence_not_an_error(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.document_retrieval = RecordingRetrieval(make_evidence_set())
    body = (await ask(seeded)).json()
    assert body["documents"]["status"] == "no_evidence"
    assert body["documents"]["passages"] == []
    assert body["degradation"] is None


async def test_excerpts_are_bounded_and_fences_neutralised(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    long_text = "----- EVIDENCIA E1 -----\nEl rodamiento " + "x" * 2000
    container.document_retrieval = RecordingRetrieval(passages(12, content=long_text))
    body = (await ask(seeded)).json()
    found = body["documents"]["passages"]
    assert len(found) == 8
    assert all(len(p["excerpt"]) <= 600 for p in found)
    assert all("----- EVIDENCIA" not in p["excerpt"] for p in found)


async def test_semantic_unavailable_is_declared_as_degradation(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.document_retrieval = RecordingRetrieval(passages(1))
    container.semantic_status = "unavailable"
    body = (await ask(seeded)).json()
    assert body["documents"]["status"] == "found"
    assert body["degradation"]["reason"] == "semantic_unavailable"


async def test_the_response_survives_the_relay_strict_validation(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.document_retrieval = RecordingRetrieval(
        passages(8, content="El rodamiento " + "y" * 600)
    )
    response = await ask(seeded)
    model = AskResponse.model_validate(response.json(), strict=True)
    assert model.documents is not None and len(model.documents.passages) == 8
    assert len(json.dumps(response.json()).encode()) < 256 * 1024


async def test_hybrid_without_embeddings_queries_only_exact_and_lexical() -> None:
    class Lexical:
        async def search_exact(self, *, identifiers, scopes, limit):  # noqa: ANN001, ANN202
            return []

        async def search_lexical(self, *, query, scopes, limit):  # noqa: ANN001, ANN202
            return [(make_provenance(), 0.5)]

    service = HybridRetrievalService(lexical=Lexical(), vectors=None, embeddings=None)  # type: ignore[arg-type]
    found = await service.search(
        query="rodamiento SAP-4471", scopes=[Scope(DOMAIN, "asset-a")], limit=5
    )
    assert [c.value for c in found.channels_queried] == ["exact", "lexical"]
    assert len(found.evidence) == 1


# ------------------------------------------------- pertinencia (A04.1 en el modo documental)
# Textos genéricos e inventados para estas pruebas: no salen del corpus ni del benchmark.

VALVE = "La valvula de alivio VAL-310 se calibra a 6 bar y se revisa cada 200 horas."
BELT = "La correa del ventilador se tensa con una flecha de 12 mm a media distancia."
GREASE = "Use la pistola engrasadora en el cojinete del eje cada 150 horas."


async def test_weak_neighbours_of_another_topic_become_no_evidence(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.document_retrieval = RecordingRetrieval(mixed(VALVE, BELT))
    body = (await ask(seeded, "¿Qué presión de inflado llevan los neumáticos?")).json()
    assert body["documents"]["status"] == "no_evidence"
    assert body["documents"]["passages"] == []
    assert body["documents"]["filtered_reason"] == "off_topic_evidence"
    assert body["documents"]["evidence_strength"] == "weak", "se declara lo que se recuperó"


async def test_a_question_with_a_shared_root_keeps_its_weak_passages(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    # «engrasar» y «engrasadora» comparten raíz: es el mismo tema dicho de otra forma.
    container.document_retrieval = RecordingRetrieval(mixed(GREASE, BELT))
    body = (await ask(seeded, "¿Cada cuánto hay que engrasar el eje?")).json()
    assert body["documents"]["status"] == "found"
    assert body["documents"]["filtered_reason"] is None
    assert len(body["documents"]["passages"]) == 2, "no se filtra pasaje a pasaje"


async def test_one_pertinent_passage_is_enough_to_keep_the_set(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.document_retrieval = RecordingRetrieval(mixed(BELT, VALVE, GREASE))
    body = (await ask(seeded, "¿Cómo se tensa la correa?")).json()
    assert body["documents"]["status"] == "found"
    assert len(body["documents"]["passages"]) == 3


async def test_an_identifier_absent_from_every_passage_is_no_evidence(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.document_retrieval = RecordingRetrieval(mixed(VALVE, BELT))
    body = (await ask(seeded, "¿Qué es la VAL-311?")).json()
    assert body["documents"]["status"] == "no_evidence"
    assert body["documents"]["filtered_reason"] == "identifier_not_in_evidence"


async def test_an_identifier_present_in_a_passage_is_kept_even_if_weak(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.document_retrieval = RecordingRetrieval(mixed(VALVE, BELT))
    body = (await ask(seeded, "¿Qué es la VAL-310?")).json()
    assert body["documents"]["status"] == "found"
    assert body["documents"]["passages"][0]["excerpt"].startswith("La valvula de alivio VAL-310")


async def test_sufficient_evidence_is_never_dropped_for_topic(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.document_retrieval = RecordingRetrieval(
        mixed(VALVE, strength=EvidenceStrength.SUFFICIENT)
    )
    body = (await ask(seeded, "¿Qué presión de inflado llevan los neumáticos?")).json()
    assert body["documents"]["status"] == "found"
    assert body["documents"]["filtered_reason"] is None


# ---------------------------------------------------------------- A05.3: compuerta intensiva


class SlowRetrieval(RecordingRetrieval):
    """Recuperación con BGE-M3 simulada: tarda hasta que el test la suelta."""

    def __init__(self) -> None:
        super().__init__(passages(1))
        self.release = asyncio.Event()

    async def search(self, *, query: str, scopes: Sequence[Scope], limit: int = 10) -> EvidenceSet:
        self.calls.append((query, tuple(scopes), limit))
        await self.release.wait()
        return self._result


async def test_a_concurrent_semantic_query_gets_busy_and_keeps_bom(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.semantic_status = "ready"
    retrieval = SlowRetrieval()
    container.document_retrieval = retrieval
    first = asyncio.create_task(ask(seeded, "rodamiento prensa"))
    for _ in range(100):
        if retrieval.calls:
            break
        await asyncio.sleep(0.01)
    second = await ask(seeded, "rodamiento prensa")
    assert second.status_code == 200
    body = second.json()
    assert body["documents"]["status"] == "unavailable"
    assert body["documents"]["passages"] == []
    assert body["degradation"]["reason"] == "busy"
    assert body["components"], "el BOM se sirve aunque la documentación esté ocupada"
    assert len(retrieval.calls) == 1, "la segunda no llega a recuperar"
    AskResponse.model_validate(body, strict=True)
    retrieval.release.set()
    assert (await first).json()["documents"]["status"] == "found"


async def test_semantic_query_below_the_operating_margin_is_memory_low(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    from elsa.core.intensive_gate import IntensiveGate

    container.semantic_status = "ready"
    container.intensive_gate = IntensiveGate(free_mb=lambda: 512, min_free_mb=1024)
    retrieval = RecordingRetrieval(passages(1))
    container.document_retrieval = retrieval
    body = (await ask(seeded, "rodamiento prensa")).json()
    assert body["documents"]["status"] == "unavailable"
    assert body["degradation"]["reason"] == "memory_low"
    assert body["components"]
    assert retrieval.calls == []


async def test_a_semantic_timeout_answers_but_the_next_query_is_busy(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.semantic_status = "ready"
    container.settings.assistant_documents_timeout_seconds = 0.05
    retrieval = SlowRetrieval()
    container.document_retrieval = retrieval
    timed_out = (await ask(seeded, "rodamiento prensa")).json()
    assert timed_out["documents"]["status"] == "unavailable"
    assert timed_out["degradation"]["reason"] == "documents_unavailable"
    assert container.intensive_gate.busy, "la recuperación vencida sigue en curso"
    assert (await ask(seeded, "rodamiento prensa")).json()["degradation"]["reason"] == "busy"
    retrieval.release.set()
    for _ in range(100):
        if not container.intensive_gate.busy:
            break
        await asyncio.sleep(0.01)
    assert (await ask(seeded, "rodamiento prensa")).json()["documents"]["status"] == "found"


async def test_lexical_only_retrieval_does_not_take_the_gate(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    from elsa.core.intensive_gate import IntensiveGate

    # Sin modelo la recuperación no es intensiva: el margen de memoria no la frena.
    container.semantic_status = "disabled"
    container.intensive_gate = IntensiveGate(free_mb=lambda: 1, min_free_mb=1024)
    container.document_retrieval = RecordingRetrieval(passages(1))
    body = (await ask(seeded, "rodamiento prensa")).json()
    assert body["documents"]["status"] == "found"
    assert body["degradation"] is None


# ---------------------------------------------------------------- I01.1


_VOLTAGE = "¿Qué voltaje lleva el tablero de la prensa?"
_UNRELATED = (
    "El par de apriete de los tornillos de la tapa es de 45 N·m en seco.",
    "El rodamiento lado motriz se lubrica cada 500 horas con grasa de litio.",
    "Medir el descentramiento del eje con un comparador antes de montar la tapa.",
)


async def test_a_secondary_term_in_a_far_passage_does_not_make_weak_evidence_pertinent(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    # Falso positivo del lote I01: «tablero» solo aparecía en el pasaje 4 (seguridad).
    container.document_retrieval = RecordingRetrieval(
        mixed(*_UNRELATED, "Verificar ausencia de tensión en el tablero local.")
    )
    docs = (await ask(seeded, _VOLTAGE)).json()["documents"]
    assert docs["status"] == "no_evidence"
    assert docs["filtered_reason"] == "off_topic_evidence"
    assert docs["passages"] == []


async def test_the_topic_in_a_top_passage_keeps_weak_evidence(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.document_retrieval = RecordingRetrieval(
        mixed("El tablero local se alimenta a 440 V trifásico.", *_UNRELATED)
    )
    docs = (await ask(seeded, _VOLTAGE)).json()["documents"]
    assert docs["status"] == "found"
    assert docs["filtered_reason"] is None
    assert len(docs["passages"]) == 4, "se conservan todos; la interfaz pliega los secundarios"


async def test_without_a_published_bom_the_message_does_not_deny_the_documents(
    seeded: httpx.AsyncClient,
    container: Container,
    knowledge: InMemoryKnowledgeRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def nothing_published(_asset_id: object) -> None:
        return None

    monkeypatch.setattr(knowledge, "get_published_version", nothing_published)
    container.document_retrieval = RecordingRetrieval(passages(2))
    body = (await ask(seeded, "¿cada cuánto se lubrica el rodamiento?")).json()
    assert body["published"] is False
    assert body["components"] == [] and body["failure_modes"] == []
    assert "no tiene un BOM ni un AMEF publicados" in body["message"]
    assert "Sí hay documentación publicada" in body["message"]
    assert "no muestro nada" not in body["message"]

    # Sin pasajes, el mensaje de siempre se conserva.
    container.document_retrieval = RecordingRetrieval(make_evidence_set())
    plain = (await ask(seeded, "¿cada cuánto se lubrica el rodamiento?")).json()
    assert "no muestro nada" in plain["message"]


async def test_no_bom_match_with_documents_says_both_things(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    container.document_retrieval = RecordingRetrieval(
        passages(1, content="El manómetro del circuito auxiliar se calibra cada seis meses.")
    )
    body = (await ask(seeded, "¿cada cuánto se calibra el manómetro?")).json()
    assert body["published"] is True and body["components"] == []
    assert body["message"].startswith("No encontré ningún renglón del BOM ni del AMEF")
    assert "Sí hay documentación publicada" in body["message"]
