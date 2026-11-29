# I01 · Integración final A+B+C — consolidación funcional (documento de trabajo)

> **Provisional, no es un cierre.** Rama local `claude/i01-integracion`, sin push ni despliegue. El cierre de I01 se
> redactará según `docs/project/BLOCK_CLOSURE_STANDARD.md` cuando se resuelva el objetivo 4 (§5) y se ejecute la
> validación integrada (§6).

## 1. Punto de partida

| Frente | Fuente | Estado declarado |
|---|---|---|
| A | `claude/a05-assistant-rag` @ `4afc570` | A05.1-P y A05.3 cerrados en local; A05.2 aplazado; validaciones HTTP pendientes |
| B | `claude/demo-b01-identidad-visual` @ `2d31c58` | B03: interfaz documental y candidatos, probada con respuestas sintéticas |
| C | `papelsa-asistente-materiales`, `claude/demo-c-busqueda-texto` @ `58674fe` | C03: RPC `elsa_v1_search_materials_by_text` (migración 038), validada en PostgreSQL local; no aplicada en ninguna base remota |

## 2. Conectividad de Supabase ELSA (HECHO MEDIDO)
- **Resultado:** `OK: select 1 = 1; migraciones registradas = 7; 1.70 s`, con `ELSA_ENV=TEST`, leyendo la configuración
  con `load_settings()`.
- **Migraciones:** en el repositorio hay 7, las mismas que constan en el remoto.
- **Credenciales:** el DSN no se imprimió ni se guardó.

## 3. Rama de integración
- **Creación:** `claude/i01-integracion` sale de `4afc570`.
- **Merge `fa8cdca`:** une `claude/demo-b01-identidad-visual` sin conflictos.
  - B toca solo `web/`, `docs/brand/` y sus documentos de cierre.
  - A no toca `web/`.
- **C no se fusiona:** vive en otro repositorio, y este repositorio nunca toca Materiales (regla 15).

## 4. Gate de compatibilidad del contrato de Materiales (HECHO MEDIDO)
- **Qué pide C03** (handoff §3): ELSA debe aceptar el descriptor `elsa_v1_get_contract_descriptor` con una cuarta
  operación añadida al final, `search_materials_by_text`.
- **Prueba nueva:**
  `tests/test_materials_http_adapter.py::test_the_c03_descriptor_with_an_additional_operation_is_accepted`, en el
  commit `a30f569`. Comprueba tres cosas:
  - el lookup por código sigue funcionando;
  - el descriptor se interpreta con la entrada nueva al final;
  - `unsupported_fields` no cambia.
- **Resultado:** `8 passed` en las pruebas de descriptor (`-k descriptor`); ruff limpio.
- **Conclusión: PASS.** `_check_descriptor` solo exige las operaciones que conoce, así que una entrada adicional es un
  cambio compatible (ADR 0021 §15.1).

## 5. Objetivo 4: `material_search` en `assistant.ask` — IMPLEMENTADO (alcance mínimo, ADR 0040)

**DECISIÓN TOMADA (Juan, 2026-11-29):** autoriza el ADR 0040 y la implementación mínima con estas condiciones:
- se activa solo con el prefijo `Buscar material:`;
- los números se conservan;
- si no se puede separar la cantidad, se pide reformular;
- se envía solo el texto y los parámetros del contrato, con el JWT del usuario;
- no hay selección ni simulación de candidatos;
- si la RPC no está, se declara `UNAVAILABLE`;
- no se usa Phi;
- BOM, AMEF y documentos se conservan.

**Resultado (HECHO MEDIDO):**
- `tests/test_material_search.py`: **38 passed**. Cubre el detector, el adaptador HTTP con descriptor sin la
  operación, 400/404/500, `REJECTED`, sin candidatos y 6 violaciones de contrato, y `assistant.ask` con sugerencias,
  sin prefijo, cantidad, `UNAVAILABLE`, sin permiso, código exacto y validación estricta del relay.
- **Regresión dirigida:** contrato de Materiales, adaptador HTTP, asistente (base, documentos, disponibilidad,
  relay, relay de extremo a extremo), contenedor y configuración: **305 passed**.
- **Calidad:** ruff limpio; mypy solo con los avisos anteriores de `bench/runner.py`.

El análisis previo a la autorización se conserva a continuación.

### 5.1 Inconsistencias (regla 19)
1. **Decisión cerrada:**
   - ADR 0021 (§2, §22 fila 12) deja `search_materials_by_text` **fuera del Piloto 0.1 inicial**.
   - ADR 0028 (D6) retiró la búsqueda por texto del puerto.
   - `tests/test_contract_materials.py` (`test_the_port_does_not_offer_text_search`) lo hace cumplir.
   - Incorporarla reabre esa decisión, lo que exige un **ADR nuevo** (regla 25), propuesto como 0040.
2. **Sin capacidad real que entregar:**
   - la RPC 038 no está aplicada en el proyecto remoto de Materiales;
   - hoy el adaptador real solo podría responder `UNAVAILABLE`, y eso es lo correcto, no una simulación;
   - el fake sirve solo para pruebas.
3. **Faltan dos decisiones de producto:**
   - **(a) cuándo se busca:** con cada pregunta sin código exacto, o solo con intención de material (repuesto,
     material, código, stock);
   - **(b) qué texto se envía:** C03 §6 exige «solo el texto del ítem, sin cantidad ni contexto». ELSA no tiene hoy un
     extractor de cantidad equivalente a `parser.js`.
4. **Relay:** valida `AskResponse` de forma estricta y descarta los campos desconocidos hasta que se redespliegue Render.
5. **Tamaño:**
   - abarca puerto, fake, adaptador, API, relay, contrato para B, ADR y pruebas;
   - no cabe con calidad en el presupuesto de 45 min de I01.

### 5.2 Diseño propuesto (pendiente de autorización)
- **ADR 0040.** Incorpora `search_materials_by_text` como **sugerencia asistida**:
  - nunca es un hecho;
  - nunca hay selección automática;
  - la confirmación es obligatoria con `lookup_material_by_code`.
- **Puerto.** `MaterialsPort.search_materials_by_text(request) -> MaterialsSearchResult`:
  - forma C03 v1: `call_status`, `inventory`, `coverage`, `search`, `candidates`;
  - el código viaja como cadena;
  - `rank` es el del motor;
  - el fake es determinista.
- **Adaptador Supabase.**
  - **Llamada:** `elsa_v1_search_materials_by_text` con el **JWT del usuario**, sin `service_role`.
  - **Operación opcional en el descriptor:** si falta, la búsqueda devuelve `UNAVAILABLE` y no rompe el lookup.
  - **22023:** es un defecto del cliente y no se reintenta.
  - **Fallo técnico:** se declara `UNAVAILABLE` y nunca una lista vacía.
- **`assistant.ask`.**
  - **Campo:** `material_search: MaterialSearchBlock | null`, con el nombre que ya lee B. Es aditivo.
  - **Cuándo se llama:** solo cuando no hay código exacto. No sustituye a `availability`.
  - **Lo que no toca:** BOM, AMEF, documentos ni permisos. El alcance lo sigue aplicando `resolve_asset` antes.
- **Relay y contrato para B:** se añade el campo al esquema estricto y al contrato.

## 6. Procedimiento único de validación integrada (ELSA + web + Materiales)

Se ejecuta **una sola vez**, tras las operaciones remotas de §7, con un lote nuevo `plans/i01.json` que reúna los
scripts existentes. Hace falta PC1 con más de 5420 MB libres, o un equipo con más RAM, para cargar BGE-M3.

| # | Qué | Cómo | Criterio |
|---|---|---|---|
| V1 | API de ELSA por HTTP real en PC1 | Lote `a05-3`, repinado al HEAD integrado | Filtro de A05.1-P: 5 encontrados, 4 descartados con su motivo; dos consultas simultáneas: una atendida y otra `busy`, ambas 200 y con el BOM; `tampella` responde 403/404 |
| V2 | Relay en Render | Las mismas consultas por el relay, con el usuario de prueba | `documents` y `degradation` llegan intactos; con `material_search`, también ese campo |
| V3 | Interfaz web (`elsa-ui-acceptance`) | Los escenarios de B03 con datos reales | Evidencia `sufficient`, `weak` y `no_evidence`; `busy` con «Reintentar» manual; BOM y AMEF conservados; 320 y 1366 px sin desbordamiento |
| V4 | Materiales, disponibilidad | Una pregunta con código exacto real | `availability` con el lookup vivo y el JWT del usuario |
| V5 | Materiales, búsqueda por texto (solo si se autoriza §5) | Una pregunta sin código | Candidatos `OK` como sugerencias; sin candidatos, el `basis` de C; `REJECTED` sin sesión; la confirmación exige el lookup |
| V6 | Degradación | API sin BGE-M3, o sin Materiales | 200 con el motivo declarado; nada se presenta como hecho sin evidencia |

En cada paso: salida real pegada, sin escrituras en TEST y con las sesiones cerradas al terminar.

## 7. Operaciones remotas estrictamente necesarias (autorización conjunta)

| # | Operación | Sobre | Necesaria para | Reversión |
|---|---|---|---|---|
| R1 | `git push` de `claude/i01-integracion` y PR a `main` | GitHub de ELSA | CI de la suite completa; base de R2 | Cerrar el PR |
| R2 | Merge a `main`, que despliega `elsa-demo` en Render (`render.yaml`, `branch: main`) | Render | V2 y V3: el relay y la web nuevos | Revertir el merge y redesplegar |
| R3 | Aplicar la migración 038 de Materiales, **desde el repositorio de Materiales y por el frente C**. Sin ella, V5 muestra `UNAVAILABLE` | Supabase de Materiales | V5 con candidatos reales | Reversión estricta acreditada por C03 |
| — | Migraciones de ELSA | Supabase ELSA | **Ninguna**: 7 en el repositorio y 7 en el remoto | — |
| — | Permiso D1 | Supabase ELSA | Se conserva para V1–V3 | `grant-demo.ps1 -Revoke` tras la validación |

**Orden:**
1. R1, hasta tener la CI en verde.
2. R2.
3. R3, solo si se autoriza §5.
4. La validación de §6.

## 8. Restricciones vigentes
- A05.2 sigue aplazado: no se simulan capacidades generativas.
- No se presentan resultados de Materiales que el backend no pueda entregar.
- Sin push, migraciones remotas ni despliegues sin autorización.
- Sin repetir auditorías, la suite completa ni benchmarks de memoria.
