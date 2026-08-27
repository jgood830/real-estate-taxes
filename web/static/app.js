'use strict';

const $ = (id) => document.getElementById(id);
const state = { counties: [], county: null, file: null, job: null, meta: null,
                rows: [], edits: new Map(), poll: null };

// ------------------------------------------------------------- set up ---

async function loadCounties() {
  const res = await fetch('/api/counties');
  state.counties = await res.json();
  for (const c of state.counties) {
    const opt = document.createElement('option');
    opt.value = c.key;
    opt.textContent = c.name;
    $('county').append(opt);
  }
}

$('county').addEventListener('change', (e) => {
  state.county = state.counties.find((c) => c.key === e.target.value) || null;
  const detail = $('county-detail');
  if (!state.county) {
    $('county-blurb').textContent = '';
    detail.hidden = true;
  } else {
    $('county-blurb').textContent = state.county.blurb;
    $('county-cols').textContent = state.county.columns.join('  ·  ');
    $('county-notes').replaceChildren(...state.county.notes.map((n) => {
      const li = document.createElement('li');
      li.textContent = n;
      return li;
    }));
    detail.hidden = false;
  }
  refreshRun();
});

// ---- file picking, by click or drag ----
const drop = $('drop');
drop.addEventListener('click', () => $('file').click());
drop.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('file').click(); }
});
['dragenter', 'dragover'].forEach((ev) =>
  drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach((ev) =>
  drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('over'); }));
drop.addEventListener('drop', (e) => chooseFile(e.dataTransfer.files[0]));
$('file').addEventListener('change', (e) => chooseFile(e.target.files[0]));

function chooseFile(f) {
  if (!f) return;
  if (!/\.pdf$/i.test(f.name)) { showError('That file is not a PDF.'); return; }
  state.file = f;
  const mb = (f.size / 1024 / 1024).toFixed(1);
  $('file-chosen').textContent = `${f.name} — ${mb} MB`;
  $('file-chosen').hidden = false;
  showError('');
  refreshRun();
}

function refreshRun() { $('run').disabled = !(state.county && state.file); }

function showError(msg) {
  $('setup-error').textContent = msg;
  $('setup-error').hidden = !msg;
}

// -------------------------------------------------------------- run ---

$('run').addEventListener('click', async () => {
  const body = new FormData();
  body.append('county', state.county.key);
  body.append('file', state.file);
  body.append('dpi', $('dpi').value);
  body.append('rescan', $('rescan').checked);
  body.append('page_limit', $('page-limit').value || 0);
  body.append('drop_duplicates', $('dedupe').checked);
  body.append('include_extra_cols', $('extra-cols').checked);
  body.append('report_title', $('title').value);

  $('run').disabled = true;
  showError('');
  let res;
  try {
    res = await fetch('/api/jobs', { method: 'POST', body });
  } catch {
    showError('Could not reach the server.');
    refreshRun();
    return;
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    showError(err.detail || 'The upload was refused.');
    refreshRun();
    return;
  }
  state.job = (await res.json()).job;
  $('setup').hidden = true;
  $('progress').hidden = false;
  $('prog-file').textContent = state.file.name;
  poll();
});

$('cancel').addEventListener('click', async () => {
  $('cancel').disabled = true;
  await fetch(`/api/jobs/${state.job}/cancel`, { method: 'POST' });
});

function poll() {
  clearInterval(state.poll);
  state.poll = setInterval(tick, 1200);
  tick();
}

async function tick() {
  let job;
  try {
    job = await (await fetch(`/api/jobs/${state.job}`)).json();
  } catch { return; }

  $('bar-fill').style.width = `${job.percent}%`;
  $('prog-msg').textContent = job.message || 'Starting…';

  if (job.status === 'done') {
    clearInterval(state.poll);
    const full = await (await fetch(`/api/jobs/${state.job}?rows=true`)).json();
    showResults(full);
  } else if (job.status === 'error' || job.status === 'cancelled') {
    clearInterval(state.poll);
    $('progress').hidden = true;
    $('failed').hidden = false;
    $('fail-msg').textContent = job.status === 'cancelled'
      ? 'The run was cancelled and the upload deleted.'
      : (job.error || 'Something went wrong reading that file.');
  }
}

// ---------------------------------------------------------- results ---

const money = (v) => v == null || v === '' ? '' :
  Number(v).toLocaleString('en-US', { minimumFractionDigits: 2,
                                      maximumFractionDigits: 2 });

function showResults(job) {
  state.meta = job;
  state.rows = job.rows || [];
  state.edits.clear();
  $('progress').hidden = true;
  $('results').hidden = false;

  const s = job.summary;
  $('res-sub').textContent =
    `${job.county} · ${job.filename} · ${s.pages_read} of ${s.page_count} page(s) read`;

  const stats = [
    ['Bills', s.bills],
    ['Needs review', s.flagged],
    [s.total_label, '$' + money(s.total)],
  ];
  if (s.duplicates_dropped) stats.push(['Duplicates collapsed', s.duplicates_dropped]);
  $('stats').replaceChildren(...stats.map(([k, v], i) => {
    const d = document.createElement('div');
    d.className = 'stat' + (i === 1 && s.flagged ? ' flagged' : '');
    d.innerHTML = `<div class="k"></div><div class="v"></div>`;
    d.querySelector('.k').textContent = k;
    d.querySelector('.v').textContent = v;
    return d;
  }));

  $('scan-notes').replaceChildren(...(s.scan_notes || []).map((n) => {
    const p = document.createElement('p');
    p.className = 'note';
    p.textContent = n;
    return p;
  }));

  $('review-intro').hidden = !s.flagged;
  $('flag-count').textContent = s.flagged
    ? `${s.flagged} of ${s.bills} row(s) need a look.` : '';

  drawTable();
  drawLog(job.log || []);
  setDownloads();
}

function isFlagged(r) {
  const n = (r['Review Notes'] || '').trim();
  if (!n || n === 'verified' || n === 'manually corrected') return false;
  // Some notes record a repair that succeeded rather than a problem left open.
  return !n.split(';').map((p) => p.trim()).filter(Boolean).every((p) =>
    /^(re-read at|derived value used|stub value used|table value used|cell value used)/.test(p) ||
    /(- derived value used|- stub value used|- table value used|- cell value used|- batch value used)$/.test(p));
}

function drawTable() {
  const meta = state.meta;
  const cols = meta.columns.filter((c) => c !== 'Review Notes');
  const editable = new Set(meta.editable);
  const formats = meta.formats || {};
  const numeric = new Set(Object.keys(formats));
  const idCols = new Set(meta.formats_text || []);

  const head = document.createElement('tr');
  for (const c of cols) {
    const th = document.createElement('th');
    th.textContent = meta.headers[c] || c;
    head.append(th);
  }
  $('rows-table').tHead.replaceChildren(head);

  // Rows needing review come first: they are the ones a person has to act on.
  let rows = [...state.rows];
  if ($('only-flagged').checked) rows = rows.filter(isFlagged);
  rows.sort((a, b) => (isFlagged(b) ? 1 : 0) - (isFlagged(a) ? 1 : 0));

  const body = document.createDocumentFragment();
  for (const r of rows) {
    const tr = document.createElement('tr');
    if (isFlagged(r)) tr.className = 'flag';
    for (const c of cols) {
      const td = document.createElement('td');
      const cell = document.createElement('div');
      cell.className = 'cell';
      const val = r[c];
      if (numeric.has(c)) td.className = 'numeric';
      else if (idCols.has(c)) td.className = 'id';

      cell.textContent = numeric.has(c) ? fmtNumber(val, formats[c])
                                        : (val == null ? '' : String(val));

      if (editable.has(c)) {
        cell.contentEditable = 'true';
        cell.spellcheck = false;
        cell.dataset.row = r._row;
        cell.dataset.col = c;
        cell.addEventListener('input', onEdit);
        cell.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') { e.preventDefault(); cell.blur(); }
        });
      }
      td.append(cell);
      tr.append(td);
    }
    body.append(tr);

    // The reason a row is flagged is the point of this table, so it goes directly under
    // the row rather than in a column you have to scroll sideways to reach.
    const note = (r['Review Notes'] || '').trim();
    if (note) {
      const nr = document.createElement('tr');
      nr.className = isFlagged(r) ? 'note-row flag' : 'note-row';
      const td = document.createElement('td');
      td.colSpan = cols.length;
      const cell = document.createElement('div');
      cell.className = 'cell note-text';
      cell.textContent = note;
      td.append(cell);
      nr.append(td);
      body.append(nr);
    }
  }
  $('rows-table').tBodies[0].replaceChildren(body);
}

function fmtNumber(v, kind) {
  if (v == null || v === '') return '';
  const digits = kind === 'money' ? 2 : 0;
  return Number(v).toLocaleString('en-US', { minimumFractionDigits: digits,
                                             maximumFractionDigits: digits });
}

function onEdit(e) {
  const cell = e.target;
  const row = Number(cell.dataset.row);
  const col = cell.dataset.col;
  if (!state.edits.has(row)) state.edits.set(row, {});
  state.edits.get(row)[col] = cell.textContent.trim();
  cell.parentElement.classList.add('dirty');
  $('save-edits').disabled = false;
  $('edit-state').textContent = `${state.edits.size} row(s) edited, not yet saved`;
}

$('only-flagged').addEventListener('change', drawTable);

$('save-edits').addEventListener('click', async () => {
  const corrections = [...state.edits.entries()].map(([row, fields]) => ({ row, fields }));
  $('save-edits').disabled = true;
  $('edit-state').textContent = 'Saving…';
  const res = await fetch(`/api/jobs/${state.job}/corrections`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ corrections }),
  });
  if (!res.ok) {
    $('edit-state').textContent = 'Could not save those corrections.';
    $('save-edits').disabled = false;
    return;
  }
  const out = await res.json();
  state.rows = out.rows;
  state.edits.clear();
  drawTable();
  $('edit-state').textContent =
    `${out.changed} row(s) corrected - they are in the workbook now.`;
});

function drawLog(log) {
  const cols = ['Page', 'Status', 'OCR Confidence', 'Notes'];
  const head = document.createElement('tr');
  for (const c of cols) {
    const th = document.createElement('th');
    th.textContent = c;
    head.append(th);
  }
  $('log-table').tHead.replaceChildren(head);
  const body = document.createDocumentFragment();
  for (const r of log) {
    const tr = document.createElement('tr');
    for (const c of cols) {
      const td = document.createElement('td');
      const cell = document.createElement('div');
      cell.className = 'cell';
      cell.textContent = r[c] == null ? '' : String(r[c]);
      td.append(cell);
      tr.append(td);
    }
    body.append(tr);
  }
  $('log-table').tBodies[0].replaceChildren(body);
}

function setDownloads() {
  $('dl-xlsx').href = `/api/jobs/${state.job}/download?fmt=xlsx`;
  $('dl-csv').href = `/api/jobs/${state.job}/download?fmt=csv`;
}

// ----------------------------------------------------------- restart ---

for (const id of ['again', 'retry']) {
  $(id).addEventListener('click', () => {
    state.job = null; state.file = null; state.rows = []; state.edits.clear();
    $('file').value = '';
    $('file-chosen').hidden = true;
    $('results').hidden = true;
    $('failed').hidden = true;
    $('progress').hidden = true;
    $('cancel').disabled = false;
    $('bar-fill').style.width = '0%';
    $('edit-state').textContent = '';
    $('save-edits').disabled = true;
    $('only-flagged').checked = false;
    $('setup').hidden = false;
    refreshRun();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  });
}

loadCounties();
