# Contrato de `assistant.ask` para el Frente B (A05.1, modo documental)

> **Propietario:** A (backend). **Consumidor:** B (`web/`). Validar este contrato **antes** de mostrar el bloque
> documental en la interfaz. Estado: **implementado en PC1 y probado contra TEST** (`claude/a05-assistant-rag`, sin
> desplegar en Render).

## 1. Endpoint (sin cambios)
`POST /api/v1/assistant/{domain}/{asset}/ask`, con `Authorization: Bearer <JWT de Materiales>` y el cuerpo
`{"question": "...", "attachments": []}`. La autorización se aplica **antes** de recuperar: sin permiso sobre el activo
responde 403 (o 404) y no se recupera nada. El identificador de la petición viaja en la cabecera **`X-Request-ID`**.

## 2. Campos existentes (sin cambios de significado)
`asset`, `asset_name`, `domain`, `engine` (`"literal_search"`), `engine_label`, `is_generated`, `published`, `source`,
`message`, `terms`, `codes`, `components`, `failure_modes`, `attachment_note` y `availability`. BOM, AMEF y Materiales
funcionan igual que antes.

## 3. Campos nuevos (todos opcionales; tipos JSON nativos)
```text
answer_mode: "documental"            # A05.1: siempre "documental". A05.2 podrá añadir "generativo_experimental".
documents: null | {
  status: "found" | "no_evidence" | "unavailable"
  message: str                       # texto listo para mostrar
  passages: [                        # 0..8, en orden de relevancia
    { marker: "D1".."D8", document_code, document_title, version: int,
      section: str|null, page_start: int|null, page_end: int|null,
      excerpt: str (<= 600 caracteres, extracto LITERAL), channels: ["exact"|"lexical"|"semantic"] }
  ]
  channels_queried: ["exact"?, "lexical", "semantic"?]
  evidence_strength: "sufficient" | "weak" | "none"
  filtered_reason: null | "identifier_not_in_evidence" | "off_topic_evidence"
                                     # por qué se descartaron los pasajes (status pasa a "no_evidence")
}
degradation: null | { reason: "semantic_unavailable" | "documents_unavailable" | "busy" | "memory_low", detail: str }
```
- `documents = null`: el nodo no tiene la recuperación documental configurada (por ejemplo, el backend en memoria).
  No es un error.
- Una respuesta típica pesa entre 4,5 y 5,3 KB, muy por debajo del límite de 256 KiB del relay.

## 4. Reglas de presentación (obligatorias)
1. **Los pasajes son extractos literales con su cita, no una respuesta redactada.** Hay que mostrarlos así, con
   documento, versión, sección y páginas. `is_generated` sigue siendo `false`.
2. **`evidence_strength = "weak"` → no concluyente.** Mostrar un aviso visible: «Pasajes relacionados; puede que no
   respondan exactamente a la pregunta».
   - **Desde el ajuste de pertinencia (A05.1-P)**, el backend descarta los conjuntos claramente ajenos y devuelve
     `no_evidence`, con `filtered_reason` y `passages: []`:
     - `identifier_not_in_evidence`: la pregunta nombra un código que no aparece en ningún pasaje;
     - `off_topic_evidence`: evidencia débil y ningún pasaje comparte un término de tema con la pregunta.
   - Mostrar `documents.message` («Encontré pasajes cercanos, pero ninguno trata de lo que preguntas…»). Es una
     ausencia de evidencia, no un error.
   - El filtro es **léxico y conservador**: basta un pasaje que trate el tema para conservar el conjunto. Puede
     quedar algún `weak` poco útil, que se sigue mostrando como no concluyente.
3. **`"sufficient"`:** hay coincidencia exacta (código) o acuerdo entre canales. Se pueden destacar.
4. **`no_evidence`:** mostrar `documents.message`. No es un fallo.
5. **`unavailable` o `degradation` presente:** mostrar el aviso de `detail` sin alarmar. BOM, AMEF y Materiales siguen
   siendo válidos (regla 9).
   - **Desde A05.3**, con el canal semántico activo, el nodo atiende **una sola consulta intensiva a la vez y no tiene
     cola**:
     - `busy`: otra consulta estaba en curso. `documents.status = "unavailable"`, sin pasajes, y la respuesta es **HTTP
       200** con BOM, AMEF y Materiales. La interfaz puede ofrecer «Reintentar» al cabo de unos segundos; **no debe
       reintentar sola en bucle**.
     - `memory_low`: la RAM libre del nodo estaba por debajo del margen de operación (1024 MB). Mismo tratamiento que
       `busy`.
     - Un plazo vencido (10 s) sigue llegando como `documents_unavailable`. Mientras la consulta vencida termina, las
       siguientes pueden recibir `busy`.
   - La búsqueda exacta y léxica sin modelo no pasa por esta compuerta.
6. **Valores desconocidos** de `answer_mode`, `status`, `reason` o `channels`: mostrarlos tal cual, sin romper la vista.
7. **Seguridad:** el `excerpt` llega con las vallas neutralizadas, pero **se inserta como texto, nunca como HTML**.
8. **Tiempo de espera:** entre 3,3 y 3,7 s por consulta con el canal semántico (la primera, unos 7 s). Plazo
   recomendado en la interfaz: **30 s**.

## 4 bis. Compuerta intensiva (A05.3)
| Situación | HTTP | `documents.status` | `degradation.reason` |
|---|---|---|---|
| Consulta atendida | 200 | `found` / `no_evidence` | `null` |
| Otra consulta intensiva en curso | 200 | `unavailable` | `busy` |
| RAM por debajo del margen de operación | 200 | `unavailable` | `memory_low` |
| Plazo de 10 s vencido | 200 | `unavailable` | `documents_unavailable` |

El plazo de generación (45 s) ya está configurado, pero solo se aplicará cuando exista el modo generativo (A05.2).

## 4 ter. Búsqueda de materiales por texto: `material_search` (I01, ADR 0040)

**Cuándo aparece:** solo si la pregunta empieza por `Buscar material:` (o `Buscar materiales:`). En cualquier otro
caso el campo vale `null`. Es aditivo: BOM, AMEF, `documents` y `availability` no cambian.

**Forma:** la de C03 v1, la misma que ya lee B03:

| Campo | Contenido |
|---|---|
| `call_status` | `OK` · `REJECTED` · `NO_ACTIVE_INVENTORY` · `UNAVAILABLE`, o `NOT_SENT` si ELSA no llamó a Materiales |
| `message` | Texto de ELSA para mostrar. Lo trae siempre, también con `UNAVAILABLE` y `NOT_SENT` |
| `reason` | Solo con `NOT_SENT`: `quantity_not_separable` (se pide reformular sin cantidad) o `invalid_length` |
| `inventory` | `version_number`, `loaded_at` (ISO 8601), `row_count`, `source_file_label`. Solo con `OK` |
| `search` | `query`, `applied_limit`, `has_more`, `confidence_level` (orientativo), `identification` (siempre `NOT_AUTHORITATIVE`) y `absence` (`reason`, `authoritative`, `basis`) cuando no hay candidatos |
| `candidates[]` | Cada uno: `rank`, `code` (cadena), `descripcion`, `unidad`, `material_antiguo`, `match_kind`, `total_disponible`, `total_comprometido` y `dado_de_baja`, estos tres como `{value, rule_reference, rule_verifiable}` (`value` de los totales es texto decimal), `location_count` y `requires_confirmation` (`lookup_material_by_code`) |

**Reglas de presentación:**
- Los candidatos son **sugerencias**: sin selección automática y sin reordenarlos.
- La confirmación se hace preguntando por el código exacto.
- `dado_de_baja` es una advertencia: no oculta el candidato.
- Con un estado distinto de `OK`, se muestra `message`.

**Estado real hoy:** la RPC 038 no está aplicada en el Supabase de Materiales. Con la fachada real, la respuesta será
`UNAVAILABLE` hasta que C la aplique.

## 5. Relay y Render
El relay valida `AskResponse` en modo estricto y **descarta los campos que no conoce** (ADR 0033 §4). Hasta que Render se
redespliegue con este modelo, el navegador remoto **no verá** `answer_mode`, `documents`, `degradation` ni
`material_search`. Ese redespliegue no forma parte de A05.1 ni de I01, y requiere autorización (R2 de
`docs/i01-integracion-final.md`).

## 6. Evidencia (PC1, TEST, usuario de prueba, BGE-M3 residente)
| Consulta | Estado / fuerza | Primer pasaje |
|---|---|---|
| ¿Cada cuánto hay que engrasar los rodamientos? | `found` / `weak` | D1: «2 Lubricación de rodamientos» (500 h y 750 h) ✔ |
| ¿Cuál es el juego axial admisible? | `found` / `weak` | D1: «3.1 Medición» (0,05 a 0,12 mm) ✔ |
| ¿Qué es el repuesto PRX-4471-B? | `found` / `sufficient` | D1: «7 Repuestos del conjunto» (exacto + léxico + semántico) ✔ |
| ¿Presión de inflado de los neumáticos? (no está en el corpus) | `found` / **`weak`** → con A05.1-P: **`no_evidence`**, `off_topic_evidence` | D1: «4 Par de apriete», de otro tema: se descarta |
| Activo `tampella` sin permiso | HTTP 403 | — ✔ |

Ningún pasaje de la versión 2 pendiente. Todas las respuestas superan la validación estricta del relay.

**Ajuste de pertinencia (A05.1-P), aplicado en seco sobre esos mismos pasajes reales**, más casos no vistos (`*`):
- **Se conservan:**
  - el engrase, el juego axial y PRX-4471-B;
  - «¿Con qué frecuencia se lubrican los cojinetes?»* (sinónimo);
  - «¿Qué holgura axial se permite en el eje?»* (sinónimo).
- **Pasan a `no_evidence`:**
  - los neumáticos y la potencia del motor* (`off_topic_evidence`);
  - el voltaje del tablero* (`off_topic_evidence`);
  - BOX-4471-B* (`identifier_not_in_evidence`).
