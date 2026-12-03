"""Configuración de la aplicación.

Toda la configuración entra por variables de entorno con prefijo ``ELSA_``
(ver ``.env.example`` y ``docs/environment-variables.md``). La carga es tipada
y se valida al arranque: si falta una variable obligatoria o un valor es
inválido, la aplicación falla de forma clara con ``ConfigurationError`` antes
de aceptar tráfico.

Los valores secretos (secreto simétrico del JWT, cadena de conexión de la
base de ELSA, token de bootstrap) se declaran como ``SecretStr``: no se
imprimen al representar la configuración ni aparecen en los logs.
"""

import math
import re
from enum import StrEnum
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from elsa.documents.model import ChunkingPolicy
from elsa.relay.protocol import NODE_ID_PATTERN

_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}

# Algoritmos de firma aceptables. `none` y cualquier algoritmo fuera de esta
# lista se rechazan en la configuración, antes de que llegue un token.
_ASYMMETRIC_ALGORITHMS = frozenset({"RS256", "RS384", "RS512", "ES256", "ES384", "ES512"})
_SYMMETRIC_ALGORITHMS = frozenset({"HS256", "HS384", "HS512"})
_SUPPORTED_ALGORITHMS = _ASYMMETRIC_ALGORITHMS | _SYMMETRIC_ALGORITHMS


class Environment(StrEnum):
    """Ambientes lógicos del proyecto (regla 13 de CLAUDE.md)."""

    DEV = "DEV"
    TEST = "TEST"


class AuthProvider(StrEnum):
    """Origen de la verificación de identidad."""

    SUPABASE = "supabase"
    """Verificación real contra el Supabase de Materiales."""

    FAKE = "fake"
    """Adaptador determinista en memoria. Solo permitido en DEV."""


class PermissionsBackend(StrEnum):
    """Almacén del modelo de autorización de ELSA."""

    POSTGRES = "postgres"
    """Supabase ELSA a través de la credencial de servicio del backend."""

    MEMORY = "memory"
    """Almacén en memoria, no persistente. Solo permitido en DEV."""


class ArtifactStorageBackend(StrEnum):
    """Dónde viven los bytes de los archivos originales y sus derivados."""

    LOCAL = "local"
    """Sistema de archivos privado, fuera del repositorio."""

    MEMORY = "memory"
    """En memoria, no persistente. Solo permitido en DEV."""


class LLMBackend(StrEnum):
    """Runtime de generación conectado al puerto ``llm``."""

    DISABLED = "disabled"
    """Sin motor de generación. ELSA arranca, recupera y cita igual.

    Es el valor por defecto, y tiene que serlo: un clon limpio no puede
    exigir varios gigas de pesos ni un servidor aparte para levantar el
    backend y pasar la suite (regla 24).
    """

    LLAMA_CPP = "llama_cpp"
    """``llama-server`` de llama.cpp, ya arrancado, escuchando en loopback."""


class AssistantExecutionMode(StrEnum):
    """Dónde se ejecuta ``assistant.ask`` (ADR 0033)."""

    LOCAL = "local"
    """En este mismo proceso: el comportamiento histórico. Es el default."""

    RELAY = "relay"
    """En PC1, a través del relay de este proceso. Exige el relay habilitado."""


class ConfigurationError(RuntimeError):
    """Configuración ausente o inválida detectada al arranque."""


class Settings(BaseSettings):
    """Configuración validada de ELSA.

    Campos sin valor por defecto son obligatorios: su ausencia impide el
    arranque.
    """

    model_config = SettingsConfigDict(
        env_prefix="ELSA_",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---------------------------------------------------------------
    # Generales
    # ---------------------------------------------------------------

    env: Environment
    """Selector de ambiente lógico: DEV o TEST. Obligatorio."""

    cors_origins: Annotated[list[str], NoDecode]
    """Orígenes CORS permitidos, separados por coma. Explícitos, sin comodines."""

    log_level: str = "INFO"
    """Nivel de log de la aplicación."""

    debug: bool = False
    """Sube la verbosidad de logs. Prohibido fuera de DEV; nunca expone trazas."""

    # ---------------------------------------------------------------
    # Identidad (Materiales)
    # ---------------------------------------------------------------

    auth_provider: AuthProvider = AuthProvider.FAKE
    """Adaptador del puerto ``auth``. ``fake`` solo es válido en DEV."""

    materials_supabase_url: str | None = None
    """URL del proyecto Supabase de Materiales, p. ej. ``https://<ref>.supabase.co``."""

    materials_api_key: str | None = None
    """Clave publicable (``sb_publishable_...`` o ``anon``) de Materiales.

    Es pública por diseño: por sí sola no da acceso a nada, porque las
    políticas RLS de Materiales exigen una sesión válida. Se necesita como
    cabecera ``apikey`` para hablar con PostgREST.
    """

    auth_jwt_algorithms: Annotated[list[str], NoDecode] = ["ES256", "RS256"]
    """Algoritmos de firma aceptados. Cualquier otro se rechaza."""

    auth_jwt_audience: str | None = "authenticated"
    """Audiencia esperada (``aud``). Vacío desactiva la comprobación."""

    auth_jwt_issuer: str | None = None
    """Emisor esperado. Por defecto ``<materials_supabase_url>/auth/v1``."""

    auth_jwks_url: str | None = None
    """URL del JWKS. Por defecto la del proyecto de Materiales."""

    auth_jwt_secret: SecretStr | None = None
    """Secreto simétrico. Obligatorio solo si se acepta algún algoritmo HS*."""

    auth_jwt_leeway_seconds: int = 10
    """Tolerancia de reloj al comprobar ``exp`` / ``iat``."""

    auth_timeout_seconds: float = 5.0
    """Timeout de las llamadas al proveedor de identidad."""

    auth_jwks_cache_seconds: int = 600
    """Vigencia del JWKS en caché."""

    materials_timeout_seconds: float = 8.0
    """Plazo de cada llamada al contrato de inventario de Materiales.

    Es independiente de ``auth_timeout_seconds``: aquella semántica es la del
    proveedor de identidad (JWKS y perfil), y atar dos usos distintos al mismo
    número haría que ajustar uno alterase el otro sin que nadie lo notara.
    """

    auth_jwks_min_refresh_seconds: int = 60
    """Espera mínima entre refrescos del JWKS ante un ``kid`` desconocido.

    Evita que un token forjado con un ``kid`` inventado provoque una
    descarga del JWKS por petición.
    """

    # ---------------------------------------------------------------
    # Autorización (Supabase ELSA)
    # ---------------------------------------------------------------

    permissions_backend: PermissionsBackend = PermissionsBackend.MEMORY
    """Almacén de permisos. ``memory`` solo es válido en DEV."""

    database_url: SecretStr | None = None
    """Cadena de conexión a Supabase ELSA. Credencial exclusiva del servidor."""

    database_pool_min_size: int = 1
    database_pool_max_size: int = 10

    bootstrap_admin_token: SecretStr | None = None
    """Token del bootstrap del primer administrador. Sin él, queda deshabilitado."""

    # ---------------------------------------------------------------
    # Motor de embeddings (Bloque 4.2.a etapa C)
    #
    # Todo opcional, y por una razón operativa: ELSA tiene que arrancar en
    # Render Free **sin descargar ni cargar ningún modelo** (ADR 0013 §8).
    # Estas variables solo las lee quien construye el adaptador productivo
    # —las herramientas de operación—, nunca el arranque de la aplicación web.
    # ---------------------------------------------------------------

    embeddings_model_id: str | None = None
    """Identificador del modelo, p. ej. `BAAI/bge-m3`. Sin él no hay adaptador."""

    embeddings_revision: str | None = None
    """Commit o digest concreto de los pesos. `main` no se acepta (ADR 0013 §2)."""

    embeddings_dimension: int | None = None
    """Dimensión declarada. Se verifica contra lo que emite el modelo."""

    embeddings_normalized: bool = True
    embeddings_device: str = "cpu"
    """El piloto no tiene GPU; `cuda` se declara explícitamente o no se usa."""

    embeddings_batch_size: int = 16
    embeddings_document_prefix: str = ""
    embeddings_query_prefix: str = ""
    embeddings_composition_template: str = "context-v1"
    embeddings_family: str = ""
    embeddings_trust_remote_code: bool = False
    """Ejecutar código del repositorio del modelo no puede ser un descuido."""

    # ---------------------------------------------------------------
    # Runtime de generación (Bloque 4.5)
    #
    # El modelo NO se carga en este proceso. Vive en `llama-server`, que se
    # arranca aparte (ver `docs/llm-runtime.md`); aquí solo se declara dónde
    # escucha y con qué límites se le habla. Por eso el arranque de FastAPI
    # no depende de que exista: con el backend `disabled` —el valor por
    # defecto— no hay adaptador y el sistema lo declara en `/health/ready`.
    # ---------------------------------------------------------------

    llm_backend: LLMBackend = LLMBackend.DISABLED
    """Adaptador del puerto ``llm``. Sin él, ELSA no redacta: recupera y cita."""

    llm_base_url: str = "http://127.0.0.1:8080"
    """Dónde escucha ``llama-server``. Loopback salvo decisión explícita."""

    llm_model: str = "phi-4-mini-instruct"
    """Identificador **lógico** del modelo, el que queda en la auditoría.

    No es la ruta del archivo ni el nombre del repositorio de pesos: es el
    nombre con el que se responde «esto lo redactó tal modelo». La ruta del
    GGUF la conoce quien arranca el servidor, no la aplicación.
    """

    llm_model_path: Path | None = None
    """Ruta local del GGUF. **Solo la leen los scripts de arranque.**

    Depende de la máquina, así que nunca lleva valor en el repositorio, y el
    archivo tampoco entra en Git (``*.gguf`` está en ``.gitignore``). La
    aplicación web no la usa: si la usara, estaría a un paso de cargar el
    modelo dentro del proceso, que es justo lo que este bloque prohíbe.
    """

    llama_server_path: Path | None = None
    """Ruta del ejecutable ``llama-server``. **Solo la leen los scripts.**

    Igual que ``llm_model_path``: depende de la máquina, no se versiona y la
    aplicación web no la toca. Se declara aquí, y no solo en el script, para
    que exista un único sitio donde mirar cómo está configurado el runtime en
    esta máquina.
    """

    llm_timeout_seconds: float = 120.0
    """Plazo de una generación. En PC1 una respuesta RAG tarda decenas de segundos."""

    assistant_documents_timeout_seconds: float = 10.0
    """Plazo de la recuperación documental de ``assistant.ask`` (A05.1).

    Si vence, la respuesta sale igual con el BOM, el AMEF y Materiales, y el bloque
    documental se declara ``unavailable``: la consulta documental nunca tumba las demás.
    """

    assistant_semantic_enabled: bool = False
    """Canal semántico (BGE-M3) en ``assistant.ask``. **Apagado por defecto** (A05.0).

    Encendido, el modelo se carga **una sola vez al arrancar** el proceso, nunca dentro
    de una petición, y solo si la RAM disponible supera
    ``assistant_semantic_min_free_mb``. Si no se puede, la recuperación sigue con los
    canales exacto y léxico y lo declara.
    """

    assistant_semantic_min_free_mb: int = 5120
    """RAM disponible mínima para cargar BGE-M3 al arrancar (mismo umbral que R1.C)."""

    assistant_operation_min_free_mb: int = 1024
    """Margen de RAM **durante la operación** (A05.3), distinto del umbral de arranque.

    El umbral de arranque (``assistant_semantic_min_free_mb``) decide si cabe *cargar* un
    modelo. Este margen se comprueba antes de *cada* operación intensiva con el modelo ya
    cargado (recuperación semántica y, desde A05.2, generación): si la RAM disponible está por
    debajo, la operación no empieza y se declara ``memory_low``. Mismo límite que el criterio
    de parada de A05.0 (detener por debajo de 1 GB). Debe ser mayor que cero.
    """

    assistant_generative_enabled: bool = False
    """A05.2 mínimo (I01.3): redacción con Phi sobre la BOM publicada en ``assistant.ask``.

    Apagado por defecto. Exige ``llm_backend=llama_cpp`` y el canal semántico apagado (Phi sin
    BGE-M3). La respuesta solo se marca generada si Phi intervino y su texto superó la
    verificación (citas, códigos y cifras); si no, sale la respuesta determinista con su
    ``degradation``.
    """

    assistant_generation_timeout_seconds: float = 45.0
    """Plazo de la generación dentro de ``assistant.ask`` (A05.3, la usa A05.2).

    Si vence, la respuesta sale igual con el bloque documental, el BOM, el AMEF y Materiales,
    y la compuerta sigue ocupada hasta que la generación termine de verdad. Debe ser menor o
    igual que ``llm_timeout_seconds``, que acota la petición HTTP al LLM.
    """

    llm_health_timeout_seconds: float = 5.0
    """Plazo del sondeo de salud. **Corto, y aparte del de generación.**

    Lo usa ``/health/ready``, que es público, no lleva autenticación y evalúa
    las dependencias en serie. Heredar el plazo de una generación dejaría que
    cualquiera retuviera un worker dos minutos con una sola petición, y
    encima por una dependencia declarada no crítica. Es el mismo orden de
    magnitud que ``auth_timeout_seconds``.
    """

    llm_context_tokens: int = 2048
    """Contexto con el que se arranca el servidor. Lo aplica él, no la app.

    Se declara aquí porque es el número que hay que pasarle a ``llama-server``
    y porque limita cuánta evidencia tiene sentido enviar: con 4 GB de VRAM
    subirlo no es gratis.
    """

    llm_max_output_tokens: int = 512
    """Techo de la respuesta. Protege el tiempo de PC1, no una factura."""

    llm_temperature: float = 0.0
    """Cero: se quiere la misma respuesta ante la misma evidencia."""

    llm_concurrency: int = 1
    """Generaciones simultáneas permitidas. Debe coincidir con ``--parallel``."""

    llm_allow_remote: bool = False
    """Compatibilidad con configuración previa: true falla; 4.5 es solo local."""

    # ---------------------------------------------------------------
    # Almacenamiento privado de artefactos e ingesta
    # ---------------------------------------------------------------

    artifact_storage_backend: ArtifactStorageBackend = ArtifactStorageBackend.MEMORY
    """Adaptador del puerto ``artifact_storage``. ``memory`` solo es válido en DEV."""

    artifact_storage_root: Path | None = None
    """Directorio privado de artefactos. Obligatorio con el backend ``local``.

    Debe estar **fuera del repositorio**: guarda archivos internos de planta
    (XLSX de Ingeniería, exportes de SAP, imágenes de plano) que nunca pueden
    entrar en Git ni quedar expuestos por un servidor web.
    """

    ingestion_max_upload_bytes: int = 25 * 1024 * 1024
    """Tamaño máximo aceptado de un archivo subido."""

    ingestion_max_uncompressed_bytes: int = 200 * 1024 * 1024
    """Tamaño máximo al que puede expandirse un XLSX (bomba de descompresión)."""

    ingestion_max_archive_entries: int = 5_000
    """Número máximo de entradas dentro del paquete XLSX."""

    # ---------------------------------------------------------------
    # Chunking documental (Bloque 4.1)
    #
    # Son los límites del chunking estructural. Se exponen como
    # configuración —y se persisten con cada versión— porque el tokenizador
    # real no existe todavía: llega con el modelo de embeddings (Bloque
    # 4.2), y ajustarlos entonces debe ser cambiar un número, no reescribir
    # el chunker. Ver `docs/document-chunking.md`.
    # ---------------------------------------------------------------

    document_chunk_profile: str = "structural-v1"
    """Nombre del perfil de chunking. Queda registrado en cada versión."""

    document_chunk_target_tokens: int = 350
    """Tamaño al que apunta un chunk. Se cierra al superarlo."""

    document_chunk_max_tokens: int = 700
    """Techo duro. Por encima, la prosa se parte por frases."""

    document_chunk_min_tokens: int = 60
    """Por debajo, un chunk se fusiona con el anterior de su sección."""

    document_chunk_overlap_tokens: int = 50
    """Solape, solo en cortes provocados por el tamaño. 0 lo desactiva."""

    document_chunk_chars_per_token: int = 4
    """Divisor de la estimación de tokens mientras no haya tokenizador real."""

    # ---------------------------------------------------------------
    # Interfaz web y demostración (Bloque 3)
    # ---------------------------------------------------------------

    web_ui_enabled: bool = True
    """Sirve la interfaz web estática desde el propio backend.

    El piloto no tiene proceso de compilación: son archivos estáticos que
    FastAPI publica en la raíz. Se puede apagar para exponer solo la API.
    """

    demo_seed: bool = False
    """Siembra datos **sintéticos** al arrancar. Solo válido en DEV.

    Los datos no proceden de la planta. La siembra además se niega a
    escribir sobre cualquier almacén que no sea el de memoria: datos de
    demostración dentro de una base real serían indistinguibles de datos
    reales al día siguiente.
    """

    contribution_max_attachments: int = 5
    """Máximo de adjuntos por aporte o por mensaje de chat."""

    contribution_max_attachment_bytes: int = 50 * 1024 * 1024
    """Tamaño máximo sumado de los adjuntos de un aporte o mensaje."""

    contribution_max_audio_seconds: int = 300
    """Duración máxima de una nota de voz. El navegador además se autodetiene."""

    # ---------------------------------------------------------------
    # Control de abuso
    # ---------------------------------------------------------------

    rate_limit_enabled: bool = True
    rate_limit_requests_per_minute: int = 60
    """Máximo de solicitudes por usuario y minuto. 0 = sin límite."""

    rate_limit_max_concurrent_requests: int = 5
    """Máximo de solicitudes simultáneas por usuario. 0 = sin límite."""

    max_sessions_per_user: int = 0
    """Máximo de sesiones ELSA simultáneas por usuario. 0 = sin límite.

    Solo es aplicable si el JWT trae un identificador de sesión fiable; ver
    la limitación documentada en ``docs/security.md``.
    """

    session_idle_timeout_seconds: int = 1800
    """Inactividad tras la cual una sesión deja de contar como activa."""

    # ---------------------------------------------------------------
    # Relay Render–PC1 (D2.2, ADR 0031)
    # ---------------------------------------------------------------

    relay_enabled: bool = False
    """Habilita el relay y monta sus rutas. Apagado por defecto (fail-closed):
    con él apagado no existe ninguna ruta de nodo."""

    relay_node_id: str | None = None
    """Identidad configurada del único nodo del piloto. Obligatoria si el relay
    está habilitado."""

    relay_node_token_sha256: SecretStr | None = None
    """SHA-256 (hex, 64 caracteres) del secreto del nodo. Render guarda solo el
    hash; el secreto crudo vive únicamente en PC1."""

    relay_node_token_sha256_previous: SecretStr | None = None
    """Hash anterior opcional, para rotar el secreto sin corte."""

    relay_node_ttl_seconds: float = 45.0
    """Sin señal del nodo durante este tiempo, el nodo pasa a OFFLINE."""

    relay_long_poll_seconds: float = 25.0
    """Espera máxima de un poll. Debe ser menor que el TTL del nodo."""

    relay_request_ttl_seconds: float = 120.0
    """Vida máxima de una solicitud desde que se somete."""

    relay_max_pending: int = 16
    """Máximo de solicitudes vivas (en cola + en vuelo)."""

    assistant_execution_mode: AssistantExecutionMode = AssistantExecutionMode.LOCAL
    """``local`` ejecuta ``assistant.ask`` aquí; ``relay`` lo envía a PC1 y nunca
    lo ejecuta aquí, ni como respaldo (ADR 0033). ``relay`` exige
    ``ELSA_RELAY_ENABLED=true``."""

    # ---------------------------------------------------------------
    # Validadores
    # ---------------------------------------------------------------

    @field_validator("cors_origins", "auth_jwt_algorithms", mode="before")
    @classmethod
    def _split_comma_separated(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("cors_origins")
    @classmethod
    def _forbid_wildcard_origins(cls, origins: list[str]) -> list[str]:
        if not origins:
            raise ValueError("at least one explicit origin is required")
        for origin in origins:
            if "*" in origin:
                raise ValueError(f"wildcard origins are not allowed: {origin!r}")
            if not origin.startswith(("http://", "https://")):
                raise ValueError(f"origin must include an http(s) scheme: {origin!r}")
        return origins

    @field_validator("log_level")
    @classmethod
    def _validate_log_level(cls, value: str) -> str:
        level = value.upper()
        if level not in _LOG_LEVELS:
            raise ValueError(f"log level must be one of {sorted(_LOG_LEVELS)}, got {value!r}")
        return level

    @field_validator("auth_jwt_algorithms")
    @classmethod
    def _validate_algorithms(cls, values: list[str]) -> list[str]:
        if not values:
            raise ValueError("at least one signing algorithm must be accepted")
        normalized = [value.strip().upper() for value in values]
        for algorithm in normalized:
            if algorithm not in _SUPPORTED_ALGORITHMS:
                raise ValueError(
                    f"unsupported signing algorithm {algorithm!r}; "
                    f"allowed: {sorted(_SUPPORTED_ALGORITHMS)}"
                )
        return normalized

    @field_validator("materials_supabase_url", "auth_jwks_url")
    @classmethod
    def _validate_url(cls, value: str | None) -> str | None:
        """Valida una URL opcional, tolerando la variable declarada sin valor.

        Copiar ``.env.example`` a ``.env`` deja líneas como
        ``ELSA_AUTH_JWKS_URL=``. Eso significa «no configurada», no «URL
        vacía»: se interpreta como ausencia para que el valor derivado de
        ``ELSA_MATERIALS_SUPABASE_URL`` tome el relevo. Una URL no vacía y
        malformada se sigue rechazando.
        """
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            return None
        url = stripped.rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise ValueError(f"must include an http(s) scheme: {value!r}")
        return url

    @field_validator("auth_jwt_audience", "auth_jwt_issuer", "materials_api_key", "relay_node_id")
    @classmethod
    def _empty_string_is_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator(
        "auth_jwt_secret",
        "database_url",
        "bootstrap_admin_token",
        "relay_node_token_sha256",
        "relay_node_token_sha256_previous",
    )
    @classmethod
    def _empty_secret_is_none(cls, value: SecretStr | None) -> SecretStr | None:
        """Un secreto declarado sin valor es un secreto ausente.

        Es la diferencia entre «no hay token» y «el token es la cadena
        vacía». Sin esto, ``ELSA_BOOTSTRAP_ADMIN_TOKEN=`` —la línea que trae
        la plantilla— habilitaría el bootstrap y una comparación contra una
        cabecera ausente daría verdadera.

        Solo se descarta el valor si es vacío o son espacios; un secreto real
        se conserva tal cual, sin recortarlo.
        """
        if value is None:
            return None
        if not value.get_secret_value().strip():
            return None
        return value

    @field_validator("llm_base_url")
    @classmethod
    def _validate_llm_url(cls, value: str) -> str:
        """Comprueba que la URL sea utilizable. **No decide si es loopback.**

        Esa regla la aplica el adaptador, que es quien abre el socket: dejarla
        en un solo sitio evita que las dos capas acaben con listas distintas
        de lo que cuenta como «esta máquina».
        """
        url = value.strip()
        if not url.startswith(("http://", "https://")):
            raise ValueError(f"must include an http(s) scheme: {value!r}")
        # El recorte va después de comprobar el esquema: hacerlo antes
        # convierte `http://` en `http:` y el error dejaría de decir lo que
        # de verdad falta, que es el anfitrión.
        url = url.rstrip("/")
        if not urlsplit(url).hostname:
            raise ValueError(f"must include a host: {value!r}")
        return url

    @field_validator("llm_model")
    @classmethod
    def _validate_llm_model(cls, value: str) -> str:
        model = value.strip()
        if not model:
            raise ValueError("the logical model identifier cannot be empty")
        return model

    @field_validator("llm_model_path", "llama_server_path", mode="before")
    @classmethod
    def _empty_model_path_is_none(cls, value: object) -> object:
        """Declarada sin valor significa «esta máquina no lo declara»."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("artifact_storage_root", mode="before")
    @classmethod
    def _empty_path_is_none(cls, value: object) -> object:
        """``ELSA_ARTIFACT_STORAGE_ROOT=`` significa «no configurada»."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "ingestion_max_upload_bytes",
        "ingestion_max_uncompressed_bytes",
        "ingestion_max_archive_entries",
        "document_chunk_target_tokens",
        "document_chunk_max_tokens",
        "document_chunk_chars_per_token",
        "contribution_max_attachments",
        "contribution_max_attachment_bytes",
        "contribution_max_audio_seconds",
        "llm_context_tokens",
        "llm_max_output_tokens",
        "llm_concurrency",
        "relay_max_pending",
    )
    @classmethod
    def _positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("must be greater than zero")
        return value

    @field_validator(
        "auth_jwt_leeway_seconds",
        "auth_jwks_cache_seconds",
        "auth_jwks_min_refresh_seconds",
        "document_chunk_min_tokens",
        "document_chunk_overlap_tokens",
        "rate_limit_requests_per_minute",
        "rate_limit_max_concurrent_requests",
        "max_sessions_per_user",
        "session_idle_timeout_seconds",
    )
    @classmethod
    def _non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must not be negative")
        return value

    @model_validator(mode="after")
    def _validate_combinations(self) -> "Settings":
        is_dev = self.env is Environment.DEV

        if self.debug and not is_dev:
            raise ValueError("debug mode is only allowed in the DEV environment")

        if self.demo_seed and not is_dev:
            raise ValueError("the synthetic demo seed is only allowed in the DEV environment")

        if self.auth_provider is AuthProvider.FAKE and not is_dev:
            raise ValueError(
                "the fake authentication provider is only allowed in the DEV environment; "
                "set ELSA_AUTH_PROVIDER=supabase"
            )

        if self.permissions_backend is PermissionsBackend.MEMORY and not is_dev:
            raise ValueError(
                "the in-memory permissions backend is only allowed in the DEV environment; "
                "set ELSA_PERMISSIONS_BACKEND=postgres"
            )

        if self.auth_provider is AuthProvider.SUPABASE:
            self._validate_supabase_auth(is_dev=is_dev)

        if self.permissions_backend is PermissionsBackend.POSTGRES and self.database_url is None:
            raise ValueError(
                "ELSA_DATABASE_URL is required when the permissions backend is postgres"
            )

        if self.auth_timeout_seconds <= 0:
            raise ValueError("must be greater than zero")

        if not math.isfinite(self.materials_timeout_seconds) or self.materials_timeout_seconds <= 0:
            raise ValueError("ELSA_MATERIALS_TIMEOUT_SECONDS must be greater than zero")

        if self.artifact_storage_backend is ArtifactStorageBackend.MEMORY and not is_dev:
            raise ValueError(
                "the in-memory artifact storage is only allowed in the DEV environment; "
                "set ELSA_ARTIFACT_STORAGE_BACKEND=local"
            )
        if (
            self.artifact_storage_backend is ArtifactStorageBackend.LOCAL
            and self.artifact_storage_root is None
        ):
            raise ValueError(
                "ELSA_ARTIFACT_STORAGE_ROOT is required when the artifact storage is local"
            )
        if not math.isfinite(self.llm_timeout_seconds) or self.llm_timeout_seconds <= 0:
            raise ValueError("ELSA_LLM_TIMEOUT_SECONDS must be greater than zero")
        if (
            not math.isfinite(self.assistant_documents_timeout_seconds)
            or self.assistant_documents_timeout_seconds <= 0
        ):
            raise ValueError("ELSA_ASSISTANT_DOCUMENTS_TIMEOUT_SECONDS must be greater than zero")
        if self.assistant_semantic_min_free_mb < 0:
            raise ValueError("ELSA_ASSISTANT_SEMANTIC_MIN_FREE_MB must not be negative")
        if self.assistant_operation_min_free_mb <= 0:
            raise ValueError("ELSA_ASSISTANT_OPERATION_MIN_FREE_MB must be greater than zero")
        if (
            not math.isfinite(self.assistant_generation_timeout_seconds)
            or self.assistant_generation_timeout_seconds <= 0
            or self.assistant_generation_timeout_seconds > self.llm_timeout_seconds
        ):
            raise ValueError(
                "ELSA_ASSISTANT_GENERATION_TIMEOUT_SECONDS must be greater than zero and not "
                "exceed ELSA_LLM_TIMEOUT_SECONDS"
            )
        if self.assistant_generative_enabled:
            # A05.2 mínimo: Phi sin BGE-M3 (la convivencia no está acreditada en PC1).
            if self.llm_backend is LLMBackend.DISABLED:
                raise ValueError(
                    "ELSA_ASSISTANT_GENERATIVE_ENABLED requires ELSA_LLM_BACKEND=llama_cpp"
                )
            if self.assistant_semantic_enabled:
                raise ValueError(
                    "ELSA_ASSISTANT_GENERATIVE_ENABLED cannot be combined with "
                    "ELSA_ASSISTANT_SEMANTIC_ENABLED: Phi and BGE-M3 do not share PC1"
                )
        if (
            not math.isfinite(self.llm_health_timeout_seconds)
            or self.llm_health_timeout_seconds <= 0
        ):
            raise ValueError("ELSA_LLM_HEALTH_TIMEOUT_SECONDS must be greater than zero")
        if self.llm_allow_remote:
            raise ValueError("ELSA_LLM_ALLOW_REMOTE is forbidden: block 4.5 is local only")
        if not math.isfinite(self.llm_temperature) or self.llm_temperature < 0:
            raise ValueError("ELSA_LLM_TEMPERATURE cannot be negative")
        if self.llm_max_output_tokens >= self.llm_context_tokens:
            # La ventana la comparten el prompt y la respuesta. Pedir una
            # salida igual o mayor que el contexto no deja sitio para la
            # pregunta ni para las evidencias: el servidor no lo rechaza,
            # simplemente trunca, y el resultado es una respuesta sin
            # fundamento que parece normal.
            raise ValueError(
                "ELSA_LLM_MAX_OUTPUT_TOKENS must be smaller than ELSA_LLM_CONTEXT_TOKENS: "
                "the prompt and the answer share the same window"
            )
        if self.ingestion_max_uncompressed_bytes < self.ingestion_max_upload_bytes:
            raise ValueError(
                "ELSA_INGESTION_MAX_UNCOMPRESSED_BYTES cannot be smaller than "
                "ELSA_INGESTION_MAX_UPLOAD_BYTES"
            )

        self._validate_relay()

        # La coherencia de los límites del chunking la comprueba la propia
        # política, para que la regla viva en un solo sitio y no se puedan
        # separar.
        try:
            _ = self.chunking_policy
        except ValueError as error:
            raise ValueError(f"invalid document chunking limits: {error}") from None

        return self

    def _validate_relay(self) -> None:
        """Fail-closed: un relay habilitado nunca arranca sin autenticación.

        Con el relay apagado no se exige nada, salvo que el asistente no puede
        estar en modo ``relay``: no habría por dónde enviar la pregunta y no hay
        respaldo local (ADR 0033). Los mensajes nombran la variable
        pero jamás el valor recibido (es un hash de credencial).
        """
        if not self.relay_enabled:
            if self.assistant_execution_mode is AssistantExecutionMode.RELAY:
                raise ValueError(
                    "ELSA_ASSISTANT_EXECUTION_MODE=relay requires ELSA_RELAY_ENABLED=true"
                )
            return
        if self.relay_node_id is None:
            raise ValueError("ELSA_RELAY_NODE_ID is required when the relay is enabled")
        if re.fullmatch(NODE_ID_PATTERN, self.relay_node_id) is None:
            raise ValueError("ELSA_RELAY_NODE_ID must match [A-Za-z0-9._-]{1,64}")
        if self.relay_node_token_sha256 is None:
            raise ValueError("ELSA_RELAY_NODE_TOKEN_SHA256 is required when the relay is enabled")
        for name, secret in (
            ("ELSA_RELAY_NODE_TOKEN_SHA256", self.relay_node_token_sha256),
            ("ELSA_RELAY_NODE_TOKEN_SHA256_PREVIOUS", self.relay_node_token_sha256_previous),
        ):
            if secret is None:
                continue
            if re.fullmatch(r"[0-9a-f]{64}", secret.get_secret_value()) is None:
                raise ValueError(f"{name} must be a lowercase hex SHA-256 (64 characters)")
        for name, seconds in (
            ("ELSA_RELAY_NODE_TTL_SECONDS", self.relay_node_ttl_seconds),
            ("ELSA_RELAY_LONG_POLL_SECONDS", self.relay_long_poll_seconds),
            ("ELSA_RELAY_REQUEST_TTL_SECONDS", self.relay_request_ttl_seconds),
        ):
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError(f"{name} must be greater than zero")
        if self.relay_long_poll_seconds >= self.relay_node_ttl_seconds:
            raise ValueError(
                "ELSA_RELAY_LONG_POLL_SECONDS must be smaller than ELSA_RELAY_NODE_TTL_SECONDS: "
                "the node must poll again before being considered offline"
            )

    def _validate_supabase_auth(self, *, is_dev: bool) -> None:
        if self.materials_supabase_url is None and (
            self.auth_jwks_url is None or self.auth_jwt_issuer is None
        ):
            raise ValueError(
                "ELSA_MATERIALS_SUPABASE_URL is required (or set both ELSA_AUTH_JWKS_URL "
                "and ELSA_AUTH_JWT_ISSUER explicitly)"
            )
        if self.materials_supabase_url is not None and not is_dev:
            if not self.materials_supabase_url.startswith("https://"):
                raise ValueError("must use https outside the DEV environment")
        if self.materials_api_key is None:
            raise ValueError(
                "ELSA_MATERIALS_API_KEY is required to check the user profile in Materiales"
            )
        algorithms = set(self.auth_jwt_algorithms)
        if algorithms & _SYMMETRIC_ALGORITHMS and self.auth_jwt_secret is None:
            raise ValueError(
                "ELSA_AUTH_JWT_SECRET is required when a symmetric algorithm (HS*) is accepted"
            )
        if algorithms & _ASYMMETRIC_ALGORITHMS and self.jwks_url is None:
            raise ValueError(
                "ELSA_AUTH_JWKS_URL (or ELSA_MATERIALS_SUPABASE_URL) is required for "
                "asymmetric verification"
            )

    # ---------------------------------------------------------------
    # Valores derivados
    # ---------------------------------------------------------------

    @property
    def jwks_url(self) -> str | None:
        """URL efectiva del JWKS de Materiales."""
        if self.auth_jwks_url is not None:
            return self.auth_jwks_url
        if self.materials_supabase_url is None:
            return None
        return f"{self.materials_supabase_url}/auth/v1/.well-known/jwks.json"

    @property
    def jwt_issuer(self) -> str | None:
        """Emisor esperado en el claim ``iss``."""
        if self.auth_jwt_issuer is not None:
            return self.auth_jwt_issuer
        if self.materials_supabase_url is None:
            return None
        return f"{self.materials_supabase_url}/auth/v1"

    @property
    def chunking_policy(self) -> ChunkingPolicy:
        """Política de chunking construida a partir de la configuración."""
        return ChunkingPolicy(
            name=self.document_chunk_profile,
            target_tokens=self.document_chunk_target_tokens,
            max_tokens=self.document_chunk_max_tokens,
            min_tokens=self.document_chunk_min_tokens,
            overlap_tokens=self.document_chunk_overlap_tokens,
            chars_per_token=self.document_chunk_chars_per_token,
        )

    @property
    def materials_rpc_base_url(self) -> str | None:
        """Base de las RPC PostgREST del contrato de inventario de Materiales."""
        if self.materials_supabase_url is None:
            return None
        return f"{self.materials_supabase_url}/rest/v1/rpc"

    @property
    def materials_profiles_url(self) -> str | None:
        """Endpoint PostgREST de la tabla ``perfiles`` de Materiales."""
        if self.materials_supabase_url is None:
            return None
        return f"{self.materials_supabase_url}/rest/v1/perfiles"


def load_settings(env_file: str | Path | None = ".env") -> Settings:
    """Carga y valida la configuración.

    Las variables de entorno reales tienen prioridad sobre ``env_file``.
    Lanza :class:`ConfigurationError` con un mensaje legible (una línea por
    variable afectada) si la configuración es inválida.
    """
    try:
        # `_env_file` es un kwarg de runtime de BaseSettings que la firma
        # sintetizada por mypy no declara.
        return Settings(_env_file=env_file)  # type: ignore[call-arg]
    except ValidationError as exc:
        raise ConfigurationError(_format_validation_error(exc)) from None


def _format_validation_error(exc: ValidationError) -> str:
    prefix = Settings.model_config.get("env_prefix", "")
    lines = ["Invalid application configuration:"]
    for error in exc.errors():
        loc = ".".join(str(part) for part in error["loc"]) or "settings"
        variable = f"{prefix}{loc}".upper()
        lines.append(f"  - {variable}: {error['msg']}")
    lines.append("See .env.example and docs/environment-variables.md.")
    return "\n".join(lines)
