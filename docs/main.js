/* ── Header height → --header-h (split pages stick their left panel below it) ── */
(function () {
  var header = document.querySelector('.site-header');
  if (!header || !document.querySelector('.split')) return;
  function set() {
    document.documentElement.style.setProperty('--header-h', header.offsetHeight + 'px');
  }
  set();
  window.addEventListener('resize', set);
})();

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

/* ── Proof steps: one switch to open or close them all ── */
(function () {
  document.querySelectorAll('.pf').forEach(function (pf) {
    var steps = pf.querySelectorAll(':scope > .step');
    if (!steps.length) return;
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'steps-toggle';
    function sync() {
      var allOpen = Array.prototype.every.call(steps, function (s) { return s.open; });
      btn.textContent = allOpen ? 'hide steps' : 'show all steps';
      btn.setAttribute('aria-expanded', allOpen ? 'true' : 'false');
    }
    btn.addEventListener('click', function () {
      var allOpen = Array.prototype.every.call(steps, function (s) { return s.open; });
      steps.forEach(function (s) { s.open = !allOpen; });
      sync();
    });
    steps.forEach(function (s) { s.addEventListener('toggle', sync); });
    pf.insertBefore(btn, pf.firstChild);
    sync();
  });
})();

/* ── Hover previews: cross-references, footnotes, glossary terms ── */
(function () {
  var glossary = window.__GLOSSARY__ || {};
  var box = null, hideTimer = null, current = null;
  var canHover = window.matchMedia('(hover: hover)').matches;

  function clean(node) {
    var c = node.cloneNode(true);
    c.removeAttribute('id');
    c.querySelectorAll('[id]').forEach(function (el) { el.removeAttribute('id'); });
    c.querySelectorAll('.footnote-backref, .steps-toggle, .aside-note').forEach(function (el) { el.remove(); });
    return c;
  }

  function contentFor(link) {
    var frag = document.createDocumentFragment();
    if (link.classList.contains('gloss')) {
      var g = glossary[link.getAttribute('data-term')];
      if (!g) return null;
      var head = document.createElement('p');
      head.className = 'preview-term';
      head.innerHTML = '<b></b> <i>· glossary</i>';
      head.querySelector('b').textContent = g.term;
      frag.appendChild(head);
      var body = document.createElement('div');
      body.innerHTML = g.html;
      frag.appendChild(body);
      if (g.uses > 1) {
        var uses = document.createElement('p');
        uses.className = 'preview-hint';
        uses.textContent = 'used in ' + g.uses + ' posts';
        frag.appendChild(uses);
      }
      return frag;
    }
    var id = decodeURIComponent((link.getAttribute('href') || '').slice(1));
    var target = id && document.getElementById(id);
    if (!target) return null;
    if (/^H[1-6]$/.test(target.tagName)) {
      frag.appendChild(clean(target));
      var next = target.nextElementSibling;
      if (next && next.matches('p, .para')) frag.appendChild(clean(next));
    } else if (target.tagName === 'LI') {  // a footnote
      Array.prototype.forEach.call(target.children, function (ch) { frag.appendChild(clean(ch)); });
      return frag;
    } else {
      frag.appendChild(clean(target));
    }
    var hint = document.createElement('p');
    hint.className = 'preview-hint';
    hint.textContent = 'click to jump';
    frag.appendChild(hint);
    return frag;
  }

  function show(link) {
    clearTimeout(hideTimer);
    if (current === link && box) return;
    var content = contentFor(link);
    if (!content) return;
    if (!box) {
      box = document.createElement('div');
      box.className = 'preview';
      box.setAttribute('role', 'tooltip');
      box.id = 'preview';
      box.addEventListener('mouseenter', function () { clearTimeout(hideTimer); });
      box.addEventListener('mouseleave', hideSoon);
      document.body.appendChild(box);
    }
    box.innerHTML = '';
    box.appendChild(content);
    box.hidden = false;
    if (window.MathJax && MathJax.typesetPromise && link.classList.contains('gloss')) {
      MathJax.typesetPromise([box]).catch(function () {});
    }
    current = link;
    link.setAttribute('aria-describedby', 'preview');
    var r = link.getBoundingClientRect();
    var w = box.offsetWidth;
    var left = Math.min(Math.max(16, r.left + window.scrollX - 8), window.scrollX + document.documentElement.clientWidth - w - 16);
    var below = r.bottom + 8;
    var top = (below + box.offsetHeight > window.innerHeight && r.top > box.offsetHeight + 16)
      ? r.top + window.scrollY - box.offsetHeight - 8
      : r.bottom + window.scrollY + 8;
    box.style.left = left + 'px';
    box.style.top = top + 'px';
  }
  function hide() {
    if (box) box.hidden = true;
    if (current) current.removeAttribute('aria-describedby');
    current = null;
  }
  function hideSoon() {
    clearTimeout(hideTimer);
    hideTimer = setTimeout(hide, 180);
  }

  var selector = 'a.xref[href^="#"], a.gloss, a.footnote-ref';
  document.addEventListener('mouseover', function (e) {
    if (!canHover) return;
    var a = e.target.closest(selector);
    if (a) show(a);
  });
  document.addEventListener('mouseout', function (e) {
    var a = e.target.closest(selector);
    if (a) hideSoon();
  });
  document.addEventListener('focusin', function (e) {
    var a = e.target.closest(selector);
    if (a) show(a); else if (box && !box.contains(e.target)) hide();
  });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') hide(); });
  window.addEventListener('scroll', function () { if (current && !box.matches(':hover')) hide(); }, { passive: true });
})();

/* ── Print / PDF: open every step, gather margin notes at the end ── */
(function () {
  document.addEventListener('click', function (e) {
    if (e.target.closest('button.print-link')) window.print();
  });
  var opened = [], notes = null;
  window.addEventListener('beforeprint', function () {
    opened = [];
    document.querySelectorAll('.post-body details:not([open])').forEach(function (d) {
      d.open = true;
      opened.push(d);
    });
    var asides = document.querySelectorAll('.post-body .aside-note');
    var body = document.querySelector('.post-body');
    if (!asides.length || !body) return;
    notes = document.createElement('section');
    notes.className = 'print-notes print-only';
    var ol = document.createElement('ol');
    asides.forEach(function (a) {
      var li = document.createElement('li');
      li.innerHTML = a.innerHTML;
      ol.appendChild(li);
    });
    notes.appendChild(ol);
    var foot = body.querySelector('.footnote');
    body.insertBefore(notes, foot || null);
  });
  window.addEventListener('afterprint', function () {
    opened.forEach(function (d) { d.open = false; });
    opened = [];
    if (notes) { notes.remove(); notes = null; }
  });
})();

/* ── Filters (writing page, reading list): italic toggles by kind, field, type ── */
(function () {
  var bar = document.querySelector('[data-filters]');
  if (!bar) return;
  var groups = bar.querySelectorAll('.filter-group');
  var items = document.querySelectorAll('.post-row, .note-row, .reading-item');
  var scopes = document.querySelectorAll('[data-filter-scope]');
  var state = {};
  var params = new URLSearchParams(location.search);

  function apply() {
    groups.forEach(function (g) {
      var key = g.dataset.key;
      g.querySelectorAll('button').forEach(function (b) {
        b.setAttribute('aria-pressed', b.dataset.value === (state[key] || '') ? 'true' : 'false');
      });
    });
    items.forEach(function (it) {
      it.hidden = Object.keys(state).some(function (k) {
        return state[k] && it.dataset[k] !== state[k];
      });
    });
    // innermost scopes first, so a section empties once its year groups do
    Array.prototype.slice.call(scopes).reverse().forEach(function (s) {
      var visible = s.querySelector('.post-row:not([hidden]), .note-row:not([hidden]), .reading-item:not([hidden])');
      s.hidden = !visible;
    });
  }
  groups.forEach(function (g) {
    var key = g.dataset.key;
    state[key] = params.get(key) || '';
    g.addEventListener('click', function (e) {
      var b = e.target.closest('button');
      if (!b) return;
      state[key] = b.dataset.value;
      apply();
    });
  });
  apply();
})();

/* ── Cmd+K search: titles, subtitles, abstracts, headings, notes, reading ── */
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
  function mark(text, terms) {
    var out = esc(text);
    terms.forEach(function (t) {
      if (!t) return;
      var re = new RegExp('(' + esc(t).replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ')', 'ig');
      out = out.replace(re, '<b>$1</b>');
    });
    return out;
  }
  function snippet(text, terms) {
    var lower = text.toLowerCase();
    var at = -1;
    terms.some(function (t) { at = lower.indexOf(t); return at !== -1; });
    if (at === -1) return '';
    var start = Math.max(0, at - 60);
    var end = Math.min(text.length, at + 100);
    return (start > 0 ? '…' : '') + text.slice(start, end).trim() + (end < text.length ? '…' : '');
  }
  function score(it, terms) {
    var title = it.title.toLowerCase(), field = (it.field || '').toLowerCase(), text = (it.text || '').toLowerCase();
    var total = 0;
    for (var i = 0; i < terms.length; i++) {
      var t = terms[i];
      if (title.indexOf(t) !== -1) total += title.indexOf(t) === 0 ? 12 : 8;
      else if (field.indexOf(t) !== -1) total += 4;
      else if (text.indexOf(t) !== -1) total += 2;
      else return 0;  // every term must match somewhere
    }
    return total;
  }
  function render(items, terms) {
    activeIndex = -1;
    var prefix = window.__ROOT_REL__ || '';
    var meta = terms.length
      ? '<p class="search-meta">' + items.length + ' result' + (items.length === 1 ? '' : 's') + '</p>'
      : '<p class="search-meta">recent</p>';
    results.innerHTML = meta + (items.map(function (it) {
      var url = /^https?:\/\//.test(it.url) ? it.url : prefix + it.url;
      var kind = it.kind + (it.field ? ' · ' + it.field : '');
      var snip = terms.length && it.title.toLowerCase().indexOf(terms[0]) === -1 ? snippet(it.text || '', terms) : '';
      return '<a class="search-result" href="' + esc(url) + '">' +
        '<span class="search-result-head"><span>' + mark(it.title, terms) + '</span>' +
        '<span class="search-result-kind">' + esc(kind) + '</span></span>' +
        (snip ? '<span class="search-snippet">' + mark(snip, terms) + '</span>' : '') +
        '</a>';
    }).join('') || '<div class="search-empty">no matches</div>') +
      '<p class="search-hint">↑ ↓ to move · return to open · esc to close</p>';
  }
  function search(q) {
    // the index has curly quotes
    var terms = q.toLowerCase().replace(/'/g, '’').replace(/["“”]/g, '').split(/\s+/).filter(Boolean);
    if (!terms.length) return render(index.slice(0, 6), []);
    var hits = index.map(function (it) { return { it: it, s: score(it, terms) }; })
      .filter(function (h) { return h.s > 0; })
      .sort(function (a, b) { return b.s - a.s; })
      .slice(0, 12)
      .map(function (h) { return h.it; });
    render(hits, terms);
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
    input.value = '';
    search('');
    setTimeout(function () { input.focus(); }, 10);
  }
  function close() { overlay.hidden = true; }

  overlay.addEventListener('click', function (e) { if (e.target === overlay) close(); });
  input.addEventListener('input', function () { search(input.value.trim()); });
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
  var targets = Array.from(document.querySelectorAll('#abstract, #revisions, .post-body h1[id], .post-body h2[id], .post-body h3[id], .post-body h4[id]'));
  if (!targets.length) return;
  targets.sort(function (a, b) { return a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1; });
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
