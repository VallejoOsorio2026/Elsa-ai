"""Fake determinista de :class:`MaterialTextSearchPort` (ADR 0040). Solo para pruebas.

No busca: devuelve el resultado que el escenario declara, con el eco del texto recibido.
Los candidatos son sintéticos y no representan datos reales (regla 12).
"""

from elsa.adapters.fake_materials import DEFAULT_COVERAGE, DEFAULT_INVENTORY
from elsa.core.capability_outcomes import CapabilityCallStatus
from elsa.ports.material_search import (
    MaterialCandidate,
    MaterialSearchAbsence,
    MaterialSearchMeta,
    MaterialSearchRequest,
    MaterialSearchResult,
)

__all__ = ["FakeMaterialTextSearch"]

_NO_CANDIDATES = MaterialSearchAbsence(
    reason="NOT_RETURNED_BY_SOURCE",
    authoritative=False,
    basis=(
        "La busqueda textual respondio correctamente y no devolvio candidatos para este "
        "texto. No demuestra que el material no exista."
    ),
)


class FakeMaterialTextSearch:
    def __init__(
        self,
        candidates: tuple[MaterialCandidate, ...] = (),
        *,
        call_status: CapabilityCallStatus = CapabilityCallStatus.OK,
    ) -> None:
        self._candidates = candidates
        self._call_status = call_status
        self.requests: list[MaterialSearchRequest] = []

    async def search_materials_by_text(
        self, request: MaterialSearchRequest
    ) -> MaterialSearchResult:
        self.requests.append(request)
        if self._call_status is not CapabilityCallStatus.OK:
            return MaterialSearchResult(call_status=self._call_status)
        candidates = self._candidates[: request.limit]
        return MaterialSearchResult(
            call_status=CapabilityCallStatus.OK,
            contract_version="1",
            inventory=DEFAULT_INVENTORY,
            coverage=DEFAULT_COVERAGE,
            search=MaterialSearchMeta(
                query=request.query,
                applied_limit=request.limit,
                has_more=len(self._candidates) > request.limit,
                confidence_level=3 if candidates else 1,
                identification="NOT_AUTHORITATIVE",
                absence=None if candidates else _NO_CANDIDATES,
            ),
            candidates=candidates,
        )
