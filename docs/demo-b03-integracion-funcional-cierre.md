# B03 · Integración funcional de la interfaz — cierre técnico provisional

> **Provisional.** Commit local autorizado por el operador; sin push ni
> despliegue. Probado solo con respuestas sintéticas: las validaciones HTTP
> reales quedan para la integración final. **Frente B en pausa** (decisión del
> operador, 29/11/2026).

Frente B | ELSA WEB · bloque B03 · rama `claude/demo-b01-identidad-visual` sobre
`1689f26` (B01/B02). Sesión de Claude Code `2a75dbab-855a-40b3-8dea-27371e8f7ee0`,
modelo Claude Opus 5.5.

## 1. Objetivo y alcance

Presentar en el chat los campos nuevos del contrato de A y los candidatos de
Materiales del contrato de C, sin cambiar backend, contratos, permisos ni la
identidad visual.

- **Archivos:** `web/js/screens/chat.js`, `web/styles/app.css` y este documento.
- **Fuera:** `api.js`, `state.js`, `ui.js`, `main.js`, `src/`, pruebas, y las
  ramas de A y C.

## 2. Contratos de referencia (solo lectura)

- **HECHO DEL REPOSITORIO:** A, `docs/a05-contrato-frente-b.md` en
  `claude/a05-assistant-rag` @ `4afc570`. `AskResponse` añade `answer_mode`,
  `documents` y `degradation`.
- **HECHO DEL REPOSITORIO:** C,
  `docs/project/closures/2026-11-28_C03_handoff_A_B.md` en
  `claude/demo-c-busqueda-texto` @ `58674fe` (repositorio
  `papelsa-asistente-materiales`). Define la RPC de búsqueda por texto
  (versión 1). El propio C la rotula como no ejecutada contra ninguna base.

## 3. Trabajo realizado

1. **Documentos (`documents`):**
   - Cada pasaje lleva marca D1…D8, título, código, versión, sección y páginas,
     el extracto literal y los canales que lo encontraron.
   - El extracto se inserta como texto, nunca como HTML.
   - Avisos por estado: `weak` → «No concluyente» antes de los pasajes;
     `sufficient` → etiqueta «Evidencia suficiente»; `no_evidence` → mensaje y
     motivo del filtrado; `unavailable` → aviso informativo.
2. **Degradación (`degradation`):**
   - Aviso antes del contenido, sin invalidar BOM, AMEF ni Materiales.
   - `busy` y `memory_low` ofrecen «Reintentar», habilitado a los 5 s. Cada
     clic envía una petición; nunca reintenta solo.
3. **Origen de la respuesta:** «Redactado por modelo · experimental» solo
   aparece si el backend envía `is_generated: true`. Un `answer_mode` distinto
   de `documental` se muestra con su nombre. No se simula Phi.
4. **Candidatos de Materiales:**
   - Se presentan como sugerencias, sin selección ni reordenación.
   - El código se trata como texto; «Posible baja» es una advertencia.
   - Los totales se rotulan como derivados por Materiales.
   - El nivel de coincidencia se rotula como orientativo.
   - Para confirmar, se indica preguntar por el código exacto (flujo de
     disponibilidad existente).
   - Cubre los casos sin candidatos, rechazado y sin inventario.
5. **Espera:** «Buscando en el conocimiento publicado…» mientras se recupera.
6. **Valores desconocidos:** se muestran tal cual, sin romper la vista.

## 4. Decisiones y pendientes de contrato

- **PENDIENTE (A):** `material_search` es un **campo propuesto por B**, no
  implementado.
  - El contrato A05 no transporta todavía la búsqueda por texto de C.
  - B lo lee con la forma del contrato C03 (`call_status`, `inventory`,
    `search`, `candidates`).
  - A debe implementarlo y confirmar su nombre; si cambia, se ajusta una línea
    de `chat.js`.
  - Sin ese campo no se pinta nada.
- **PENDIENTE (B):** plazo de espera de 30 s recomendado por A05 §4.8. Requiere
  tocar `api.js`, fuera del alcance de B03.
- **PENDIENTE (integración final):** validaciones HTTP reales contra A
  (PC1/relay) y C. El relay descarta campos desconocidos hasta que Render se
  redespliegue (A05 §5).

## 5. Pruebas

**HECHO MEDIDO**, en un arnés local fuera del repositorio:
- Copia de `web/` servida en `127.0.0.1:8766`.
- `fetch` sustituido dentro de la página por respuestas sintéticas con la
  forma de A05/C03.
- Sin red, sin backend y sin datos reales. Servidor detenido al terminar.

| Escenario sintético | Resultado observado |
|---|---|
| 1. `sufficient` | Etiqueta «Evidencia suficiente», pasaje D1 con cita y canales exacto/léxico/semántico |
| 2. `weak` | Aviso «No concluyente» antes de D1 y D2; D2 sin sección ni páginas, sin errores |
| 3. `no_evidence` + `off_topic_evidence` | Aviso «Sin evidencia» y «Se descartaron pasajes: … otro tema» |
| 4. `busy` | Aviso «Nodo ocupado», «Reintentar» deshabilitado y habilitado a los 5 s |
| 5. `memory_low` | Igual que `busy`, con su etiqueta |
| 6. `semantic_unavailable` + pasajes | Aviso de degradación y pasajes léxicos |
| 7. Valores desconocidos | «Modo: modo_futuro», «Aviso: razon_nueva», «Estado: estado_nuevo», sin fallo |
| 8. `documents: null` | No se pinta bloque documental |
| 9. Candidatos `OK` | 3 sugerencias en el orden de C; `00010001` con ceros; «Posible baja»; tipo desconocido tal cual; 0 controles de selección |
| 10. Candidatos vacíos | Muestra el `basis` de la ausencia |
| 11. Candidatos `REJECTED` | Aviso de rechazo |
| 12. Modo generativo declarado | «Redactado por modelo · experimental» y «Modo: generativo_experimental» |
| 13. BOM + AMEF + documentos | 1 tabla BOM y 1 tarjeta AMEF conservadas junto a los pasajes |

Más comprobaciones:
- El extracto con `<b>` se ve literal (0 nodos `<b>` creados).
- Un doble clic en «Reintentar» envía 1 petición.
- A 1366 y 320 px: desbordamiento horizontal 0; a 320 px, ningún objetivo
  táctil < 44 px.
- `git diff --check` y `node --check` dan PASS.
- Backend y resto del JS sin cambios.
- **NO EJECUTADA:** HTTP real, autenticación, relay.

**Evidencia conservada** (fuera del repositorio, `%USERPROFILE%\elsa-b\evidence\b03`):
- `b03-1366-evidencia-debil.jpg`, `b03-1366-candidatos.jpg` y
  `b03-320-candidatos.jpg`: capturas con datos sintéticos.
- `b03-fixture-stub-sintetico.js`: los 13 escenarios.
- `SHA256SUMS.txt`.

## 6. Git

- Commit local de 3 archivos, autorizado por el operador. Contiene este
  documento, así que su SHA no puede figurar aquí; se registra en el informe B03.
- Sin push, merge, PR ni despliegue.
- Ramas de A y C sin cambios.

## 7. Siguiente paso

Frente B en pausa. Al reanudar:
1. Plazo de 30 s en `api.js`.
2. Validación HTTP real con A y C.
3. Ajuste del nombre `material_search` cuando A lo confirme.
