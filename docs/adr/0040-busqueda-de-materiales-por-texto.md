# ADR 0040 — Búsqueda de materiales por texto en `assistant.ask` (alcance mínimo de demostración)

- Estado: **aceptado** por Juan (2026-11-29), bloque **I01**. Rama local `claude/i01-integracion`, sin push.
- **Reabre** la exclusión de ADR [0021](0021-contrato-de-inventario-con-materiales.md) §22 fila 12 («Entrega de
  `search_materials_by_text`: fuera del Piloto 0.1 inicial»). Lo hace solo para la demostración, con el alcance de
  este documento.
- **No reabre** ADR [0028](0028-forma-del-resultado-contractual-del-puerto-de-materiales.md) D6: `MaterialsPort`
  sigue sin búsqueda por texto. La búsqueda vive en un **puerto aparte**.
- **Contrato del proveedor:** C03 v1 de Materiales (`papelsa-asistente-materiales`,
  `docs/project/closures/2026-11-28_C03_handoff_A_B.md`), con la RPC `elsa_v1_search_materials_by_text` de la
  migración 038.
- **Implementación:**
  - `src/elsa/core/material_search_request.py`: detector;
  - `src/elsa/ports/material_search.py`: puerto;
  - `src/elsa/adapters/fake_material_search.py`: fake;
  - `BoundMaterials.search_materials_by_text`, en `src/elsa/adapters/supabase_materials.py`;
  - el campo `material_search`, en `src/elsa/api/v1/assistant.py`;
  - pruebas en `tests/test_material_search.py`.

## Contexto

B03 presenta en la interfaz los candidatos de Materiales con la forma de C03, a la espera de un campo
`material_search` que A no entregaba. C03 define la RPC de búsqueda por texto como **sugerencia asistida**: responde
«¿qué se parece a este texto?», nunca «este es el material». La integración final (I01) necesita la búsqueda para la
demostración.

## Decisión

1. **Solo ante una solicitud explícita.**
   - **Cuándo:** la búsqueda se ejecuta solo si la pregunta empieza por `Buscar material:` o `Buscar materiales:`,
     sin distinguir mayúsculas.
   - **Cómo se decide:** de forma determinista y sin modelo de lenguaje (no depende de Phi).
   - **Sin prefijo:** no se busca nunca.
2. **Solo el texto permitido.**
   - **Qué viaja a Materiales:** el texto que sigue al prefijo, recortado, junto con `p_contract_version: "1"` y
     `p_limit: 5`.
   - **Qué no viaja:** el activo, el dominio y el historial de ELSA.
   - **Longitud:** debe ser de 2 a 120 caracteres; si no, no se llama a Materiales.
3. **Los números no se eliminan.**
   - **Qué se conserva:** referencias (`6205`), medidas (`1/2`, `M12x1.5`, `20 mm`) y códigos (`00010001`) se
     envían intactos.
   - **Qué cuenta como cantidad:** solo una marca inequívoca:
     - un numeral escrito al inicio («cuatro…», «una…»);
     - un número pequeño al inicio seguido de una palabra que no es unidad de medida («4 rodamientos»);
     - un número seguido de «unidades», «uds», «piezas»…;
     - la palabra «cantidad».
   - **Qué se hace con ella:** **no se separa**. ELSA responde `NOT_SENT` / `quantity_not_separable` y pide
     reformular sin cantidad, sin llamar a Materiales.
4. **Identidad y permisos.**
   - **Identidad:** la llamada usa el JWT del usuario, sin `service_role`, por el mismo `SupabaseMaterialsGateway`
     del lookup.
   - **Permiso:** el endpoint ya exige permiso sobre el activo (`resolve_asset`) antes de cualquier búsqueda.
   - **Sin sesión válida:** la respuesta es la `REJECTED` de Materiales.
5. **Sugerencias, nunca hechos.**
   - **Sin selección:** ningún candidato se elige ni se reordena; `rank` es el del motor.
   - **Validación del adaptador:**
     - `identification = "NOT_AUTHORITATIVE"`;
     - `requires_confirmation = "lookup_material_by_code"`;
     - `match_kind` dentro de la lista de C03;
     - rangos 1..n;
     - el eco del texto enviado;
     - y que una lista vacía lleve su `absence`.
   - **Confirmación:** se hace preguntando por el código exacto (flujo de disponibilidad existente).
6. **Fallo declarado.** Responde `UNAVAILABLE` y nunca una lista vacía en cualquiera de estos casos:
   - el descriptor no declara la operación, como hoy, porque la 038 no está aplicada en remoto;
   - un fallo de transporte, un 4xx o un 5xx; el 400 por argumento inválido no se reintenta;
   - una respuesta fuera de contrato.
   En el modo sin fachada real (fake), la búsqueda también declara `UNAVAILABLE`: no se simula.
7. **Aditivo.**
   - **Qué no cambia:** BOM, AMEF, la recuperación documental y la consulta por código SAP exacto.
   - **Campo nuevo:** `material_search` es `null` salvo ante el prefijo.
   - **Tipos:** JSON nativos; las cifras derivadas viajan como texto decimal, compatibles con la validación estricta
     del relay.

## Consecuencias

- B03 pinta el bloque sin cambios de forma. El único ajuste en `web/js/screens/chat.js` muestra `message` cuando el
  estado no es `OK`, para `UNAVAILABLE` y `NOT_SENT`.
- Mientras la migración 038 no esté aplicada en el Supabase de Materiales, la demostración real mostrará
  `UNAVAILABLE`, que es lo cierto.
- La interpretación de cantidades es deliberadamente pobre: antes pide reformular que adivinar.
- La salida a SAP (C03 §7) y el control de cambio de versión entre búsqueda y lookup (C03 §6.4) quedan **fuera**.

## Alternativas descartadas

- **Detectar la intención sin prefijo:** con un modelo, o con heurística de palabras como «repuesto» o «stock».
  Ambiguo y no determinista.
- **Ampliar `MaterialsPort`:** reabriría ADR 0028 D6 y mezclaría hechos con sugerencias.
- **Separar la cantidad por heurística:** confundiría referencias y medidas con cantidades.
