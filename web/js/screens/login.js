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
