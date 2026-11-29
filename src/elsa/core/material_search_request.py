"""Solicitud explícita de búsqueda de materiales por texto (ADR 0040).

ELSA solo busca por texto cuando el usuario lo pide **explícitamente** con el prefijo
``Buscar material:`` (o ``Buscar materiales:``). Es un mecanismo determinista: no hay modelo
que interprete la intención, y una pregunta sin el prefijo nunca dispara la búsqueda.

Qué se envía a Materiales: **solo** el texto que sigue al prefijo, recortado. Nada del
contexto de ELSA (activo, dominio, historial).

Los números no se tocan: pueden ser referencias (``6205``), medidas (``1/2``, ``M12x1.5``) o
especificaciones. Solo se detecta una **cantidad** cuando la marca es inequívoca de cantidad
—una palabra numeral o un número pequeño al inicio, o un número seguido de «unidades»,
«uds», «piezas»…—, y entonces **no se separa**: se pide reformular sin cantidad. Separarla
sería adivinar.
"""

import re
from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "SEARCH_QUERY_MAX_CHARS",
    "SEARCH_QUERY_MIN_CHARS",
    "MaterialSearchDetection",
    "SearchRequestKind",
    "detect_material_search_request",
]

SEARCH_QUERY_MIN_CHARS = 2
SEARCH_QUERY_MAX_CHARS = 120
"""Límites del contrato C03 v1 para ``p_query``, tras recortar."""

_PREFIX = re.compile(r"^\s*buscar\s+material(?:es)?\s*:", re.IGNORECASE)

_QUANTITY_WORD_AT_START = re.compile(
    r"^(?:un|una|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|"
    r"media\s+docena|docena)\s",
    re.IGNORECASE,
)
# Un número pequeño al inicio seguido de una palabra («4 rodamientos») puede ser una
# cantidad. No lo es si lo sigue una unidad de medida («20 mm», «12 V»).
_SMALL_NUMBER_AT_START = re.compile(
    r"^\d{1,3}\s+(?!(?:mm|cm|m|in|pulg|v|kv|kw|w|hp|bar|psi|kg|g|nm|a|l)\b)[^\W\d_]",
    re.IGNORECASE,
)
_NUMBER_WITH_QUANTITY_UNIT = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:unidades|unidad|unds?|uds?|piezas?|pzas?|pz|pcs)\b",
    re.IGNORECASE,
)
_QUANTITY_KEYWORD = re.compile(r"\bcantidad\b", re.IGNORECASE)


class SearchRequestKind(StrEnum):
    NOT_REQUESTED = "not_requested"
    """Sin prefijo: no se busca por texto."""
    QUERY = "query"
    """Texto listo para enviar a Materiales."""
    QUANTITY_NOT_SEPARABLE = "quantity_not_separable"
    """El texto parece llevar una cantidad: se pide reformular sin ella."""
    INVALID_LENGTH = "invalid_length"
    """El texto queda fuera de 2–120 caracteres."""


@dataclass(frozen=True, slots=True)
class MaterialSearchDetection:
    kind: SearchRequestKind
    query: str | None = None
    """Solo con ``QUERY``: el texto exacto que viajará como ``p_query``."""


def detect_material_search_request(question: str) -> MaterialSearchDetection:
    match = _PREFIX.match(question)
    if match is None:
        return MaterialSearchDetection(SearchRequestKind.NOT_REQUESTED)
    text = question[match.end() :].strip()
    if not SEARCH_QUERY_MIN_CHARS <= len(text) <= SEARCH_QUERY_MAX_CHARS:
        return MaterialSearchDetection(SearchRequestKind.INVALID_LENGTH)
    if (
        _QUANTITY_WORD_AT_START.search(text)
        or _SMALL_NUMBER_AT_START.search(text)
        or _NUMBER_WITH_QUANTITY_UNIT.search(text)
        or _QUANTITY_KEYWORD.search(text)
    ):
        return MaterialSearchDetection(SearchRequestKind.QUANTITY_NOT_SEPARABLE)
    return MaterialSearchDetection(SearchRequestKind.QUERY, query=text)
