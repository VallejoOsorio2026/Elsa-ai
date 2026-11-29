# A05 · subbloque A05.1 — Modo documental de `assistant.ask` (cierre)

> **Cierre de A05.1, no de A05.** La evidencia está fuera del repositorio, en PC1:
> `%LOCALAPPDATA%\ELSA\a05\evidencia-d1\` (permiso D1) y `%LOCALAPPDATA%\ELSA\a05\smoke-20261129-090931\` (prueba real).

## 1. Objetivo
Que `assistant.ask` devuelva pasajes citados de la documentación publicada del activo autorizado sin que intervenga
ningún modelo, con BOM, AMEF y Materiales intactos, y que funcione aunque Phi y BGE-M3 no estén disponibles.

## 2. Alcance
- **Entró:**
  - el bloque `documents`, `answer_mode` y `degradation` en `AskResponse`;
  - la recuperación documental en el contenedor, con el canal semántico opcional;
  - `HybridRetrievalService` sin embeddings;
  - las pruebas;
  - el permiso de demostración D1;
  - la prueba real en PC1.
- **Fuera:** el modo generativo (A05.2), la cola y la RAM de generación (A05.3), el contrato con B y el ADR (A05.4),
  Render, la interfaz y cualquier cambio en la recuperación o sus umbrales.

## 3. Estado inicial
`claude/a05-assistant-rag` @ `d7943ab` (cierre de A05.0). `assistant.ask`: búsqueda literal sobre BOM/AMEF y Materiales.

## 4. Trabajo realizado
1. Commit `4779b67`, `feat(assistant): add the documental mode to assistant.ask (A05.1)`.
2. **D1:** permiso `mantenimiento/prensa-ejemplo` concedido en TEST mediante la API de administración (`grant-demo.ps1`).
3. **Inicio de sesión:** con el mecanismo existente, Supabase Auth de Materiales, correo y contraseña ocultos y clave
   publicable (`supabase-login.ps1`). Los tokens solo viven en memoria y la sesión se cierra al terminar.
4. **Prueba real** (`ask-smoke.ps1`): 4 consultas autorizadas y 1 sin permiso.

## 5. Decisiones (DECISIÓN TOMADA por Juan, salvo indicación)
- Modo documental por defecto; canal semántico **apagado por defecto** (prioridad a BGE-M3 sobre Phi si no conviven).
- Nada se carga dentro de una petición HTTP.
- D1 limitado a `mantenimiento/prensa-ejemplo` para el usuario de prueba `0f81ed70…`.
- **Técnica (Claude):** el `request_id` va en la cabecera `X-Request-ID` y en los logs, **no** en el cuerpo. Una prueba
  de extremo a extremo existente demostró que en el cuerpo rompía la igualdad entre la respuesta local y la del relay.
- **Técnica (Claude):** los marcadores documentales son `D1…D8`, distintos de los `E1…` de la generación.

## 6. Pruebas
- **Nuevas:** `tests/test_api_assistant_documents.py` (10) y `tests/test_container_document_retrieval.py` (4).
  - Comprueban:
    - el alcance único del activo, sin recuperación cuando no hay permiso;
    - que BOM, AMEF y el mensaje no cambian;
    - que un almacén caído o lento queda `unavailable`, sin 500;
    - extractos de 600 caracteres como máximo, con las vallas neutralizadas;
    - que la falta de semántica se declara;
    - la validación estricta del relay;
    - la búsqueda híbrida sin embeddings;
    - el canal semántico apagado por defecto;
    - que con RAM baja BGE-M3 no se carga.
- **Afectadas:** 228 pruebas en verde, entre ellas `test_api_assistant*`, la del relay de extremo a extremo,
  `test_hybrid_retrieval`, `test_config` y `test_health*`.
- **Suite completa: detenida al 79 % sin fallos**, a los 28 minutos. **PENDIENTE: CI.**
- Ruff y format en verde. mypy: solo el aviso conocido de `bench/runner.py`, que aparece en Windows.

## 7. Comandos relevantes
`grant-demo.ps1` (con `-Revoke` como Ctrl+Z), `ask-smoke.ps1` y `run-d1-y-smoke.ps1`, en `%LOCALAPPDATA%\ELSA\a05\`.

## 8. Resultados (HECHO MEDIDO)

**D1** (`evidencia-d1\d1-grant-20261129-090220.log`):
```text
instantanea antes: {"grants_total": 1, "grants_active": 0, "active_scopes": [], ...}
sesion de administrador iniciada (9ae501b3..., is_admin=true)
respuesta de la API: HTTP 200
instantanea despues: {"grants_total": 2, "grants_active": 1, "active_scopes": ["mantenimiento/prensa-ejemplo"], ...}
VERIFICADO: 1 permiso activo nuevo mantenimiento/prensa-ejemplo para 0f81ed70..., otorgado por 9ae501b3...; ninguna otra fila cambio
```

**Prueba real** (`smoke-20261129-090931\log.txt`), con el usuario de prueba `0f81ed70…`:
```text
doc-1: no_evidence pasajes=0 canales=lexical fuerza=none 4,41s
doc-2: no_evidence pasajes=0 canales=lexical fuerza=none 1,75s
doc-3: found pasajes=1 canales=exact+lexical fuerza=sufficient 2,27s
doc-4: no_evidence pasajes=0 canales=lexical fuerza=none 1,75s
sin permiso: HTTP 403 (esperado)
relay strict validation: PASS
resultado: 0 fallos
```
- El contrato se cumple en las 4: `answer_mode=documental`, `is_generated=false`, sin pasajes de la v2.
- El 403 sobre `tampella` es correcto.
- Todas las respuestas pasan la validación estricta del relay.
- La API arrancó en unos 7 s, con `semantic_status=disabled`.

## 9. Métricas
| Medida | Valor |
|---|---|
| Latencia por consulta (con la API caliente) | 1,75–2,27 s; la primera, 4,41 s |
| Tamaño de la respuesta | 1 364 bytes (doc-3); muy por debajo de 256 KiB |
| Memoria | Sin modelos cargados (canal semántico apagado) |

## 10. Aportes de Claude Code
Sesión A-S01: código, pruebas, scripts de PC1 y este cierre.

## 11. Aportes de Codex
Nada que registrar.

## 12. Operaciones manuales y de PowerShell
Juan confirmó `GRANT prensa-ejemplo` e introdujo las credenciales ocultas de las dos cuentas: la del administrador para
D1 y la del usuario de prueba para la consulta.

## 13. Incidentes
1. **Recuperación insuficiente sin el canal semántico (HALLAZGO FUNCIONAL).**
   - Solo respondió la pregunta con un código (doc-3, por el canal exacto).
   - doc-1 y doc-2 tienen respuesta en el corpus y salieron `no_evidence`.
   - **Causa (HECHO DEL REPOSITORIO):** el canal léxico usa `websearch_to_tsquery('spanish', …)`, que exige **todos** los
     términos en el mismo fragmento. «¿Cuál es el juego axial admisible de la prensa?» no encuentra el fragmento porque
     «prensa» no está en él.
   - Es el diseño existente (Bloque 4.3), ya visible en S0 de R1.D, y no lo introduce A05.1. **No se cambia aquí:**
     es un cambio de recuperación que requiere decisión.
2. **Primeros intentos de D1 rechazados (HTTP 403):** se usó la cuenta de prueba como administradora. Se añadió una
   comprobación previa del rol (`GET /me`) y recuadros que nombran la cuenta pedida.
3. **Error del script de la prueba:** `$api` (el proceso) sobrescribía `$Api` (la URL), porque PowerShell no distingue
   mayúsculas. Se corrigió y no afectó a TEST.
4. La suite completa supera los 25 minutos en Windows.

## 14–17. Git, ramas, commits y PR
- `claude/a05-assistant-rag`: `d7943ab` (cierre de A05.0), `4779b67` (A05.1) y este cierre.
- Sin push ni PR.

## 18. Migraciones
Ninguna.

## 19. Estado operacional final
| Pieza | Estado |
|---|---|
| `assistant.ask` modo documental | **Operativo en PC1 contra TEST**, con el contrato verificado |
| Recuperación útil para preguntas en lenguaje natural | **Insuficiente** sin el canal semántico (§13.1) |
| Permiso D1 | **Activo**: `mantenimiento/prensa-ejemplo` → `0f81ed70…`. Ctrl+Z: `grant-demo.ps1 -Revoke` |
| BOM, AMEF y Materiales | Sin cambios (pruebas existentes en verde) |
| Render y el relay | Sin desplegar. El relay descartará los campos nuevos hasta el redespliegue (ADR 0033 §4) |

## Adenda (2026-11-29): prueba funcional con BGE-M3 residente (A05.1-S) — SATISFACTORIA

**Autorizada por Juan para la prueba funcional en PC1.** API real con `ELSA_ASSISTANT_SEMANTIC_ENABLED=true`
**solo en ese proceso**. La configuración por defecto (canal semántico apagado) no cambia, Phi no se arrancó y el canal
léxico no se tocó.

- **Ejecución:** `run-batch.ps1 -Plan a05-1s`. Evidencia en `batch-20261129-092343` y `a05\run-20261129-092457`.
  Intervención: el UUID, la autorización, una sola cuenta (el usuario de prueba) y cerrar Claude.

**Resultados (HECHO MEDIDO):**
```text
API lista en 43.8 s; canal semantico: ready
engrase: found fuerza=weak canales=lexical+semantic 6,89s top=D1 prensa-manual@v1 [2 Lubricacion de rodamientos] {semantic}
juego-axial: found fuerza=weak canales=lexical+semantic 3,48s top=D1 prensa-manual@v1 [3.1 Medicion] {semantic}
prx: found fuerza=sufficient canales=exact+lexical+semantic 3,69s top=D1 prensa-manual@v1 [7 Repuestos del conjunto] {exact+lexical+semantic}
sin-evidencia: found fuerza=weak canales=lexical+semantic 3,34s top=D1 prensa-manual@v1 [4 Par de apriete] {semantic}
sin-permiso: HTTP 403
estabilidad: 12 consultas, 0 errores, p50 3,31s, max 3,64s, viva=True; API privada 3097 -> 3098 MB; RAM min 3418 MB; pagefile max 241 MB
```

**Pertinencia (revisión manual de los tres primeros pasajes):**
- **Engrase:** D1 y D2 contienen 500 h y 750 h, y la grasa. Correcto.
- **Juego axial:** D1 contiene «0,05 a 0,12 mm» y el instrumento; D2 y D3, la corrección relacionada. Correcto.
- **PRX-4471-B:** D1 es la tabla de repuestos, encontrada por los tres canales. Correcto.
- **Sin evidencia: limitación.** La búsqueda semántica siempre devuelve vecinos, así que el estado es `found` con fuerza
  `weak` y 8 pasajes de otro tema (pares de apriete). No se presenta como respuesta ni hay nada generado, pero la
  interfaz tiene que mostrarlo como **no concluyente** (contrato §4.2).
- Ningún pasaje de la v2. El 403 sin permiso es correcto.

**Memoria (física frente a comprometida):**
- La API con BGE-M3 tiene un conjunto de trabajo de 1915–1929 MB y una memoria comprometida de 3086–3098 MB.
- La RAM disponible pasó de 5445 a 3418–3465 MB: unos **2,0 GB físicos** para la API con BGE-M3.
- Sin crecimiento en 12 consultas (+1 MB) y sin crecimiento del pagefile.

**Artefacto de la prueba (INFERENCIA):** los ficheros `q-*.response.json` muestran «NÂ·m». Es UTF-8 leído como
Latin-1 por `Invoke-WebRequest` de PowerShell 5.1, que no ve `charset` en `application/json`. Un navegador decodifica
JSON como UTF-8. Hay que comprobarlo en la interfaz (B).

**Contrato para B:** [`a05-contrato-frente-b.md`](a05-contrato-frente-b.md).

## Adenda 2 (2026-11-29): ajuste de pertinencia documental (A05.1-P) — autorizado por Juan

- **Qué hace:** sobre el conjunto recuperado, sin modelo, se reutilizan los controles de A04.1.
  - `missing_identifiers`: si el código preguntado no aparece en ningún pasaje, `no_evidence` con
    `filtered_reason=identifier_not_in_evidence`.
  - `off_topic`, **solo con evidencia `weak`**: si ningún pasaje comparte un término de tema con la pregunta,
    `no_evidence` con `filtered_reason=off_topic_evidence`.
  - No filtra pasaje a pasaje: basta un pasaje pertinente para conservar el conjunto. `sufficient` nunca pasa por el
    segundo filtro.
- **Cambio en A04.1 (`drop_common=False`, solo en el modo documental):** un caso no visto («¿con qué frecuencia se
  lubrican los cojinetes?») se descartaba porque la regla de A04.1 ignora los términos presentes en la mayoría de los
  pasajes. En el modo documental, ese término indica precisamente que el conjunto trata del tema. Los nombres del equipo
  y del documento ya se excluyen por la procedencia. La generación (A04.1) conserva el criterio original.
- **Pruebas:** 7 nuevas en `test_api_assistant_documents.py` y 1 en `test_answer_checks.py`, con textos genéricos
  inventados. 182 pruebas afectadas en verde. Ruff limpio; mypy solo marca el aviso conocido de `bench/runner.py`.
- **Comprobación en seco sobre los pasajes reales de A05.1-S** (más casos no vistos, `*`):

| Pregunta | Resultado | ¿Correcto? |
|---|---|---|
| Engrase / juego axial / PRX-4471-B | se conservan | ✔ |
| Neumáticos | `no_evidence` (`off_topic_evidence`) | ✔ |
| ¿Con qué frecuencia se lubrican los cojinetes?* | se conservan | ✔ (sinónimo) |
| ¿Qué holgura axial se permite en el eje?* | se conservan | ✔ (sinónimo) |
| ¿Qué es el repuesto BOX-4471-B?* | `no_evidence` (`identifier_not_in_evidence`) | ✔ |
| ¿Potencia del motor?* / ¿voltaje del tablero?* | `no_evidence` (`off_topic_evidence`) | ✔ |

- **Limitación (INFERENCIA):** el filtro es léxico, por raíz de 6 letras. Un sinónimo sin ninguna raíz común con los
  pasajes, o una pregunta en español contra pasajes solo en inglés, se descartaría.
- **Perfil operativo de PC1:** `scripts\Start-ElsaMode.ps1 -Semantic`.
  - Fija el canal semántico **solo en esa sesión** (el `.env` y la configuración global no cambian) y se niega si
    llama-server está en marcha.
  - El contenedor aplica su umbral de 5120 MB.
  - Atajo local con avisos de RAM: `%LOCALAPPDATA%\ELSA\pc1\Start-ElsaMode-Semantico.ps1`.
  - **No se ha ejecutado** con el agente.

## 20. Pendientes
1. **Recuperación en lenguaje natural:** resuelta con el canal semántico y el ajuste de pertinencia (adendas 1 y 2).
   Queda pendiente validar en vivo el ajuste de pertinencia y decidir si `-Semantic` pasa a ser el modo habitual de PC1.
2. **Opciones anteriores, que quedan como alternativa:**
   - **(a)** encender el canal semántico en PC1. Ya existe, pero exige más de 5 GB libres al arrancar y BGE-M3
     ocupa unos 2 GB;
   - **(b)** cambiar la semántica del canal léxico a OR con ranking. Es un cambio de recuperación y necesita un ADR.
2. CI de la suite completa.
3. A05.2 (modo generativo experimental), A05.3 (cola y RAM) y A05.4 (contrato con B y ADR).
4. Medir la API y el agente (pendiente de A05.0).

## 21. Siguiente bloque
Antes de A05.2, decidir el pendiente 1: sin recuperación útil, el modo generativo no tiene evidencia que redactar.
