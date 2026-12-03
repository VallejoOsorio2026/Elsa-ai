# ADR 0043 — Redacción con Phi sobre la BOM publicada (A05.2 mínimo)

- Estado: **propuesto** (2026-12-02). Queda aceptado con el merge del PR de I01.3.
- Bloque: **I01.3 / A05.2 mínimo demostrativo.**
- **Decide:** `assistant.ask` puede redactar con Phi-4-mini, mediante llama.cpp, una respuesta sobre los **renglones de
  la BOM publicada** del activo autorizado. Lo hace en un modo explícito y apagado por defecto, y verifica la redacción
  antes de marcarla como generada.
- **No decide:** la generación sobre pasajes documentales en `assistant.ask`, la convivencia de Phi con BGE-M3 ni que
  Phi dé existencias.
- Implementación:
  - `src/elsa/services/bom_evidence.py` (nuevo);
  - `src/elsa/api/v1/assistant.py` (`_generate_over_bom`, `GenerationBlock`, `unsupported_numbers`);
  - `src/elsa/config.py` (`assistant_generative_enabled`);
  - `scripts/Start-ElsaMode.ps1 -Generative`;
  - `scripts/u2/run-u2-pc1.ps1 -Generative` (ventana remota con Phi sin BGE-M3 y controles G-a y G-b);
  - `web/js/screens/chat.js` (bloque «Respuesta redactada por el modelo»).

## Contexto

`GroundedGenerationService` (contexto, prompt, controles A04.1, verificación de citas y auditoría) genera sobre pasajes
**documentales**. Los componentes de un equipo, con su código SAP y su cantidad instalada, son **dato estructurado** de
la BOM. La demostración de Tampella necesita que Phi responda sobre ellos sin inventar códigos ni cantidades.

## Decisión

1. **Evidencia de la BOM.** `BomEvidenceRetrieval` implementa `EvidenceRetrievalPort` sobre la BOM publicada de **un**
   activo ya autorizado por `resolve_asset`.
   - **Búsqueda:** reutiliza la búsqueda literal existente (exacta por código y léxica por términos).
   - **Texto:** cada renglón se presenta con etiquetas fijas (componente, código SAP, descripción, cantidad instalada
     según BOM, renglón de origen).
   - **Procedencia:** documento `BOM-<activo>`, versión publicada y renglón.
   - **Alcance:** sin el alcance del activo devuelve evidencia vacía.
2. **Modo explícito.** `ELSA_ASSISTANT_GENERATIVE_ENABLED`, `false` por defecto.
   - **Exigencias:** `ELSA_LLM_BACKEND=llama_cpp` y el canal semántico apagado, porque Phi y BGE-M3 no conviven en PC1.
     La configuración lo rechaza de otro modo.
   - **En PC1:** se activa solo con `Start-ElsaMode.ps1 -Generative`, que exige llama-server en marcha y es
     incompatible con `-Semantic`.
3. **Protecciones de A05.3 sin cambios.** La generación pasa por la compuerta intensiva: una sola operación a la vez,
   margen de RAM de 1024 MB y plazo de 45 s, que no libera la plaza mientras dure. Se conservan los umbrales.
4. **Verificación antes de marcar como generada.** La redacción se acepta solo si se cumplen todas estas condiciones:
   - el modelo intervino de verdad (`AnswerAudit.llm_called`);
   - el estado es `answered` o `partial`;
   - no hay citas inválidas ni ausentes, cifras sin cita, marcadores de posición ni insuficiencia declarada;
   - **todo número del texto aparece en algún renglón citado** (`unsupported_numbers`): códigos SAP y cantidades
     inventados o tomados de un renglón no citado se rechazan.
5. **Resultado.**
   - **Si se acepta:** `generation` (texto, modelo, estado y citas), `is_generated=true` y
     `answer_mode="generativo_experimental"`.
   - **Si no:** la respuesta determinista de siempre, con `degradation`: `generation_rejected`,
     `generation_unavailable`, `busy` o `memory_low`. **Nunca** se marca como generado un texto determinista.
6. **Las existencias no salen del modelo.** Disponibilidad, centro y almacén siguen en `availability`, que da Materiales
   por el lookup de código exacto.
   - **Si la pregunta trae un código exacto** (bloque `availability`), Phi no redacta. Así la cantidad instalada de la
     BOM nunca puede presentarse como existencias. En la primera prueba real (I01.3-S01), Phi redactó «Código SAP: …» en
     una consulta de disponibilidad; con esta regla ya no ocurre.
7. **Ajustes de I01.3-S01** (primera prueba real), sin relajar la verificación:
   - **Plural en la búsqueda literal:** un término de cinco letras o más terminado en «s» también busca su singular.
     Así «rodamientos» encuentra «rodamiento». Solo amplía al singular.
   - **Filtro de tema sobre la BOM:** el control previo `off_topic` con evidencia débil se aplica con
     `drop_common=False`, como en el modo documental de A05.1. El término que comparten todos los renglones (el tipo de
     componente preguntado) sí cuenta como tema. Antes, «¿qué rodamientos…?» se descartaba sin llamar al modelo.

## Consecuencias

- **Relay:** valida `AskResponse` en modo estricto. Para grabar en remoto, Render debe ejecutar este código; un relay
  anterior descartaría `generation`.
- **Coste por pregunta:** con el modo activo, cada pregunta con evidencia en la BOM ocupa la compuerta durante la
  generación.
- **Alcance:** la redacción cubre lo que la BOM publicada dice, no la documentación.

## Alternativas descartadas

- **Dar a Phi la disponibilidad de Materiales:** convertiría existencias en texto del modelo.
- **Generar sin verificar números:** Phi-4-mini copia cifras de otros renglones (lo midió R1.D).
- **Cargar BGE-M3 junto a Phi:** sin margen de RAM acreditado en PC1.
