"""Portable, editable ratings for the standalone blinded HTML."""
import json


CRITERIA = (
    ("completeness", "Полнота"),
    ("office", "Офисная уместность"),
    ("requirements", "Пожелания и ограничения"),
    ("compatibility", "Сочетаемость"),
    ("visual", "Визуальная привлекательность"),
    ("wearability", "Готовность носить"),
)


def rating_fields(scenario, label, rank, result):
    disabled = ' disabled' if result == 'pending' else ''
    options = '<option value="">—</option>' + ''.join(f'<option value="{n}">{n}</option>' for n in range(1,6))
    scores = ''.join(f'<label>{title}<select name="{key}"{disabled}>{options}</select></label>' for key,title in CRITERIA)
    return (f'<div class="rating-panel" data-rating="{scenario}/{label}/{rank}" data-result="{result}">'
            f'<div class="rating-scores">{scores}</div>'
            f'<div class="rating-flags"><label><input name="no_result" type="checkbox"{disabled}> Нет результата</label>'
            f'<label><input name="no_photo" type="checkbox"{disabled}> Фото недоступны</label></div>'
            f'<label>Комментарий<textarea name="comment" rows="2"{disabled}></textarea></label></div>')


def rating_controls():
    return '''<style>
.rating-toolbar,.rating-flags{display:flex;gap:12px;flex-wrap:wrap;align-items:center}.rating-toolbar{background:#fff;border:1px solid #d4d8cf;padding:12px;margin:16px 0;border-radius:8px}.rating-toolbar button{cursor:pointer;padding:8px 12px}.rating-toolbar output{flex-basis:100%;font-size:13px;color:#525b50}.rating-panel{margin-top:14px;padding:12px;background:#f4f5f1;border:1px solid #d4d8cf;border-radius:6px}.rating-scores{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px 12px}.rating-scores label{display:flex;justify-content:space-between;gap:8px;align-items:center;font-size:13px}.rating-scores select{min-width:48px;padding:4px}.rating-flags{margin:10px 0;font-size:13px}.rating-panel textarea{display:block;width:100%;box-sizing:border-box;resize:vertical}.rating-panel[data-result=pending]{opacity:.65}.rating-import{font-size:13px}@media(max-width:600px){.rating-scores{grid-template-columns:1fr}}
</style><div class="rating-toolbar"><label>Оценщик <input id="rating-reviewer" type="text"></label>
<button type="button" id="rating-export">Скачать HTML с оценками</button>
<label class="rating-import">Загрузить оценки из HTML <input id="rating-import" type="file" accept=".html,.htm" multiple></label>
<output id="rating-status" aria-live="polite"></output></div>'''


def rating_script(study_id):
    state = json.dumps({"study": str(study_id), "reviewer": "", "ratings": {}}, ensure_ascii=False).replace('<','\\u003c')
    return f'<script type="application/json" id="ratings-data">{state}</script>' + SCRIPT


SCRIPT = r'''<script>
(() => {
  const data = document.getElementById('ratings-data');
  const panels = [...document.querySelectorAll('[data-rating]')];
  const reviewer = document.getElementById('rating-reviewer');
  const status = document.getElementById('rating-status');
  const scoreKeys = ['completeness','office','requirements','compatibility','visual','wearability'];
  const embedded = JSON.parse(data.textContent);
  const storageKey = 'stylelink-ratings-' + embedded.study;
  const state = {study: embedded.study, reviewer: '', ratings: {}};
  let storageAvailable = true;
  function merge(incoming) {
    if (!incoming || incoming.study !== state.study || typeof incoming.ratings !== 'object' || !incoming.ratings) return false;
    if (typeof incoming.reviewer === 'string' && incoming.reviewer) state.reviewer = incoming.reviewer;
    for (const [key, row] of Object.entries(incoming.ratings)) {
      if (!/^O0[1-6]\/[12]\/[123]$/.test(key) || !row || typeof row !== 'object') continue;
      const value = {};
      for (const name of scoreKeys) value[name] = /^[1-5]$/.test(String(row[name])) ? String(row[name]) : '';
      value.no_result = row.no_result === true;
      value.no_photo = row.no_photo === true;
      value.comment = typeof row.comment === 'string' ? row.comment : '';
      state.ratings[key] = value;
    }
    return true;
  }
  try { merge(JSON.parse(localStorage.getItem(storageKey) || 'null')); }
  catch (_) { storageAvailable = false; }
  merge(embedded);
  function display() {
    reviewer.value = state.reviewer;
    for (const panel of panels) {
      const row = state.ratings[panel.dataset.rating] || {};
      for (const field of panel.querySelectorAll('select,input,textarea')) {
        if (field.type === 'checkbox') field.checked = row[field.name] === true;
        else field.value = row[field.name] || '';
      }
      applyResult(panel);
    }
  }
  function applyResult(panel) {
    const empty = panel.querySelector('[name=no_result]').checked;
    const pending = panel.dataset.result === 'pending';
    for (const field of panel.querySelectorAll('select')) {
      if (empty) field.value = field.name === 'completeness' ? '1' : '';
      field.disabled = pending || (empty && field.name !== 'completeness');
    }
  }
  function collect(panel) {
    if (panel.dataset.result === 'pending') return;
    applyResult(panel);
    const row = {};
    for (const field of panel.querySelectorAll('select,input,textarea')) row[field.name] = field.type === 'checkbox' ? field.checked : field.value;
    state.ratings[panel.dataset.rating] = row;
  }
  function save() {
    state.reviewer = reviewer.value;
    try { localStorage.setItem(storageKey, JSON.stringify(state)); }
    catch (_) { storageAvailable = false; }
    status.textContent = storageAvailable ? 'Оценки сохранены в браузере. Скачайте HTML для передачи результатов.' : 'Скачайте HTML для сохранения оценок.';
  }
  reviewer.addEventListener('input', save);
  for (const panel of panels) panel.addEventListener('input', () => { collect(panel); save(); });
  display();
  document.getElementById('rating-export').addEventListener('click', () => {
    for (const panel of panels) collect(panel);
    save();
    const clone = document.documentElement.cloneNode(true);
    clone.querySelector('#ratings-data').textContent = JSON.stringify(state).replace(/</g,'\\u003c');
    clone.querySelector('#rating-reviewer').setAttribute('value',state.reviewer);
    for (const panel of clone.querySelectorAll('[data-rating]')) {
      const row = state.ratings[panel.dataset.rating] || {};
      for (const field of panel.querySelectorAll('select,input,textarea')) {
        if (field.tagName === 'SELECT') for (const option of field.options) option.toggleAttribute('selected',option.value === (row[field.name] || ''));
        else if (field.type === 'checkbox') field.toggleAttribute('checked',row[field.name] === true);
        else if (field.tagName === 'TEXTAREA') field.textContent = row[field.name] || '';
      }
    }
    const url = URL.createObjectURL(new Blob(['<!doctype html>\n',clone.outerHTML],{type:'text/html;charset=utf-8'}));
    const link = document.createElement('a');
    const scenarios = document.querySelectorAll('section[id^="O"]');
    link.download = 'StyleLink-' + (scenarios.length === 1 ? scenarios[0].id : 'all') + '-ratings.html';
    link.href = url; link.click(); setTimeout(() => URL.revokeObjectURL(url),1000);
  });
  document.getElementById('rating-import').addEventListener('change', async event => {
    let imported = 0;
    for (const file of event.target.files) {
      try {
        const doc = new DOMParser().parseFromString(await file.text(),'text/html');
        const stored = doc.getElementById('ratings-data');
        if (stored && merge(JSON.parse(stored.textContent))) imported++;
      } catch (_) {}
    }
    display(); save(); status.textContent = imported ? `Загружено файлов с оценками: ${imported}.` : 'Подходящие оценки не найдены.';
    event.target.value = '';
  });
})();
</script>'''
