"""Puerto de búsqueda de materiales por texto (ADR 0040, contrato C03 v1 de Materiales).

Es un puerto **aparte** de :class:`elsa.ports.materials.MaterialsPort` a propósito: el lookup
por código exacto produce hechos atribuibles; esta búsqueda produce **sugerencias**. Ningún
candidato es un hecho, ninguno se elige automáticamente y la confirmación exige
``lookup_material_by_code`` con el código que el usuario elija (ADR 0021 §6, ADR 0040).

Las cifras de los candidatos son derivadas por Materiales y no son stock de un almacén.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol, runtime_checkable

from elsa.core.capability_outcomes import CapabilityCallStatus
from elsa.ports.materials import DerivedValue, InventoryCoverage, InventoryVersion

__all__ = [
    "MATCH_KINDS",
    "SEARCH_DEFAULT_LIMIT",
    "MaterialCandidate",
    "MaterialSearchAbsence",
    "MaterialSearchMeta",
    "MaterialSearchRequest",
    "MaterialSearchResult",
    "MaterialTextSearchPort",
]

SEARCH_DEFAULT_LIMIT = 5
"""Límite que ELSA pide. El contrato admite 1–15."""

MATCH_KINDS = frozenset(
    {
        "CODE_FIELD",
        "OLD_CODE_FIELD",
        "REFERENCE",
        "MEASURE",
        "DESCRIPTION_APPROX",
        "DESCRIPTION",
        "OTHER_MATCH",
    }
)
"""Etiquetas no factuales de C03 §5. Ninguna equivale a una coincidencia exacta de código."""


@dataclass(frozen=True, slots=True)
class MaterialSearchRequest:
    contract_version: str
    query: str
    """Solo el texto del ítem, ya recortado. Nunca se registra en logs."""
    limit: int = SEARCH_DEFAULT_LIMIT


@dataclass(frozen=True, slots=True)
class MaterialSearchAbsence:
    reason: str
    authoritative: bool
    basis: str


@dataclass(frozen=True, slots=True)
class MaterialSearchMeta:
    query: str
    applied_limit: int
    has_more: bool
    confidence_level: int
    """Metadato **no autoritativo** (RN-021). Nunca decide por el usuario."""
    identification: str
    absence: MaterialSearchAbsence | None = None


@dataclass(frozen=True, slots=True)
class MaterialCandidate:
    rank: int
    """Orden del motor de Materiales. ELSA no reordena."""
    code: str
    """Cadena literal: ceros iniciales intactos."""
    match_kind: str
    total_disponible: DerivedValue[Decimal]
    total_comprometido: DerivedValue[Decimal]
    dado_de_baja: DerivedValue[bool]
    location_count: int
    requires_confirmation: str
    descripcion: str | None = None
    unidad: str | None = None
    material_antiguo: str | None = None


@dataclass(frozen=True, slots=True)
class MaterialSearchResult:
    call_status: CapabilityCallStatus
    contract_version: str | None = None
    inventory: InventoryVersion | None = None
    coverage: InventoryCoverage | None = None
    search: MaterialSearchMeta | None = None
    candidates: tuple[MaterialCandidate, ...] = ()


@runtime_checkable
class MaterialTextSearchPort(Protocol):
    async def search_materials_by_text(
        self, request: MaterialSearchRequest
    ) -> MaterialSearchResult: ...
