/**
 * Pantalla de acceso.
 *
 * Dos caminos según lo que diga el backend en /session/context:
 *
 * - **Demostración** (DEV con el proveedor de identidad fake): se ofrecen
 *   las personas del piloto. No es un atajo de seguridad; esos tokens son
 *   constantes del adaptador fake y la configuración lo prohíbe fuera de DEV.
 * - **Identidad real**: la sesión la emite el Supabase del Asistente de
 *   Materiales. ELSA no pide contraseña porque no es dueña de la identidad
 *   (CLAUDE.md, regla 5). Mientras no exista el enlace de sesión, se admite pegar
 *   el token para poder probar contra un ambiente real.
 *
 * En ambos casos el token se comprueba contra /me antes de entrar: si el
 * backend lo rechaza, no se entra.
 */

import { api, setToken } from '../api.js';
import { state } from '../state.js';
import { brandLogo, el, notice } from '../ui.js';

export function renderLogin({ onSignedIn }) {
  const context = state.context;
  const panel = el('div', { class: 'login-panel stack' });
  const feedback = el('div');

  async function trySignIn(token, button) {
    if (!token) return;
    feedback.replaceChildren();
    if (button) button.disabled = true;
    setToken(token);
    try {
      await api.me();
      await onSignedIn();
      return;
    } catch (error) {
      setToken(null);
      feedback.replaceChildren(notice('error', signInError(error)));
    } finally {
      if (button) button.disabled = false;
    }
  }

  panel.append(
    el('div', { class: 'card stack' }, [
      el('div', {}, [
        el('h1', { class: 'login-title' }, [
          'Entrar a ',
          el('span', { class: 'product-name', text: 'ELSA' }),
        ]),
        el('p', {
          class: 'muted',
          text: 'Asistente de mantenimiento de la Planta Molino Barbosa.',
        }),
      ]),
      feedback,
      buildIdentitySection(context, trySignIn),
    ]),
  );

  return el('div', { class: 'login' }, [
    // Cabecera oscura: versión negativa oficial del logotipo (manual, p. 17).
    el('header', { class: 'login-header' }, [brandLogo({ width: 132, dark: true })]),
    el('div', { class: 'login-main' }, [panel]),
  ]);
}

/**
 * Mensaje de un inicio de sesión fallido (I01.2). Se decide por el código estable del
 * backend, no solo por el estado HTTP: un 503 porque PC1 no responde NUNCA se presenta
 * como una cuenta deshabilitada, y viceversa.
 */
const SIGN_IN_ERRORS = {
  elsa_access_denied:
    'Esa identidad es válida, pero no tiene una cuenta activa en ELSA. Un administrador debe habilitarla.',
  account_disabled: 'Esa identidad no está habilitada en Materiales.',
  local_node_unavailable:
    'ELSA local no está disponible en este momento, así que tu acceso no se ha podido comprobar. ' +
    'Vuelve a intentarlo más tarde.',
  local_node_timeout: 'ELSA local no respondió a tiempo. Puedes volver a intentarlo.',
  local_node_invalid_response:
    'ELSA local devolvió una respuesta no válida y no se ha usado. Vuelve a intentarlo más tarde.',
  local_node_error: 'ELSA local no pudo completar la comprobación. Vuelve a intentarlo más tarde.',
  request_cancelled: 'La comprobación se canceló antes de terminar. Vuelve a intentarlo.',
  identity_provider_unavailable:
    'El proveedor de identidad no responde en este momento. Vuelve a intentarlo más tarde.',
  permissions_store_unavailable:
    'Los permisos de ELSA no se pueden consultar en este momento. Vuelve a intentarlo más tarde.',
  too_many_requests: 'Demasiadas solicitudes seguidas. Espera unos segundos y vuelve a intentarlo.',
  network_error: 'No se pudo contactar con el servidor. Revisa la conexión y vuelve a intentarlo.',
};

function signInError(error) {
  if (SIGN_IN_ERRORS[error.code]) return SIGN_IN_ERRORS[error.code];
  if (error.status === 401) return 'El token no es válido o ha caducado.';
  if (error.status === 403) return 'Esta identidad no tiene acceso permitido en ELSA.';
  if (error.status === 429) return SIGN_IN_ERRORS.too_many_requests;
  if (error.status >= 500) return 'El servicio no está disponible en este momento. Vuelve a intentarlo más tarde.';
  return error.message;
}

function buildIdentitySection(context, trySignIn) {
  const section = el('div', { class: 'stack' });

  if (context?.demo_mode && context.demo_identities.length > 0) {
    section.append(
      notice(
        'warn',
        'Ambiente de demostración: estas personas y sus datos son sintéticos. ' +
          'Elige con cuál quieres ver la aplicación.',
      ),
      el(
        'ul',
        { class: 'identity-list' },
        context.demo_identities.map((identity) =>
          el('li', {}, [
            el(
              'button',
              {
                class: 'identity-btn',
                type: 'button',
                onClick: (event) => trySignIn(identity.token, event.currentTarget),
              },
              [
                el('strong', { text: identity.label }),
                el('span', { class: 'muted', text: identity.description }),
              ],
            ),
          ]),
        ),
      ),
    );
    return section;
  }

  // Identidad real: la emite Materiales, no ELSA.
  const input = el('input', {
    type: 'password',
    id: 'token',
    autocomplete: 'off',
    placeholder: 'Token de sesión de Materiales',
  });
  const form = el(
    'form',
    {
      class: 'stack-sm',
      onSubmit: (event) => {
        event.preventDefault();
        trySignIn(input.value.trim(), form.querySelector('button'));
      },
    },
    [
      el('label', { for: 'token', text: 'Token de sesión' }),
      input,
      el('button', { class: 'btn btn-primary btn-block', type: 'submit', text: 'Entrar' }),
    ],
  );

  const login = context?.identity_login;
  if (login && login.auth_url && login.publishable_key) {
    // I01.3 (ADR 0042): correo y contraseña contra el Supabase Auth de Materiales,
    // directamente desde el navegador. La contraseña nunca va a ELSA y no se guarda.
    section.append(
      notice(
        'info',
        'Entra con tu cuenta del Asistente de Materiales. ELSA comprueba después esa sesión y ' +
          'aplica sus propios permisos; no recibe ni guarda tu contraseña.',
      ),
      buildPasswordForm(login, trySignIn),
      el('details', { class: 'stack-sm' }, [
        el('summary', { text: 'Usar un token de sesión' }),
        form,
      ]),
    );
    return section;
  }

  section.append(
    notice(
      'info',
      'La identidad la emite el Asistente de Materiales: ELSA verifica esa sesión y aplica ' +
        'sus propios permisos. Mientras el enlace de sesión no esté conectado, pega aquí el ' +
        'token para probar contra este ambiente.',
    ),
    form,
  );
  return section;
}

/** Errores del proveedor de identidad, sin repetir su texto (puede variar o filtrar detalles). */
export function passwordSignInError(status) {
  if (status === 0) return 'No se pudo contactar con el servicio de identidad. Revisa la conexión.';
  if (status === 400 || status === 401) return 'Correo o contraseña incorrectos.';
  if (status === 429) return 'Demasiados intentos. Espera un momento y vuelve a intentarlo.';
  return 'El servicio de identidad no está disponible en este momento. Vuelve a intentarlo más tarde.';
}

function buildPasswordForm(login, trySignIn) {
  const feedback = el('div');
  const email = el('input', { type: 'email', id: 'login-email', autocomplete: 'username', required: true });
  const password = el('input', {
    type: 'password',
    id: 'login-password',
    autocomplete: 'current-password',
    required: true,
  });
  const button = el('button', { class: 'btn btn-primary btn-block', type: 'submit', text: 'Entrar' });
  const form = el(
    'form',
    {
      class: 'stack-sm',
      onSubmit: async (event) => {
        event.preventDefault();
        feedback.replaceChildren();
        button.disabled = true;
        let token = null;
        try {
          let response;
          try {
            response = await fetch(`${login.auth_url}/token?grant_type=password`, {
              method: 'POST',
              headers: { apikey: login.publishable_key, 'Content-Type': 'application/json' },
              body: JSON.stringify({ email: email.value.trim(), password: password.value }),
            });
          } catch {
            response = null;
          }
          if (response && response.ok) {
            const data = await response.json().catch(() => null);
            token = data && typeof data.access_token === 'string' ? data.access_token : null;
          }
          if (!token) feedback.replaceChildren(notice('error', passwordSignInError(response ? response.status : 0)));
        } finally {
          // La contraseña no se conserva ni un instante más de lo necesario.
          password.value = '';
          button.disabled = false;
        }
        // ELSA valida la sesión con /me (y sus permisos) igual que con un token pegado.
        if (token) await trySignIn(token, button);
      },
    },
    [
      el('label', { for: 'login-email', text: 'Correo' }),
      email,
      el('label', { for: 'login-password', text: 'Contraseña' }),
      password,
      button,
      feedback,
    ],
  );
  return form;
}
