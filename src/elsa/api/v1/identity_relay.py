"""``GET /me`` y ``GET /assets`` en modo RELAY: la autorización la decide PC1 (I01.2, ADR 0041).

En RELAY, Render no tiene la base de permisos de ELSA (ADR 0033 §3, ADR 0035): su repositorio
de permisos está vacío. Resolver ``/me`` aquí rechazaba siempre a los usuarios legítimos
(``403 elsa_access_denied``), mientras que ``assistant.ask`` sí se autorizaba en PC1. Esta
ruta alinea el inicio de sesión con las consultas: Render **autentica** (JWT y control de
abuso) y pide a PC1, por las operaciones cerradas ``identity.me`` y ``assets.list``, la
identidad y los equipos efectivos según ELSA local.

Controles:

- Lista cerrada de operaciones, sin parámetros: ni rutas, ni métodos, ni filtros del navegador.
- Reentrada rechazada (``X-Elsa-Relay-Hop``) antes de autenticar.
- Sin respaldo local: si PC1 no responde, error explícito; nunca se conceden permisos aquí.
- Resultado validado en modo estricto contra el mismo modelo que en LOCAL, y la identidad
  devuelta debe ser la del token (``external_user_id`` == ``sub``): una respuesta de otro
  usuario se descarta.
- Logs: identificadores, resultado y duración. Nunca el token ni el contenido.
"""

import logging
import time
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from pydantic import SecretStr, TypeAdapter, ValidationError

from elsa.api.deps import admitted_identity, bearer_token
from elsa.api.errors import ApiError
from elsa.api.v1.assets import AssetView
from elsa.api.v1.assistant_relay import (
    _invalid_node_response,
    get_relay_service,
    public_error_for,
    reject_relay_hop,
)
from elsa.api.v1.me import MeResponse
from elsa.ports.auth import AuthenticatedUser
from elsa.relay.protocol import Operation, ReadParams
from elsa.relay.service import RelayService
from elsa.relay.store import RelayFailure

_logger = logging.getLogger("elsa.api.identity_relay")

router = APIRouter(tags=["identity"])

_ASSETS = TypeAdapter(list[AssetView])


async def _read_via_relay(relay: RelayService, operation: Operation, token: str) -> dict[str, Any]:
    """Una lectura corta: sin vigilante de desconexión. Si esta petición se cancela,
    ``submit`` retira la solicitud del relay (no queda trabajo huérfano), y si nadie la
    atiende vence por su plazo."""
    relay_request_id = uuid4()
    started = time.perf_counter()
    outcome = "internal_error"
    error: ApiError | None = None
    try:
        result = await relay.submit(
            ReadParams(), SecretStr(token), request_id=relay_request_id, operation=operation
        )
        if isinstance(result, RelayFailure):
            outcome, error = result.code.value, public_error_for(result)
        else:
            outcome = "ok"
            return result.result
        raise error
    finally:
        _log(relay_request_id, operation, outcome, error, started)


def _log(
    relay_request_id: UUID,
    operation: Operation,
    outcome: str,
    error: ApiError | None,
    started: float,
) -> None:
    extra: dict[str, object] = {
        "event": "identity_relayed",
        "operation": operation.value,
        "relay_request_id": str(relay_request_id),
        "outcome": outcome,
        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
    }
    if error is not None:
        extra["public_code"] = error.code
        extra["status_code"] = error.status_code
    _logger.info("identity relayed", extra=extra)


@router.get("/me", response_model=MeResponse)
async def me_via_relay(
    request: Request,
    _hop: None = Depends(reject_relay_hop),
    identity: AuthenticatedUser = Depends(admitted_identity),
    token: str = Depends(bearer_token),
    relay: RelayService = Depends(get_relay_service),
) -> MeResponse:
    """Identidad y alcances efectivos **según ELSA local** (PC1)."""
    result = await _read_via_relay(relay, Operation.IDENTITY_ME, token)
    try:
        me = MeResponse.model_validate(result, strict=True)
    except ValidationError:
        raise _invalid_node_response() from None
    # Conservación de la identidad: PC1 tiene que haber respondido por el titular del token.
    if me.external_user_id != identity.id:
        _logger.warning("identity relay mismatch", extra={"event": "identity_relay_mismatch"})
        raise _invalid_node_response()
    return me


@router.get("/assets", response_model=list[AssetView])
async def assets_via_relay(
    request: Request,
    _hop: None = Depends(reject_relay_hop),
    _identity: AuthenticatedUser = Depends(admitted_identity),
    token: str = Depends(bearer_token),
    relay: RelayService = Depends(get_relay_service),
) -> list[AssetView]:
    """Equipos que la persona puede consultar **según ELSA local** (PC1)."""
    result = await _read_via_relay(relay, Operation.ASSETS_LIST, token)
    if set(result) != {"assets"}:
        raise _invalid_node_response()
    try:
        return _ASSETS.validate_python(result["assets"], strict=True)
    except ValidationError:
        raise _invalid_node_response() from None
