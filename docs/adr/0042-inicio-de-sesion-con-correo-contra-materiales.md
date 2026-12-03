# ADR 0042 — Inicio de sesión con correo y contraseña contra el Supabase Auth de Materiales

- Estado: **propuesto** (2026-12-02). Queda aceptado con el merge del PR de I01.3.
- Bloque: **I01.3**, preparación de la demostración.
- **Decide:**
  - la interfaz web ofrece un formulario de correo y contraseña que se autentica **directamente desde el navegador**
    contra el Supabase Auth de Materiales;
  - el token de sesión vive **solo en memoria**.
- **Modifica** la decisión implícita en `web/js/screens/login.js` («ELSA no pide contraseña porque no es dueña de la
  identidad»): ELSA sigue sin recibir ni guardar la contraseña, pero ofrece el formulario.
- **No modifica:**
  - el [ADR 0002](0002-identidad-de-materiales-autorizacion-en-backend.md): la identidad la emite Materiales y los permisos
    los aplica ELSA;
  - el [ADR 0041](0041-identidad-y-equipos-efectivos-por-el-relay.md): en remoto, `/me` lo resuelve PC1.
- Implementación:
  - `src/elsa/api/v1/session.py`: `identity_login`;
  - `web/js/screens/login.js`: formulario y mensajes;
  - `web/js/api.js`: token en memoria.

## Contexto

Con identidad real, la web pedía **pegar un JWT de Materiales**. No es operable para PAPELSA, y bloqueaba una
demostración grabada desde el navegador.

## Decisión

1. **Datos públicos para el formulario.** `GET /api/v1/session/context` añade `identity_login` **solo** con
   `ELSA_AUTH_PROVIDER=supabase` y Materiales configurado.
   - **Contenido:** `{provider: "supabase", auth_url: "<materiales>/auth/v1", publishable_key}`. La clave es la
     publicable, pública por diseño.
   - **Protección:** solo se publica una clave con la forma `sb_publishable_<caracteres>`. Cualquier otra
     (`sb_secret_…`, un JWT `anon` o `service_role`, un valor vacío tras el prefijo) deja el campo en `null`: falla
     cerrado y queda el acceso por token.
   - **Demostración fake:** sin cambios; `identity_login` es `null`.
2. **Autenticación desde el navegador.**
   - **Petición:** `POST <auth_url>/token?grant_type=password` con `apikey` = la clave publicable.
   - **La contraseña:** va solo a Materiales. Se borra del campo tras cada intento. No se guarda ni se envía a ELSA.
   - **Errores:** se muestran sin repetir el texto del proveedor (400/401, 429, sin red, 5xx).
3. **Validación en ELSA, como siempre.** El `access_token` obtenido pasa por la misma vía que un token pegado: `/me`,
   y con él cuenta, estado y alcances en ELSA (o en PC1, en remoto).
4. **Token solo en memoria.**
   - **Almacenamiento:** `api.js` deja de usar `sessionStorage`.
   - **Efecto:** recargar o cerrar la pestaña cierra la sesión.
   - **Sin refresco:** no se guarda ni se usa el `refresh_token`; la sesión caduca con el token (unos 60 min).
5. **Alternativa conservada.** El acceso por token sigue disponible tras «Usar un token de sesión», para que el
   formulario nunca bloquee una demostración.

## Consecuencias

- **Para el usuario:** inicia sesión con su cuenta de Materiales y no necesita scripts ni JWT.
- **Recargas:** recargar la página obliga a iniciar sesión otra vez. Es aceptable y más seguro en equipos compartidos
  de planta.
- **Dependencia de Materiales:** el navegador habla con el Supabase de Materiales; un fallo de ese servicio impide
  iniciar sesión. Se declara con el mensaje de servicio no disponible.
- **Sin cambios** en Materiales, en permisos ni en el relay.

## Alternativas descartadas

- **Pasar la contraseña por ELSA**, como proxy de inicio de sesión: ELSA la recibiría, contra el principio de no ser
  dueña de la identidad.
- **Redirección o enlace mágico desde Materiales:** exige cambiar la configuración de Materiales, que no se toca.
- **Token en `localStorage`:** sobrevive a la pestaña y queda expuesto a cualquier script de la página durante días.
