"""Compuerta de una sola operación intensiva (A05.3): sin cola, margen de memoria y plazo
que no libera la plaza mientras la operación sigue consumiendo recursos."""

import asyncio
import threading
import time
from typing import Any

import pytest

from elsa.core.intensive_gate import GateOutcome, IntensiveGate

pytestmark = pytest.mark.anyio


def gate(free: int | None = 4096, margin: int = 1024) -> IntensiveGate:
    return IntensiveGate(free_mb=lambda: free, min_free_mb=margin)


async def test_a_finished_operation_returns_its_value_and_frees_the_gate() -> None:
    g = gate()

    async def op() -> str:
        return "ok"

    result = await g.run("op", op, timeout_seconds=1)
    assert result.outcome is GateOutcome.OK
    assert result.value == "ok"
    await asyncio.sleep(0)
    assert not g.busy


async def test_a_second_operation_is_rejected_at_once_without_a_queue() -> None:
    g = gate()
    release = asyncio.Event()
    calls: list[str] = []

    async def slow() -> str:
        calls.append("slow")
        await release.wait()
        return "first"

    async def other() -> str:
        calls.append("other")
        return "second"

    first = asyncio.create_task(g.run("slow", slow, timeout_seconds=5))
    await asyncio.sleep(0.01)
    started = time.monotonic()
    second = await g.run("other", other, timeout_seconds=5)
    assert second.outcome is GateOutcome.BUSY
    assert time.monotonic() - started < 0.05, "busy es inmediato: no espera turno"
    assert calls == ["slow"], "la operación rechazada no se ejecuta"
    release.set()
    assert (await first).value == "first"


async def test_memory_below_the_operating_margin_does_not_start() -> None:
    called = False

    async def op() -> None:
        nonlocal called
        called = True

    result = await gate(free=900, margin=1024).run("op", op, timeout_seconds=1)
    assert result.outcome is GateOutcome.MEMORY_LOW
    assert result.free_mb == 900
    assert not called


async def test_unreadable_memory_is_treated_as_unsafe() -> None:
    async def op() -> None:
        return None

    result = await gate(free=None).run("op", op, timeout_seconds=1)
    assert result.outcome is GateOutcome.MEMORY_LOW


def test_the_operating_margin_cannot_be_switched_off() -> None:
    with pytest.raises(ValueError, match="greater than zero"):
        gate(margin=0)


async def test_a_timeout_answers_at_once_but_keeps_the_gate_until_the_work_ends() -> None:
    g = gate()
    finished = threading.Event()

    def blocking_work() -> str:
        # Como el cálculo de embeddings: un hilo que la cancelación no detiene.
        time.sleep(0.3)
        finished.set()
        return "late"

    async def op() -> str:
        return await asyncio.to_thread(blocking_work)

    started = time.monotonic()
    result = await g.run("op", op, timeout_seconds=0.05)
    assert result.outcome is GateOutcome.TIMEOUT
    assert time.monotonic() - started < 0.2
    assert g.busy, "la plaza sigue ocupada: el hilo aún trabaja"

    async def other() -> str:
        return "no"

    assert (await g.run("other", other, timeout_seconds=1)).outcome is GateOutcome.BUSY
    for _ in range(100):
        if not g.busy:
            break
        await asyncio.sleep(0.02)
    assert finished.is_set()
    assert not g.busy, "se libera cuando el trabajo termina de verdad"
    assert (await g.run("other", other, timeout_seconds=1)).outcome is GateOutcome.OK


async def test_a_failing_operation_frees_the_gate_and_reports_the_type_only() -> None:
    g = gate()

    async def op() -> None:
        raise RuntimeError("secret detail")

    result = await g.run("op", op, timeout_seconds=1)
    assert result.outcome is GateOutcome.FAILED
    assert result.error_type == "RuntimeError"
    await asyncio.sleep(0)
    assert not g.busy


async def test_a_late_failure_after_a_timeout_is_collected_and_frees_the_gate() -> None:
    g = gate()

    async def op() -> None:
        await asyncio.sleep(0.1)
        raise RuntimeError("late")

    assert (await g.run("op", op, timeout_seconds=0.01)).outcome is GateOutcome.TIMEOUT
    await asyncio.sleep(0.2)
    assert not g.busy


# ---------------------------------------------------------------- configuración


def test_defaults_keep_the_timeouts_and_separate_the_memory_thresholds() -> None:
    from tests.conftest import make_test_settings

    s = make_test_settings()
    assert s.assistant_documents_timeout_seconds == 10.0
    assert s.assistant_generation_timeout_seconds == 45.0
    assert s.assistant_semantic_min_free_mb == 5120, "umbral de arranque intacto"
    assert s.assistant_operation_min_free_mb == 1024, "margen de operación, aparte"


@pytest.mark.parametrize(
    "overrides",
    [
        {"assistant_operation_min_free_mb": 0},
        {"assistant_generation_timeout_seconds": 0},
        {"assistant_generation_timeout_seconds": 200.0, "llm_timeout_seconds": 120.0},
    ],
)
def test_unsafe_values_are_refused(overrides: dict[str, Any]) -> None:
    from tests.conftest import make_test_settings

    with pytest.raises(ValueError):
        make_test_settings(**overrides)
