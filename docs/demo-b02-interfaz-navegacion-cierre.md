# B02 · Interfaz y navegación — cierre técnico provisional

> **Provisional.** El trabajo tiene un commit local autorizado por el operador,
> pero no se ha empujado, y la aplicación real con backend no se probó. Este
> documento no es un cierre formal según `docs/project/BLOCK_CLOSURE_STANDARD.md`:
> el cierre formal queda sujeto a revisión, push autorizado y pruebas con backend.

Frente B | ELSA WEB · bloque B02 · sesión B-S02 · 28/11/2026.

## 1. Objetivo

Consolidar la identidad visual de B01, ordenar la navegación en tres
herramientas (ELSA, Materiales y Parada Anual) y mejorar la presentación del chat
existente sin cambiar motores, contratos, permisos ni autenticación.

## 2. Alcance

- **Dentro:** `docs/brand/DESIGN_TOKENS.md`, `web/styles/{tokens,base,app}.css`,
  `web/index.html`, `web/js/main.js`, `web/js/screens/login.js`,
  `web/js/screens/chat.js` y este documento.
- **Fuera:** `api.js`, `state.js`, `ui.js`, el resto del JS, `src/`, pruebas,
  datos, infraestructura, el contrato RAG o de Materiales y el repositorio de D.

## 3. Estado inicial

- **HECHO DEL REPOSITORIO:** worktree `%USERPROFILE%\elsa-b\worktrees\b01`, rama
  `claude/demo-b01-identidad-visual`, base y HEAD
  `262ca5482e50bbd3919acc60a5793b917fc4f562`.
- **HECHO MEDIDO:** diff B01 presente: 2 archivos, +157/−50. Huellas `tokens.css`
  `d5d4769…` y `app.css` `439ead2…`.

## 4. Trabajo realizado

1. Respaldo de B01 fuera del repositorio (`%USERPROFILE%\elsa-b\backups\b02-pre`):
   - `b01.patch`, copia de los 8 archivos y `hashes.txt`.
   - Restauración verificada en una copia temporal.
2. `DESIGN_TOKENS.md`:
   - §3 recoge los estados semánticos oscuros.
   - §4 recoge el lienzo oscuro como decisión de producto, con su tabla de contrastes.
   - §9 dice que la interfaz no usa sombras de elevación.
   - Se conservan los valores claros retirados como referencia.
3. Las primitivas que B01 sobrescribía desde `app.css` se integran en sus reglas
   de `base.css`; el bloque temporal se borra de `app.css`. Se retira
   `.btn-accent`, que no tenía usos en `web/`.
4. Cambios de marca y acceso:
   - La meta `color-scheme` pasa a `dark`.
   - El login usa `brandLogo({ width: 132, dark: true })`, que es el SVG negativo
     oficial, sin recolorear.
   - La cabecera del login pasa a la capa hundida.
5. `main.js`: la barra lateral tiene dos grupos.
   - **Asistente ELSA:** las rutas de siempre, con la misma visibilidad según capacidades.
   - **Herramientas independientes:** dos enlaces estáticos, sin token ni parámetros,
     `target="_blank"` y `rel="noopener noreferrer"`.
   - Una nota aclara que cada aplicación pide su propio acceso y que consultar
     Materiales desde el chat aún no está disponible.
6. `chat.js` solo cambia la presentación: el estado vacío pasa a llevar un título.
   El CSS centra la columna de conversación (60 rem) y prepara clases sin uso
   (`.msg-abstention`, `.source-*`, `.candidate*`) para B03.

## 5. Decisiones

- **DECISIÓN TOMADA (operador, al autorizar B02):** la paleta oscura es la
  propuesta de B01:
  - Superficies: `#011D1C` hundida, `#012624` lienzo, `#003734` tarjeta.
  - Acento `#A9C23F` y petróleo `#006975`.
  - Texto `#EDFFFE` / `#BBC7C6`.
  - Es decisión de producto, no norma de marca: el manual no define modo oscuro.
- **DECISIÓN TOMADA (operador):** ejecutar B02 en la misma sesión que B01, con el
  modelo Opus, aunque el documento B02 pedía una sesión nueva con Sonnet.
- **DECISIÓN TOMADA (Claude Code):** retirar `.btn-accent` en vez de
  diferenciarlo, porque no tenía usos (`git grep` sobre `web/`).
- **DECISIÓN TOMADA (Claude Code):** las clases para B03 son solo CSS. No se añade
  ningún renderizador que suponga campos aún no aprobados.

## 6. Pruebas

Las pruebas se hicieron con un arnés temporal fuera del repositorio:
- Una copia de `web/` sin cambios, servida en `127.0.0.1:8766`.
- Un `fetch` sustituido dentro de la página por respuestas sintéticas rotuladas
  «FIXTURE». Sin red, sin backend y sin datos reales.
- Tres identidades sintéticas: consulta, aporte y revisor.
- El servidor se detuvo al terminar.

## 7. Comandos relevantes

```text
git diff --check ; git status --short ; git diff --stat
node --check web/js/main.js web/js/screens/login.js web/js/screens/chat.js
python -I -m http.server 8766 --bind 127.0.0.1 --directory <scratchpad>/harness
```

## 8. Resultados

| Comprobación | Resultado | Marca |
|---|---|---|
| `git diff --check` | PASS | HECHO MEDIDO |
| Lista de archivos: 8 modificados, todos autorizados, más este documento | PASS | HECHO MEDIDO |
| `src`, `tests`, `supabase`, `api.js`, `state.js`, `ui.js` y el resto del JS sin cambios | PASS | HECHO MEDIDO |
| `node --check` de los 3 JS editados | PASS | HECHO MEDIDO |
| Definiciones `--papelsa-*` idénticas a la base | PASS | HECHO MEDIDO |
| Tokens `--elsa-*` en CSS y documento: 38 comparados, una sola diferencia | PASS | HECHO MEDIDO |
| Selectores duplicados introducidos (`base`/`app`, y entre ambos) | ninguno | HECHO MEDIDO |
| Desbordamiento horizontal a 320/375/768/1024/1366/1920 | 0 en todos | HECHO MEDIDO |
| Objetivos táctiles < 44 px a 320 y 375 (cajón abierto incluido) | ninguno | HECHO MEDIDO |
| Permisos: «solo consulta» ve solo Consultar; el revisor ve las 4 rutas y la insignia 3 | PASS | HECHO MEDIDO |
| Enlaces externos: `href` estático, `_blank`, `noopener noreferrer` | PASS | HECHO MEDIDO |
| Cajón móvil: el foco entra en el primer enlace y Tab llega a Materiales con anillo blanco de 3 px | PASS | HECHO MEDIDO |
| Chat: pregunta, respuesta con tabla y AMEF, y estado de error, con el JS real | PASS | HECHO MEDIDO |
| Flujos aportar, mis aportes y revisar | NO EJECUTADA | sus rutas no se simularon |
| Aplicación real con backend o autenticación | NO EJECUTADA | prohibido en B02 |
| Disponibilidad de Materiales y Parada | NO EJECUTADA | solo se verificó la dirección |
| Ctrl+Z de B02 a B01 (copia temporal: 8 huellas idénticas) | PASS | HECHO MEDIDO |

La única diferencia entre tokens y documento es `--elsa-fuente-dato`: el CSS
incluye «Liberation Mono» y el documento no. Ya existía antes de B02.

## 9. Métricas

- Diff respecto de la base: 8 archivos, +349/−111, más este documento.
- Contrastes medidos con la fórmula WCAG 2.1 (`DESIGN_TOKENS.md` §3 y §4): texto
  ≥ 6,56; bordes de control ≥ 3,19.

## 10. Aportes de Claude Code

B01 (B-S01) y B02 (B-S02) se ejecutaron en **una sola sesión de Claude Code**, en
la aplicación de escritorio:

- **Identificador:** `2a75dbab-855a-40b3-8dea-27371e8f7ee0`. Es verificable en el
  equipo del operador: es el nombre del transcript local de la sesión en el
  directorio de proyectos de Claude Code.
- **Modelo:** Claude Opus 5.5. El documento B02 pedía una sesión nueva con
  Sonnet; el operador aprobó continuar aquí.
- **Etiquetas:** «B-S01» y «B-S02» son etiquetas de bloque, no identificadores de
  sesión.

Claude Code produjo todo el diff, el arnés y las pruebas; no lo revisó nadie más.

## 11. Aportes de Codex

Ninguno.

## 12. Operaciones manuales y de PowerShell

Ninguna. El operador solo confirmó la ejecución de B02.

## 13. Incidentes

- `sed -i` (Git Bash) convirtió `app.css` a LF; se normalizó de nuevo a CRLF y el
  diff no cambió.
- Claude in Chrome no estaba conectado; se usó el navegador integrado.

## 14–17. Git, ramas, commits y PR

- **Rama:** `claude/demo-b01-identidad-visual`, creada en B01 desde `262ca54`.
- **Commit:** un commit local con los nueve archivos de B01/B02, autorizado
  expresamente por el operador después de B02. Lleva este documento dentro, así
  que su SHA no puede figurar aquí; se registra en el informe B02 al operador.
- **Push, merge, PR y despliegue:** no hubo ninguno. **PENDIENTE:** el push
  requiere autorización expresa (CLAUDE.md §17–18).

## 18. Migraciones

No aplica.

## 19. Estado operacional final

**INFERENCIA:** la interfaz funciona con el contrato actual; solo se probó con el
arnés. No se mostró ningún estado de RAG, LLM o Materiales que no venga del
backend.

## 20. Pendientes

1. Revisión y autorización de commit (operador).
2. Prueba con backend DEV y los flujos aportar, mis aportes y revisar (B03).
3. Visto bueno de PAPELSA a la paleta oscura.
4. Decidir si la paleta merece un ADR (CLAUDE.md §25).
5. URL definitiva de retorno a ELSA: pendiente de la integración final (decisión
   del operador).
6. Contrato de respuesta de A (RAG) y C (búsqueda textual) para usar las clases de B03.

### HANDOFF B→D (identidad visual; lo traslada el operador)

1. Lienzo `#012624`; capa hundida `#011D1C`; tarjeta `#003734`; realce `#0A4A46`.
2. Texto `#EDFFFE`; texto secundario `#BBC7C6`; títulos `#FFFFFF`.
3. Primario: fondo `#A9C23F` con texto `#012624` (8,03).
4. Acento, enlaces y foco: `#A9C23F`; en fondos `.on-dark`, foco blanco.
5. Énfasis de marca o burbuja: petróleo `#006975` con texto blanco (6,41).
6. Bordes: control `#5F8480` (≥ 3:1); separador `#14514C`.
7. Estados (texto / superficie): error `#FFB4AB`/`#3D1714`, advertencia
   `#F2C46D`/`#33290A`, éxito `#8FD6A6`/`#0B3A24`, información `#8FD3DB`/`#00434A`.
8. Radios: 4 / 8 / 16 px; sin sombras de elevación.
9. Tipografía: Comfortaa en títulos; el cuerpo usa la pila del sistema (Futura
   no tiene licencia web).
10. Logo sobre oscuro: `papelsa-logotipo-blanco.svg`, sin recolorear, ancho
    ≥ 80 px, área de seguridad 2X.
11. Fuente de verdad: `docs/brand/DESIGN_TOKENS.md` §3–4. Paleta pendiente de
    visto bueno de PAPELSA.
12. URL de retorno a ELSA: PENDIENTE (integración final).

### HANDOFF B→A/C (contratos para B03; lo traslada el operador)

1. B03 necesita el esquema aprobado de la respuesta del chat. Hoy existen
   `engine_label`, `message`, `source`, `components`, `failure_modes`,
   `availability` y `attachment_note`.
2. A: debe indicar el motor real y la procedencia de cada fuente (documento y
   sección) por elemento.
3. A: necesita un estado explícito de abstención o sin evidencia, distinto de un error.
4. A: el estado del LLM o RAG debe venir del backend; B no mostrará luz verde fija.
5. C: candidatos de búsqueda textual con código, descripción, ubicación y
   disponibilidad, marcados como sugerencia.
6. C: la confirmación por código exacto y ubicación antes de la salida SAP de 8
   columnas la define el contrato.
7. Rutas de presentación: `chat.js` → `buildAnswer`, y las clases `.source-*`,
   `.candidate*` y `.msg-abstention`.
8. A y C no tocan archivos de B; B adapta la presentación al contrato aprobado.

## 21. Siguiente bloque

B03: integración visual de las respuestas reales de A y C cuando sus contratos
estén aprobados. Necesita la autorización del operador.
