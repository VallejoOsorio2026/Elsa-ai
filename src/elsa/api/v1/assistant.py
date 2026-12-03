"""Chat piloto: preguntar sobre un equipo y recibir evidencias.

**No hay modelo de lenguaje detrás de este endpoint.** La respuesta se
construye con una búsqueda literal sobre el BOM y el AMEF publicados
(:mod:`elsa.core.retrieval`) y una plantilla fija. La interfaz lo declara y
la propia respuesta lo lleva marcado en ``engine`` e ``is_generated``.

Se hace así por una razón concreta: un ingeniero que va a intervenir un
equipo necesita saber si lo que lee es un dato aprobado o una redacción
automática. Mientras no exista el motor definitivo, el sistema dice
exactamente lo que hace.

Tres reglas de fondo:

- **Solo conocimiento publicado.** Una versión pendiente no se consulta
  aquí, igual que en :mod:`elsa.api.v1.knowledge`.
- **La autorización va antes de recuperar.** ``resolve_asset`` aplica
  ``RequireScope`` como sub-dependencia, así que nada se lee sin permiso.
- **Los adjuntos del chat no se leen ni se guardan.** Este endpoint no
  recibe archivos: solo su declaración, para poder validar los límites y
  responder que el camino del conocimiento es «Agregar conocimiento». Un
  adjunto de conversación nunca se convierte en conocimiento por sí solo.

Además, y **solo** cuando la pregunta trae un código exacto sin ambigüedad
(:mod:`elsa.core.material_code`), la respuesta suma un bloque
``availability`` con la disponibilidad que Materiales devuelve **en vivo**.
Es aditivo: no sustituye ni altera la búsqueda sobre el BOM, y si Materiales
no responde, el bloque lo declara y el resto de la respuesta sigue igual.
Los hechos del bloque salen del contrato de Materiales; nada aquí los redacta
un modelo ni los completa.
"""

import asyncio
import logging
import re
from collections.abc import Sequence
from typing import Any

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, Field

from elsa.api.deps import bearer_token, get_container, get_knowledge, get_settings
from elsa.api.errors import ApiError
from elsa.api.v1.technical import resolve_asset
from elsa.config import Settings
from elsa.container import Container
from elsa.core.answer_checks import missing_identifiers, off_topic
from elsa.core.answers import AnswerStatus, AnswerWarning, GroundedAnswer
from elsa.core.authorization import Scope
from elsa.core.capability_outcomes import (
    UNBOUNDED_CLAIM_REFUSAL_MESSAGE,
    CapabilityCallStatus,
    CapabilityOutcome,
    UncomposableOutcomeError,
    interpret_inventory_lookup,
)
from elsa.core.context_builder import build_context, neutralise_fences
from elsa.core.coverage_policy import InventoryCoverageState
from elsa.core.intensive_gate import GateOutcome
from elsa.core.material_code import (
    EXPECTED_MATERIALS_CONTRACT_VERSION,
    CodeDetectionKind,
    detect_exact_material_code,
)
from elsa.core.material_search_request import (
    SEARCH_QUERY_MAX_CHARS,
    SEARCH_QUERY_MIN_CHARS,
    MaterialSearchDetection,
    SearchRequestKind,
    detect_material_search_request,
)
from elsa.core.retrieval import Match, candidates_from, parse_query, search
from elsa.logging import get_request_id
from elsa.ports.evidence import EvidenceSet, EvidenceStrength
from elsa.ports.knowledge import (
    BomItemRecord,
    FailureModeRecord,
    KnowledgeRepositoryPort,
    TechnicalAssetRecord,
)
from elsa.ports.material_search import MaterialSearchRequest, MaterialTextSearchPort
from elsa.ports.materials import (
    DerivedValue,
    MaterialLookupRequest,
    MaterialsContractViolationError,
    MaterialsLookupResult,
    MaterialsPort,
)
from elsa.services.bom_evidence import BomEvidenceRetrieval
from elsa.services.grounded_generation import GroundedGenerationService

_logger = logging.getLogger("elsa.api.assistant")

router = APIRouter(prefix="/assistant/{domain}/{asset}", tags=["assistant"])

ENGINE = "literal_search"
ENGINE_LABEL = "Búsqueda literal sobre el conocimiento publicado (sin modelo de lenguaje)"

_MAX_RESULTS = 8


class AttachmentDeclaration(BaseModel):
    """Un adjunto que el navegador dice tener. El archivo no se envía."""

    filename: str = Field(max_length=255)
    byte_size: int = Field(ge=0)
    content_type: str | None = Field(default=None, max_length=255)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    attachments: list[AttachmentDeclaration] = Field(default_factory=list)


class ComponentEvidence(BaseModel):
    """Un renglón publicado que coincidió, con el motivo de la coincidencia."""

    subsystem: str | None = None
    component: str | None = None
    sap_code: str | None = None
    description: str | None = None
    quantity: str | None = None
    unit: str | None = None
    drawing: str | None = None
    matched_terms: list[str] = Field(default_factory=list)
    matched_code: str | None = None


class FailureModeEvidence(BaseModel):
    subsystem: str | None = None
    component: str | None = None
    sap_code: str | None = None
    failure_mode: str | None = None
    effect: str | None = None
    cause: str | None = None
    rpn: int | None = None
    action: str | None = None
    matched_terms: list[str] = Field(default_factory=list)
    matched_code: str | None = None


class StockLocationEvidence(BaseModel):
    """Una fila del material en el inventario. Sus campos proceden de la misma fila."""

    center: str
    warehouse: str
    location: str | None = None
    """Opaca: se muestra sin interpretar. Nula significa «llegó sin ubicación»."""
    scope: str
    available: str
    committed: str


class MaterialFactsEvidence(BaseModel):
    """Lo que Materiales devolvió sobre el código.

    Descripción, unidad y código antiguo son agregados por campo: no se
    garantiza que provengan de la misma fila, y por eso no se presentan como tal.
    """

    code: str
    description: str | None = None
    unit: str | None = None
    old_code: str | None = None
    total_available: str
    total_committed: str
    totals_rule: str
    """Regla de Materiales que produjo los totales: no son dato crudo de SAP."""
    marked_for_discontinuation: bool
    """Señal de riesgo de Materiales. Acompaña al hecho; no lo oculta ni lo degrada."""
    locations: list[StockLocationEvidence] = Field(default_factory=list)


class AvailabilityProvenance(BaseModel):
    source: str
    capability: str
    contract_version: str
    inventory_version: int
    loaded_at: str
    """Cuándo terminó la carga en Materiales. No es la fecha de extracción de SAP."""
    read_at: str
    """Cuándo preguntó ELSA."""
    match_origin: str
    coverage_state: str


class AvailabilityBlock(BaseModel):
    """Disponibilidad viva de un código exacto, con su procedencia y sus límites."""

    status: str
    """``matched`` · ``not_returned`` · ``no_active_inventory`` · ``unavailable`` ·
    ``rejected`` · ``contract_error`` · ``ambiguous_code``."""
    message: str
    requested_code: str | None = None
    answer_status: str | None = None
    warnings: list[str] = Field(default_factory=list)
    material: MaterialFactsEvidence | None = None
    provenance: AvailabilityProvenance | None = None
    scope_note: str | None = None


class DocumentPassage(BaseModel):
    """Un pasaje publicado, con su procedencia. El texto es un extracto, no una redacción."""

    marker: str
    document_code: str
    document_title: str
    version: int
    section: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    excerpt: str
    """Hasta ``_MAX_EXCERPT_CHARS`` caracteres del fragmento, con las vallas neutralizadas."""
    channels: list[str] = Field(default_factory=list)
    """Canales que lo encontraron: ``exact``, ``lexical``, ``semantic``."""


class DocumentsBlock(BaseModel):
    """Lo que la documentación publicada dice, sin intervención de un modelo."""

    status: str
    """``found`` · ``no_evidence`` · ``unavailable``."""
    message: str
    passages: list[DocumentPassage] = Field(default_factory=list)
    channels_queried: list[str] = Field(default_factory=list)
    evidence_strength: str = "none"
    """``sufficient`` · ``weak`` · ``none``. Señal cualitativa de la recuperación."""
    filtered_reason: str | None = None
    """Por qué se descartaron los pasajes recuperados (``status`` pasa a ``no_evidence``):
    ``identifier_not_in_evidence`` (el código preguntado no aparece en ningún pasaje) u
    ``off_topic_evidence`` (evidencia débil y ningún pasaje comparte un término de tema con la
    pregunta). Son los controles deterministas de A04.1; ``None`` si no se descartó nada."""


class DegradationBlock(BaseModel):
    """Una capacidad que se pidió y no estuvo disponible. La respuesta sale igual."""

    reason: str
    """``semantic_unavailable`` · ``documents_unavailable`` · ``busy`` (otra operación
    intensiva en curso) · ``memory_low`` (RAM por debajo del margen de operación)."""
    detail: str


class SearchDerivedValue(BaseModel):
    """Valor derivado por Materiales, con su regla. Las cifras viajan como texto decimal."""

    value: str | bool
    rule_reference: str
    rule_verifiable: bool


class MaterialCandidateEvidence(BaseModel):
    """Una **sugerencia** de Materiales. No es un hecho y no está elegida (ADR 0040)."""

    rank: int
    code: str
    descripcion: str | None = None
    unidad: str | None = None
    material_antiguo: str | None = None
    match_kind: str
    total_disponible: SearchDerivedValue
    total_comprometido: SearchDerivedValue
    dado_de_baja: SearchDerivedValue
    location_count: int
    requires_confirmation: str


class SearchAbsenceEvidence(BaseModel):
    reason: str
    authoritative: bool
    basis: str


class SearchMetaEvidence(BaseModel):
    query: str
    applied_limit: int
    has_more: bool
    confidence_level: int
    identification: str
    absence: SearchAbsenceEvidence | None = None


class SearchInventoryEvidence(BaseModel):
    version_number: int
    loaded_at: str
    row_count: int
    source_file_label: str | None = None


class MaterialSearchBlock(BaseModel):
    """Búsqueda de materiales por texto, solo ante «Buscar material:» (ADR 0040, C03 v1).

    ``call_status``: ``OK`` · ``REJECTED`` · ``NO_ACTIVE_INVENTORY`` · ``UNAVAILABLE`` (de
    Materiales) o ``NOT_SENT`` (ELSA no llamó: ``reason`` dice por qué). Ningún candidato se
    elige automáticamente; la confirmación exige preguntar por el código exacto."""

    call_status: str
    message: str
    reason: str | None = None
    """Solo con ``NOT_SENT``: ``quantity_not_separable`` · ``invalid_length``."""
    inventory: SearchInventoryEvidence | None = None
    search: SearchMetaEvidence | None = None
    candidates: list[MaterialCandidateEvidence] = Field(default_factory=list)


class GenerationCitation(BaseModel):
    """Renglón de la BOM publicada que respalda el texto generado."""

    marker: str
    reference: str


class GenerationBlock(BaseModel):
    """Texto redactado por Phi sobre la BOM publicada y **verificado** (A05.2 mínimo).

    Solo existe si el modelo intervino de verdad (auditoría con ``llm_called``) y el texto pasó
    las comprobaciones: citas válidas, ningún número —código SAP o cantidad— que no esté en lo
    citado y ningún marcador de posición. Las existencias no salen de aquí: las da Materiales en
    ``availability``."""

    text: str
    model: str
    status: str
    citations: list[GenerationCitation] = Field(default_factory=list)


class AskResponse(BaseModel):
    """Respuesta del piloto: siempre dice cómo se construyó."""

    asset: str
    asset_name: str
    domain: str

    engine: str = ENGINE
    engine_label: str = ENGINE_LABEL
    is_generated: bool = False
    """Verdadero solo con ``generation``: texto de Phi verificado (A05.2 mínimo, ADR 0043)."""

    published: bool
    source: str | None = None
    message: str
    terms: list[str] = Field(default_factory=list)
    codes: list[str] = Field(default_factory=list)
    components: list[ComponentEvidence] = Field(default_factory=list)
    failure_modes: list[FailureModeEvidence] = Field(default_factory=list)
    attachment_note: str | None = None
    availability: AvailabilityBlock | None = None
    """Solo cuando la pregunta trae un código exacto. Aditivo: nunca altera el BOM."""

    # --- A05.1: modo documental. Todo opcional y de tipos JSON nativos (ADR 0033 §4). ---
    answer_mode: str = "documental"
    """``documental``: pasajes publicados y citados, sin modelo. ``generativo_experimental``:
    además, ``generation`` con la redacción verificada de Phi sobre la BOM (ADR 0043)."""
    documents: DocumentsBlock | None = None
    """Pasajes de la documentación publicada y autorizada. Aditivo: nunca altera el BOM,
    el AMEF ni la disponibilidad de Materiales."""
    generation: GenerationBlock | None = None
    """Solo en modo generativo (A05.2) y si Phi superó la verificación. Con él,
    ``is_generated`` es verdadero y ``answer_mode`` vale ``generativo_experimental``."""
    material_search: MaterialSearchBlock | None = None
    """Solo ante «Buscar material:». Sugerencias de Materiales, nunca hechos (ADR 0040)."""
    degradation: DegradationBlock | None = None
    """Qué faltó y por qué, cuando una capacidad pedida no estuvo (regla 9). No es un error.

    El identificador de la petición viaja en la cabecera ``X-Request-ID`` y en los logs, no
    en el cuerpo: así la respuesta por el relay sigue siendo idéntica a la local (ADR 0033)."""


def _validate_attachments(
    attachments: list[AttachmentDeclaration], settings: Settings
) -> str | None:
    """Aplica los límites en el servidor y explica qué pasa con los archivos.

    El navegador ya avisa, pero el que decide es el backend: un cliente
    modificado choca aquí igual.
    """
    if not attachments:
        return None
    if len(attachments) > settings.contribution_max_attachments:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"A message accepts at most {settings.contribution_max_attachments} attachments.",
            code="too_many_attachments",
        )
    total = sum(item.byte_size for item in attachments)
    if total > settings.contribution_max_attachment_bytes:
        limit_mb = settings.contribution_max_attachment_bytes // (1024 * 1024)
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The attachments of a message cannot exceed {limit_mb} MB in total.",
            code="attachments_too_large",
        )
    count = len(attachments)
    noun = "archivo adjunto" if count == 1 else "archivos adjuntos"
    return (
        f"Anoté {count} {noun} en la conversación. No los abrí ni los guardé: un adjunto "
        "de chat no se convierte en conocimiento. Para que forme parte del conocimiento "
        "del equipo, envíalo desde «Agregar conocimiento» y pasará por revisión."
    )


def _component_evidence(match: Match[BomItemRecord]) -> ComponentEvidence:
    item = match.payload
    return ComponentEvidence(
        subsystem=item.subsystem_name,
        component=item.component_name,
        sap_code=item.sap_code,
        description=item.technical_description,
        quantity=None if item.quantity is None else str(item.quantity),
        unit=item.unit,
        drawing=item.assembly_drawing,
        matched_terms=list(match.matched_terms),
        matched_code=match.matched_code,
    )


def _failure_evidence(match: Match[FailureModeRecord]) -> FailureModeEvidence:
    mode = match.payload
    return FailureModeEvidence(
        subsystem=mode.subsystem_name,
        component=mode.component_name,
        sap_code=mode.sap_code,
        failure_mode=mode.failure_mode,
        effect=mode.effect,
        cause=mode.cause,
        rpn=mode.rpn,
        action=mode.action,
        matched_terms=list(match.matched_terms),
        matched_code=match.matched_code,
    )


def _quote(values: list[str]) -> str:
    return ", ".join(f"«{value}»" for value in values)


def _build_message(
    *,
    components: int,
    failure_modes: int,
    terms: list[str],
    codes: list[str],
    version_label: str,
) -> str:
    """Redacta la respuesta con una plantilla fija, no con un modelo."""
    looked_for = _quote(codes + terms)
    if components == 0 and failure_modes == 0:
        return (
            f"No encontré ningún renglón que contenga {looked_for} en {version_label}. "
            "Eso no significa que no exista en el equipo: significa que no está escrito "
            "en el conocimiento publicado. Si lo conoces, puedes aportarlo desde "
            "«Agregar conocimiento»."
        )
    partes = []
    if components:
        partes.append(f"{components} componente(s) del BOM")
        # El BOM publicado es la lista aprobada; decirlo evita que se lea
        # como un inventario en tiempo real.
    if failure_modes:
        partes.append(f"{failure_modes} modo(s) de falla del AMEF")
    return (
        f"Encontré {' y '.join(partes)} que contienen {looked_for} en {version_label}. "
        "Debajo está cada coincidencia con el término exacto que la produjo."
    )


def _reconcile_message(response: AskResponse) -> None:
    """El mensaje del BOM no puede negar lo que la documentación publicada sí trae (I01.1).

    Sin BOM publicado, o sin coincidencias en él, el mensaje de siempre dice que no hay nada
    que mostrar; si a la vez hay pasajes documentales, eso se contradice con lo que se ve
    debajo. Se reescribe solo en ese caso, con plantilla fija y sin modelo.
    """
    documents = response.documents
    if documents is None or documents.status != "found":
        return
    tail = (
        "Sí hay documentación publicada relacionada con tu pregunta: los pasajes están debajo, "
        "con su cita."
    )
    if not response.published:
        response.message = (
            f"{response.asset_name} no tiene un BOM ni un AMEF publicados, así que no hay "
            f"componentes ni modos de falla que mostrar. {tail}"
        )
    elif (
        not response.components
        and not response.failure_modes
        and (response.terms or response.codes)
    ):
        response.message = (
            "No encontré ningún renglón del BOM ni del AMEF publicados que contenga "
            f"{_quote(response.codes + response.terms)}. {tail}"
        )


_MAX_PASSAGES = 8
_TOPIC_HEAD_PASSAGES = 3
"""Pasajes mejor clasificados que deben tratar el tema con evidencia débil (I01.1). Son también
los que la interfaz muestra primero; el resto queda plegado."""
_MAX_EXCERPT_CHARS = 600
_DOCUMENTS_FOUND = (
    "Pasajes de la documentación publicada que coinciden con tu pregunta. Son extractos "
    "literales con su cita: no los redacta ningún modelo."
)
_DOCUMENTS_NONE = (
    "No encontré pasajes en la documentación publicada que tengas autorizada para esta pregunta."
)
_DOCUMENTS_NOT_PERTINENT = (
    "Encontré pasajes cercanos, pero ninguno trata de lo que preguntas en la documentación "
    "publicada que tienes autorizada."
)
_DOCUMENTS_UNAVAILABLE = (
    "La consulta a la documentación no está disponible ahora. El resto de la respuesta sí."
)


async def _documents_for(
    question: str,
    scope: Scope,
    container: Container,
    settings: Settings,
    request_id: str | None,
) -> tuple[DocumentsBlock | None, DegradationBlock | None]:
    """Bloque documental, o su ausencia declarada. Nunca lanza (regla 9).

    Sin recuperación configurada (p. ej. backend en memoria) no hay bloque. Con ella, un fallo
    o un plazo vencido se declara ``unavailable`` y el resto de la respuesta sale igual.
    """
    retrieval = container.document_retrieval
    if retrieval is None:
        return None, None
    degradation: DegradationBlock | None = None
    if container.semantic_status == "unavailable":
        degradation = DegradationBlock(
            reason="semantic_unavailable",
            detail="Búsqueda semántica no disponible en este nodo: se buscó por coincidencia "
            "exacta y léxica.",
        )
    unavailable_documents = (
        DocumentsBlock(status="unavailable", message=_DOCUMENTS_UNAVAILABLE),
        degradation
        or DegradationBlock(
            reason="documents_unavailable",
            detail="La documentación no respondió a tiempo o no está accesible.",
        ),
    )

    async def search() -> EvidenceSet:
        return await retrieval.search(query=question, scopes=[scope], limit=_MAX_PASSAGES)

    if container.semantic_status == "ready":
        # Con BGE-M3 la recuperación es una operación intensiva (A05.3): una a la vez, con
        # margen de memoria; un plazo vencido no libera la compuerta.
        gated = await container.intensive_gate.run(
            "document_retrieval",
            search,
            timeout_seconds=settings.assistant_documents_timeout_seconds,
            request_id=request_id,
        )
        if gated.outcome is GateOutcome.BUSY:
            return _busy_documents()
        if gated.outcome is GateOutcome.MEMORY_LOW:
            return _memory_low_documents()
        if gated.outcome is not GateOutcome.OK or gated.value is None:
            _logger.warning(
                "document retrieval failed",
                extra={
                    "request_id": request_id,
                    "outcome": gated.outcome.value,
                    "error_type": gated.error_type,
                },
            )
            return unavailable_documents
        found = gated.value
    else:
        # Exacta + léxica: sin modelo, no ocupa la compuerta. Conserva su plazo de A05.1.
        try:
            async with asyncio.timeout(settings.assistant_documents_timeout_seconds):
                found = await search()
        except Exception as error:  # noqa: BLE001 - se declara, no se propaga
            _logger.warning(
                "document retrieval failed",
                extra={"request_id": request_id, "error_type": type(error).__name__},
            )
            return unavailable_documents
    block = _documents_block(found)
    filtered = _not_pertinent(question, found) if block.passages else None
    if filtered is not None:
        block = DocumentsBlock(
            status="no_evidence",
            message=_DOCUMENTS_NOT_PERTINENT,
            channels_queried=block.channels_queried,
            evidence_strength=block.evidence_strength,
            filtered_reason=filtered,
        )
    _logger.info(
        "document retrieval",
        extra={
            "request_id": request_id,
            "documents_status": block.status,
            "filtered_reason": filtered,
            "passages": len(block.passages),
            "channels": block.channels_queried,
            "evidence_strength": block.evidence_strength,
            "chunk_ids": [e.provenance.chunk.id for e in found.evidence[:_MAX_PASSAGES]],
        },
    )
    return block, degradation


_DOCUMENTS_BUSY = (
    "La consulta a la documentación está ocupada con otra pregunta. Vuelve a intentarlo en unos "
    "segundos. El resto de la respuesta sí está."
)
_DOCUMENTS_MEMORY_LOW = (
    "La consulta a la documentación no se hizo: el equipo tiene poca memoria libre ahora. El resto "
    "de la respuesta sí está."
)


def _busy_documents() -> tuple[DocumentsBlock, DegradationBlock]:
    return (
        DocumentsBlock(status="unavailable", message=_DOCUMENTS_BUSY),
        DegradationBlock(
            reason="busy",
            detail="Otra consulta intensiva está en curso en este nodo; solo se atiende una a la "
            "vez. Inténtalo de nuevo en unos segundos.",
        ),
    )


def _memory_low_documents() -> tuple[DocumentsBlock, DegradationBlock]:
    return (
        DocumentsBlock(status="unavailable", message=_DOCUMENTS_MEMORY_LOW),
        DegradationBlock(
            reason="memory_low",
            detail="La memoria libre del nodo está por debajo del margen de operación: no se "
            "consultó la documentación para no comprometer el equipo.",
        ),
    )


def _not_pertinent(question: str, found: EvidenceSet) -> str | None:
    """Controles de pertinencia de A04.1 sobre el conjunto recuperado, sin modelo.

    - Si la pregunta nombra un identificador que **no aparece en ningún pasaje**, los pasajes son
      de otro elemento (un código parecido no es el mismo): se descartan todos.
    - Si la evidencia es **débil** y **ningún** pasaje comparte un término de tema con la pregunta,
      son vecinos de otro tema (la búsqueda semántica siempre devuelve los más cercanos).

    No descarta por ser ``weak`` ni pasaje a pasaje: basta un pasaje que trate el tema (también
    por raíz común, p. ej. «engrasar»/«engrasadora») para conservar el conjunto. La evidencia
    ``sufficient`` (coincidencia exacta o acuerdo entre canales) nunca pasa por el segundo filtro.
    """
    context = build_context(
        found, budget_chars=_MAX_PASSAGES * _MAX_EXCERPT_CHARS * 20, max_items=_MAX_PASSAGES
    )
    if missing_identifiers(question, context):
        return "identifier_not_in_evidence"
    if found.strength is EvidenceStrength.WEAK and off_topic(
        question, context, drop_common=False, head=_TOPIC_HEAD_PASSAGES
    ):
        return "off_topic_evidence"
    return None


def _documents_block(found: EvidenceSet) -> DocumentsBlock:
    passages: list[DocumentPassage] = []
    for index, item in enumerate(found.evidence[:_MAX_PASSAGES], start=1):
        provenance = item.provenance
        section = provenance.section
        label: str | None = None
        if section is not None:
            label = f"{section.number_label or ''} {section.title}".strip() or None
        passages.append(
            DocumentPassage(
                marker=f"D{index}",
                document_code=provenance.document.code,
                document_title=provenance.document.title,
                version=provenance.version.version_number,
                section=label,
                page_start=provenance.chunk.page_start,
                page_end=provenance.chunk.page_end,
                excerpt=neutralise_fences(provenance.chunk.content)[:_MAX_EXCERPT_CHARS],
                channels=sorted({hit.channel.value for hit in item.hits}),
            )
        )
    return DocumentsBlock(
        status="found" if passages else "no_evidence",
        message=_DOCUMENTS_FOUND if passages else _DOCUMENTS_NONE,
        passages=passages,
        channels_queried=[channel.value for channel in found.channels_queried],
        evidence_strength=found.strength.value,
    )


def get_materials(
    token: str = Depends(bearer_token),
    container: Container = Depends(get_container),
) -> MaterialsPort:
    """Puerto de inventario atado al token **de esta petición**.

    Se crea en cada petición y nada compartido lo conserva: el JWT vive en este
    objeto solo mientras dura la respuesta.
    """
    return container.materials_inventory(token)


def get_material_search(
    token: str = Depends(bearer_token),
    container: Container = Depends(get_container),
) -> MaterialTextSearchPort:
    """Búsqueda por texto atada al token **de esta petición** (ADR 0040)."""
    return container.material_text_search(token)


# ----------------------------------------------------------------------
# Búsqueda de materiales por texto (ADR 0040)
# ----------------------------------------------------------------------

_SEARCH_NOT_SENT = {
    SearchRequestKind.QUANTITY_NOT_SEPARABLE: (
        "Parece que tu búsqueda incluye una cantidad. Escríbela sin cantidad, solo con la "
        "descripción del material (por ejemplo «Buscar material: rodamiento 6205 SKF»). "
        "No envié nada a Materiales."
    ),
    SearchRequestKind.INVALID_LENGTH: (
        f"El texto a buscar debe tener entre {SEARCH_QUERY_MIN_CHARS} y "
        f"{SEARCH_QUERY_MAX_CHARS} caracteres. No envié nada a Materiales."
    ),
}
_SEARCH_MESSAGES = {
    CapabilityCallStatus.OK: (
        "Materiales devolvió coincidencias por texto. Son sugerencias, no una identificación: "
        "confirma el material preguntando por su código exacto."
    ),
    CapabilityCallStatus.REJECTED: (
        "Materiales rechazó la búsqueda con tu sesión. No es una ausencia de información."
    ),
    CapabilityCallStatus.NO_ACTIVE_INVENTORY: (
        "Materiales no tiene ahora una versión de inventario utilizable."
    ),
    CapabilityCallStatus.UNAVAILABLE: (
        "La búsqueda de materiales por texto no está disponible en este momento. No es una "
        "ausencia de información; la consulta por código exacto sigue disponible."
    ),
}
_SEARCH_CONTRACT_ERROR = (
    "La respuesta de Materiales a la búsqueda no cumple el contrato acordado, así que no la "
    "muestro."
)


def _derived_evidence(value: DerivedValue[Any]) -> SearchDerivedValue:
    raw = value.value
    return SearchDerivedValue(
        value=raw if isinstance(raw, bool) else str(raw),
        rule_reference=value.rule_reference,
        rule_verifiable=value.rule_verifiable,
    )


async def _material_search(
    detection: MaterialSearchDetection, port: MaterialTextSearchPort
) -> MaterialSearchBlock:
    if detection.kind is not SearchRequestKind.QUERY or detection.query is None:
        return MaterialSearchBlock(
            call_status="NOT_SENT",
            message=_SEARCH_NOT_SENT[detection.kind],
            reason=detection.kind.value,
        )
    request = MaterialSearchRequest(
        contract_version=EXPECTED_MATERIALS_CONTRACT_VERSION, query=detection.query
    )
    try:
        result = await port.search_materials_by_text(request)
    except MaterialsContractViolationError:
        _logger.warning("materials text search rejected", extra={"category": "contract"})
        return MaterialSearchBlock(call_status="UNAVAILABLE", message=_SEARCH_CONTRACT_ERROR)
    block = MaterialSearchBlock(
        call_status=result.call_status.value.upper(),
        message=_SEARCH_MESSAGES.get(
            result.call_status, _SEARCH_MESSAGES[CapabilityCallStatus.UNAVAILABLE]
        ),
    )
    if result.call_status is not CapabilityCallStatus.OK or result.search is None:
        return block
    if result.inventory is not None:
        block.inventory = SearchInventoryEvidence(
            version_number=result.inventory.version_number,
            loaded_at=result.inventory.loaded_at.isoformat(),
            row_count=result.inventory.row_count,
            source_file_label=result.inventory.source_file_label,
        )
    meta = result.search
    block.search = SearchMetaEvidence(
        query=meta.query,
        applied_limit=meta.applied_limit,
        has_more=meta.has_more,
        confidence_level=meta.confidence_level,
        identification=meta.identification,
        absence=(
            None
            if meta.absence is None
            else SearchAbsenceEvidence(
                reason=meta.absence.reason,
                authoritative=meta.absence.authoritative,
                basis=meta.absence.basis,
            )
        ),
    )
    block.candidates = [
        MaterialCandidateEvidence(
            rank=c.rank,
            code=c.code,
            descripcion=c.descripcion,
            unidad=c.unidad,
            material_antiguo=c.material_antiguo,
            match_kind=c.match_kind,
            total_disponible=_derived_evidence(c.total_disponible),
            total_comprometido=_derived_evidence(c.total_comprometido),
            dado_de_baja=_derived_evidence(c.dado_de_baja),
            location_count=c.location_count,
            requires_confirmation=c.requires_confirmation,
        )
        for c in result.candidates
    ]
    return block


@router.post("/ask", response_model=AskResponse)
async def ask(
    request: Request,
    payload: AskRequest,
    asset_record: TechnicalAssetRecord = Depends(resolve_asset),
    knowledge: KnowledgeRepositoryPort = Depends(get_knowledge),
    settings: Settings = Depends(get_settings),
    materials: MaterialsPort = Depends(get_materials),
    material_search: MaterialTextSearchPort = Depends(get_material_search),
    container: Container = Depends(get_container),
) -> AskResponse:
    """Busca la pregunta en el BOM publicado, en la documentación publicada y, si trae un
    código exacto, en Materiales. Ningún texto de esta respuesta lo redacta un modelo."""
    response = await _answer_from_published_knowledge(payload, asset_record, knowledge, settings)
    request_id = get_request_id(request)
    # `resolve_asset` ya aplicó RequireScope: aquí solo se llega con permiso sobre el activo,
    # y la recuperación recibe ese único alcance (regla 3).
    response.documents, response.degradation = await _documents_for(
        payload.question,
        Scope(domain=asset_record.domain, equipment=asset_record.code),
        container,
        settings,
        request_id,
    )
    _reconcile_message(response)
    # ADR 0040: solo ante una solicitud explícita («Buscar material:»). Aditivo: no toca el
    # BOM, el AMEF, los documentos ni la consulta por código exacto, que sigue igual.
    search_detection = detect_material_search_request(payload.question)
    if search_detection.kind is not SearchRequestKind.NOT_REQUESTED:
        response.material_search = await _material_search(search_detection, material_search)
    detection = detect_exact_material_code(payload.question)
    if detection.kind is CodeDetectionKind.AMBIGUOUS:
        response.availability = AvailabilityBlock(
            status="ambiguous_code",
            message=(
                "Tu pregunta menciona más de un código de material. Consulto la disponibilidad "
                "de un solo código a la vez: pregunta por uno y lo consulto."
            ),
        )
    elif detection.kind is not CodeDetectionKind.NOT_APPLICABLE:
        assert detection.code is not None  # noqa: S101 - SINGLE siempre lleva código
        response.availability = await _live_availability(
            materials,
            detection.code,
            other_facts_available=bool(response.components or response.failure_modes),
        )
    # A05.2 mínimo: solo con el modo explícito. Las existencias siguen viniendo de Materiales:
    # si la pregunta trae un código exacto (bloque ``availability``), Phi no redacta, para que la
    # cantidad instalada de la BOM nunca pueda presentarse como existencias (ADR 0043 §6).
    if settings.assistant_generative_enabled and response.availability is None:
        await _generate_over_bom(
            response, payload.question, asset_record, knowledge, settings, container, request_id
        )
    return response


# ----------------------------------------------------------------------
# A05.2 mínimo: redacción con Phi sobre la BOM publicada (I01.3)
# ----------------------------------------------------------------------

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_MARKER_TEXT = re.compile(r"\[E\d+\]")
_REJECTING_WARNINGS = frozenset(
    {
        AnswerWarning.INVALID_CITATION,
        AnswerWarning.NO_CITATIONS,
        AnswerWarning.FIGURE_NOT_IN_CITATION,
        AnswerWarning.PLACEHOLDER_IN_ANSWER,
        AnswerWarning.MODEL_DECLARED_INSUFFICIENT,
    }
)
_GENERATION_DEGRADED = {
    GateOutcome.BUSY: (
        "busy",
        "Otra operación con modelo está en curso: la respuesta es la determinista.",
    ),
    GateOutcome.MEMORY_LOW: (
        "memory_low",
        "El nodo no tiene memoria suficiente para redactar con el modelo: respuesta determinista.",
    ),
    GateOutcome.TIMEOUT: (
        "generation_unavailable",
        "El modelo no respondió en el plazo: se muestra la respuesta determinista.",
    ),
    GateOutcome.FAILED: (
        "generation_unavailable",
        "El modelo no está disponible: se muestra la respuesta determinista.",
    ),
}


def _normalise_number(value: str) -> str:
    text = value.replace(",", ".")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def unsupported_numbers(text: str, cited_texts: Sequence[str]) -> tuple[str, ...]:
    """Números del texto generado que no aparecen en NINGÚN renglón citado.

    Cubre códigos SAP y cantidades: un código o una cantidad que el modelo inventa, o que
    copia de un renglón que no cita, no aparece aquí y la redacción se rechaza. Los
    marcadores ``[E#]`` no cuentan.
    """
    available = {_normalise_number(n) for t in cited_texts for n in _NUMBER.findall(t)}
    seen: list[str] = []
    for number in _NUMBER.findall(_MARKER_TEXT.sub(" ", text)):
        if _normalise_number(number) not in available and number not in seen:
            seen.append(number)
    return tuple(seen)


def _degrade(response: AskResponse, reason: str, detail: str) -> None:
    # La primera degradación (p. ej. documental) se conserva: la de la redacción no la tapa.
    if response.degradation is None:
        response.degradation = DegradationBlock(reason=reason, detail=detail)


async def _generate_over_bom(
    response: AskResponse,
    question: str,
    asset_record: TechnicalAssetRecord,
    knowledge: KnowledgeRepositoryPort,
    settings: Settings,
    container: Container,
    request_id: str | None,
) -> None:
    llm = container.llm
    if llm is None or not response.published:
        _degrade(response, "generation_unavailable", "Redacción con modelo no disponible.")
        return
    service = GroundedGenerationService(
        retrieval=BomEvidenceRetrieval(knowledge, asset_record),
        llm=llm,
        timeout_seconds=settings.assistant_generation_timeout_seconds,
        off_topic_drop_common=False,
    )
    scope = Scope(domain=asset_record.domain, equipment=asset_record.code)

    async def generate() -> GroundedAnswer:
        return await service.answer(question=question, scopes=[scope], request_id=request_id)

    gated = await container.intensive_gate.run(
        "generation",
        generate,
        timeout_seconds=settings.assistant_generation_timeout_seconds,
        request_id=request_id,
    )
    if gated.outcome is not GateOutcome.OK or gated.value is None:
        reason, detail = _GENERATION_DEGRADED.get(
            gated.outcome, _GENERATION_DEGRADED[GateOutcome.FAILED]
        )
        _degrade(response, reason, detail)
        return
    answer = gated.value
    if not answer.audit.llm_called or answer.status not in (
        AnswerStatus.ANSWERED,
        AnswerStatus.PARTIAL,
    ):
        _degrade(
            response, "generation_unavailable", "Sin redacción verificada: respuesta determinista."
        )
        return
    rejected = sorted({w.value for w in answer.warnings} & {w.value for w in _REJECTING_WARNINGS})
    cited = {c.marker for c in answer.citations}
    retrieval = BomEvidenceRetrieval(knowledge, asset_record)
    evidence = await retrieval.search(query=question, scopes=[scope], limit=_MAX_RESULTS)
    by_marker = {f"E{i}": item for i, item in enumerate(evidence.evidence, start=1)}
    cited_texts = [by_marker[m].provenance.chunk.content for m in cited if m in by_marker]
    invented = unsupported_numbers(answer.answer, cited_texts)
    if rejected or invented or not cited_texts:
        _logger.warning(
            "generation rejected",
            extra={"request_id": request_id, "warnings": rejected, "unsupported": len(invented)},
        )
        _degrade(
            response,
            "generation_rejected",
            "La redacción del modelo no superó la verificación (citas, códigos o cantidades): "
            "se muestra la respuesta determinista.",
        )
        return
    response.generation = GenerationBlock(
        text=answer.answer,
        model=answer.audit.model or "desconocido",
        status=answer.status.value,
        citations=[
            GenerationCitation(marker=c.marker, reference=c.reference or c.document_code)
            for c in answer.citations
        ],
    )
    response.is_generated = True
    response.answer_mode = "generativo_experimental"


async def _answer_from_published_knowledge(
    payload: AskRequest,
    asset_record: TechnicalAssetRecord,
    knowledge: KnowledgeRepositoryPort,
    settings: Settings,
) -> AskResponse:
    """La respuesta de siempre: búsqueda literal sobre el BOM y el AMEF publicados."""
    attachment_note = _validate_attachments(payload.attachments, settings)
    query = parse_query(payload.question)

    base = AskResponse(
        asset=asset_record.code,
        asset_name=asset_record.name,
        domain=asset_record.domain,
        published=False,
        message="",
        terms=list(query.terms),
        codes=list(query.codes),
        attachment_note=attachment_note,
    )

    published = await knowledge.get_published_version(asset_record.id)
    if published is None:
        base.message = (
            f"{asset_record.name} todavía no tiene un BOM publicado. No hay nada validado "
            "que consultar, así que no muestro nada. Un BOM sin revisar no es conocimiento."
        )
        return base

    version_label = f"la versión publicada {published.version_number} del BOM aprobado"
    base.published = True
    base.source = f"BOM de Ingeniería aprobado, versión {published.version_number}"

    if not query.is_searchable:
        base.message = (
            "No pude extraer ningún término buscable de tu pregunta. Escribe el nombre de "
            "un componente, un subsistema o un código de material; la búsqueda de este "
            "piloto es literal y necesita al menos una palabra concreta."
        )
        return base

    items = await knowledge.list_version_items(published.id)
    modes = await knowledge.list_failure_modes(published.id)

    component_matches = search(
        query,
        candidates_from(
            items,
            text_fields=(
                "component_name",
                "subsystem_name",
                "technical_description",
                "assembly_drawing",
                "drawing_reference",
                "position",
            ),
            code_field="sap_code",
        ),
        limit=_MAX_RESULTS,
    )
    failure_matches = search(
        query,
        candidates_from(
            modes,
            text_fields=(
                "failure_mode",
                "component_name",
                "subsystem_name",
                "effect",
                "cause",
                "action",
                "preventive_plan",
            ),
            code_field="sap_code",
        ),
        limit=_MAX_RESULTS,
    )

    base.components = [_component_evidence(match) for match in component_matches]
    base.failure_modes = [_failure_evidence(match) for match in failure_matches]
    base.message = _build_message(
        components=len(component_matches),
        failure_modes=len(failure_matches),
        terms=list(query.terms),
        codes=list(query.codes),
        version_label=version_label,
    )
    return base


# ---------------------------------------------------------------------
# Disponibilidad viva en Materiales
# ---------------------------------------------------------------------

_SESSION_REJECTED_MESSAGE = (
    "Materiales no aceptó tu sesión para esta consulta. Inicia sesión de nuevo. "
    "No es una ausencia de información."
)
_FORBIDDEN_MESSAGE = (
    "Materiales no autorizó esta consulta con tu sesión. No es una ausencia de información."
)
_REJECTED_MESSAGE = (
    "Materiales rechazó la sesión o el perfil no está activo allí. No se muestra ningún "
    "dato de inventario."
)
_CONTRACT_ERROR_MESSAGE = (
    "La respuesta de Materiales no cumple el contrato acordado, así que no la muestro. "
    "Es un fallo técnico, no una ausencia de información."
)

_STATUS_NAMES = {
    (CapabilityCallStatus.OK, CapabilityOutcome.MATCHED): "matched",
    (CapabilityCallStatus.OK, CapabilityOutcome.NOT_RETURNED): "not_returned",
    (CapabilityCallStatus.NO_ACTIVE_INVENTORY, None): "no_active_inventory",
    (CapabilityCallStatus.UNAVAILABLE, None): "unavailable",
}


async def _live_availability(
    materials: MaterialsPort, code: str, *, other_facts_available: bool
) -> AvailabilityBlock:
    """Consulta el código **tal cual** y traduce el resultado sin añadirle nada."""
    request = MaterialLookupRequest(
        contract_version=EXPECTED_MATERIALS_CONTRACT_VERSION, material_code=code
    )
    try:
        result = await materials.lookup_material_by_code(request)
        return _availability_from(
            materials, result, code, other_facts_available=other_facts_available
        )
    except (MaterialsContractViolationError, UncomposableOutcomeError):
        _logger.warning("materials response rejected", extra={"category": "contract"})
        return AvailabilityBlock(
            status="contract_error", message=_CONTRACT_ERROR_MESSAGE, requested_code=code
        )


def _availability_from(
    materials: MaterialsPort,
    result: MaterialsLookupResult,
    code: str,
    *,
    other_facts_available: bool,
) -> AvailabilityBlock:
    if result.call_status is CapabilityCallStatus.REJECTED:
        # Se resuelve antes de componer: no hay política de respuesta para esto.
        return AvailabilityBlock(status="rejected", message=_REJECTED_MESSAGE, requested_code=code)

    interpreted = interpret_inventory_lookup(
        result.as_capability_result(), other_facts_available=other_facts_available
    )
    block = AvailabilityBlock(
        status=_STATUS_NAMES[(result.call_status, result.outcome)],
        message=interpreted.message,
        requested_code=code,
        answer_status=interpreted.status.value,
        warnings=[warning.value for warning in interpreted.warnings],
    )

    if result.call_status is CapabilityCallStatus.UNAVAILABLE:
        failure = getattr(materials, "last_failure", None)
        if failure == "auth_401":
            block.message = _SESSION_REJECTED_MESSAGE
        elif failure == "forbidden":
            block.message = _FORBIDDEN_MESSAGE
        return block

    if result.coverage is not None and result.coverage.state is InventoryCoverageState.UNKNOWN:
        # Alcance desconocido: se dice, y no se disfraza de completo ni de incompleto.
        block.scope_note = UNBOUNDED_CLAIM_REFUSAL_MESSAGE

    if result.material is not None and result.attribution is not None:
        facts = result.material
        attribution = result.attribution
        block.material = MaterialFactsEvidence(
            code=facts.code,
            description=facts.descripcion,
            unit=facts.unidad,
            old_code=facts.material_antiguo,
            total_available=str(facts.total_disponible.value),
            total_committed=str(facts.total_comprometido.value),
            totals_rule=facts.total_disponible.rule_reference,
            marked_for_discontinuation=facts.dado_de_baja.value,
            locations=[
                StockLocationEvidence(
                    center=location.centro,
                    warehouse=location.almacen,
                    location=location.ubicacion,
                    scope=location.ambito,
                    available=str(location.disponible),
                    committed=str(location.comprometido),
                )
                for location in facts.stock_locations
            ],
        )
        block.provenance = AvailabilityProvenance(
            source=attribution.source,
            capability=attribution.capability,
            contract_version=attribution.contract_version,
            inventory_version=attribution.source_version.version_number,
            loaded_at=attribution.source_version.loaded_at.isoformat(),
            read_at=attribution.read_at.isoformat(),
            match_origin=attribution.match_origin.value,
            coverage_state=(
                result.coverage.state.value if result.coverage is not None else "unknown"
            ),
        )
    return block
