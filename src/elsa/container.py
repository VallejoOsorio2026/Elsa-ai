"""Composición de adaptadores a partir de la configuración.

Único lugar del proyecto donde se decide qué adaptador concreto implementa
cada puerto. La lógica de negocio y la capa HTTP solo conocen los puertos
(CLAUDE.md, sección 5).

También es el único lugar que toca recursos con ciclo de vida (cliente HTTP
y pool de conexiones): se abren en :meth:`Container.start` y se cierran en
:meth:`Container.aclose`, ambos invocados por el *lifespan* de FastAPI.
"""

import logging
from collections.abc import Callable

import httpx

from elsa.adapters.fake_auth import FakeAuthAdapter
from elsa.adapters.fake_material_search import FakeMaterialTextSearch
from elsa.adapters.fake_materials import FakeMaterialsFacade
from elsa.adapters.fake_materials_identity import FakeMaterialsIdentityAdapter
from elsa.adapters.jwks import JwksCache
from elsa.adapters.llama_cpp_llm import LlamaCppAdapter
from elsa.adapters.local_artifact_storage import LocalArtifactStorage
from elsa.adapters.memory_abuse_guard import InMemoryAbuseGuard
from elsa.adapters.memory_artifact_storage import InMemoryArtifactStorage
from elsa.adapters.memory_contributions import InMemoryContributionsRepository
from elsa.adapters.memory_knowledge import InMemoryKnowledgeRepository
from elsa.adapters.memory_permissions import InMemoryPermissionsRepository
from elsa.adapters.postgres_knowledge import PostgresKnowledgeRepository
from elsa.adapters.postgres_lexical import PostgresLexicalSearch
from elsa.adapters.postgres_permissions import PostgresPermissionsRepository
from elsa.adapters.postgres_vectors import PostgresVectorStore
from elsa.adapters.simulated_transcription import SimulatedTranscriptionAdapter
from elsa.adapters.supabase_auth import SupabaseJwtAuthAdapter
from elsa.adapters.supabase_materials import SupabaseMaterialsGateway
from elsa.adapters.supabase_materials_identity import SupabaseMaterialsIdentityAdapter
from elsa.adapters.system_memory import available_mb
from elsa.config import (
    ArtifactStorageBackend,
    AuthProvider,
    LLMBackend,
    PermissionsBackend,
    Settings,
)
from elsa.core.capability_outcomes import CapabilityCallStatus
from elsa.core.health import DependencyReport, DependencyStatus
from elsa.core.intensive_gate import IntensiveGate
from elsa.ports.abuse import AbuseGuardPort, AbusePolicy
from elsa.ports.artifact_storage import ArtifactStoragePort, ArtifactStorageUnavailableError
from elsa.ports.auth import AuthPort, IdentityProviderUnavailableError
from elsa.ports.contributions import ContributionsRepositoryPort
from elsa.ports.embeddings import EmbeddingsPort
from elsa.ports.evidence import EvidenceRetrievalPort
from elsa.ports.knowledge import KnowledgeRepositoryPort, KnowledgeUnavailableError
from elsa.ports.llm import LLMPort, LLMTimeoutError, LLMUnavailableError, ProbeableLLM
from elsa.ports.material_search import MaterialTextSearchPort
from elsa.ports.materials import MaterialsPort
from elsa.ports.materials_identity import MaterialsIdentityPort
from elsa.ports.permissions import PermissionsRepositoryPort, PermissionsUnavailableError
from elsa.ports.transcription import TranscriptionPort
from elsa.relay.auth import NodeCredentialVerifier
from elsa.relay.service import RelayPolicy, RelayService
from elsa.services.hybrid_retrieval import HybridRetrievalService

_logger = logging.getLogger("elsa.container")

# Dependencias todavía sin adaptador real. No son deuda técnica: es el
# diseño previsto (ADR 0003). Ninguna es crítica para operar.
#
# `llm` salió de esta lista en el Bloque 4.5: ya tiene adaptador real
# (`LlamaCppAdapter`). Que esté conectado o no ahora depende de la
# configuración, no de que falte código, y por eso tiene su propio reporte.
_PLANNED_DEPENDENCIES: tuple[str, ...] = ("embeddings", "ocr", "reranker")

_FAKE_DETAIL = "fake adapter (DEV only)"
_PLANNED_DETAIL = "no adapter configured yet (planned for a later block)"


def build_llm_adapter(settings: Settings) -> LlamaCppAdapter | None:
    """Traduce la configuración al adaptador de generación, o a nada.

    Vive aquí, y no en cada sitio que necesite un motor, porque este mapeo es
    composición: es exactamente lo que hace el contenedor. La herramienta de
    operación también lo necesita —construye su propio motor, sin levantar la
    aplicación— y una segunda copia del mapeo divergiría a la primera variable
    nueva, con solo una de las dos cubierta por pruebas.

    Devolver ``None`` con el backend deshabilitado no es un fallo: es el valor
    por defecto, y significa que ELSA recupera y cita pero no redacta.
    """
    if settings.llm_backend is not LLMBackend.LLAMA_CPP:
        return None
    return LlamaCppAdapter(
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        timeout_seconds=settings.llm_timeout_seconds,
        health_timeout_seconds=settings.llm_health_timeout_seconds,
        max_output_tokens=settings.llm_max_output_tokens,
        temperature=settings.llm_temperature,
        concurrency=settings.llm_concurrency,
        allow_remote=settings.llm_allow_remote,
    )


class Container:
    """Adaptadores elegidos para esta ejecución."""

    def __init__(
        self,
        settings: Settings,
        *,
        auth: AuthPort | None = None,
        materials_identity: MaterialsIdentityPort | None = None,
        materials_inventory: Callable[[str], MaterialsPort] | None = None,
        permissions: PermissionsRepositoryPort | None = None,
        abuse_guard: AbuseGuardPort | None = None,
        knowledge: KnowledgeRepositoryPort | None = None,
        artifact_storage: ArtifactStoragePort | None = None,
        contributions: ContributionsRepositoryPort | None = None,
        transcription: TranscriptionPort | None = None,
        llm: LLMPort | None = None,
        document_retrieval: EvidenceRetrievalPort | None = None,
    ) -> None:
        self.settings = settings
        self._http: httpx.AsyncClient | None = None
        self._postgres: PostgresPermissionsRepository | None = None
        self._postgres_knowledge: PostgresKnowledgeRepository | None = None
        self._overridden_permissions = permissions is not None
        self._overridden_knowledge = knowledge is not None

        self.abuse_guard: AbuseGuardPort = abuse_guard or InMemoryAbuseGuard(
            AbusePolicy(
                requests_per_minute=(
                    settings.rate_limit_requests_per_minute if settings.rate_limit_enabled else 0
                ),
                max_concurrent_requests=(
                    settings.rate_limit_max_concurrent_requests
                    if settings.rate_limit_enabled
                    else 0
                ),
                max_sessions_per_user=settings.max_sessions_per_user,
                session_idle_timeout_seconds=settings.session_idle_timeout_seconds,
            )
        )

        # Relay Render–PC1 (D2.2): solo existe si está habilitado. La
        # validación de Settings ya garantizó node_id y hash.
        self.relay: RelayService | None = None
        self.relay_verifier: NodeCredentialVerifier | None = None
        if settings.relay_enabled:
            assert settings.relay_node_id is not None  # noqa: S101 - garantizado por Settings
            assert settings.relay_node_token_sha256 is not None  # noqa: S101
            previous = settings.relay_node_token_sha256_previous
            self.relay = RelayService(RelayPolicy.from_settings(settings))
            self.relay_verifier = NodeCredentialVerifier(
                settings.relay_node_id,
                settings.relay_node_token_sha256.get_secret_value(),
                previous.get_secret_value() if previous is not None else None,
            )

        if auth is not None and materials_identity is not None:
            self.auth = auth
            self.materials_identity = materials_identity
        elif settings.auth_provider is AuthProvider.FAKE:
            self.auth = auth or FakeAuthAdapter()
            self.materials_identity = materials_identity or FakeMaterialsIdentityAdapter()
        else:
            self._http = httpx.AsyncClient()
            self.auth = auth or self._build_supabase_auth(settings, self._http)
            self.materials_identity = materials_identity or self._build_materials_identity(
                settings, self._http
            )

        # El inventario de Materiales se consulta con la identidad del propio
        # usuario, así que el contenedor no entrega un puerto sino una fábrica
        # que lo ata al token **de esa petición**. Nada compartido guarda un JWT.
        self._materials_gateway: SupabaseMaterialsGateway | None = None
        self.materials_inventory: Callable[[str], MaterialsPort]
        if materials_inventory is not None:
            self.materials_inventory = materials_inventory
        elif settings.auth_provider is AuthProvider.FAKE or self._http is None:
            fake = FakeMaterialsFacade()
            self.materials_inventory = lambda _token: fake
        else:
            self._materials_gateway = self._build_materials_gateway(settings, self._http)
            self.materials_inventory = self._materials_gateway.for_token

        # Búsqueda por texto (ADR 0040): misma identidad del usuario y misma fachada real.
        # Sin fachada real no hay búsqueda que simular: el fake declara UNAVAILABLE.
        self.material_text_search: Callable[[str], MaterialTextSearchPort]
        if self._materials_gateway is not None:
            self.material_text_search = self._materials_gateway.for_token
        else:
            no_search = FakeMaterialTextSearch(call_status=CapabilityCallStatus.UNAVAILABLE)
            self.material_text_search = lambda _token: no_search

        self.permissions: PermissionsRepositoryPort | None = permissions
        if self.permissions is None and settings.permissions_backend is PermissionsBackend.MEMORY:
            self.permissions = InMemoryPermissionsRepository()

        # El conocimiento técnico vive en la misma base que los permisos, así
        # que sigue el mismo selector: no tendría sentido que uno fuera a
        # PostgreSQL y el otro a memoria.
        self.knowledge: KnowledgeRepositoryPort | None = knowledge
        if self.knowledge is None and settings.permissions_backend is PermissionsBackend.MEMORY:
            self.knowledge = InMemoryKnowledgeRepository()

        self.artifact_storage: ArtifactStoragePort = (
            artifact_storage or self._build_artifact_storage(settings)
        )

        # Los aportes del piloto viven en memoria: los de una demostración no
        # deben sobrevivirla. El adaptador de PostgreSQL llegará con su
        # migración versionada cuando el flujo se dé por bueno (ADR 0001).
        self.contributions: ContributionsRepositoryPort = (
            contributions or InMemoryContributionsRepository()
        )

        # Todavía no hay motor de voz a texto. El adaptador simulado lo
        # declara en cada resultado en vez de inventar una transcripción.
        self.transcription: TranscriptionPort = transcription or SimulatedTranscriptionAdapter()

        # El runtime de generación es un proceso APARTE (`llama-server`).
        # Construir el adaptador abre un cliente HTTP y nada más: no descarga
        # pesos, no reserva VRAM y no comprueba que el servidor exista. Por
        # eso FastAPI arranca igual con el modelo apagado, y por eso una URL
        # mal declarada sí falla aquí y ahora — eso es configuración, no
        # indisponibilidad.
        self.llm: LLMPort | None = llm if llm is not None else build_llm_adapter(settings)

        # Recuperación documental de `assistant.ask` (A05.1). Se conecta en `start()` con el
        # backend de PostgreSQL; un test la inyecta. `semantic_status` declara si el canal
        # semántico está: "disabled" (por configuración), "ready" o "unavailable" (pedido y no
        # se pudo: RAM, modelo inactivo o fallo al cargar). Nunca se carga en una petición.
        self.document_retrieval: EvidenceRetrievalPort | None = document_retrieval
        self.semantic_status: str = "disabled"
        # Una sola operación intensiva a la vez (A05.3): recuperación semántica y generación.
        self.intensive_gate = IntensiveGate(
            free_mb=available_mb, min_free_mb=settings.assistant_operation_min_free_mb
        )
        self.semantic_detail: str | None = None
        self._postgres_lexical: PostgresLexicalSearch | None = None
        self._postgres_vectors: PostgresVectorStore | None = None

        self.transcription_is_simulated: bool = isinstance(
            self.transcription, SimulatedTranscriptionAdapter
        )
        """Si el motor de voz conectado no reconoce audio de verdad.

        Se resuelve aquí porque el contenedor es el único sitio que puede
        conocer el adaptador concreto: la capa HTTP solo ve el puerto, y el
        puerto no debe declarar si su implementación es de mentira.
        """

    # -----------------------------------------------------------------
    # Ciclo de vida
    # -----------------------------------------------------------------

    async def start(self) -> None:
        """Abre los recursos que requieren un bucle de eventos."""
        settings = self.settings
        if settings.permissions_backend is not PermissionsBackend.POSTGRES:
            return
        assert settings.database_url is not None  # noqa: S101 - garantizado por la configuración

        if self.permissions is None:
            self._postgres = await PostgresPermissionsRepository.connect(
                settings.database_url.get_secret_value(),
                min_size=settings.database_pool_min_size,
                max_size=settings.database_pool_max_size,
            )
            self.permissions = self._postgres
            _logger.info("permissions store connected")

        if self.knowledge is None:
            self._postgres_knowledge = await PostgresKnowledgeRepository.connect(
                settings.database_url.get_secret_value(),
                min_size=settings.database_pool_min_size,
                max_size=settings.database_pool_max_size,
            )
            self.knowledge = self._postgres_knowledge
            _logger.info("knowledge store connected")

        if self.document_retrieval is None:
            await self._start_document_retrieval(settings.database_url.get_secret_value())

    async def _start_document_retrieval(self, dsn: str) -> None:
        """Recuperación documental: exacta + léxica siempre; semántica solo si cabe (A05.1).

        Un fallo aquí no impide arrancar: la API sirve BOM, AMEF y Materiales igual, y el
        bloque documental se declara ``unavailable`` (regla 9).
        """
        settings = self.settings
        try:
            self._postgres_lexical = await PostgresLexicalSearch.connect(
                dsn, min_size=1, max_size=2
            )
        except Exception:  # noqa: BLE001 - se declara, no se propaga
            _logger.warning("document retrieval unavailable: lexical store did not connect")
            return
        embeddings = None
        if settings.assistant_semantic_enabled:
            embeddings = await self._start_semantic(dsn)
        self.document_retrieval = HybridRetrievalService(
            lexical=self._postgres_lexical,
            vectors=self._postgres_vectors if embeddings is not None else None,
            embeddings=embeddings,
        )
        _logger.info(
            "document retrieval ready",
            extra={"semantic_status": self.semantic_status},
        )

    async def _start_semantic(self, dsn: str) -> EmbeddingsPort | None:
        """Carga BGE-M3 UNA vez, al arrancar, si la RAM y el modelo activo lo permiten."""
        settings = self.settings
        free = available_mb()
        if free is None or free <= settings.assistant_semantic_min_free_mb:
            self._semantic_unavailable(
                f"memory_low: {free} MB available, more than "
                f"{settings.assistant_semantic_min_free_mb} MB required"
            )
            return None
        try:
            self._postgres_vectors = await PostgresVectorStore.connect(dsn, min_size=1, max_size=2)
            if await self._postgres_vectors.get_active_model() is None:
                self._semantic_unavailable("no_active_model")
                return None
            # Import diferido: sentence-transformers es un extra opcional y pesado.
            from elsa.tools.embeddings_admin import build_embeddings

            embeddings = build_embeddings(settings)
            await embeddings.embed_queries(["calentamiento del modelo al arrancar"])
        except Exception as error:  # noqa: BLE001 - se declara, no se propaga
            self._semantic_unavailable(f"load_failed: {type(error).__name__}")
            return None
        self.semantic_status = "ready"
        return embeddings

    def _semantic_unavailable(self, detail: str) -> None:
        self.semantic_status = "unavailable"
        self.semantic_detail = detail
        _logger.warning("semantic channel unavailable", extra={"detail": detail})

    async def aclose(self) -> None:
        """Cierra los recursos abiertos por :meth:`start`."""
        if isinstance(self.llm, LlamaCppAdapter):
            await self.llm.aclose()
        if self._postgres_lexical is not None:
            await self._postgres_lexical.close()
            self._postgres_lexical = None
        if self._postgres_vectors is not None:
            await self._postgres_vectors.close()
            self._postgres_vectors = None
        if self._postgres_knowledge is not None:
            await self._postgres_knowledge.close()
            self._postgres_knowledge = None
        if self._postgres is not None:
            await self._postgres.close()
            self._postgres = None
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    def require_permissions(self) -> PermissionsRepositoryPort:
        """Devuelve el repositorio de permisos o falla como indisponible."""
        if self.permissions is None:
            raise PermissionsUnavailableError("the ELSA permissions store is not connected")
        return self.permissions

    def require_knowledge(self) -> KnowledgeRepositoryPort:
        """Devuelve el repositorio de conocimiento o falla como indisponible."""
        if self.knowledge is None:
            raise KnowledgeUnavailableError("the ELSA knowledge store is not connected")
        return self.knowledge

    def require_llm(self) -> LLMPort:
        """Devuelve el motor de generación o falla como indisponible.

        Sin motor, ELSA no redacta. **No es lo mismo que no tener evidencia**:
        quien llame a esto debe traducirlo a un error técnico, nunca a «no
        encontré información» (ADR 0017).
        """
        if self.llm is None:
            raise LLMUnavailableError(
                "no generation runtime is configured; set ELSA_LLM_BACKEND=llama_cpp"
            )
        return self.llm

    @staticmethod
    def _build_artifact_storage(settings: Settings) -> ArtifactStoragePort:
        if settings.artifact_storage_backend is ArtifactStorageBackend.LOCAL:
            # La configuración garantiza la raíz para el backend local.
            assert settings.artifact_storage_root is not None  # noqa: S101
            return LocalArtifactStorage(settings.artifact_storage_root)
        return InMemoryArtifactStorage()

    # -----------------------------------------------------------------
    # Salud
    # -----------------------------------------------------------------

    async def health_reports(self) -> tuple[DependencyReport, ...]:
        """Estado por dependencia para ``/health/ready``."""
        reports = [
            await self._auth_report(),
            await self._database_report(),
            await self._storage_report(),
            await self._llm_report(),
        ]
        reports.append(
            DependencyReport(
                name="transcription",
                status=DependencyStatus.DEGRADED,
                critical=False,
                detail="simulated adapter: audio is recorded, speech is not recognised",
            )
        )
        reports.append(self._materials_report())
        reports.extend(
            DependencyReport(
                name=name,
                status=DependencyStatus.NOT_CONFIGURED,
                critical=False,
                detail=_PLANNED_DETAIL,
            )
            for name in _PLANNED_DEPENDENCIES
        )
        return tuple(reports)

    def _materials_report(self) -> DependencyReport:
        """Estado del inventario de Materiales. **No se sondea.**

        El ACL de Materiales solo da ``EXECUTE`` a ``authenticated``: sin una
        sesión de usuario no hay forma honesta de preguntarle nada, ni siquiera
        el descriptor. Por eso este reporte declara la configuración y no
        inventa un ``ok``; la versión del contrato se comprueba con la primera
        consulta autenticada (ADR 0021 §15.3).
        """
        if self._materials_gateway is None:
            return DependencyReport(
                name="materials",
                status=DependencyStatus.DEGRADED,
                critical=False,
                detail=_FAKE_DETAIL,
            )
        return DependencyReport(
            name="materials",
            status=DependencyStatus.DEGRADED,
            critical=False,
            detail="configured; the contract is verified on the first authenticated query",
        )

    async def _llm_report(self) -> DependencyReport:
        """El motor de generación nunca es crítico (regla 9 de CLAUDE.md).

        Con el modelo apagado ELSA sigue autorizando, recuperando y citando
        evidencia: lo que pierde es la redacción. Tumbar la aplicación entera
        por eso sería cambiar un servicio disminuido por ninguno.
        """
        if self.llm is None:
            return DependencyReport(
                name="llm",
                status=DependencyStatus.NOT_CONFIGURED,
                critical=False,
                detail="no generation runtime configured (ELSA_LLM_BACKEND=disabled)",
            )
        if not isinstance(self.llm, ProbeableLLM):
            # Se pregunta por la capacidad, no por la clase concreta. Un
            # adaptador que no sabe sondearse es un doble de pruebas; decidirlo
            # con `isinstance(..., LlamaCppAdapter)` obligaría a tocar esto
            # cada vez que apareciera otro runtime real, y hasta entonces lo
            # etiquetaría de fake aunque no lo fuera.
            return DependencyReport(
                name="llm",
                status=DependencyStatus.DEGRADED,
                critical=False,
                detail=_FAKE_DETAIL,
            )
        try:
            await self.llm.check_health()
        except LLMTimeoutError:
            return DependencyReport(
                name="llm",
                status=DependencyStatus.DOWN,
                critical=False,
                detail="the generation runtime did not answer in time",
            )
        except LLMUnavailableError:
            return DependencyReport(
                name="llm",
                status=DependencyStatus.DOWN,
                critical=False,
                detail="the generation runtime is not reachable",
            )
        # El identificador lógico sale de la configuración, que es de donde lo
        # toma también la auditoría de cada respuesta. Preguntárselo al
        # adaptador exigiría que el puerto lo declarase, y no es asunto suyo.
        detail = f"{self.settings.llm_backend.value} runtime, model {self.settings.llm_model}"
        return DependencyReport(
            name="llm", status=DependencyStatus.OK, critical=False, detail=detail
        )

    async def _auth_report(self) -> DependencyReport:
        # La autenticación es dependencia crítica: sin proveedor de
        # identidad accesible, ELSA no puede autorizar a nadie.
        if not isinstance(self.auth, SupabaseJwtAuthAdapter):
            return DependencyReport(
                name="auth",
                status=DependencyStatus.DEGRADED,
                critical=True,
                detail=_FAKE_DETAIL,
            )
        try:
            await self.auth.check_health()
        except IdentityProviderUnavailableError:
            return DependencyReport(
                name="auth",
                status=DependencyStatus.DOWN,
                critical=True,
                detail="the identity provider is not reachable",
            )
        return DependencyReport(name="auth", status=DependencyStatus.OK, critical=True)

    async def _database_report(self) -> DependencyReport:
        if self.permissions is None:
            return DependencyReport(
                name="database",
                status=DependencyStatus.DOWN,
                critical=True,
                detail="the permissions store is not connected",
            )
        if isinstance(self.permissions, InMemoryPermissionsRepository):
            return DependencyReport(
                name="database",
                status=DependencyStatus.DEGRADED,
                critical=True,
                detail="in-memory permissions store (DEV only)",
            )
        try:
            await self.permissions.check_health()
        except PermissionsUnavailableError:
            return DependencyReport(
                name="database",
                status=DependencyStatus.DOWN,
                critical=True,
                detail="the permissions store is not reachable",
            )
        return DependencyReport(name="database", status=DependencyStatus.OK, critical=True)

    async def _storage_report(self) -> DependencyReport:
        """El almacenamiento es crítico: sin él no se puede ingerir evidencia.

        Se marca ``degraded`` con el adaptador en memoria porque responde,
        pero pierde todo al reiniciar: es utilizable en DEV y nunca fuera.
        """
        if isinstance(self.artifact_storage, InMemoryArtifactStorage):
            return DependencyReport(
                name="artifact_storage",
                status=DependencyStatus.DEGRADED,
                critical=True,
                detail="in-memory artifact storage (DEV only)",
            )
        try:
            await self.artifact_storage.check_health()
        except ArtifactStorageUnavailableError:
            return DependencyReport(
                name="artifact_storage",
                status=DependencyStatus.DOWN,
                critical=True,
                detail="the private artifact storage is not writable",
            )
        return DependencyReport(name="artifact_storage", status=DependencyStatus.OK, critical=True)

    # -----------------------------------------------------------------
    # Construcción de adaptadores reales
    # -----------------------------------------------------------------

    @staticmethod
    def _build_supabase_auth(settings: Settings, http: httpx.AsyncClient) -> SupabaseJwtAuthAdapter:
        jwks_url = settings.jwks_url
        jwks = (
            None
            if jwks_url is None
            else JwksCache(
                jwks_url,
                http_client=http,
                cache_seconds=settings.auth_jwks_cache_seconds,
                min_refresh_seconds=settings.auth_jwks_min_refresh_seconds,
                timeout_seconds=settings.auth_timeout_seconds,
            )
        )
        secret = settings.auth_jwt_secret
        return SupabaseJwtAuthAdapter(
            algorithms=settings.auth_jwt_algorithms,
            issuer=settings.jwt_issuer,
            audience=settings.auth_jwt_audience,
            leeway_seconds=settings.auth_jwt_leeway_seconds,
            jwks=jwks,
            symmetric_secret=None if secret is None else secret.get_secret_value(),
        )

    @staticmethod
    def _build_materials_gateway(
        settings: Settings, http: httpx.AsyncClient
    ) -> SupabaseMaterialsGateway:
        rpc_base_url = settings.materials_rpc_base_url
        api_key = settings.materials_api_key
        # La configuración garantiza ambos valores para el proveedor real.
        assert rpc_base_url is not None and api_key is not None  # noqa: S101
        return SupabaseMaterialsGateway(
            rpc_base_url=rpc_base_url,
            api_key=api_key,
            http_client=http,
            timeout_seconds=settings.materials_timeout_seconds,
        )

    @staticmethod
    def _build_materials_identity(
        settings: Settings, http: httpx.AsyncClient
    ) -> SupabaseMaterialsIdentityAdapter:
        profiles_url = settings.materials_profiles_url
        api_key = settings.materials_api_key
        # La configuración garantiza ambos valores para el proveedor real.
        assert profiles_url is not None and api_key is not None  # noqa: S101
        return SupabaseMaterialsIdentityAdapter(
            profiles_url=profiles_url,
            api_key=api_key,
            http_client=http,
            timeout_seconds=settings.auth_timeout_seconds,
        )
