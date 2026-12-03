# I01.2 · Autorización remota y cierre del ejecutor U2

> Rama local `claude/i01-2-autorizacion-relay`, que sale de `main` @ `b38d6b1`. Sin push, despliegue ni escrituras
> remotas. Decisión arquitectónica: [ADR 0041](adr/0041-identidad-y-equipos-efectivos-por-el-relay.md).
> **Apto para revisión técnica. La validación remota real sigue pendiente.**

## 1. Resultado real de U2 (29/11/2026, HECHO MEDIDO)

Registro: `%LOCALAPPDATA%\ELSA\u2\run-20261129-220756`.

| Control | Resultado |
|---|---|
| Despliegue de Render y gates | PASS: `ready=200`, `identidad_fake=False`, `registro_sin_credencial=401`, `ask_sin_jwt=401` |
| PC1 solo servidor | PASS: 6015 MB libres al arrancar; 4022 MB tras arrancar ELSA |
| RAM mínima de la ventana | **1128 MB**: solo 104 MB por encima de la parada de 1024 MB |
| Interfaz remota | Accesible desde otro computador |
| Inicio de sesión | **Rechazado por autorización** |
| R-a … R-e | **OMITIDAS** (las 5) |
| Detención y restauración | PASS: `ready=200`, `identidad_fake=True`, `registro=404` |
| Veredicto del ejecutor | `SATISFACTORIA` (**falso**) |
| **Veredicto oficial** | **Infraestructura satisfactoria. Validación funcional bloqueada por autorización.** |

## 2. Diagnóstico (acreditado en código y en prueba)

**Causa del rechazo:**
1. `web/js/screens/login.js` valida la sesión con `GET /api/v1/me`.
2. En RELAY, `main.py` montaba el `/me` **local** (`api/v1/me.py` → `deps.current_principal`), que busca la cuenta en
   el repositorio de permisos **de Render**.
3. Render corre con `permissions_backend=memory` y **sin cuentas**, como debe (ADR 0035).
4. Resultado: `403 elsa_access_denied` para todo usuario legítimo.
5. `assistant_relay.py`, en cambio, ya delegaba la autorización en PC1: el inicio de sesión y las consultas tenían
   autoridades distintas.

**Reproducción:**
`tests/test_assistant_relay_end_to_end.py::test_original_defect_render_has_no_elsa_accounts_so_local_me_rejects_everyone`
monta la composición anterior (Render en RELAY, permisos en memoria vacíos y `/me` local) y obtiene
`403 elsa_access_denied` con un usuario válido.

**Causas descartadas:**
- **Identidad:** el JWT y el perfil de Materiales no fallaron; el arnés con identidad válida reproduce el 403.
- **Permisos de PC1:** el 403 no viene de PC1, porque el `/me` local de Render nunca llegaba a PC1.
- **Rate limit:** devolvería 429.

**Otras causas posibles del 403 visual:** la interfaz agrupaba cualquier 403 bajo «sin cuenta activa». Eso queda
corregido (§4.3).

**Lecturas que necesita la interfaz tras iniciar sesión:**
- **Imprescindibles:** `/me` y `/assets`. Sin `/assets` no hay equipo seleccionado y el chat no puede preguntar.
- **Toleradas:** el resumen técnico del equipo (`/knowledge/{d}/{a}`) y las capacidades de aporte
  (`/contributions/.../capability`). `state.js` las trata como opcionales.

**Registro efectivo del nodo:** se acreditó de forma indirecta: los gates pasaron y la interfaz respondió. El ejecutor
no lo leía de los logs del relay, que no son públicos. Queda para la próxima ventana, mediante el registro de la
ventana Modo ELSA (§8).

**Falso veredicto:** `run-u2-pc1.ps1` calculaba
`$failed = checks donde result ∈ {FAIL, DETENIDO}`, así que cinco `OMITIDO` daban «SATISFACTORIA».

## 3. Arquitectura anterior y corregida

```
ANTES (RELAY)                                   AHORA (RELAY, ADR 0041)
navegador -> Render /me  -> permisos de Render  navegador -> Render /me     -> relay identity.me -> agente -> PC1 GET /api/v1/me
             (vacios)    -> 403                 navegador -> Render /assets -> relay assets.list -> agente -> PC1 GET /api/v1/assets
navegador -> Render /ask -> relay -> PC1        navegador -> Render /ask    -> relay assistant.ask -> agente -> PC1 POST .../ask
```

**Garantías del modo corregido:**
- Render solo autentica (JWT y control de abuso) y valida la forma de los resultados.
- **Todos** los permisos los decide PC1, con la misma cadena de `deps` que en LOCAL.
- Render no tiene credenciales de PostgreSQL y no hay respaldo local.

## 4. Implementación

### 4.1 Operaciones del relay (lista cerrada)

| Operación | Llamada local | Parámetros | Lado Render |
|---|---|---|---|
| `assistant.ask` | `POST /api/v1/assistant/{d}/{a}/ask` | `AskParams` | sin cambios |
| `identity.me` (nueva) | `GET /api/v1/me` (ruta fija) | ninguno (`ReadParams` cerrado) | `GET /me` → `MeResponse` estricto; además, la identidad devuelta debe ser la del token |
| `assets.list` (nueva) | `GET /api/v1/assets` (ruta fija) | ninguno | `GET /assets` → `list[AssetView]` estricto. El agente envuelve la lista en `{"assets": […]}` |

### 4.2 Archivos

- **Protocolo y relay:**
  - `src/elsa/relay/protocol.py`: operaciones, `ReadParams`, `READ_OPERATIONS` y validación de la correspondencia
    entre operación y parámetros;
  - `relay/store.py` y `relay/service.py`: la operación viaja en la solicitud.
- **Agente:**
  - `src/elsa/agent/local_client.py`: `read()` con `READ_PATHS` fijos y `elsa_access_denied` y
    `permissions_store_unavailable` en la lista blanca;
  - `agent/runner.py`: la ruta se valida solo en `ask` y el envío va según la operación.
- **API:**
  - `src/elsa/api/v1/identity_relay.py` (nuevo);
  - `api/v1/assistant_relay.py`: correspondencia de los nuevos `detail` con los códigos públicos;
  - `src/elsa/main.py`: en RELAY se monta `identity_relay` en lugar de `me` y `assets` locales.
- **Interfaz:** `web/js/screens/login.js`: mensajes según el código estable (§4.3).
- **Ejecutor U2:**
  - `src/elsa/pc1/u2_verdict.py` (nuevo): la política del veredicto;
  - `scripts/u2/run-u2-pc1.ps1` (nuevo, versionado): el ejecutor.
- **Pruebas:**
  - `tests/test_assistant_relay_end_to_end.py` (+19);
  - `tests/test_relay_protocol.py` (operaciones cerradas y parámetros);
  - `tests/test_u2_verdict.py` (16);
  - ajustes de tipado en `test_relay_service.py` y `test_api_assistant_relay.py`.

### 4.3 Errores en la interfaz

`login.js` decide por `error.code`:
- `elsa_access_denied` → sin cuenta activa en ELSA;
- `account_disabled` → no habilitada en Materiales;
- `local_node_unavailable` → ELSA local no disponible y **acceso no comprobado**: nunca «cuenta deshabilitada»;
- `local_node_timeout`, `local_node_invalid_response`, `local_node_error` y `request_cancelled` → reintentar;
- `identity_provider_unavailable` y `permissions_store_unavailable`;
- 429 → demasiadas solicitudes;
- `network_error`;
- en otro caso, un mensaje genérico según el estado (401, 403 o 5xx).

El botón vuelve a quedar disponible para reintentar. **No** se implementó el formulario de correo y contraseña.

### 4.4 Ejecutor U2

- **Copia previa:**
  - `%LOCALAPPDATA%\ELSA\u2\run-u2-pc1.ps1.bak-20261130-055259`;
  - SHA-256 `0fca963d7573170bf13257bcb3166e319e4ef936a5c87e2467c0cacd23ef124b`;
  - registrado en `SHA256SUMS-antes-I01.2.txt`.
- **Versión versionada:** `scripts/u2/run-u2-pc1.ps1`. Toma la raíz del repositorio de su propia ubicación, escribe el
  registro en `%LOCALAPPDATA%\ELSA\u2\run-<fecha>` y no contiene secretos ni rutas personales.
  - **Control de acceso:** se comprueba **ACCESO** antes de R-a…R-e. Si falla, se registra la causa sin secretos, R-a…R-e
    pasan a `BLOQUEADO`, se detiene ELSA, se guía la restauración y el veredicto no es satisfactorio.
  - **Detención:** siempre se ejecuta en un `finally` (también ante Ctrl+C) y se verifica que el puerto 8000 y los
    procesos quedan libres.
  - **Gate nuevo:** `me_sin_jwt=401`.
  - **Aviso «FIN»:** se muestra **una vez**; la vigilancia de RAM sigue cada 250 ms.
- **Veredicto** (`python -m elsa.pc1.u2_verdict summary.json`):

  | Veredicto | Cuándo | Exit |
  |---|---|---|
  | SATISFACTORIA | Arranque, registro del nodo, acceso, rechazo del usuario sin cuenta, R-a…R-e, detención y restauración aprobados | 0 |
  | INSATISFACTORIA | Algún control obligatorio falló: una restauración fallida (que nunca queda oculta), la parada por RAM o un usuario sin cuenta ELSA que no fue rechazado | 3 |
  | BLOQUEADA | Arranque fallido, nodo no registrado o acceso denegado | 2 |
  | INCOMPLETA | Algún control omitido, detenido o sin verificar | 2 |
  | Parada operativa | Antes de la ventana (precondiciones o gates) | 1 |

- **Copia local:** `%LOCALAPPDATA%\ELSA\u2\run-u2-pc1.ps1` es ahora un **envoltorio** que llama a la versión del
  repositorio (SHA-256 `42d147f6…`).

## 5. Pruebas (simulación; no es validación real)

| Prueba | Resultado |
|---|---|
| Extremo a extremo (navegador simulado → Render RELAY con trampas en permisos, conocimiento y Materiales → relay real → agente real → ELSA local con permisos de prueba propios) | **31 passed** (19 nuevas) |
| Cubren: defecto original reproducido; inicio de sesión, equipos y consulta; usuario sin cuenta; perfil inactivo; cuenta ELSA deshabilitada; revocación tras iniciar sesión; sin token o token inválido (401, no llega a PC1); manipulación de identidad, alcances o roles; PC1 desconectado (503, sin respaldo); reentrada; respuesta de otro usuario; 3 respuestas malformadas; concurrencia sin mezcla; tiempo agotado; logs sin tokens; el agente solo lee rutas fijas | PASS |
| Protocolo (operaciones cerradas; lecturas sin parámetros; parámetros que no corresponden) | 97 passed |
| Relay, agente, autenticación, autorización, sesión, demo fake y blueprint de Render | **400 passed** |
| Regresión del asistente local (A05, I01.1, Materiales, compuerta, contenedor) | **165 passed** |
| Suites tocadas tras los ajustes de tipado | 234 passed |
| Política U2 (5 PASS, 5 OMITIDO, 1 FAIL + 4 PASS, 1 OMITIDO + 4 PASS, inicio de sesión, arranque, restauración, RAM, plazo e interrupción, CLI) | **16 passed**. Además, 4 `summary.json` reales escritos por PowerShell: el caso del 29/11 → `INCOMPLETA` exit 2 |
| Mensajes de inicio de sesión (node, 8 casos) | 8/8 PASS |
| ruff y formato | Limpios |
| mypy | Solo los 3 avisos de Windows en `bench/runner.py`, anteriores a este bloque |
| gitleaks (pre-commit) | Passed en cada commit |
| Suite completa | **No ejecutada:** queda para la CI cuando se autorice la publicación |

**Usuario con alcance limitado:** se acredita con el ingeniero, que solo ve `tampella`, y con la revocación, que deja la
lista vacía. No se añadió un segundo equipo sintético.

## 6. Seguridad

- **Lista cerrada:** las operaciones no aceptan parámetros, rutas, métodos ni cabeceras del navegador. No hay proxy
  genérico.
- **Identidad:** viaja el token del propio usuario, se exige que `/me` devuelva al titular y se conserva el rechazo de
  la reentrada.
- **Límites:** se conservan los plazos, la capacidad, la entrega una sola vez (at-most-once) y la cancelación. Las
  lecturas no usan el vigilante de desconexión: si la petición se cancela, `submit` retira la solicitud, y si nadie la
  atiende vence por su plazo.
- **Logs:** el evento `identity_relayed` lleva operación, identificador, resultado y duración; nunca tokens.
- **Sin escrituras remotas** por las operaciones nuevas, que son GET de solo lectura.
- **Riesgos residuales:**
  - el resumen técnico, los aportes, la revisión y la administración no funcionan en remoto (ADR 0041, limitación
    aceptada);
  - un agente antiguo con un Render nuevo deja el inicio de sesión remoto en 503 hasta actualizar PC1 (falla cerrado).

## 7. RAM

**Límites sin cambios:**
- arranque con más de 5320 MB libres;
- parada por debajo de 1024 MB;
- PC1 dedicado al servidor, sin navegador ni Claude.

El mínimo observado, 1128 MB, deja **104 MB** de margen. **No** demuestra capacidad para producción.

## 8. Despliegue posterior y rollback

**Orden** (requiere autorización):
1. Push y PR de esta rama; CI completa; merge.
2. **PC1:** `git switch main`, `git pull --ff-only`, y el Modo ELSA se reinicia al lanzar U2.
3. **Render** (`elsa-relay-pilot`): *Deploy latest commit*, sin cambiar variables.
4. **Verificación pública:** `openapi.json` incluye las rutas `/me` y `/assets` y los modelos anteriores.

**Rollback:**
- **Render:** *Rollback* al despliegue anterior.
- **Repositorio:** revertir el merge.
- **PC1:** `git checkout <sha anterior>`.

El agente nuevo es compatible con un Render antiguo, así que revertir solo Render es seguro.

## 9. Pendientes de validación real

1. Una ventana U2 con el código fusionado:
   - inicio de sesión real del usuario de prueba;
   - R-a…R-e;
   - un usuario sin cuenta, que debe recibir 403 `elsa_access_denied`;
   - registro del nodo leído en la ventana Modo ELSA.
2. La suite completa en CI.

## 10. Acciones del operador en la próxima U2

1. Tras el merge y P2: reiniciar PC1 sin abrir nada. Ejecutar
   `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\u2\run-u2-pc1.ps1 -ExpectedHead <sha de main>`.
2. En Render, pegar las variables temporales (el hash está en el portapapeles) y pulsar **Save and deploy**. Esperar a
   que quede **Live** y escribir `LISTO`.
3. Cuando el script lo diga, comprobar en la ventana Modo ELSA que aparece el registro del nodo `pc1-pilot`.
4. En el otro computador:
   - `get-test-token.ps1`;
   - abrir `https://elsa-relay-pilot.onrender.com/app/` y pegar el token;
   - comprobar que entra y ve su equipo;
   - hacer R-a…R-e.
5. Volver a PC1: escribir `FIN`, responder ACCESO y R-a…R-e, restaurar Render (**Save and deploy**) y escribir
   `RESTAURADO`.

## 11. Ajustes de revisión del PR #74

| # | Hallazgo | Corrección | Prueba |
|---|---|---|---|
| 1 | La restauración se aprobaba con cualquier código del registro del nodo distinto de 401 y 200, incluidos un 500 o un fallo de conexión | Se exige **404 exacto**, además de `ready=200` e identidad `fake`. Lo decide `u2_verdict.restoration_ok` a partir de lo observado (`summary.restore`), no un booleano del script | 8 casos de `restoration_ok` (404, 500, -1, 401, identidad real, 503, mal formado, sin observar); un 500 con R-a…R-e aprobados → INSATISFACTORIA |
| 2 | Si vencía el plazo, había una interrupción o un error tras pedir el cambio en Render, podía faltar la guía de restauración | `RenderTouched` se marca **en cuanto se pide** el cambio, y un `try/finally` envuelve todo desde ese punto: si la restauración no se mostró, se muestra al salir | Simulación con la `Show-Restore` real: con `exit` y con error la tabla aparece 1 vez; si ya se mostró, no se repite |
| 3 | La comprobación del despliegue no distinguía I01.2 de I01.1, porque `MaterialSearchBlock` y `DocumentsBlock` ya existían | Con el relay activo, los gates exigen en `openapi.json` los `operationId` `me_via_relay` y `assets_via_relay`, que solo existen en I01.2. Si faltan, se para y se guía la restauración. Con la configuración segura (modo local) esas rutas no se montan, por eso la comprobación va en los gates y no en el *precheck* | Análisis sintáctico; la prueba real queda para U2 |
| 4 | El veredicto no exigía el registro efectivo del nodo ni el rechazo del usuario sin cuenta ELSA | Son **obligatorios**. **Registro del nodo:** evento `node_registered` en `%LOCALAPPDATA%\ELSA\mode\logs\agent.log` escrito tras el arranque, con un plazo de 90 s. **Usuario sin cuenta:** control `SIN-CUENTA`, que confirma el operador tras ACCESO. Resultado: nodo no registrado → BLOQUEADA; sin cuenta aceptado → INSATISFACTORIA; sin evaluar → INCOMPLETA | 4 casos nuevos en `test_u2_verdict.py` (27 en total) |

**Para la próxima U2:** hace falta una cuenta de Materiales **sin** cuenta en ELSA para el control `SIN-CUENTA`. Si
no existe, el veredicto será INCOMPLETA y no SATISFACTORIA.

**Revisión del 02/12/2026 (misma corrección, más evidencia):**
- **Hallazgo 2:**
  - **Evidencia:** si la ventana termina sin verificar la restauración (plazo, Ctrl+C, error o gates fallidos),
    `summary.json` registra `restore_pending: true` y `restore: null`. El veredicto es entonces INCOMPLETA.
  - **Paradas operativas:** `Stop-U2` también deja en el registro `stopped_ok`, la detención verificada del Modo
    ELSA.
- **Hallazgo 4:**
  - **Registro del nodo:** debe aparecer en la **misma línea** del log el evento `node_registered` y el
    `node_id` `pc1-pilot` (parámetro `-NodeId`). Un registro de otro nodo no cuenta.
  - **Controles obligatorios:** registro del nodo, inicio de sesión del usuario autorizado (ACCESO), rechazo 403 del
    usuario sin cuenta (SIN-CUENTA), R-a…R-e, detención y restauración con 404 exacto. Ninguno puede faltar ni quedar
    omitido para llegar a SATISFACTORIA.
  - **Cuentas:** solo cuentas de prueba existentes; no se crean usuarios ni se cambian permisos.

**Corrección final del PR #74 (registro del nodo):**
- **Problema:** `rotate_logs()` mueve el log anterior a `agent.prev.log` y `processes.py` abre el nuevo con
  `wb`. Usar el tamaño del log anterior como posición de lectura podía saltarse un registro válido.
- **Ahora:** el ejecutor lee entero el `agent.log` actual y acepta solo una línea JSON que cumpla las tres
  condiciones:
  - evento o mensaje igual a `node_registered`;
  - `node_id` igual al indicado en `-NodeId` (`pc1-pilot`);
  - `timestamp` no anterior al arranque de la ventana, con un margen de 5 s.
- **RAM:** la vigilancia sigue durante los 90 s de espera.
- **Prueba focalizada:** la función `Test-NodeRegistered` del script, con 6 casos: registro actual, otro nodo,
  registro antiguo, línea ilegible o sin fecha, solo `agent_started` y archivo ausente.
