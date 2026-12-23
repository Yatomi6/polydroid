'use strict';
const hardwareFields = {
  board: 'Carte (board)',
  soc_manufacturer: 'Fabricant du SoC',
  soc_model: 'Modèle du SoC',
};
const rootOptions = {
  inherit: 'Suivre le système',
  clean: 'Sans Magisk · extensions coupées',
  magisk: 'Magisk requis',
};
const wallOptions = { android: 'Géré par Android', default: 'Fond commun', session: 'Fond de cette session' };
function rootPicker(os, mode) {
  return `<div class="stack">${select('rootMode', 'Root Android', rootOptions, mode || 'inherit')}<div id="rootInfo"></div></div>`;
}
function rootInfo() {
  const scope = dialog.open ? dialog : main;
  const picker = scope.querySelector('#rootMode');
  if (!picker) return;
  const os = scope.querySelector('#edition,#os').value;
  picker.disabled = os !== 'host';
  if (picker.disabled) picker.value = 'inherit';
  picker.querySelector('[value=magisk]').disabled = !overview.magisk_overlay;
  const reason = picker.disabled
    ? 'Le root dépend de cette image. Les extensions du PC ne sont pas chargées.'
    : picker.value === 'clean'
      ? 'Désactive les extensions Waydroid pour ce démarrage, y compris Magisk et la traduction ARM. Demande une autorisation système. Ne retire pas un root intégré à la ROM.'
      : picker.value === 'magisk'
        ? 'Vérifie la présence de l’extension au démarrage. Les droits des applications se gèrent dans Magisk.'
        : overview.magisk_overlay
          ? 'L’installation partagée contient Magisk. Son fonctionnement dans Android reste à vérifier.'
          : 'Aucune extension Magisk reconnue. Le statut réel dépend de la ROM.';
  if (scope.querySelector('#zygisk')) scope.querySelector('#zygisk').disabled = picker.value !== 'magisk';
  if (scope.querySelector('#newZ')) scope.querySelector('#newZ').disabled = picker.value !== 'magisk';
  scope.querySelector('#rootInfo').innerHTML = note(reason);
}
async function inspectDevice() {
  toast('Connexion à Android…');
  const data = await studio('diagnostic');
  toast('Lecture terminée');
  modal(
    'Valeurs lues dans Android',
    note(
      'ADB 2000 correspond au compte shell et 0 à root. Un chemin su visible ne garantit pas que les applications ont une autorisation.',
    ) +
      Object.entries(data.values)
        .map(([k, v]) => kv(k, v || 'Non déclaré'))
        .join(''),
    async () => {},
    'OK',
  );
}
let devices,
  matches = [],
  catalogOffset = 0;
async function catalog() {
  if (!devices) {
    const res = await fetch('/devices.json');
    if (!res.ok) throw Error('Catalogue indisponible');
    devices = Object.entries(await res.json()).flatMap(([brand, rows]) =>
      rows.map(([name, model, code]) => ({
        brand,
        name,
        model,
        code,
        search: [brand, name, model, code].join(' ').toLowerCase(),
      })),
    );
  }
  modal(
    'Choisir un appareil',
    field(
      'deviceQuery',
      'Marque, nom, référence ou code',
      '',
      'search',
      'autofocus placeholder="Ex. Galaxy S24, Pixel, Xiaomi…"',
    ) + '<div id="catalogRows"></div>',
    async () => {},
    'Fermer',
  );
  $('#deviceQuery').oninput = (e) => {
    catalogOffset = 0;
    showDevices(e.target.value);
  };
  showDevices('');
}
function showDevices(input) {
  const terms = input.toLowerCase().trim().split(/\s+/);
  matches = devices.filter((x) => terms.every((t) => x.search.includes(t)));
  if (!input)
    matches.sort(
      (a, b) =>
        Number(/pixel [89]|pixel 10|galaxy s2[345]/i.test(b.name)) -
        Number(/pixel [89]|pixel 10|galaxy s2[345]/i.test(a.name)),
    );
  const start = catalogOffset;
  $('#catalogRows').innerHTML =
    `<div class="spread"><small>${matches.length.toLocaleString('fr-FR')} références · ${matches.length ? start + 1 : 0}–${Math.min(start + 30, matches.length)}</small><div class="row">${button('pagePrev', 'Précédent', '', '', !start)}${button('pageNext', 'Suivant', '', '', start + 30 >= matches.length)}</div></div><div class="catalogList">` +
    matches
      .slice(start, start + 30)
      .map((x, i) =>
        kv(x.brand + ' · ' + x.name, x.model + ' · ' + x.code, button('useDevice/' + (start + i), 'Choisir')),
      )
      .join('') +
    '</div>';
}
function chooseDevice(index) {
  const { brand, name, model, code } = matches[index];
  dialog.close();
  $('#preset').value = 'custom';
  $('#specs').hidden = false;
  const known = Object.values(profiles).find((p) => p[0] === model && p[3] === code);
  const vals = known || [model, brand, brand.toLowerCase(), code, code];
  Object.keys(specs).forEach((k, i) => ($('#' + k).value = vals[i]));
  for (const k of Object.keys(hardwareFields)) $('#' + k).value = '';
  $('#preview').textContent = name;
  dirty = true;
  toast('Vérifiez les valeurs proposées pour le fabricant et le produit.', 5000);
}
let libraryData;
const libraryApi = (op, body = {}) => api('/api/library/' + op, body);
async function libraryView(op = 'list', folderId) {
  const node = $('#sources');
  if (!node) return;
  const data = await libraryApi(op, { id: folderId });
  if (node !== $('#sources')) return;
  libraryData = data;
  node.innerHTML =
    `<div class="spread"><h2>Bibliothèque d’APK</h2><div class="row">${button('addFolder', 'Ajouter un dossier', 'folder', 'outline')}${round('scan', 'Actualiser', 'refresh')}</div></div>
 <p>Les dossiers sont communs aux sessions. Seuls les APK choisis sont copiés vers Android.</p>` +
    data.folders
      .map((f) =>
        kv(
          f.path,
          f.available ? f.count + ' APK' : 'Dossier indisponible',
          f.vault ? '' : round('forget/' + f.id, 'Oublier ce dossier', 'x'),
        ),
      )
      .join('') +
    (data.files.length
      ? field('filterApk', 'Filtrer les fichiers', '', 'search', 'placeholder="Nom du fichier"') +
        '<div class="catalogList" id="apkRows"></div>'
      : '') +
    '<hr>';
  if ($('#filterApk')) {
    $('#filterApk').oninput = filterApks;
    filterApks();
  }
}
function filterApks() {
  const term = $('#filterApk').value.toLowerCase();
  $('#apkRows').innerHTML =
    libraryData.files
      .filter((f) => f.name.toLowerCase().includes(term))
      .map((f) =>
        kv(
          f.name,
          f.size + ' · ' + libraryData.folders.find((d) => d.id === f.folder).path,
          /\.apk$/i.test(f.name)
            ? button('apkUse/' + f.id, inst.active ? 'Installer' : 'Préinstaller', 'download')
            : button('vault', 'Bibliothèque'),
        ),
      )
      .join('') || '<p>Aucun résultat</p>';
}
async function useApk(key) {
  const target = id;
  busy = true;
  try {
    toast('Copie de l’APK…', 300000);
    await studio('library', { id: key, install: inst.active });
    toast(inst.active ? 'Installation envoyée à Android' : 'En attente du prochain démarrage');
    if (id === target) await render();
  } finally {
    busy = false;
  }
}
function libraryChoices(data) {
  data = { ...data, files: data.files.filter((f) => /\.apk$/i.test(f.name)) };
  if (!data.files.length) return '<p>Pour réutiliser vos APK, ajoutez un dossier dans Applications.</p>';
  return (
    '<details><summary>Préinstaller depuis la bibliothèque (' +
    data.files.length +
    ')</summary><div class="catalogList">' +
    data.files
      .map(
        (f) =>
          `<label class="toggle"><div>${esc(f.name)}<p>${esc(data.folders.find((x) => x.id === f.folder).path)}</p></div><input type="checkbox" name="libItem" value="${f.id}"></label>`,
      )
      .join('') +
    '</div></details>'
  );
}
let pendingWall = null;
const wallUrl = (op, session) => '/api/wallpaper/' + op + (session ? '?instance=' + session : '');
function wallBox() {
  return `<hr><h2>Fond d’écran</h2><div class="stack">${select('wallMode', 'Écran d’accueil', wallOptions, P.wallpaper || 'android')}
 <div id="wallDetails"></div><input type="file" id="wallFile" accept="image/png,image/jpeg,image/webp" hidden></div>`;
}
async function wallDetails() {
  const node = $('#wallDetails'),
    mode = $('#wallMode').value;
  if (mode === 'android') {
    node.innerHTML = '<p>Android garde son fond actuel. PolyDroid ne le remplace plus.</p>';
    return;
  }
  const result = await api(wallUrl('read', mode === 'session' ? id : null), {});
  if (node !== $('#wallDetails') || mode !== $('#wallMode').value) return;
  node.innerHTML = `<img alt="Aperçu du fond" id="wallPreview" ${result.image ? 'src="data:image/jpeg;base64,' + result.image + '"' : 'hidden'}><p>${mode === 'session' ? 'Pour cette session uniquement.' : 'Pour toutes les sessions utilisant le fond commun, y compris les nouvelles.'} Appliqué à chaque démarrage.</p>${button('wallPick', 'Choisir une image', 'folder', 'outline')}`;
}
async function prepareWall(file) {
  if (!file) return;
  if (file.size > 32 * 1024 * 1024 || !['image/jpeg', 'image/webp', 'image/png'].includes(file.type))
    throw Error('Image JPG, PNG ou WebP de 32 Mio maximum.');
  const node = $('#wallPreview'),
    bitmap = await createImageBitmap(file);
  const canvas = document.createElement('canvas'),
    scale = Math.min(1, 2560 / Math.max(bitmap.width, bitmap.height));
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  const jpeg = canvas.toDataURL('image/jpeg', 0.9);
  if (node !== $('#wallPreview') || !node) return;
  node.src = jpeg;
  node.hidden = false;
  dirty = true;
  const raw = atob(jpeg.split(',')[1]);
  pendingWall = new File([Uint8Array.from(raw, (c) => c.charCodeAt(0))], 'wall.jpg', { type: 'image/jpeg' });
}
async function saveWall() {
  const mode = $('#wallMode').value;
  if (mode === 'android') return;
  const target = mode === 'session' ? id : null;
  if (pendingWall) await api(wallUrl('put', target), pendingWall);
  else if (!(await api(wallUrl('read', target), {})).image) throw Error('Choisissez une image pour ce fond.');
  pendingWall = null;
}
