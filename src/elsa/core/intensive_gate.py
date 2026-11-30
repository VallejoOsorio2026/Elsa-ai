"""Una sola operación intensiva a la vez, con margen de memoria y plazo (A05.3).

Una operación es «intensiva» cuando usa un modelo residente: la recuperación con el canal
semántico (BGE-M3) y, desde A05.2, la generación. En PC1 dos de ellas a la vez compiten por la
misma RAM y la misma CPU, así que la compuerta admite **una** y rechaza el resto **al
instante** con ``BUSY``: no hay cola de espera.

Reglas:

- **Margen de operación, distinto del umbral de arranque.** Antes de empezar se comprueba que
  la RAM disponible sea al menos ``min_free_mb``. Ese margen no es el umbral para *cargar* un
  modelo (5120 MB, ``assistant_semantic_min_free_mb``): el modelo ya está cargado y solo se
  exige que quede memoria para trabajar. Si no se puede leer la RAM, no se empieza.
- **El plazo no libera la compuerta.** Si el plazo vence, quien llama recibe ``TIMEOUT`` al
  momento, pero la operación **no se cancela** y la compuerta sigue ocupada hasta que termine
  de verdad. Cancelar la tarea no detendría el hilo que calcula los embeddings ni la consulta
  ya enviada: liberar entonces admitiría una segunda operación con la primera aún consumiendo
  recursos. Cada adaptador acota su propia duración (``command_timeout`` de PostgreSQL, plazo
  HTTP del LLM).
- Nunca lanza: devuelve el resultado o la causa, y quien llama lo declara (regla 9).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

_logger = logging.getLogger("elsa.core.intensive_gate")


class GateOutcome(StrEnum):
    OK = "ok"
    BUSY = "busy"
    MEMORY_LOW = "memory_low"
    TIMEOUT = "timeout"
    FAILED = "failed"


@dataclass(frozen=True)
class GateResult[T]:
    outcome: GateOutcome
    value: T | None = None
    free_mb: int | None = None
    error_type: str | None = None


class IntensiveGate:
    """Compuerta de una plaza. Vive en el contenedor: una por proceso."""

    def __init__(self, *, free_mb: Callable[[], int | None], min_free_mb: int) -> None:
        if min_free_mb <= 0:
            raise ValueError("the operating memory margin must be greater than zero")
        self._free_mb = free_mb
        self._min_free_mb = min_free_mb
        self._running: asyncio.Future[Any] | None = None
        self._running_name: str | None = None

    @property
    def busy(self) -> bool:
        return self._running is not None

    @property
    def min_free_mb(self) -> int:
        return self._min_free_mb

    async def run[T](
        self,
        name: str,
        operation: Callable[[], Awaitable[T]],
        *,
        timeout_seconds: float,
        request_id: str | None = None,
    ) -> GateResult[T]:
        if self._running is not None:
            _logger.info(
                "intensive operation rejected: busy",
                extra={"request_id": request_id, "operation": name, "running": self._running_name},
            )
            return GateResult(GateOutcome.BUSY)
        free = self._free_mb()
        if free is None or free < self._min_free_mb:
            _logger.warning(
                "intensive operation rejected: memory below the operating margin",
                extra={
                    "request_id": request_id,
                    "operation": name,
                    "free_mb": free,
                    "min_free_mb": self._min_free_mb,
                },
            )
            return GateResult(GateOutcome.MEMORY_LOW, free_mb=free)

        # Se ocupa la plaza ANTES del primer `await`: ninguna otra petición puede colarse.
        task: asyncio.Task[T] = asyncio.ensure_future(operation())
        self._running = task
        self._running_name = name
        started = time.monotonic()
        task.add_done_callback(lambda done: self._release(done, name, started, request_id))
        try:
            # `shield`: el plazo deja de esperar, pero no cancela la operación.
            value = await asyncio.wait_for(asyncio.shield(task), timeout_seconds)
        except TimeoutError:
            _logger.warning(
                "intensive operation timed out; the gate stays busy until it finishes",
                extra={"request_id": request_id, "operation": name, "timeout_s": timeout_seconds},
            )
            return GateResult(GateOutcome.TIMEOUT, free_mb=free)
        except Exception as error:  # noqa: BLE001 - se devuelve la causa, no se propaga
            return GateResult(GateOutcome.FAILED, free_mb=free, error_type=type(error).__name__)
        return GateResult(GateOutcome.OK, value=value, free_mb=free)

    def _release(
        self, done: asyncio.Future[Any], name: str, started: float, request_id: str | None
    ) -> None:
        if self._running is done:
            self._running = None
            self._running_name = None
        # Recoge el fallo de una operación vencida para que no quede «never retrieved».
        error = None if done.cancelled() else done.exception()
        _logger.info(
            "intensive operation finished",
            extra={
                "request_id": request_id,
                "operation": name,
                "elapsed_s": round(time.monotonic() - started, 3),
                "error_type": type(error).__name__ if error is not None else None,
            },
        )
