"""Usuario → Render (RELAY) → relay D2.2 → agente D2.3 → ELSA local (LOCAL) → usuario.

Todo con componentes reales del repositorio y todo en memoria (D2.4, ADR 0033):

- **App pública**: ``create_app`` en modo RELAY con el ``RelayService`` real.
  Conocimiento, permisos, identidad de Materiales e inventario son trampas que
  fallan al primer uso: Render no ejecuta nada local.
- **Agente real** :class:`~elsa.agent.runner.NodeAgent`, que habla con la app
  pública por ``httpx.ASGITransport`` y con ELSA local por otro.
- **ELSA local**: la app de pruebas en modo LOCAL con el conocimiento sintético
  publicado. La pregunta no trae código de material: Materiales no participa.

Ni Render, ni PC1, ni Materiales, ni Supabase, ni Internet.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from elsa.adapters.fake_auth import ENGINEER_ID, REVIEWER_ID, FakeAuthAdapter
from elsa.adapters.fake_materials_identity import FakeMaterialsIdentityAdapter
from elsa.adapters.memory_knowledge import InMemoryKnowledgeRepository
from elsa.adapters.memory_permissions import InMemoryPermissionsRepository
from elsa.agent.local_client import ElsaLocalClient
from elsa.agent.relay_client import RelayClient
from elsa.agent.runner import NodeAgent
from elsa.api.v1.me import router as local_me_router
from elsa.demo.seed import ASSET_CODE, DOMAIN, seed_demo_data
from elsa.ports.auth import AuthenticatedUser
from elsa.ports.materials_identity import MaterialsProfile
from elsa.relay.auth import NODE_TOKEN_HEADER
from elsa.relay.protocol import Register
from tests.agent_fakes import LOCAL_BASE, NODE_ID, NODE_TOKEN, RELAY_BASE
from tests.conftest import ENGINEER_TOKEN, REVIEWER_TOKEN, auth_header, make_test_settings
from tests.test_api_assistant_relay import (
    LogLines,
    PublicApp,
    assert_no_route_tasks_left,
    build_public_app,
    capture_elsa_logs,
)

pytestmark = pytest.mark.anyio

QUESTION = "rodamiento prensa"
ASK_PATH = f"/api/v1/assistant/{DOMAIN}/{ASSET_CODE}/ask"
ATTACHMENT_NAME = "synthetic-e2e-attachment-6a2f.pdf"
ASK_BODY = {"question": QUESTION, "attachments": [{"filename": ATTACHMENT_NAME, "byte_size": 3}]}

PUBLIC_ONLY_TOKEN = "fake-token-public-only"
"""Lo acepta Render y ELSA local no: el JWT válido en un lado y no en el otro."""

NO_PROFILE_TOKEN = "fake-token-no-materials-profile"
"""Lo aceptan ambos, pero el usuario no tiene perfil en el Materiales de PC1."""

_ENGINEER = AuthenticatedUser(
    id=ENGINEER_ID,
    email="engineer@example.test",
    claims={"role": "engineer"},
    session_id="00000000-0000-4000-8000-0000000000a1",
)

_EXTRA_USER = AuthenticatedUser(
    id="00000000-0000-4000-8000-0000000000ff",
    email="no.profile@example.test",
    claims={"role": "engineer"},
    session_id="00000000-0000-4000-8000-0000000000fe",
)

NO_ACCOUNT_TOKEN = "fake-token-no-elsa-account"
"""Válido en ambos lados y con perfil en Materiales, pero sin cuenta en ELSA (I01.2)."""

_NO_ACCOUNT_USER = AuthenticatedUser(
    id="00000000-0000-4000-8000-0000000000ee",
    email="no.account@example.test",
    claims={"role": "engineer"},
    session_id="00000000-0000-4000-8000-0000000000ed",
)

_REVIEWER = AuthenticatedUser(
    id=REVIEWER_ID,
    email="reviewer@example.test",
    claims={"role": "reviewer"},
    session_id="00000000-0000-4000-8000-0000000000b1",
)


# ---------------------------------------------------------------------
# Las tres piezas
# ---------------------------------------------------------------------


@pytest.fixture
def auth_adapter() -> FakeAuthAdapter:
    """El de ELSA local (sustituye al de ``conftest``): conoce también al usuario sin perfil."""
    return FakeAuthAdapter(
        {
            ENGINEER_TOKEN: _ENGINEER,
            NO_PROFILE_TOKEN: _EXTRA_USER,
            NO_ACCOUNT_TOKEN: _NO_ACCOUNT_USER,
            REVIEWER_TOKEN: _REVIEWER,
        }
    )


def _public_auth() -> FakeAuthAdapter:
    return FakeAuthAdapter(
        {
            ENGINEER_TOKEN: _ENGINEER,
            NO_PROFILE_TOKEN: _EXTRA_USER,
            PUBLIC_ONLY_TOKEN: _ENGINEER,
            NO_ACCOUNT_TOKEN: _NO_ACCOUNT_USER,
            REVIEWER_TOKEN: _REVIEWER,
        }
    )


@pytest.fixture
def public() -> PublicApp:
    return build_public_app(auth=_public_auth())


@pytest.fixture
async def local_app(
    app: FastAPI,
    permissions: InMemoryPermissionsRepository,
    knowledge: InMemoryKnowledgeRepository,
) -> FastAPI:
    """ELSA de PC1: la app de pruebas en modo LOCAL con el conocimiento publicado."""
    await seed_demo_data(
        permissions=permissions, knowledge=knowledge, settings=make_test_settings(demo_seed=True)
    )
    return app


Hook = Callable[[httpx.Request], Awaitable[None]]


@dataclass
class Recording(httpx.AsyncBaseTransport):
    """Transporte que deja pasar al ASGI real, graba cada petición y permite intervenir."""

    inner: httpx.AsyncBaseTransport
    before: Hook | None = None
    replace: Callable[[httpx.Request], httpx.Response] | None = None
    sent: list[httpx.Request] = field(default_factory=list)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        self.sent.append(request)
        if self.before is not None:
            await self.before(request)
        if self.replace is not None:
            return self.replace(request)
        return await self.inner.handle_async_request(request)

    def asks(self) -> list[httpx.Request]:
        return [request for request in self.sent if request.url.path.endswith("/ask")]


@pytest.fixture
def to_render(public: PublicApp) -> Recording:
    return Recording(httpx.ASGITransport(app=public.app))


@pytest.fixture
def to_local(local_app: FastAPI) -> Recording:
    return Recording(httpx.ASGITransport(app=local_app))


@pytest.fixture
def logs(public: PublicApp, local_app: FastAPI) -> Iterator[LogLines]:
    with capture_elsa_logs() as sink:
        yield sink


async def _until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        assert loop.time() < deadline, "condition not reached in time"
        await asyncio.sleep(0.01)


@pytest.fixture
async def agent(
    public: PublicApp, to_render: Recording, to_local: Recording
) -> AsyncIterator[NodeAgent]:
    node = NodeAgent(
        node_id=NODE_ID,
        relay=RelayClient(
            RELAY_BASE, SecretStr(NODE_TOKEN), poll_timeout_seconds=2.0, transport=to_render
        ),
        local=ElsaLocalClient(LOCAL_BASE, transport=to_local),
        min_empty_poll_seconds=0.01,
    )
    task = asyncio.create_task(node.run())
    await _until(public.relay.is_online)
    try:
        yield node
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@pytest.fixture
async def user(public: PublicApp) -> AsyncIterator[httpx.AsyncClient]:
    """El navegador: solo conoce la ruta pública de siempre."""
    transport = httpx.ASGITransport(app=public.app)
    async with httpx.AsyncClient(transport=transport, base_url="https://render.test") as client:
        yield client


async def _ask(
    user: httpx.AsyncClient, token: str = ENGINEER_TOKEN, **headers: str
) -> httpx.Response:
    return await asyncio.wait_for(
        user.post(
            ASK_PATH,
            json=ASK_BODY,
            headers={**auth_header(token), **headers},
        ),
        10,
    )


# ---------------------------------------------------------------------
# Camino feliz
# ---------------------------------------------------------------------


async def test_a_public_question_travels_to_pc1_and_back(
    public: PublicApp,
    agent: NodeAgent,
    user: httpx.AsyncClient,
    local_app: FastAPI,
    to_render: Recording,
    to_local: Recording,
) -> None:
    response = await _ask(user)

    assert response.status_code == 200
    body = response.json()
    assert body["asset"] == ASSET_CODE
    assert body["components"], "the seeded component should be found"

    # Lo mismo que respondería ELSA local si se le preguntara directamente.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=local_app), base_url="http://127.0.0.1:8000"
    ) as direct:
        local = await direct.post(
            ASK_PATH,
            json=ASK_BODY,
            headers=auth_header(ENGINEER_TOKEN),
        )
    assert local.status_code == 200
    assert body == local.json()

    # Render no ejecutó nada local.
    assert public.local_work() == []
    # El mismo token llegó a PC1; el del nodo no salió del canal del relay.
    [sent] = to_local.asks()
    assert sent.headers["authorization"] == f"Bearer {ENGINEER_TOKEN}"
    assert sent.headers["x-elsa-relay-hop"] == "1"
    assert NODE_TOKEN_HEADER.lower() not in sent.headers
    assert NODE_TOKEN not in str(sent.headers)
    for request in to_render.sent:
        assert request.headers[NODE_TOKEN_HEADER.lower()] == NODE_TOKEN
        assert ENGINEER_TOKEN not in str(request.headers)
        assert ENGINEER_TOKEN.encode() not in request.content
    assert public.relay.store.pending_count == 0


# ---------------------------------------------------------------------
# PC1 fuera de línea
# ---------------------------------------------------------------------


async def test_without_pc1_the_user_gets_an_explicit_failure_and_nothing_runs_here(
    public: PublicApp, user: httpx.AsyncClient, to_local: Recording
) -> None:
    response = await _ask(user)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "local_node_unavailable"
    assert public.local_work() == []
    assert to_local.asks() == []
    assert public.relay.store.pending_count == 0


# ---------------------------------------------------------------------
# Autenticación en Render y autorización en PC1
# ---------------------------------------------------------------------


async def test_an_invalid_public_token_never_reaches_pc1(
    agent: NodeAgent, user: httpx.AsyncClient, to_local: Recording
) -> None:
    response = await _ask(user, token="fake-token-nobody")

    assert response.status_code == 401
    assert to_local.asks() == []


@pytest.mark.parametrize(
    ("token", "status_code", "code"),
    [
        (PUBLIC_ONLY_TOKEN, 401, "unauthorized"),
        (NO_PROFILE_TOKEN, 403, "account_disabled"),
    ],
)
async def test_pc1_rejections_reach_the_user_without_leaking_the_token(
    public: PublicApp,
    agent: NodeAgent,
    user: httpx.AsyncClient,
    to_local: Recording,
    logs: LogLines,
    token: str,
    status_code: int,
    code: str,
) -> None:
    response = await _ask(user, token=token)

    assert response.status_code == status_code
    assert response.json()["error"]["code"] == code
    assert len(to_local.asks()) == 1, "Render authenticated it; PC1 rejected it"
    assert token not in response.text
    assert token not in logs.text()
    assert public.local_work() == []


async def test_a_scope_outside_the_users_permissions_is_a_403_from_pc1(
    public: PublicApp, agent: NodeAgent, user: httpx.AsyncClient, to_local: Recording
) -> None:
    response = await asyncio.wait_for(
        user.post(
            f"/api/v1/assistant/{DOMAIN}/no-existe/ask",
            json={"question": QUESTION},
            headers=auth_header(ENGINEER_TOKEN),
        ),
        10,
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "insufficient_permissions"
    assert len(to_local.asks()) == 1
    assert public.local_work() == []


# ---------------------------------------------------------------------
# Respuesta inválida del nodo
# ---------------------------------------------------------------------


async def test_an_incompatible_node_answer_never_reaches_the_user(
    agent: NodeAgent, user: httpx.AsyncClient, to_local: Recording
) -> None:
    marker = "synthetic-foreign-payload-3e8d"
    to_local.replace = lambda _request: httpx.Response(200, json={"payload": marker, "ok": True})

    response = await _ask(user)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "local_node_invalid_response"
    assert marker not in response.text


# ---------------------------------------------------------------------
# Cancelación, pérdida de sesión y plazo
# ---------------------------------------------------------------------


async def test_cancelling_the_public_request_cancels_the_call_in_pc1(
    public: PublicApp,
    agent: NodeAgent,
    user: httpx.AsyncClient,
    to_render: Recording,
    to_local: Recording,
) -> None:
    entered = asyncio.Event()
    gate = asyncio.Event()

    async def hold(_request: httpx.Request) -> None:
        entered.set()
        await gate.wait()

    to_local.before = hold
    post = asyncio.create_task(_ask(user))
    await asyncio.wait_for(entered.wait(), 5)

    post.cancel()
    with suppress(asyncio.CancelledError):
        await post

    await _until(lambda: agent.active_jobs == 0)
    assert public.relay.store.pending_count == 0
    assert not [r for r in to_render.sent if r.url.path.endswith("/result")]
    assert len(to_local.asks()) == 1
    gate.set()
    await asyncio.sleep(0)
    assert_no_route_tasks_left()


async def test_a_lost_session_fails_the_request_without_replay_and_the_agent_recovers(
    public: PublicApp, agent: NodeAgent, user: httpx.AsyncClient, to_local: Recording
) -> None:
    entered = asyncio.Event()
    gate = asyncio.Event()
    old_session = agent.session_id

    async def hold_first(_request: httpx.Request) -> None:
        if not entered.is_set():
            entered.set()
            await gate.wait()

    to_local.before = hold_first
    post = asyncio.create_task(_ask(user))
    await asyncio.wait_for(entered.wait(), 5)

    # Otra sesión toma el nodo: la del agente queda vieja con la solicitud en vuelo.
    public.relay.register(Register(node_id=NODE_ID, node_session_id=uuid4()))
    failed = await asyncio.wait_for(post, 5)
    gate.set()

    assert failed.status_code == 503
    assert failed.json()["error"]["code"] == "local_node_unavailable"

    def recovered() -> bool:
        session = public.relay.store.session
        return (
            agent.session_id not in (None, old_session)
            and session is not None
            and session.session_id == agent.session_id
        )

    await _until(recovered)
    await _until(lambda: agent.active_jobs == 0)
    assert len(to_local.asks()) == 1, "the in-flight request must not be replayed"

    again = await _ask(user)
    assert again.status_code == 200
    assert len(to_local.asks()) == 2


async def test_a_slow_pc1_ends_in_a_timeout_without_replay(
    public: PublicApp, user: httpx.AsyncClient, to_render: Recording, to_local: Recording
) -> None:
    """ELSA local no contesta: el agente corta en su plazo y nadie la reintenta.

    El plazo local se acorta a 0,3 s; el del relay sigue siendo mayor, como en
    producción (110 s < 120 s), así que gana el del agente.
    """
    gate = asyncio.Event()

    async def never(_request: httpx.Request) -> None:
        await gate.wait()

    to_local.before = never
    node = NodeAgent(
        node_id=NODE_ID,
        relay=RelayClient(
            RELAY_BASE, SecretStr(NODE_TOKEN), poll_timeout_seconds=2.0, transport=to_render
        ),
        local=ElsaLocalClient(LOCAL_BASE, transport=to_local),
        local_timeout_seconds=0.3,
        min_empty_poll_seconds=0.01,
    )
    task = asyncio.create_task(node.run())
    try:
        await _until(public.relay.is_online)
        response = await _ask(user)

        assert response.status_code == 503
        assert response.json()["error"]["code"] == "local_node_timeout"
        assert public.relay.store.pending_count == 0
        await _until(lambda: node.active_jobs == 0)
        assert len(to_local.asks()) == 1
        assert public.local_work() == []
    finally:
        gate.set()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


# ---------------------------------------------------------------------
# Recursión: una ELSA de PC1 configurada por error en RELAY
# ---------------------------------------------------------------------


async def test_a_pc1_misconfigured_in_relay_mode_cannot_send_the_question_back(
    public: PublicApp, user: httpx.AsyncClient
) -> None:
    misconfigured = build_public_app()  # «ELSA local» en RELAY, con su propio relay
    to_local = Recording(httpx.ASGITransport(app=misconfigured.app))
    node = NodeAgent(
        node_id=NODE_ID,
        relay=RelayClient(
            RELAY_BASE,
            SecretStr(NODE_TOKEN),
            poll_timeout_seconds=2.0,
            transport=Recording(httpx.ASGITransport(app=public.app)),
        ),
        local=ElsaLocalClient(LOCAL_BASE, transport=to_local),
        min_empty_poll_seconds=0.01,
    )
    task = asyncio.create_task(node.run())
    try:
        await _until(public.relay.is_online)
        response = await _ask(user)
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "local_node_unavailable"
    assert len(to_local.asks()) == 1, "the hop was rejected, not forwarded"
    assert misconfigured.relay.store.pending_count == 0
    assert misconfigured.local_work() == []
    assert public.local_work() == []


# ---------------------------------------------------------------------
# Logs de las tres piezas
# ---------------------------------------------------------------------


async def test_logs_correlate_render_relay_and_pc1_without_sensitive_data(
    agent: NodeAgent, user: httpx.AsyncClient, logs: LogLines
) -> None:
    response = await _ask(user, **{"X-Request-ID": "e2e-corr-0001"})
    assert response.status_code == 200
    result_text = response.json()["components"][0]["description"]
    assert result_text

    [relayed] = logs.events("assistant_relayed")
    assert relayed["request_id"] == "e2e-corr-0001"
    relay_id = relayed["relay_request_id"]
    accepted = [e for e in logs.events("request_accepted") if e.get("request_id") == relay_id]
    assert accepted, "the agent logs the same relay request id"
    local_access = [
        line
        for line in logs.lines
        if '"request completed"' in line and f'"request_id": "{relay_id}"' in line
    ]
    assert local_access, "ELSA local logs the relay request id it received"

    text = logs.text()
    for secret in (
        ENGINEER_TOKEN,
        NODE_TOKEN,
        "Bearer",
        "Authorization",
        QUESTION,
        ATTACHMENT_NAME,
        result_text,
    ):
        assert secret not in text, f"{secret!r} leaked into the logs"


# ---------------------------------------------------------------------
# I01.2: identidad y equipos efectivos por el relay (ADR 0041)
# ---------------------------------------------------------------------

ME_PATH = "/api/v1/me"
ASSETS_PATH = "/api/v1/assets"


def _local_reads(to_local: Recording) -> list[httpx.Request]:
    return [r for r in to_local.sent if r.url.path in (ME_PATH, ASSETS_PATH)]


async def _get(
    user: httpx.AsyncClient, path: str, token: str | None = ENGINEER_TOKEN, **headers: str
) -> httpx.Response:
    auth = auth_header(token) if token is not None else {}
    return await asyncio.wait_for(user.get(path, headers={**auth, **headers}), 10)


async def test_original_defect_render_has_no_elsa_accounts_so_local_me_rejects_everyone() -> None:
    """Reproduce U2 (29/11/2026): en RELAY, el /me LOCAL resolvía la cuenta con los permisos
    de Render, vacíos, y rechazaba a un usuario legítimo con 403 elsa_access_denied."""
    from elsa.api.errors import register_error_handlers
    from elsa.container import Container
    from tests.test_api_assistant_relay import relay_settings

    settings = relay_settings()
    container = Container(
        settings,
        auth=_public_auth(),
        materials_identity=FakeMaterialsIdentityAdapter(
            {
                ENGINEER_ID: MaterialsProfile(
                    user_id=ENGINEER_ID, display_name="Ingeniero", is_active=True
                )
            }
        ),
        permissions=InMemoryPermissionsRepository(),  # Render: sin cuentas sembradas
        knowledge=InMemoryKnowledgeRepository(),
    )
    old = FastAPI()
    register_error_handlers(old)
    old.state.settings = settings
    old.state.container = container
    old.include_router(local_me_router, prefix="/api/v1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=old), base_url="https://render.test"
    ) as browser:
        response = await browser.get(ME_PATH, headers=auth_header(ENGINEER_TOKEN))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "elsa_access_denied"


async def test_remote_login_loads_assets_and_asks_with_pc1_as_the_authority(
    public: PublicApp, agent: NodeAgent, user: httpx.AsyncClient, to_local: Recording
) -> None:
    me = await _get(user, ME_PATH)
    assets = await _get(user, ASSETS_PATH)
    answer = await _ask(user)

    assert me.status_code == 200
    body = me.json()
    assert body["external_user_id"] == ENGINEER_ID
    assert body["is_active"] is True and body["is_admin"] is False
    assert body["scopes"] == [{"domain": DOMAIN, "equipment": ASSET_CODE}]
    assert assets.status_code == 200
    assert [a["code"] for a in assets.json()] == [ASSET_CODE]
    assert answer.status_code == 200
    # Render no tocó permisos, conocimiento ni Materiales: todo lo decidió PC1.
    assert public.local_work() == []
    reads = _local_reads(to_local)
    assert [(r.method, r.url.path) for r in reads] == [("GET", ME_PATH), ("GET", ASSETS_PATH)]
    for sent in reads:
        assert sent.headers["authorization"] == f"Bearer {ENGINEER_TOKEN}"
        assert sent.headers["x-elsa-relay-hop"] == "1"
        assert sent.url.query == b""
        assert sent.content == b""


async def test_a_valid_identity_without_an_elsa_account_is_rejected_by_pc1(
    agent: NodeAgent,
    user: httpx.AsyncClient,
    materials_identity: FakeMaterialsIdentityAdapter,
) -> None:
    materials_identity.set_profile(
        MaterialsProfile(user_id=_NO_ACCOUNT_USER.id, display_name="Sin cuenta", is_active=True)
    )
    response = await _get(user, ME_PATH, NO_ACCOUNT_TOKEN)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "elsa_access_denied"


async def test_an_identity_disabled_in_materials_is_rejected_by_pc1(
    agent: NodeAgent, user: httpx.AsyncClient
) -> None:
    response = await _get(user, ME_PATH, NO_PROFILE_TOKEN)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "account_disabled"


async def test_a_disabled_elsa_account_is_rejected(
    agent: NodeAgent, user: httpx.AsyncClient, permissions: InMemoryPermissionsRepository
) -> None:
    await permissions.set_account_active(subject=ENGINEER_ID, is_active=False, actor="test")
    response = await _get(user, ME_PATH)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "elsa_access_denied"


async def test_revoking_a_permission_after_login_blocks_the_next_question(
    agent: NodeAgent, user: httpx.AsyncClient, permissions: InMemoryPermissionsRepository
) -> None:
    assert (await _get(user, ME_PATH)).status_code == 200
    await permissions.revoke_permission(
        subject=ENGINEER_ID, domain=DOMAIN, equipment=ASSET_CODE, actor="test"
    )

    after = await _ask(user)
    assets = await _get(user, ASSETS_PATH)

    assert after.status_code == 403
    assert after.json()["error"]["code"] == "insufficient_permissions"
    assert assets.status_code == 200 and assets.json() == []


@pytest.mark.parametrize("token", [None, "fake-token-nobody"])
async def test_a_missing_or_invalid_token_is_401_and_never_reaches_pc1(
    agent: NodeAgent, user: httpx.AsyncClient, to_local: Recording, token: str | None
) -> None:
    for path in (ME_PATH, ASSETS_PATH):
        response = await _get(user, path, token)
        assert response.status_code == 401
    assert _local_reads(to_local) == []


async def test_the_browser_cannot_choose_identity_scopes_or_roles(
    agent: NodeAgent, user: httpx.AsyncClient, to_local: Recording
) -> None:
    response = await _get(
        user,
        f"{ME_PATH}?external_user_id={REVIEWER_ID}&is_admin=true&scopes=mantenimiento",
        **{"X-Elsa-Scope": "mantenimiento", "X-Elsa-Admin": "true"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["external_user_id"] == ENGINEER_ID and body["is_admin"] is False
    [sent] = _local_reads(to_local)
    assert sent.url.query == b""
    assert "x-elsa-scope" not in sent.headers and "x-elsa-admin" not in sent.headers


async def test_without_pc1_login_fails_explicitly_and_grants_nothing(
    public: PublicApp, user: httpx.AsyncClient, to_local: Recording
) -> None:
    for path in (ME_PATH, ASSETS_PATH):
        response = await _get(user, path)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "local_node_unavailable"
    assert public.local_work() == [], "no local fallback with Render's permissions"
    assert _local_reads(to_local) == []


async def test_a_relay_hop_on_the_identity_routes_is_rejected(
    agent: NodeAgent, user: httpx.AsyncClient, to_local: Recording
) -> None:
    response = await _get(user, ME_PATH, **{"X-Elsa-Relay-Hop": "1"})

    assert response.status_code == 503
    assert _local_reads(to_local) == []


async def test_a_node_answer_for_another_user_is_discarded(
    agent: NodeAgent, user: httpx.AsyncClient, to_local: Recording
) -> None:
    foreign = {
        "external_user_id": REVIEWER_ID,
        "display_name": "Otro",
        "is_active": True,
        "is_admin": True,
        "scopes": [{"domain": DOMAIN, "equipment": None}],
    }
    to_local.replace = lambda _request: httpx.Response(200, json=foreign)
    response = await _get(user, ME_PATH)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "local_node_invalid_response"
    assert REVIEWER_ID not in response.text


@pytest.mark.parametrize(
    ("path", "payload", "code"),
    [
        # Render lo descarta al validar el contrato.
        (ME_PATH, {"external_user_id": ENGINEER_ID}, "local_node_invalid_response"),
        (ASSETS_PATH, [{"code": 1, "name": "x", "domain": DOMAIN}], "local_node_invalid_response"),
        # El agente ya lo rechaza en PC1: /assets no devolvió una lista.
        (ASSETS_PATH, {"assets": "not-a-list"}, "local_node_error"),
    ],
)
async def test_a_malformed_node_answer_never_reaches_the_user(
    agent: NodeAgent,
    user: httpx.AsyncClient,
    to_local: Recording,
    path: str,
    payload: object,
    code: str,
) -> None:
    to_local.replace = lambda _request: httpx.Response(200, json=payload)
    response = await _get(user, path)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == code


async def test_concurrent_logins_never_mix_identities(
    agent: NodeAgent, user: httpx.AsyncClient
) -> None:
    engineer, reviewer = await asyncio.gather(
        _get(user, ME_PATH, ENGINEER_TOKEN), _get(user, ME_PATH, REVIEWER_TOKEN)
    )

    assert engineer.json()["external_user_id"] == ENGINEER_ID
    assert reviewer.json()["external_user_id"] == REVIEWER_ID


async def test_a_slow_pc1_login_ends_in_a_timeout(
    public: PublicApp, user: httpx.AsyncClient, to_render: Recording, to_local: Recording
) -> None:
    gate = asyncio.Event()

    async def never(_request: httpx.Request) -> None:
        await gate.wait()

    to_local.before = never
    node = NodeAgent(
        node_id=NODE_ID,
        relay=RelayClient(
            RELAY_BASE, SecretStr(NODE_TOKEN), poll_timeout_seconds=2.0, transport=to_render
        ),
        local=ElsaLocalClient(LOCAL_BASE, transport=to_local),
        local_timeout_seconds=0.3,
        min_empty_poll_seconds=0.01,
    )
    task = asyncio.create_task(node.run())
    try:
        await _until(public.relay.is_online)
        response = await _get(user, ME_PATH)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "local_node_timeout"
        assert public.relay.store.pending_count == 0
    finally:
        gate.set()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def test_identity_logs_carry_no_token(
    agent: NodeAgent, user: httpx.AsyncClient, logs: LogLines
) -> None:
    assert (await _get(user, ME_PATH)).status_code == 200
    assert logs.events("identity_relayed")
    text = logs.text()
    for secret in (ENGINEER_TOKEN, NODE_TOKEN, "Bearer"):
        assert secret not in text


async def test_the_agent_only_reads_fixed_paths() -> None:
    from datetime import UTC, datetime, timedelta

    from elsa.relay.protocol import AskParams, Operation
    from elsa.relay.protocol import Request as RelayRequest

    now = datetime.now(tz=UTC)
    ask = RelayRequest(
        node_id=NODE_ID,
        node_session_id=uuid4(),
        request_id=uuid4(),
        operation=Operation.ASSISTANT_ASK,
        params=AskParams(domain=DOMAIN, asset=ASSET_CODE, question="q"),
        user_access_token=SecretStr("t"),
        created_at=now,
        expires_at=now + timedelta(seconds=30),
    )
    client = ElsaLocalClient(
        LOCAL_BASE, transport=httpx.MockTransport(lambda r: httpx.Response(500))
    )
    try:
        outcome = await client.read(ask, deadline=asyncio.get_running_loop().time() + 5)
    finally:
        await client.aclose()
    assert getattr(outcome, "detail", None) == "agent:operation_not_allowed"
