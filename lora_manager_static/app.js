// LoRA Manager page. Plain DOM, no build step. Server data is only ever set
// through textContent / attributes, never parsed as HTML.
(() => {
  'use strict';

  // Shared class recipes (Tailwind classes; the theme holds the only values).
  const C = {
    input: 'w-full min-w-0 bg-background border border-border rounded px-3 py-2 text-base text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring',
    btn: 'inline-flex items-center justify-center gap-2 rounded-full px-4 py-2 text-base font-medium min-h-control shrink-0 disabled:opacity-60',
    primary: 'bg-primary text-on-primary',
    ghost: 'border border-border-strong text-foreground hover:bg-surface-raised',
    card: 'bg-surface border border-border rounded-lg',
    chip: 'inline-flex items-center rounded-full border border-border px-2 text-xs text-muted-foreground',
    link: 'text-brand hover:underline',
  };

  const $ = (id) => document.getElementById(id);
  function h(tag, attrs, ...kids) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? '' : value);
    }
    for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) node.append(kid);
    return node;
  }

  async function api(method, path, body) {
    const init = { method, headers: {} };
    if (body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, init);
    } catch {
      throw new Error('The pod did not answer. Is it still running?');
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
  }

  function bytes(n) {
    if (!n && n !== 0) return '';
    if (n >= 1e9) return `${(n / 1e9).toFixed(1)} GB`;
    if (n >= 1e6) return `${Math.round(n / 1e6)} MB`;
    return `${Math.max(1, Math.round(n / 1e3))} KB`;
  }
  function ago(iso) {
    const days = Math.floor((Date.now() - new Date(iso).getTime()) / 864e5);
    if (!Number.isFinite(days)) return '';
    if (days < 1) return 'today';
    if (days < 2) return 'yesterday';
    if (days < 60) return `${days} days ago`;
    return new Date(iso).toLocaleDateString();
  }
  const compact = (n) => (n >= 1000 ? `${(n / 1000).toFixed(n >= 1e4 ? 0 : 1)}k` : String(n));

  const state = {
    status: null, resolved: null, choice: null, jobs: [], library: null,
    tab: location.hash === '#library' ? 'library' : 'download', search: '', base: '',
    confirmDelete: null,
  };

  // ---------------------------------------------------------------- tabs
  function showTab(tab) {
    state.tab = tab;
    history.replaceState(null, '', tab === 'library' ? '#library' : '#');
    for (const name of ['download', 'library']) {
      const active = name === tab;
      $(`tab-${name}`).className = `pb-3 border-b-2 ${active ? 'border-brand text-foreground font-medium' : 'border-transparent text-muted-foreground hover:text-foreground'}`;
      $(`tab-${name}`).setAttribute('aria-selected', String(active));
      $(`panel-${name}`).classList.toggle('hidden', !active);
    }
    if (tab === 'library') loadLibrary();
  }
  document.querySelectorAll('[data-tab]').forEach((button) =>
    button.addEventListener('click', () => showTab(button.dataset.tab)));

  // ---------------------------------------------------------------- token
  function renderToken() {
    const area = $('token-area');
    const source = state.status?.token;
    if (!source) return area.replaceChildren();
    if (source !== 'none') {
      area.replaceChildren(h('div', { class: 'flex flex-wrap items-center gap-2 text-sm text-muted-foreground' },
        h('span', { class: 'w-2 h-2 rounded-full bg-success', 'aria-hidden': 'true' }),
        source === 'env'
          ? ['CivitAI token set from ', h('code', { class: 'font-mono text-foreground', text: 'CIVITAI_TOKEN' })]
          : ['CivitAI token set for this session',
             h('button', { type: 'button', class: `${C.link} ml-2`, text: 'Forget it', onclick: () => saveToken('') })]));
      return;
    }
    const input = h('input', { class: C.input, type: 'password', placeholder: 'Paste your CivitAI API token', 'aria-label': 'CivitAI API token', autocomplete: 'off' });
    const error = h('p', { class: 'text-sm text-destructive hidden', role: 'alert' });
    const form = h('form', { class: 'flex gap-2', onsubmit: async (event) => {
      event.preventDefault();
      if (!input.value.trim()) return;
      try { await saveToken(input.value); } catch (e) { error.textContent = e.message; error.classList.remove('hidden'); }
    } }, input, h('button', { type: 'submit', class: `${C.btn} ${C.ghost}`, text: 'Use token' }));
    area.replaceChildren(h('div', { class: `${C.card} p-4 flex flex-col gap-3` },
      h('div', { class: 'flex items-start gap-3' },
        h('span', { class: 'w-2 h-2 rounded-full bg-destructive mt-2 shrink-0', 'aria-hidden': 'true' }),
        h('div', { class: 'flex flex-col gap-1' },
          h('span', { class: 'font-medium', text: 'CivitAI downloads need an API token' }),
          h('span', { class: 'text-sm text-muted-foreground' },
            'Best: add ', h('code', { class: 'font-mono text-foreground', text: 'CIVITAI_TOKEN' }),
            " to the template's environment variables before you deploy. Or paste one below for this session only. It stays in the pod's memory and is never written to disk."))),
      form, error,
      h('a', { class: `text-sm ${C.link}`, href: 'https://civitai.com/user/account', target: '_blank', rel: 'noopener', text: 'Get a token from CivitAI account settings ↗' })));
  }
  async function saveToken(token) {
    state.status = await api('POST', '/api/token', { token });
    renderToken();
  }

  // ---------------------------------------------------------------- resolve
  function setLinkError(message) {
    $('link-error').textContent = message || '';
    $('link-error').classList.toggle('hidden', !message);
  }
  function setBusy(busy) {
    $('link-submit').disabled = busy;
    $('link-submit').textContent = busy ? 'Checking…' : 'Download';
  }

  $('link-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const link = $('link').value.trim();
    if (!link) return setLinkError('Paste a link first.');
    setLinkError('');
    state.resolved = null; renderResolved();
    setBusy(true);
    try {
      const result = await api('POST', '/api/resolve', { link });
      if (result.kind === 'civitai' && result.autoStart) {
        const version = result.versions.find((v) => v.id === result.selectedVersionId);
        await start({ kind: 'civitai', modelId: result.model.id, versionId: version.id,
          files: version.files.filter((f) => result.selectedFileIds.includes(f.id)) });
      } else {
        state.resolved = result;
        state.choice = result.kind === 'civitai'
          ? { versionId: result.selectedVersionId, files: new Set(result.selectedFileIds) }
          : { filename: result.filename };
        renderResolved();
      }
    } catch (e) {
      setLinkError(e.message);
    } finally {
      setBusy(false);
    }
  });

  async function start(request) {
    await api('POST', '/api/downloads', request);
    $('link').value = '';
    state.resolved = null;
    renderResolved();
    pollJobs();
  }

  function cancelResolved() { state.resolved = null; renderResolved(); $('link').focus(); }

  function thumb(src, classes) {
    const box = h('div', { class: `${classes} bg-surface-raised overflow-hidden shrink-0` });
    if (src) {
      const img = h('img', { src, alt: '', loading: 'lazy', class: 'w-full h-full object-cover', referrerpolicy: 'no-referrer' });
      img.addEventListener('error', () => img.remove());
      box.append(img);
    }
    return box;
  }

  function renderResolved() {
    const area = $('resolved');
    const result = state.resolved;
    $('link-hint').classList.toggle('hidden', Boolean(result));
    if (!result) return area.replaceChildren();
    area.replaceChildren(result.kind === 'civitai' ? civitaiPicker(result) : directConfirm(result));
  }

  // Same order as the server's preferred_file: CivitAI's primary, then safetensors, then first.
  function preferredFile(files) {
    return files.find((f) => f.primary) || files.find((f) => f.format === 'SafeTensor') || files[0];
  }

  function civitaiPicker(result) {
    const choice = state.choice;
    const version = result.versions.find((v) => v.id === choice.versionId) || result.versions[0];
    const chosen = version.files.filter((f) => choice.files.has(f.id));
    const total = chosen.reduce((sum, f) => sum + (f.sizeBytes || 0), 0);
    const error = h('p', { class: 'text-sm text-destructive hidden', role: 'alert' });

    const versionControl = result.versions.length > 1
      ? h('select', { class: C.input, 'aria-label': 'Version', onchange: (event) => {
          const next = result.versions.find((v) => String(v.id) === event.target.value);
          const fresh = next.files.filter((f) => !f.downloaded);
          state.choice = { versionId: next.id, files: new Set([preferredFile(fresh.length ? fresh : next.files).id]) };
          renderResolved();
        } }, result.versions.map((v, i) => h('option', { value: String(v.id), selected: v.id === version.id,
          text: [v.name, i === 0 ? 'latest' : null, v.baseModel, v.publishedAt ? ago(v.publishedAt) : null].filter(Boolean).join(' · ') })))
      : h('div', { class: 'text-base', text: [version.name, version.baseModel].filter(Boolean).join(' · ') });

    const fileRows = version.files.map((file) => {
      const on = choice.files.has(file.id);
      const box = h('input', { type: 'checkbox', checked: on, class: 'w-4 h-4 shrink-0 accent-brand', onchange: () => {
        if (choice.files.has(file.id)) choice.files.delete(file.id); else choice.files.add(file.id);
        renderResolved();
      } });
      const pickle = file.format && file.format !== 'SafeTensor';
      const details = [file.sizeBytes ? bytes(file.sizeBytes) : null, file.format, file.fp, file.size,
        file.primary && version.files.length > 1 ? 'recommended' : null].filter(Boolean).join(' · ');
      return h('label', { class: `flex items-center gap-3 p-3 rounded border cursor-pointer ${on ? 'border-brand bg-brand/10' : 'border-border hover:bg-surface-raised'}` },
        box,
        h('div', { class: 'flex flex-col min-w-0 flex-1' },
          h('span', { class: 'font-mono text-sm truncate', text: file.name, title: file.name }),
          h('span', { class: 'text-xs text-muted-foreground', text: details }),
          pickle ? h('span', { class: 'text-xs text-destructive', text: 'Pickle format: can run code when loaded. Prefer the .safetensors file.' }) : null),
        file.downloaded ? h('span', { class: `${C.chip} shrink-0`, text: 'Downloaded' }) : null);
    });

    const many = version.files.length > 1;
    const download = h('button', { type: 'button', class: `${C.btn} ${C.primary}`, disabled: chosen.length === 0,
      text: chosen.length > 1 ? `Download ${chosen.length} files` : 'Download',
      onclick: async () => {
        download.disabled = true;
        try { await start({ kind: 'civitai', modelId: result.model.id, versionId: version.id, files: chosen }); }
        catch (e) { error.textContent = e.message; error.classList.remove('hidden'); download.disabled = false; }
      } });

    return h('div', { class: `${C.card} flex flex-col` },
      h('div', { class: 'p-4 flex gap-4 border-b border-border' },
        thumb(version.preview, 'w-16 aspect-thumb rounded'),
        h('div', { class: 'flex flex-col gap-1 min-w-0' },
          h('a', { class: 'font-semibold text-lg truncate hover:underline', href: `https://civitai.com/models/${result.model.id}?modelVersionId=${version.id}`, target: '_blank', rel: 'noopener', text: result.model.name }),
          h('span', { class: 'text-sm text-muted-foreground', text: [result.model.creator ? `by ${result.model.creator}` : null, result.model.type === 'LORA' ? 'LoRA' : result.model.type].filter(Boolean).join(' · ') }),
          h('div', { class: 'flex flex-wrap gap-2 pt-1' },
            version.baseModel ? h('span', { class: C.chip, text: version.baseModel }) : null,
            result.model.downloads ? h('span', { class: C.chip, text: `${compact(result.model.downloads)} downloads` }) : null))),
      h('div', { class: 'p-4 flex flex-col gap-4' },
        h('div', { class: 'flex flex-col gap-2' }, h('span', { class: 'text-sm text-muted-foreground', text: 'Version' }), versionControl),
        h('div', { class: 'flex flex-col gap-2' },
          h('span', { class: 'text-sm text-muted-foreground', text: many ? `This version has ${version.files.length} files. Pick which to download.` : 'File' }),
          fileRows),
        error,
        h('div', { class: 'flex flex-wrap items-center gap-3' },
          h('span', { class: 'text-sm text-muted-foreground whitespace-nowrap', text: total ? `${bytes(total)} total` : '' }),
          h('button', { type: 'button', class: `${C.btn} ${C.ghost} ml-auto`, text: 'Cancel', onclick: cancelResolved }),
          download)));
  }

  function directConfirm(result) {
    const nameInput = h('input', { id: 'fname', class: `${C.input} font-mono`, value: state.choice.filename,
      oninput: (event) => { state.choice.filename = event.target.value; } });
    const error = h('p', { class: 'text-sm text-destructive hidden', role: 'alert' });
    const label = result.source === 'huggingface' ? 'Hugging Face' : 'Direct link';
    const facts = [result.sizeBytes ? bytes(result.sizeBytes) : 'size unknown', `safetensors header OK · ${result.tensors} tensors`].join(' · ');
    const download = h('button', { type: 'submit', class: `${C.btn} ${C.primary}`, text: 'Download' });
    return h('form', { class: `${C.card} p-4 flex flex-col gap-4`, onsubmit: async (event) => {
        event.preventDefault();
        download.disabled = true;
        try { await start({ kind: 'direct', url: result.url, filename: state.choice.filename, sizeBytes: result.sizeBytes }); }
        catch (e) { error.textContent = e.message; error.classList.remove('hidden'); download.disabled = false; }
      } },
      h('div', { class: 'flex items-center gap-3' },
        h('div', { class: 'w-12 h-12 rounded bg-surface-raised grid place-items-center text-muted-foreground font-mono text-sm shrink-0', text: result.source === 'huggingface' ? 'HF' : '.st', 'aria-hidden': 'true' }),
        h('div', { class: 'flex flex-col min-w-0' },
          h('span', { class: 'font-medium truncate', text: `${label} · ${result.host}` }),
          h('span', { class: 'text-sm text-muted-foreground', text: facts }))),
      h('div', { class: 'flex flex-col gap-2' }, h('label', { class: 'text-sm text-muted-foreground', for: 'fname', text: 'Save as' }), nameInput),
      result.looksLikeLora ? null : h('p', { class: 'text-sm text-destructive', text: "This file doesn't look like a LoRA (no LoRA weight names inside). It will still be saved to the LoRA folder." }),
      result.exists ? h('p', { class: 'text-sm text-muted-foreground', text: 'A file with this name already exists. If it is identical it is kept; otherwise the new one gets a numbered name.' }) : null,
      h('p', { class: 'text-sm text-muted-foreground', text: 'No checksum is published for this link, so the whole file is checked for a valid safetensors layout instead.' }),
      error,
      h('div', { class: 'flex gap-3 justify-end' },
        h('button', { type: 'button', class: `${C.btn} ${C.ghost}`, text: 'Cancel', onclick: cancelResolved }),
        download));
  }

  // ---------------------------------------------------------------- jobs
  let jobsTimer = null;
  let lastDone = 0;
  async function pollJobs() {
    clearTimeout(jobsTimer);
    try {
      state.jobs = (await api('GET', '/api/downloads')).jobs;
      renderJobs();
      const done = state.jobs.filter((j) => j.status === 'done').length;
      if (done !== lastDone) { lastDone = done; loadLibrary(); }
    } catch { /* keep polling; the pod may be restarting */ }
    const active = state.jobs.some((j) => j.status === 'queued' || j.status === 'running');
    jobsTimer = setTimeout(pollJobs, active ? 1000 : 5000);
  }

  function renderJobs() {
    const area = $('jobs');
    if (!state.jobs.length) return area.replaceChildren();
    const rows = state.jobs.map((job) => {
      const name = h('span', { class: `font-mono text-sm truncate flex-1 ${job.status === 'queued' ? 'text-muted-foreground' : ''}`, text: job.filename, title: job.filename });
      if (job.status === 'running') {
        const pct = job.bytes_total ? Math.min(100, Math.floor((100 * job.bytes_done) / job.bytes_total)) : null;
        const speed = job.speed > 0 ? `${bytes(job.speed)}/s` : '';
        return h('div', { class: `${C.card} p-4 flex flex-col gap-2` },
          h('div', { class: 'flex items-center gap-3 min-w-0' }, name,
            h('span', { class: 'text-sm text-muted-foreground shrink-0', text: [pct === null ? 'Starting…' : `${pct}%`, speed].filter(Boolean).join(' · ') })),
          h('div', { class: 'h-1 rounded-full bg-surface-raised overflow-hidden' },
            (() => {
              // Set through CSSOM: the Content-Security-Policy blocks style attributes.
              const bar = h('div', { class: 'h-full bg-brand transition-all' });
              bar.style.width = `${pct || 0}%`;
              return bar;
            })()));
      }
      if (job.status === 'failed') {
        return h('div', { class: `${C.card} p-4 flex flex-col gap-1 min-w-0` },
          h('div', { class: 'flex items-center gap-3 min-w-0' }, name, h('span', { class: 'text-sm text-destructive shrink-0', text: 'Failed' })),
          h('span', { class: 'text-xs text-muted-foreground' }, `${job.error || 'Unknown error.'} `,
            h('button', { type: 'button', class: C.link, text: 'Retry', onclick: async () => { await api('POST', `/api/downloads/${job.id}/retry`, {}); pollJobs(); } })));
      }
      const right = job.status === 'done'
        ? h('span', { class: 'text-sm text-success shrink-0', text: '✓ Ready' })
        : h('span', { class: 'text-sm text-muted-foreground shrink-0', text: 'Queued' });
      return h('div', { class: `${C.card} p-4 flex flex-col gap-1 min-w-0` },
        h('div', { class: 'flex items-center gap-3 min-w-0' }, name, right),
        job.note ? h('span', { class: 'text-xs text-muted-foreground', text: job.note }) : null);
    });
    const anyDone = state.jobs.some((j) => j.status === 'done');
    area.replaceChildren(
      h('span', { class: 'text-sm text-muted-foreground', text: 'Downloads' }),
      ...rows,
      anyDone ? h('p', { class: 'text-xs text-muted-foreground', text: 'In ComfyUI, press R (refresh) to see new LoRAs in the loader list.' }) : null);
  }

  // ---------------------------------------------------------------- library
  let libraryTimer = null;
  async function loadLibrary() {
    clearTimeout(libraryTimer);
    try {
      state.library = await api('GET', '/api/loras');
      $('lora-count').textContent = String(state.library.count);
      renderLibrary();
    } catch (e) {
      if (!state.library) $('grid').replaceChildren(h('p', { class: 'col-span-full text-sm text-destructive', text: e.message }));
    }
    const pending = state.library?.items.some((i) => i.pending);
    if (pending || state.tab === 'library') libraryTimer = setTimeout(loadLibrary, pending ? 2000 : 15000);
  }

  function title(item) {
    if (item.civitai) {
      // Several files from one version (variants): add the file name so they differ.
      const twins = state.library.items.filter((i) => i.civitai?.versionId === item.civitai.versionId).length;
      const stem = item.filename.replace(/\.(safetensors|pt|ckpt)$/i, '');
      const sub = twins > 1 ? `${item.civitai.versionName} · ${stem}` : (item.civitai.versionName || item.filename);
      return { name: item.civitai.modelName || item.filename, sub };
    }
    return { name: item.filename.replace(/\.(safetensors|pt|ckpt)$/i, ''), sub: item.filename };
  }

  function libraryCard(item) {
    const t = title(item);
    const info = item.civitai;
    const tile = item.source === 'huggingface' ? 'HF' : (t.name.match(/[A-Za-z0-9]/)?.[0] || '?').toUpperCase();
    const media = info?.preview
      ? (() => {
          const box = h('div', { class: 'aspect-thumb bg-surface-raised overflow-hidden' });
          const img = h('img', { src: info.preview, alt: '', loading: 'lazy', class: 'w-full h-full object-cover', referrerpolicy: 'no-referrer' });
          img.addEventListener('error', () => img.replaceWith(h('div', { class: 'w-full h-full grid place-items-center text-xl font-semibold text-muted-foreground', text: tile })));
          box.append(img);
          return box;
        })()
      : h('div', { class: 'aspect-thumb bg-surface-raised grid place-items-center' },
          h('span', { class: 'text-xl font-semibold text-muted-foreground', text: tile }));

    let words = null;
    if (info?.trainedWords?.length) {
      const text = info.trainedWords.join(', ');
      words = h('button', { type: 'button', class: 'text-left text-xs font-mono text-brand truncate hover:underline', title: 'Copy trigger words', text: `⧉ ${text}`,
        onclick: async (event) => {
          const button = event.currentTarget;
          try { await navigator.clipboard.writeText(text); button.textContent = '✓ Copied'; }
          catch { button.textContent = text; }
          setTimeout(() => { button.textContent = `⧉ ${text}`; }, 1500);
        } });
    } else {
      const where = item.pending ? 'Looking up on CivitAI…'
        : item.lookupError ? "Couldn't reach CivitAI, will retry"
        : item.source === 'civitai' ? 'CivitAI · no trigger words'
        : item.source === 'huggingface' ? 'Hugging Face · no trigger words'
        : item.host ? `${item.host} · no trigger words` : 'Not on CivitAI';
      words = h('span', { class: 'text-xs text-muted-foreground truncate', text: where });
    }

    const confirming = state.confirmDelete === item.path;
    const actions = confirming
      ? h('div', { class: 'flex flex-wrap items-center gap-2 pt-1 border-t border-border' },
          h('span', { class: 'text-xs text-muted-foreground flex-1', text: 'Delete this file?' }),
          h('button', { type: 'button', class: 'text-xs text-muted-foreground hover:text-foreground', text: 'Cancel', onclick: () => { state.confirmDelete = null; renderLibrary(); } }),
          h('button', { type: 'button', class: 'text-xs font-medium text-destructive', text: 'Delete', onclick: async (event) => {
            event.currentTarget.disabled = true;
            try { await api('DELETE', `/api/loras?path=${encodeURIComponent(item.path)}`, {}); }
            catch (e) { alert(e.message); }
            state.confirmDelete = null; loadLibrary();
          } }))
      : h('div', { class: 'flex items-center gap-3 pt-1 border-t border-border' },
          info ? h('a', { class: 'text-xs text-muted-foreground hover:text-foreground', href: `https://civitai.com/models/${info.modelId}?modelVersionId=${info.versionId}`, target: '_blank', rel: 'noopener', text: 'CivitAI ↗' }) : null,
          h('button', { type: 'button', class: 'ml-auto text-xs text-muted-foreground hover:text-destructive', text: 'Delete', onclick: () => { state.confirmDelete = item.path; renderLibrary(); } }));

    return h('article', { class: `${C.card} overflow-hidden flex flex-col` }, media,
      h('div', { class: 'p-3 flex flex-col gap-2 min-w-0 flex-1' },
        h('div', { class: 'flex flex-col min-w-0' },
          h('span', { class: 'font-medium truncate', text: t.name, title: t.name }),
          h('span', { class: 'text-xs text-muted-foreground truncate', text: t.sub, title: item.path })),
        h('div', { class: 'flex flex-wrap gap-1' },
          info?.baseModel ? h('span', { class: C.chip, text: info.baseModel }) : null,
          h('span', { class: C.chip, text: bytes(item.size) })),
        words,
        h('div', { class: 'flex-1' }),
        actions));
  }

  function renderLibrary() {
    const lib = state.library;
    if (!lib) return;
    const bases = [...new Set(lib.items.map((i) => i.civitai?.baseModel).filter(Boolean))].sort();
    const select = $('base-filter');
    const current = state.base;
    select.replaceChildren(h('option', { value: '', text: 'All base models' }),
      bases.map((b) => h('option', { value: b, text: b, selected: b === current })));
    if (current && !bases.includes(current)) state.base = '';

    const query = state.search.trim().toLowerCase();
    const items = lib.items.filter((item) => {
      if (state.base && item.civitai?.baseModel !== state.base) return false;
      if (!query) return true;
      const hay = [item.filename, item.civitai?.modelName, item.civitai?.versionName, ...(item.civitai?.trainedWords || [])].join(' ').toLowerCase();
      return hay.includes(query);
    });
    $('library-summary').textContent = `${lib.count} LoRA${lib.count === 1 ? '' : 's'} · ${bytes(lib.bytes) || '0 MB'}`;

    const grid = $('grid');
    if (!lib.count) {
      return grid.replaceChildren(h('div', { class: `${C.card} col-span-full p-8 flex flex-col items-center gap-3 text-center` },
        h('span', { class: 'font-medium', text: 'No LoRAs yet' }),
        h('span', { class: 'text-sm text-muted-foreground', text: 'Download one from the Download tab, or set CIVITAI_LORAS on the template to fetch them at boot.' }),
        h('button', { type: 'button', class: `${C.btn} ${C.ghost}`, text: 'Go to Download', onclick: () => showTab('download') })));
    }
    if (!items.length) return grid.replaceChildren(h('p', { class: 'col-span-full text-sm text-muted-foreground', text: 'No LoRAs match this search.' }));
    grid.replaceChildren(...items.map(libraryCard));
  }
  $('search').addEventListener('input', (event) => { state.search = event.target.value; renderLibrary(); });
  $('base-filter').addEventListener('change', (event) => { state.base = event.target.value; renderLibrary(); });

  // ---------------------------------------------------------------- boot
  function comfyUrl(configured) {
    if (configured) return configured;
    const host = location.hostname.replace(/-\d+\.proxy\.runpod\.net$/, '-8188.proxy.runpod.net');
    return host !== location.hostname ? `${location.protocol}//${host}/` : `${location.protocol}//${location.hostname}:8188/`;
  }
  // The logo comes from hearmemanai.com; if the site is unreachable the
  // wordmark text stands alone instead of a broken image.
  $('brand-logo').addEventListener('error', (event) => event.currentTarget.remove());

  async function boot() {
    showTab(state.tab);
    try {
      state.status = await api('GET', '/api/status');
      $('loras-dir').textContent = `LoRAs folder: ${state.status.lorasDir}`;
      $('comfy-link').href = comfyUrl(state.status.comfyUrl);
      renderToken();
    } catch (e) { setLinkError(e.message); }
    pollJobs();
    loadLibrary();
  }
  boot();
})();
