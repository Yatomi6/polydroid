'use strict';
let cfg,
  prefs,
  listing,
  cart = new Set(),
  market,
  page = 0,
  deviceInfo,
  folder = '/sdcard',
  linked = '',
  localFiles = [],
  remoteFiles = [],
  modulesList = [],
  runPos = 0;
const hub = (name, body = {}) => api('/api/hub/' + name, { id, ...body });
const spaces = {
  market: ['Catalogue APK', 'download'],
  vault: ['Bibliothèque', 'folder'],
  roms: ['Images Android', 'layers'],
  defaults: ['Réglages communs', 'sliders'],
};
const areas = {
  files: ['Fichiers', 'folder'],
  access: ['Root et modules', 'shield'],
  speed: ['Performances', 'cpu'],
  net: ['Réseau', 'wifi'],
  windows: ['Fenêtres et partage', 'monitor'],
  debug: ['Diagnostic', 'terminal'],
};
const tabset = (k) => tabs[k] || areas[k];
const val = (k) => $('#' + k)?.value || '';
const flag = (k) => !!$('#' + k)?.checked;
const values = (a) => Object.fromEntries(a.map((x) => [x, x]));
const num = (k, t, v, lo = 0, hi = 10000) => field(k, t, v, 'number', `min="${lo}" max="${hi}"`);
const columns = (a, b) => `<div class="columns"><div>${a}</div><div>${b}</div></div>`;
const header = (name, summary, tools = '') =>
  `<div class="spread"><h1>${name}</h1><div class="actions">${tools}</div></div><p>${summary}</p>`;
const section = (name, desc = '') => `<h2>${esc(name)}</h2><p>${esc(desc)}</p>`;
const stack = (s) => `<div class="stack">${s}</div>`;
const chips = (items) =>
  `<div class="row">${items.map((i) => `<small class="tag">${esc(i)}</small>`).join('')}</div>`;
const duration = (s) =>
  [Math.floor(s / 3600), Math.floor((s % 3600) / 60), Math.floor(s % 60)]
    .map((n) => String(n).padStart(2, '0'))
    .join(' : ');
const timerHtml = (x) =>
  `<span data-seconds="${x.seconds || 0}" data-live="${x.active}" data-since="${Date.now()}">${duration(x.seconds || 0)}</span>`;
const editBar = (action = 'saveTool') => foot(button(action, 'Enregistrer', 'save', 'primary'));
const activeBtn = (op, title, ico = 'play', cls = 'outline') => button(op, title, ico, cls, !inst?.active);
const androidHint = () =>
  inst.active ? '' : note('Démarrez cette session pour utiliser les commandes Android.');
const picker = (k, label, options, selected) =>
  select(k, label, { '': 'Tous', ...values(options) }, selected);
const savedApps = () => JSON.parse(localStorage.getItem('tabs-' + id) || '[]');
const targetBar = () =>
  select(
    'destination',
    'Destination',
    Object.fromEntries(
      overview.instances.map((x) => [x.id, x.name + (x.active ? ' · active' : ' · prochain démarrage')]),
    ),
    id,
  );
function appTabs() {
  const list = savedApps();
  return list.length
    ? `<div class="androidTabs">${list.map((x) => `<div>${button('launch/' + x.pkg, x.title, 'smartphone', '', !inst.active)}${round('unpin/' + x.pkg, 'Fermer l’onglet', 'x')}</div>`).join('')}</div>`
    : '';
}
function rememberApp(pkg, remove = false) {
  if (!pkg) return;
  const items = savedApps().filter((x) => x.pkg !== pkg);
  if (!remove)
    items.unshift({
      pkg,
      title:
        document
          .querySelector('[data-do="launch/' + CSS.escape(pkg) + '"]')
          ?.closest('.kv')
          ?.querySelector('h3')?.textContent ||
        savedApps().find((x) => x.pkg === pkg)?.title ||
        pkg.split('.').at(-1),
    });
  localStorage.setItem('tabs-' + id, JSON.stringify(items.slice(0, 12)));
}
function target() {
  return overview.instances.find((x) => x.id === val('destination')) || inst;
}
function durationTick() {
  for (const n of document.querySelectorAll('[data-live=true]'))
    n.textContent = duration(+n.dataset.seconds + Math.floor((Date.now() - n.dataset.since) / 1000));
}
setInterval(durationTick, 1000);
async function updateCfg() {
  cfg = await hub('config');
  prefs = cfg.prefs;
  for (const r of cfg.roms) if (r.ready && r.id !== 'host') editions[r.id] = r.title;
}
async function setPrefs(data) {
  prefs = (await hub('prefs', { data })).prefs;
}
const clipModes = {
  no: 'Désactivé',
  yes: 'Texte dans les deux sens',
  import: 'Texte Linux vers Android',
  export: 'Texte Android vers Linux',
};
const windowModes = {
  unified: 'Une fenêtre Android avec onglets',
  separate: 'Une fenêtre Hyprland par application',
};
const desktops = { phone: 'Smartphone', tablet: 'Tablette', desktop: 'Bureau', tv: 'Télévision' };
const uiSettings = {
  phone: [720, 1280, 320],
  tablet: [1280, 800, 213],
  desktop: [1920, 1080, 180],
  tv: [1920, 1080, 320],
};
function layoutProfile(k) {
  if (!uiSettings[k]) return {};
  const [width, height, dpi] = uiSettings[k];
  return {
    width,
    height,
    dpi,
    layout: k,
    multi_windows: k === 'desktop',
    windowMode: k === 'desktop' ? 'separate' : 'unified',
  };
}
function cloneForm() {
  modal(
    'Dupliquer ' + inst.name,
    stack(
      field('cloneName', 'Nom de la copie', inst.name + ' · copie', 'text', 'required maxlength="40"') +
        select(
          'cloneMode',
          'Contenu',
          {
            template: 'Modèle sans données Android',
            apps: 'Réinstaller les APK sans données',
            full: 'Copie complète hors ligne',
          },
          'template',
        ) +
        note(
          'La copie complète inclut les données privées et peut conserver des connexions. Certains comptes demanderont une nouvelle authentification. Le modèle garde uniquement la configuration, les macros et le fond. La copie des APK reprend les applications utilisateur lisibles, sans comptes ni progression.',
        ),
    ),
    async () => {
      if (
        val('cloneMode') === 'full' &&
        !confirm('Dupliquer aussi les données privées et les comptes de cette session arrêtée ?')
      )
        return;
      const r = await hub('clone', { name: val('cloneName'), mode: val('cloneMode') });
      id = r.id;
      view = 'home';
      capture = '';
      await refresh();
      toast('Session dupliquée');
    },
    'Dupliquer',
  );
}
function romView() {
  return (
    header(
      'Images Android',
      'Filtrez les systèmes et choisissez le profil de démarrage avant de créer une session.',
    ) +
    `<div class="filterGrid">${picker('rSystem', 'Système', ['LineageOS', 'AOSP', 'Android TV', 'Halcyon', 'Image personnalisée'])}
 ${picker('rVersion', 'Version Android', [...new Set(cfg.roms.map((x) => x.version))])}
 ${picker('rService', 'Services', ['Aucun', 'Google Apps', 'microG'])}
 ${select('rArch', 'Architecture', { x86: 'x86_64', arm: 'Traduction ARM compatible' }, 'x86')}
 ${select('rRoot', 'Accès administrateur', { inherit: 'Selon la ROM', clean: 'Aucun ajout root', magisk: 'Magisk', zygisk: 'Magisk + Zygisk' }, 'inherit')}
 ${select('rUI', 'Interface', { '': 'Selon la ROM', ...desktops }, '')} </div>
 <div id="romResults"></div>
 <details><summary>Importer une autre ROM ou microG</summary>${note('Placez system.img, vendor.img et profile.json dans /var/lib/polydroid-images/rom-nom, appartenant à root. Renseignez system, name, version, services et arm. La ROM doit être compilée pour Waydroid x86_64. Un format d’écran ne remplace pas un lanceur TV. Les éditions anciennes dépendent du vendor et de la disponibilité OTA.')}</details>`
  );
}
function romResults() {
  const list = cfg.roms
    .map((r, n) => ({ ...r, n }))
    .filter(
      (r) =>
        (!val('rSystem') || val('rSystem') === r.system) &&
        (!val('rVersion') || val('rVersion') === r.version) &&
        (!val('rService') || val('rService') === r.services) &&
        (val('rArch') !== 'arm' || (r.arm && val('rRoot') !== 'clean')) &&
        (!['magisk', 'zygisk'].includes(val('rRoot')) || (r.id === 'host' && overview.magisk_overlay)) &&
        (val('rUI') !== 'tv' || r.system === 'Android TV') &&
        (!['phone', 'tablet', 'desktop'].includes(val('rUI')) || r.system !== 'Android TV') &&
        (val('rRoot') !== 'clean' || (!['custom'].includes(r.id) && !r.id.startsWith('rom-'))),
    );
  $('#romResults').innerHTML =
    section(list.length + ' configurations') +
    (list
      .map((r) =>
        kv(
          r.title,
          [r.version, r.services, r.arm && val('rRoot') !== 'clean' ? 'x86_64 + ARM' : 'x86_64'].join(' · '),
          button(
            'build/' + r.n,
            r.ready ? 'Créer une session' : 'Images requises',
            'plus',
            'outline',
            !r.ready,
          ),
        ),
      )
      .join('') ||
      note(
        'Aucune image disponible pour cette combinaison. Ajustez un filtre ou ajoutez une image locale compatible.',
      ));
}
async function defaultsView() {
  const data = await libraryApi('list'),
    d = prefs.defaults;
  if (view !== 'defaults') return;
  pendingWall = null;
  main.innerHTML = `<section>${header('Réglages communs', 'Ces choix servent à la création. Vos sessions existantes sont conservées.', button('saveDefaults', 'Enregistrer', 'save', 'primary'))}
 ${columns(stack(section('Bureau Android') + select('dRoot', 'Root des nouvelles sessions sur le système du PC', rootOptions, prefs.newRoot || 'inherit') + note('Les images alternatives gardent leur propre politique. Appliquer les réglages communs aux sessions existantes conserve leur niveau de root.') + select('dWin', 'Fenêtres', windowModes, d.windowMode || 'unified') + select('dClip', 'Partage automatique', clipModes, d.clipMode || 'no') + select('wallMode', 'Fond des nouvelles sessions', { android: 'Géré par Android', default: 'Fond commun' }, d.wallpaper || 'android') + '<div id="wallDetails"></div><input hidden type="file" id="wallFile" accept="image/png,image/jpeg,image/webp">' + field('accounts', 'Comptes Google à configurer', (d.accounts || []).join(', '), 'text', 'placeholder="Alias ou adresses séparés par des virgules"') + note('Liste locale pour préparer les comptes. La connexion et la validation se font dans Android, sans transfert de mot de passe.')), stack(section('Applications par défaut', 'Les fichiers sont copiés lors de la création.') + libraryChoices(data) + button('vault', 'Gérer la bibliothèque', 'folder', 'outline') + '<hr>' + section('Appliquer à des sessions existantes', 'Remplace uniquement les champs communs et ajoute les APK manquants à la file.') + overview.instances.map((x) => toggle('apply' + x.id, x.name, '', false)).join('') + button('applyDefaults', 'Enregistrer et appliquer aux sélections', 'check', 'outline')))}
 </section>`;
  for (const el of document.querySelectorAll('[name=libItem]'))
    el.checked = prefs.preinstall.includes(el.value);
  await wallDetails();
}
async function commitDefaults(apply) {
  const ids = overview.instances.filter((x) => flag('apply' + x.id)).map((x) => x.id);
  if (apply && (!ids.length || !confirm('Remplacer les réglages communs de ' + ids.length + ' session(s) ?')))
    return;
  await saveWall();
  await setPrefs({
    newRoot: val('dRoot'),
    defaults: {
      windowMode: val('dWin'),
      multi_windows: val('dWin') === 'separate',
      clipMode: val('dClip'),
      clipboard: val('dClip') !== 'no',
      wallpaper: val('wallMode'),
      accounts: val('accounts')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
    },
    preinstall: [...document.querySelectorAll('[name=libItem]:checked')].map((x) => x.value),
  });
  const r = apply ? await hub('apply-defaults', { ids }) : {};
  dirty = false;
  toast(r.errors?.join(' · ') || 'Réglages communs enregistrés');
  await refresh();
}
function appIcon(app) {
  const sha = app.icon?.play || app.icon?.sha256;
  const image = /^[a-f0-9]{64}$/.test(sha)
    ? `<img loading="lazy" decoding="async" alt="" width="50" height="50" src="/api/${app.icon.play ? 'play-icon' : 'icons'}/${sha}">`
    : '';
  return `<span class="marketIcon" aria-hidden="true">${image}${icon('package', 26)}</span>`;
}
document.addEventListener(
  'error',
  (e) => {
    if (e.target.matches?.('.marketIcon img')) e.target.remove();
  },
  true,
);
async function marketView() {
  main.innerHTML = `<section>${header('Catalogue APK', 'Recherche publique sur Google Play France et dans le dépôt F-Droid.', button('repo', 'Dépôt', 'sliders', 'outline') + button('sync', 'Synchroniser', 'refresh', 'primary'))}
 <div class="filterGrid">${field('q', 'Rechercher une application ou un jeu', '', 'search', 'maxlength="160" placeholder="Nom, éditeur ou paquet Android"')}${select('scope', 'Source', { all: 'Toutes les sources', play: 'Google Play', direct: 'APK du dépôt uniquement' }, 'all')}${targetBar()}</div>
 <div class="spread"><div class="row"><div id="categories"></div>${button('findAurora', 'Obtenir Aurora Store', 'download')}</div><small id="shopHint"></small></div>
 <div id="results">Lecture de l’index…</div></section>`;
  await searchMarket(0);
}
let searchToken = 0;
async function searchMarket(pos) {
  clearTimeout(qTimer);
  page = pos;
  const token = ++searchToken,
    scope = val('scope'),
    query = val('q').trim(),
    online = scope !== 'direct';
  $('#shopHint').textContent = online
    ? 'Les recherches sont envoyées à Google Play.'
    : 'Recherche locale dans le dépôt synchronisé.';
  $('#results').innerHTML =
    '<p role="status">' + (online ? 'Recherche sur Google Play…' : 'Recherche locale…') + '</p>';
  const r = await hub('search', { scope, query, category: val('category'), page });
  if (token !== searchToken || !$('#results')) return;
  market = r;
  if (!online && !$('#category')) $('#categories').innerHTML = picker('category', 'Catégorie', r.categories);
  const external =
    online && query
      ? `<a target="_blank" rel="noopener noreferrer" href="https://play.google.com/store/search?q=${encodeURIComponent(query)}&amp;c=apps&amp;hl=fr&amp;gl=FR">Voir sur Google Play ↗</a>`
      : '';
  const paging =
    r.total > 24
      ? button('prev', 'Précédent', '', '', !page) +
        (page + 1) +
        ' / ' +
        Math.ceil(r.total / 24) +
        button('next', 'Suivant', '', '', (page + 1) * 24 >= r.total)
      : '';
  const subtitle = online
    ? r.live
      ? query
        ? 'Résultats publics en France'
        : 'Découvrir les applications'
      : 'Résultats en cache'
    : r.timestamp
      ? 'Index APK du ' + new Date(r.timestamp).toLocaleDateString('fr-FR')
      : 'Synchronisez le dépôt pour charger les versions.';
  $('#results').innerHTML =
    (r.warning ? note(r.warning) : '') +
    `<div class="spread"><div>${section(r.total + ' résultat' + (r.total === 1 ? '' : 's'), subtitle)}</div><div class="row">${external}${paging}</div></div>` +
    (!r.total
      ? note(
          'Essayez un autre nom ou l’identifiant exact du paquet. Certaines fiches sont limitées selon le pays ou l’appareil.',
        )
      : '') +
    r.items
      .map((a, n) =>
        a.external
          ? `<div class="kv appRow"><div class="marketIdentity">${appIcon(a)}<div><h3>${esc(a.name)}</h3><small>${esc(a.package)}</small><p>${esc(a.author)}</p>${chips(a.categories)}</div></div><div class="actions">${button('shop/' + n, 'Choisir la boutique', 'smartphone', 'outline')}</div></div>`
          : `<div class="kv appRow"><div class="marketIdentity">${appIcon(a)}<div><h3>${esc(a.name)}</h3><small>${esc(a.package)}</small><p>${esc(a.summary)}</p>${chips(a.categories)}</div></div><div class="actions">${select('ver' + n, 'Version', Object.fromEntries(a.versions.map((v, k) => [k, (v.version || v.code) + ' · API ' + v.sdk + ' · ' + (v.abi.join(', ') || 'universelle')])), 0)}${button('fetch/' + n, 'Conserver', 'download', 'outline')}${button('fetchUse/' + n, target()?.active ? 'Installer' : 'Préinstaller', 'plus', 'primary', !target())}</div></div>`,
      )
      .join('');
}
async function findAurora() {
  dialog.close();
  $('#scope').value = 'direct';
  $('#categories').replaceChildren();
  $('#q').value = 'com.aurora.store';
  await searchMarket(0);
  if (!market.items.length) toast('Synchronisez le dépôt officiel F-Droid pour obtenir Aurora Store.');
}
function chooseShop(n) {
  const app = market.items[n],
    dest = target();
  if (!dest) throw Error('Créez une session pour ouvrir cette application.');
  modal(
    app.name,
    stack(
      kv('Session', dest.name) +
        kv('Paquet', app.package) +
        (app.author ? kv('Éditeur', app.author) : '') +
        note(
          'Cette application ne dispose pas ici d’un APK direct. Aurora Store et Google Play utilisent les serveurs Google. La boutique gère la version, les achats éventuels et la confirmation de l’installation.',
        ) +
        (dest.active
          ? select('shop', 'Ouvrir la fiche avec', { aurora: 'Aurora Store', play: 'Google Play' }, 'aurora')
          : note('Démarrez cette session puis revenez dans le catalogue.')) +
        button('findAurora', 'Obtenir Aurora Store via F-Droid', 'download', 'outline'),
    ),
    async () => {
      if (!dest.active) {
        dialog.close();
        return run('go/' + dest.id);
      }
      await hub('listing', { id: dest.id, shop: val('shop'), package: app.package });
      toast('Ouverture demandée dans Android.');
    },
    dest.active ? 'Ouvrir la fiche' : 'Voir la session',
  );
}
async function marketInstall(n, use) {
  const a = market.items[n],
    v = a.versions[Number(val('ver' + n))],
    dest = target();
  if (
    !confirm(
      (use ? 'Envoyer à ' + dest.name : 'Conserver dans la bibliothèque') +
        ' · ' +
        a.name +
        ' ' +
        v.version +
        ' (' +
        (v.size / 1048576).toFixed(1) +
        ' Mio) ?',
    )
  )
    return;
  toast('Téléchargement et vérification…', 240000);
  await hub('fetch', { id: dest?.id, package: a.package, sha: v.sha, use, install: !!dest?.active });
  toast(use ? 'APK conservé et envoyé à la session' : 'Version ajoutée à la bibliothèque');
}
function repoForm() {
  const r = market.source;
  modal(
    'Dépôt F-Droid v2',
    stack(
      field('url', 'Adresse HTTPS', r.url) +
        field('fingerprint', 'Empreinte SHA-256 du certificat', r.fingerprint) +
        note(
          'Vérifiez l’empreinte auprès du propriétaire du dépôt. Les versions téléchargées restent locales.',
        ) +
        button('official', 'Rétablir F-Droid'),
    ),
    async () => {
      await hub('sync', { source: { url: val('url'), fingerprint: val('fingerprint') } });
      await marketView();
    },
    'Vérifier et charger',
  );
}

let inventoryKey = '',
  watching = true;
function fileByKey(key) {
  return listing.files.find((x) => x.id === key);
}
function grouped(files) {
  return files
    .map(
      (f) =>
        `<label class="toggle"><div>${esc(f.package || f.name)}<small> ${esc(f.version || '')}</small></div><input type="checkbox" name="group-file" value="${f.id}" ${cart.has(f.id) ? 'checked' : ''}></label>`,
    )
    .join('');
}
function groupEditor() {
  modal(
    'Groupe d’applications',
    stack(
      field('groupName', 'Nom du groupe', '', 'text', 'required maxlength=50') +
        `<div class="catalogList">${grouped(listing.files.filter((f) => /\.apk$/i.test(f.name)))}</div>`,
    ),
    async () => {
      const keys = [...dialog.querySelectorAll('[name=group-file]:checked')].map((e) => e.value);
      const groups = { ...prefs.groups, [val('groupName').trim()]: keys };
      await setPrefs({ groups });
      await vaultView();
    },
    'Enregistrer',
  );
}
function compatibility(f) {
  if (!deviceInfo || !f.package) return '';
  if (+deviceInfo.sdk < +f.sdk) return 'Android trop ancien';
  if (f.abi?.length && !f.abi.some((v) => deviceInfo.abi.split(',').includes(v)))
    return 'Architecture incompatible';
  const installed = deviceInfo.versions[f.package];
  return installed
    ? +f.code > installed
      ? 'Mise à jour locale'
      : +f.code === installed
        ? 'Installée'
        : 'Version antérieure'
    : 'API et ABI compatibles';
}
async function vaultView() {
  const data = await hub('inventory');
  if (view !== 'vault') return;
  listing = data;
  inventoryKey = data.files.map((x) => x.id).join();
  main.innerHTML = `<section>${header('Bibliothèque', 'Copies conservées et dossiers du PC. Les versions sont regroupées par paquet après analyse.', button('source', 'Ajouter un dossier', 'folder', 'outline') + button('analyzeAll', 'Analyser les fichiers', 'search', 'primary'))}
 <div class="sourceStrip">${data.folders.map((f) => `<div><span>${esc(f.vault ? 'Versions téléchargées' : f.path)} <b>${f.count}</b>${f.available ? '' : ' · indisponible'}</span>${f.vault ? '' : round('dropSource/' + f.id, 'Oublier ce dossier', 'x')}</div>`).join('')}</div>
 <div class="filterGrid">${field('libQ', 'Rechercher', '', 'search', 'placeholder="Nom ou paquet"')}${select('libFilter', 'Afficher', { all: 'Tous', fav: 'Favoris', xposed: 'Extensions Xposed', updates: 'Mises à jour du dépôt', dup: 'Doublons', old: 'Anciennes versions', ...Object.fromEntries([...new Set(Object.values(prefs.labels))].filter(Boolean).map((x) => ['cat-' + x, x])) }, 'all')}${targetBar()}</div>
 <div class="spread">${select('groups', 'Groupe', { '': 'Aucun', ...Object.fromEntries(Object.keys(prefs.groups).map((x) => [x, x])) }, '')}<div class="row">${button('group', 'Créer un groupe', 'plus')}${button('checkDevice', 'Comparer avec Android', 'smartphone', 'outline', !target()?.active)}${button('bulkUse', 'Installer la sélection', 'download', 'primary', !target())}</div></div>
 ${toggle('watch', 'Actualisation automatique', 'Relire les dossiers toutes les 15 secondes sur cet écran.', watching)}
 <div id="vaultList"></div></section>`;
  drawInventory();
}
function drawInventory() {
  const q = val('libQ').toLowerCase(),
    filter = val('libFilter');
  const files = listing.files
    .filter(
      (f) =>
        (f.name + ' ' + (f.appName || '') + ' ' + (f.package || '') + ' ' + (prefs.labels[f.id] || ''))
          .toLowerCase()
          .includes(q) &&
        ({
          xposed: f.xposed,
          fav: prefs.favorites.includes(f.id),
          dup: f.duplicate,
          old: f.older,
          updates: f.update,
          all: true,
        }[filter] ||
          filter === 'cat-' + prefs.labels[f.id]),
    )
    .sort((a, b) => (a.package || a.name).localeCompare(b.package || b.name) || +b.code - +a.code);
  $('#vaultList').innerHTML =
    `<div class="spread"><small>${files.length} fichiers · ${cart.size} sélectionnés</small>${button('clearCart', 'Désélectionner')}</div>` +
    (files
      .map(
        (
          f,
        ) => `<div class="kv"><div class="row fileRow"><input type="checkbox" aria-label="Sélectionner ${esc(f.name)}" data-cart="${f.id}" ${cart.has(f.id) ? 'checked' : ''}>${f.icon ? `<img width="42" src="data:image/png;base64,${f.icon}" alt="">` : icon('package', 27)}<div><h3>${esc(f.appName || f.name)} ${esc(f.version)}</h3><p>${esc(f.package ? f.package + ' · ' + f.name : 'À analyser')} · ${esc(f.size)}</p>${chips([f.xposed ? 'Xposed' : '', prefs.labels[f.id], f.duplicate ? 'Doublon' : '', f.update ? 'Mise à jour F-Droid' : '', f.older ? 'Ancienne version' : '', compatibility(f)].filter(Boolean))}</div></div><div class="row">
 ${button('favorite/' + f.id, prefs.favorites.includes(f.id) ? '★' : '☆', '', 'star')}${button('inspect/' + f.id, 'Détails', 'info')}${button('sendApk/' + f.id, /\.(apks|apkm|xapk)$/i.test(f.name) ? 'Choisir les parties' : target()?.active ? 'Installer' : 'Préinstaller', 'download', 'outline', !target())}</div></div>`,
      )
      .join('') ||
      empty(
        'folder',
        'Aucun fichier correspondant',
        'Ajoutez un dossier ou conservez une version du catalogue.',
      ));
}
async function apkDetails(key, install = false) {
  const f = fileByKey(key);
  const data = (await hub('inspect', { file: key })).info;
  const parts = data.parts || [];
  Object.assign(f, { ...data, name: f.name });
  const dest = target();
  if (install && parts.length && !dest?.active)
    throw Error('Démarrez la session cible pour installer une archive fractionnée.');
  modal(
    install ? 'Installer les parties' : data.name,
    stack(
      (data.icon ? `<img width="64" src="data:image/png;base64,${data.icon}" alt="">` : '') +
        chips([
          data.version || 'Version inconnue',
          'API min. ' + (data.sdk || '?'),
          ...(data.abi?.length ? data.abi : ['Sans bibliothèque native détectée']),
        ]) +
        kv('Paquet', data.package) +
        kv('Certificats SHA-256', (data.signers || []).join(' · ') || 'Non lus') +
        kv('Fichier SHA-256', data.sha) +
        note(
          'Une empreinte sert à comparer deux fichiers ou certificats. Android vérifie la signature lors de l’installation.',
        ) +
        `<details><summary>Permissions demandées (${data.permissions?.length || 0})</summary><pre>${esc((data.permissions || []).join('\n'))}</pre></details>` +
        (install
          ? note(
              'Choisissez une base, les parties compatibles et les OBB associés. Les archives chiffrées ne sont pas prises en charge. Les OBB du même nom seront remplacés.',
            ) + parts.map((n, k) => toggle('part' + k, n, '', /(^|\/)base(-master)?\.apk$/.test(n))).join('')
          : field('label', 'Catégorie', prefs.labels[key] || '')),
    ),
    async () => {
      if (install) {
        await hub('bundle', { id: dest.id, file: key, parts: parts.filter((_, k) => flag('part' + k)) });
        toast('Archive installée');
      } else {
        await setPrefs({ labels: { ...prefs.labels, [key]: val('label').trim() } });
        await vaultView();
      }
    },
    install ? 'Installer' : 'Enregistrer',
  );
}
const perfPresets = {
  free: [0, 0, 1],
  eco: [2, 2048, 0],
  normal: [4, 4096, 0.5],
  game: [6, 8192, 0],
  max: [8, 12288, 0],
};
const perfNames = {
  free: 'Limites Linux par défaut',
  eco: 'Économie',
  normal: 'Standard',
  game: 'Jeu',
  max: 'Haute performance',
  custom: 'Personnalisé',
};
const reportLabels = {
  version: 'Android',
  system: 'Empreinte système',
  memory: 'Mémoire',
  cpu: 'CPU',
  activity: 'Activités',
  storage: 'Stockage',
  network: 'Interfaces réseau',
  traffic: 'Octets par interface',
  routes: 'Routes',
  connectivity: 'Connectivité',
  logcat: 'Logcat · 250 lignes',
  crashes: 'Erreurs fatales',
  apps: 'Applications utilisateur',
  components: 'Composants système',
  disabled: 'Paquets désactivés',
  display: 'Résolution',
  density: 'Densité',
  input: 'Périphériques',
  identity: 'Compte ADB',
  power: 'Énergie',
  battery: 'Batterie',
  abi: 'Architectures',
  sdk: 'Niveau API',
  tree: 'Arbre de l’interface',
  package: 'Détails du paquet',
  dns: 'Résolution DNS et ping',
};
const outputBox = () => '<pre id="report" hidden></pre>';
function results(text) {
  if ($('#report')) {
    $('#report').hidden = false;
    $('#report').textContent = text || 'Commande terminée.';
  } else toast(text || 'Commande terminée.');
}
function speedView() {
  const r = P.resources || {};
  return columns(
    stack(
      section('Ressources du conteneur', 'Profils indicatifs, ajustables avant application.') +
        select('perf', 'Profil', perfNames, r.preset || 'free') +
        num('cpu', 'Quota CPU en équivalents de cœur', r.cpu || 0, 0, cfg.cpu) +
        note('Un quota de 2 donne au conteneur le temps de calcul de deux cœurs. Zéro retire la limite.') +
        num('ram', 'Mémoire en Mio', r.ram || 0, 0, 65536) +
        note(
          'Au-delà du seuil memory.high, Linux ralentit les allocations et récupère de la mémoire. Ce seuil souple peut être dépassé. Zéro le retire.',
        ) +
        toggle(
          'hardRam',
          'Plafond strict (memory.max)',
          'Remplace le seuil souple. Linux peut fermer des applications si la limite est atteinte. Zéro retire le plafond.',
          r.hard,
        ) +
        toggle('autoRes', 'Appliquer au démarrage', 'Une autorisation Linux sera demandée.', r.auto) +
        editBar(),
    ),
    stack(
      section('Fluidité et mesures') +
        select(
          'animations',
          'Animations Android via ADB',
          { 0: 'Aucune', 0.5: 'Rapides', 1: 'Normales' },
          P.android?.animations ?? 1,
        ) +
        note(
          'Les animations changent la vitesse des transitions. Elles ne fixent pas les images par seconde.',
        ) +
        activeBtn('limit/resources', 'Appliquer le profil', 'cpu') +
        activeBtn('report/cpu', 'Charge CPU') +
        activeBtn('report/memory', 'Mémoire Android') +
        outputBox(),
    ),
  );
}
function netView() {
  const n = P.network || {},
    a = P.android || {};
  return columns(
    stack(
      section(
        'Accès et simulation',
        'Les règles Linux s’appliquent à l’interface eth0 du conteneur. Elles disparaissent à son arrêt.',
      ) +
        toggle(
          'offline',
          'Hors ligne',
          'Bloque les sorties IP hors boucle locale et réponses ADB au PC.',
          n.offline,
        ) +
        toggle(
          'noLan',
          'Bloquer les plages locales',
          'Filtre les destinations privées, sauf DNS local et réponses ADB.',
          n.noLan,
        ) +
        field('denyApps', 'Paquets à bloquer, séparés par des espaces', n.denyApps) +
        note(
          'Filtrage par UID Android. Deux applications avec le même UID partagent la restriction. Un VPN peut modifier le trajet des paquets.',
        ) +
        num('rate', 'Débit sortant maximal (Mbit/s)', n.rate || 0) +
        num('latency', 'Retard sortant (ms)', n.latency || 0, 0, 3000) +
        note(
          'Zéro retire la limite. Le délai s’ajoute à chaque paquet sortant, y compris les réponses ADB.',
        ) +
        toggle(
          'autoNet',
          'Réappliquer au démarrage',
          'Autorisation Linux demandée. Les limitations prennent effet après le lancement.',
          n.auto,
        ) +
        editBar() +
        activeBtn('limit/network', 'Appliquer les règles', 'wifi'),
    ),
    stack(
      section('Réglages Android') +
        field('dns', 'DNS privé TLS · nom d’hôte', a.dns || '') +
        field('proxy', 'Proxy HTTP · hôte:port', a.proxy || '') +
        note(
          'Les champs vides restaurent le DNS opportuniste et retirent le proxy. Certaines applications ignorent le proxy HTTP.',
        ) +
        activeBtn('screen/vpn', 'Configurer le VPN Android') +
        activeBtn('androidApply', 'Appliquer DNS et proxy') +
        section('Diagnostic') +
        field('host', 'Hôte de test', 'f-droid.org') +
        activeBtn('report/dns', 'Tester DNS et connectivité') +
        activeBtn('report/traffic', 'Statistiques réseau') +
        activeBtn('report/routes', 'Afficher les routes') +
        section('Redirection ADB', 'Relie un port local à un service Android dans cette session.') +
        num('port', 'Port local', 8080, 1024, 65535) +
        num('guest', 'Port Android', 8080, 1, 65535) +
        activeBtn('port/add', 'Relier les ports') +
        activeBtn('port/remove', 'Retirer la redirection') +
        outputBox(),
    ),
  );
}
function privacyToggle(key, enabled) {
  return toggle(
    key,
    'Confidentialité renforcée',
    'Au démarrage, coupe le partage automatique du texte et demande à Android de désactiver la saisie automatique et la restauration des applications. Les comptes déjà connectés restent actifs.',
    enabled,
  );
}
function windowsView() {
  return columns(
    stack(
      section('Fenêtres et navigation') +
        select(
          'windowMode',
          'Ouverture des applications',
          windowModes,
          P.windowMode || (P.multi_windows ? 'separate' : 'unified'),
        ) +
        note(
          'Dans la fenêtre commune, les applications ouvertes depuis PolyDroid apparaissent en onglets de relance. Fermer un onglet ne force pas l’arrêt de son processus. Le changement de mode peut demander un redémarrage supplémentaire.',
        ) +
        select(
          'rotation',
          'Orientation',
          { auto: 'Automatique', 0: 'Naturelle', 1: '90°', 2: '180°', 3: '270°' },
          P.android?.rotation || 'auto',
        ) +
        privacyToggle('privateMode', P.privateMode !== false) +
        note(
          'Pour séparer les mots de passe synchronisés, utilise un compte différent par session. Désactiver cette option laisse les réglages de saisie automatique à Android.',
        ) +
        select('clipMode', 'Presse-papiers texte', clipModes, P.clipMode || (P.clipboard ? 'yes' : 'no')) +
        note(
          'La passerelle Waydroid transporte du texte. Dans Fichiers, les boutons manuels échangent aussi des PNG et fichiers entre le presse-papiers Linux et le stockage Android.',
        ) +
        editBar(),
    ),
    stack(
      section('Comptes Google', 'Chaque authentification reste dans Android.') +
        (P.accounts || []).map((x) => kv(x, 'Compte prévu', activeBtn('screen/google', 'Ajouter'))).join('') +
        activeBtn('screen/accounts', 'Ouvrir les comptes Android') +
        activeBtn('screen/google', 'Ajouter un compte') +
        section('Réglages du bureau') +
        activeBtn('screen/display', 'Affichage Android') +
        activeBtn('screen/accessibility', 'Accessibilité') +
        button('device', 'Modèle et fond d’écran', 'smartphone', 'outline') +
        button('system', 'Composants Android', 'layers', 'outline'),
    ),
  );
}

function accessView() {
  return columns(
    stack(
      section('Privilèges de la session') +
        `<input id="os" type="hidden" value="${esc(P.os || 'host')}">` +
        rootPicker(P.os, P.root) +
        select(
          'adbMode',
          'Démon ADB',
          { default: 'Selon la ROM', unroot: 'Shell standard', root: 'Demander ADB root' },
          P.adbMode || 'default',
        ) +
        note(
          'ADB root est refusé par les ROM de production. Une console administrateur Linux reste une action ponctuelle.',
        ) +
        toggle(
          'shizuku',
          'Démarrer Shizuku',
          'Exige son application et une clé ADB autorisée.',
          P.startShizuku,
        ) +
        select(
          'zygisk',
          'Zygisk avec Magisk',
          { keep: 'Conserver', on: 'Activer', off: 'Désactiver' },
          P.zygisk || 'keep',
        ) +
        note(
          'Changer Zygisk requiert une autorisation su et un redémarrage. Vérifiez la compatibilité des modules x86_64.',
        ) +
        editBar() +
        activeBtn('hostConsole', 'Console Waydroid administrateur', 'terminal') +
        activeBtn('shizukuNow', 'Démarrer Shizuku') +
        activeBtn('adbLevel/unroot', 'Retour au shell ADB') +
        activeBtn('adbLevel/root', 'Demander ADB root'),
    ),
    stack(
      section(
        'Modules Magisk',
        'La lecture et les changements passent par su dans la session Android. Les modifications prennent effet au prochain démarrage.',
      ) +
        button('moduleGuide', 'Découvrir les modules', 'layers', 'outline') +
        activeBtn('moduleScan', 'Lire les modules', 'refresh') +
        activeBtn('moduleInstall', 'Inspecter un ZIP local', 'upload') +
        '<div id="modules"></div>' +
        section(
          'LSPosed',
          'Installez le framework compatible comme module Magisk. Les extensions LSPosed sont des APK. Gérez la portée des applications dans son gestionnaire Android.',
        ) +
        activeBtn('launch/org.lsposed.manager', 'Ouvrir le gestionnaire installé') +
        button('apps', 'Importer une extension APK', 'upload', 'outline') +
        note(
          'Un module peut exécuter des scripts root, lire vos données et empêcher le démarrage. Sauvegardez la session et vérifiez sa provenance.',
        ) +
        outputBox(),
    ),
  );
}
async function scanModules() {
  const r = await hub('modules');
  modulesList = r.modules;
  $('#modules').innerHTML =
    chips(['Magisk ' + r.magisk, r.zygisk.includes('value=1') ? 'Zygisk demandé' : 'Zygisk non activé']) +
    (r.modules
      .map((m, n) =>
        kv(
          m.name || m.folder,
          [m.version, m.author, m.description].filter(Boolean).join(' · '),
          m.removed
            ? button('undoMod/' + n, 'Annuler le retrait')
            : button((m.disabled ? 'enableMod/' : 'disableMod/') + n, m.disabled ? 'Activer' : 'Désactiver') +
                round('removeMod/' + n, 'Retirer au redémarrage', 'trash'),
        ),
      )
      .join('') || '<p>Aucun module détecté.</p>');
}
function debugView() {
  return stack(
    section(
      'Diagnostic Android',
      'Lecture locale via ADB. Les rapports peuvent contenir des informations personnelles. Vérifiez-les avant de les partager.',
    ) +
      `<div class="filterGrid">${select('kind', 'Rapport', reportLabels, 'version')}${field('arg', 'Paquet ou hôte si nécessaire', '', 'text', 'placeholder="com.android.settings"')}${activeBtn('report/current', 'Exécuter', 'play', 'primary')}</div>
 <div class="row">${activeBtn('report/logcat', 'Logcat', 'terminal')}${activeBtn('report/crashes', 'Erreurs', 'alert')}${activeBtn('report/tree', 'Inspecter l’écran', 'grid')}${activeBtn('diagnostic', 'Propriétés', 'cpu')}${activeBtn('screen/development', 'Options développeur', 'sliders')}${button('exportReport', 'Exporter le texte', 'download')}</div>
 <label>Filtrer les lignes<input id="logFilter" type="search" placeholder="Texte ou nom de paquet"></label>${outputBox()}
 <div class="row">${activeBtn('saveShot', 'Enregistrer une capture', 'monitor')}${num('seconds', 'Vidéo en secondes', 15, 1, 120)}${activeBtn('video', 'Enregistrer une vidéo', 'play')}</div>` +
      note(
        'L’API locale et le client en ligne de commande sont décrits dans docs/agents.md. Les commandes acceptées sont limitées aux opérations documentées.',
      ),
  );
}
function filesView() {
  return columns(
    stack(
      section('Sur le PC', 'Associez un dossier pour transférer sa sélection.') +
        '<div id="links"></div>' +
        button('link', 'Associer un dossier', 'folder', 'outline') +
        `<div id="localList" class="browserList"></div>` +
        activeBtn('sharePush', 'Synchroniser vers Android', 'upload') +
        activeBtn('sharePull', 'Copier le dossier Android ici', 'download') +
        note(
          'La synchronisation manuelle envoie les fichiers modifiés, sans effacer les autres. L’import crée une nouvelle copie locale.',
        ),
    ),
    stack(
      section('Stockage Android', 'Limité au stockage partagé de la session active.') +
        field('remote', 'Dossier Android', folder) +
        `<div class="row">${activeBtn('goFolder', 'Parcourir', 'folder')}${activeBtn('parent', 'Remonter', 'undo')}${activeBtn('mkdir', 'Nouveau dossier', 'plus') + activeBtn('trashFolder', 'Corbeille', 'trash')}</div><div class="browserList" id="remoteList"></div><div class="row">${activeBtn('sendFile', 'Fichier', 'upload')}${activeBtn('sendDir', 'Dossier', 'upload')}${activeBtn('pasteFiles', 'Coller les fichiers', 'copy')}${activeBtn('pastePng', 'Coller un PNG', 'copy')}</div>` +
        note(
          'Les boutons Copier placent un fichier ou un PNG dans le presse-papiers Linux. Les copies de fichiers restent dans le sous-dossier privé Clipboard de PolyDroid. Les fichiers de même nom peuvent être remplacés en synchronisation ou collage.',
        ) +
        outputBox(),
    ),
  );
}
async function links(op = 'shares', key = '') {
  const r = await hub(op, { key });
  if (!$('#links')) return;
  if (!r.folders.some((x) => x.key === linked)) linked = r.folders[0]?.key || '';
  $('#links').innerHTML = r.folders
    .map((x) =>
      kv(
        x.path,
        '',
        button('local/' + x.key, linked === x.key ? 'Ouvert' : 'Ouvrir') +
          round('unlink/' + x.key, 'Dissocier', 'x'),
      ),
    )
    .join('');
  if (linked) await openLocal(linked);
  else $('#localList').innerHTML = '';
}
async function openLocal(key) {
  linked = key;
  localFiles = (await hub('share-list', { key })).items;
  $('#localList').innerHTML =
    localFiles
      .map((f, n) =>
        kv(
          f.name,
          f.dir ? 'Dossier' : Math.ceil(f.size / 1024) + ' Kio',
          f.dir ? '' : activeBtn('pushOne/' + n, 'Envoyer', 'upload'),
        ),
      )
      .join('') || '<p>Dossier vide</p>';
}
async function browse(location) {
  const r = await hub('files', { path: location });
  folder = r.directory;
  remoteFiles = r.entries;
  $('#remote').value = folder;
  $('#remoteList').innerHTML =
    r.entries
      .map((f, n) =>
        kv(
          f.name,
          '',
          round('fileMenu/' + n, 'Renommer, déplacer ou dupliquer', 'more') +
            (f.dir
              ? button('dir/' + n, 'Ouvrir', 'folder')
              : round('pullOne/' + n, 'Enregistrer sur le PC', 'download') +
                round('clipboard/' + n, 'Copier le fichier', 'copy') +
                (/\.png$/i.test(f.name) ? button('copyPng/' + n, 'PNG') : '')),
        ),
      )
      .join('') || '<p>Dossier vide ou non accessible.</p>';
}
async function transfer(op, n) {
  const path = ['pullOne', 'copyPng', 'clipboard', 'dir'].includes(op)
    ? folder + '/' + remoteFiles[n].name
    : folder;
  if (op === 'goFolder') return browse(val('remote'));
  if (op === 'parent') return browse(folder.split('/').slice(0, -1).join('/') || '/sdcard');
  if (op === 'dir') return browse(path);
  if (op === 'local') {
    linked = n;
    return links();
  }
  if (op === 'link') return links('share-add');
  if (op === 'unlink') return links('share-drop', n);
  if (
    ['sharePush', 'pasteFiles', 'pushOne'].includes(op) &&
    !confirm('Copier vers ' + folder + ' ? Les fichiers de même nom peuvent être remplacés.')
  )
    return;
  const map = {
    pushOne: 'share-file',
    sharePush: 'share-push',
    sharePull: 'share-pull',
    pasteFiles: 'paste-files',
    sendFile: 'send',
    sendDir: 'send',
    pullOne: 'receive',
    copyPng: 'copy-png',
    clipboard: 'clip-file',
    mkdir: 'folder',
    pastePng: 'paste-png',
  };
  const name = op === 'mkdir' ? prompt('Nom du dossier') : localFiles[n]?.name;
  if (op === 'mkdir' && !name) return;
  await hub(map[op], { path, key: linked, name, directory: op === 'sendDir' });
  toast('Transfert terminé');
  await browse(folder);
  if (linked) await openLocal(linked);
}
function toolPage() {
  return (
    androidHint() +
    {
      access: accessView,
      debug: debugView,
      speed: speedView,
      net: netView,
      windows: windowsView,
      files: filesView,
    }[view]()
  );
}
async function saveTool() {
  if (view === 'net') {
    P.network = {
      offline: flag('offline'),
      noLan: flag('noLan'),
      auto: flag('autoNet'),
      rate: +val('rate'),
      latency: +val('latency'),
      denyApps: val('denyApps').trim(),
    };
    P.android = { ...P.android, dns: val('dns').trim(), proxy: val('proxy').trim() };
  }
  if (view === 'speed') {
    P.resources = {
      cpu: +val('cpu'),
      ram: +val('ram'),
      hard: flag('hardRam'),
      preset: val('perf'),
      auto: flag('autoRes'),
    };
    if (P.resources.cpu > cfg.cpu || (P.resources.ram && P.resources.ram < 1536))
      throw Error('Quota CPU hors limite ou mémoire inférieure à 1 536 Mio.');
    P.android = { ...P.android, animations: val('animations') };
  }
  if (view === 'windows') {
    P.windowMode = val('windowMode');
    P.multi_windows = P.windowMode === 'separate';
    P.privateMode = flag('privateMode');
    P.clipMode = P.privateMode ? 'no' : val('clipMode');
    P.clipboard = P.clipMode !== 'no';
    P.android = { ...P.android, rotation: val('rotation') };
  }
  if (view === 'access') {
    P.root = val('rootMode');
    P.adbMode = val('adbMode');
    P.zygisk = val('zygisk');
    P.startShizuku = flag('shizuku');
    if (P.root !== 'magisk') P.zygisk = 'keep';
  }
  await save();
  toast('Réglages enregistrés. Les options de démarrage prendront effet à la prochaine session.');
}
async function workspacePage() {
  if (view === 'market') return marketView();
  if (view === 'vault') return vaultView();
  if (view === 'defaults') return defaultsView();
  main.innerHTML = '<section>' + romView() + '</section>';
  romResults();
}
function saveAs(filename, data) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([data], { type: 'text/plain;charset=utf-8' }));
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2500);
}
let currentLog = '',
  qTimer;
const workspaceActions = {
  findAurora,
  shop: chooseShop,
  clone: cloneForm,
  saveDefaults: () => commitDefaults(false),
  applyDefaults: () => commitDefaults(true),
  build: (n) => {
    const r = cfg.roms[n],
      access = val('rRoot');
    return create({
      os: r.id,
      root: r.id === 'host' ? (access === 'zygisk' ? 'magisk' : access) : 'inherit',
      zygisk: access === 'zygisk' ? 'on' : 'keep',
      ...layoutProfile(val('rUI')),
    });
  },
  next: () => searchMarket(page + 1),
  prev: () => searchMarket(page - 1),
  repo: repoForm,
  sync: async () => {
    toast('Vérification de la signature et de l’index…', 240000);
    await hub('sync');
    await marketView();
    toast('Dépôt à jour');
  },
  official: () => {
    $('#url').value = 'https://f-droid.org/repo';
    $('#fingerprint').value = '43238d512c1e5eb2d6569f4a3afbf5523418b82e0a3ed1552770abb9a9c9ccab';
  },
  fetch: (n) => marketInstall(n, false),
  fetchUse: (n) => marketInstall(n, true),
  source: async () => {
    await libraryApi('choose');
    await vaultView();
  },
  dropSource: async (key) => {
    await libraryApi('forget', { id: key });
    await vaultView();
  },
  group: groupEditor,
  clearCart: () => {
    cart.clear();
    drawInventory();
  },
  inspect: (n) => apkDetails(n),
  favorite: async (k) => {
    const items = new Set(prefs.favorites);
    items.has(k) ? items.delete(k) : items.add(k);
    await setPrefs({ favorites: [...items] });
    drawInventory();
  },
  checkDevice: async () => {
    deviceInfo = await hub('versions', { id: target().id });
    drawInventory();
  },
  analyzeAll: async () => {
    let err = 0;
    for (const [n, f] of listing.files.entries()) {
      toast('Analyse ' + (n + 1) + ' / ' + listing.files.length, 60000);
      try {
        await hub('inspect', { file: f.id });
      } catch {
        err++;
      }
    }
    await vaultView();
    toast(err ? err + ' fichiers non lus' : 'Analyse terminée');
  },
  sendApk: async (k) => {
    if (!/\.apk$/i.test(fileByKey(k).name)) return apkDetails(k, true);
    const t = target();
    await api('/api/instances/' + t.id + '/studio/library', { id: k, install: t.active });
    toast(t.active ? 'Installation envoyée' : 'Ajouté au prochain démarrage');
  },
  bulkUse: async () => {
    const t = target();
    if (!cart.size) throw Error('Sélectionnez des APK.');
    if (!confirm('Installer ' + cart.size + ' APK sur ' + t.name + ' ?')) return;
    const r = await hub('queue-batch', { id: t.id, install: t.active, files: [...cart] });
    toast(r.errors.join(' · ') || 'Lot envoyé à Android');
  },
  saveTool,
  screen: async (name) => results((await hub('screen', { name })).text),
  limit: async (k) => {
    await saveTool();
    const r = await hub(k);
    results(r.text);
    if (k === 'resources') await hub('settings');
  },
  androidApply: async () => {
    await saveTool();
    await hub('settings');
    toast('Réglages envoyés à Android');
  },
  port: async (action) => {
    await hub('bridge', { action, port: +val('port'), guest: +val('guest') });
    toast('Redirection modifiée');
  },
  report: async (name) => {
    const op = name === 'current' ? val('kind') : name;
    const r = await hub('report', { name: op, host: val('host') || val('arg'), package: val('arg') });
    currentLog = r.text;
    results(r.text);
  },
  exportReport: () => saveAs('polydroid-log.txt', currentLog),
  saveShot: async () => results((await hub('download-screen')).text),
  video: async () => results((await hub('download-screen', { video: true, seconds: +val('seconds') })).text),
  moduleScan: scanModules,
  hostConsole: async () => {
    if (confirm('Ouvrir un terminal administrateur sur cette session ?'))
      await hub('host-console', { confirm: true });
  },
  adbLevel: async (level) => results((await hub('adb-level', { level })).text),
  shizukuNow: async () => results((await hub('shizuku')).text),
  moduleInstall: async () => {
    const data = await hub('stage');
    modal(
      'Vérifier le module',
      note(
        'Ce ZIP exécutera du code avec les droits root. Comparez son empreinte avec une source de confiance.',
      ) +
        kv('SHA-256', data.digest) +
        `<pre>${esc(data.manifest)}\n${esc(data.scripts.join('\n'))}</pre>`,
      async () => {
        const r = await hub('module-install', { token: data.token, digest: data.digest, confirm: true });
        results(r.text);
        toast('Consultez le résultat, puis redémarrez Android.');
      },
      'Installer avec Magisk',
      'danger',
    );
  },
  unpin: async (pkg) => {
    rememberApp(pkg, true);
    $('#strip').innerHTML = appTabs();
  },
};
for (const action of ['enable', 'disable', 'remove', 'undo'])
  workspaceActions[action + 'Mod'] = async (n) => {
    const m = modulesList[n];
    if (!confirm('Modifier le module ' + m.folder + ' au prochain démarrage ?')) return;
    await hub('module-change', { action, folder: m.folder, confirm: true });
    await scanModules();
  };
for (const k of [
  'link',
  'unlink',
  'local',
  'sharePush',
  'sharePull',
  'goFolder',
  'parent',
  'mkdir',
  'dir',
  'sendFile',
  'sendDir',
  'pushOne',
  'pullOne',
  'copyPng',
  'clipboard',
  'pasteFiles',
  'pastePng',
])
  workspaceActions[k] = (n) => transfer(k, n);
document.addEventListener('change', (e) => {
  const k = e.target.id;
  if (k === 'rootMode' && view === 'access' && !dialog.open) rootInfo();
  if (k === 'privateMode') {
    $('#clipMode').disabled = flag(k);
    if (flag(k)) $('#clipMode').value = 'no';
  }
  if (k === 'newPrivate') {
    $('#newClip').disabled = flag(k);
    $('#newAccounts').disabled = flag(k);
    $('#newClip').value = flag(k) ? 'no' : prefs.defaults.clipMode || 'no';
    $('#newAccounts').value = flag(k) ? '' : (prefs.defaults.accounts || []).join(', ');
  }
  if (k === 'scope') {
    $('#categories').replaceChildren();
    task(searchMarket(0));
  }
  if (k === 'category') task(searchMarket(0));
  if (k === 'destination') {
    deviceInfo = null;
    if (view === 'market') task(searchMarket(page));
    if (view === 'vault') task(vaultViewTarget());
  }
  if (k === 'groups') {
    cart = new Set(prefs.groups[val('groups')] || []);
    drawInventory();
  }
  if (k === 'watch') watching = flag('watch');
  if (k === 'libFilter') drawInventory();
  if (e.target.dataset.cart) {
    const key = e.target.dataset.cart;
    e.target.checked ? cart.add(key) : cart.delete(key);
    drawInventory();
  }
  if (view === 'roms' && k.startsWith('r') && !dialog.open) romResults();
  if (k === 'perf' && perfPresets[val('perf')]) {
    const [cpu, ram, scale] = perfPresets[val('perf')];
    $('#cpu').value = Math.min(cpu, cfg.cpu);
    $('#ram').value = ram;
    $('#animations').value = scale;
  }
  if (k === 'windowMode' && $('#multi_windows')) $('#multi_windows').checked = val(k) === 'separate';
});
async function vaultViewTarget() {
  const btn = document.querySelector('[data-do=checkDevice]');
  if (btn) btn.disabled = !target()?.active;
  drawInventory();
}
document.addEventListener('input', (e) => {
  const k = e.target.id;
  if (k === 'q') {
    ++searchToken;
    clearTimeout(qTimer);
    qTimer = setTimeout(
      () => {
        if (view === 'market') task(searchMarket(0));
      },
      val('scope') === 'direct' ? 150 : 550,
    );
  }
  if (k === 'libQ') drawInventory();
  if (k === 'logFilter')
    results(
      currentLog
        .split('\n')
        .filter((l) => l.toLowerCase().includes(val(k).toLowerCase()))
        .join('\n'),
    );
  if (
    ['access', 'windows', 'speed', 'net', 'defaults'].includes(view) &&
    e.target.closest('main') &&
    !['host', 'port', 'guest'].includes(k)
  )
    dirty = true;
  if (k === 'cpu' || k === 'ram') $('#perf').value = 'custom';
});
setInterval(async () => {
  if (view !== 'vault' || !watching || busy || dialog.open || document.hidden) return;
  try {
    const r = await libraryApi('list');
    if (view === 'vault' && r.files.map((f) => f.id).join() !== inventoryKey) {
      await vaultView();
      toast('Dossiers actualisés');
    }
  } catch {}
}, 15000);

function moduleGuide() {
  const entries = [
    [
      'LSPosed',
      'LSPosed/LSPosed',
      'Framework pour extensions APK. Vérifier le niveau Android et la prise en charge x86_64.',
    ],
    [
      'App Settings Reborn',
      'BlueCat300/XposedAppSettings',
      'Extension Xposed pour ajuster densité, orientation et langue par application.',
    ],
    [
      'AllTrans',
      'Xposed-Modules-Repo/akhil.alltrans',
      'Traduction de textes dans certaines applications. Vérifier la confidentialité du service de traduction.',
    ],
    [
      'Audio Modification Library',
      'Zackptg5/Audio-Modification-Library',
      'Coordonne certains modules audio Magisk. Le chemin audio Waydroid peut différer.',
    ],
    [
      'BuiltIn BusyBox',
      'Magisk-Modules-Alt-Repo/BuiltIn-BusyBox',
      'Expose des utilitaires Unix aux scripts Android.',
    ],
    [
      'PixelXpert',
      'siavash79/PixelXpert',
      'Personnalise l’interface des ROM Pixel compatibles. Changer le modèle déclaré ne suffit pas.',
    ],
  ];
  modal(
    'Répertoire des modules',
    note(
      'Consultez la documentation avant de charger un fichier. Ces projets ne sont pas certifiés pour votre image. Aucun téléchargement automatique.',
    ) +
      entries
        .map(([name, repo, desc]) =>
          kv(
            name,
            desc,
            `<a rel="noopener noreferrer" target="_blank" href="https://github.com/${repo}">Projet</a>`,
          ),
        )
        .join('') +
      section(
        'Scripts privilégiés',
        'Magisk peut lancer service.sh en arrière-plan au démarrage ou post-fs-data.sh plus tôt, en bloquant la suite du démarrage. Par exemple, un module peut enregistrer un diagnostic Android ou initialiser un service. Ces scripts disposent des droits root.',
      ),
    async () => {},
    'Compris',
  );
}
workspaceActions.moduleGuide = moduleGuide;

workspaceActions.trashFolder = () => browse('/sdcard/Corbeille-PolyDroid');
workspaceActions.fileMenu = (n) => {
  const f = remoteFiles[n],
    path = folder + '/' + f.name;
  modal(
    f.name,
    stack(
      select(
        'fileMode',
        'Action',
        { move: 'Renommer ou déplacer', copy: 'Dupliquer', trash: 'Mettre à la corbeille' },
        'move',
      ) +
        field('fileTarget', 'Chemin complet de destination', path) +
        note(
          'Choisissez un nom libre dans un dossier existant du stockage partagé. La corbeille conserve le fichier. Pour le restaurer, déplacez-le vers son chemin initial.',
        ),
    ),
    async () => {
      await hub('relocate', { mode: val('fileMode'), path, target: val('fileTarget') });
      await browse(folder);
    },
    'Appliquer',
  );
};

document.addEventListener('keydown', (e) => {
  if (e.target.id === 'q' && e.key === 'Enter' && !e.isComposing) {
    e.preventDefault();
    task(searchMarket(0));
  }
});
