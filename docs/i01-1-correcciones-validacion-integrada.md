# I01.1 · Correcciones tras la validación integrada (documento de trabajo)

> Rama local `claude/i01-1-correcciones`, que sale de `main` @ `b175b9a`. Sin push ni despliegue. Evidencia del lote,
> fuera del repositorio: `%LOCALAPPDATA%\ELSA\batch\batch-20261129-200417\` y `a05\run-20261129-200825\`.

## 1. Resultado del lote I01 (HECHO MEDIDO)

| Comprobación | Resultado |
|---|---|
| API con BGE-M3 | Lista en 74 s; canal semántico `ready`; RAM antes de arrancar, 5458 MB |
| Filtro documental | 8/9 correctos. **Falso positivo en `voltaje`:** `found`, cuando debía ser `off_topic_evidence` |
| Permisos | `tampella` → 403 |
| Compuerta | 1 atendida y 1 `busy`, ambas 200; la siguiente consulta, `found` |
| Materiales | Búsqueda: `OK`, 5 candidatos, rangos y confirmación correctos. Confirmación por código: `matched`, mismo código. Cantidad: `NOT_SENT`. Sin prefijo: nulo. Disponibilidad V4: omitida, porque `prensa-ejemplo` no tiene BOM publicado |
| Interfaz | v3b, v3c y v3d PASS. **v3a FAIL**: mensaje contradictorio, AMEF no visible, exceso de fragmentos secundarios y la barra de preguntas superpuesta. v3e y v3f omitidas al agotarse el plazo |
| RAM durante la interfaz | **Mínimo de 358 MB**, por debajo del margen de 1024 MB |
| Degradación | 200, `semantic_unavailable` |
| Relay (U1) | `NO DESPLEGADO` en el momento del lote |
| Veredicto | **INSATISFACTORIA**, aunque el lote se registró como «COMPLETADO» (exit 0) |

## 2. Diagnóstico y correcciones

| # | Hallazgo | Causa | Corrección | Prueba |
|---|---|---|---|---|
| 1 | Falso positivo en `voltaje` | La pregunta («¿Qué voltaje lleva el tablero…?») tiene como términos de tema `voltaje` y `tablero`. «tablero» solo aparecía en el pasaje **4**, una advertencia de seguridad, y bastaba un pasaje cualquiera para conservar la evidencia débil | `off_topic(..., head=3)`: con evidencia débil, el tema debe aparecer en uno de los **3 pasajes mejor clasificados**. Simulación sobre las respuestas reales: los 5 positivos se conservan con cualquier ventana de 1 a 4, y `voltaje` se descarta con 1 a 3 | 2 pruebas nuevas en `test_api_assistant_documents.py`: término lejano → descartado; término arriba → conservado |
| 2 | Contradicción entre BOM y documentos | `prensa-ejemplo` **no tiene BOM ni AMEF publicados**, por eso no hay AMEF que mostrar. El mensaje decía «no muestro nada» mientras debajo había pasajes | `_reconcile_message`: con documentos `found` y sin BOM publicado, o sin coincidencias en él, el mensaje dice ambas cosas sin negar los pasajes. Si no hay pasajes, el mensaje de siempre se conserva | 2 pruebas nuevas: sin BOM publicado y sin coincidencias en el BOM |
| 3 | Prioridad de los candidatos | Se pintaban después de los documentos | Con `material_search` presente, los candidatos van **primero** | Arnés sintético (§3) |
| 4 | Exceso de fragmentos | Se mostraban los 8 | Se muestran los **3** mejor clasificados (los mismos que exige el punto 1). El resto, tras el botón «Ver N pasajes más», con `aria-expanded` y `aria-controls` | Arnés sintético (§3) |
| 5 | Superposición de la barra de preguntas | El compositor fijo no tenía capa propia, y una respuesta nueva se desplazaba al final, bajo el compositor | El compositor lleva `z-index` (bajo la barra superior), borde y sombra. La respuesta nueva se muestra **desde su inicio** (`scrollIntoView` + `scroll-margin-top`) | Arnés sintético (§3) |

**Commits locales:**
- `29790f6`: backend, puntos 1 y 2;
- `6473004`: web, puntos 3 a 5.

**Verificación dirigida:**
- 179 passed: documentos, comprobaciones de respuesta, asistente, `material_search`, disponibilidad y relay;
- ruff limpio;
- mypy, solo con los avisos de Windows de `bench/runner.py`;
- `node --check` correcto.

## 3. Verificación visual (arnés sintético, fuera del repositorio)

- **Montaje:** copia de `web/` servida en `127.0.0.1:8766`, con el `fetch` sustituido por el arnés de B03 y dos casos
  añadidos: «8 pasajes» y «candidatos + 8 pasajes». Todos los datos son sintéticos, sin red ni backend.
- **A 800 px:**
  - los candidatos son la primera sección;
  - se ven D1–D3;
  - «Ver 5 pasajes más» despliega D4–D8 (`aria-expanded=true`) y cambia a «Ocultar…»;
  - la respuesta aparece desde su inicio;
  - al final del desplazamiento, el último contenido queda por encima del compositor.
- **A 320 px:** sin desplazamiento horizontal y ningún objetivo táctil de menos de 44 px en el chat.

## 4. Ejecutor (fuera del repositorio, `%LOCALAPPDATA%\ELSA\`)

- **`a05\run-i01.ps1`:**
  - sale con **3** cuando el veredicto no es SATISFACTORIA, y con 0 solo si lo es;
  - la revisión manual lee la respuesta tecla a tecla y mide la RAM cada 250 ms;
  - **se detiene en el acto** si baja de 1024 MB, marca las comprobaciones restantes como `DETENIDO` y el veredicto
    pasa a INSATISFACTORIA;
  - si la entrada está redirigida, pregunta de la forma clásica, comprobando la RAM antes;
  - probado: parada por memoria, plazo y respuesta.
- **`batch\run-batch.ps1`:** el resultado distingue `COMPLETADO Y SATISFACTORIO` de
  `COMPLETADO, NO SATISFACTORIO: fallos de calidad en …`; exit 3 es CALIDAD.

## 5. Auditoría de la caída de RAM (HECHO MEDIDO, `api-memoria.csv`)

| Tramo | RAM libre | API (WS / privada) | Pagefile |
|---|---|---|---|
| Consultas automáticas | 3514–3572 MB | 1934 / 3104 MB | 181 MB |
| 20:13:00 → 20:15:06, al abrir el navegador | 3523 → **358 MB** | WS 1934 → 1804; privada 3105 **sin cambio** | 176 → 230 MB |
| 20:17 → 20:45 | 1246–2086 MB | WS ~1285; privada 3104 | ~355 MB |

**Conclusiones:**
- **ELSA no tiene fuga:** la memoria privada de la API se mantiene constante en ~3105 MB.
- **La caída la causa el navegador:** consumió unos 3 GB en dos minutos en un PC de 8 GB. Windows sacó a disco parte
  de BGE-M3 (WS 1934 → 1287 MB, pagefile +177 MB).
- **INFERENCIA:** en PC1 no conviven BGE-M3 y un navegador completo. La interfaz se valida **desde otro computador**
  (U2) o en un PC1 sin el modelo.

## 6. Inicio de sesión sin copiar un JWT (revisión y propuesta; **no implementado**)

**Estado actual** (`web/js/screens/login.js`):
- **DEV con identidad fake:** muestra botones de personas sintéticas.
- **Con identidad real:** pide **pegar el token de sesión de Materiales**. Es una decisión deliberada: «ELSA no pide
  contraseña porque no es dueña de la identidad».

Para PAPELSA eso no es operable.

| Opción | Cómo | Cambios | Valoración |
|---|---|---|---|
| **A (recomendada)** | Formulario de correo y contraseña en la web de ELSA que autentica **directamente contra Supabase Auth de Materiales** con `fetch` (`/auth/v1/token?grant_type=password` y clave publicable). ELSA solo recibe el `access_token`, como hoy, y lo valida igual (ADR 0002) | `/session/context` expone, solo con `auth_provider=supabase`, la URL de Auth de Materiales y la clave **publicable**, que no son secretas. Formulario nuevo en `login.js` (Frente B). Sesión **en memoria**: al caducar, a los 60 min, se vuelve a iniciar sesión. Sin dependencias nuevas | La contraseña va solo a Materiales y nunca a ELSA ni a sus logs. Es el mismo mecanismo que `supabase-login.ps1`, ya en uso. Necesita un **ADR**, porque modifica la decisión «ELSA no pide contraseña», y tu autorización, porque toca el flujo de autenticación |
| B | Inicio de sesión en la aplicación de Materiales y redirección a ELSA con la sesión | Cambios en Materiales | **Descartada ahora:** no se modifica Materiales |
| C | Enlace mágico de Supabase | Configuración de Auth de Materiales (redirecciones) | **Descartada ahora:** mismo motivo |

**Riesgos de A y mitigaciones:**
- **HTTPS:** obligatorio, ya sea en Render o en `localhost` de PC1.
- **Almacenamiento:** nada en `localStorage`, y tampoco el `refresh_token` en esta fase.
- **Límites de intentos:** los de Supabase Auth.
- **CORS:** Supabase Auth admite llamadas desde el navegador.
- **Bloqueo:** si alguna configuración de Materiales lo impidiera, se detecta en la primera prueba y no se cambia
  nada allí.

## 7. Para el Frente B (coordinación de los cambios visuales)

- **Ficheros tocados:** `web/js/screens/chat.js` y `web/styles/app.css`. Las clases y los componentes son los de B
  (`btn btn-secondary`, `source-list`, `stack-sm` y la regla `[hidden]` de `base.css`); sin tokens nuevos.
- **Cambios de comportamiento que B debe conocer:**
  - candidatos antes que el mensaje cuando hay `material_search`;
  - `VISIBLE_PASSAGES = 3`, con el botón accesible para ver el resto;
  - `renderLog` desplaza la página hasta el inicio de la respuesta nueva, y hasta el final con el mensaje del usuario o
    la espera;
  - `.composer`: `z-index: 15`, `border-top` y sombra;
  - `.chat-log > .msg` con `scroll-margin-top`.
- **Pendiente de B:**
  - el plazo de 30 s en `api.js`, que sigue sin hacerse;
  - el formulario de la opción A (§6), si se autoriza;
  - revisar las comprobaciones v3e (cantidad) y v3f (320/1366 px) con datos reales en la validación por U2.

## 8. U2 (propuesta de activación)
La propuesta detallada, con la tabla de variables, la credencial nueva del nodo, la secuencia y la restauración de la
configuración segura, se entrega aparte para autorización.

**Cambios respecto a la versión anterior:**
- **Ventana:** la validación de la interfaz se hace **desde otro computador** a través del relay (§5), con PC1 solo
  como nodo, sin navegador.
- **Interfaz:** con `ELSA_WEB_UI_ENABLED=true` en el relay, PAPELSA usa la interfaz remota.
- **Prerrequisito:** U1 hecho (el lote lo registró como no desplegado).
