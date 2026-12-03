"""Evidencia de la BOM publicada para la generación con modelo (A05.2 mínimo, I01.3).

``GroundedGenerationService`` trabaja sobre :class:`~elsa.ports.evidence.EvidenceSet`, que se
diseñó para pasajes documentales. Los componentes de un equipo —y sus códigos SAP y cantidades
instaladas— viven en la **BOM de Ingeniería publicada**, que es dato estructurado. Este
adaptador de solo lectura convierte los renglones que encuentra la búsqueda literal existente
(exacta por código y léxica por términos) en elementos de evidencia, **conservando la
procedencia**: activo, versión publicada de la BOM y renglón de origen.

Garantías:

- **Autorización antes de recuperar.** Se construye con el activo que ``resolve_asset`` ya
  autorizó, y ``search`` exige que ese alcance esté entre los recibidos. No amplía alcances.
- **Solo lo publicado.** Sin versión publicada no hay evidencia.
- **Texto canónico.** Cada renglón se presenta con etiquetas fijas («Código SAP», «Cantidad
  instalada según BOM»…). La cantidad es la **instalada**, nunca existencias: el inventario lo da
  Materiales, fuera del modelo.
- Sin modelo, sin red y sin escritura.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime

from elsa.core.authorization import Scope
from elsa.core.retrieval import Match, candidates_from, parse_query, search
from elsa.documents.model import ChunkKind
from elsa.ports.documents import (
    ChunkProvenance,
    DocumentChunkRecord,
    DocumentRecord,
    DocumentSourceKind,
    DocumentVersionRecord,
    DocumentVersionState,
)
from elsa.ports.evidence import Channel, ChannelHit, Evidence, EvidenceSet, EvidenceStrength
from elsa.ports.knowledge import BomItemRecord, KnowledgeRepositoryPort, TechnicalAssetRecord

__all__ = ["BOM_DOCUMENT_TITLE", "BomEvidenceRetrieval", "bom_row_text"]

BOM_DOCUMENT_TITLE = "BOM de Ingeniería publicada"
_TEXT_FIELDS = (
    "component_name",
    "subsystem_name",
    "technical_description",
    "model_reference",
    "position",
)
_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)


def bom_row_text(item: BomItemRecord) -> str:
    """El renglón como texto con etiquetas fijas. Solo datos del renglón, tal cual."""
    parts = [
        ("Componente", item.component_name),
        ("Código SAP", item.sap_code),
        ("Descripción técnica", item.technical_description),
        ("Referencia de modelo", item.model_reference),
        ("Subsistema", item.subsystem_name),
        ("Posición", item.position),
        (
            "Cantidad instalada según BOM",
            None if item.quantity is None else f"{item.quantity} {item.unit or ''}".strip(),
        ),
    ]
    lines = [f"{label}: {value}" for label, value in parts if value not in (None, "")]
    lines.append(f"Renglón de origen en la BOM: {item.source_row}")
    return "\n".join(lines)


class BomEvidenceRetrieval:
    """``EvidenceRetrievalPort`` sobre la BOM publicada de **un** activo ya autorizado."""

    def __init__(self, knowledge: KnowledgeRepositoryPort, asset: TechnicalAssetRecord) -> None:
        self._knowledge = knowledge
        self._asset = asset

    async def search(self, *, query: str, scopes: Sequence[Scope], limit: int = 10) -> EvidenceSet:
        allowed = Scope(domain=self._asset.domain, equipment=self._asset.code)
        if allowed not in scopes:
            # Defensa en profundidad: quien llama ya autorizó este alcance y no otro.
            return _empty()
        published = await self._knowledge.get_published_version(self._asset.id)
        parsed = parse_query(query)
        if published is None or not parsed.is_searchable:
            return _empty()
        items = await self._knowledge.list_version_items(published.id)
        matches = search(
            parsed,
            candidates_from(items, text_fields=_TEXT_FIELDS, code_field="sap_code"),
            limit=limit,
        )
        evidence = tuple(
            self._evidence(match, rank, published.id, published.version_number)
            for rank, match in enumerate(matches, start=1)
        )
        exact = any(match.matched_code for match in matches)
        strength = (
            EvidenceStrength.SUFFICIENT
            if exact
            else (EvidenceStrength.WEAK if evidence else EvidenceStrength.NONE)
        )
        return EvidenceSet(
            evidence=evidence,
            strength=strength,
            channels_queried=(Channel.EXACT, Channel.LEXICAL),
            identifiers_detected=parsed.codes,
        )

    def _evidence(
        self, match: Match[BomItemRecord], rank: int, version_id: str, version_number: int
    ) -> Evidence:
        item = match.payload
        text = bom_row_text(item)
        document = DocumentRecord(
            id=f"bom-{self._asset.id}",
            domain=self._asset.domain,
            code=f"BOM-{self._asset.code}",
            title=BOM_DOCUMENT_TITLE,
            source_kind=DocumentSourceKind.TECHNICAL_NOTE,
            asset_id=self._asset.id,
            asset_code=self._asset.code,
            language="es",
        )
        version = DocumentVersionRecord(
            id=version_id,
            document_id=document.id,
            run_id=version_id,
            source_artifact_id=version_id,
            version_number=version_number,
            state=DocumentVersionState.PUBLISHED,
            content_sha256="0" * 64,
            structure_sha256="0" * 64,
            chunking_profile="bom-row-v1",
            chunking_parameters={},
            extractor="published-bom",
            extractor_version="1",
            created_at=_EPOCH,
        )
        chunk = DocumentChunkRecord(
            id=f"bom-row-{item.id}",
            version_id=version_id,
            ordinal=item.source_row,
            structural_key=f"row#{item.source_row:05d}",
            content=text,
            content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            kind=ChunkKind.TABLE,
            section_title=item.subsystem_name,
            char_length=len(text),
        )
        channel = Channel.EXACT if match.matched_code else Channel.LEXICAL
        return Evidence(
            provenance=ChunkProvenance(
                chunk=chunk,
                document=document,
                version=version,
                section=None,
                source_sha256="0" * 64,
                source_storage_key=f"bom/{self._asset.code}/v{version_number}",
            ),
            hits=(ChannelHit(channel=channel, rank=rank, score=match.score),),
            fused_score=match.score,
            rank=rank,
        )


def _empty() -> EvidenceSet:
    return EvidenceSet(
        evidence=(),
        strength=EvidenceStrength.NONE,
        channels_queried=(Channel.EXACT, Channel.LEXICAL),
        identifiers_detected=(),
    )
