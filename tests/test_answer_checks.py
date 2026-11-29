"""Controles deterministas de pertinencia, identificadores, cifras y forma (A04.1).

Los textos son genéricos e inventados para estas pruebas: no salen del corpus PR-100 ni del
benchmark, para no fijar el comportamiento a sus 15 preguntas.
"""

from collections.abc import Sequence

import pytest

from elsa.adapters.scripted_llm import ScriptedLLMAdapter
from elsa.core.answer_checks import (
    figures_missing_from_citations,
    has_placeholder,
    missing_identifiers,
    normalise_markers,
    off_topic,
)
from elsa.core.answers import AnswerStatus, AnswerWarning
from elsa.core.authorization import Scope
from elsa.core.context_builder import build_context
from elsa.ports.evidence import Channel, EvidenceSet, EvidenceStrength
from elsa.services.grounded_generation import GroundedGenerationService
from tests.fixtures_evidence import make_evidence, make_evidence_set, make_provenance

SCOPES = (Scope(domain="mantenimiento", equipment="asset-a"),)

VALVE = "La valvula de alivio VAL-310 se calibra a 6 bar y se revisa cada 200 horas."
BELT = "La correa del ventilador se tensa con una flecha de 12 mm a media distancia."
FILTER = "El filtro de aire del compresor se cambia cada 1000 horas o antes si hay polvo."


def weak_set(*contents: str) -> EvidenceSet:
    items = [
        make_evidence(make_provenance(chunk_id=f"c{i}", content=c), channels=(Channel.LEXICAL,))
        for i, c in enumerate(contents, start=1)
    ]
    return make_evidence_set(*items, strength=EvidenceStrength.WEAK)


def context_of(*contents: str):
    return build_context(weak_set(*contents))


# ---------------------------------------------------------------- funciones puras


def test_grouped_markers_are_split_one_bracket_each() -> None:
    assert normalise_markers("Dato [E1, E2, E3].") == "Dato [E1][E2][E3]."
    assert normalise_markers("Dato [E1,E4] y [E2].") == "Dato [E1][E4] y [E2]."
    assert normalise_markers("Sin cambios [E1].") == "Sin cambios [E1]."


def test_placeholders_are_detected_but_plain_text_is_not() -> None:
    assert has_placeholder("La tension es <dato tal como lo dice la evidencia> [E1].")
    assert has_placeholder("No se menciona. <FIN_SUFICIENTE>")
    assert not has_placeholder("La flecha es de 12 mm [E1].")


@pytest.mark.parametrize(
    ("answer", "missing"),
    [
        ("Se calibra a 6 bar [E1].", ()),
        ("Se revisa cada 200 horas [E1].", ()),
        ("Se calibra a 6,0 bar [E1].", ()),
        ("Se calibra a 8 bar [E1].", ("8 bar",)),
        ("Tiene una potencia de 15 kW [E1].", ("15 kW",)),
        ("Paso 1. Retirar la tapa [E1].", ()),
    ],
)
def test_figures_must_appear_in_the_cited_evidence(answer: str, missing: tuple[str, ...]) -> None:
    assert figures_missing_from_citations(answer, [VALVE]) == missing


def test_a_figure_from_a_passage_that_was_not_cited_still_counts_as_missing() -> None:
    assert figures_missing_from_citations("La flecha es de 12 mm [E1].", [VALVE]) == ("12 mm",)


def test_an_identifier_absent_from_every_passage_is_reported() -> None:
    context = context_of(VALVE, BELT)
    assert missing_identifiers("¿Que es la VAL-310?", context) == ()
    assert missing_identifiers("¿Que es la VAL-311?", context) == ("VAL-311",)


def test_off_topic_when_no_passage_shares_a_topic_term() -> None:
    context = context_of(VALVE, BELT, FILTER)
    assert off_topic("¿Que presion de inflado llevan los neumaticos?", context)
    assert not off_topic("¿Cada cuanto se cambia el filtro de aire?", context)
    assert not off_topic("¿Como se tensa la correa?", context)


def test_a_term_present_in_most_passages_does_not_count_as_topic() -> None:
    # «compresor» aparece en casi todo: no indica de qué trata la pregunta.
    context = context_of(
        "El compresor lleva aceite mineral en el carter.",
        "El compresor se purga a diario.",
        "El compresor tiene una valvula de alivio.",
    )
    assert off_topic("¿Que tension tiene la correa del compresor?", context)


def test_a_question_without_topic_terms_is_not_decided_here() -> None:
    assert not off_topic("¿Cual es?", context_of(VALVE))


# ---------------------------------------------------------------- servicio


class StubRetrieval:
    def __init__(self, result: EvidenceSet) -> None:
        self._result = result

    async def search(self, *, query: str, scopes: Sequence[Scope], limit: int = 10) -> EvidenceSet:
        return self._result


def service(result: EvidenceSet, llm: ScriptedLLMAdapter) -> GroundedGenerationService:
    return GroundedGenerationService(retrieval=StubRetrieval(result), llm=llm)  # type: ignore[arg-type]


@pytest.mark.anyio
async def test_an_unknown_identifier_abstains_without_calling_the_model() -> None:
    llm = ScriptedLLMAdapter("La VAL-311 se calibra a 6 bar [E1].")
    answer = await service(weak_set(VALVE), llm).answer(
        question="¿Que es la VAL-311?", scopes=SCOPES
    )
    assert answer.status is AnswerStatus.NO_EVIDENCE
    assert AnswerWarning.IDENTIFIER_NOT_IN_EVIDENCE in answer.warnings
    assert answer.audit.llm_called is False
    assert answer.citations == ()


@pytest.mark.anyio
async def test_weak_off_topic_evidence_abstains_without_calling_the_model() -> None:
    llm = ScriptedLLMAdapter("La valvula se calibra a 6 bar [E1].")
    answer = await service(weak_set(VALVE, BELT), llm).answer(
        question="¿Que presion de inflado llevan los neumaticos?", scopes=SCOPES
    )
    assert answer.status is AnswerStatus.NO_EVIDENCE
    assert AnswerWarning.OFF_TOPIC_EVIDENCE in answer.warnings
    assert answer.audit.llm_called is False


@pytest.mark.anyio
async def test_a_figure_not_in_the_citation_downgrades_to_partial() -> None:
    llm = ScriptedLLMAdapter("La valvula de alivio se calibra a 9 bar [E1].")
    answer = await service(weak_set(VALVE), llm).answer(
        question="¿A cuanto se calibra la valvula de alivio?", scopes=SCOPES
    )
    assert answer.status is AnswerStatus.PARTIAL
    assert AnswerWarning.FIGURE_NOT_IN_CITATION in answer.warnings


@pytest.mark.anyio
async def test_grouped_markers_are_resolved_as_real_citations() -> None:
    llm = ScriptedLLMAdapter(
        "La valvula de alivio se calibra a 6 bar y la flecha es de 12 mm [E1, E2]."
    )
    answer = await service(weak_set(VALVE, BELT), llm).answer(
        question="¿Como se ajustan la valvula de alivio y la correa?", scopes=SCOPES
    )
    assert [c.marker for c in answer.citations] == ["E1", "E2"]
    assert answer.status is AnswerStatus.ANSWERED
    assert AnswerWarning.FIGURE_NOT_IN_CITATION not in answer.warnings


@pytest.mark.anyio
async def test_a_copied_placeholder_is_never_answered() -> None:
    llm = ScriptedLLMAdapter("La valvula de alivio se revisa <dato de la evidencia> [E1].")
    answer = await service(weak_set(VALVE), llm).answer(
        question="¿Cada cuanto se revisa la valvula de alivio?", scopes=SCOPES
    )
    assert answer.status is AnswerStatus.PARTIAL
    assert AnswerWarning.PLACEHOLDER_IN_ANSWER in answer.warnings


@pytest.mark.anyio
async def test_a_correct_on_topic_answer_is_still_answered() -> None:
    llm = ScriptedLLMAdapter("Se calibra a 6 bar [E1] y se revisa cada 200 horas [E1].")
    answer = await service(weak_set(VALVE, BELT, FILTER), llm).answer(
        question="¿A cuanto se calibra la valvula de alivio y cada cuanto se revisa?", scopes=SCOPES
    )
    assert answer.status is AnswerStatus.ANSWERED
    assert answer.audit.llm_called is True


def test_documental_mode_counts_a_term_shared_by_most_passages() -> None:
    # A05.1: en el modo documental un término presente en casi todos los pasajes indica que el
    # conjunto trata del tema. La generación (A04.1) mantiene el criterio original.
    context = context_of(
        "Los cojinetes se lubrican con grasa cada 300 horas.",
        "Tabla de lubricacion: cojinete principal y cojinete auxiliar.",
        "El exceso de grasa calienta el cojinete.",
    )
    question = "¿Con qué frecuencia se lubrican los cojinetes?"
    assert not off_topic(question, context, drop_common=False)
    assert off_topic("¿Qué voltaje lleva el tablero?", context, drop_common=False)
