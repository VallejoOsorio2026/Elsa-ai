# ADR 0041 — Identidad y equipos efectivos por el relay (`identity.me`, `assets.list`)

- Estado: **propuesto** (2026-11-30). Queda aceptado con el merge del PR de I01.2.
- Bloque: **I01.2**, corrección de la autorización remota.
- **Decide:**
  - en modo RELAY, `GET /api/v1/me` y `GET /api/v1/assets` los resuelve **PC1**, igual que `assistant.ask`;
  - el protocolo relay V1 suma **dos operaciones cerradas, de solo lectura y sin parámetros**.
- **Cierra** lo que el [ADR 0033](0033-modo-de-ejecucion-de-assistant-ask-local-o-relay.md) §5 dejó «para su propio
  ADR». **Amplía** la lista cerrada del [ADR 0030](0030-protocolo-relay-render-pc1-v1.md) sin crear un proxy
  genérico.
- **No decide:**
  - el formulario de correo y contraseña, que es un bloque aparte;
  - las rutas de aportes, revisión, administración ni el resumen técnico del equipo en remoto.
  Fuera de RELAY, todas siguen como estaban.
- Implementación:
  - `src/elsa/relay/protocol.py`: `Operation.IDENTITY_ME`, `Operation.ASSETS_LIST`, `ReadParams` y
    `READ_OPERATIONS`;
  - `src/elsa/relay/service.py`, `store.py`;
  - `src/elsa/agent/local_client.py`, `runner.py`;
  - `src/elsa/api/v1/identity_relay.py`;
  - `src/elsa/main.py`.

## Contexto

En la ventana U2 del 29/11/2026, la infraestructura funcionó:
- el despliegue estaba Live;
- los gates de Render dieron 401 en el registro del nodo y en el `ask` sin JWT;
- ELSA local arrancó en PC1;
- la interfaz era accesible desde otro computador.

Pero **el inicio de sesión fue rechazado**. Causa, acreditada en el código y reproducida en una prueba:
1. La interfaz valida la sesión con `GET /api/v1/me` (`web/js/screens/login.js`).
2. En RELAY, Render montaba el `/me` local (`api/v1/me.py` → `deps.current_principal`), que busca la cuenta en el
   repositorio de permisos **de Render**.
3. Render corre con `permissions_backend=memory` y sin cuentas. No tiene, ni debe tener, la base de permisos de ELSA
   (ADR 0035).
4. `get_account` devolvía `None` y la respuesta era `403 elsa_access_denied` para todo usuario legítimo.

Mientras tanto, `assistant.ask` ya delegaba la autorización en PC1 (ADR 0033 §3). El inicio de sesión y las
consultas usaban, por tanto, dos autoridades de permisos distintas.

## Decisión

1. **Una sola autoridad de permisos, también en remoto: PC1.**
   - **En RELAY:** `/me` y `/assets` se sirven con un router propio (`identity_relay`), en lugar de los locales.
     Nunca hay respaldo con los permisos de Render.
   - **Fuera de RELAY:** se montan los routers de siempre.
2. **Dos operaciones nuevas en la lista cerrada del protocolo V1:**

   | Operación | Llamada local fija | Parámetros | Resultado en el cable |
   |---|---|---|---|
   | `identity.me` | `GET /api/v1/me` | ninguno (`ReadParams` vacío y cerrado) | el objeto `MeResponse` |
   | `assets.list` | `GET /api/v1/assets` | ninguno | `{"assets": [AssetView…]}`, porque el resultado del protocolo siempre es un objeto |

   - **Correspondencia:** `Request` valida que `operation` y `params` correspondan. Una lectura con cualquier campo, o
     `assistant.ask` sin sus parámetros, se rechaza.
   - **Rutas:** el agente tiene una **ruta fija por operación**. Render no aporta segmentos, métodos, cabeceras ni
     filtros.
3. **Render autentica y no autoriza.**
   - **Lo que hace:** JWT y control de abuso (`admitted_identity`), rechazo de la reentrada (`X-Elsa-Relay-Hop`) y
     envío al relay con el token del propio usuario.
   - **Lo que hace PC1:** la cadena completa de `deps`: perfil en Materiales, cuenta y estado en ELSA, y alcances.
4. **Validación del resultado en Render.**
   - **Modo estricto:** contra los mismos modelos de LOCAL (`MeResponse`, `list[AssetView]`).
   - **Misma identidad:** `/me` debe devolver la identidad del token (`external_user_id == sub`). Una respuesta de otro
     usuario se descarta (`503 local_node_invalid_response`).
5. **Errores con los códigos ya establecidos.**
   - **401:** token ausente, inválido o caducado.
   - **403 `elsa_access_denied`:** sin cuenta activa en ELSA.
   - **403 `account_disabled`:** perfil inactivo en Materiales.
   - **503 `local_node_unavailable`:** PC1 fuera de línea.
   - **503 `local_node_timeout`:** tiempo agotado.
   - **503 `local_node_invalid_response`** o **`local_node_error`:** respuesta no válida.
   - **503 `permissions_store_unavailable`** e **`identity_provider_unavailable`:** almacenes o proveedor no disponibles.
   - **429:** saturación.

   El agente reenvía en `detail` solo los códigos de su lista blanca, a la que se añaden `elsa_access_denied` y
   `permissions_store_unavailable`.
6. **Compatibilidad y orden de despliegue.** El protocolo sigue en `"1"`:
   - **Agente nuevo con Render antiguo:** el Render antiguo solo envía `assistant.ask`, que el agente nuevo atiende
     igual.
   - **Render nuevo con agente antiguo:** el agente antiguo rechaza la operación desconocida y el usuario recibe 503.
     Falla cerrado, sin conceder nada.
   - **Orden:** primero **PC1** (`git pull` y reinicio del Modo ELSA), después **Render**.

## Consecuencias

- **Acceso remoto:** un usuario con cuenta y alcance en la ELSA de PC1 puede iniciar sesión en remoto, cargar sus
  equipos y consultar. Render sigue sin credenciales de PostgreSQL.
- **Revocación:** como cada consulta se autoriza de nuevo en PC1, retirar un permiso surte efecto en la siguiente
  petición.
- **PC1 fuera de línea:** si PC1 cae, el inicio de sesión remoto falla con `503` explícito, nunca con un permiso de
  Render.
- **Limitación aceptada:** en RELAY siguen en Render, y por eso fallan en remoto con 403, el resumen técnico del equipo
  (`/knowledge/{d}/{a}`), las capacidades de aporte (`/contributions/.../capability`), los aportes, la revisión y la
  administración. La interfaz tolera esos fallos: la consulta funciona. Abrirlas en remoto exigiría operaciones nuevas
  y otra decisión.

## Alternativas descartadas

- **Dar a Render acceso a la base de permisos de ELSA:** contradice el ADR 0035 y pondría credenciales de base de datos
  en Render.
- **Sembrar cuentas en Render, o activar `DEMO_SEED` o el bootstrap:** serían una segunda autoridad de permisos,
  desincronizada.
- **Un proxy HTTP genérico por el relay:** contradice el ADR 0030, porque Render podría ordenar cualquier llamada a
  PC1.
- **Confiar en los alcances que declara el navegador:** viola el principio de denegar por defecto.
