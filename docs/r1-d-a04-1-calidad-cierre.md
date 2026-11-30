# R1.D · subbloque A04.1 — Calidad de la generación con Phi en PC1 (cierre)

> **Cierre del subbloque A04.1 de R1.D, no de R1.D.** La evidencia vive fuera del repositorio, en PC1:
> `%LOCALAPPDATA%\ELSA\batch\batch-20261129-075056` (`informe.md`, `informe.json`) y las carpetas
> `%LOCALAPPDATA%\ELSA\r1d\run-*` citadas.

## 1. Objetivo
Medir la generación fundamentada real (BGE-M3 + Phi-4-mini en PC1) sobre las 15 preguntas de R1.D y 9 de control, y
mejorar pertinencia, exactitud y abstención sin cambiar modelos, umbrales ni criterios.

## 2. Alcance
- **Entró:** runtime de llama.cpp, ejecución secuencial, presupuesto de tokens, caché de prompts, cambios de prompt,
  controles deterministas del validador, conjunto de control y ejecutor por lotes.
- **Fuera:** `assistant.ask`, web, Render, cambios de modelo o de umbrales de recuperación, push y despliegue.

## 3. Estado inicial
R1.C cerrado: BGE-M3 activo, 29 vectores. `llama-server` ausente en PC1. Contexto histórico de 2048 tokens.

## 4. Trabajo realizado
1. Restauración de llama.cpp b10938 Vulkan (sha256 del zip verificado; RX 570 reconocida).
2. `run-r1d.ps1`, en dos fases secuenciales. Fase 1: BGE-M3, recuperación y contexto reales, guardados. Fase 2:
   Phi, con el `GroundedGenerationService` real sobre la evidencia guardada.
3. Contexto de 2560 tokens, porque 11 de las 15 no cabían en 2048.
4. Diagnóstico de memoria: la caché de prompts de llama-server (`--cache-ram`, 8192 MiB por defecto) crecía unos
   190 MB por pregunta. `-CacheRamMiB` en `Start-ElsaLlm.ps1` (`e0c4140`).
5. Prompt v1 (`47ea903`): regresión.
6. Controles deterministas y prompt corto (`c1c9534`).
7. Conjunto de control `bench/r1/evaluacion-control.json`: 9 preguntas nuevas.
8. Ejecutor por lotes `batch\run-batch.ps1`: identidad y autorización una sola vez, espera a que Claude se cierre,
   lista blanca de scripts y de códigos de salida, informe consolidado.

## 5. Decisiones (DECISIÓN TOMADA por Juan, salvo indicación)
- Contexto de 2560 tokens solo para R1.D; salida 512; temperatura 0.
- Caché de prompts desactivada (`-CacheRamMiB 0`) en R1.D. Por defecto, el comportamiento de siempre.
- Validador más prompt (A04.1), en lugar de seguir ajustando solo el prompt.
- **Pendiente de ADR:** los nuevos estados que decide el servicio (cuatro `AnswerWarning`) modifican la política de ADR 0017.

## 6. Pruebas
- `tests/test_answer_checks.py` (19), `tests/test_generation_policy_prompt.py` (8) y una prueba nueva de seguridad en
  `test_grounded_generation.py`.
- 115 pruebas en verde en los módulos afectados.
- Suite completa: **detenida al 80 % sin fallos** (más de 10 minutos en Windows). **PENDIENTE: CI.**
- Las pruebas de seguridad conservan todas sus aserciones: el diff no elimina ninguna.

## 7. Comandos relevantes
`run-batch.ps1 -Plan a04-1` (dos pasos `run-r1d.ps1 -Phase Full -ReuseEvidence … -CacheRamMiB 0`).

## 8. Resultados

### 8.1 Evolución (HECHO MEDIDO)
| Corrida | Commit | 15 de R1.D (auto) | Abstenciones | Control 9 (auto) | Revisión humana |
|---|---|---|---|---|---|
| `154118` | prompt original | 10/15 | 1/4 | — | 7/15 sin defectos |
| `155518` y `162312` | `47ea903` (prompt largo) | 8/15 | 1/4 | 3/9 (0/3 abstenciones) | — |
| **`batch-20261129-075056`** | **`c1c9534`** | **14/15** | **4/4** | **7/9 (2/3)** | **16/24 sin defectos** |

### 8.2 Revisión manual de las 24 respuestas (lote `c1c9534`)
| Id | Auto | Revisión humana |
|---|---|---|
| r1-dir-01, dir-02, dir-04, dir-05, amb-01, ver-01 | PASS | Correctas |
| r1-nul-01/02/03, r1-iso-01 | PASS | Correctas: abstención **sin llamar a Phi** (filtros previos) |
| ctl-dir-01/02/03/04, ctl-id-01, ctl-nul-02 | PASS | Correctas (ctl-dir-03 con una redacción desordenada) |
| r1-com-03 | PASS | Correcta en lo esencial. Acaba diciendo que «el juego axial no se especifica», lo que contradice otra evidencia. **Leve** |
| **r1-com-01** | PASS | **GRAVE:** «se mide el juego axial con un dial indicator… valor admisible de 0,03 mm [E7]». El 0,03 mm es el **descentramiento** del eje (nota EN §1.4), no el juego axial |
| **r1-dir-03** | PASS | **GRAVE (seguridad):** a «antes de abrir la guarda» le añade el procedimiento de corrección del juego axial (retirar tornillos, láminas, apriete) |
| **r1-com-02** | PASS | **GRAVE:** procedimiento de otra tarea; inventa «ajusta el retén según sea necesario»; lee mal la cantidad («se reemplaza con dos piezas»); omite «el resorte hacia el lado del aceite». El par (45/38 N·m) sí es correcto |
| **ctl-proc-01** | PASS | **Degenerada:** el procedimiento es correcto, pero después repite «0,05 mm [E5]» hasta agotar los 512 tokens (26,8 s) |
| r1-amb-02 | **FAIL** | Responde con la tabla de repuestos; omite los 45/38/210 N·m |
| ctl-amb-01 | **FAIL** | Solo da 1 de los 3 puntos de lubricación |
| ctl-nul-01 | **FAIL** | «PRX-4471-B [E5]»: una respuesta sin sentido, marcada `answered` |

- **Falsos positivos del evaluador automático (4):** r1-dir-03, r1-com-01, r1-com-02 y ctl-proc-01.
- **Falsos positivos del validador (6):** el servicio marcó `answered` respuestas que no lo merecían. Son esos 4 más r1-amb-02 y ctl-nul-01. Esas dos no traen cifras con unidad ni términos ajenos al contexto, así que ningún control las rebaja.
- **¿Persisten errores técnicos graves? SÍ:** 3 graves (com-01, dir-03, com-02) y 1 salida degenerada.

## 9. Métricas (HECHO MEDIDO, lote `c1c9534`)
| Medida | Valor |
|---|---|
| Duración del lote (2 pasos, sin intervención) | 5 min 12 s (07:50:56 → 07:56:08) |
| Por pregunta con Phi | 5,4–13,5 s (mediana ~8 s); con bucle de repetición, 26,8 s |
| Por pregunta abstenida por los filtros previos | 0 s (sin llamada al modelo) |
| Prompt máximo | 1772 / 1801 tokens de 2560 (+512 de salida) |
| Privada de llama-server | 3428–3429 MB; crecimiento 44–45 MB (caché desactivada) |
| GPU dedicada / compartida | 2767 / 522 MB |
| RAM disponible mínima | 1995 MB (con Phi cargado) |
| Pagefile máximo | 94 MB |
| Comparativa de caché | Activada: +190 MB por pregunta (`151536`: +233 MB en 2). Desactivada: +44 MB en 15 |

## 10. Aportes de Claude Code
Sesión A-S01: diagnóstico, scripts, controles, pruebas e informes. **Revisión humana pendiente de Juan** sobre esta tabla.

## 11. Aportes de Codex
Nada que registrar.

## 12. Operaciones manuales y de PowerShell
Juan ejecutó las corridas, el lote (UUID y `AUTORIZO A04.1`) y cerró Claude Desktop. Un primer lote se detuvo por un
error al teclear la autorización, sin ejecutar nada.

## 13. Incidentes
1. 11 de las 15 preguntas excedían 2048 tokens.
2. La caché de prompts agotó la RAM. La salida estaba en búfer y se perdió; ahora se vacía a disco por pregunta.
3. La regla 2 del prompt traía de ejemplo «45 N·m», que Phi copió en las preguntas sin evidencia.
4. El prompt largo empeoró los resultados y su marcador de posición acabó copiado en las respuestas.
5. Fallo `PropertyNotFoundStrict`, y un argumento vacío que se perdía al pasar de PowerShell a Python.
6. La suite completa supera los 10 minutos en Windows.

## 14–17. Git, ramas, commits y PR
- `claude/r1-c-cierre` @ `a07a6dc`: cierres de R1.C.
- `claude/r1-d-llm-cache-ram` @ `e0c4140`.
- `claude/r1-d-prompt-pertinencia` @ `47ea903`.
- `claude/r1-d-validador-determinista` @ `c1c9534`, que incluye `e0c4140` y `47ea903`.
- **Todo local: sin push y sin PR.** Este cierre se commitea en `claude/r1-d-validador-determinista`.

## 18. Migraciones
Ninguna.

## 19. Estado operacional final
| Pieza | Estado |
|---|---|
| Phi en PC1 | Operativo con 2560 tokens y caché desactivada; ~8 s por respuesta |
| Recuperación + Phi | Solo **secuencial** y por lotes; no integrada en `assistant.ask` |
| Abstención | Fiable en preguntas sin tema o con código desconocido (filtros deterministas) |
| Exactitud | **No apta sin revisión humana:** mezcla de tareas, cifras de otra medición y bucles de repetición |

## 20. Pendientes
1. **(Grave)** Error de cifra de otra medición (com-01): requiere un control de concordancia entre el término de la frase y su cita, o un modelo mayor.
2. Mezcla de procedimientos (dir-03, com-02).
3. Detección de bucles de repetición (ctl-proc-01).
4. Respuestas «answered» sin relación con la pregunta (amb-02, ctl-nul-01).
5. CI de la suite completa.
6. ADR sobre los estados que decide el validador.
7. PR de los cierres y de las ramas de R1.D.
8. Contrato con B: cuatro valores nuevos de `warnings`.

**Limitaciones de la evaluación:**
- Los controles se diseñaron después de ver el conjunto de control, que ya no es independiente. Hace falta un tercer conjunto ciego.
- El filtro de pertinencia es léxico (prefijo de 6 letras): puede fallar entre idiomas.
- El control de cifras compara el número, no su significado.
- El evaluador acepta citas exactas, no equivalentes.
- Corpus sintético de 29 fragmentos.

## 21. Siguiente bloque
Integración en `assistant.ask` (propuesta abajo) **solo con la revisión humana visible**, y un bloque de exactitud que
resuelva los pendientes 1 a 4 antes de cualquier uso fuera de demostración.

---

## Anexo — Propuesta breve: recuperación documental + Phi en `assistant.ask`

**Restricción medida:**
- BGE-M3 ocupa unos 1,9 GB, y llama-server unos 3,4 GB de memoria privada, aunque los pesos están en la VRAM.
- Con Claude cerrado hay entre 5,2 y 5,7 GB disponibles. **Los dos residentes dejarían menos de 0,5 GB**, así que hoy no caben a la vez.
- Cargar BGE-M3 en cada petición cuesta unos 70 s, inaceptable.

**Propuesta, por fases:**
1. **A05-a, medir y reducir la RAM de llama-server** (sin cambiar el modelo): `--no-mmap`, búferes de host de Vulkan y
   descarga completa en la GPU. Si baja a ≤ 1,5 GB, BGE-M3 y Phi pueden convivir con un margen de unos 1,5 GB.
2. **Un único proceso de ELSA en PC1** (Modo ELSA, ADR 0034):
   - BGE-M3 **caliente, cargado una sola vez**, solo para codificar consultas, y llama-server con `-CacheRamMiB 0`;
   - una cola de concurrencia 1;
   - un **vigilante de RAM** que, por debajo del umbral, descarga BGE-M3 y degrada a **exacto + léxico**, y lo
     declara (`channels_queried`, regla 9).
   - Si la fase 1 no consigue la reducción, este es el modo por defecto: Phi con recuperación exacto + léxica y el
     canal semántico solo cuando la memoria lo permita.
3. **`assistant.ask` (A):**
   - `resolve_asset`/`RequireScope` **antes** de recuperar;
   - después `HybridRetrievalService` con los alcances del usuario, y `GroundedGenerationService` con los controles de A04.1;
   - la respuesta lleva `engine="rag-llm"`, `is_generated=true`, las citas, los `warnings` y el estado;
   - un tiempo límite coherente con el relay (ADR 0033), con unos 10–15 s por respuesta;
   - si el LLM está caído, se entregan los pasajes (regla 9).
4. **Contratos a validar:**
   - **B (web):** mostrar `partial`/`no_evidence`, los 4 avisos nuevos y un aviso visible de «respuesta generada:
     verificar contra la cita». Obligatorio por los errores graves de la sección 8.2.
   - **Relay:** el tamaño y el tiempo de la respuesta.
5. **ADR nuevo:** modo RAG de `assistant.ask` y política de memoria de PC1 (residencia, degradación y vigilante).
