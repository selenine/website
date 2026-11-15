/* ── Theme toggle ── */
(function () {
  var btn = document.getElementById('theme-toggle');
  if (!btn) return;
  var root = document.documentElement;
  function current() {
    return root.getAttribute('data-theme') ||
      (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  }
  function label() {
    btn.setAttribute('aria-label', current() === 'dark' ? 'Switch to light mode' : 'Switch to dark mode');
  }
  btn.addEventListener('click', function () {
    var next = current() === 'dark' ? 'light' : 'dark';
    root.setAttribute('data-theme', next);
    try { localStorage.setItem('theme', next); } catch (e) {}
    label();
  });
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', label);
  label();
})();

/* ── TOC drawer (narrow screens) ── */
(function () {
  var toggle = document.getElementById('toc-toggle');
  var toc = document.querySelector('.post-toc');
  if (!toggle || !toc) return;

  var backdrop = document.createElement('div');
  backdrop.className = 'toc-backdrop';
  document.body.appendChild(backdrop);

  function open() {
    toc.classList.add('is-open');
    backdrop.classList.add('is-open');
    toggle.setAttribute('aria-expanded', 'true');
  }
  function close() {
    toc.classList.remove('is-open');
    backdrop.classList.remove('is-open');
    toggle.setAttribute('aria-expanded', 'false');
  }

  toggle.addEventListener('click', function () {
    toc.classList.contains('is-open') ? close() : open();
  });
  backdrop.addEventListener('click', close);
  toc.addEventListener('click', function (e) { if (e.target.closest('a')) close(); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') close(); });
})();

/* ── Code blocks: header strip with language + copy button ── */
(function () {
  document.querySelectorAll('.codehilite').forEach(function (block) {
    var code = block.querySelector('code');
    var lang = '';
    if (code) {
      var m = (code.className || '').match(/language-(\S+)/);
      if (m) lang = m[1];
    }
    var head = document.createElement('div');
    head.className = 'code-head';
    var name = document.createElement('span');
    name.textContent = lang || 'code';
    var btn = document.createElement('button');
    btn.className = 'copy-btn';
    btn.type = 'button';
    btn.textContent = 'copy';
    head.appendChild(name);
    head.appendChild(btn);
    block.insertBefore(head, block.firstChild);
    btn.addEventListener('click', function () {
      var src = block.querySelector('pre:not(.knitr-out) code') || block.querySelector('pre');
      if (!src) return;
      navigator.clipboard.writeText(src.innerText).catch(function () {});
      btn.textContent = 'copied';
      setTimeout(function () { btn.textContent = 'copy'; }, 1400);
    });
  });
})();

/* ── Blog: filter rows by field ── */
(function () {
  var bar = document.querySelector('.field-filter');
  if (!bar) return;
  var buttons = bar.querySelectorAll('button[data-field]');
  var rows = document.querySelectorAll('.post-rows .post-row');
  var groups = document.querySelectorAll('.year-group');
  function apply(field) {
    buttons.forEach(function (b) { b.setAttribute('aria-pressed', b.dataset.field === field ? 'true' : 'false'); });
    rows.forEach(function (r) { r.hidden = field !== '' && r.dataset.field !== field; });
    groups.forEach(function (g) { g.hidden = !g.querySelector('.post-row:not([hidden])'); });
  }
  buttons.forEach(function (b) {
    b.addEventListener('click', function () { apply(b.dataset.field); });
  });
  var initial = new URLSearchParams(location.search).get('field') || '';
  apply(initial);
})();

/* ── Cmd+K search ── */
(function () {
  var overlay = document.getElementById('search-overlay');
  var input = document.getElementById('search-input');
  var results = document.getElementById('search-results');
  if (!overlay || !input || !results) return;
  var index = window.__SEARCH_INDEX__ || [];
  var activeIndex = -1;

  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }
  function render(items) {
    activeIndex = -1;
    var prefix = window.__ROOT_REL__ || '';
    results.innerHTML = items.map(function (it) {
      var url = /^https?:\/\//.test(it.url) ? it.url : prefix + it.url;
      return '<a class="search-result" href="' + esc(url) + '"><span>' + esc(it.title) +
        '</span><span class="search-result-kind">' + esc(it.kind) + '</span></a>';
    }).join('') || '<div class="search-empty">no matches</div>';
  }
  function setActive(i) {
    var items = results.querySelectorAll('.search-result');
    if (!items.length) return;
    activeIndex = (i + items.length) % items.length;
    items.forEach(function (el, idx) { el.classList.toggle('active', idx === activeIndex); });
    items[activeIndex].scrollIntoView({ block: 'nearest' });
  }
  function open() {
    overlay.hidden = false;
    render(index.slice(0, 6));
    input.value = '';
    setTimeout(function () { input.focus(); }, 10);
  }
  function close() { overlay.hidden = true; }

  overlay.addEventListener('click', function (e) { if (e.target === overlay) close(); });
  input.addEventListener('input', function () {
    var q = input.value.trim().toLowerCase();
    render(!q ? index.slice(0, 6) : index.filter(function (it) {
      return it.title.toLowerCase().indexOf(q) !== -1;
    }));
  });
  document.addEventListener('keydown', function (e) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); open(); }
    else if (e.key === 'Escape') close();
  });
  input.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive(activeIndex + 1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(activeIndex - 1); }
    else if (e.key === 'Enter') {
      e.preventDefault();
      var items = results.querySelectorAll('.search-result');
      var target = activeIndex >= 0 ? items[activeIndex] : items[0];
      if (target) target.click();
    }
  });
})();

/* ── TOC scroll spy ── */
(function () {
  var targets = Array.from(document.querySelectorAll('#abstract, .post-body h1[id], .post-body h2[id], .post-body h3[id], .post-body h4[id]'));
  if (!targets.length) return;
  var links = {};
  document.querySelectorAll('.post-toc a[href^="#"]').forEach(function (a) {
    links[decodeURIComponent(a.getAttribute('href').slice(1))] = a;
  });
  var cur = null;
  function update() {
    var cut = window.scrollY + 112;
    var next = null;
    for (var i = 0; i < targets.length; i++) {
      if (targets[i].getBoundingClientRect().top + window.scrollY <= cut) next = targets[i].id;
    }
    if (next === cur) return;
    if (links[cur]) links[cur].classList.remove('toc-active');
    cur = next;
    if (links[cur]) links[cur].classList.add('toc-active');
  }
  window.addEventListener('scroll', update, { passive: true });
  update();
})();
