/**
 * Chat piloto.
 *
 * La conversación vive en el navegador; el backend no guarda historial en
 * este bloque. Cada respuesta llega marcada con el motor que la produjo, y
 * la interfaz lo enseña: mientras no haya modelo de lenguaje, decir que lo
 * hay sería mentir sobre una herramienta de la que depende un mantenimiento.
 */

import { api } from '../api.js';
import { state } from '../state.js';
import { announce, el, formatBytes, notice } from '../ui.js';
import { createComposer } from '../composer.js';

const messages = [];
let chatLog = null;

export function renderChat(outlet) {
  const log = el('div', { class: 'chat-log', role: 'log', 'aria-live': 'polite' });
  chatLog = log;
  const wrapper = el('div', { class: 'chat' }, [log]);

  const composer = createComposer({
    placeholder: 'Pregunta por un componente, un subsistema o un código de material…',
    submitLabel: 'Preguntar',
    onSubmit: ({ text, attachments }) => ask(log, text, attachments),
  });

  wrapper.append(composer.element);
  outlet.append(wrapper);
  renderLog(log);
}

/**
 * Envía una pregunta. La usan el compositor y el botón «Reintentar» de un
 * aviso `busy`/`memory_low`: el reintento es siempre una acción del usuario,
 * nunca un bucle automático (contrato A05, §4.5).
 */
async function ask(log, text, attachments) {
  pushUser(text, attachments);
  renderLog(log);
  const pending = { role: 'pending' };
  messages.push(pending);
  renderLog(log);
  try {
    const answer = await api.request(
      `/assistant/${state.scope.domain}/${state.scope.asset}/ask`,
      {
        method: 'POST',
        body: {
          question: text,
          attachments: attachments.map((file) => ({
            filename: file.name,
            byte_size: file.size,
            content_type: file.type || null,
          })),
        },
      },
    );
    messages[messages.indexOf(pending)] = { role: 'assistant', answer, question: text };
    announce('Respuesta recibida.');
  } catch (error) {
    messages[messages.indexOf(pending)] = { role: 'error', error };
  }
  renderLog(log);
}

function pushUser(text, attachments) {
  messages.push({
    role: 'user',
    text,
    attachments: attachments.map((file) => ({ name: file.name, size: file.size })),
  });
}

function renderLog(log) {
  log.replaceChildren();
  if (messages.length === 0) {
    log.append(buildIntro());
    return;
  }
  let last = null;
  for (const message of messages) {
    last = buildMessage(message);
    log.append(last);
  }
  // La página es la que se desplaza, no el registro. Una respuesta se muestra desde su
  // inicio (procedencia y avisos), no desde el final, que quedaría bajo el compositor.
  const lastMessage = messages[messages.length - 1];
  if (last && lastMessage.role !== 'user' && lastMessage.role !== 'pending') {
    last.scrollIntoView({ block: 'start' });
  } else {
    window.scrollTo({ top: document.documentElement.scrollHeight });
  }
}

function buildIntro() {
  const name = state.asset?.name || state.scope?.asset || 'el equipo';
  return el('div', { class: 'empty chat-intro stack-sm' }, [
    el('h2', { class: 'chat-intro-title', text: `Pregunta sobre ${name}.` }),
    el('p', {
      class: 'muted',
      text:
        'Este piloto busca literalmente los términos de tu pregunta en el conocimiento ' +
        'publicado. No interpreta, no resume y no completa lo que falte.',
    }),
  ]);
}

function buildMessage(message) {
  if (message.role === 'user') return buildUserMessage(message);
  if (message.role === 'pending') {
    // La búsqueda documental tarda unos segundos (A05 §4.8): se dice.
    return el('div', { class: 'msg msg-assistant msg-pending' }, [
      el('span', { class: 'spinner', role: 'status', 'aria-label': 'Buscando' }),
      el('span', { class: 'muted', text: 'Buscando en el conocimiento publicado…' }),
    ]);
  }
  if (message.role === 'error') {
    return el('div', { class: 'msg msg-assistant' }, [
      notice('error', message.error.message),
    ]);
  }
  return buildAnswer(message);
}

function buildUserMessage(message) {
  return el('div', { class: 'msg msg-user' }, [
    el('p', { text: message.text }),
    message.attachments.length > 0
      ? el(
          'ul',
          { class: 'chip-list' },
          message.attachments.map((file) =>
            el('li', { class: 'chip', text: `${file.name} · ${formatBytes(file.size)}` }),
          ),
        )
      : null,
  ]);
}

function buildAnswer({ answer, question }) {
  const body = el('div', { class: 'msg msg-assistant stack-sm' });

  // La procedencia va arriba, no en una nota al pie: es lo primero que
  // necesita saber quien va a actuar sobre un equipo.
  body.append(buildOrigin(answer));

  // La degradación va antes que el contenido: explica por qué falta una
  // parte, sin invalidar el resto (BOM, AMEF y Materiales siguen valiendo).
  if (answer.degradation) body.append(buildDegradation(answer.degradation, question));

  // A05.2: redacción de Phi, solo si el backend la entrega verificada (is_generated y
  // generation). Se muestra como TEXTO, con las citas a la BOM publicada; las existencias
  // siguen en el bloque de disponibilidad de Materiales, no aquí.
  if (answer.is_generated === true && answer.generation) body.append(buildGeneration(answer.generation));

  // «Buscar material:» es una intención explícita (ADR 0040): los candidatos de
  // Materiales van primero; documentos, BOM y AMEF siguen debajo, sin cambios.
  if (answer.material_search) body.append(buildMaterialCandidates(answer.material_search));

  body.append(el('p', { text: answer.message }));

  if (answer.source) {
    body.append(el('p', { class: 'muted', text: `Fuente: ${answer.source}.` }));
  }

  if (answer.documents) body.append(buildDocuments(answer.documents));

  if (answer.components.length > 0) {
    body.append(buildComponents(answer.components));
  }
  if (answer.failure_modes.length > 0) {
    body.append(buildFailureModes(answer.failure_modes));
  }
  if (answer.availability) {
    body.append(buildAvailability(answer.availability));
  }
  if (answer.attachment_note) {
    body.append(notice('info', answer.attachment_note, 'Adjuntos'));
  }
  return body;
}

/**
 * Motor y modo de la respuesta, tal como los declara el backend.
 *
 * «Sin IA» solo se muestra si el backend dice `is_generated: false`. El modo
 * generativo (A05.2) aún no existe: la rama queda preparada para cuando el
 * backend lo declare, nunca porque la interfaz lo suponga.
 */
function buildOrigin(answer) {
  const generated = answer.is_generated === true;
  const mode = answer.answer_mode;
  return el('div', { class: 'answer-origin' }, [
    generated
      ? el('span', { class: 'tag tag-pending', text: 'Redactado por modelo · experimental' })
      : el('span', { class: 'tag tag-sim', text: 'Sin IA' }),
    mode && mode !== 'documental'
      ? el('span', { class: 'tag tag-draft', text: `Modo: ${mode}` })
      : null,
    el('span', { class: 'muted', text: answer.engine_label }),
  ]);
}

function buildGeneration(generation) {
  const section = el('div', { class: 'evidence stack-sm' }, [
    el('h3', { text: 'Respuesta redactada por el modelo' }),
    notice(
      'info',
      `Redactada por ${generation.model} con la BOM publicada y verificada: cada código y cantidad ` +
        'está en los renglones citados. La disponibilidad sale de Materiales.',
      'Experimental',
    ),
    el('p', { class: 'generation-text', text: generation.text }),
  ]);
  const citations = generation.citations || [];
  if (citations.length > 0) {
    section.append(
      el(
        'ul',
        { class: 'chip-list', 'aria-label': 'Renglones citados' },
        citations.map((c) => el('li', { class: 'chip', text: `${c.marker} · ${c.reference}` })),
      ),
    );
  }
  return section;
}

const DEGRADATION_LABEL = {
  semantic_unavailable: 'Búsqueda semántica no disponible',
  documents_unavailable: 'Documentos no disponibles',
  busy: 'Nodo ocupado',
  memory_low: 'Nodo sin memoria suficiente',
  generation_unavailable: 'Redacción con modelo no disponible',
  generation_rejected: 'Redacción del modelo descartada',
};

const RETRY_DELAY_MS = 5000;

/**
 * Aviso de degradación. Para `busy` y `memory_low` ofrece «Reintentar»,
 * habilitado al cabo de unos segundos: un clic, una petición. Sin bucle.
 */
function buildDegradation(degradation, question) {
  const label = DEGRADATION_LABEL[degradation.reason] || `Aviso: ${degradation.reason}`;
  const box = el('div', { class: 'degradation stack-sm' }, [
    notice('info', degradation.detail, label),
  ]);
  if ((degradation.reason === 'busy' || degradation.reason === 'memory_low') && question) {
    const retry = el('button', {
      class: 'btn btn-secondary',
      type: 'button',
      disabled: true,
      text: 'Reintentar',
      onClick: () => {
        retry.disabled = true;
        ask(chatLog, question, []);
      },
    });
    setTimeout(() => {
      retry.disabled = false;
    }, RETRY_DELAY_MS);
    box.append(
      el('div', { class: 'degradation-actions' }, [
        retry,
        el('span', {
          class: 'muted',
          text: 'Vuelve a enviar la misma pregunta. Disponible en unos segundos.',
        }),
      ]),
    );
  }
  return box;
}

const DOCUMENT_FILTER_LABEL = {
  identifier_not_in_evidence: 'el código preguntado no aparece en ningún pasaje',
  off_topic_evidence: 'los pasajes cercanos tratan de otro tema',
};

const CHANNEL_LABEL = { exact: 'exacto', lexical: 'léxico', semantic: 'semántico' };

/**
 * Bloque documental (contrato A05.1). Los pasajes son extractos LITERALES
 * con su cita: se muestran como texto, nunca como HTML, y nunca como una
 * respuesta redactada.
 */
function buildDocuments(documents) {
  const section = el('div', { class: 'evidence stack-sm' }, [
    el('h3', { text: 'Documentos publicados' }),
  ]);

  if (documents.status === 'no_evidence') {
    section.append(notice('info', documents.message, 'Sin evidencia'));
    const why = DOCUMENT_FILTER_LABEL[documents.filtered_reason] || documents.filtered_reason;
    if (why) section.append(el('p', { class: 'muted', text: `Se descartaron pasajes: ${why}.` }));
    return section;
  }
  if (documents.status === 'unavailable') {
    section.append(notice('info', documents.message, 'No disponible'));
    return section;
  }
  if (documents.status !== 'found') {
    section.append(el('p', { class: 'muted', text: `Estado: ${documents.status}` }));
    section.append(el('p', { text: documents.message }));
    return section;
  }

  // Fuerza de la evidencia: «weak» es no concluyente y se dice antes de
  // enseñar un solo pasaje.
  if (documents.evidence_strength === 'weak') {
    section.append(
      notice(
        'warn',
        'Pasajes relacionados; puede que no respondan exactamente a la pregunta.',
        'No concluyente',
      ),
    );
  } else if (documents.evidence_strength === 'sufficient') {
    section.append(
      el('p', {}, [el('span', { class: 'tag tag-approved', text: 'Evidencia suficiente' })]),
    );
  } else if (documents.evidence_strength && documents.evidence_strength !== 'none') {
    section.append(
      el('p', { class: 'muted', text: `Fuerza de la evidencia: ${documents.evidence_strength}` }),
    );
  }
  if (documents.message) section.append(el('p', { text: documents.message }));

  // Los pasajes llegan en orden de pertinencia. Se muestran primero los mejor
  // clasificados (los mismos que el backend exige que traten el tema, I01.1) y
  // el resto queda plegado tras un botón: nada se oculta sin poder verlo.
  const passages = documents.passages || [];
  const first = passages.slice(0, VISIBLE_PASSAGES);
  const rest = passages.slice(VISIBLE_PASSAGES);
  section.append(
    el(
      'ol',
      { class: 'source-list' },
      first.map((passage) => el('li', { class: 'source-item' }, buildPassage(passage))),
    ),
  );
  if (rest.length > 0) section.append(buildMorePassages(rest, first.length));
  const queried = documents.channels_queried || [];
  if (queried.length > 0) {
    section.append(
      el('p', {
        class: 'muted',
        text: `Canales consultados: ${queried.map(channelLabel).join(', ')}.`,
      }),
    );
  }
  return section;
}

const VISIBLE_PASSAGES = 3;
let morePassagesId = 0;

function buildMorePassages(rest, offset) {
  morePassagesId += 1;
  const listId = `more-passages-${morePassagesId}`;
  const label = (open) =>
    open ? 'Ocultar los pasajes adicionales' : `Ver ${rest.length} pasaje${rest.length === 1 ? '' : 's'} más`;
  const list = el(
    'ol',
    { class: 'source-list', id: listId, start: String(offset + 1), hidden: true },
    rest.map((passage) => el('li', { class: 'source-item' }, buildPassage(passage))),
  );
  const toggle = el('button', {
    class: 'btn btn-secondary',
    type: 'button',
    'aria-expanded': 'false',
    'aria-controls': listId,
    text: label(false),
    onClick: () => {
      const open = list.hidden;
      list.hidden = !open;
      toggle.setAttribute('aria-expanded', String(open));
      toggle.textContent = label(open);
    },
  });
  return el('div', { class: 'stack-sm' }, [toggle, list]);
}

function channelLabel(channel) {
  return CHANNEL_LABEL[channel] || channel;
}

function passageCitation(passage) {
  const parts = [`${passage.document_code} · versión ${passage.version}`];
  if (passage.section) parts.push(`sección ${passage.section}`);
  if (passage.page_start != null) {
    parts.push(
      passage.page_end != null && passage.page_end !== passage.page_start
        ? `págs. ${passage.page_start}–${passage.page_end}`
        : `pág. ${passage.page_start}`,
    );
  }
  return parts.join(' · ');
}

function buildPassage(passage) {
  return [
    el('div', { class: 'passage-head' }, [
      el('span', { class: 'passage-marker mono', text: passage.marker }),
      el('strong', { text: passage.document_title }),
    ]),
    el('p', { class: 'muted passage-cite', text: passageCitation(passage) }),
    el('blockquote', { class: 'passage-excerpt', text: passage.excerpt }),
    (passage.channels || []).length > 0
      ? el(
          'ul',
          { class: 'chip-list', 'aria-label': 'Canales que encontraron este pasaje' },
          passage.channels.map((channel) => el('li', { class: 'chip', text: channelLabel(channel) })),
        )
      : null,
  ];
}

const MATCH_KIND_LABEL = {
  CODE_FIELD: 'campo código',
  OLD_CODE_FIELD: 'código antiguo',
  REFERENCE: 'referencia',
  MEASURE: 'medida',
  DESCRIPTION_APPROX: 'descripción aproximada',
  DESCRIPTION: 'descripción',
  OTHER_MATCH: 'otra coincidencia',
};

/**
 * Candidatos de la búsqueda textual de Materiales (contrato C03, V1).
 *
 * Son SUGERENCIAS, nunca una identificación: no hay botón de elegir ni orden
 * propio (`rank` es el del motor). La confirmación por código exacto la hace
 * el flujo de disponibilidad que ya existe: se indica al usuario cómo pedirla.
 */
function buildMaterialCandidates(block) {
  const section = el('div', { class: 'evidence stack-sm' }, [
    el('h3', { text: 'Posibles materiales · sugerencias por texto' }),
  ]);

  if (block.call_status === 'REJECTED') {
    section.append(notice('error', 'Materiales rechazó la consulta: la sesión no tiene acceso al inventario.'));
    return section;
  }
  if (block.call_status === 'NO_ACTIVE_INVENTORY') {
    section.append(notice('warn', 'Materiales no tiene una versión de inventario utilizable ahora mismo.'));
    return section;
  }
  if (block.call_status !== 'OK') {
    // UNAVAILABLE y NOT_SENT (ELSA no llamó, p. ej. cantidad no separable) traen su mensaje.
    section.append(el('p', { class: 'muted', text: block.message || `Estado de Materiales: ${block.call_status}` }));
    return section;
  }

  const search = block.search || {};
  const candidates = block.candidates || [];
  section.append(
    notice(
      'warn',
      'Son coincidencias por texto, no una identificación. Ninguna está elegida: ' +
        'confirma el material preguntando por su código exacto antes de usarlo.',
      'Sugerencias',
    ),
  );

  if (candidates.length === 0) {
    section.append(
      el('p', { text: search.absence?.basis || 'La búsqueda no devolvió candidatos para este texto.' }),
    );
  } else {
    section.append(
      el('ol', { class: 'candidate-list' }, candidates.map((row) => buildCandidate(row))),
    );
  }

  const meta = [];
  if (block.inventory) meta.push(`inventario versión ${block.inventory.version_number}`);
  if (search.confidence_level != null) {
    meta.push(`nivel de coincidencia ${search.confidence_level} (orientativo, no decide)`);
  }
  if (search.has_more) meta.push('puede haber más coincidencias: afina el texto');
  if (meta.length > 0) section.append(el('p', { class: 'muted', text: `Materiales · ${meta.join(' · ')}.` }));
  return section;
}

function buildCandidate(row) {
  const unit = row.unidad ? ` ${row.unidad}` : '';
  return el('li', { class: 'candidate' }, [
    el('div', { class: 'candidate-head' }, [
      el('span', { class: 'passage-marker mono', text: `#${row.rank}` }),
      el('span', { class: 'mono candidate-code', text: String(row.code) }),
      el('span', { class: 'tag tag-draft', text: MATCH_KIND_LABEL[row.match_kind] || row.match_kind }),
      row.dado_de_baja?.value === true
        ? el('span', { class: 'tag tag-pending', text: 'Posible baja' })
        : null,
    ]),
    el('p', { text: row.descripcion || 'Sin descripción en Materiales' }),
    el('p', { class: 'muted' }, [
      `Disponible ${row.total_disponible?.value ?? '—'}${unit} · `,
      `comprometido ${row.total_comprometido?.value ?? '—'}${unit} · `,
      `${row.location_count} ubicación${row.location_count === 1 ? '' : 'es'}. `,
      'Totales derivados por Materiales; no son stock de un almacén.',
    ]),
    el('p', { class: 'muted', text: `Para confirmarlo, pregunta por el código ${row.code}.` }),
  ]);
}

const AVAILABILITY_NOTICE = {
  matched: null,
  not_returned: 'warn',
  no_active_inventory: 'warn',
  ambiguous_code: 'info',
  unavailable: 'error',
  rejected: 'error',
  contract_error: 'error',
};

/**
 * Disponibilidad consultada en vivo a Materiales para un código exacto.
 *
 * Todo lo que se muestra viene del contrato de Materiales; la interfaz no
 * completa, no deduce y no convierte una ausencia en inexistencia. La
 * procedencia y el límite del alcance van siempre junto al hecho.
 */
function buildAvailability(block) {
  const section = el('div', { class: 'evidence stack-sm' }, [
    el('h3', {
      text: block.requested_code
        ? `Disponibilidad en Materiales · código ${block.requested_code}`
        : 'Disponibilidad en Materiales',
    }),
  ]);

  const level = AVAILABILITY_NOTICE[block.status];
  if (level) section.append(notice(level, block.message));
  else section.append(el('p', { text: block.message }));

  const material = block.material;
  if (material) {
    section.append(
      el('p', {}, [
        el('strong', { text: 'Material: ' }),
        `${material.code}${material.description ? ` · ${material.description}` : ''}`,
      ]),
      el('p', {}, [
        el('strong', { text: 'Disponible: ' }),
        `${material.total_available} ${material.unit || ''}`.trim(),
        ' · ',
        el('strong', { text: 'Comprometido: ' }),
        `${material.total_committed} ${material.unit || ''}`.trim(),
      ]),
      el('p', {
        class: 'muted',
        text: `Los totales los calcula Materiales (regla ${material.totals_rule}); no son un dato crudo de SAP.`,
      }),
    );
    if (material.marked_for_discontinuation) {
      section.append(
        notice(
          'warn',
          'Materiales marca este material como posible baja. Es una señal de riesgo, no un estado de SAP.',
        ),
      );
    }
    if (material.locations.length > 0) section.append(buildLocations(material.locations));
  }

  const provenance = block.provenance;
  if (provenance) {
    section.append(
      el('p', {
        class: 'muted',
        text:
          `Fuente: ${provenance.source}, inventario versión ${provenance.inventory_version} ` +
          `(carga terminada ${provenance.loaded_at}). Consultado ${provenance.read_at}. ` +
          `Coincidencia: ${provenance.match_origin}. Contrato ${provenance.contract_version}.`,
      }),
    );
  }
  if (block.scope_note) {
    section.append(el('p', { class: 'muted', text: block.scope_note }));
  }
  return section;
}

function buildLocations(locations) {
  return el('div', { class: 'table-scroll' }, [
    el('table', {}, [
      el('thead', {}, [
        el('tr', {}, [
          el('th', { text: 'Centro' }),
          el('th', { text: 'Almacén' }),
          el('th', { text: 'Ubicación' }),
          el('th', { text: 'Ámbito' }),
          el('th', { text: 'Disponible' }),
          el('th', { text: 'Comprometido' }),
        ]),
      ]),
      el(
        'tbody',
        {},
        locations.map((row) =>
          el('tr', {}, [
            el('td', { text: row.center }),
            el('td', { text: row.warehouse }),
            el('td', { class: 'mono', text: row.location || 'sin ubicación' }),
            el('td', { text: row.scope }),
            el('td', { text: row.available }),
            el('td', { text: row.committed }),
          ]),
        ),
      ),
    ]),
  ]);
}

function matchLabel(row) {
  if (row.matched_code) return `código ${row.matched_code}`;
  return row.matched_terms.join(', ');
}

function buildComponents(rows) {
  return el('div', { class: 'evidence' }, [
    el('h3', { text: `Componentes del BOM publicado (${rows.length})` }),
    el('div', { class: 'table-scroll' }, [
      el('table', {}, [
        el('thead', {}, [
          el('tr', {}, [
            el('th', { text: 'Componente' }),
            el('th', { text: 'Subsistema' }),
            el('th', { text: 'Código' }),
            el('th', { text: 'Cant.' }),
            el('th', { text: 'Plano' }),
            el('th', { text: 'Coincidió por' }),
          ]),
        ]),
        el(
          'tbody',
          {},
          rows.map((row) =>
            el('tr', {}, [
              el('td', {}, [
                el('strong', { text: row.component || '—' }),
                row.description ? el('div', { class: 'muted', text: row.description }) : null,
              ]),
              el('td', { text: row.subsystem || '—' }),
              el('td', { class: 'mono', text: row.sap_code || '—' }),
              el('td', { text: row.quantity ? `${row.quantity} ${row.unit || ''}`.trim() : '—' }),
              el('td', { class: 'mono', text: row.drawing || '—' }),
              el('td', { class: 'muted', text: matchLabel(row) }),
            ]),
          ),
        ),
      ]),
    ]),
    el('p', {
      class: 'table-hint',
      text: 'La tabla se desplaza a los lados para ver el resto de columnas.',
    }),
  ]);
}

function buildFailureModes(rows) {
  return el('div', { class: 'evidence stack-sm' }, [
    el('h3', { text: `Modos de falla del AMEF publicado (${rows.length})` }),
    ...rows.map((row) =>
      el('div', { class: 'fmea-card' }, [
        el('div', { class: 'fmea-head' }, [
          el('strong', { text: row.failure_mode || '—' }),
          row.rpn !== null && row.rpn !== undefined
            ? el('span', { class: 'tag tag-draft', text: `NPR ${row.rpn}` })
            : null,
        ]),
        el('p', { class: 'muted', text: `${row.component || '—'} · ${row.subsystem || '—'}` }),
        row.effect ? el('p', {}, [el('strong', { text: 'Efecto: ' }), row.effect]) : null,
        row.cause ? el('p', {}, [el('strong', { text: 'Causa: ' }), row.cause]) : null,
        row.action ? el('p', {}, [el('strong', { text: 'Acción: ' }), row.action]) : null,
        el('p', { class: 'muted', text: `Coincidió por: ${matchLabel(row)}` }),
      ]),
    ),
  ]);
}
