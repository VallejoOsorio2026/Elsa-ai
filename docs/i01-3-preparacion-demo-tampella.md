# I01.3 · Preparación de la demostración real con Tampella

> Rama local `claude/i01-3-demo-tampella`, que sale de `main` @ `92763c7`. Sin push, despliegue ni escrituras remotas.
> **Regla 12:** aquí no hay códigos SAP, descripciones de material, cantidades reales ni rutas de archivos de PAPELSA.
> El detalle está **fuera del repositorio**, en `%LOCALAPPDATA%\ELSA\i01-3\`.

## 1. Fase 1 · Inicio de sesión simplificado (implementado)

Se implementó el inicio de sesión con correo y contraseña contra el Supabase Auth de Materiales, desde el navegador
([ADR 0042](adr/0042-inicio-de-sesion-con-correo-contra-materiales.md)):
- **Datos públicos:** `/session/context.identity_login` publica la URL de Auth y la clave publicable, y nada si la clave
  parece secreta.
- **Contraseña y token:** la contraseña nunca va a ELSA; el token vive solo en memoria y se valida con `/me`.
- **Lo que se conserva:** la demostración fake y el acceso por token, como alternativa.

## 2. Fase 2 · Tampella real (solo lectura)

| Comprobación | Resultado (HECHO MEDIDO, 02/12/2026) |
|---|---|
| Fuentes | Las dos localizadas en una ubicación conocida del usuario. Las huellas SHA-256 coinciden con [evidencia M3/M5](piloto-0-1/evidencia-m3-m5-pc1.md) |
| BOM de Ingeniería (XLSX) | 81 renglones, 49 con código SAP |
| Snapshot SAP (HTM) | 57 renglones: 52 materiales y 5 equipos |
| Rodamientos | **2**, presentes **en ambas fuentes**; cantidad instalada y unidad concordantes en los 2 |
| Observaciones | En SAP la descripción abrevia «ROD.», por eso una búsqueda por «rodamiento» no los encuentra en el HTM. En la BOM, la unidad de esos renglones está vacía y SAP dice `UND`; se registra tal cual |
| Piezas relacionadas | 6 más: cubiertas y tubo de cojinetes, adaptador, arandela y tuerca de montaje. Útiles para la demostración y verificables |
| Activo `tampella` en TEST | Existe (dominio `mantenimiento`, activo) |
| BOM en TEST | **Ninguna versión importada ni publicada** |
| Permiso del usuario de prueba sobre `tampella` | **Ninguno**: D1 era para `prensa-ejemplo` |
| Importador | Existente y suficiente: `POST /api/v1/technical/{d}/tampella/engineering-bom` y `/sap-snapshots`, después revisión (`/versions/{id}/review`) y publicación (`/versions/{id}/publish`). No hace falta uno nuevo |

**Cantidad instalada no es stock.** Las cantidades de la BOM y de SAP son unidades **instaladas** en el equipo. La
disponibilidad, el centro y el almacén salen **solo** de Materiales, por el lookup por código exacto que ya existe
(`availability`).

**Detalle privado:** `%LOCALAPPDATA%\ELSA\i01-3\tampella-rodamientos-PRIVADO.md` (códigos, descripciones y
conciliación). **Procedimiento de carga privado:** `%LOCALAPPDATA%\ELSA\i01-3\procedimiento-carga-tampella-PRIVADO.md`.

## 3. Fase 3 · Ruta mínima para generación real con Phi (A05.2), sin iniciar modelos

**Lo que ya existe:**
- `LlamaCppAdapter` (Phi-4-mini en llama-server);
- `GroundedGenerationService` (contexto, prompt, controles A04.1, verificación de citas y `AnswerAudit`);
- la compuerta intensiva con el plazo de 45 s (`assistant_generation_timeout_seconds`);
- `is_generated` y `answer_mode` en `AskResponse`;
- la interfaz, que ya muestra «Redactado por modelo · experimental» si `is_generated` es verdadero.

**Lo que falta**, por orden:
1. **Evidencia de BOM para el generador.** `GroundedGenerationService` genera sobre pasajes **documentales**
   (`EvidenceRetrievalPort`). Los rodamientos y sus códigos están en la **BOM estructurada**. Hace falta un adaptador
   de solo lectura que convierta los renglones publicados que encuentra la búsqueda literal en elementos de evidencia,
   con procedencia: activo, versión publicada y renglón.
   - **Qué ve Phi:** solo esos renglones.
   - **Disponibilidad de Materiales:** queda fuera del modelo y se sigue mostrando como bloque determinista.
2. **Modo generativo en `assistant.ask`.** Se activa con una configuración explícita (apagada por defecto) y solo con
   `llm_backend=llama_cpp` y el canal semántico apagado. Phi va **sin BGE-M3**: recuperación exacta y léxica; no hace
   falta que convivan.
   - **Compuerta:** pasa por la compuerta intensiva con el plazo de 45 s.
   - **Respuesta:** `answer_mode="generativo_experimental"`, `is_generated=true` y un bloque `generation` con el texto,
     las citas [E#] y el identificador de auditoría.
   - **Si algo falla:** si Phi no está, vence el plazo o falla la verificación, la respuesta es la determinista con
     `degradation`. Nunca un texto sin verificar.
3. **Garantías para cifras y códigos.**
   - **Controles que se reutilizan:** `missing_identifiers` (todo código preguntado debe estar en la evidencia) y
     `figures_missing_from_citations` (toda cifra con unidad debe estar en lo citado).
   - **Defensa adicional:** todo código de 7 dígitos del texto generado debe aparecer en un renglón citado; si no, se
     descarta.
4. **Contrato para B:** el bloque `generation`. La interfaz ya distingue lo generado de lo determinista.

**Identificación de la generación real:** `AnswerAudit`, con `llm_called`, `model` e identificador, en el log por
`request_id`, junto con `is_generated=true`. Una respuesta determinista nunca lleva `is_generated=true`.

**RAM:** Phi solo, en llama-server, sin BGE-M3 y con los umbrales actuales (arranque con más de 5120 MB y parada por
debajo de 1024 MB). La coexistencia con BGE-M3 no está acreditada ni hace falta.

## 4. Preguntas de la grabación y resultado esperado

Los códigos concretos están en el detalle privado.

| # | Pregunta | Ruta | Resultado esperado y verificable |
|---|---|---|---|
| 1 | «¿Qué rodamientos tiene la Tampella?» | BOM publicada (búsqueda literal; con Phi, redactado sobre esos renglones) | Los 2 rodamientos de la BOM con su descripción y su código SAP |
| 2 | «¿Cuáles son sus códigos SAP?» | Ídem | Los 2 códigos, idénticos a la BOM y al snapshot SAP |
| 3 | «¿Qué disponibilidad tiene el material <código>?» | Lookup de Materiales por código exacto | `availability` real de Materiales (disponible y comprometido), o «no devuelto» con su base. Nunca la cantidad instalada |
| 4 | «¿En qué centro y almacén se encuentra el <código>?» | Ídem | Las ubicaciones de `availability.material.stock_locations` |
| 5 | «Necesito dos unidades del <código>» | Ídem | La disponibilidad real frente a lo pedido. ELSA **no** reserva ni crea pedidos y lo dice; no hay salida a SAP en este alcance |

Para las preguntas 3 a 5 la pregunta debe llevar el **código exacto**: es la consulta de disponibilidad que ya existe.

## 5. Autorizaciones necesarias, todas remotas y pendientes

1. **Importar en TEST** la BOM de Ingeniería y el snapshot SAP de Tampella con el importador existente, como
   administrador.
2. **Revisar y publicar** la versión, con un revisor técnico distinto del que importa si así lo exige la separación de
   funciones.
3. **Conceder al usuario de prueba** lectura sobre `mantenimiento/tampella` (mecanismo D1, con su reversión).
4. **Implementar el modo generativo de §3** (código local, sin escrituras remotas), con su propio bloque o subbloque.
5. **Para grabar en remoto:** la ventana U2 o un despliegue autorizado.

## 6. A05.2 mínimo implementado (02/12/2026)

Recoge el [ADR 0043](adr/0043-redaccion-con-phi-sobre-la-bom-publicada.md). Lo que hay ahora:
- **Evidencia de la BOM:** BomEvidenceRetrieval convierte los renglones publicados en evidencia con procedencia.
- **Modo generativo** en ssistant.ask (`ELSA_ASSISTANT_GENERATIVE_ENABLED`, apagado por defecto). Phi va sin
  BGE-M3 y pasa por la compuerta de A05.3, con el plazo de 45 s.
- **Verificación:** citas, ningún número fuera de lo citado y auditoría con `llm_called`.
- **Respuestas:** `generation` y `is_generated=true` solo si la redacción supera la verificación; si no, la
  respuesta determinista con `degradation`.
- **Interfaz:** muestra «Respuesta redactada por el modelo» solo con `is_generated` y `generation`.
- **PC1:** `scripts\Start-ElsaMode.ps1 -Generative` exige llama-server y es incompatible con `-Semantic`.

**Pruebas** (simulación con un LLM con guion; **no** es una generación real de Phi):
- `tests/test_api_assistant_generation.py`: 14 PASS. Cubre:
  - evidencia con el código y la cantidad exactos y su procedencia;
  - redacción verificada → generada;
  - código inventado, cantidad inventada o sin citas → rechazada;
  - sin permiso → no se llama al modelo;
  - Phi caído y plazo agotado;
  - compuerta ocupada y RAM baja → no se llama al modelo;
  - apagado por defecto;
  - configuración que exige Phi y excluye BGE-M3.
- **Regresión** (sesión, asistente, documentos, configuración y servicio generativo): 139 PASS.

## 7. Carga demostrativa reducida (preparada, sin escribir en TEST)

- **Archivo:** selección `Tampella-seleccion-demostrativa-rodamientos.xlsx`, en `%LOCALAPPDATA%\ELSA\i01-3\`.
  - Copia del XLSX real con **solo los 2 rodamientos** en la hoja BOM y sus **3 modos de falla** en el AMEF.
  - Conserva hojas, cabeceras y columnas; el original queda intacto.
  - El parser del importador la acepta: 2 renglones de BOM, 3 modos y 3 avisos estructurales, los mismos que el
    original.
  - El nombre de archivo la identifica como **selección demostrativa**, no como BOM completa.
- **Snapshot SAP:** no hace falta para estas preguntas.

**Alcance exacto para autorizar** (una sola autorización):

| Elemento | Valor |
|---|---|
| Base de datos destino | Supabase **TEST** de ELSA (`papelsa-elsa`) |
| Activo | `tampella` (dominio `mantenimiento`), que ya existe |
| Registros | 1 importación de la selección: 2 renglones de BOM y 3 modos de falla. Revisión «aprobar» y publicación como versión 1 |
| Permiso temporal | Lectura sobre `mantenimiento/tampella` para el **usuario de prueba** existente (`0f81ed70…`) |
| Cuentas | La administradora existente (`9ae501b3…`) importa y concede; la revisión la hace la misma cuenta o un revisor existente, según la separación de funciones |
| Sin tocar | Materiales, otros activos, usuarios y permisos de otros equipos |
| Reversión | Revocar el permiso (`POST /admin/users/{id}/grants/revoke`) corta el acceso del usuario de prueba. **Revertir la revisión no despublica** una BOM ya publicada: la versión sigue vigente hasta que otra la reemplace. Por eso el ejecutor verifica el contenido exacto (2 códigos, 3 modos) **antes** de aprobar y publicar. Todo queda en la auditoría |

Después, **solo lectura:** lookup de los 2 códigos en Materiales con el JWT del usuario de prueba.

## 8. Grabación: ruta más corta

- **A (recomendada): navegador remoto por el relay.** PC1 hace solo de servidor: llama-server con Phi y ELSA léxica,
  sin BGE-M3 ni navegador.
  - **Despliegue:** requiere desplegar este código en el relay, que valida `generation`.
  - **Ventana:** `scripts\u2\run-u2-pc1.ps1 -Generative` (§9). U2 normal no cambia.
- **B: navegador local en PC1.** Phi, ELSA y un navegador en 8 GB. En I01 el navegador consumió unos 3 GB, así que no
  es recomendable sin medirlo antes.

**Consultas de la grabación** (con el contexto explícito: todavía no hay memoria conversacional; los códigos reales
están en el detalle privado):
1. «¿Qué rodamientos tiene la Tampella registrados en su BOM demostrativa?» → los dos rodamientos, con su referencia y
   su código SAP.
2. «¿Cuál es el código SAP del rodamiento de la polea de la Tampella?» → el código de ese componente, sin dárselo antes.
3. «¿Cuántas unidades tiene instaladas el rodamiento de la polea según la BOM?» → la cantidad instalada de ese renglón.
   La BOM no trae unidad para estos renglones.
4. «¿Tenemos existencias del material <código>?» → disponibilidad real de Materiales.
5. «¿En qué centros y almacenes está disponible el material <código>?» → centro y almacén reales de Materiales.
6. **Sin evidencia:** «¿Cuál es la velocidad máxima del motor de la Tampella?» → ELSA no redacta y declara la falta de
   evidencia.

Las preguntas 1 a 3 las redacta Phi sobre la BOM publicada, con citas. Las 4 y 5 las responde Materiales
(`availability`): con un código exacto en la pregunta, Phi no redacta (ADR 0043 §6).

## 9. Ventana generativa U2 (preparada, I01.3-S01)

`scripts\u2\run-u2-pc1.ps1` admite la opción explícita `-Generative`. Sin ella, la ventana es la de siempre.

- **Phi en lugar de BGE-M3, nunca los dos.**
  - Phi se carga antes que ELSA, solo con más de 5120 MB libres, con el perfil validado en R1.D: contexto 2560,
    salida 512, temperatura 0 y concurrencia 1.
  - Después del arranque se comprueba que el `n_ctx` real de llama-server es 2560.
  - Luego se lanza `Start-ElsaMode.ps1 -Generative`.
- **Modelo y servidor:** `-LlmModelPath` y `-LlamaServerPath`, o las variables `ELSA_LLM_MODEL_PATH` y
  `ELSA_LLAMA_SERVER_PATH`. El `.env` no cambia.
- **Relay:** el precheck exige además que el relay publique `GenerationBlock`; un relay anterior descartaría la
  redacción.
- **Protecciones sin cambios:** RAM vigilada durante toda la ventana con parada por debajo de 1024 MB, registro
  efectivo del nodo, restauración segura de Render verificada y veredicto de `elsa.pc1.u2_verdict`.
- **Detención:** al final se detienen ELSA y Phi. Si Phi no queda detenido, la detención falla.
- **Controles obligatorios añadidos** a R-a…R-e:
  - **G-a:** el bloque «Respuesta redactada por el modelo» aparece con citas y con el código del componente correcto.
    Queda registrado en `generation_validated`. La interfaz solo muestra ese bloque si la API marcó `is_generated=true`
    tras verificar citas y cifras.
  - **G-b:** una pregunta sin evidencia no produce bloque redactado.
