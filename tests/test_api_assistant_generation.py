"""A05.2 mínimo (I01.3): redacción con modelo sobre la BOM publicada, verificada.

Sin modelos reales: un LLM con guion (``ScriptedLLMAdapter``) y la BOM sintética de la
demostración. Lo que se fija es la política: autorizar antes de recuperar, citar, no aceptar
códigos ni cantidades que no estén en lo citado, la compuerta y los plazos de A05.3, y marcar
como generada solo una redacción que de verdad hizo el modelo y superó la verificación.
"""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from elsa.adapters.memory_knowledge import InMemoryKnowledgeRepository
from elsa.adapters.memory_permissions import InMemoryPermissionsRepository
from elsa.adapters.scripted_llm import ScriptedLLMAdapter
from elsa.api.v1.assistant import AskResponse, unsupported_numbers
from elsa.config import LLMBackend, Settings
from elsa.container import Container
from elsa.core.authorization import Scope
from elsa.core.intensive_gate import IntensiveGate
from elsa.demo.seed import ASSET_CODE, DOMAIN, seed_demo_data
from elsa.ports.llm import LLMUnavailableError
from elsa.services.bom_evidence import BomEvidenceRetrieval
from tests.conftest import ENGINEER_TOKEN, auth_header, make_test_settings

pytestmark = pytest.mark.anyio

ASK = f"/api/v1/assistant/{DOMAIN}/{ASSET_CODE}/ask"
QUESTION = "¿Qué rodamiento hay en la sección de prensas?"
GOOD = (
    "El rodamiento registrado es «Rodamiento rodillo prensa inferior», código SAP SYN-100001, "
    "con 2 UN instaladas según la BOM [E1]."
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


def generative(settings: Settings, container: Container, llm: ScriptedLLMAdapter) -> None:
    settings.assistant_generative_enabled = True
    container.llm = llm


async def ask(client: httpx.AsyncClient, question: str = QUESTION) -> httpx.Response:
    return await client.post(ASK, json={"question": question}, headers=auth_header(ENGINEER_TOKEN))


# ---------------------------------------------------------------- evidencia de la BOM


async def test_bom_evidence_keeps_the_exact_code_quantity_and_provenance(
    seeded: httpx.AsyncClient, knowledge: InMemoryKnowledgeRepository
) -> None:
    asset = await knowledge.get_asset(ASSET_CODE)
    assert asset is not None
    retrieval = BomEvidenceRetrieval(knowledge, asset)
    found = await retrieval.search(query=QUESTION, scopes=[Scope(DOMAIN, ASSET_CODE)])

    assert len(found.evidence) >= 1
    first = found.evidence[0].provenance
    assert "Código SAP: SYN-100001" in first.chunk.content
    assert "Cantidad instalada según BOM: 2 UN" in first.chunk.content
    assert "Renglón de origen en la BOM: 2" in first.chunk.content
    assert first.document.code == f"BOM-{ASSET_CODE}" and first.version.state.value == "published"
    # Sin el alcance del activo no se recupera nada.
    assert (await retrieval.search(query=QUESTION, scopes=[Scope(DOMAIN, "otro")])).evidence == ()


def test_unsupported_numbers_ignores_markers_and_flags_invented_figures() -> None:
    cited = ["Código SAP: SYN-100001\nCantidad instalada según BOM: 2 UN"]
    assert unsupported_numbers("código SYN-100001, 2 UN [E1]", cited) == ()
    assert unsupported_numbers("código SYN-999999 [E1]", cited) == ("999999",)
    assert unsupported_numbers("hay 7 instalados [E1]", cited) == ("7",)


# ---------------------------------------------------------------- assistant.ask


async def test_a_verified_phi_answer_is_marked_generated_with_citations(
    seeded: httpx.AsyncClient, settings: Settings, container: Container
) -> None:
    llm = ScriptedLLMAdapter(GOOD)
    generative(settings, container, llm)
    response = await ask(seeded)

    assert response.status_code == 200
    body = response.json()
    assert body["is_generated"] is True
    assert body["answer_mode"] == "generativo_experimental"
    assert body["generation"]["text"].startswith("El rodamiento registrado")
    assert [c["marker"] for c in body["generation"]["citations"]] == ["E1"]
    assert body["components"], "el BOM determinista se conserva junto a la redacción"
    # El modelo recibió el renglón con su código y su cantidad instalada.
    assert "Código SAP: SYN-100001" in llm.last_prompt()
    AskResponse.model_validate(body, strict=True)


@pytest.mark.parametrize(
    "invented",
    [
        "El rodamiento tiene el código SAP SYN-999999 [E1].",  # código inventado
        "Hay 7 UN de «Rodamiento rodillo prensa inferior» instaladas [E1].",  # cantidad inventada
        "El rodamiento es SYN-100001 con 2 UN instaladas.",  # sin citas
    ],
)
async def test_an_invented_code_or_quantity_is_rejected_and_the_answer_stays_deterministic(
    seeded: httpx.AsyncClient, settings: Settings, container: Container, invented: str
) -> None:
    generative(settings, container, ScriptedLLMAdapter(invented))
    body = (await ask(seeded)).json()

    assert body["is_generated"] is False
    assert body["generation"] is None
    assert body["answer_mode"] == "documental"
    assert body["degradation"]["reason"] == "generation_rejected"
    assert body["components"]


async def test_no_permission_means_no_generation_at_all(
    seeded: httpx.AsyncClient, settings: Settings, container: Container
) -> None:
    llm = ScriptedLLMAdapter(GOOD)
    generative(settings, container, llm)
    denied = await seeded.post(
        f"/api/v1/assistant/{DOMAIN}/otro-equipo/ask",
        json={"question": QUESTION},
        headers=auth_header(ENGINEER_TOKEN),
    )
    assert denied.status_code in (403, 404)
    assert not llm.called


async def test_phi_unavailable_falls_back_to_the_deterministic_answer(
    seeded: httpx.AsyncClient, settings: Settings, container: Container
) -> None:
    generative(settings, container, ScriptedLLMAdapter(raises=LLMUnavailableError("down")))
    body = (await ask(seeded)).json()
    assert body["is_generated"] is False
    assert body["degradation"]["reason"] == "generation_unavailable"
    assert body["components"]


async def test_a_slow_phi_times_out_within_the_generation_deadline(
    seeded: httpx.AsyncClient, settings: Settings, container: Container
) -> None:
    generative(settings, container, ScriptedLLMAdapter(GOOD, delay_seconds=1.0))
    settings.assistant_generation_timeout_seconds = 0.05
    body = (await ask(seeded)).json()
    assert body["is_generated"] is False
    assert body["degradation"]["reason"] == "generation_unavailable"


async def test_a_busy_gate_rejects_the_generation_at_once(
    seeded: httpx.AsyncClient, settings: Settings, container: Container
) -> None:
    llm = ScriptedLLMAdapter(GOOD)
    generative(settings, container, llm)
    release = asyncio.Event()

    async def hold() -> None:
        await release.wait()

    holder = asyncio.create_task(container.intensive_gate.run("other", hold, timeout_seconds=5))
    await asyncio.sleep(0.01)
    try:
        body = (await ask(seeded)).json()
    finally:
        release.set()
        await holder
    assert body["is_generated"] is False
    assert body["degradation"]["reason"] == "busy"
    assert not llm.called


async def test_low_memory_skips_the_model(
    seeded: httpx.AsyncClient, settings: Settings, container: Container
) -> None:
    llm = ScriptedLLMAdapter(GOOD)
    generative(settings, container, llm)
    container.intensive_gate = IntensiveGate(free_mb=lambda: 100, min_free_mb=1024)
    body = (await ask(seeded)).json()
    assert body["degradation"]["reason"] == "memory_low"
    assert body["is_generated"] is False
    assert not llm.called


async def test_generation_is_off_by_default(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    llm = ScriptedLLMAdapter(GOOD)
    container.llm = llm
    body = (await ask(seeded)).json()
    assert body["is_generated"] is False and body["generation"] is None
    assert not llm.called


@pytest.mark.parametrize(
    "overrides",
    [
        {"assistant_generative_enabled": True},  # sin Phi configurado
        {
            "assistant_generative_enabled": True,
            "llm_backend": LLMBackend.LLAMA_CPP,
            "assistant_semantic_enabled": True,  # Phi y BGE-M3 a la vez
        },
    ],
)
def test_the_generative_mode_requires_phi_and_excludes_bge_m3(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        make_test_settings(**overrides)


# ---------------------------------------------------------------- I01.3-S01: plural y existencias


def test_literal_search_finds_the_singular_when_the_question_uses_the_plural() -> None:
    from elsa.core.retrieval import Candidate, parse_query, search

    rows = [Candidate(payload="a", text="rodamiento l polea", code=None)]
    assert [m.payload for m in search(parse_query("rodamientos de la polea"), rows)] == ["a"]
    # Solo amplía al singular: un término corto o sin «s» final no cambia.
    assert search(parse_query("rodamientoz"), rows) == ()


async def test_a_plural_question_reaches_the_model_over_the_bom(
    seeded: httpx.AsyncClient, settings: Settings, container: Container
) -> None:
    llm = ScriptedLLMAdapter(GOOD)
    generative(settings, container, llm)
    body = (await ask(seeded, "¿Qué rodamientos hay en la sección de prensas?")).json()
    assert body["is_generated"] is True
    assert "Código SAP: SYN-100001" in llm.last_prompt()


async def test_a_stock_question_with_an_exact_code_is_never_drafted_by_the_model(
    seeded: httpx.AsyncClient, settings: Settings, container: Container
) -> None:
    llm = ScriptedLLMAdapter("Hay 2 UN en existencia de SYN-100001 [E1].")
    generative(settings, container, llm)
    body = (await ask(seeded, "¿Tenemos existencias del rodamiento con código 1234567?")).json()
    assert body["availability"] is not None
    assert body["is_generated"] is False
    assert body["generation"] is None
    assert not llm.called
