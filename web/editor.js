'use strict';
const extraKinds = {
  launch: 'Ouvrir une app',
  focus: 'Vérifier le focus',
  text: 'Saisir du texte',
  pixel: 'Attendre une couleur',
  element: 'Attendre un élément',
  clickText: 'Cliquer un élément',
  ocr: 'Attendre du texte OCR',
  match: 'Cliquer une image',
  jump: 'Aller à',
  breakpoint: 'Point d’arrêt',
};
function editorPanel() {
  const m = macro(),
    r = m.reference || [P.width || 720, P.height || 1280];
  return `<div class="row">${num('cursor', 'Départ', 1, 1, 500)}${activeBtn('single', 'Pas à pas')}${button('exportMacro', 'Exporter', 'download')}${button('importMacro', 'Importer', 'upload')}<input hidden type="file" id="jsonMacro" accept=".json"></div>
 <details><summary>Résolution et conditions</summary>${toggle('relative', 'Adapter les coordonnées', 'Ajuste les gestes selon le rapport entre la capture et cette résolution.', m.relative)}<div class="fields">${num('refW', 'Largeur', r[0], 1)}${num('refH', 'Hauteur', r[1], 1)}</div><p>Maj + clic sur la capture relève une couleur. Les éléments acceptent un texte, une description ou un identifiant. Pour une image, chargez un petit extrait PNG ou JPEG à la taille cible. En cas d’expiration, indiquez le numéro de l’action de repli ou 0 pour arrêter. Vérifiez les numéros après réorganisation.</p></details><p id="progress" role="status"></p>`;
}
function timeline() {
  const m = macro();
  $('#timeline').innerHTML =
    m.steps
      .map((s, n) => {
        const t = s.type,
          cond = ['pixel', 'element', 'clickText', 'ocr', 'match'].includes(t);
        const fields =
          {
            tap: ['x', 'y'],
            hold: ['x', 'y', 'ms'],
            swipe: ['x', 'y', 'x2', 'y2', 'ms'],
            wait: ['ms'],
            jump: ['target'],
            pixel: ['x', 'y', 'ms', 'otherwise'],
          }[t] || (cond ? ['ms', 'otherwise'] : []);
        return `<div class="step" data-slot="${n}"><small draggable="true" title="Déplacer">⠿ ${n + 1}</small><select data-kind="${n}">${options(kinds, t)}</select>
 ${fields.map((k) => `<label>${{ otherwise: 'Repli', target: 'Étape' }[k] || k}<input type="number" name="${k}" min="0" value="${esc(s[k] ?? 0)}"></label>`).join('')}
 ${t === 'key' ? `<input class="key" list="keys" name="key" value="${esc(s.key)}">` : t === 'match' ? `<label class="payload">${s.value ? 'Image chargée' : 'Image de référence'}<input type="file" accept="image/png,image/jpeg" data-pattern="${n}"></label>` : cond || ['launch', 'focus', 'text'].includes(t) ? `<input class="payload" name="value" placeholder="${t === 'pixel' ? '#RRGGBB' : t === 'launch' || t === 'focus' ? 'org.exemple.app' : 'Texte'}" value="${esc(s.value)}">` : ''}
 ${n ? round('up/' + n, 'Remonter', 'undo') : ''}${round('copy/' + n, 'Dupliquer', 'copy')}${round('cut/' + n, 'Supprimer', 'trash')}</div>`;
      })
      .join('') || note('Ajoutez un geste ou une condition ci-dessous.');
  for (const row of document.querySelectorAll('.step')) {
    row.ondragstart = (e) => e.dataTransfer.setData('application/x-step', row.dataset.slot);
    row.ondrop = (e) => {
      const src = e.dataTransfer.getData('application/x-step');
      if (!src || playing) return;
      collectMacro();
      m.steps.splice(+row.dataset.slot, 0, m.steps.splice(+src, 1)[0]);
      dirty = true;
      timeline();
    };
  }
}
workspaceActions.exportMacro = () => {
  collectMacro();
  saveAs('macro.json', JSON.stringify(macro(), null, 2));
};
workspaceActions.importMacro = () => $('#jsonMacro').click();
document.addEventListener('change', (e) => {
  const el = e.target,
    f = el.files?.[0];
  if (!f) return;
  if (el.id === 'jsonMacro')
    task(
      (async () => {
        if (f.size > 900000) throw Error('Macro trop grande.');
        const m = JSON.parse(await f.text());
        if (
          !Array.isArray(m?.steps) ||
          m.steps.length > 500 ||
          !m.steps.every((s) => s && Object.hasOwn(kinds, s.type))
        )
          throw Error('Macro invalide.');
        collectMacro();
        mi = P.macros.push(m) - 1;
        dirty = true;
        await render();
        toast('Vérifiez les actions avant la lecture.');
      })(),
    );
  if (el.dataset.pattern !== undefined) {
    if (f.size > 149000) return toast('Extrait trop grand · 149 Ko maximum.');
    const reader = new FileReader(),
      step = macro().steps[+el.dataset.pattern];
    reader.onload = () => {
      step.value = reader.result.split(',')[1];
      dirty = true;
      toast('Extrait chargé');
    };
    reader.readAsDataURL(f);
  }
});
async function runMacro(single) {
  const start = +val('cursor') - 1;
  playing = true;
  $('#content').classList.add('playing');
  const poll = setInterval(async () => {
    try {
      const { progress: p } = await hub('progress');
      if (playing && p.step)
        $('#progress').textContent =
          `Passage ${p.repeat} · action ${p.step}/${p.total} · ${kinds[p.kind]} · ${p.elapsed} s`;
    } catch {}
  }, 500);
  try {
    await save();
    const r = await studio('play', { index: mi, start, single });
    $('#cursor').value = 1 + ((r.resume ?? (single ? start + 1 : 0)) % macro().steps.length);
    $('#progress').textContent = r.paused
      ? 'Point d’arrêt atteint'
      : r.stopped
        ? 'Lecture interrompue'
        : single
          ? 'Étape terminée'
          : 'Lecture terminée';
  } finally {
    clearInterval(poll);
    playing = false;
    $('#content').classList.remove('playing');
  }
}
function samplePixel(x, y) {
  const c = document.createElement('canvas'),
    ctx = c.getContext('2d');
  ctx.drawImage($('#shot'), -x, -y);
  const value =
    '#' +
    [...ctx.getImageData(0, 0, 1, 1).data]
      .slice(0, 3)
      .map((n) => n.toString(16).padStart(2, '0'))
      .join('');
  addEvent({ ...makeStep('pixel', x, y), value, ms: 5000 });
}
