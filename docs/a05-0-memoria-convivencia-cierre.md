# A05 · subbloque A05.0 — Memoria de BGE-M3, Phi, API y agente en PC1 (cierre)

> **Cierre de A05.0, no de A05.** Mide; no decide la arquitectura de `assistant.ask` (eso es A05.1–A05.4).
> La evidencia está fuera del repositorio, en PC1: `%LOCALAPPDATA%\ELSA\batch\batch-20261129-082118` y
> `%LOCALAPPDATA%\ELSA\a05\run-20261129-082417`.

## 1. Objetivo
Medir en un máximo de 15 minutos cuánta memoria física ocupan BGE-M3, Phi (llama-server, en tres variantes), la API y el
agente relay en PC1, y averiguar si pueden convivir sin bajar las protecciones.

## 2. Alcance
- **Entró:** las tres variantes de llama-server, cada una con una generación real; BGE-M3 residente; el Modo ELSA, que
  no se llegó a medir (§13).
- **Fuera:** cargar los dos modelos a la vez (lo impide el umbral de más de 5 GB antes de cada carga), cambiar la
  configuración por defecto y cualquier escritura en TEST.

## 3. Estado inicial
Rama `claude/r1-d-validador-determinista` @ `2b35230`. Caché de prompts desactivable (`-CacheRamMiB`). Claude Desktop cerrado.

## 4. Trabajo realizado
- `run-a05-0.ps1`, ejecutado mediante `run-batch.ps1 -Plan a05-0` (sin intervención durante la corrida).
- Duración: 08:24:16 → 08:28:13, **3 min 57 s**.

## 5. Decisiones (DECISIÓN TOMADA por Juan)
- V3 queda como **configuración candidata, no predeterminada**.
- No se repiten las variantes.
- El agente relay queda pendiente.
- No se declara convivencia real a partir de una proyección.
- Si no conviven, se prioriza BGE-M3 y el modo documental; Phi es experimental y opcional.

## 6. Pruebas
Una generación real por variante (`r1-dir-02`, evidencia verificada por sha256), y la carga de BGE-M3 con una consulta.
Ninguna escritura en TEST.

## 7. Comandos relevantes
`run-batch.ps1 -Plan a05-0`. Las variantes de llama-server, todas con los parámetros de seguridad de `Start-ElsaLlm.ps1`
y `--cache-ram 0`:
- **V1:** la configuración actual.
- **V2:** `--load-mode none`.
- **V3:** `--load-mode none --no-repack --no-host`.

## 8. Resultados (HECHO MEDIDO, muestras cada 2 s)
| Pieza | Física (caída de la RAM disponible) | Conjunto de trabajo | Comprometida (privada) | GPU dedicada / compartida | Pagefile | Arranque | Generación |
|---|---|---|---|---|---|---|---|
| Phi V1 | **≈ 3,2 GB** (5241 → 2066 MB) | 3007 MB | 3428 MB | 2767 / 522 MB | 199 MB | 6,7 s | `answered`, 8,44 s |
| Phi V2 | **≈ 0,7 GB** (5128 → 4418) | 639 MB | 3424 MB | 2767 / 522 MB | 199 MB | 6,6 s | `answered`, 8,44 s |
| **Phi V3** | **≈ 0,7 GB** (5148 → 4436) | 639 MB | 3424 MB | 2766 / **41** MB | 199 MB | **4,6 s** | `answered`, 8,47 s |
| BGE-M3 | **≈ 2,0 GB** (5157 → 3128) | **no medido** (§13) | **no medido** | — | 198 MB | 75 s (carga y consulta) | — |
| API | **no medida** | | | | | | |
| Agente relay | **no medido** | | | | | | |

- **Física y comprometida no son lo mismo.**
  - En V2 y V3 la memoria **comprometida** sigue en unos 3,4 GB, pero la **física** baja a unos 0,7 GB.
  - El pagefile no crece (199 MB), así que no es memoria desalojada a disco. **INFERENCIA:** es memoria comprometida y
    sin usar (el búfer del host con `--load-mode none`).
  - La comprometida cuenta contra el límite de compromiso (RAM más pagefile), no contra la RAM libre.
  - Queda **sin verificar** que siga sin usarse durante una serie de preguntas; aquí solo hubo una por variante.
- **V3 frente a V2:** la misma memoria física, pero 481 MB menos de memoria gráfica compartida y 2 s menos de arranque.

## 9. Métricas
Las de §8. RAM de partida, sin ELSA ni modelos: 5271 MB.

## 10. Aportes de Claude Code
Sesión A-S01: script, ejecutor, análisis y este cierre.

## 11. Aportes de Codex
Nada que registrar.

## 12. Operaciones manuales y de PowerShell
Juan autorizó el lote, no introdujo el token del nodo y cerró Claude Desktop.

## 13. Incidentes
1. **Medición de BGE-M3 anómala (1 MB de privada, 4 MB de conjunto de trabajo).**
   - **Causa:** el ejecutable `.venv\Scripts\python.exe` es un lanzador de 4 MB que crea el intérprete real como **hijo**,
     con otra ruta (`…\uv\python\cpython-3.12…\python.exe`). El muestreador filtraba por la ruta del `.venv` y dejaba
     fuera al hijo. Se comprobó lanzando el `.venv` y mirando el árbol de procesos.
   - **Medición válida:** la caída de la RAM disponible, ≈ 2,0 GB. Es coherente con A02, que dio un pico de 1,9 GB
     midiendo el árbol completo.
   - **Corregido** en `run-a05-0.ps1`: ahora clasifica por la línea de comandos. No se volvió a ejecutar.
2. **Conclusión del script inválida («CONVIVENCIA VIABLE», 1846 MB libres proyectados).**
   - Sumaba BGE-M3 con 1 MB, Phi con la memoria comprometida en vez de la física, y la API y el agente como 0 MB.
   - **Corregido:** ahora usa la memoria física y, si falta alguna pieza, la convivencia queda «NO DETERMINADA».
3. **La API y el agente no se midieron.** Sin el token del nodo, el script no arranca el Modo ELSA, y la API solo se
   medía dentro del Modo ELSA. **PENDIENTE.**

## 14–17. Git, ramas, commits y PR
- Este cierre va en `claude/a05-assistant-rag`, desde `2b35230`.
- Sin cambios de código en A05.0.
- Sin push.

## 18. Migraciones
Ninguna.

## 19. Estado operacional final
| Pieza | Estado |
|---|---|
| Phi | Configuración por defecto sin cambios (V1). **V3 es candidata** y queda documentada |
| Convivencia BGE-M3 + Phi | **NO DEMOSTRADA**. Ver la proyección más abajo |
| Umbral de carga (> 5 GB) | Sin cambios. Con BGE-M3 residente quedan unos 3,1 GB, así que el umbral **impide cargar Phi a continuación**: la convivencia real exige una decisión explícita sobre el umbral, que no se toma aquí |

**Proyección (INFERENCIA, no medida en conjunto):** 5271 − 2030 (BGE-M3) − 712 (V3) ≈ **2,5 GB** antes de la API y el
agente, que siguen sin medir. **No es una declaración de convivencia.**

## 20. Pendientes
1. Medir la API y el agente: un lote con el token del nodo, solo la fase del Modo ELSA, sin repetir las variantes.
2. Comprobar que la memoria física de V3 sigue en unos 0,7 GB durante 15 preguntas seguidas (el lote de R1.D con V3).
3. Medir la convivencia real, después de decidir el umbral (ADR).
4. Que V3 sea la predeterminada es otra decisión (ADR).

## 21. Siguiente bloque
**A05.1, modo documental:** BGE-M3 o búsqueda exacta y léxica, sin Phi, con todas las protecciones. No depende de que
haya convivencia.
