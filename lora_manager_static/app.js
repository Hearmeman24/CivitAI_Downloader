// LoRA Manager page. Plain DOM, no build step. Server data is only ever set
// through textContent / attributes, never parsed as HTML.
(() => {
  'use strict';

  // Shared class recipes. Spacing follows ui/DESIGN.md: text stack gap-1, label
  // to control and inline items gap-2, groups and card lists gap-3, card
  // padding p-4, page and dialog sections gap-6.
  const C = {
    input: 'w-full min-w-0 bg-background border border-border rounded px-3 py-2 text-base text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring',
    btn: 'inline-flex items-center justify-center gap-2 rounded-full px-4 py-2 text-base font-medium min-h-control shrink-0 disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-ring',
    primary: 'bg-primary text-on-primary',
    ghost: 'border border-border-strong text-foreground hover:bg-surface-raised',
    danger: 'bg-destructive text-on-destructive',
    card: 'bg-surface border border-border rounded-lg',
    chip: 'inline-flex items-center rounded-full border border-border px-2 text-xs text-muted-foreground',
    link: 'text-brand hover:underline',
    iconButton: 'inline-flex items-center justify-center min-w-control min-h-control rounded-full text-muted-foreground hover:text-foreground hover:bg-surface-raised shrink-0 focus:outline-none focus-visible:ring-2 focus-visible:ring-ring',
    floating: 'fixed z-30 bg-surface-raised border border-border rounded-lg shadow-pop p-1 flex flex-col',
    option: 'flex items-center gap-3 w-full rounded px-3 py-2 min-h-control text-left text-sm cursor-pointer hover:bg-surface focus:bg-surface focus:outline-none',
    copyChip: 'inline-flex items-center gap-2 max-w-full rounded-full border border-border px-3 py-1 text-sm font-mono text-brand hover:bg-surface-raised focus:outline-none focus-visible:ring-2 focus-visible:ring-ring',
    prose: 'flex flex-col gap-3 text-sm text-muted-foreground break-words [&_a]:text-brand [&_a]:underline [&_strong]:text-foreground [&_b]:text-foreground [&_h3]:text-foreground [&_h3]:font-medium [&_ul]:list-disc [&_ul]:pl-6 [&_ol]:list-decimal [&_ol]:pl-6 [&_code]:font-mono [&_blockquote]:border-l-2 [&_blockquote]:border-border [&_blockquote]:pl-3',
  };

  const $ = (id) => document.getElementById(id);

  // ---------------------------------------------------------------- icons
  // Stroke icons, 24-unit grid, drawn in currentColor.
  const ICONS = {
    dots: ['M12 5.5v.01', 'M12 12v.01', 'M12 18.5v.01'],
    chevron: ['M6 9l6 6 6-6'],
    check: ['M5 12.5l4.5 4.5L19 7.5'],
    close: ['M6 6l12 12', 'M18 6L6 18'],
    external: ['M14 4h6v6', 'M20 4l-9 9', 'M19 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h5'],
    copy: ['M9 9h10v10H9z', 'M5 15V5h10'],
    trash: ['M4 7h16', 'M10 11v6', 'M14 11v6', 'M6 7l1 13h10l1-13', 'M9 7V4h6v3'],
    info: ['M12 16v-5', 'M12 8v.01', 'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0'],
  };
  function icon(name, size = 'w-4 h-4') {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', name === 'dots' ? '3' : '2');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('class', `${size} shrink-0`);
    for (const d of ICONS[name]) {
      const path = document.createElementNS(ns, 'path');
      path.setAttribute('d', d);
      svg.append(path);
    }
    return svg;
  }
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

  // ---------------------------------------------------------------- UI: floating panels
  // Menus and dropdowns render into <body> with fixed positioning, so cards
  // with overflow-hidden never clip them. One is open at a time.
  let activePopover = null;
  function openPopover(anchor, panel, { align = 'end', matchWidth = false, focus } = {}) {
    closePopover();
    document.body.append(panel);
    const place = () => {
      const r = anchor.getBoundingClientRect();
      if (matchWidth) panel.style.width = `${r.width}px`;
      const w = panel.offsetWidth;
      const ph = panel.offsetHeight;
      const left = Math.max(16, Math.min(align === 'end' ? r.right - w : r.left, innerWidth - w - 16));
      const below = r.bottom + 4 + ph <= innerHeight - 16 || r.top - 4 - ph < 16;
      panel.style.left = `${left}px`;
      panel.style.top = `${below ? r.bottom + 4 : r.top - 4 - ph}px`;
    };
    place();
    anchor.setAttribute('aria-expanded', 'true');
    const onDown = (e) => { if (!panel.contains(e.target) && !anchor.contains(e.target)) closePopover(); };
    const onKey = (e) => { if (e.key === 'Escape') { e.preventDefault(); closePopover(); anchor.focus(); } };
    const onScroll = (e) => { if (!panel.contains(e.target)) closePopover(); };
    document.addEventListener('pointerdown', onDown, true);
    document.addEventListener('keydown', onKey);
    addEventListener('scroll', onScroll, true);
    addEventListener('resize', closePopover);
    activePopover = {
      cleanup() {
        document.removeEventListener('pointerdown', onDown, true);
        document.removeEventListener('keydown', onKey);
        removeEventListener('scroll', onScroll, true);
        removeEventListener('resize', closePopover);
        panel.remove();
        anchor.setAttribute('aria-expanded', 'false');
      },
    };
    (focus || panel.querySelector('[tabindex="0"],button,[role=option]'))?.focus();
  }
  function closePopover() {
    const open = activePopover;
    activePopover = null;
    open?.cleanup();
    flushLibrary();
  }
  // Arrow keys move between items; Home/End jump.
  function rovingKeys(panel, selector) {
    panel.addEventListener('keydown', (e) => {
      const items = [...panel.querySelectorAll(selector)];
      const at = items.indexOf(document.activeElement);
      const go = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: items.length - 1 }[e.key];
      if (go === undefined || !items.length) return;
      e.preventDefault();
      items[(go + items.length) % items.length].focus();
    });
  }

  // ⋮ menu: items [{ label, icon, onSelect, danger, divider }]. Destructive last.
  function menu(label, items) {
    const button = h('button', { type: 'button', class: C.iconButton, 'aria-label': label, 'aria-haspopup': 'menu', 'aria-expanded': 'false' }, icon('dots'));
    button.addEventListener('click', () => {
      if (activePopover && button.getAttribute('aria-expanded') === 'true') return closePopover();
      const panel = h('div', { class: `${C.floating} min-w-menu`, role: 'menu', 'aria-label': label },
        items.filter(Boolean).map((item) => item.divider
          ? h('div', { class: 'h-px bg-border my-1', role: 'separator' })
          : h('button', { type: 'button', role: 'menuitem', tabindex: '-1',
              class: `${C.option} ${item.danger ? 'text-destructive' : 'text-foreground'}`,
              onclick: () => { closePopover(); item.onSelect(); } },
              item.icon ? icon(item.icon) : null, h('span', { class: 'flex-1', text: item.label }))));
      rovingKeys(panel, '[role=menuitem]');
      openPopover(button, panel, { align: 'end', focus: panel.querySelector('[role=menuitem]') });
    });
    return button;
  }

  // Custom dropdown. options: [{ value, label, detail, badges: [] }].
  function select({ label, options, value, onChange, wide = true }) {
    const current = options.find((o) => o.value === value) || options[0];
    const badge = (text) => h('span', { class: `${C.chip} shrink-0`, text });
    const button = h('button', { type: 'button', 'aria-haspopup': 'listbox', 'aria-expanded': 'false', 'aria-label': `${label}: ${current.label}`,
      class: `${wide ? 'w-full' : 'w-full sm:w-auto'} flex items-center gap-2 bg-background border border-border rounded px-3 py-2 min-h-control text-left hover:border-border-strong focus:outline-none focus:ring-2 focus:ring-ring` },
      h('span', { class: 'truncate', text: current.label }),
      current.detail ? h('span', { class: 'truncate text-sm text-muted-foreground', text: current.detail }) : null,
      ...(current.badges || []).map(badge),
      h('span', { class: 'flex-1' }),
      icon('chevron', 'w-4 h-4 text-muted-foreground'));
    button.addEventListener('click', () => {
      if (activePopover && button.getAttribute('aria-expanded') === 'true') return closePopover();
      const pick = (option) => { closePopover(); button.focus(); if (option.value !== value) onChange(option.value); };
      const panel = h('div', { class: `${C.floating} max-h-popover overflow-y-auto min-w-menu`, role: 'listbox', 'aria-label': label },
        options.map((option) => {
          const selected = option.value === current.value;
          const row = h('div', { role: 'option', tabindex: '-1', 'aria-selected': String(selected), class: `${C.option} text-foreground ${selected ? 'bg-surface' : ''}` },
            h('span', { class: 'flex flex-col gap-1 min-w-0 flex-1' },
              h('span', { class: 'truncate', text: option.label }),
              option.detail ? h('span', { class: 'truncate text-xs text-muted-foreground', text: option.detail }) : null),
            ...(option.badges || []).map(badge),
            selected ? icon('check', 'w-4 h-4 text-brand') : h('span', { class: 'w-4 h-4 shrink-0' }));
          row.addEventListener('click', () => pick(option));
          row.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(option); } });
          return row;
        }));
      rovingKeys(panel, '[role=option]');
      openPopover(button, panel, { align: 'start', matchWidth: wide, focus: panel.querySelector('[aria-selected=true]') });
    });
    return button;
  }

  // Native modal <dialog>: centred, Esc and backdrop close, focus returns to the opener.
  function dialog({ label, size = 'dialog', build }) {
    const opener = document.activeElement;
    const d = h('dialog', { 'aria-label': label,
      class: `w-full ${size === 'confirm' ? 'max-w-confirm' : 'max-w-dialog'} max-h-dialog p-0 bg-surface text-foreground border border-border rounded-lg shadow-pop overflow-hidden backdrop:bg-background/80` });
    const close = () => d.close();
    d.append(build(close));
    d.addEventListener('click', (e) => { if (e.target === d) close(); });
    d.addEventListener('close', () => {
      d.remove();
      document.body.classList.remove('overflow-hidden');
      if (opener?.isConnected) opener.focus();
      flushLibrary();
    });
    document.body.append(d);
    document.body.classList.add('overflow-hidden');
    d.showModal();
    return { el: d, close };
  }
  function dialogHeader(titleText, subtitle, close, extra) {
    return h('div', { class: 'flex items-start gap-3 p-4 border-b border-border' },
      h('div', { class: 'flex flex-col gap-1 min-w-0 flex-1' },
        h('h2', { class: 'text-xl font-title break-words', text: titleText }),
        subtitle ? h('span', { class: 'text-sm text-muted-foreground', text: subtitle }) : null,
        extra || null),
      h('button', { type: 'button', class: C.iconButton, 'aria-label': 'Close', onclick: close }, icon('close')));
  }
  function section(titleText, ...kids) {
    return h('section', { class: 'flex flex-col gap-3' }, h('h3', { class: 'text-sm font-medium', text: titleText }), ...kids);
  }
  function copyChip(text, label = text) {
    const button = h('button', { type: 'button', class: C.copyChip, title: `Copy "${text}"` }, icon('copy'), h('span', { class: 'truncate', text: label }));
    button.addEventListener('click', async () => {
      const span = button.querySelector('span');
      try { await navigator.clipboard.writeText(text); span.textContent = 'Copied'; }
      catch { span.textContent = label; }
      setTimeout(() => { span.textContent = label; }, 1500);
    });
    return button;
  }

  // CivitAI descriptions are HTML. Rebuild them from an allowlist instead of
  // inserting markup: only text, basic formatting and https links survive.
  const ALLOWED = new Set(['P', 'BR', 'STRONG', 'B', 'EM', 'I', 'U', 'UL', 'OL', 'LI', 'H1', 'H2', 'H3', 'H4', 'BLOCKQUOTE', 'CODE', 'HR', 'A']);
  const DROP = new Set(['SCRIPT', 'STYLE', 'IFRAME', 'OBJECT', 'EMBED', 'IMG', 'VIDEO', 'AUDIO', 'SVG', 'FORM', 'INPUT', 'TEMPLATE']);
  function safeHtml(html) {
    const doc = new DOMParser().parseFromString(String(html || ''), 'text/html');
    const out = document.createDocumentFragment();
    const walk = (src, dst) => {
      for (const node of src.childNodes) {
        if (node.nodeType === Node.TEXT_NODE) { dst.append(node.textContent); continue; }
        if (node.nodeType !== Node.ELEMENT_NODE || DROP.has(node.tagName)) continue;
        if (!ALLOWED.has(node.tagName)) { walk(node, dst); continue; }
        const tag = /^H[1-4]$/.test(node.tagName) ? 'h3' : node.tagName.toLowerCase();
        const el = document.createElement(tag);
        if (tag === 'a') {
          const href = node.getAttribute('href') || '';
          if (!/^https?:\/\//i.test(href)) { walk(node, dst); continue; }
          el.href = href; el.target = '_blank'; el.rel = 'noopener noreferrer nofollow';
        }
        walk(node, el);
        if (tag === 'p' && !el.textContent.trim()) continue;
        dst.append(el);
      }
    };
    walk(doc.body, out);
    return out;
  }

  const state = {
    status: null, resolved: null, choice: null, jobs: [], library: null,
    tab: location.hash === '#library' ? 'library' : 'download', search: '', base: '',
    libraryDirty: false,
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
      ? select({
          label: 'Version',
          value: version.id,
          options: result.versions.map((v, i) => ({
            value: v.id,
            label: v.name,
            detail: [v.baseModel, v.publishedAt ? ago(v.publishedAt) : null].filter(Boolean).join(' · '),
            badges: [i === 0 ? 'Latest' : null, v.files.every((f) => f.downloaded) ? 'Downloaded' : null].filter(Boolean),
          })),
          onChange: (id) => {
            const next = result.versions.find((v) => v.id === id);
            const fresh = next.files.filter((f) => !f.downloaded);
            state.choice = { versionId: next.id, files: new Set([preferredFile(fresh.length ? fresh : next.files).id]) };
            renderResolved();
          },
        })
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
        h('div', { class: 'flex flex-col gap-1 min-w-0 flex-1' },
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
      h('div', { class: 'p-4 flex gap-3 border-b border-border' },
        thumb(version.preview, 'w-16 aspect-thumb rounded'),
        h('div', { class: 'flex flex-col gap-2 min-w-0' },
          h('div', { class: 'flex flex-col gap-1 min-w-0' },
            h('a', { class: 'font-title text-lg truncate hover:underline', href: `https://civitai.com/models/${result.model.id}?modelVersionId=${version.id}`, target: '_blank', rel: 'noopener', text: result.model.name }),
            h('span', { class: 'text-sm text-muted-foreground', text: [result.model.creator ? `by ${result.model.creator}` : null, result.model.type === 'LORA' ? 'LoRA' : result.model.type].filter(Boolean).join(' · ') })),
          h('div', { class: 'flex flex-wrap gap-2' },
            version.baseModel ? h('span', { class: C.chip, text: version.baseModel }) : null,
            result.model.downloads ? h('span', { class: C.chip, text: `${compact(result.model.downloads)} downloads` }) : null))),
      h('div', { class: 'p-4 flex flex-col gap-3' },
        h('div', { class: 'flex flex-col gap-2' }, h('span', { class: 'text-sm text-muted-foreground', text: 'Version' }), versionControl),
        h('div', { class: 'flex flex-col gap-2' },
          h('span', { class: 'text-sm text-muted-foreground', text: many ? `This version has ${version.files.length} files. Pick which to download.` : 'File' }),
          fileRows),
        error,
        h('div', { class: 'flex flex-wrap items-center gap-2' },
          h('span', { class: 'text-sm text-muted-foreground whitespace-nowrap', text: total ? `${bytes(total)} total` : '' }),
          h('span', { class: 'flex-1' }),
          h('button', { type: 'button', class: `${C.btn} ${C.ghost}`, text: 'Cancel', onclick: cancelResolved }),
          download)));
  }

  function directConfirm(result) {
    const nameInput = h('input', { id: 'fname', class: `${C.input} font-mono`, value: state.choice.filename,
      oninput: (event) => { state.choice.filename = event.target.value; } });
    const error = h('p', { class: 'text-sm text-destructive hidden', role: 'alert' });
    const label = result.source === 'huggingface' ? 'Hugging Face' : 'Direct link';
    const facts = [result.sizeBytes ? bytes(result.sizeBytes) : 'size unknown', `safetensors header OK · ${result.tensors} tensors`].join(' · ');
    const download = h('button', { type: 'submit', class: `${C.btn} ${C.primary}`, text: 'Download' });
    return h('form', { class: `${C.card} p-4 flex flex-col gap-3`, onsubmit: async (event) => {
        event.preventDefault();
        download.disabled = true;
        try { await start({ kind: 'direct', url: result.url, filename: state.choice.filename, sizeBytes: result.sizeBytes }); }
        catch (e) { error.textContent = e.message; error.classList.remove('hidden'); download.disabled = false; }
      } },
      h('div', { class: 'flex items-center gap-3' },
        h('div', { class: 'w-12 h-12 rounded bg-surface-raised grid place-items-center text-muted-foreground font-mono text-sm shrink-0', text: result.source === 'huggingface' ? 'HF' : '.st', 'aria-hidden': 'true' }),
        h('div', { class: 'flex flex-col gap-1 min-w-0' },
          h('span', { class: 'font-medium truncate', text: `${label} · ${result.host}` }),
          h('span', { class: 'text-sm text-muted-foreground', text: facts }))),
      h('div', { class: 'flex flex-col gap-2' }, h('label', { class: 'text-sm text-muted-foreground', for: 'fname', text: 'Save as' }), nameInput),
      result.looksLikeLora ? null : h('p', { class: 'text-sm text-destructive', text: "This file doesn't look like a LoRA (no LoRA weight names inside). It will still be saved to the LoRA folder." }),
      result.exists ? h('p', { class: 'text-sm text-muted-foreground', text: 'A file with this name already exists. If it is identical it is kept; otherwise the new one gets a numbered name.' }) : null,
      h('p', { class: 'text-sm text-muted-foreground', text: 'No checksum is published for this link, so the whole file is checked for a valid safetensors layout instead.' }),
      error,
      h('div', { class: 'flex gap-2 justify-end' },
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

  function civitaiUrl(info) {
    return `https://civitai.com/models/${info.modelId}?modelVersionId=${info.versionId}`;
  }
  function sourceLabel(item) {
    if (item.source === 'civitai') return 'CivitAI';
    if (item.source === 'huggingface') return 'Hugging Face';
    return item.host || 'Not on CivitAI';
  }
  function tileFor(item, t) {
    const letter = item.source === 'huggingface' ? 'HF' : (t.name.match(/[A-Za-z0-9]/)?.[0] || '?').toUpperCase();
    return h('span', { class: 'w-full h-full grid place-items-center text-xl font-semibold text-muted-foreground', text: letter });
  }

  function libraryCard(item) {
    const t = title(item);
    const info = item.civitai;
    // The image opens the details window too: the biggest target on the card.
    const media = h('button', { type: 'button', class: 'block w-full aspect-thumb bg-surface-raised overflow-hidden focus:outline-none focus-visible:ring-2 focus-visible:ring-ring', 'aria-label': `See more about ${t.name}`, onclick: () => openDetails(item) });
    if (info?.preview) {
      const img = h('img', { src: info.preview, alt: '', loading: 'lazy', class: 'w-full h-full object-cover', referrerpolicy: 'no-referrer' });
      img.addEventListener('error', () => img.replaceWith(tileFor(item, t)));
      media.append(img);
    } else {
      media.append(tileFor(item, t));
    }

    let words;
    if (info?.trainedWords?.length) {
      words = copyChip(info.trainedWords.join(', '));
    } else if (item.trigger) {
      // Not on CivitAI, but the trainer stored a trigger phrase in the file.
      words = copyChip(item.trigger);
    } else {
      const where = item.pending ? 'Looking up on CivitAI…'
        : item.lookupError ? "Couldn't reach CivitAI, will retry"
        : `${sourceLabel(item)} · no trigger words`;
      words = h('span', { class: 'text-xs text-muted-foreground truncate', text: where });
    }

    const actions = menu(`Actions for ${t.name}`, [
      { label: 'See more', icon: 'info', onSelect: () => openDetails(item) },
      info ? { label: 'Open on CivitAI', icon: 'external', onSelect: () => window.open(civitaiUrl(info), '_blank', 'noopener') } : null,
      { divider: true },
      { label: 'Delete', icon: 'trash', danger: true, onSelect: () => confirmDelete(item, t) },
    ]);

    return h('article', { class: `${C.card} overflow-hidden flex flex-col` }, media,
      h('div', { class: 'p-4 flex flex-col gap-3 min-w-0 flex-1' },
        h('div', { class: 'flex items-start gap-2 min-w-0' },
          h('div', { class: 'flex flex-col gap-1 min-w-0 flex-1' },
            h('span', { class: 'font-medium truncate', text: t.name, title: t.name }),
            h('span', { class: 'text-xs text-muted-foreground truncate', text: t.sub, title: item.path })),
          actions),
        h('div', { class: 'flex flex-wrap gap-2' },
          info?.baseModel ? h('span', { class: C.chip, text: info.baseModel }) : null,
          h('span', { class: C.chip, text: bytes(item.size) })),
        words));
  }

  function confirmDelete(item, t) {
    dialog({ label: `Delete ${t.name}`, size: 'confirm', build: (close) => {
      const error = h('p', { class: 'text-sm text-destructive hidden', role: 'alert' });
      const remove = h('button', { type: 'button', class: `${C.btn} ${C.danger}`, text: 'Delete' });
      remove.addEventListener('click', async () => {
        remove.disabled = true;
        try { await api('DELETE', `/api/loras?path=${encodeURIComponent(item.path)}`, {}); close(); loadLibrary(); }
        catch (e) { error.textContent = e.message; error.classList.remove('hidden'); remove.disabled = false; }
      });
      return h('div', { class: 'p-6 flex flex-col gap-6' },
        h('div', { class: 'flex flex-col gap-2' },
          h('h2', { class: 'text-lg font-title', text: 'Delete this LoRA?' }),
          h('p', { class: 'text-sm text-muted-foreground break-words' },
            h('span', { class: 'font-mono text-foreground break-all', text: item.filename }), ' will be removed from the pod. This can’t be undone.')),
        error,
        h('div', { class: 'flex justify-end gap-2' },
          h('button', { type: 'button', class: `${C.btn} ${C.ghost}`, text: 'Cancel', onclick: close }),
          remove));
    } });
  }

  // "See more": gallery, trigger words, descriptions and file facts.
  function openDetails(item) {
    const t = title(item);
    const info = item.civitai;
    dialog({ label: t.name, build: (close) => {
      const chips = h('div', { class: 'flex flex-wrap gap-2' },
        info?.baseModel ? h('span', { class: C.chip, text: info.baseModel }) : null,
        h('span', { class: C.chip, text: bytes(item.size) }),
        h('span', { class: C.chip, text: sourceLabel(item) }));
      // Version name, unless it only repeats the title.
      const versionLabel = info && info.versionName && info.versionName !== t.name ? info.versionName : null;
      const subtitle = h('span', { class: 'text-sm text-muted-foreground', text: info ? (versionLabel || '') : item.filename });
      const body = h('div', { class: 'p-6 flex flex-col gap-6 overflow-y-auto min-h-0 flex-1' }, loadingBody());
      const footer = h('div', { class: 'flex flex-wrap justify-end gap-2 p-4 border-t border-border' },
        info ? h('a', { class: `${C.btn} ${C.ghost}`, href: civitaiUrl(info), target: '_blank', rel: 'noopener' }, 'Open on CivitAI', icon('external')) : null,
        h('button', { type: 'button', class: `${C.btn} ${C.primary}`, text: 'Close', onclick: close }));
      const head = dialogHeader(t.name, null, close, h('div', { class: 'flex flex-col gap-2' }, subtitle, chips));
      const load = async () => {
        body.replaceChildren(loadingBody());
        try {
          const details = await api('GET', `/api/loras/details?path=${encodeURIComponent(item.path)}`);
          if (details.extras?.creator) subtitle.textContent = [versionLabel, `by ${details.extras.creator}`].filter(Boolean).join(' · ');
          body.replaceChildren(...detailsBody(details, load));
        } catch (e) {
          body.replaceChildren(errorBox(e.message, load));
        }
      };
      load();
      return h('div', { class: 'flex flex-col max-h-dialog' }, head, body, footer);
    } });
  }

  function loadingBody() {
    return h('div', { class: 'flex flex-col gap-3', 'aria-busy': 'true' },
      h('div', { class: 'grid grid-cols-2 sm:grid-cols-4 gap-3' },
        [0, 1, 2, 3].map(() => h('div', { class: 'aspect-thumb rounded bg-surface-raised animate-pulse' }))),
      h('span', { class: 'text-sm text-muted-foreground', text: 'Loading details…' }));
  }
  function errorBox(message, retry) {
    return h('div', { class: 'flex flex-wrap items-center gap-2 text-sm' },
      h('span', { class: 'text-destructive', text: message }),
      h('button', { type: 'button', class: C.link, text: 'Try again', onclick: retry }));
  }

  function detailsBody(details, retry) {
    const parts = [];
    const extras = details.extras;
    const info = details.civitai;
    const words = info?.trainedWords || [];
    const phrase = details.training?.facts?.find((f) => f.label === 'Trigger phrase')?.value;
    const triggers = words.length ? words : (phrase ? [phrase] : []);
    parts.push(section('Trigger words', triggers.length
      ? h('div', { class: 'flex flex-wrap gap-2' }, triggers.map((w) => copyChip(w)),
          triggers.length > 1 ? copyChip(triggers.join(', '), 'Copy all') : null)
      : h('p', { class: 'text-sm text-muted-foreground', text: 'This LoRA has no trigger words. It applies without one.' })));

    if (extras?.media?.length) {
      parts.push(section('Examples', h('div', { class: 'grid grid-cols-2 sm:grid-cols-4 gap-3' },
        extras.media.map((m) => {
          const tile = h('div', { class: 'aspect-thumb rounded overflow-hidden bg-surface-raised' });
          if (m.type === 'video') {
            const video = h('video', { class: 'w-full h-full object-cover', poster: m.poster, src: m.src, loop: true, autoplay: true, playsinline: true, preload: 'metadata', 'aria-label': 'Example video' });
            video.muted = true;
            tile.append(video);
          } else {
            const img = h('img', { class: 'w-full h-full object-cover', src: m.src, alt: 'Example image', loading: 'lazy', referrerpolicy: 'no-referrer' });
            img.addEventListener('error', () => img.remove());
            tile.append(img);
          }
          return tile;
        }))));
    } else if (details.extrasError) {
      parts.push(errorBox(details.extrasError, retry));
    }

    if (extras?.versionDescription?.trim()) parts.push(section('About this version', h('div', { class: C.prose }, safeHtml(extras.versionDescription))));
    if (extras?.description?.trim()) parts.push(section('About this LoRA', h('div', { class: C.prose }, safeHtml(extras.description))));

    const training = details.training || {};
    if (training.facts?.length || training.tags?.length) {
      parts.push(section('Training details',
        training.facts?.length ? facts(training.facts.filter((f) => f.label !== 'Trigger phrase')) : null,
        training.tags?.length ? h('div', { class: 'flex flex-wrap gap-2' }, training.tags.map((tag) => h('span', { class: C.chip, text: tag }))) : null));
    } else if (!info) {
      parts.push(section('Training details', h('p', { class: 'text-sm text-muted-foreground', text: 'This file carries no training details.' })));
    }

    parts.push(section('File', facts([
      { label: 'Name', value: details.file.filename },
      { label: 'Size', value: bytes(details.file.size) },
      { label: 'Source', value: details.file.host ? `${sourceLabel(details.file)} (${details.file.host})` : sourceLabel(details.file) },
      { label: 'Folder', value: state.status?.lorasDir || '' },
    ].filter((f) => f.value))));
    return parts;
  }
  function facts(rows) {
    return h('dl', { class: 'grid grid-cols-facts gap-x-4 gap-y-2 text-sm' },
      rows.flatMap((row) => [
        h('dt', { class: 'text-muted-foreground', text: row.label }),
        h('dd', { class: 'min-w-0 break-all', text: row.value }),
      ]));
  }

  function flushLibrary() {
    if (state.libraryDirty && !activePopover && !document.querySelector('dialog[open]')) {
      state.libraryDirty = false;
      renderLibrary();
    }
  }

  function renderLibrary() {
    const lib = state.library;
    if (!lib) return;
    // Never rebuild under an open menu or dialog; catch up when it closes.
    if (activePopover || document.querySelector('dialog[open]')) { state.libraryDirty = true; return; }
    const bases = [...new Set(lib.items.map((i) => i.civitai?.baseModel).filter(Boolean))].sort();
    if (state.base && !bases.includes(state.base)) state.base = '';
    $('base-filter').replaceChildren(select({
      label: 'Base model',
      wide: false,
      value: state.base,
      options: [{ value: '', label: 'All base models' }, ...bases.map((b) => ({
        value: b, label: b, detail: ((n) => `${n} LoRA${n === 1 ? '' : 's'}`)(lib.items.filter((i) => i.civitai?.baseModel === b).length),
      }))],
      onChange: (value) => { state.base = value; renderLibrary(); },
    }));

    const query = state.search.trim().toLowerCase();
    const items = lib.items.filter((item) => {
      if (state.base && item.civitai?.baseModel !== state.base) return false;
      if (!query) return true;
      const hay = [item.filename, item.civitai?.modelName, item.civitai?.versionName, item.trigger, ...(item.civitai?.trainedWords || [])].join(' ').toLowerCase();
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
