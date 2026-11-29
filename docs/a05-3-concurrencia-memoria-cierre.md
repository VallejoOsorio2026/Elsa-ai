# A05 · subbloque A05.3 — Concurrencia, márgenes de memoria, plazos y degradación (cierre)

> Rama `claude/a05-assistant-rag`, sin push ni despliegue. Contrato para B:
> [`a05-contrato-frente-b.md`](a05-contrato-frente-b.md). Evidencia de la validación HTTP (fuera del repositorio):
> `%LOCALAPPDATA%\ELSA\a05\run-<fecha>\` y `%LOCALAPPDATA%\ELSA\batch\batch-<fecha>\`.

## 1. Objetivo
Que `assistant.ask` aguante peticiones simultáneas en PC1 sin agotar la RAM, y que declare siempre cuándo funciona a
medias, sin perder BOM, AMEF ni Materiales.

## 2. Alcance
- **Dentro (autorizado por Juan con ajustes):**
  - una sola operación intensiva a la vez y **sin cola**: `busy` inmediato;
  - margen de memoria durante la operación, distinto del umbral de arranque del modelo;
  - plazos de 10 s (recuperación) y 45 s (generación);
  - el plazo no libera la plaza mientras la operación siga consumiendo recursos;
  - validar por HTTP real el filtro documental de A05.1-P;
  - actualizar el contrato para B.
- **Fuera:** el modo generativo (A05.2), una cola o un servicio externo, Render, el relay y el ADR (A05.4).

## 3. Estado inicial
HEAD `7661817` (A05.1-P). La recuperación documental tenía su plazo de 10 s con `asyncio.timeout`, que **cancela** la
espera. Cancelar no detiene el hilo de `asyncio.to_thread` que calcula el embedding: con BGE-M3, una consulta vencida
seguía usando CPU y RAM, y otra podía empezar a la vez. No había límite de concurrencia ni comprobación de memoria
después del arranque.

## 4. Trabajo realizado
1. **`src/elsa/core/intensive_gate.py`** (`IntensiveGate`): compuerta de una plaza.
   - **Cuándo rechaza:** con la plaza ocupada → `BUSY` al instante, sin ejecutar nada; con RAM por debajo del margen
     → `MEMORY_LOW`; si la RAM no se puede leer, no empieza.
   - **Plazo:** vencido, devuelve `TIMEOUT` al momento. La operación **no se cancela** (`asyncio.shield`) y la plaza
     se libera solo cuando termina de verdad (`add_done_callback`). Un fallo tardío se recoge y se registra.
   - **Sin dependencias:** no importa adaptadores; la lectura de memoria se le inyecta.
2. **Configuración** (`config.py`, `.env.example`):
   - `ELSA_ASSISTANT_OPERATION_MIN_FREE_MB=1024`: margen de operación, que debe ser mayor que cero.
   - `ELSA_ASSISTANT_GENERATION_TIMEOUT_SECONDS=45`: debe ser mayor que cero y no superar `ELSA_LLM_TIMEOUT_SECONDS`.
   - Sin cambios: `ELSA_ASSISTANT_SEMANTIC_MIN_FREE_MB=5120` (umbral de arranque) y
     `ELSA_ASSISTANT_DOCUMENTS_TIMEOUT_SECONDS=10`.
3. **Contenedor:** una compuerta por proceso, `container.intensive_gate`.
4. **`assistant.ask`:**
   - **Con el canal semántico listo:** la recuperación pasa por la compuerta. `busy` y `memory_low` se declaran en
     `degradation`, con `documents.status = "unavailable"` y respuesta HTTP 200, y BOM, AMEF y Materiales intactos.
   - **Solo exacta + léxica:** no ocupa la compuerta, porque no es intensiva, y conserva su plazo de A05.1.
5. **Contrato para B:** motivos `busy` y `memory_low`, tabla de situaciones, y la indicación de no reintentar en bucle.
6. **Validación HTTP** (fuera del repositorio): lote `plans\a05-3.json` → `a05\run-a05-3.ps1`, incluido en la lista
   blanca de `run-batch.ps1`.

## 5. Decisiones
- **DECISIÓN TOMADA (Juan):**
  - sin cola, `busy` inmediato;
  - plazos de 10 s y 45 s activos;
  - no liberar la plaza durante una operación vencida;
  - umbrales de arranque y márgenes de operación diferenciados;
  - no reducir protecciones;
  - validar el filtro por HTTP real.
- **Técnica (Claude):**
  - intensiva = usa un modelo residente, así que la búsqueda léxica no ocupa la compuerta;
  - margen de 1024 MB, el mismo criterio de parada de A05.0;
  - RAM ilegible = no empezar;
  - `busy` y `memory_low` van dentro de una respuesta 200 y no como 429/503, porque el resto de la respuesta es
    válido (regla 9);
  - una plaza por proceso, porque PC1 arranca con un solo worker.
- **INFERENCIA:**
  - si un adaptador no acotara su duración, la compuerta quedaría ocupada (falla cerrada). Hoy la acotan el
    `command_timeout` de PostgreSQL y el plazo HTTP del LLM;
  - la recuperación de un único embedding está acotada por el cómputo.

## 6. Pruebas
- **`tests/test_intensive_gate.py`** (12): valor y liberación; `busy` inmediato sin ejecutar la segunda; `memory_low`;
  RAM ilegible; margen 0 rechazado; plazo con un hilo real que sigue ocupando la plaza hasta terminar; fallo
  inmediato y fallo tardío; valores por defecto y valores inseguros rechazados.
- **`tests/test_api_assistant_documents.py`** (+4):
  - una consulta simultánea recibe `busy` y conserva el BOM, y la respuesta supera la validación estricta del relay;
  - `memory_low` sin recuperar;
  - un plazo vencido deja la siguiente consulta en `busy` hasta que termina;
  - la búsqueda léxica no pasa por la compuerta.
- **Suite completa:** no se ejecutó, porque tarda más de 25 min en Windows. Queda para CI.

## 7. Comandos relevantes
```powershell
uv run pytest -q -p no:cacheprovider tests/test_intensive_gate.py tests/test_api_assistant.py tests/test_api_assistant_documents.py tests/test_api_assistant_availability.py tests/test_api_assistant_relay.py tests/test_assistant_relay_end_to_end.py tests/test_config.py tests/test_container_document_retrieval.py tests/test_answer_checks.py tests/test_llm_runtime_configuration.py
uv run ruff check src tests ; uv run ruff format --check src tests ; uv run mypy src
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\ELSA\batch\run-batch.ps1" -Plan a05-3
```

## 8. Resultados (HECHO MEDIDO)
- **pytest:** `250 passed, 2 warnings in 93.76s` (las advertencias son las conocidas de starlette y anyio).
- **ruff:** `All checks passed!`; 275 archivos ya formateados.
- **mypy:** solo los avisos conocidos de `src\elsa\bench\runner.py` (`RUSAGE_SELF` y un `type: ignore`), anteriores a
  A05.
- **Validación HTTP real:** **PENDIENTE**. En el momento del cierre había 1345 MB libres con Claude abierto, y BGE-M3
  exige más de 5120 MB para cargar. Se ejecuta con el lote `a05-3`; los resultados se añaden en la adenda.

## 9. Métricas
Las de memoria y latencia salen del lote `a05-3` (adenda). Sin cambios de memoria por la compuerta: un objeto por
proceso.

## 10. Aportes de Claude Code
Diseño e implementación de la compuerta, las pruebas, el contrato, este documento y el lote de validación.

## 11. Aportes de Codex
Ninguno.

## 12. Operaciones manuales y de PowerShell
- **Juan:** lanzar el lote `a05-3` en una ventana independiente, iniciar sesión con el **usuario de prueba** (no el
  administrador) y cerrar Claude para liberar RAM.
- **Escrituras en TEST:** ninguna.

## 13. Incidentes
1. Un heredoc de bash truncó el fragmento del script de validación. Se reescribió con la herramienta de archivos, sin
   efecto en el repositorio.
2. **Primer lanzamiento detenido antes de empezar:** el plan fijaba el HEAD `14bd6d3` y el commit de los docs lo movió
   a `8a1c249`. Se corrigió el plan. No se inició sesión ni se arrancó la API.
3. **Primera validación NO CONCLUYENTE** (`run-20261129-144828`, HECHO MEDIDO):
   - **Arranque:** con Claude cerrado había 5177 MB libres y el precheck del script pasó con 5134 MB.
   - **Coste de la API:** Python, FastAPI y los pools consumieron unos 170 MB antes de que el contenedor midiera, así
     que midió 4965 MB.
   - **Respuesta del contenedor:** declaró `memory_low` y no cargó BGE-M3. El umbral de arranque funcionó como debía.
     El script se detuvo sin consultas ni escrituras.
   - **Corrección (solo en el script, umbrales sin cambios):** antes de arrancar la API se exige un colchón de 300 MB
     sobre los 5120 MB. Se espera hasta 120 s a que Windows libere la memoria de Claude; si no llega, se para con la
     lista de los mayores consumidores.
4. **Segundo intento detenido: Claude seguía abierto** (`batch-20261129-145442`). Hubo inicio de sesión, pero el lote
   esperó 30 min a que se cerrara Claude y se detuvo sin consultas ni escrituras.
5. **Tercer intento detenido en el precheck** (`run-20261129-163835`, HECHO MEDIDO):
   - **Memoria:** con Claude cerrado había 4972 MB libres; al empezar el paso, 5127 MB; en el precheck del script,
     5028 MB, por debajo del umbral de 5120 MB.
   - **Mayores consumidores:** svchost (938 MB, agregado), MsMpEng (412 MB) y SearchApp (217 MB).
   - **Efecto:** el script se detuvo sin arrancar la API, sin consultas y sin escrituras. El umbral no se tocó.
   - **INFERENCIA:** en la sesión actual de Windows, PC1 no llega al umbral de arranque más el colchón de la API
     (unos 5420 MB). Para la validación HTTP hace falta un arranque limpio del equipo, o decidir cerrarla sin ella.

## 14–17. Git, ramas, commits y PR
- Rama `claude/a05-assistant-rag`.
- Commits locales:
  - `14bd6d3` feat(assistant): admit one intensive operation at a time with memory margins (A05.3);
  - y el de este documento.
- Sin push ni PR.

## 18. Migraciones
Ninguna.

## 19. Estado operacional final
- Configuración por defecto sin cambios de comportamiento: semántico apagado, por lo que la compuerta no actúa.
- Con `Start-ElsaMode.ps1 -Semantic`, la compuerta y el margen se aplican.
- Permiso D1: sigue activo (`grant-demo.ps1 -Revoke` para revertirlo).

## 20. Pendientes
1. Validación HTTP real (lote `a05-3`) y su adenda.
2. CI de la suite completa.
3. El ADR de A05.4, que debe recoger la compuerta, los motivos de degradación y los estados del validador de A04.1.
4. El redespliegue de Render, para que el relay transmita los campos nuevos. No está autorizado.

## 21. Siguiente bloque
A05.2 (modo generativo experimental): usará `intensive_gate.run(..., timeout_seconds=assistant_generation_timeout_seconds)`.
No empieza sin autorización.
