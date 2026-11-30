"""Controles deterministas sobre la pregunta, el contexto y la respuesta (R1.D, A04.1).

La verificación de citas (`grounding`) comprueba que cada marcador exista. No comprueba que
la respuesta trate de lo preguntado ni que sus cifras salgan de lo que cita. En PC1, con
Phi-4-mini, la evaluación real mostró las dos cosas:

- respuestas a preguntas sin evidencia con un dato real, bien citado, de otro tema;
- un código parecido descrito como si fuera el preguntado;
- cifras que no aparecen en la evidencia citada;
- un marcador de posición copiado del mensaje de sistema.

Un modelo de este tamaño no sigue esas reglas de forma fiable solo con el prompt, así que se
comprueban aquí, sin modelo, y el **servicio** decide el estado (ADR 0017: el estado lo
decide el servicio con hechos, no el modelo). Son reglas sobre texto, no sobre el dominio:
no conocen ningún equipo, código ni cifra del corpus.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence

from elsa.core.context_builder import BuiltContext
from elsa.core.query_signals import detect_signals

__all__ = [
    "figures_missing_from_citations",
    "has_placeholder",
    "missing_identifiers",
    "normalise_markers",
    "off_topic",
    "topic_terms",
]

# Marcadores agrupados que el modelo escribe a veces: «[E1, E2, E3]» o «[E1,E2]».
_GROUPED = re.compile(r"\[\s*(E\d+(?:\s*[,;]\s*E\d+)+)\s*\]")
# Marcadores de posición del tipo «<dato ...>» o «<FIN_...>»: nunca son contenido técnico.
_PLACEHOLDER = re.compile(r"<[^<>\n]{2,80}>")
# Cifra con unidad técnica. La unidad es la que hace de la cifra un dato verificable.
_FIGURE = re.compile(
    r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*"
    r"(n\s*[·.\-]?\s*m\b|nm\b|mm\b|cm\b|°\s*c\b|ºc\b|grados\b|horas\b|h\b|kw\b|hp\b|bar\b|psi\b|rpm\b|hz\b|%|kg\b|litros\b)",
    re.IGNORECASE,
)
_WORD = re.compile(r"[a-z0-9]+")
# Palabras que no indican tema en una pregunta técnica: interrogativos, verbos de relleno y
# conectores. Es vocabulario del idioma, no del corpus.
_STOPWORDS = frozenset(
    """
    cual cuales como cuando cuanto cuanta cuantos cuantas donde quien quienes porque para
    debo debe deben hacer hace hago tiene tienen lleva llevan sigo sigue seguir puede pueden
    esta este esto estos estas estan estar ser son fue sera hay cada entre sobre segun desde
    hasta tras antes despues luego tambien solo mismo misma otro otra otros otras todo toda
    todos todas algun alguna algunos algunas mucho mucha muy mas menos pero sino aunque
    usar usa usan sirve hacia dicho dicha bien
    what which when where does need with from that this have into about
    """.split()
)
# Un término de la pregunta que aparece en la mayoría del contexto no discrimina el tema
# (suele ser el nombre del equipo o del documento).
_COMMON_SHARE = 0.6


def normalise_markers(text: str) -> str:
    """«[E1, E2]» → «[E1][E2]», para que la verificación de citas los vea uno a uno."""

    def split(match: re.Match[str]) -> str:
        markers = re.split(r"\s*[,;]\s*", match.group(1))
        return "".join(f"[{m.strip()}]" for m in markers)

    return _GROUPED.sub(split, text)


def has_placeholder(text: str) -> bool:
    return _PLACEHOLDER.search(text) is not None


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def _number(value: str) -> str:
    """Forma canónica: coma o punto decimal y sin ceros finales («6,0» == «6»)."""
    text = value.replace(",", ".")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _numbers_in(text: str) -> set[str]:
    return {_number(n) for n in re.findall(r"\d+(?:[.,]\d+)?", text)}


def figures_missing_from_citations(answer: str, cited_texts: Iterable[str]) -> tuple[str, ...]:
    """Cifras con unidad de la respuesta que no aparecen en NINGUNA evidencia citada.

    Se compara el número (con coma o punto decimal), no la redacción: «45 N·m» frente a
    «45 Nm» es el mismo dato. Sin citas, toda cifra con unidad falta.
    """
    available: set[str] = set()
    for text in cited_texts:
        available |= _numbers_in(text)
    missing: list[str] = []
    for match in _FIGURE.finditer(answer):
        if _number(match.group(1)) not in available and match.group(0) not in missing:
            missing.append(match.group(0).strip())
    return tuple(missing)


def missing_identifiers(question: str, context: BuiltContext) -> tuple[str, ...]:
    """Identificadores de la pregunta que no aparecen literalmente en ningún pasaje del contexto."""
    corpus = " ".join(item.content for item in context.items).upper()
    return tuple(i for i in detect_signals(question).identifiers if i.upper() not in corpus)


def _matches(term: str, words: set[str]) -> bool:
    if len(term) < 6:
        return term in words
    stem = term[:6]
    return any(w.startswith(stem) for w in words)


def topic_terms(
    question: str,
    context_texts: Sequence[str],
    names: Iterable[str] = (),
    *,
    drop_common: bool = True,
) -> tuple[str, ...]:
    """Términos de la pregunta que pueden indicar su tema.

    Palabras de 4 letras o más, sin las del idioma (`_STOPWORDS`), sin identificadores
    (se comprueban aparte), sin las que nombran el equipo o el documento (`names`: título y
    códigos de la procedencia) y sin las que aparecen en la mayoría del contexto. Nombrar el
    equipo no dice de qué se pregunta.
    """
    identifiers = {_fold(i) for i in detect_signals(question).identifiers}
    named: set[str] = set()
    for name in names:
        named |= set(_WORD.findall(_fold(name)))
    words_per_item = [set(_WORD.findall(_fold(t))) for t in context_texts]
    terms: list[str] = []
    for word in _WORD.findall(_fold(question)):
        if (
            len(word) < 4
            or word in _STOPWORDS
            or word in identifiers
            or word in named
            or word.isdigit()
            or word in terms
        ):
            continue
        if drop_common and words_per_item:
            share = sum(_matches(word, w) for w in words_per_item) / len(words_per_item)
            if share >= _COMMON_SHARE and len(words_per_item) > 1:
                continue
        terms.append(word)
    return tuple(terms)


def off_topic(
    question: str,
    context: BuiltContext,
    *,
    drop_common: bool = True,
    head: int | None = None,
) -> bool:
    """Ningún pasaje del contexto comparte un término de tema con la pregunta.

    Se usa solo con evidencia débil. Si la pregunta no deja ningún término de tema (todo
    son palabras comunes), no se decide nada: devuelve False.

    ``drop_common=False`` (modo documental, A05.1): un término presente en la mayoría de los
    pasajes **sí** cuenta como tema. Allí indica que el conjunto trata de eso (p. ej.
    «lubrican» frente a pasajes de lubricación); los nombres del equipo y del documento ya se
    excluyen por la procedencia. La generación de A04.1 conserva el comportamiento original.

    ``head`` (I01.1): solo los ``head`` pasajes **mejor clasificados** cuentan para la
    coincidencia de tema. Con evidencia débil, que un término secundario de la pregunta
    aparezca en un pasaje lejano (p. ej. «tablero» en una advertencia de seguridad, puesto 4,
    ante «¿qué voltaje lleva el tablero?») no hace pertinente al conjunto. Los nombres del
    equipo y del documento se excluyen con todos los pasajes.
    """
    texts = [item.content for item in context.items]
    names: list[str] = []
    for item in context.items:
        document = item.evidence.provenance.document
        names += [document.title, document.code, document.asset_code or ""]
    terms = topic_terms(question, texts, names, drop_common=drop_common)
    if not terms:
        return False
    words = set()
    for text in texts if head is None else texts[:head]:
        words |= set(_WORD.findall(_fold(text)))
    return not any(_matches(t, words) for t in terms)
