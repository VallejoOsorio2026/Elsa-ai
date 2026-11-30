"""Búsqueda de materiales por texto (ADR 0040): detector, adaptador HTTP y `assistant.ask`.

Todo con dobles deterministas y datos sintéticos (regla 12): la RPC 038 de Materiales no está
aplicada en ninguna base remota, y nada aquí lo simula fuera de las pruebas.
"""

import json
from decimal import Decimal
from typing import Any

import httpx
import pytest

from elsa.adapters.fake_material_search import FakeMaterialTextSearch
from elsa.adapters.supabase_materials import SupabaseMaterialsGateway
from elsa.api.v1.assistant import AskResponse
from elsa.container import Container
from elsa.core.capability_outcomes import CapabilityCallStatus
from elsa.core.material_search_request import SearchRequestKind, detect_material_search_request
from elsa.demo.seed import ASSET_CODE, DOMAIN, seed_demo_data
from elsa.ports.material_search import MaterialCandidate, MaterialSearchRequest
from elsa.ports.materials import DerivedValue, MaterialsContractViolationError
from tests.conftest import ENGINEER_TOKEN, auth_header, make_test_settings

pytestmark = pytest.mark.anyio

ASK = f"/api/v1/assistant/{DOMAIN}/{ASSET_CODE}/ask"

# ---------------------------------------------------------------- detector


@pytest.mark.parametrize(
    ("question", "query"),
    [
        ("Buscar material: rodamiento 6205 SKF", "rodamiento 6205 SKF"),
        ("  buscar materiales:   llave 1/2  ", "llave 1/2"),
        ("BUSCAR MATERIAL: tornillo M12x1.5", "tornillo M12x1.5"),
        ("Buscar material: 6205 SKF", "6205 SKF"),
        ("Buscar material: 20 mm tubo inoxidable", "20 mm tubo inoxidable"),
        ("Buscar material: 00010001", "00010001"),
    ],
)
def test_only_the_text_after_the_prefix_is_sent_and_numbers_are_kept(
    question: str, query: str
) -> None:
    detection = detect_material_search_request(question)
    assert detection.kind is SearchRequestKind.QUERY
    assert detection.query == query


@pytest.mark.parametrize(
    "question",
    [
        "rodamiento 6205 SKF",
        "¿hay stock del 10000001?",
        "necesito buscar material: rodamiento",  # el prefijo debe ir al inicio
        "Buscar material rodamiento",  # sin los dos puntos no es una solicitud explícita
    ],
)
def test_without_the_explicit_prefix_nothing_is_searched(question: str) -> None:
    assert detect_material_search_request(question).kind is SearchRequestKind.NOT_REQUESTED


@pytest.mark.parametrize(
    "question",
    [
        "Buscar material: cuatro rodamientos 6205 SKF",
        "Buscar material: 4 rodamientos 6205",
        "Buscar material: rodamiento 6205 2 unidades",
        "Buscar material: rodamiento 6205 x 3 uds",
        "Buscar material: rodamiento 6205 cantidad 4",
        "Buscar material: una válvula de bola 1/2",
    ],
)
def test_a_quantity_that_cannot_be_separated_asks_to_rephrase(question: str) -> None:
    detection = detect_material_search_request(question)
    assert detection.kind is SearchRequestKind.QUANTITY_NOT_SEPARABLE
    assert detection.query is None


@pytest.mark.parametrize(
    "question", ["Buscar material:", "Buscar material: a", "Buscar material: " + "x" * 121]
)
def test_the_contract_length_is_enforced_before_calling(question: str) -> None:
    assert detect_material_search_request(question).kind is SearchRequestKind.INVALID_LENGTH


# ---------------------------------------------------------------- adaptador HTTP

BASE = "https://materials.example.test/rest/v1/rpc"
TOKEN = "the-user-own-jwt"


def _op(name: str, rpc: str) -> dict[str, Any]:
    return {"name": name, "transport_binding": f"/rest/v1/rpc/{rpc}", "deprecated": False}


DESCRIPTOR_V1 = {
    "contract_version": "1",
    "operations": [
        _op("lookup_material_by_code", "elsa_v1_lookup_material_by_code"),
        _op("get_inventory_status", "elsa_v1_get_inventory_status"),
        _op("get_contract_descriptor", "elsa_v1_get_contract_descriptor"),
    ],
    "unsupported_fields": ["inventory.extracted_at"],
}
DESCRIPTOR_C03 = {
    **DESCRIPTOR_V1,
    "operations": [
        *DESCRIPTOR_V1["operations"],
        _op("search_materials_by_text", "elsa_v1_search_materials_by_text"),
    ],
}


def _candidate(rank: int, code: str) -> dict[str, Any]:
    return {
        "rank": rank,
        "code": code,
        "descripcion": "RODAMIENTO 6205 SKF (SINTETICO)",
        "unidad": "UN",
        "material_antiguo": None,
        "match_kind": "DESCRIPTION",
        "total_disponible": {"value": 6, "rule_reference": "RN-030", "rule_verifiable": False},
        "total_comprometido": {"value": 0, "rule_reference": "RN-030", "rule_verifiable": False},
        "dado_de_baja": {"value": False, "rule_reference": "RN-034", "rule_verifiable": False},
        "location_count": 2,
        "requires_confirmation": "lookup_material_by_code",
    }


def ok_body(query: str, candidates: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    rows = [_candidate(1, "00010001")] if candidates is None else candidates
    return {
        "contract_version": "1",
        "call_status": "OK",
        "inventory": {
            "version_number": 17,
            "loaded_at": "2026-01-01T00:10:00+00:00",
            "row_count": 4,
            "source_file_label": "sintetico.xlsx",
            "extracted_at": None,
        },
        "coverage": {"state": "UNKNOWN"},
        "search": {
            "query": query,
            "applied_limit": 5,
            "has_more": False,
            "confidence_level": 3,
            "identification": "NOT_AUTHORITATIVE",
            "absence": None
            if rows
            else {
                "reason": "NOT_RETURNED_BY_SOURCE",
                "authoritative": False,
                "basis": "No devolvio candidatos. No demuestra que el material no exista.",
            },
        },
        "candidates": rows,
    }


def gateway(
    descriptor: dict[str, Any], search: Any
) -> tuple[SupabaseMaterialsGateway, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("descriptor"):
            return httpx.Response(200, json=descriptor)
        return search(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return (
        SupabaseMaterialsGateway(
            rpc_base_url=BASE, api_key="sb_publishable", http_client=client, timeout_seconds=5
        ),
        seen,
    )


def search_request(query: str = "rodamiento 6205 SKF") -> MaterialSearchRequest:
    return MaterialSearchRequest(contract_version="1", query=query)


async def test_the_search_sends_only_the_contract_parameters_with_the_user_jwt() -> None:
    gw, seen = gateway(
        DESCRIPTOR_C03, lambda r: httpx.Response(200, json=ok_body("rodamiento 6205 SKF"))
    )
    result = await gw.for_token(TOKEN).search_materials_by_text(search_request())

    call = seen[-1]
    assert call.url == f"{BASE}/elsa_v1_search_materials_by_text"
    assert call.headers["Authorization"] == f"Bearer {TOKEN}"
    assert json.loads(call.content) == {
        "p_contract_version": "1",
        "p_query": "rodamiento 6205 SKF",
        "p_limit": 5,
    }
    assert result.call_status is CapabilityCallStatus.OK
    assert result.candidates[0].code == "00010001", "el código es una cadena: ceros intactos"
    assert result.candidates[0].total_disponible.value == Decimal("6")


async def test_without_the_operation_in_the_descriptor_the_search_is_unavailable() -> None:
    gw, seen = gateway(DESCRIPTOR_V1, lambda r: pytest.fail("the RPC must not be called"))
    bound = gw.for_token(TOKEN)
    result = await bound.search_materials_by_text(search_request())
    assert result.call_status is CapabilityCallStatus.UNAVAILABLE
    assert bound.last_failure == "operation_not_declared"
    assert len(seen) == 1


@pytest.mark.parametrize("status", [400, 404, 500])
async def test_a_technical_failure_is_unavailable_never_an_empty_list(status: int) -> None:
    gw, _ = gateway(DESCRIPTOR_C03, lambda r: httpx.Response(status, json={"code": "x"}))
    result = await gw.for_token(TOKEN).search_materials_by_text(search_request())
    assert result.call_status is CapabilityCallStatus.UNAVAILABLE
    assert result.candidates == ()


async def test_rejected_and_empty_answers_are_kept_distinct() -> None:
    rejected: dict[str, Any] = {
        "contract_version": "1",
        "call_status": "REJECTED",
        "inventory": None,
        "coverage": None,
        "search": None,
        "candidates": [],
    }
    gw, _ = gateway(DESCRIPTOR_C03, lambda r: httpx.Response(200, json=rejected))
    assert (await gw.for_token(TOKEN).search_materials_by_text(search_request())).call_status is (
        CapabilityCallStatus.REJECTED
    )

    gw, _ = gateway(DESCRIPTOR_C03, lambda r: httpx.Response(200, json=ok_body("zzz", [])))
    empty = await gw.for_token(TOKEN).search_materials_by_text(search_request("zzz"))
    assert empty.call_status is CapabilityCallStatus.OK
    assert empty.candidates == ()
    assert empty.search is not None and empty.search.absence is not None


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b["search"].update(query="otra cosa"),
        lambda b: b["search"].update(identification="AUTHORITATIVE"),
        lambda b: b["candidates"][0].update(match_kind="EXACT_MATERIAL_CODE"),
        lambda b: b["candidates"][0].update(requires_confirmation=None),
        lambda b: b["candidates"][0].update(rank=2),
        lambda b: b["candidates"][0].update(code=10001),
    ],
)
async def test_a_response_outside_the_contract_is_rejected(mutate: Any) -> None:
    body = ok_body("rodamiento 6205 SKF")
    mutate(body)
    gw, _ = gateway(DESCRIPTOR_C03, lambda r: httpx.Response(200, json=body))
    with pytest.raises(MaterialsContractViolationError):
        await gw.for_token(TOKEN).search_materials_by_text(search_request())


# ---------------------------------------------------------------- assistant.ask


def synthetic_candidate(rank: int, code: str) -> MaterialCandidate:
    return MaterialCandidate(
        rank=rank,
        code=code,
        match_kind="DESCRIPTION",
        total_disponible=DerivedValue(Decimal("6"), "RN-030", False),
        total_comprometido=DerivedValue(Decimal("0"), "RN-030", False),
        dado_de_baja=DerivedValue(True, "RN-034", False),
        location_count=2,
        requires_confirmation="lookup_material_by_code",
        descripcion="RODAMIENTO SINTETICO",
        unidad="UN",
    )


@pytest.fixture
async def seeded(api: httpx.AsyncClient, permissions: Any, knowledge: Any) -> httpx.AsyncClient:
    await seed_demo_data(
        permissions=permissions, knowledge=knowledge, settings=make_test_settings(demo_seed=True)
    )
    return api


def use_search(container: Container, fake: FakeMaterialTextSearch) -> None:
    container.material_text_search = lambda _token: fake


async def ask(client: httpx.AsyncClient, question: str) -> httpx.Response:
    return await client.post(ASK, json={"question": question}, headers=auth_header(ENGINEER_TOKEN))


async def test_an_explicit_request_returns_suggestions_without_choosing_any(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    fake = FakeMaterialTextSearch(
        (synthetic_candidate(1, "00010001"), synthetic_candidate(2, "10000002"))
    )
    use_search(container, fake)
    response = await ask(seeded, "Buscar material: rodamiento 6205 SKF")
    assert response.status_code == 200
    block = response.json()["material_search"]
    assert block["call_status"] == "OK"
    assert [c["code"] for c in block["candidates"]] == ["00010001", "10000002"]
    assert all(c["requires_confirmation"] == "lookup_material_by_code" for c in block["candidates"])
    assert block["candidates"][0]["total_disponible"]["value"] == "6"
    assert block["candidates"][0]["dado_de_baja"]["value"] is True
    assert block["search"]["identification"] == "NOT_AUTHORITATIVE"
    # Solo el texto del ítem viaja a Materiales.
    assert [r.query for r in fake.requests] == ["rodamiento 6205 SKF"]
    # La respuesta supera la validación estricta del relay.
    AskResponse.model_validate(response.json(), strict=True)


async def test_without_the_prefix_materials_search_is_not_called(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    fake = FakeMaterialTextSearch((synthetic_candidate(1, "00010001"),))
    use_search(container, fake)
    body = (await ask(seeded, "rodamiento")).json()
    assert body["material_search"] is None
    assert fake.requests == []


async def test_a_quantity_is_not_sent_and_the_user_is_asked_to_rephrase(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    fake = FakeMaterialTextSearch((synthetic_candidate(1, "00010001"),))
    use_search(container, fake)
    block = (await ask(seeded, "Buscar material: cuatro rodamientos 6205")).json()[
        "material_search"
    ]
    assert block["call_status"] == "NOT_SENT"
    assert block["reason"] == "quantity_not_separable"
    assert "sin cantidad" in block["message"]
    assert block["candidates"] == []
    assert fake.requests == []


async def test_unavailable_is_declared_and_the_rest_of_the_answer_is_kept(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    use_search(container, FakeMaterialTextSearch(call_status=CapabilityCallStatus.UNAVAILABLE))
    plain = (await ask(seeded, "rodamiento")).json()
    body = (await ask(seeded, "Buscar material: rodamiento")).json()
    assert body["material_search"]["call_status"] == "UNAVAILABLE"
    assert body["material_search"]["candidates"] == []
    # BOM y AMEF siguen saliendo de la búsqueda de siempre.
    assert body["components"] or body["failure_modes"]
    assert body["published"] is plain["published"] is True


async def test_the_default_container_never_simulates_a_search(container: Container) -> None:
    # Sin fachada real de Materiales (configuración de pruebas), la búsqueda es UNAVAILABLE.
    result = await container.material_text_search("any").search_materials_by_text(search_request())
    assert result.call_status is CapabilityCallStatus.UNAVAILABLE


async def test_no_permission_means_no_search_at_all(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    fake = FakeMaterialTextSearch((synthetic_candidate(1, "00010001"),))
    use_search(container, fake)
    denied = await seeded.post(
        f"/api/v1/assistant/{DOMAIN}/otro-equipo/ask",
        json={"question": "Buscar material: rodamiento"},
        headers=auth_header(ENGINEER_TOKEN),
    )
    assert denied.status_code in (403, 404)
    assert fake.requests == []


async def test_the_exact_code_lookup_still_runs_as_before(
    seeded: httpx.AsyncClient, container: Container
) -> None:
    use_search(container, FakeMaterialTextSearch(call_status=CapabilityCallStatus.UNAVAILABLE))
    body = (await ask(seeded, "¿hay stock del 10000001?")).json()
    assert body["material_search"] is None
    assert body["availability"] is not None
