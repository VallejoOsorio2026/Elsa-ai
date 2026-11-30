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
- **Validación HTTP real: NO EJECUTADA.**
  - **Decisión:** Juan decidió cerrar A05.3 sin ella.
  - **Motivo:** en nueve intentos, PC1 (8 GB de RAM) no reunió memoria suficiente para cargar BGE-M3 con la API real.
    Ninguno llegó a hacer consultas. El detalle está en §13.
  - **Respaldo del cierre:** las pruebas deterministas de §6 y la validación HTTP del canal semántico de A05.1-S
    (`run-20261129-092457`, SATISFACTORIA con 5445 MB libres).
  - **Lo que queda sin acreditar por HTTP real:**
    - el filtro documental de A05.1-P con BGE-M3 cargado;
    - la respuesta `busy` ante dos consultas simultáneas.

## 9. Métricas
- **Latencia bajo BGE-M3:** no hay medidas, porque la validación HTTP no se ejecutó (§8).
- **Memoria disponible en PC1:** está en §13.
- **Coste de la compuerta:** sin cambios de memoria; es un objeto por proceso.

## 10. Aportes de Claude Code
Diseño e implementación de la compuerta, las pruebas, el contrato, este documento y el lote de validación.

## 11. Aportes de Codex
Ninguno.

## 12. Operaciones manuales y de PowerShell
- **Juan:**
  - lanzar el lote `a05-3` en una ventana independiente;
  - iniciar sesión con el **usuario de prueba** (no el administrador);
  - cerrar Claude y otros programas para liberar RAM, y reiniciar PC1.
  - Se repitió en los intentos de §13.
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
4. **Un lanzamiento detenido en la identidad:** el UUID escrito no era el del administrador. El lote se detuvo antes
   de iniciar sesión. Desde entonces la ventana rotula cada paso, indica la cuenta que toca y admite 3 intentos.
5. **Intentos posteriores** (HECHO MEDIDO). En ninguno se arrancó BGE-M3, se hicieron consultas ni se escribió en TEST,
   y el umbral no se tocó.

   | Registro | Situación | RAM libre (MB) | Parada |
   |---|---|---|---|
   | `batch-20261129-145442` | Claude seguía abierto | — | 30 min de espera a que se cerrara Claude |
   | `run-20261129-163835` | sin reiniciar | 5028 en el precheck | ≤ 5120 |
   | `run-20261129-164251` | sin reiniciar | 5012 en el precheck | ≤ 5120 |
   | `run-20261129-164540` | sin reiniciar | 5019 en el precheck | ≤ 5120 |
   | `run-20261129-165754` | cierre de programas: 4960 → 5221 | 5104 en el precheck | ≤ 5120 |
   | `run-20261129-170518` | reinicio + cierre: 5244 → 5288 | 5206 antes de la API; 5188 a los 120 s | < 5420 (NO CONCLUYENTE) |
   | `run-20261129-171225` | reinicio + cierre: 5386 → 5477 | 5342 antes de la API; 5326 a los 120 s | < 5420 (NO CONCLUYENTE) |

   - **Mayores consumidores con todo cerrado:** svchost (unos 940–1000 MB en conjunto), MsMpEng (260–410 MB), las
     ventanas de PowerShell del propio lote (unos 300 MB), SearchApp, que se reabre sola, explorer y AMDRSServ.
   - **Cierre de programas** (fuera del repositorio, en `run-batch.ps1`):
     - lo activa `"free_memory": true` en el plan, a propuesta de Juan;
     - se anuncia antes del `AUTORIZO` y cierra una lista cerrada de programas de usuario;
     - nunca toca procesos del sistema ni de seguridad, ni OneDrive ni Claude;
     - a los programas que pueden tener documentos solo les pide cerrar la ventana;
     - no consiguió cerrar AMDRSServ ni el Administrador de tareas, que se ejecutan con permisos elevados.
   - **INFERENCIA:**
     - con 8 GB, PC1 deja libres unos 5,2–5,5 GB en el mejor caso, y BGE-M3 exige más de 5120 MB en el momento de
       cargar, después de que la API haya arrancado;
     - el margen depende de cada arranque de Windows, así que la validación es posible pero no repetible a voluntad.
   - **Para quien la retome:**
     - el colchón de 300 MB del script es conservador: lo medido en el primer intento fue 170 MB (5134 → 4965);
     - el umbral de seguridad real es el de la API (5120 MB), que declara `memory_low` y no carga el modelo si no llega;
     - un equipo con más RAM evita el problema.

## 14–17. Git, ramas, commits y PR
- Rama `claude/a05-assistant-rag`.
- Commits locales:
  - `14bd6d3` feat(assistant): admit one intensive operation at a time with memory margins (A05.3);
  - `8a1c249`, `efa7138` y `1c97bdb`: este documento y el registro de los intentos;
  - y el commit final de este cierre.
- Sin push ni PR.

## 18. Migraciones
Ninguna.

## 19. Estado operacional final
- Configuración por defecto sin cambios de comportamiento: semántico apagado, por lo que la compuerta no actúa.
- Con `Start-ElsaMode.ps1 -Semantic`, la compuerta y el margen se aplican.
- Permiso D1: sigue activo (`grant-demo.ps1 -Revoke` para revertirlo).

## 20. Pendientes
1. **Validación HTTP real** (lote `a05-3`, listo y fijado al HEAD de este cierre), que hay que ejecutar en un equipo o
   arranque con más de 5420 MB libres:
   - el filtro de A05.1-P con BGE-M3 cargado;
   - la respuesta `busy` ante dos consultas simultáneas.
   El bloque se cierra sin ella por decisión de Juan.
   - **DECISIÓN TOMADA (Juan, 2026-11-29):**
     - acepta el cierre local de A05.3 con la validación HTTP pendiente;
     - las validaciones HTTP pendientes se ejecutarán **conjuntamente durante la integración final**;
     - se conservan los cambios, las evidencias de `%LOCALAPPDATA%\ELSA\`, el permiso D1 y el contrato para B.
2. CI de la suite completa.
3. El ADR de A05.4, que debe recoger la compuerta, los motivos de degradación y los estados del validador de A04.1.
4. El redespliegue de Render, para que el relay transmita los campos nuevos. No está autorizado.

## 21. Siguiente bloque
A05.2 (modo generativo experimental): usará `intensive_gate.run(..., timeout_seconds=assistant_generation_timeout_seconds)`.
**Aplazado** por decisión de Juan (2026-11-29). El Frente A queda en pausa y se retoma el Frente C. A05.2 no empieza sin
una autorización nueva.
