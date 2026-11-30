"""Veredicto de una ventana U2 de acceso remoto (I01.2).

El ejecutor ``scripts/u2/run-u2-pc1.ps1`` recoge los resultados y delega aquí la decisión,
para que la regla esté versionada y probada. Motivo: el 29/11/2026 el ejecutor declaró
``SATISFACTORIA`` una ventana con las cinco comprobaciones funcionales ``OMITIDAS``, porque
solo contaba los fallos explícitos.

Regla, de más grave a menos:

1. ``INSATISFACTORIA`` (exit 3): un control obligatorio falló. Incluye una restauración de
   Render fallida —que nunca queda oculta por el resultado funcional— y la parada por RAM.
2. ``BLOQUEADA`` (exit 2): no se pudo llegar a evaluar lo funcional (arranque fallido o
   acceso remoto denegado).
3. ``INCOMPLETA`` (exit 2): falta algún control obligatorio (omitido, detenido o sin
   evaluar, incluida una restauración sin verificar).
4. ``SATISFACTORIA`` (exit 0): todos los controles obligatorios aprobados, incluidos el
   acceso, los funcionales, la detención y la restauración.

Solo ``SATISFACTORIA`` produce un código de salida exitoso.

Uso: ``python -m elsa.pc1.u2_verdict summary.json`` → imprime el veredicto en JSON y sale con
su código.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

__all__ = ["U2Inputs", "Verdict", "VerdictName", "decide", "main"]


class VerdictName(StrEnum):
    SATISFACTORIA = "SATISFACTORIA"
    INSATISFACTORIA = "INSATISFACTORIA"
    BLOQUEADA = "BLOQUEADA"
    INCOMPLETA = "INCOMPLETA"


EXIT_CODES = {
    VerdictName.SATISFACTORIA: 0,
    VerdictName.INSATISFACTORIA: 3,
    VerdictName.BLOQUEADA: 2,
    VerdictName.INCOMPLETA: 2,
}

PASS = "PASS"
FAIL = "FAIL"


@dataclass(frozen=True)
class U2Inputs:
    """Lo que el ejecutor sabe al final de la ventana. ``None`` = no evaluado."""

    checks: Mapping[str, str] = field(default_factory=dict)
    """Comprobaciones funcionales obligatorias (R-a…R-e): ``PASS``, ``FAIL``, ``OMITIDO``,
    ``DETENIDO`` o ``BLOQUEADO``."""
    startup_ok: bool | None = None
    access_ok: bool | None = None
    ram_stop: bool = False
    stopped_ok: bool | None = None
    """El Modo ELSA quedó detenido al final."""
    restoration_ok: bool | None = None


@dataclass(frozen=True)
class Verdict:
    name: VerdictName
    reasons: tuple[str, ...]

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.name]


def decide(inputs: U2Inputs, required_checks: Iterable[str] = ()) -> Verdict:
    failures: list[str] = []
    blocked: list[str] = []
    missing: list[str] = []

    if inputs.restoration_ok is False:
        failures.append("restauracion de Render fallida")
    elif inputs.restoration_ok is None:
        missing.append("restauracion de Render sin verificar")
    if inputs.ram_stop:
        failures.append("parada por RAM por debajo del margen")
    if inputs.stopped_ok is False:
        failures.append("el Modo ELSA no quedo detenido")
    elif inputs.stopped_ok is None:
        missing.append("detencion del Modo ELSA sin verificar")
    if inputs.startup_ok is False:
        blocked.append("ELSA local no arranco")
    elif inputs.startup_ok is None:
        missing.append("arranque sin evaluar")
    if inputs.access_ok is False:
        blocked.append("acceso remoto denegado")
    elif inputs.access_ok is None:
        missing.append("acceso remoto sin evaluar")

    expected = list(required_checks) or list(inputs.checks)
    if not expected:
        missing.append("sin comprobaciones funcionales")
    for check in expected:
        result = inputs.checks.get(check)
        if result == FAIL:
            failures.append(f"{check}: FAIL")
        elif result != PASS:
            missing.append(f"{check}: {result or 'SIN RESULTADO'}")

    if failures:
        return Verdict(VerdictName.INSATISFACTORIA, tuple(failures + blocked + missing))
    if blocked:
        return Verdict(VerdictName.BLOQUEADA, tuple(blocked + missing))
    if missing:
        return Verdict(VerdictName.INCOMPLETA, tuple(missing))
    return Verdict(VerdictName.SATISFACTORIA, ())


def _optional_bool(data: Mapping[str, Any], key: str) -> bool | None:
    value = data.get(key)
    return value if isinstance(value, bool) else None


def inputs_from_summary(summary: Mapping[str, Any]) -> tuple[U2Inputs, list[str]]:
    """Lee el ``summary.json`` del ejecutor. Lo que falta o no es booleano cuenta como no
    evaluado: nunca como aprobado."""
    raw_checks = summary.get("checks") or []
    checks = {
        str(item.get("id")): str(item.get("result"))
        for item in raw_checks
        if isinstance(item, Mapping) and item.get("id")
    }
    required = summary.get("required_checks")
    required_list = [str(c) for c in required] if isinstance(required, list) else list(checks)
    return (
        U2Inputs(
            checks=checks,
            startup_ok=_optional_bool(summary, "startup_ok"),
            access_ok=_optional_bool(summary, "access_ok"),
            ram_stop=summary.get("ram_stop") is True,
            stopped_ok=_optional_bool(summary, "stopped_ok"),
            restoration_ok=_optional_bool(summary, "restoration_ok"),
        ),
        required_list,
    )


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("uso: python -m elsa.pc1.u2_verdict summary.json", file=sys.stderr)
        return 2
    summary = json.loads(Path(args[0]).read_text(encoding="utf-8-sig"))
    inputs, required = inputs_from_summary(summary)
    verdict = decide(inputs, required)
    print(
        json.dumps(
            {
                "verdict": verdict.name.value,
                "exit_code": verdict.exit_code,
                "reasons": verdict.reasons,
            },
            ensure_ascii=True,
        )
    )
    return verdict.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
