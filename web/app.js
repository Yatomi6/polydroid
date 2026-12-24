'use strict';
const $ = (q) => document.querySelector(q),
  main = $('main'),
  dialog = $('dialog');
const esc = (s) =>
  String(s ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
const button = (id, label, ico = '', cls = '', disabled = false) =>
  `<button type="button" class="${cls}" data-do="${esc(id)}" ${disabled ? 'disabled' : ''}>${ico ? icon(ico, 18) : ''}${esc(label)}</button>`;
const round = (id, label, ico) =>
  `<button type="button" class="round" data-do="${esc(id)}" title="${esc(label)}" aria-label="${esc(label)}">${icon(ico, 19)}</button>`;
const field = (key, label, v = '', type = 'text', extra = '') =>
  `<label>${esc(label)}<input id="${key}" type="${type}" value="${esc(v)}" ${extra}></label>`;
const options = (values, current) =>
  Object.entries(values)
    .map(
      ([v, s]) => `<option value="${esc(v)}" ${String(current) === v ? 'selected' : ''}>${esc(s)}</option>`,
    )
    .join('');
const select = (key, label, values, current) =>
  `<label>${esc(label)}<select id="${key}">${options(values, current)}</select></label>`;
const toggle = (key, title, desc, v) =>
  `<label class="toggle"><div><h3>${esc(title)}</h3><p>${esc(desc)}</p></div><input id="${key}" type="checkbox" ${v ? 'checked' : ''}></label>`;
const kv = (title, desc, buttons = '') =>
  `<div class="kv"><div><h3>${esc(title)}</h3>${desc ? `<p>${esc(desc)}</p>` : ''}</div><div class="actions">${buttons}</div></div>`;
const note = (s) => `<div class="note">${esc(s)}</div>`;
const foot = (s) => `<div class="foot">${s}</div>`;
const empty = (ico, title, desc, cta = '') =>
  `<div class="empty">${icon(ico, 42)}<h2>${title}</h2><p>${desc}</p>${cta}</div>`;
const tabs = {
  home: ['Vue d’ensemble', 'grid'],
  device: ['Appareil', 'smartphone'],
  apps: ['Applications', 'package'],
  macros: ['Macros', 'activity'],
  system: ['Système', 'cpu'],
};
const editions = {
  host: 'Système installé',
  VANILLA: 'LineageOS Vanilla',
  GAPPS: 'LineageOS avec Google',
  custom: 'Images locales',
};
const specs = {
  model: 'Modèle',
  manufacturer: 'Fabricant',
  brand: 'Marque',
  device: 'Code appareil',
  product: 'Produit',
};
const profiles = {
  'Pixel 8': ['Pixel 8', 'Google', 'google', 'shiba', 'shiba'],
  'Pixel 7': ['Pixel 7', 'Google', 'google', 'panther', 'panther'],
  'Galaxy S23': ['SM-S911B', 'samsung', 'samsung', 'dm1q', 'dm1qxxx'],
};
const components = {
  'com.android.camera2': 'Caméra AOSP',
  'com.android.email': 'Courriel',
  'com.android.music': 'Musique AOSP',
  'com.android.soundrecorder': 'Enregistreur AOSP',
  'com.android.browser': 'Navigateur AOSP',
  'com.android.chrome': 'Chrome',
  'com.android.vending': 'Google Play Store',
  'com.google.android.gms': 'Services Google Play',
  'com.android.contacts': 'Contacts',
  'com.android.calendar': 'Agenda',
  'com.android.deskclock': 'Horloge',
  'org.lineageos.aperture': 'Appareil photo',
  'org.lineageos.jelly': 'Navigateur Jelly',
  'org.lineageos.eleven': 'Musique',
  'com.android.gallery3d': 'Galerie',
  'org.lineageos.recorder': 'Enregistreur',
  'com.android.calculator2': 'Calculatrice',
};
let overview,
  inst,
  P,
  id = localStorage.sessionId,
  view = location.hash === '#catalogue' ? 'market' : 'home',
  mi = 0,
  dirty = false,
  playing = false,
  serial = 0,
  timer,
  busy = false;
const base = () => '/api/instances/' + id;
async function api(url, body, method = body === undefined ? 'GET' : 'POST') {
  const raw = body instanceof File;
  const res = await fetch(url, {
    method,
    headers: { 'X-PolyDroid': '1', 'Content-Type': raw ? 'application/octet-stream' : 'application/json' },
    body: raw ? body : JSON.stringify(body),
    cache: 'no-store',
  });
  const data = await res.json();
  if (!res.ok) throw Error(data.error?.message || data.message || 'Opération impossible');
  return data;
}
const studio = (op, body = {}) => api(base() + '/studio/' + op, body);
function toast(text, ms = 4500) {
  clearTimeout(timer);
  $('#snack').hidden = false;
  $('#snack').textContent = text;
  timer = setTimeout(() => ($('#snack').hidden = true), ms);
}
function report(err) {
  if (dialog.open) $('#problem').textContent = err.message;
  else toast(err.message, 8500);
}
function modal(title, content, action, label, cls = 'primary') {
  dialog.innerHTML = `<form><h2>${esc(title)}</h2>${content}<p class="error" id="problem"></p>${foot(button('close', 'Annuler') + `<button class="${cls}">${label}</button>`)}</form>`;
  dialog.onclose = () => {
    if (!dialog.open) dialog.replaceChildren();
  };
  dialog.showModal();
  $('dialog form').onsubmit = async (ev) => {
    ev.preventDefault();
    const btn = $('dialog form > .foot button:last-child');
    btn.disabled = true;
    try {
      await action();
      dialog.close();
    } catch (e) {
      report(e);
    } finally {
      btn.disabled = false;
    }
  };
}
const imageName = () => overview.runtime.waydroid.image_label || 'Waydroid';
const edition = () => (P.os && P.os !== 'host' ? editions[P.os] : imageName());
const model = () => P.device?.model || 'Waydroid';
const resolution = () => (P.width && P.height ? P.width + ' × ' + P.height + ' px' : 'Automatique');
function art() {
  return `<div class="art"><svg viewBox="0 0 360 380" aria-hidden="true">
 <defs><clipPath id="wall"><rect x="99" y="34" width="162" height="312" rx="22"/></clipPath></defs>
 <circle cx="181" cy="188" r="152" fill="#d2e3fc"/><circle cx="51" cy="74" r="11" fill="#fbbc04"/>
 <path d="M288 301q0-34 34-34 0 34-34 34" fill="#34a853"/><path d="M302 67v38M283 86h38" stroke="#669df6" stroke-width="8" stroke-linecap="round"/>
 <rect x="98" y="38" width="176" height="326" rx="31" fill="#adc8f4"/><rect x="92" y="27" width="176" height="326" rx="29" fill="#253244"/>
 <g clip-path="url(#wall)"><rect x="99" y="34" width="162" height="312" fill="#8ab4f8"/>
 <circle cx="265" cy="75" r="116" fill="#4285f4"/><circle cx="91" cy="306" r="131" fill="#1967d2"/>
 <circle cx="255" cy="343" r="102" fill="#174ea6"/><path d="M131 202a49 46 0 0 1 98 0Z" fill="#fff"/><path d="m142 147 12 20m64-20-12 20" stroke="#fff" stroke-width="5" stroke-linecap="round"/>
 <g fill="#1967d2"><circle cx="159" cy="184" r="4.3"/><circle cx="201" cy="184" r="4.3"/></g>
 <rect x="151" y="334" width="58" height="4" rx="2" fill="white"/><circle cx="180" cy="45" r="5" fill="#18202c"/></g>
 <path d="m52 242 14 14-14 14-14-14Z" fill="#ea4335"/></svg></div>`;
}
function nav() {
  const term = $('.search input').value.toLowerCase();
  $('nav').innerHTML =
    button('sessions', 'Mes sessions', 'layers', view === 'sessions' ? 'selected' : '') +
    Object.entries(spaces)
      .map(([k, [name, ico]]) => button(k, name, ico, k === view ? 'selected' : ''))
      .join('') +
    button('backups', 'Sauvegardes', 'archive', view === 'backups' ? 'selected' : '') +
    button('history', 'Activité', 'history', view === 'history' ? 'selected' : '') +
    '<hr><small>Mes appareils</small>' +
    (overview.instances
      .filter((x) => x.name.toLowerCase().includes(term))
      .map(
        (x) =>
          `<button data-do="go/${x.id}" class="${x.id === id && tabset(view) ? 'selected' : ''}">${icon('smartphone')}<span>${esc(x.name)}</span>${x.active ? '<i class="led live"></i>' : ''}</button>`,
      )
      .join('') || '<p>Aucune session</p>');
  $('#tools').innerHTML =
    `<small>Waydroid ${esc(overview.runtime.waydroid.version || '')}</small>` +
    round('refresh', 'Actualiser', 'refresh') +
    round('settings', 'Préférences', 'sliders');
}
async function refresh() {
  overview = (await api('/api/overview')).overview;
  await updateCfg();
  inst =
    overview.instances.find((x) => x.id === id) ||
    overview.instances.find((x) => x.active) ||
    overview.instances[0];
  id = inst?.id;
  P = structuredClone(inst?.studio || {});
  dirty = false;
  if (inst) localStorage.sessionId = id;
  else if (tabset(view)) view = 'sessions';
  await render();
}
function home() {
  return `<div class="split"><div>${art()}<div class="spec spread"><h2>${esc(model())}</h2>${button('device', 'Configurer', 'pencil')}</div></div>
 <div><div class="spread"><h2>Informations de la session</h2>${button('clone', 'Dupliquer', 'copy', 'outline', inst.active)}</div><div class="spread">Temps cumulé ${timerHtml(inst)}</div>
 ${kv('Système', edition(), button('system', 'Gérer'))}
 ${kv('Root Android', rootOptions[P.root || 'inherit'], button('access', 'Configurer'))}
 ${kv('Affichage', resolution() + (P.dpi ? ' · ' + P.dpi + ' dpi' : ''), button('device', 'Modifier'))}
 ${kv('Presse-papiers', P.privateMode !== false ? 'Désactivé · confidentialité renforcée' : clipModes[P.clipMode || (P.clipboard ? 'yes' : 'no')], button('windows', 'Modifier'))}
 ${kv('Stockage', inst.size_label + ' utilisés · ' + inst.backups_count + (inst.backups_count > 1 ? ' sauvegardes' : ' sauvegarde'), button('backup', 'Sauvegarder', 'archive', '', !inst.can_backup))}
 <div class="spread" style="margin-top:24px"><h2>Accès rapide</h2></div>
 <div class="row" style="margin-top:14px">${button('apps', 'Ajouter des APK', 'upload', 'outline')}${button('macros', 'Créer une macro', 'activity', 'outline')}${button('files', 'Fichiers', 'folder', 'outline')}${button('access', 'Modules', 'shield', 'outline')}${button('speed', 'Performances', 'cpu', 'outline')}${button('net', 'Réseau', 'wifi', 'outline')}${button('debug', 'Diagnostic', 'terminal', 'outline')}</div></div></div>
 ${inst.last_error ? note(inst.last_error) : ''}${inst.notes ? note(inst.notes) : ''}`;
}
function device() {
  const d = P.device || {};
  return `<div class="split"><div>${art()}<div class="spec"><h2 id="preview">${esc(model())}</h2><p>${esc(resolution())}</p></div>${wallBox()}</div><div><h2>Profil matériel</h2>
 <p>Ces valeurs sont déclarées à Android. Le processeur et le GPU restent ceux du PC.</p>
 <div class="stack">${button('catalog', 'Explorer les modèles', 'search', 'outline')}${select('preset', 'Appareil', { host: 'Waydroid par défaut', ...Object.fromEntries(Object.keys(profiles).map((k) => [k, k])), custom: 'Personnalisé' }, P.device ? 'custom' : 'host')}</div>
 <div class="fields" id="specs" ${P.device ? '' : 'hidden'}>${Object.entries(specs)
   .map(([k, l]) => field(k, l, d[k] || '', 'text', 'maxlength="32"'))
   .join('')}</div>
 <h3>Propriétés matérielles déclarées</h3><p>Choisissez un modèle ou « Personnalisé » pour modifier les cinq champs d’identité. Le fabricant et le produit proposés sont estimés. Laissez les autres champs vides pour conserver les valeurs de la ROM.</p>
 <div class="fields">${Object.entries(hardwareFields)
   .map(([k, l]) => field(k, l, P.hardware?.[k] || '', 'text', 'maxlength="48" placeholder="Selon Android"'))
   .join('')}</div>
 ${button('diagnostic', 'Lire les valeurs réelles via ADB', 'cpu', 'outline', !inst.active)}
 <hr><h2>Affichage</h2><div class="fields">${field('width', 'Largeur (px)', P.width || '', 'number', 'placeholder="Auto"')}${field('height', 'Hauteur (px)', P.height || '', 'number', 'placeholder="Auto"')}${field('dpi', 'Densité (dpi)', P.dpi || '', 'number', 'placeholder="Auto"')}${select('format', 'Format', { '': 'Choisir…', '720x1280': 'Téléphone HD', '1080x2400': 'Téléphone FHD+', '1280x800': 'Tablette', '1920x1080': 'Bureau Full HD', '0x0': 'Automatique' }, '')}</div>
 ${toggle('multi_windows', 'Fenêtres séparées', 'Une fenêtre Hyprland par application.', P.multi_windows)}
 ${toggle('reverse_scrolling', 'Défilement inversé', 'Inverse le sens de la molette.', P.reverse_scrolling)}
 ${note('Un modèle personnalisé demande une autorisation système au démarrage. La résolution et les fenêtres peuvent nécessiter un second démarrage.')}
 ${saveBar()}</div></div>`;
}
const saveBar = () => foot(button('save', 'Enregistrer', 'save', 'primary'));
function system() {
  return `<div class="split"><div><h2>Image Android</h2><div class="stack">${select('os', 'Édition', { ...editions, host: imageName() }, P.os || 'host')}</div><div id="osInfo">${osInfo(P.os)}</div>
 ${inst.last_started_at ? note('Le système est fixé après le premier démarrage. Créez une autre session pour changer d’image.') : ''}
 ${rootPicker(P.os, P.root)} <h2>Intégration</h2>
 ${P.privateMode !== false ? button('windows', 'Confidentialité renforcée · modifier', 'shield') : ''}${select('systemClip', 'Presse-papiers texte', clipModes, P.clipMode || (P.clipboard ? 'yes' : 'no'))}
 ${toggle('suspend', 'Mise en veille', 'Suspendre Android en cas d’inactivité.', P.suspend ?? true)}
 <div class="stack">${field('fake_touch', 'Souris tactile', P.fake_touch, 'text', 'placeholder="com.exemple.*"')}${field('fake_wifi', 'Wi-Fi simulé', P.fake_wifi, 'text', 'placeholder="com.exemple.*"')}</div><p>Paquets séparés par des virgules ou * pour toutes les applications.</p></div>
 <div><h2>Composants système</h2><p>Ces choix s’appliquent aux paquets présents dans l’image via ADB. Désactiver les services Google peut perturber vos applications.</p>
 ${Object.entries(components)
   .map(([pkg, label], n) =>
     kv(
       label,
       pkg,
       select(
         'pkg' + n,
         '',
         { auto: 'Inchangé', on: 'Activé', off: 'Désactivé' },
         P.components?.[pkg] === undefined ? 'auto' : P.components[pkg] ? 'on' : 'off',
       ),
     ),
   )
   .join('')}
 ${saveBar()}</div></div>`;
}
function osInfo(v) {
  return note(
    v?.startsWith('rom-')
      ? 'Images locales enregistrées dans /var/lib/polydroid-images/' + v
      : v === 'custom'
        ? 'Placez system.img et vendor.img compatibles Waydroid dans /var/lib/polydroid-images/custom/ sous propriété root.'
        : v && v !== 'host'
          ? 'Le premier lancement télécharge l’image officielle x86_64 (environ 1 Go). Autorisation système requise à chaque lancement.'
          : 'Utilise system.img et vendor.img de /var/lib/waydroid/images sans téléchargement. Les sessions partagent ces fichiers, mais chacune garde ses applications, comptes et réglages.',
  );
}
function collect() {
  if (view === 'device') {
    P.wallpaper = $('#wallMode').value;
    P.hardware = Object.fromEntries(
      Object.keys(hardwareFields)
        .map((k) => [k, $('#' + k).value.trim()])
        .filter(([, v]) => v),
    );
    P.device =
      $('#preset').value === 'host'
        ? null
        : Object.fromEntries(Object.keys(specs).map((k) => [k, $('#' + k).value.trim()]));
    for (const k of ['width', 'height', 'dpi'])
      if ($('#' + k).value || P[k] !== undefined) P[k] = Number($('#' + k).value);
    if (Boolean(P.width) !== Boolean(P.height)) throw Error('Indiquez les deux dimensions.');
    P.windowMode = flag('multi_windows') ? 'separate' : 'unified';
    for (const k of ['multi_windows', 'reverse_scrolling']) P[k] = $('#' + k).checked;
  }
  if (view === 'system') {
    P.os = $('#os').value;
    P.root = $('#rootMode').value;
    P.clipMode = P.privateMode !== false ? 'no' : val('systemClip');
    P.clipboard = P.clipMode !== 'no';
    if (val('rootMode') !== 'magisk') P.zygisk = 'keep';
    for (const k of ['suspend']) P[k] = $('#' + k).checked;
    for (const k of ['fake_wifi', 'fake_touch']) P[k] = $('#' + k).value.trim();
    P.components = {};
    Object.keys(components).forEach((pkg, n) => {
      let v = $('#pkg' + n).value;
      if (v !== 'auto') P.components[pkg] = v === 'on';
    });
  }
  if (view === 'macros') collectMacro();
}
async function save() {
  collect();
  if (view === 'device') await saveWall();
  await studio('save', P);
  inst.studio = structuredClone(P);
  dirty = false;
}
function drop() {
  return `<div class="drop">${icon('upload', 36)}<h2>Déposez vos APK ici</h2><p>${inst.active ? 'Installation dans la session active' : 'Installation automatique au prochain démarrage'} · 2 Go maximum par fichier</p>${button('pick', 'Choisir des fichiers', 'folder', 'outline')}<input type="file" id="files" hidden multiple accept=".apk"></div>`;
}
async function upload(files) {
  const target = base(),
    active = inst.active;
  for (const f of files) {
    if (!/\.apk$/i.test(f.name)) throw Error('Sélectionnez des fichiers .apk');
    toast('Import de ' + f.name, 300000);
    await api(
      target + (active ? '/apps/install' : '/studio/queue') + '?name=' + encodeURIComponent(f.name),
      f,
    );
  }
  toast(active ? 'Installation envoyée à Android' : 'APK prêts pour le prochain démarrage');
  await render();
}
async function apps(token) {
  const [q, a] = await Promise.all([studio('read'), api(base() + '/apps')]);
  if (token !== serial) return;
  const list = a.running ? a.apps : a.cached;
  $('#applist').innerHTML =
    (q.pending.length
      ? '<h2>En attente</h2>' +
        q.pending.map((name, i) => kv(name, '', round('discard/' + i, 'Retirer', 'x'))).join('') +
        '<hr>'
      : '') +
    `<h2>${a.running ? 'Applications installées' : 'Dernières applications connues'}</h2>` +
    (list
      .map((x) =>
        kv(
          x.name,
          x.package,
          a.running
            ? button('launch/' + x.package, 'Ouvrir', 'play') +
                round('uninstall/' + x.package, 'Désinstaller', 'trash')
            : '',
        ),
      )
      .join('') || '<p>Aucune application répertoriée.</p>');
  inst.pending = q.pending;
}

const kinds = {
  tap: 'Clic',
  hold: 'Appui long',
  swipe: 'Glissement',
  key: 'Touche',
  wait: 'Pause',
  ...extraKinds,
};
const keys = [
  'ENTER',
  'BACK',
  'HOME',
  'SPACE',
  'TAB',
  'DEL',
  'ESCAPE',
  'DPAD_UP',
  'DPAD_DOWN',
  'DPAD_LEFT',
  'DPAD_RIGHT',
  'APP_SWITCH',
  'VOLUME_UP',
  'VOLUME_DOWN',
  ...'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789',
];
const macro = () => P.macros?.[mi];
const makeStep = (type, x = 0, y = 0) => ({
  type,
  x,
  y,
  x2: x,
  y2: y,
  ms: 500,
  key: 'ENTER',
  target: 1,
  otherwise: 0,
  value: '',
});
let capture = '',
  drag,
  recording = false,
  lastEvent = 0;
function addEvent(step) {
  collectMacro();
  const now = performance.now();
  if (recording && lastEvent)
    macro().steps.push({
      ...makeStep('wait'),
      ms: Math.min(600000, Math.max(1, Math.round(now - lastEvent))),
    });
  if (recording) lastEvent = now;
  macro().steps.push(step);
  dirty = true;
  timeline();
}
function record(on) {
  recording = on;
  lastEvent = 0;
  const b = document.querySelector('[data-do="record"]');
  if (!b) return;
  b.textContent = on ? 'Fin de la saisie (Échap)' : 'Enregistrer les gestes et touches';
  b.classList.toggle('danger', on);
  if (on) b.blur();
}
document.addEventListener('keydown', (e) => {
  if (
    !recording ||
    dialog.open ||
    e.target.matches('input,textarea,select') ||
    e.ctrlKey ||
    e.metaKey ||
    e.altKey
  )
    return;
  if (e.key === 'Escape') {
    record(false);
    return;
  }
  const special = {
    ArrowUp: 'DPAD_UP',
    ArrowDown: 'DPAD_DOWN',
    ArrowLeft: 'DPAD_LEFT',
    ArrowRight: 'DPAD_RIGHT',
    Backspace: 'DEL',
    ' ': 'SPACE',
  };
  const k = special[e.key] || e.key.toUpperCase();
  if (keys.includes(k)) {
    e.preventDefault();
    if (!e.repeat) addEvent({ ...makeStep('key'), key: k });
  }
});
window.addEventListener('blur', () => record(false));
function collectMacro() {
  if (!macro() || !$('#macroName')) return;
  macro().name = $('#macroName').value.trim();
  macro().repeat = Number($('#repeat').value);
  macro().relative = flag('relative');
  macro().reference = [+val('refW'), +val('refH')];
  document
    .querySelectorAll('.step')
    .forEach((el, n) =>
      el
        .querySelectorAll('[name]')
        .forEach(
          (x) =>
            (macro().steps[n][x.name] =
              x.type === 'number'
                ? Number(x.value)
                : x.name === 'key'
                  ? x.value.trim().toUpperCase()
                  : x.value),
        ),
    );
}
function macros() {
  P.macros ??= [];
  if (!P.macros.length) P.macros.push({ name: 'Séquence 1', steps: [], repeat: 1 });
  if (!macro()) mi = 0;
  return `<div class="split"><div class="screen">${capture ? `<img src="${capture}" alt="Capture Android" id="shot">` : icon('smartphone', 52)}<p>${inst.active ? 'Cliquez pour ajouter un point ou faites glisser pour tracer un geste.' : 'Démarrez cette session pour capturer son écran et tester les actions.'}</p><small id="coords"></small><small>À la première connexion, ouvrez Android et autorisez le débogage ADB sur ce PC.</small>
 ${button('capture', 'Capturer l’écran', 'monitor', 'outline', !inst.active)}</div>
 <div><div class="spread">${select('macroSelect', 'Mes macros', Object.fromEntries(P.macros.map((m, i) => [i, m.name])), mi)}${button('addMacro', 'Nouvelle macro', 'plus')}${round('deleteMacro', 'Supprimer la macro', 'trash')}</div>
 <div class="fields">${field('macroName', 'Nom', macro().name, 'text', 'maxlength="64"')}${field('repeat', 'Répétitions', macro().repeat, 'number', 'min="1" max="999"')}</div>
 <div class="spread"><h2>Actions</h2>${button('play', 'Exécuter', 'play', 'primary', !inst.active)}${button('cancel', 'Arrêter', 'square', 'outline')}</div>
 <div class="stack">${button('record', 'Enregistrer les gestes et touches', 'activity', 'outline')}</div>
 <p>La saisie enregistre les touches dans cette fenêtre et les gestes sur la capture, avec les pauses entre actions. Échap pour terminer.</p>
 ${editorPanel()}<div id="timeline"></div><datalist id="keys">${keys.map((k) => `<option value="${k}">`).join('')}</datalist>
 <div class="row" style="margin-top:16px">${Object.entries(kinds)
   .map(([k, l]) => button('add/' + k, l, 'plus', 'outline'))
   .join('')}</div>
 <p>Coordonnées en pixels Android, durées en millisecondes. Les pauses s’ajoutent au temps de traitement ADB. L’exécution enregistre la macro.</p>${saveBar()}</div></div>`;
}
function point(e) {
  const img = $('#shot'),
    r = img.getBoundingClientRect();
  return ['x', 'y'].map((k, n) => {
    let size = n ? img.naturalHeight : img.naturalWidth;
    return Math.max(
      0,
      Math.min(
        size - 1,
        Math.floor(size * (n ? (e.clientY - r.top) / r.height : (e.clientX - r.left) / r.width)),
      ),
    );
  });
}
function bindShot() {
  if (!$('#shot')) return;
  $('#shot').ondragstart = (e) => e.preventDefault();
  $('#shot').onpointermove = (e) => ($('#coords').textContent = 'X, Y   ' + point(e).join(', '));
  $('#shot').onpointerdown = (e) => {
    drag = point(e);
    e.target.setPointerCapture(e.pointerId);
  };
  $('#shot').onpointerup = (e) => {
    if (!drag) return;
    collectMacro();
    const [x, y] = drag,
      [x2, y2] = point(e);
    drag = null;
    if (e.shiftKey) return samplePixel(x, y);
    addEvent({ ...makeStep(Math.hypot(x - x2, y - y2) < 4 ? 'tap' : 'swipe', x, y), x2, y2 });
  };
}
function status(x) {
  return `<span class="chip ${x.active ? 'live' : ''}">${x.active ? 'En cours' : 'Arrêtée'}</span>`;
}
function startButton(x) {
  return x.active
    ? button('stop/' + x.id, 'Arrêter', 'square', 'outline', !x.can_stop)
    : button('start/' + x.id, x.switch_needed ? 'Basculer' : 'Démarrer', 'play', 'primary', !x.can_start);
}
let backups = [];
async function render() {
  const token = ++serial;
  nav();
  if (spaces[view]) return workspacePage();
  if (view === 'sessions') {
    main.innerHTML = `<section><div class="spread"><h1>Mes sessions</h1>${button('new', 'Nouvelle session', 'plus', 'primary')}</div><p>Une seule session Android active à la fois.</p>${overview.active?.external ? note('Session Waydroid extérieure en cours') + button('external', 'Arrêter la session extérieure', 'square') : ''}
 ${overview.instances.map((x) => kv(x.name, (x.studio?.device?.model || 'Waydroid') + ' · ' + x.size_label, timerHtml(x) + status(x) + button('go/' + x.id, 'Configurer', 'pencil') + startButton(x))).join('') || empty('smartphone', 'Créer votre premier appareil', 'Choisissez son système, ses applications et ses commandes.', button('new', 'Créer une session', 'plus', 'primary'))}</section>`;
    return;
  }
  if (view === 'history') {
    main.innerHTML =
      '<section><h1>Activité</h1>' +
      overview.activity.map((x) => kv(x.message, new Date(x.ts).toLocaleString('fr-FR'))).join('') +
      '</section>';
    return;
  }
  if (view === 'backups') {
    const result = await api('/api/backups');
    if (token !== serial) return;
    backups = result.backups;
    main.innerHTML =
      '<section><h1>Sauvegardes</h1>' +
      (backups
        .map((x, n) =>
          kv(
            x.instance_name,
            new Date(x.created_at).toLocaleString('fr-FR') + ' · ' + x.size_label,
            `<a href="/api/backups/${encodeURIComponent(x.filename)}/download">Télécharger</a>` +
              button('restore/' + n, 'Restaurer', 'undo') +
              round('erase/' + n, 'Supprimer', 'trash'),
          ),
        )
        .join('') ||
        empty(
          'archive',
          'Aucune sauvegarde',
          'Arrêtez une session puis sélectionnez Sauvegarder dans sa vue d’ensemble.',
        )) +
      '</section>';
    return;
  }
  main.innerHTML = `<section><div class="spread"><div class="inline"><h1>${esc(inst.name)}</h1>${status(inst)}${round('edit', 'Modifier la session', 'pencil')}</div>
 <div class="actions">${['device', 'system'].includes(view) ? button('save', 'Enregistrer', 'save', 'outline') : ''}${inst.active ? button('open', 'Ouvrir Android', 'monitor', 'primary') : ''}${startButton(inst)}${round('more', 'Options de session', 'more')}</div></div>
 ${overview.active?.external ? note('Une session extérieure est en cours. Ouvrez Mes sessions pour la gérer.') : ''}
 <div class="tabs">${Object.entries(tabs)
   .map(([k, [label, ico]]) => button(k, label, ico, k === view ? 'selected' : ''))
   .join(
     '',
   )}<select id="toolsMenu" aria-label="Outils de la session">${options({ '': 'Outils de la session', ...Object.fromEntries(Object.entries(areas).map(([k, [l]]) => [k, l])) }, view)}</select></div>
 <div id="strip">${appTabs()}</div><div id="content">${view === 'apps' ? drop() + '<div id="sources"></div><div id="applist">Lecture des applications…</div>' : areas[view] ? toolPage() : { home, device, system, macros }[view]()}</div></section>`;
  if (view === 'apps') await Promise.all([apps(token), libraryView()]);
  if (view === 'device') {
    pendingWall = null;
    await wallDetails();
  }
  if (view === 'files') {
    await links();
    if (inst.active) await browse(folder);
  }
  if (view === 'system' || view === 'access') rootInfo();
  if (view === 'macros') {
    timeline();
    bindShot();
  }
  if (view === 'windows' && flag('privateMode')) {
    $('#clipMode').disabled = true;
    $('#clipMode').value = 'no';
  }
  if (view === 'system') {
    $('#os').disabled = !!inst.os_locked;
    if (P.privateMode !== false) {
      $('#systemClip').disabled = true;
      $('#systemClip').value = 'no';
    }
  }
}
async function create(initial = {}) {
  const d = prefs.defaults;
  const os = initial.os || 'host';
  const [lib, common] = await Promise.all([libraryApi('list'), api('/api/wallpaper/read', {})]);
  modal(
    'Nouvelle session',
    field(
      'name',
      'Nom de la session',
      '',
      'text',
      'autofocus required maxlength="40" placeholder="Travail, jeux, tests…"',
    ) +
      `<div class="stack">${select('edition', 'Système Android', { ...editions, host: imageName() }, os)}<div id="osInfo">${osInfo(os)}</div>
 ${num('count', 'Nombre de sessions', 1, 1, 16)}${rootPicker(os, initial.root || prefs.newRoot || 'inherit')}${select('newZ', 'Zygisk avec Magisk', { keep: 'Conserver', on: 'Activer', off: 'Désactiver' }, initial.zygisk || 'keep')}
 ${common.image ? toggle('newWall', 'Utiliser le fond commun', '', d.wallpaper === 'default') : ''}
 ${libraryChoices(lib)}
 ${privacyToggle('newPrivate', true)}${select('newClip', 'Partage du texte', clipModes, 'no')}${select('newWin', 'Fenêtres', windowModes, initial.windowMode || d.windowMode || 'unified')}${field('newAccounts', 'Comptes à connecter dans Android', '')}
 ${field('firstFiles', 'APK à installer au premier démarrage', '', 'file', 'accept=".apk" multiple')}</div>`,
    async () => {
      const files = [...$('#firstFiles').files];
      const chosen = [...dialog.querySelectorAll('[name=libItem]:checked')].map((x) => x.value);
      const root = dialog.querySelector('#rootMode').value;
      const result = await hub('batch', {
        name: val('name'),
        count: +val('count'),
        packages: chosen,
        profile: {
          ...initial,
          os: val('edition'),
          root,
          zygisk: root === 'magisk' ? val('newZ') : 'keep',
          wallpaper: flag('newWall') ? 'default' : 'android',
          privateMode: flag('newPrivate'),
          clipMode: flag('newPrivate') ? 'no' : val('newClip'),
          clipboard: !flag('newPrivate') && val('newClip') !== 'no',
          windowMode: val('newWin'),
          multi_windows: val('newWin') === 'separate',
          accounts: flag('newPrivate')
            ? []
            : val('newAccounts')
                .split(',')
                .map((s) => s.trim())
                .filter(Boolean),
        },
      });
      dialog.close();
      id = result.ids[0];
      mi = 0;
      capture = '';
      folder = '/sdcard';
      view = result.ids.length > 1 ? 'sessions' : files.length || chosen.length ? 'apps' : 'device';
      busy = true;
      try {
        for (const iid of result.ids)
          for (const f of files)
            try {
              await api('/api/instances/' + iid + '/studio/queue?name=' + encodeURIComponent(f.name), f);
            } catch (e) {
              result.errors.push(e.message);
            }
        await refresh();
        toast(result.errors.join(' · ') || result.ids.length + ' session(s) créée(s)');
      } finally {
        busy = false;
      }
    },
    'Créer',
  );
  $('#newClip').disabled = $('#newAccounts').disabled = true;
  for (const el of dialog.querySelectorAll('[name=libItem]'))
    el.checked = prefs.preinstall.includes(el.value);
  rootInfo();
}
function edit() {
  modal(
    'Modifier la session',
    field('name', 'Nom', inst.name, 'text', 'required maxlength="40"') +
      field('notes', 'Notes', inst.notes) +
      toggle('openUi', 'Ouvrir Android au démarrage', '', inst.settings.auto_open_ui) +
      toggle(
        'rotate',
        'Rotation automatique',
        'Renouveler les identifiants au démarrage.',
        inst.settings.auto_rotate,
      ),
    async () => {
      await api(
        base(),
        {
          name: $('#name').value,
          notes: $('#notes').value,
          settings: { auto_open_ui: $('#openUi').checked, auto_rotate: $('#rotate').checked },
        },
        'PATCH',
      );
      await refresh();
    },
    'Enregistrer',
  );
}
async function run(action) {
  const [op, n] = action.split('/'),
    index = Number(n);
  if (op === 'cancel') {
    await studio('cancel');
    toast('Arrêt demandé');
    return;
  }
  if (op === 'close') {
    dialog.close();
    return;
  }
  if (busy || playing) {
    toast('Une opération est déjà en cours.');
    return;
  }
  if (Object.hasOwn(workspaceActions, op)) {
    busy = true;
    try {
      return await workspaceActions[op](n);
    } finally {
      busy = false;
    }
  }
  if (op === 'catalog') return catalog();
  if (op === 'pageNext' || op === 'pagePrev') {
    catalogOffset += op === 'pageNext' ? 30 : -30;
    return showDevices($('#deviceQuery').value);
  }
  if (op === 'useDevice') return chooseDevice(index);
  if (op === 'diagnostic') return inspectDevice();
  if (op === 'wallPick') return $('#wallFile').click();
  if (op === 'addFolder') return libraryView('choose');
  if (op === 'forget') return libraryView('forget', n);
  if (op === 'scan') return libraryView();
  if (op === 'apkUse') return useApk(n);
  if (op === 'record') {
    record(!recording);
    return;
  }
  if (recording) record(false);
  if (
    [
      'sessions',
      'backups',
      'history',
      'go',
      'new',
      'refresh',
      'edit',
      'settings',
      'start',
      'stop',
      'more',
      ...Object.keys(tabs),
      ...Object.keys(areas),
      ...Object.keys(spaces),
    ].includes(op)
  ) {
    if (dirty && !confirm('Quitter sans enregistrer vos modifications ?')) return;
    dirty = false;
    P = structuredClone(inst?.studio || {});
  }
  if (tabset(op) || spaces[op] || ['sessions', 'backups', 'history', 'go'].includes(op)) {
    if (op === 'go') {
      folder = '/sdcard';
      linked = '';
      id = n;
      capture = '';
      mi = 0;
    }
    const same = op !== 'go';
    view = op === 'go' ? 'home' : op;
    main.scrollTop = 0;
    return same ? render() : refresh();
  }
  if (op === 'new') return create();
  if (op === 'refresh') return refresh();
  if (op === 'edit') return edit();
  if (op === 'lockAdmin') {
    await hub('lock-admin');
    dialog.close();
    toast('Autorisation administrateur fermée.');
    return;
  }
  if (op === 'settings') {
    await updateCfg();
    return modal(
      'Préférences',
      toggle(
        'dnd',
        'Ne pas déranger',
        'Suspendre les notifications Omarchy pendant la session.',
        overview.settings.dnd_on_start,
      ) +
        section(
          'Autorisation Linux',
          'Le profil de démarrage, les performances et le réseau partagent une autorisation pendant 30 minutes sans action privilégiée. Aucun mot de passe enregistré.',
        ) +
        (cfg.adminActive
          ? button('lockAdmin', 'Verrouiller maintenant', 'shield', 'outline')
          : note('Verrouillée. La prochaine action privilégiée demandera une autorisation.')),
      async () => {
        await api('/api/settings', { dnd_on_start: $('#dnd').checked });
        await refresh();
      },
      'Enregistrer',
    );
  }
  if (op === 'more')
    return modal(
      'Options de session',
      `<div class="stack">${button('log', 'Journal de démarrage', 'fileText')}${button('rotate', 'Renouveler les identifiants', 'rotate', '', !inst.can_rotate)}${button('delete', 'Supprimer la session', 'trash', 'danger', !inst.can_delete)}</div>`,
      async () => {},
      'Fermer',
    );
  if (op === 'log') {
    const data = await api(base() + '/log', {});
    dialog.close();
    return modal('Journal', `<pre>${esc(data.text)}</pre>`, async () => {}, 'Fermer');
  }
  if (op === 'pick') return $('#files').click();
  if (op === 'save') {
    await save();
    if (
      inst.active &&
      view !== 'macros' &&
      confirm(
        'Appliquer les réglages disponibles maintenant ? Le modèle, le root, le fond et le presse-papiers nécessitent un redémarrage.',
      )
    ) {
      toast('Application des réglages…', 90000);
      const r = await studio('apply');
      toast(r.errors.join(' · ') || 'Réglages appliqués');
    } else toast(view === 'macros' ? 'Macros enregistrées' : 'Profil enregistré pour le prochain démarrage');
    return refresh();
  }
  if (['up', 'copy', 'cut', 'add', 'addMacro', 'deleteMacro', 'capture', 'play', 'single'].includes(op)) {
    record(false);
    collectMacro();
    let steps = macro().steps;
    if (op === 'capture') {
      toast('Capture en cours…');
      capture = 'data:image/png;base64,' + (await studio('capture')).png;
      if (!macro().steps.length) {
        const img = new Image();
        img.src = capture;
        await img.decode();
        macro().reference = [img.naturalWidth, img.naturalHeight];
      }
      toast('Capture prête');
      return render();
    }
    if (op === 'play' || op === 'single') return runMacro(op === 'single');
    dirty = true;
    if (op === 'addMacro') {
      mi = P.macros.length;
      P.macros.push({ name: 'Séquence ' + (mi + 1), steps: [], repeat: 1 });
      return render();
    }
    if (op === 'deleteMacro') {
      if (confirm('Supprimer cette macro ?')) {
        P.macros.splice(mi, 1);
        mi = 0;
        await studio('save', P);
        return refresh();
      }
      return;
    }
    if (op === 'add') steps.push(makeStep(n));
    if (op === 'copy') steps.splice(index, 0, structuredClone(steps[index]));
    if (op === 'up') steps.splice(index - 1, 0, ...steps.splice(index, 1));
    if (op === 'cut') steps.splice(index, 1);
    timeline();
    return;
  }
  busy = true;
  try {
    let result;
    if (dialog.open) dialog.close();
    if (op === 'start') {
      const x = overview.instances.find((x) => x.id === n);
      if (x.switch_needed && !confirm('Arrêter la session active et démarrer ' + x.name + ' ?')) return;
      toast('Démarrage… Une première image peut prendre plusieurs minutes.', 3600000);
      result = await api('/api/instances/' + n + '/start', { switch: x.switch_needed });
      id = n;
      capture = '';
      if (!tabset(view)) view = 'home';
    } else if (op === 'stop') {
      toast('Arrêt…', 60000);
      await api('/api/instances/' + n + '/stop', {});
      capture = '';
    } else if (op === 'external') {
      if (!confirm('Arrêter la session extérieure ?')) return;
      await api('/api/external/stop', {});
    } else if (op === 'open') await api(base() + '/open', {});
    else if (op === 'discard') await studio('discard', { name: inst.pending[index] });
    else if (op === 'backup') {
      toast('Sauvegarde en cours…', 3600000);
      await api(base() + '/backups', {});
    } else if (op === 'delete') {
      if (!confirm('Sauvegarder puis supprimer ' + inst.name + ' et sa file d’APK ?')) return;
      try {
        await api(base() + '?backup=true', {}, 'DELETE');
      } catch (error) {
        if (!confirm('La sauvegarde a échoué. Supprimer définitivement cette session sans sauvegarde ?'))
          throw error;
        await api(base() + '?backup=false', {}, 'DELETE');
      }
      view = 'sessions';
      capture = '';
    } else if (op === 'rotate') {
      if (!confirm('Renouveler les identifiants Android ?')) return;
      await api(base() + '/rotate-identity', {});
    } else if (op === 'uninstall') {
      if (!confirm('Désinstaller ' + n + ' et supprimer ses données ?')) return;
      await api(base() + '/apps/' + encodeURIComponent(n), {}, 'DELETE');
    } else if (op === 'launch') {
      await api(base() + '/apps/' + encodeURIComponent(n) + '/launch', {});
      rememberApp(n);
      $('#strip').innerHTML = appTabs();
      toast('Application ouverte');
      return;
    } else if (op === 'restore' || op === 'erase') {
      if (
        !confirm(
          (op === 'erase' ? 'Supprimer la sauvegarde de ' : 'Restaurer la sauvegarde de ') +
            backups[index].instance_name +
            ' ?',
        )
      )
        return;
      const path = '/api/backups/' + encodeURIComponent(backups[index].filename);
      if (op === 'erase') await api(path, {}, 'DELETE');
      else await api(path + '/restore', { safety_backup: true });
    }
    toast(
      result?.result?.errors?.join(' · ') ||
        { start: 'Session démarrée', stop: 'Session arrêtée', backup: 'Sauvegarde créée' }[op] ||
        'Opération terminée',
    );
    await refresh();
  } catch (err) {
    await refresh();
    throw err;
  } finally {
    busy = false;
  }
}
function task(p) {
  p.catch(report);
}
document.onclick = (e) => {
  const b = e.target.closest('[data-do]');
  if (b) task(run(b.dataset.do));
};
document.oninput = (e) => {
  if (e.target.matches('.search input')) {
    nav();
    return;
  }
  if (e.target.closest('#content') && ['device', 'macros', 'system'].includes(view)) dirty = true;
  if (e.target.id === 'model') $('#preview').textContent = e.target.value;
};
document.onchange = (e) => {
  const t = e.target,
    v = t.value;
  if (t.id === 'toolsMenu' && v) {
    t.value = areas[view] ? view : '';
    task(run(v));
  }
  if (t.id === 'edition' || t.id === 'os')
    t.closest('form,main').querySelector('#osInfo').innerHTML = osInfo(v);
  if (['edition', 'os', 'rootMode'].includes(t.id)) rootInfo();
  if (t.id === 'wallMode') {
    pendingWall = null;
    task(wallDetails());
  }
  if (t.id === 'wallFile') {
    task(prepareWall(t.files[0]));
    t.value = '';
  }
  if (t.id === 'preset') {
    $('#specs').hidden = v === 'host';
    Object.keys(specs).forEach((k, i) => ($('#' + k).value = profiles[v]?.[i] || P.device?.[k] || ''));
    $('#preview').textContent = $('#model').value || 'Waydroid';
    if (v === 'host') for (const k of Object.keys(hardwareFields)) $('#' + k).value = '';
  }
  if (t.id === 'format' && v) {
    const [w, h] = v.split('x');
    $('#width').value = +w || '';
    $('#height').value = +h || '';
  }
  if (t.id === 'files' && t.files.length) {
    task(upload([...t.files]));
    t.value = '';
  }
  if (t.id === 'macroSelect') {
    record(false);
    collectMacro();
    mi = Number(v);
    task(render());
  }
  if (t.dataset.kind !== undefined) {
    collectMacro();
    const s = macro().steps[Number(t.dataset.kind)];
    s.type = v;
    timeline();
  }
};
document.ondragover = (e) => {
  e.preventDefault();
  $('.drop')?.classList.add('over');
};
document.ondragleave = () => $('.drop')?.classList.remove('over');
document.ondrop = (e) => {
  e.preventDefault();
  $('.drop')?.classList.remove('over');
  if ($('.drop') && !dialog.open) task(upload([...e.dataTransfer.files]));
};
window.addEventListener('pagehide', () => {
  if (playing)
    fetch(base() + '/studio/cancel', {
      method: 'POST',
      headers: { 'X-PolyDroid': '1' },
      keepalive: true,
    }).catch(() => {});
});
window.onbeforeunload = (e) => {
  if (dirty || playing) {
    e.preventDefault();
    e.returnValue = true;
  }
};
$('.search').innerHTML =
  icon('search', 21) +
  '<input type="search" aria-label="Rechercher une session" placeholder="Rechercher une session">';
$('#new').dataset.do = 'new';
$('#new').prepend(...new DOMParser().parseFromString(icon('plus', 22), 'text/html').body.children);
task(refresh());
setInterval(async () => {
  if (busy || playing || dirty || dialog.open || document.hidden || !overview) return;
  try {
    const next = (await api('/api/overview')).overview;
    if (
      !busy &&
      !dirty &&
      !playing &&
      !recording &&
      !dialog.open &&
      JSON.stringify(next.active) !== JSON.stringify(overview.active)
    ) {
      capture = '';
      await refresh();
    }
  } catch {}
}, 6000);
