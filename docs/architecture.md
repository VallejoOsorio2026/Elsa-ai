# Arquitectura de ELSA

Este documento describe la arquitectura implementada hasta el Bloque 1 y las
fronteras previstas del sistema. Las reglas innegociables viven en
[`CLAUDE.md`](../CLAUDE.md); las decisiones cerradas, en [`docs/adr/`](adr/).

## Visión general

ELSA es un asistente corporativo para ingenieros de mantenimiento. El backend
(este repositorio) es la frontera principal del sistema: el navegador nunca se
comunica directamente con el LLM ni con la base de datos.

```
Frontend (elsa-ai.link)
        │  HTTPS + JWT (emitido por Supabase de Materiales)
        ▼
FastAPI (este repositorio)
  ├─ verifica el JWT contra el JWKS de Materiales (puerto auth)
  ├─ comprueba el perfil vigente en Materiales (puerto materials_identity)
  ├─ aplica los permisos propios de ELSA antes de recuperar nada
  ├─ orquesta recuperación de conocimiento y generación (bloques futuros)
  └─ accede a la base de ELSA con credencial de servicio
        │
        ├──► Supabase Materiales: JWKS + perfil propio  [adaptador real]
        ├──► Supabase ELSA (permisos y auditoría)       [adaptador real]
        ├──► llama-server local, Phi-4-mini (puerto llm) [adaptador real]
        ├──► Embeddings / OCR / Reranker (puertos)      [no configurados aún]
        └──► Fachada de Materiales (puerto materials)  [la fachada no existe: M1]
```

**Materiales = identidad. ELSA = autorización.** Materiales dice quién es cada
persona y si sigue habilitada; ELSA decide, por su cuenta y con su propio
modelo, qué puede consultar. Ver [ADR 0005](adr/0005-verificacion-real-del-jwt-de-materiales.md)
y [ADR 0006](adr/0006-modelo-minimo-de-autorizacion.md).

## Capas

| Capa | Ubicación | Responsabilidad |
|---|---|---|
| API | `src/elsa/api/` | HTTP: rutas versionadas (`/api/v1`), formato de error estándar, esquemas de respuesta |
| Dominio | `src/elsa/core/` | Lógica de negocio; importa puertos, nunca adaptadores |
| Puertos | `src/elsa/ports/` | Interfaces (`Protocol`) de toda dependencia externa reemplazable |
| Adaptadores | `src/elsa/adapters/` | Implementaciones concretas de los puertos; hoy solo *fakes* deterministas |
| Ingesta estructurada | `src/elsa/ingestion/` | Parsers de XLSX y HTM: reciben bytes, devuelven datos. Sin FastAPI ni base de datos |
| Conocimiento documental | `src/elsa/documents/` | Seccionado, chunking y validación. Sin FastAPI ni base de datos |
| Servicios | `src/elsa/services/` | Orquestación: el orden de los pasos de una ingesta y qué pasa cuando uno falla |
| Banco de pruebas | `src/elsa/bench/` | **Fuera del camino productivo.** Mide candidatos de embeddings; puede componer adaptadores concretos, y ningún módulo del runtime lo importa |
| Transversal | `config.py`, `logging.py`, `main.py` | Configuración validada, logging JSON con request-id, ensamblaje de la app |

Reglas de dependencia entre capas:

- `api` y `core` importan `ports`, nunca `adapters`.
- Los adaptadores reales se seleccionarán por configuración en `main.py`
  (composición), no por import directo desde el negocio.
- `core` no conoce FastAPI ni HTTP.

## Puertos definidos

| Puerto | Interfaz | Dependencia que abstrae |
|---|---|---|
| `auth` | `AuthPort.verify_token` | Verificación del JWT emitido por el Supabase de Materiales |
| `materials_identity` | `MaterialsIdentityPort.get_own_profile` | Perfil vigente del usuario en Materiales (tabla `perfiles`) |
| `knowledge` | `KnowledgeRepositoryPort` |
| `artifact_storage` | `ArtifactStoragePort` |
| `permissions` | `PermissionsRepositoryPort` | Modelo de autorización de ELSA (Supabase ELSA) |
| `abuse` | `AbuseGuardPort.acquire` / `release` | Control de abuso por usuario |
| `llm` | `LLMPort.complete` | Generación local: `llama-server` en loopback con Phi-4-mini (ADR 0018) |
| `embeddings` | `EmbeddingsPort.embed` + `dimension` | Modelo de embeddings |
| `ocr` | `OCRPort.extract_text` | Extracción de texto de imágenes (OCR) |
| `document_extraction` | `DocumentExtractionPort.extract` | Estructura de un documento: títulos, párrafos, listas, pasos, advertencias, tablas |
| `documents` | `DocumentRepositoryPort` | Conocimiento documental de ELSA (documentos, versiones, secciones, chunks) |
| `reranker` | `RerankerPort.rerank` | Reordenamiento de candidatos por relevancia |
| `materials` | `MaterialsPort.lookup_material_by_code` / `get_inventory_status` / `get_contract_descriptor` | Fachada contractual del Asistente de Materiales, con la forma de [ADR 0021](adr/0021-contrato-de-inventario-con-materiales.md) y el resultado tipado de [ADR 0028](adr/0028-forma-del-resultado-contractual-del-puerto-de-materiales.md) (sin duplicar su inventario) |

Cada puerto tiene un adaptador *fake* determinista usado por los tests de
contrato (`tests/test_contract_*.py`). Un puerto sin adaptador real no es deuda
técnica: es el diseño previsto (CLAUDE.md, sección 5).

`ocr` y `document_extraction` son puertos **distintos** a propósito. OCR
responde «qué texto hay en esta imagen»; la extracción documental responde
«qué estructura tiene este documento». Un motor puede resolver las dos cosas,
pero se reemplazan por separado: cambiar de OCR no debería obligar a cambiar
el chunking.

Adaptadores reales existentes (Bloque 1):

| Adaptador | Puerto | Qué hace |
|---|---|---|
| `SupabaseJwtAuthAdapter` | `auth` | Verifica el JWT con el JWKS de Materiales (o con secreto simétrico si el proyecto lo exige) |
| `SupabaseMaterialsIdentityAdapter` | `materials_identity` | Lee el perfil propio en PostgREST con el JWT del usuario |
| `PostgresPermissionsRepository` | `permissions` | Modelo de autorización y auditoría en Supabase ELSA |
| `InMemoryAbuseGuard` | `abuse` | Límites por usuario dentro del proceso |

Los adaptadores `fake` de `auth`, `materials_identity` y `permissions` **solo
se permiten en DEV**: la configuración se niega a arrancar con ellos en TEST.

## Cadena de confianza

`src/elsa/api/deps.py` impone un orden que no admite excepciones. Ningún
endpoint protegido puede saltárselo, porque la autorización es una dependencia
de FastAPI que se resuelve **antes** del cuerpo del handler:

```
1. Autenticar   Authorization: Bearer → verificar firma, exp, iss, aud, alg
2. Admitir      control de abuso sobre el usuario ya identificado
3. Vigencia     el perfil sigue activo en Materiales (fuente autoritativa)
4. Autorizar    cuenta activa en ELSA + permiso que cubra el alcance pedido
5. Endpoint     recién aquí se hace el trabajo
```

Nunca se recupera algo para después ocultarlo: una fuente no autorizada no
llega a entrar en el conjunto de recuperación. El LLM no participa en ninguno
de los cinco pasos.

## Modelo de autorización

`src/elsa/core/authorization.py` decide, sin conocer HTTP ni SQL:

- **DEFAULT DENY**: sin cuenta activa en ELSA y sin permiso explícito, se
  niega.
- El administrador de ELSA tiene acceso total.
- Un permiso de dominio (`equipment` vacío) cubre el dominio y cualquiera de
  sus equipos.
- Un permiso de equipo cubre **solo** ese equipo.
- Los alcances se normalizan (`Tampella` → `tampella`); son dato, no
  constantes de código.

El detalle del esquema está en [ADR 0006](adr/0006-modelo-minimo-de-autorizacion.md)
y en `supabase/migrations/`.

## Las dos clases de conocimiento

ELSA guarda dos clases de conocimiento y **no las trata igual**:

| | Estructurado (Bloque 2) | Documental (Bloque 4) |
|---|---|---|
| Qué | BOM, SAP, AMEF, S/O/D, códigos, cantidades, relaciones, activos, estados | Manuales, procedimientos, instructivos, documentación narrativa |
| Cómo se consulta | SQL, filtros exactos, relaciones | Recuperación por pasajes (Bloque 4.3) |
| ¿Se chunkea? | **No** | **Sí** |
| Ciclo de vida | `engineering_bom_versions` + `reviews` | `document_versions` + `document_version_events` |

Trocear un BOM para buscarlo por parecido destruiría la única forma fiable de
consultarlo: un código o una cantidad se responden con una consulta exacta,
no con un vecino más cercano. La separación completa, con la regla para
decidir de qué lado cae un dato dudoso, está en
[`knowledge-architecture.md`](knowledge-architecture.md) y en
[ADR 0010](adr/0010-conocimiento-estructurado-vs-documental.md).

Los dos modelos comparten el catálogo de dominios, los activos técnicos, el
catálogo de archivos originales y —sobre todo— el alcance `(dominio, equipo)`
del Bloque 1. **No hay un segundo modelo de permisos.**

En el conocimiento documental, la autorización se aplica **antes** de
recuperar por construcción y no por convención:
`DocumentRepositoryPort.list_published_chunks` exige los alcances
autorizados como argumento obligatorio, de modo que no existe una lectura
masiva de chunks sin alcance.

## Endpoints

| Endpoint | Requiere | Devuelve |
|---|---|---|
| `GET /api/v1/health/live` | — | El proceso responde |
| `GET /api/v1/health/ready` | — | Estado por dependencia |
| `GET /api/v1/me` | Identidad válida + cuenta activa en ELSA | Identificador externo, nombre, estado, si es administrador y alcances autorizados |
| `GET /api/v1/access/{domain}` | Permiso sobre el dominio | Sonda de autorización |
| `GET /api/v1/access/{domain}/{equipment}` | Permiso sobre ese equipo | Sonda de autorización |
| `POST /api/v1/admin/bootstrap` | JWT válido + `X-Bootstrap-Token` | Declara al primer administrador |
| `GET /api/v1/admin/users/{id}` | Administrador | Cuenta y permisos vigentes |
| `POST /api/v1/admin/users/{id}/grants` | Administrador | Otorga un permiso |
| `POST /api/v1/admin/users/{id}/grants/revoke` | Administrador | Revoca un permiso |
| `POST /api/v1/admin/users/{id}/status` | Administrador | Habilita o deshabilita en ELSA |
| `POST /api/v1/admin/users/{id}/admin` | Administrador | Otorga o retira la administración |
| `GET /api/v1/admin/audit` | Administrador | Auditoría de cambios administrativos |
| `POST /api/v1/relay/node/{register,poll,result}` | Credencial del **nodo** (`X-Elsa-Node-Token`), no JWT de usuario. Solo existen con `ELSA_RELAY_ENABLED=true` | Mensajes del protocolo V1 del relay Render–PC1 (ver «Acceso remoto híbrido») |

Las sondas `/access/...` no recuperan conocimiento: existen para poder
verificar la cadena de confianza de forma observable y desaparecerán cuando
lleguen los endpoints reales. La API administrativa es el mínimo para probar
el modelo; **no** es el Centro de Control.

## Health check en dos niveles

- `GET /api/v1/health/live`: el proceso responde. Sin dependencias. Siempre
  `200 {"status": "ok"}` mientras el proceso viva.
- `GET /api/v1/health/ready`: estado por dependencia y estado agregado.

Semántica del estado agregado (`src/elsa/core/health.py`):

| Situación | Estado | HTTP |
|---|---|---|
| Todas las dependencias `ok` | `ok` | 200 |
| Alguna dependencia no crítica caída o sin configurar | `degraded` | 200 |
| Alguna dependencia **crítica** caída | `down` | 503 |

Dependencias críticas: `auth` (el proveedor de identidad) y `database` (el
almacén de permisos). Con el adaptador real configurado y el JWKS de
Materiales inaccesible, readiness responde 503: sin proveedor de identidad
ELSA no puede autorizar a nadie. `/health/live` no depende de nada y sigue
respondiendo 200. Con los adaptadores *fake* de DEV, ambas se reportan como
`degraded`: sirven para desarrollar, no para operar.

Esta distinción hace cumplible la regla 14 de CLAUDE.md: con el LLM fuera de
servicio el sistema se reporta *degradado* y sigue sirviendo lo que no depende
de él, en lugar de declararse caído. Hoy (Bloque 0) ninguna dependencia tiene
adaptador real, así que todas reportan `not_configured` y el sistema queda
`degraded` de forma esperada. Una dependencia crítica *sin configurar* degrada
pero no tumba: `down` queda reservado a fallos reales de operación.

## Formato de error estándar

Toda respuesta de error de la API (`src/elsa/api/errors.py`) tiene la forma:

```json
{
  "error": {
    "code": "not_found",
    "message": "Not Found",
    "request_id": "6f9d3a4e-...",
    "details": [{"field": "query.number", "message": "..."}]
  }
}
```

- `code` es estable y apto para lógica del cliente; `message` es legible.
- Códigos de identidad y autorización: `unauthorized` (401),
  `account_disabled` (403, el perfil no está habilitado en Materiales),
  `elsa_access_denied` (403, sin cuenta activa en ELSA),
  `insufficient_permissions` (403, el alcance no está autorizado),
  `too_many_requests` (429, con `Retry-After`),
  `identity_provider_unavailable` y `permissions_store_unavailable` (503).
  Un fallo técnico **nunca** se convierte en 401.
- `details` solo aparece en errores de validación y describe la request del
  cliente, nunca el interior del servidor.
- Los errores no controlados devuelven `internal_error` con mensaje genérico;
  la traza completa queda en el log del servidor, asociada al `request_id`.

## Trazabilidad de requests

Un middleware (`src/elsa/logging.py`) asigna a cada request un identificador:
respeta un `X-Request-ID` entrante bien formado o genera un UUID4. El
identificador viaja en un `ContextVar`, aparece en todos los logs emitidos
durante la request y se devuelve en la cabecera `X-Request-ID` de la
respuesta. Los logs son JSON estructurado (una línea por evento).

## Ambientes

`ELSA_ENV` selecciona el ambiente lógico (`DEV` | `TEST`). Hay **un único**
proyecto Supabase remoto de ELSA: DEV trabaja con configuración local, fakes
y/o una base local, y TEST es el que usa el proyecto remoto. La configuración
impone esa separación: los adaptadores `fake` y el almacén de permisos en
memoria solo son válidos en DEV. La documentación interactiva (`/docs`) solo se expone
en DEV. CORS se declara explícitamente por ambiente, sin comodines.

## Conocimiento técnico (Bloque 2)

ELSA guarda conocimiento técnico de **Activos Técnicos**. El modelo es
genérico: Tampella es la primera fila, no una clase. El alcance de
autorización de un activo es `(domain, code)`, exactamente el par
`(dominio, equipo)` del Bloque 1, así que autorizar un activo no necesita un
segundo modelo de permisos.

### Dos fuentes que no se mezclan

```text
XLSX aprobado por Ingeniería          HTM exportado de SAP
  «cómo DEBÍA quedar el BOM»            «cómo SE VE SAP hoy»
            │                                   │
            ▼                                   ▼
   versión de Ingeniería  ────────►  snapshot histórico
      (publicable)          compara      (nunca publicable)
            │                                   │
            └───────────────┬───────────────────┘
                            ▼
                     RECONCILIACIÓN
              conserva AMBOS valores, no corrige
                            ▼
                     REVISIÓN HUMANA
```

Una diferencia entre las dos fuentes es evidencia de una **desviación**, no
prueba de cuál valor es correcto. Ninguna se corrige automáticamente.

El export de SAP puede no contener ninguna tabla HTML: la exportación de
lista produce líneas monoespaciadas con las columnas dibujadas con espacios.
El parser modela primero **líneas** y después interpreta su semántica; ver
`docs/ingestion-contract.md`.
**ELSA no escribe en SAP**: no inicia sesión, no ejecuta transacciones y no
envía cambios. Solo importa archivos exportados.

### Identidad del componente

`elsa.components` contiene un UUID interno permanente, el activo y el
subsistema. Nada más. Código SAP, nombre, plano y referencia son **atributos
o alias**, no identidad: todos cambian y ninguno puede partir la historia de
una pieza al cambiar. Un componente **sin código SAP es válido**.

El UUID interno no se muestra al usuario normal. Ver ADR 0007.

### Ciclo de vida de una versión

```text
RECEIVED → PROCESSING → PENDING_VALIDATION → APPROVED → PUBLISHED
                              │                            │
                              ▼                            ▼
                          REJECTED                    SUPERSEDED
```

`received` y `processing` pertenecen a la importación; una versión solo
existe si el parser terminó. Publicar es **atómico** y un índice parcial
hace imposible que un activo tenga dos versiones vigentes. La versión
anterior no se borra: queda `superseded` y sigue consultable.

### Capas nuevas

| Capa | Ubicación | Responsabilidad |
|---|---|---|
| Ingesta | `src/elsa/ingestion/` | Parsers puros, sin FastAPI ni base de datos |
| Dominio | `src/elsa/core/` | Emparejamiento, versionado, reconciliación, reglas de revisión |
| Servicios | `src/elsa/services/` | Orquestan puertos: en qué orden ocurre todo y qué pasa si falla un paso |
| Puertos | `src/elsa/ports/` | `knowledge`, `artifact_storage` |

Los bytes de los archivos originales viven detrás del puerto
`artifact_storage`, **nunca en PostgreSQL ni en Git**
(ver `docs/private-storage.md`).

### Revisor Técnico

Capacidad separada de la de administrador, con el mismo alcance
(dominio + equipo opcional) que los permisos de lectura. Revisar exige poder
leer; poder leer **no** habilita a revisar. Ver ADR 0009.

## Piloto de interfaz (Bloque 3)

### La interfaz es estática y la sirve el backend

`web/` son HTML, CSS y JavaScript sin compilar, publicados por FastAPI en
`/app` (`elsa.web`). No hay `npm`, ni bundler, ni segundo servidor. La
decisión sostiene el criterio de aceptación del proyecto: un clon limpio
levanta todo siguiendo solo el README.

El montaje va en `/app` y no en `/` a propósito. Un montaje en la raíz atrapa
toda ruta que no se haya registrado **antes** que él, de modo que un endpoint
añadido en un bloque futuro quedaría muerto sin aviso. La raíz redirige a
`/app/`. Hay un test que fija esa garantía.

Solo se publican dos árboles: `web/` y `assets/brand/`. El resto del
repositorio queda fuera del alcance del servidor de archivos.

### Tres capacidades, no una

| Capacidad | Dependencia | Dónde vive |
|---|---|---|
| Consultar | `RequireScope` | puerto `permissions` |
| Aportar | `RequireContributor` | puerto `contributions` |
| Revisar | `RequireReviewer` | puerto `permissions` |

Ninguna implica a las demás: tener acceso de lectura a un equipo no habilita a
añadirle conocimiento. La capacidad de aportar vive en el puerto
`contributions` y no en el de permisos porque es un concepto nuevo de este
bloque y el piloto todavía lo guarda en memoria; llevarlo al modelo de
autorización exigiría una migración del esquema que aún no toca.

### Un aporte pendiente no es conocimiento

`ContributionState` es `draft → pending → approved | rejected`. **No existe el
estado «publicado»**, y esa ausencia es el mecanismo: un aporte aprobado queda
marcado como válido, no pasa a ser conocimiento vigente. Publicar sigue siendo
una operación del BOM versionado, con su propia autoridad (ver «Ciclo de vida
de una versión»). La API de consulta del Bloque 2 no ve los aportes en ningún
estado.

Un adjunto enviado por el chat tampoco entra: el endpoint del asistente recibe
la **declaración** de los adjuntos —para poder aplicar los límites en el
servidor— pero no los archivos, así que no hay camino por el que puedan
almacenarse.

### El activo lo deciden los permisos

La interfaz no sabe sobre qué equipo trabaja hasta que el backend se lo dice.
`GET /api/v1/assets` cruza el catálogo de activos con los permisos de quien
pregunta y devuelve solo los autorizados; el cliente toma el único que haya,
o pide elegir entre varios y recuerda la elección **validándola** contra esa
lista en cada arranque. Recordar no autoriza.

Tampella es dato de la demostración —vive en `elsa.demo.seed`— y no aparece
en ninguna lógica reutilizable. Un valor de equipo escrito en el cliente
funciona mientras haya un solo equipo y es falso en cuanto haya dos, una
segunda planta o un usuario con otro alcance.

### Lo simulado se declara

Dos capacidades del piloto no existen todavía, y ninguna se disfraza:

- **Sin modelo de lenguaje en el chat del piloto.** `elsa.core.retrieval` busca literalmente los
  términos de la pregunta en el BOM y el AMEF publicados, y la respuesta se
  compone con una plantilla. Cada resultado dice qué término lo produjo. La
  respuesta lleva `engine` e `is_generated` para que el cliente no tenga que
  suponerlo.
- **Sin voz a texto.** El puerto `transcription` tiene un solo adaptador, que
  devuelve un marcador de posición y lo marca con `is_simulated`. No inventa
  contenido técnico: un párrafo verosímil producido sin haber oído nada
  acabaría aprobado y convertido en conocimiento del equipo. El audio, en
  cambio, se graba y se guarda de verdad, en el almacén privado de artefactos
  y servido tras la misma comprobación de permisos.

La bandera viaja con el aporte hasta la pantalla de revisión: quien aprueba
tiene que saber si el texto se reconoció o lo escribió una persona.

## Acceso remoto híbrido Render–PC1 (D2)

ELSA corre en PC1 (modelo local, conocimiento, Materiales detrás de ELSA) y el
ingeniero la usará desde un PC de PAPELSA. Render es el **extremo público e
intermediario**; PC1 **inicia todas las conexiones** y nunca acepta tráfico
entrante: sin puerto público, sin reenvío de puertos, sin regla de firewall
entrante, sin VPN ni túnel ([ADR 0029](adr/0029-arquitectura-hibrida-render-pc1-para-acceso-remoto.md)).

```
PC PAPELSA ── navegador / HTTPS ──► Render: relay/gateway (D2.2)
                                        ▲
                                        │ HTTPS long polling, iniciado por PC1
                                        │
                              PC1: agente outbound-only (D2.3)
                                        │ HTTP loopback (IP literal)
                                        ▼
                              PC1: ELSA local ─► conocimiento / Materiales / IA local
```

| Subbloque | Qué es | Implementado en código | Operativo en red real |
|---|---|---|---|
| D2.1 | Protocolo lógico V1 (`src/elsa/relay/protocol.py`, [ADR 0030](adr/0030-protocolo-relay-render-pc1-v1.md)) | **SÍ** | — (es contrato) |
| D2.2 | Relay/gateway en memoria en la app FastAPI (`src/elsa/relay/`, `src/elsa/api/v1/relay.py`, [ADR 0031](adr/0031-transporte-https-long-polling-relay-render-pc1-pilot-0-1.md)); apagado por defecto | **SÍ** | **NO**: no está desplegado en Render |
| D2.3 | Agente de PC1, proceso aparte `python -m elsa.agent` (`src/elsa/agent/`, [ADR 0032](adr/0032-agente-pc1-outbound-pilot-0-1.md)) | **SÍ** | **NO**: no está conectado a ningún Render |
| D2.4 | Integración usuario ↔ relay: la ruta pública `assistant.ask` en modo `relay` (`src/elsa/api/v1/assistant_relay.py`, [ADR 0033](adr/0033-modo-de-ejecucion-de-assistant-ask-local-o-relay.md)); `local` sigue siendo el default | **SÍ** | **NO**: Render real y PC1 real no están conectados |
| D2.5 | Modo ELSA: supervisor de PC1 que arranca ELSA local y el agente en orden, informa del estado y los detiene (`src/elsa/pc1/`, `scripts/*-ElsaMode*.ps1`, [ADR 0034](adr/0034-modo-elsa-operativo-pc1-pilot-0-1.md), [runbook](pc1-modo-elsa-runbook.md)) | **SÍ** | **NO**: la conectividad con el relay no se verifica |
| D2.6 | Habilitación controlada Render ↔ PC1: servicio Render dedicado al relay, un solo worker, token efímero del nodo; su límite es **NODE ONLINE**, sin `assistant.ask` remoto ([ADR 0035](adr/0035-despliegue-piloto-relay-render-y-credencial-del-nodo.md), [runbook](render-pc1-conexion-real-runbook.md)) | — (configuración y operación; sin código) | **SÍ, hasta NODE ONLINE**: ejecutado y validado en red real (estabilidad ≥ 20 min, OFFLINE/reconexión y restart de Render); sin `assistant.ask` remoto. Evidencia: [`d2-6-conexion-real-render-pc1-cierre.md`](d2-6-conexion-real-render-pc1-cierre.md) |

**Hoy no hay acceso remoto funcional para usuario final.** La cadena completa
—app pública en `relay`, relay, agente y ELSA local en `local`— está probada de
extremo a extremo en memoria (`httpx.ASGITransport`, sin red). D2.6 acreditó un
despliegue piloto real y una conexión real Render ↔ PC1 hasta NODE ONLINE,
incluyendo estabilidad, reconexión y recuperación ante restart; todavía no se ha
habilitado ni validado `assistant.ask` remoto ni acceso desde PAPELSA.

Reglas que la implementación hace cumplir:

- **No es un proxy genérico.** La única operación es `assistant.ask`; el
  agente construye por código fijo `POST /api/v1/assistant/{domain}/{asset}/ask`
  contra una base loopback validada (IP literal 127.0.0.0/8 o `::1`; nunca
  `localhost` ni una IP de red). Render no aporta host, URL, método ni
  cabeceras. `domain` y `asset` viajan como un único segmento codificado; `.`,
  `..`, separadores y caracteres de control se rechazan antes de llamar.
- **Dos credenciales separadas.** El token del nodo solo viene del entorno del
  proceso (un archivo de configuración que lo contenga impide arrancar) y solo
  viaja en `X-Elsa-Node-Token` hacia Render, que guarda únicamente su SHA-256.
  El token temporal del usuario viaja dentro del `Request` y solo se usa como
  `Authorization: Bearer` hacia ELSA local, que es quien autoriza (ADR 0002).
- **At-most-once sin replay.** El relay nunca vuelve a encolar lo despachado;
  una sesión vencida o reemplazada (`stale_session`) se retira y el agente
  registra un `node_session_id` nuevo tras una espera con backoff. Un resultado
  se calcula una vez y se transmite como mucho 4 veces; `assistant.ask` nunca
  se reejecuta por un ACK perdido.
- **Un modo por proceso, sin respaldo** (ADR 0033). `ELSA_ASSISTANT_EXECUTION_MODE`
  monta una sola de las dos rutas de `assistant.ask`. En `relay` esa ruta
  autentica (JWT y control de abuso) y **no** toca conocimiento, permisos ni
  Materiales: todo 403 de una pregunta viene de PC1. El resto de la API sigue
  sirviéndose en el proceso como antes; qué debe servir Render en `relay` queda
  para un bloque posterior (D2.5 se dedicó al Modo ELSA de PC1). La respuesta
  del nodo se valida como
  `AskResponse` antes de llegar al navegador y el `detail` del nodo nunca se
  expone. `relay` sin relay habilitado no arranca; la cabecera
  `X-Elsa-Relay-Hop` del agente impide la reentrada.
- **Señal de vida continua.** El agente mantiene un poll en vuelo mientras
  ELSA ejecuta; la ejecución local está acotada (por defecto 1 a la vez y 4 en
  espera) y `CANCEL` es *best effort*.
- **Estado solo en memoria**, en ambos extremos: sin base de datos, Redis ni
  disco. Un reinicio pierde la sesión y lo que estuviera en vuelo.

Las limitaciones aceptadas del piloto —poll perdido sin ACK, cancelación que
no detiene trabajo ya iniciado, reinicio de Render, proxy corporativo,
ocupación del puerto loopback— están en ADR 0031 §6 y ADR 0032 §3.

### Modo ELSA en PC1 (D2.5)

PC1 se opera con tres acciones —`Start-ElsaMode.ps1`, `Get-ElsaModeStatus.ps1`
y `Stop-ElsaMode.ps1`— sobre un supervisor en primer plano
(`python -m elsa.pc1`, [ADR 0034](adr/0034-modo-elsa-operativo-pc1-pilot-0-1.md)):

```text
START: preflight → ELSA local (127.0.0.1, local, sin relay) → readiness → agente → EN MARCHA
STOP:  agente → ELSA local
```

- **Perfil PC1 forzado.** Modo `local`, relay propio deshabilitado y debug
  apagado; el puerto sale de `ELSA_AGENT_LOCAL_BASE_URL` (IP exacta `127.0.0.1`).
- **Readiness local, no conectividad.** El agente solo arranca si
  `/health/ready` responde 200 (`ok` o `degraded`); la conexión con Render se
  declara siempre «NO VERIFICADA».
- **Propiedad por handle.** El supervisor solo detiene los procesos que lanzó;
  nunca por un PID leído de archivo. En Windows, un Job Object con
  `KILL_ON_JOB_CLOSE` impide hijos huérfanos si el supervisor muere.
- **Instancia única** con un bloqueo del sistema operativo; un puerto ocupado
  por un proceso ajeno hace fallar el arranque sin tocarlo.
- **Sin reinicio automático.** Si un hijo termina, se detiene el otro.
- **El token del nodo** solo llega al proceso del agente, por su entorno.
- Phi/llama.cpp no forma parte del Modo ELSA: `assistant.ask` no lo usa.

## Qué no existe todavía (a propósito)

OCR, reranking, agentes de IA, transcripción real, integración con el motor de
búsqueda de Materiales, IH06/IW13, Centro de Control y despliegue. Los
bloques anteriores dejan las fronteras preparadas (puertos, health por
dependencia, migraciones versionadas, cadena de confianza y modelo de
permisos) para que esos componentes lleguen sin romper la arquitectura.

La **capa de RAG existe** desde el Bloque 4.4
([`rag-generacion.md`](rag-generacion.md), [ADR 0017](adr/0017-generacion-fundamentada-y-citas-verificables.md))
y **ya tiene proveedor** desde el 4.5
([`llm-runtime.md`](llm-runtime.md), [ADR 0018](adr/0018-runtime-llm-local-phi-4-mini-y-llama-cpp.md)):
Phi-4-mini-instruct en GGUF Q4_K_M, servido por un `llama-server` persistente
que escucha solo en loopback. Ninguna API comercial participa.

Dos matices que conviene no perder de vista:

- **El modelo no vive en el proceso de FastAPI.** El backend arranca con el
  runtime apagado y lo declara en `/health/ready` como `degraded`: la
  generación no es una dependencia crítica. Por defecto
  `ELSA_LLM_BACKEND=disabled`, de modo que un clon limpio levanta el servidor
  y pasa la suite sin descargar ningún peso.
- **Todavía no hay endpoint HTTP que responda preguntas con el modelo.** El
  camino completo se ejerce desde la herramienta de operación
  (`python -m elsa.tools.llm_runtime ask`), sin interfaz. Exponerlo es de un
  bloque posterior.
- **`assistant.ask` sí devuelve la documentación publicada (A05.1, modo
  documental).** Además del BOM, el AMEF y Materiales, que no cambian, trae un
  bloque `documents` con hasta 8 pasajes citados del activo autorizado
  (recuperación híbrida; `answer_mode="documental"`, `is_generated=false`).
  Ningún modelo redacta nada. El canal semántico (BGE-M3) está **apagado por
  defecto** (`ELSA_ASSISTANT_SEMANTIC_ENABLED`): encendido, se carga una sola vez
  al arrancar y solo si la RAM lo permite; si no, exacto + léxico, declarado en
  `degradation`. Ver [`a05-0-memoria-convivencia-cierre.md`](a05-0-memoria-convivencia-cierre.md).

Los aportes del Bloque 3 se guardan **solo en memoria**: no hay adaptador de
PostgreSQL ni migración, y por tanto no sobreviven a un reinicio. Es lo
correcto para un piloto; cuando el flujo se dé por bueno, el adaptador real
llegará con su migración versionada, como el resto del esquema (ADR 0001).
