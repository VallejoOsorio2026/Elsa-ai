"""Veredicto de la ventana U2 (I01.2): nunca SATISFACTORIA con controles omitidos."""

import json
from pathlib import Path

import pytest

from elsa.pc1.u2_verdict import (
    U2Inputs,
    VerdictName,
    decide,
    inputs_from_summary,
    main,
    restoration_ok,
)

CHECKS = ("R-a", "R-b", "R-c", "R-d", "R-e")


def run(checks: dict[str, str] | None = None, **overrides: object) -> tuple[VerdictName, int]:
    values: dict[str, object] = {
        "checks": checks if checks is not None else dict.fromkeys(CHECKS, "PASS"),
        "startup_ok": True,
        "access_ok": True,
        "ram_stop": False,
        "stopped_ok": True,
        "restoration_ok": True,
        "node_registered_ok": True,
        "no_account_rejected_ok": True,
    }
    values.update(overrides)
    verdict = decide(U2Inputs(**values), CHECKS)  # type: ignore[arg-type]
    return verdict.name, verdict.exit_code


def test_five_passed_is_the_only_satisfactory_case() -> None:
    assert run() == (VerdictName.SATISFACTORIA, 0)


def test_five_omitted_is_never_satisfactory() -> None:
    # El caso real del 29/11/2026: el ejecutor anterior lo declaró SATISFACTORIA.
    assert run(dict.fromkeys(CHECKS, "OMITIDO")) == (VerdictName.INCOMPLETA, 2)


def test_one_failed_and_four_passed_is_unsatisfactory() -> None:
    checks = dict.fromkeys(CHECKS, "PASS") | {"R-b": "FAIL"}
    assert run(checks) == (VerdictName.INSATISFACTORIA, 3)


def test_one_omitted_and_four_passed_is_incomplete() -> None:
    checks = dict.fromkeys(CHECKS, "PASS") | {"R-e": "OMITIDO"}
    assert run(checks) == (VerdictName.INCOMPLETA, 2)


def test_a_missing_check_counts_as_not_evaluated() -> None:
    checks = {c: "PASS" for c in CHECKS[:4]}
    assert run(checks) == (VerdictName.INCOMPLETA, 2)


def test_a_failed_login_blocks_the_window() -> None:
    assert run(dict.fromkeys(CHECKS, "BLOQUEADO"), access_ok=False) == (VerdictName.BLOQUEADA, 2)


def test_a_failed_startup_blocks_the_window() -> None:
    assert run(dict.fromkeys(CHECKS, "BLOQUEADO"), startup_ok=False) == (VerdictName.BLOQUEADA, 2)


def test_a_failed_restoration_is_never_hidden_by_good_results() -> None:
    name, code = run(restoration_ok=False)
    assert (name, code) == (VerdictName.INSATISFACTORIA, 3)
    # ...ni por un bloqueo, que es menos grave.
    assert run(access_ok=False, restoration_ok=False)[0] is VerdictName.INSATISFACTORIA


def test_an_unverified_restoration_is_incomplete() -> None:
    assert run(restoration_ok=None) == (VerdictName.INCOMPLETA, 2)


def test_a_ram_stop_is_unsatisfactory() -> None:
    assert run(dict.fromkeys(CHECKS, "DETENIDO"), ram_stop=True) == (VerdictName.INSATISFACTORIA, 3)


def test_a_timed_out_or_interrupted_window_is_not_satisfactory() -> None:
    # Plazo vencido o interrupción: comprobaciones sin resultado y nada verificado después.
    assert run({}, stopped_ok=None, restoration_ok=None)[0] is VerdictName.INCOMPLETA


def test_the_node_must_be_stopped_at_the_end() -> None:
    assert run(stopped_ok=False)[0] is VerdictName.INSATISFACTORIA


@pytest.mark.parametrize(
    ("summary", "expected"),
    [
        ({}, 2),
        (
            {
                "checks": [{"id": c, "result": "PASS"} for c in CHECKS],
                "required_checks": list(CHECKS),
                "startup_ok": True,
                "access_ok": True,
                "stopped_ok": True,
                "node_registered_ok": True,
                "no_account_rejected_ok": True,
                "restore": {"ready": 200, "auth_fake": True, "register": 404},
            },
            0,
        ),
        (
            {
                "checks": [{"id": c, "result": "PASS"} for c in CHECKS],
                "required_checks": list(CHECKS),
                "startup_ok": "true",
                "access_ok": True,
                "stopped_ok": True,
                "node_registered_ok": True,
                "no_account_rejected_ok": True,
                "restore": {"ready": 200, "auth_fake": True, "register": 404},
            },
            2,
        ),
    ],
)
def test_the_cli_reads_the_summary_and_exits_with_the_verdict(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], summary: dict[str, object], expected: int
) -> None:
    path = tmp_path / "summary.json"
    path.write_text(json.dumps(summary), encoding="utf-8")
    assert main([str(path)]) == expected
    printed = json.loads(capsys.readouterr().out)
    assert printed["exit_code"] == expected


def test_a_non_boolean_flag_is_never_read_as_approved() -> None:
    inputs, _ = inputs_from_summary({"access_ok": "yes", "restoration_ok": 1})
    assert inputs.access_ok is None and inputs.restoration_ok is None


# ---------------------------------------------------------------- ajustes de revisión del PR #74


@pytest.mark.parametrize(
    ("observed", "expected"),
    [
        ({"ready": 200, "auth_fake": True, "register": 404}, True),
        (
            {"ready": 200, "auth_fake": True, "register": 500},
            False,
        ),  # el relay sigue montado y falla
        ({"ready": 200, "auth_fake": True, "register": -1}, False),  # fallo de conexión
        ({"ready": 200, "auth_fake": True, "register": 401}, False),  # el relay sigue activo
        ({"ready": 200, "auth_fake": False, "register": 404}, False),  # identidad real aún activa
        ({"ready": 503, "auth_fake": True, "register": 404}, False),
        ({"ready": 200, "auth_fake": "true", "register": 404}, None),  # mal formado: sin verificar
        (None, None),
    ],
)
def test_restoration_requires_an_exact_404_on_node_registration(
    observed: object, expected: bool | None
) -> None:
    assert restoration_ok(observed) is expected


def test_a_500_on_node_registration_makes_the_window_unsatisfactory() -> None:
    summary = {
        "required_checks": list(CHECKS),
        "checks": [{"id": c, "result": "PASS"} for c in CHECKS],
        "startup_ok": True,
        "node_registered_ok": True,
        "access_ok": True,
        "no_account_rejected_ok": True,
        "stopped_ok": True,
        "restoration_ok": True,  # el booleano del script no cuenta: decide lo observado
        "restore": {"ready": 200, "auth_fake": True, "register": 500},
    }
    inputs, required = inputs_from_summary(summary)
    assert decide(inputs, required).name is VerdictName.INSATISFACTORIA


def test_a_node_that_never_registered_blocks_the_window() -> None:
    blocked = dict.fromkeys(CHECKS, "BLOQUEADO")
    assert run(blocked, node_registered_ok=False) == (VerdictName.BLOQUEADA, 2)
    assert run(node_registered_ok=None) == (VerdictName.INCOMPLETA, 2)


def test_a_user_without_an_elsa_account_must_be_rejected() -> None:
    assert run(no_account_rejected_ok=False) == (VerdictName.INSATISFACTORIA, 3)
    assert run(no_account_rejected_ok=None) == (VerdictName.INCOMPLETA, 2)


def test_an_interrupted_window_with_restore_pending_is_never_satisfactory() -> None:
    # Ctrl+C, plazo o gates fallidos tras pedir el cambio en Render: sin observación de la
    # restauración, aunque todo lo demás estuviera aprobado.
    summary = {
        "required_checks": list(CHECKS),
        "checks": [{"id": c, "result": "PASS"} for c in CHECKS],
        "startup_ok": True,
        "node_registered_ok": True,
        "access_ok": True,
        "no_account_rejected_ok": True,
        "stopped_ok": True,
        "restore_pending": True,
        "restore": None,
    }
    inputs, required = inputs_from_summary(summary)
    verdict = decide(inputs, required)
    assert verdict.name is VerdictName.INCOMPLETA
    assert "restauracion de Render sin verificar" in verdict.reasons
