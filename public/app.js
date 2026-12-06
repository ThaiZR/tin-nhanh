/* Tin Nhanh Chính Thống - ứng dụng phía trình duyệt.
 * Mọi nội dung lấy từ nguồn tin đều được gán bằng textContent (không dùng innerHTML)
 * để không thể chèn mã từ dữ liệu bên ngoài. */
'use strict';
(() => {
  const APP_TITLE = 'Tin Nhanh Chính Thống';
  const PAGE = 60;
  const RETENTION_MS = 72 * 3600e3;

  // ------------------------------------------------------------ tiện ích
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  function h(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  }
  const ICONS = {
    check: 'M20 6 9 17l-5-5',
    up: 'M12 19V5M5 12l7-7 7 7',
    down: 'm6 9 6 6 6-6',
    globe: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20M2 12h20M12 2a15 15 0 0 1 0 20M12 2a15 15 0 0 0 0 20',
    share: 'M4 12v7a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-7M16 6l-4-4-4 4M12 2v13',
    play: 'M7 4.5v15l12-7.5z',
    external: 'M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5',
  };
  function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    p.setAttribute('d', ICONS[name]);
    svg.append(p);
    return svg;
  }
  const store = {
    get(k, d) { try { const v = localStorage.getItem('tn.' + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem('tn.' + k, JSON.stringify(v)); } catch { /* bộ nhớ đầy */ } },
  };
  const fold = (s) => (s || '').normalize('NFD').replace(/[̀-ͯ]/g, '')
    .replace(/đ/g, 'd').replace(/Đ/g, 'D').toLowerCase();
  const fmtNum = (n) => Number(n || 0).toLocaleString('vi-VN');
  const isHttp = (u) => typeof u === 'string' && /^https?:\/\//i.test(u);

  const TABS = {
    hot: ['Tin nóng', 'Sự kiện được từ 2 cơ quan báo chí độc lập trở lên cùng đưa tin, xếp theo mức độ lan tỏa và độ mới.'],
    latest: ['Mới nhất', 'Toàn bộ tin từ các nguồn được duyệt, sắp xếp theo thời gian đăng, cập nhật liên tục.'],
    vn: ['Trong nước', 'Tin thời sự trong nước từ các cơ quan báo chí được cấp phép tại Việt Nam.'],
    intl: ['Quốc tế', 'Tin thế giới từ báo chí Việt Nam và các hãng tin, đài quốc tế lớn.'],
    sources: ['Nguồn & kiểm duyệt', 'Danh sách nguồn được duyệt, quy trình kiểm tra và tình trạng cập nhật trực tiếp.'],
  };

  // ------------------------------------------------------------ trạng thái
  const hashTab = location.hash.slice(1);
  const S = {
    articles: new Map(), clusters: new Map(), hot: [], breaking: [], sources: new Map(), meta: {},
    sorted: null, skew: 0,
    tab: TABS[hashTab] ? hashTab : (TABS[store.get('tab')] ? store.get('tab') : 'hot'),
    q: '', lang: store.get('lang', 'all'), verified: store.get('verified', false),
    off: new Set(store.get('off', [])), read: new Set(store.get('read', [])),
    notified: new Set(store.get('notified', [])), notify: store.get('notify', false),
    limit: PAGE, flash: new Set(), expanded: new Set(), nodes: new Map(),
    connected: false, loaded: false, away: 0, hiddenNew: 0, breakingIdx: 0, renderTimer: null,
  };
  const now = () => Date.now() + S.skew;

  // ------------------------------------------------------------ thời gian
  function timeAgo(ts) {
    const d = Math.max(0, (now() - ts) / 1000);
    if (d < 45) return 'vừa xong';
    if (d < 3600) return `${Math.max(1, Math.round(d / 60))} phút trước`;
    if (d < 86400) return `${Math.floor(d / 3600)} giờ trước`;
    const dt = new Date(ts);
    const hm = dt.toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' });
    const y = new Date(now()); y.setDate(y.getDate() - 1);
    if (dt.toDateString() === y.toDateString()) return `Hôm qua, ${hm}`;
    return `${dt.toLocaleDateString('vi-VN', { day: '2-digit', month: '2-digit' })}, ${hm}`;
  }
  const fullTime = (ts) => new Date(ts).toLocaleString('vi-VN', {
    weekday: 'long', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit',
  });
  function dur(ms) {
    if (ms == null) return '—';
    const s = Math.round(ms / 1000);
    if (s < 60) return `${s} giây`;
    const m = Math.round(s / 60);
    if (m < 60) return `${m} phút`;
    return `${(m / 60).toFixed(1).replace('.', ',')} giờ`;
  }
  function timeEl(ts, prefix) {
    const t = h('time', null, (prefix || '') + timeAgo(ts));
    t.dataset.ts = ts;
    if (prefix) t.dataset.prefix = prefix;
    t.dateTime = new Date(ts).toISOString();
    t.title = fullTime(ts);
    return t;
  }

  // ------------------------------------------------------------ dữ liệu
  function upsert(a) {
    const isNew = !S.articles.has(a.id);
    a._f = fold(`${a.title} ${a.summary || ''}`);
    S.articles.set(a.id, a);
    S.sorted = null;
    return isNew;
  }
  function sortedArticles() {
    if (!S.sorted) S.sorted = [...S.articles.values()].sort((x, y) => y.ts - x.ts);
    return S.sorted;
  }
  function mergeClusters(obj) {
    for (const [cid, c] of Object.entries(obj || {})) S.clusters.set(cid, c);
  }
  const srcCount = (a) => { const c = S.clusters.get(a.cid); return c ? c.s.length : 1; };
  const members = (c) => (c.ids || []).map((id) => S.articles.get(id)).filter(Boolean);
  const srcName = (sid) => (S.sources.get(sid) || {}).short || sid;

  function passes(a, tab) {
    if (S.off.has(a.sid)) return false;
    if (S.lang !== 'all' && a.lang !== S.lang) return false;
    if (tab === 'vn' && a.region !== 'vn') return false;
    if (tab === 'intl' && a.region !== 'intl') return false;
    if (S.verified && srcCount(a) < 2) return false;
    if (S.q && !a._f.includes(S.q)) return false;
    return true;
  }
  function clusterVisible(c, ignoreQuery) {
    if (!c.s.some((sid) => !S.off.has(sid))) return false;
    const lead = S.articles.get(c.lead);
    if (!lead) return false;
    if (S.lang !== 'all' && lead.lang !== S.lang) return false;
    if (S.q && !ignoreQuery && !members(c).some((a) => a._f.includes(S.q))) return false;
    return true;
  }
  const visibleHot = () => S.hot.map((cid) => S.clusters.get(cid)).filter((c) => c && clusterVisible(c));

  // ------------------------------------------------------------ kết nối máy chủ
  async function loadSnapshot() {
    const r = await fetch('/api/snapshot', { cache: 'no-store' });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    S.articles.clear();
    S.sorted = null;
    for (const a of d.articles) upsert(a);
    S.clusters = new Map(Object.entries(d.clusters || {}));
    S.hot = d.hot || [];
    S.breaking = d.breaking || [];
    setSources(d.sources);
    setMeta(d.meta);
    const first = !S.loaded;
    if (first) {
      for (const cid of S.breaking) S.notified.add(cid); // không báo lại tin nóng đã có sẵn khi mở
      saveNotified();
    }
    S.loaded = true;
    checkBreaking();
    if (first) restorePosition();
    render();
    if (first) {
      if (S.restoreY) { window.scrollTo(0, S.restoreY); S.restoreY = 0; }
      const id = docFromUrl();
      const a = id && S.articles.get(id);
      if (a) {
        // Mở thẳng một liên kết bài (#doc=...): tạo sẵn mục "danh sách" trong lịch sử để nút Quay lại về đó.
        if (!(history.state && history.state.doc)) {
          history.replaceState(null, '', '#' + S.tab);
          history.pushState({ doc: a.id }, '', '#doc=' + a.id);
        }
        openReader(a, { fromHistory: true });
      } else if (id) {
        history.replaceState(null, '', '#' + S.tab);
      }
    }
  }

  // Quay lại từ trang bài gốc mà trình duyệt phải tải lại ứng dụng: khôi phục chỗ đang xem trong danh sách.
  function restorePosition() {
    let pos = null;
    try {
      pos = JSON.parse(sessionStorage.getItem('tn.pos') || 'null');
      sessionStorage.removeItem('tn.pos');
    } catch { pos = null; }
    const nav = performance.getEntriesByType && performance.getEntriesByType('navigation')[0];
    if (!pos || pos.tab !== S.tab || !nav || !['back_forward', 'reload'].includes(nav.type)) return;
    S.limit = Math.max(PAGE, Math.min(Number(pos.limit) || PAGE, 600));
    S.restoreY = Math.max(0, Number(pos.y) || 0);
  }

  let es = null;
  let reconnectTimer = null;
  function connect() {
    clearTimeout(reconnectTimer);
    if (es) es.close();
    const src = new EventSource('/api/stream');
    es = src;
    S.lastMsg = Date.now();
    src.onopen = () => {
      if (es !== src) return;
      S.connected = true;
      S.lastMsg = Date.now();
      updateLive();
      loadSnapshot().catch(() => {});
    };
    src.onerror = () => {
      if (es !== src) return;
      S.connected = false;
      updateLive();
      if (src.readyState === EventSource.CLOSED) reconnectTimer = setTimeout(connect, 4000);
    };
    src.onmessage = (ev) => {
      if (es !== src) return;
      S.lastMsg = Date.now();
      let m;
      try { m = JSON.parse(ev.data); } catch { return; }
      onMessage(m);
    };
  }
  // Điện thoại thường cắt kết nối khi khóa màn hình hay chuyển ứng dụng: phát hiện và tự nối lại,
  // rồi tải lại toàn bộ tin để không bỏ sót tin ra trong lúc mất kết nối.
  function watchdog() {
    if (document.hidden) return;
    const stale = Date.now() - S.lastMsg > 40e3;
    if (!es || es.readyState === EventSource.CLOSED || (es.readyState === EventSource.OPEN && stale)) connect();
  }

  function onMessage(m) {
    if (m.type === 'articles') {
      let fresh = 0;
      let freshVisible = 0;
      mergeClusters(m.clusters);
      for (const a of m.articles) {
        if (upsert(a) && !a.init && S.loaded) {
          fresh++;
          S.flash.add(a.id);
          setTimeout(() => S.flash.delete(a.id), 8000);
          if (passes(a, S.tab === 'hot' || S.tab === 'sources' ? 'latest' : S.tab)) freshVisible++;
        }
      }
      S.hot = m.hot || S.hot;
      S.breaking = m.breaking || S.breaking;
      if (fresh) onFresh(fresh, freshVisible);
      checkBreaking();
      scheduleRender();
    } else if (m.type === 'hot') {
      mergeClusters(m.clusters);
      S.hot = m.hot || [];
      S.breaking = m.breaking || [];
      checkBreaking();
      scheduleRender();
    } else if (m.type === 'status') {
      setSources(m.sources);
      setMeta(m.meta);
      renderSourceFilters();
      renderStats();
      if (S.tab === 'sources') renderSourcesView();
    } else if (m.type === 'resync') {
      loadSnapshot().catch(() => {});
    } else if (m.type === 'ping' && m.now) {
      S.skew = m.now - Date.now();
    }
  }

  function setSources(list) {
    if (!list) return;
    for (const s of list) S.sources.set(s.id, s);
  }
  function setMeta(meta) {
    if (!meta) return;
    S.meta = meta;
    if (meta.now) S.skew = meta.now - Date.now();
  }

  function onFresh(n, visible) {
    if (document.hidden) {
      S.hiddenNew += n;
      setDocTitle();
    }
    if (visible && window.scrollY > 240 && S.tab !== 'sources' && S.tab !== 'hot') {
      S.away += visible;
      const pill = $('#newPill');
      $('#newPillText').textContent = `${S.away} tin mới`;
      pill.hidden = false;
    }
  }

  // ------------------------------------------------------------ thông báo tin nóng
  function saveNotified() { store.set('notified', [...S.notified].slice(-400)); }
  function checkBreaking() {
    let changed = false;
    for (const cid of S.breaking) {
      if (S.notified.has(cid)) continue;
      S.notified.add(cid);
      changed = true;
      const c = S.clusters.get(cid);
      const lead = c && S.articles.get(c.lead);
      if (lead && clusterVisible(c, true)) notifyBreaking(c, lead);
    }
    if (changed) saveNotified();
  }
  function notifyBreaking(c, lead) {
    if (!S.notify) return;
    beep();
    if (!('Notification' in window) || Notification.permission !== 'granted') return;
    try {
      const n = new Notification(`Tin nóng · ${c.s.length} nguồn xác thực`, {
        body: `${lead.title}\n${c.s.map(srcName).join(' · ')}`, tag: c.cid, icon: '/icon.svg',
      });
      n.onclick = () => { window.focus(); openReader(lead); n.close(); };
    } catch { /* một số trình duyệt chỉ cho phép thông báo qua service worker */ }
  }
  let audioCtx = null;
  function beep() {
    try {
      audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      const t0 = audioCtx.currentTime;
      [880, 1318].forEach((f, i) => {
        const o = audioCtx.createOscillator();
        const g = audioCtx.createGain();
        const t = t0 + i * 0.17;
        o.type = 'sine';
        o.frequency.value = f;
        g.gain.setValueAtTime(0.0001, t);
        g.gain.exponentialRampToValueAtTime(0.12, t + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, t + 0.16);
        o.connect(g).connect(audioCtx.destination);
        o.start(t);
        o.stop(t + 0.18);
      });
    } catch { /* không có âm thanh */ }
  }

  // ------------------------------------------------------------ dựng giao diện
  function scheduleRender() {
    if (S.renderTimer) return;
    S.renderTimer = setTimeout(() => { S.renderTimer = null; render(); }, 180);
  }

  // Chèn/xóa tối thiểu để trình duyệt giữ nguyên vị trí cuộn khi có tin mới ở trên.
  function reconcile(container, nodes) {
    let cur = container.firstChild;
    for (const n of nodes) {
      if (n === cur) { cur = cur.nextSibling; continue; }
      container.insertBefore(n, cur);
    }
    while (cur) { const nx = cur.nextSibling; cur.remove(); cur = nx; }
  }

  function render() {
    const nextNodes = new Map();
    const cached = (key, make) => {
      let n = S.nodes.get(key) || nextNodes.get(key);
      if (!n) n = make();
      nextNodes.set(key, n);
      return n;
    };
    $$('#tabs button').forEach((b) => b.classList.toggle('is-active', b.dataset.tab === S.tab));
    $$('#tabs button').forEach((b) => b.setAttribute('aria-current', b.dataset.tab === S.tab ? 'page' : 'false'));
    const [title, desc] = TABS[S.tab];
    $('#viewTitle').textContent = S.q ? `${title} · tìm “${$('#q').value.trim()}”` : title;
    $('#viewDesc').textContent = desc;

    const list = $('#list');
    const sv = $('#sourcesView');
    const more = $('#more');
    if (S.tab === 'sources') {
      list.hidden = true;
      more.hidden = true;
      sv.hidden = false;
      renderSourcesView();
    } else {
      list.hidden = false;
      sv.hidden = true;
      let nodes;
      let total;
      if (S.tab === 'hot') {
        const cs = visibleHot();
        total = cs.length;
        list.className = 'list';
        nodes = cs.slice(0, S.limit).map((c, i) => cached(
          `c:${c.cid}:${i}:${c.n}:${c.s.join(',')}:${c.brk}:${S.expanded.has(c.cid)}:${c.lead}`, () => hotNode(c, i)));
      } else {
        const items = [];
        total = 0;
        for (const a of sortedArticles()) {
          if (!passes(a, S.tab)) continue;
          total++;
          if (items.length < S.limit) items.push(a);
        }
        list.className = 'list list--feed';
        nodes = items.map((a) => cached(`a:${S.tab}:${a.id}:${srcCount(a)}:${a.region}`, () => articleNode(a)));
      }
      if (!nodes.length) nodes = [cached(`empty:${S.tab}:${S.loaded}:${!!S.q}`, emptyNode)];
      reconcile(list, nodes);
      more.hidden = total <= S.limit;
    }
    S.nodes = nextNodes;
    renderCounts();
    renderBreaking();
    renderRank();
    renderStats();
    renderSourceFilters();
  }

  function emptyNode() {
    const box = h('div', 'empty');
    if (!S.loaded) {
      box.append(h('strong', null, 'Đang tải tin…'), document.createTextNode('Đang kết nối tới các nguồn tin chính thống.'));
    } else if (S.q || S.verified || S.off.size || S.lang !== 'all') {
      box.append(h('strong', null, 'Không có tin phù hợp'), document.createTextNode('Thử bỏ bớt bộ lọc hoặc đổi từ khóa tìm kiếm.'));
    } else if (S.tab === 'hot') {
      box.append(h('strong', null, 'Đang đối chiếu các nguồn…'),
        document.createTextNode('Tin nóng xuất hiện khi có từ 2 cơ quan báo chí độc lập cùng đưa tin về một sự kiện.'));
    } else {
      box.append(h('strong', null, 'Chưa có tin'), document.createTextNode('Ứng dụng đang quét nguồn, tin mới sẽ tự hiện ra.'));
    }
    return box;
  }

  function srcTag(sid) {
    const s = S.sources.get(sid) || {};
    const span = h('span', 'src');
    const dot = h('span', 'dot');
    dot.style.setProperty('--c', s.color || '#888');
    span.append(dot, document.createTextNode(s.short || sid));
    span.title = `${s.name || sid}${s.kind ? ' · ' + s.kind : ''} · nguồn trong danh sách được duyệt`;
    return span;
  }
  function badge(text, cls, ico) {
    const b = h('span', 'badge ' + cls);
    if (ico) b.append(icon(ico));
    b.append(document.createTextNode(text));
    return b;
  }
  function verifiedBadge(c) {
    const b = badge(`Xác thực chéo · ${c.s.length} nguồn`, 'badge--ok', 'check');
    b.title = 'Cùng đưa tin: ' + c.s.map((sid) => (S.sources.get(sid) || {}).name || sid).join(', ');
    return b;
  }
  // Liên kết tới bài: bấm thường thì mở khung đọc ngay trong tab này (xem bind());
  // vẫn giữ địa chỉ bài gốc để giữ chuột/Ctrl+bấm mở tab mới nếu người dùng muốn.
  function articleLink(a, text, cls) {
    const el = h('a', cls, text == null ? a.title : text);
    if (isHttp(a.link)) el.href = a.link;
    el.dataset.id = a.id;
    return el;
  }
  function thumb(src, cls) {
    if (!isHttp(src)) return null;
    const img = h('img', cls);
    img.loading = 'lazy';
    img.decoding = 'async';
    img.referrerPolicy = 'no-referrer';
    img.alt = '';
    img.addEventListener('error', () => img.remove(), { once: true });
    img.src = src;
    return img;
  }
  async function shareArticle(a) {
    if (navigator.share) {
      try { await navigator.share({ title: a.title, url: a.link }); } catch { /* người dùng hủy */ }
      return;
    }
    try {
      await navigator.clipboard.writeText(a.link);
      toast('Đã sao chép liên kết bài báo');
    } catch {
      toast('Không sao chép được liên kết');
    }
  }
  function shareBtn(a) {
    const b = h('button', 'tool tool--icon');
    b.type = 'button';
    b.title = 'Chia sẻ liên kết bài báo gốc (Zalo, Messenger, email…)';
    b.setAttribute('aria-label', 'Chia sẻ bài báo');
    b.append(icon('share'));
    b.addEventListener('click', () => shareArticle(a));
    return b;
  }
  const translateUrl = (a) => `https://translate.google.com/translate?sl=auto&tl=vi&u=${encodeURIComponent(a.link)}`;
  function translateBtn(a) {
    // Google Dịch mở ngay trong tab này; bấm Quay lại để về ứng dụng.
    const b = h('a', 'tool', 'Dịch sang tiếng Việt');
    if (isHttp(a.link)) b.href = translateUrl(a);
    return b;
  }
  function markNew(node, ids) {
    if (ids.some((id) => S.flash.has(id))) {
      node.classList.add('is-new');
      node.addEventListener('animationend', () => node.classList.remove('is-new'), { once: true });
    }
  }

  function articleNode(a) {
    const node = h('article', 'item');
    if (S.read.has(a.id)) node.classList.add('is-read');
    markNew(node, [a.id]);
    const body = h('div', 'item__body');
    const meta = h('div', 'meta');
    meta.append(srcTag(a.sid), timeEl(a.ts));
    const c = S.clusters.get(a.cid);
    if (c && c.s.length >= 2) {
      if (c.brk) meta.append(badge('Nóng', 'badge--hot'));
      meta.append(verifiedBadge(c));
    }
    if (S.tab === 'latest') meta.append(badge(a.region === 'intl' ? 'Quốc tế' : 'Trong nước', 'badge--muted'));
    if (a.lang === 'en') meta.append(badge('EN', 'badge--en'), translateBtn(a));
    meta.append(shareBtn(a));
    const title = h('h3', 'item__title');
    title.append(articleLink(a));
    body.append(meta, title);
    if (a.summary) body.append(h('p', 'item__sum', a.summary));
    node.append(body);
    const img = thumb(a.image, 'item__thumb');
    if (img) node.append(img);
    return node;
  }

  function hotNode(c, i) {
    const ms = members(c).sort((x, y) => x.ts - y.ts);
    const lead = S.articles.get(c.lead) || ms[0];
    const node = h('article', 'hot' + (c.brk ? ' is-breaking' : ''));
    node.dataset.id = lead.id;
    if (S.read.has(lead.id)) node.classList.add('is-read');
    markNew(node, c.ids || []);
    node.append(h('div', 'hot__rank', String(i + 1)));

    const body = h('div', 'hot__body');
    const badges = h('div', 'hot__badges');
    if (c.brk) badges.append(badge('Nóng', 'badge--hot'));
    badges.append(verifiedBadge(c));
    const intl = ms.filter((a) => a.region === 'intl').length;
    badges.append(badge(intl * 2 > ms.length ? 'Quốc tế' : 'Trong nước', 'badge--muted'));
    if (lead.lang === 'en') badges.append(badge('EN', 'badge--en'));
    const title = h('h2', 'hot__title');
    title.append(articleLink(lead));
    body.append(badges, title);
    if (lead.summary) body.append(h('p', 'hot__sum', lead.summary));
    const meta = h('div', 'meta');
    meta.append(timeEl(c.first, 'Đưa tin đầu tiên '), h('span', null, '·'), timeEl(c.last, 'cập nhật '),
      h('span', null, '·'), h('span', null, `${c.n} bài`));
    if (lead.lang === 'en') meta.append(h('span', null, '·'), translateBtn(lead));
    meta.append(shareBtn(lead));
    body.append(meta);
    node.append(body);
    const img = thumb(lead.image, 'hot__thumb');
    if (img) node.append(img);

    const foot = h('div', 'hot__foot');
    const chips = h('div', 'chips');
    for (const sid of c.s) {
      const a = ms.find((x) => x.sid === sid);
      if (!a) continue;
      const chip = articleLink(a, null, 'chip');
      chip.textContent = '';
      const s = S.sources.get(sid) || {};
      const dot = h('span', 'dot');
      dot.style.setProperty('--c', s.color || '#888');
      chip.style.setProperty('--c', s.color || '#888');
      chip.append(dot, document.createTextNode(s.short || sid));
      chip.title = a.title;
      chips.append(chip);
    }
    foot.append(chips);
    if (ms.length > 1) {
      const open = S.expanded.has(c.cid);
      const tog = h('button', 'link-btn hot__more', open ? 'Thu gọn' : `Xem ${ms.length} bài từ các báo`);
      tog.type = 'button';
      tog.setAttribute('aria-expanded', String(open));
      tog.addEventListener('click', () => {
        if (S.expanded.has(c.cid)) S.expanded.delete(c.cid); else S.expanded.add(c.cid);
        render();
      });
      foot.append(tog);
      if (open) {
        const ul = h('ul', 'related');
        for (const a of ms) {
          const li = h('li');
          li.append(srcTag(a.sid), articleLink(a), timeEl(a.ts));
          ul.append(li);
        }
        foot.append(ul);
      }
    }
    node.append(foot);
    return node;
  }

  function renderCounts() {
    const hot = visibleHot().length;
    $('#cnt-hot').textContent = hot ? String(hot) : '';
    const hourAgo = now() - 3600e3;
    let lastHour = 0;
    for (const a of S.articles.values()) if (a.ts >= hourAgo && !S.off.has(a.sid)) lastHour++;
    $('#cnt-latest').textContent = lastHour ? `+${lastHour}` : '';
    $('#cnt-latest').title = `${lastHour} tin trong 1 giờ qua`;
  }

  function renderBreaking() {
    const list = S.breaking.map((cid) => S.clusters.get(cid)).filter((c) => c && clusterVisible(c, true));
    const bar = $('#breaking');
    if (!list.length) { bar.hidden = true; return; }
    const c = list[S.breakingIdx % list.length];
    const lead = S.articles.get(c.lead);
    if (!lead) { bar.hidden = true; return; }
    const a = $('#breakingLink');
    a.textContent = lead.title;
    if (isHttp(lead.link)) a.href = lead.link;
    a.dataset.id = lead.id;
    $('#breakingMeta').textContent = `${c.s.length} nguồn xác thực · ${timeAgo(c.first)}` +
      (list.length > 1 ? ` · ${(S.breakingIdx % list.length) + 1}/${list.length}` : '');
    bar.hidden = false;
    updateHeaderHeight();
  }

  function renderRank() {
    const ol = $('#rank');
    const cs = visibleHot().slice(0, 8);
    ol.replaceChildren();
    if (!cs.length) {
      ol.append(h('li', 'empty-note', S.loaded ? 'Chưa có sự kiện được nhiều nguồn cùng đưa tin.' : 'Đang tải…'));
      return;
    }
    for (const c of cs) {
      const lead = S.articles.get(c.lead);
      if (!lead) continue;
      const li = h('li', c.brk ? 'is-breaking' : '');
      li.append(articleLink(lead), h('small', null, `${c.s.length} nguồn · ${timeAgo(c.first)}`));
      ol.append(li);
    }
  }

  function renderStats() {
    const dl = $('#stats');
    const srcs = [...S.sources.values()];
    const ok = srcs.filter((s) => s.status === 'ok' || s.status === 'partial').length;
    const lats = srcs.map((s) => s.latencyMs).filter((x) => x != null).sort((a, b) => a - b);
    const med = lats.length ? lats[Math.floor(lats.length / 2)] : null;
    const hourAgo = now() - 3600e3;
    let total = 0;
    let lastHour = 0;
    for (const a of S.articles.values()) {
      if (S.off.has(a.sid)) continue;
      total++;
      if (a.ts >= hourAgo) lastHour++;
    }
    const rows = [
      ['Nguồn đang hoạt động', srcs.length ? `${ok}/${srcs.length}` : '—'],
      ['Tin trong 72 giờ', fmtNum(total)],
      ['Tin trong 1 giờ qua', fmtNum(lastHour)],
      ['Sự kiện xác thực chéo', fmtNum(S.hot.length)],
      ['Độ trễ phát hiện (trung vị)', med == null ? 'đang đo…' : dur(med)],
    ];
    dl.replaceChildren();
    for (const [k, v] of rows) dl.append(h('dt', null, k), h('dd', null, v));
    dl.lastChild.title = 'Thời gian từ lúc tòa soạn đăng bài đến khi ứng dụng phát hiện, tính từ khi máy chủ khởi động';
  }

  // ---------- bộ lọc nguồn (thanh bên)
  const filterRows = new Map();
  function renderSourceFilters() {
    for (const s of S.sources.values()) {
      let row = filterRows.get(s.id);
      if (!row) {
        const li = h('li');
        const label = h('label');
        const input = h('input');
        input.type = 'checkbox';
        input.addEventListener('change', () => {
          if (input.checked) S.off.delete(s.id); else S.off.add(s.id);
          store.set('off', [...S.off]);
          S.limit = PAGE;
          render();
        });
        const dot = h('span', 'dot');
        dot.style.setProperty('--c', s.color);
        const name = h('span', 'src-name', s.short);
        name.title = `${s.name} · ${s.kind} · ${s.country}`;
        const count = h('span', 'src-count');
        const health = h('span', 'health');
        label.append(input, dot, name, count, health);
        li.append(label);
        (s.region === 'vn' ? $('#srcVn') : $('#srcIntl')).append(li);
        row = { li, input, count, health };
        filterRows.set(s.id, row);
      }
      const on = !S.off.has(s.id);
      row.input.checked = on;
      row.li.classList.toggle('is-off', !on);
      row.count.textContent = fmtNum(s.count);
      row.count.title = `${s.count} tin trong 72 giờ, ${s.lastHour} tin trong 1 giờ qua`;
      row.health.className = 'health ' + s.status;
      row.health.title = { ok: 'Đang hoạt động', partial: 'Một số kênh lỗi', error: 'Lỗi: ' + (s.error || ''), pending: 'Đang chờ quét' }[s.status] || '';
    }
  }

  // ---------- trang nguồn & kiểm duyệt
  let sv = null;
  function renderSourcesView() {
    const root = $('#sourcesView');
    const srcs = [...S.sources.values()];
    const nVn = srcs.filter((s) => s.region === 'vn').length;
    const rejected = srcs.reduce((t, s) => t + (s.rejected || 0), 0);
    if (!sv) {
      sv = {};
      root.append(h('h2', 'section-title', 'Quy trình kiểm duyệt 5 lớp'));
      const ol = h('ol', 'steps');
      const step = (title, text) => { const li = h('li'); li.append(h('strong', null, title)); const p = h('span', null, text); li.append(p); ol.append(li); return p; };
      sv.s1 = step('Danh sách trắng nguồn tin', '');
      sv.s2 = step('Xác minh tên miền', '');
      step('Kiểm tra dữ liệu', 'Bắt buộc có tiêu đề, liên kết hợp lệ và thời gian đăng. Tin quá 72 giờ bị bỏ; giờ đăng sai (ở tương lai) được thay bằng giờ phát hiện.');
      step('Làm sạch nội dung', 'Loại bỏ toàn bộ mã HTML và script, chỉ hiển thị văn bản thuần, chống chèn mã độc hay quảng cáo trá hình.');
      sv.s5 = step('Xác thực chéo', '');
      root.append(ol);
      root.append(h('p', 'note', 'Ứng dụng không tự viết, biên tập hay thẩm định nội dung từng bài. Độ tin cậy dựa trên trách nhiệm pháp lý của các tòa soạn chính thống và việc đối chiếu chéo giữa nhiều tòa soạn. Bấm vào tin để đọc ngay trong ứng dụng: bài được tải trực tiếp từ trang của tòa soạn (chỉ tên miền chính thức), luôn ghi nguồn và có nút mở bài gốc.'));
      root.append(h('h2', 'section-title', 'Tình trạng nguồn (cập nhật trực tiếp)'));
      const wrap = h('div', 'table-wrap');
      const table = h('table');
      const thead = h('thead');
      const tr = h('tr');
      for (const [t, num] of [['Nguồn', 0], ['Loại', 0], ['Trạng thái', 0], ['Quét mỗi', 1], ['Tin 72 giờ', 1], ['Trong 1 giờ', 1], ['Độ trễ phát hiện', 1], ['Phản hồi', 1], ['Lượt quét', 1], ['Bị loại', 1]]) {
        tr.append(h('th', num ? 'num' : '', t));
      }
      thead.append(tr);
      sv.tbody = h('tbody');
      table.append(thead, sv.tbody);
      wrap.append(table);
      root.append(wrap);
    }
    sv.s1.textContent = `Chỉ nhận tin từ ${nVn} cơ quan báo chí được cấp phép tại Việt Nam và ${srcs.length - nVn} cơ quan báo chí, hãng tin quốc tế lớn. Không lấy tin từ mạng xã hội, blog hay trang không rõ nguồn gốc.`;
    sv.s2.textContent = `Mỗi bài phải dẫn về đúng tên miền chính thức của tòa soạn. Bài có liên kết lạ bị loại ngay (đã loại ${fmtNum(rejected)} bài kể từ khi khởi động).`;
    sv.s5.textContent = `Tự động đối chiếu tiêu đề giữa các tòa soạn. Tin được từ 2 nguồn độc lập trở lên cùng đưa mới gắn nhãn “Xác thực chéo”; từ ${S.meta.breakingMinSources || 3} nguồn trong 4 giờ được gắn nhãn “Nóng”.`;
    const order = srcs.sort((a, b) => (a.region === b.region ? b.count - a.count : a.region === 'vn' ? -1 : 1));
    const rows = order.map((s) => {
      const tr = h('tr');
      const name = h('td');
      name.append(srcTag(s.id));
      const home = h('a', 'sub', s.domains.join(', '));
      if (isHttp(s.homepage)) { home.href = s.homepage; home.target = '_blank'; home.rel = 'noopener noreferrer'; }
      name.append(home);
      const kind = h('td', null, s.kind);
      kind.append(h('span', 'sub', s.country));
      const st = h('td');
      const label = { ok: 'Hoạt động', partial: 'Một phần', error: 'Lỗi', pending: 'Đang chờ' }[s.status] || s.status;
      const pill = h('span', 'pill ' + s.status);
      const hd = h('span', 'health ' + s.status);
      pill.append(hd, document.createTextNode(label));
      st.append(pill);
      if (s.error) st.append(h('span', 'sub', s.error));
      else if (s.lastCheck) st.append(timeEl(s.lastCheck, 'quét '));
      if (st.lastChild.tagName === 'TIME') st.lastChild.className = 'sub';
      const lat = h('td', 'num', s.latencySamples ? dur(s.latencyMs) : '—');
      lat.title = s.latencySamples ? `Trung vị của ${s.latencySamples} tin mới phát hiện` : 'Chưa có tin mới kể từ khi máy chủ khởi động';
      const rej = h('td', 'num', fmtNum(s.rejected));
      if (s.rejected) rej.title = Object.entries(s.rejectReasons).map(([k, v]) => `${k}: ${v}`).join('\n');
      const checks = h('td', 'num', fmtNum(s.checks));
      checks.title = `${s.notModified} lần không đổi (304), ${s.feeds} kênh RSS`;
      tr.append(name, kind, st, h('td', 'num', `${s.interval} giây`), h('td', 'num', fmtNum(s.count)),
        h('td', 'num', fmtNum(s.lastHour)), lat, h('td', 'num', s.respMs == null ? '—' : `${s.respMs} ms`), checks, rej);
      return tr;
    });
    sv.tbody.replaceChildren(...rows);
  }

  // ------------------------------------------------------------ đọc bài ngay trong ứng dụng
  // Bấm vào tin: mở khung đọc phủ lên danh sách (danh sách giữ nguyên vị trí cuộn bên dưới).
  // Máy chủ tải bài từ trang của tòa soạn và trả về các khối văn bản thuần; ở đây chỉ gán
  // textContent / src ảnh, không chèn HTML. Nút Quay lại của điện thoại/trình duyệt đóng khung đọc.
  const RD_SIZES = [16, 18, 20, 22];
  const R = { a: null, ctrl: null, from: null, el: null, cache: new Map(), size: store.get('rdSize', 1) };
  const BEHIND = '.topbar, #breaking, .layout, .footer, #newPill';
  const hostOf = (u) => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch { return ''; } };
  const docFromUrl = () => (history.state && history.state.doc) || (/^#doc=([\w-]+)$/.exec(location.hash) || [])[1] || null;

  function setDocTitle() {
    const base = R.a ? `${R.a.title} · ${APP_TITLE}` : APP_TITLE;
    document.title = S.hiddenNew ? `(${S.hiddenNew}) ${base}` : base;
  }
  function applyReaderSize() {
    R.size = Math.min(Math.max(Number(R.size) || 0, 0), RD_SIZES.length - 1);
    $('#reader').style.setProperty('--rd-fs', RD_SIZES[R.size] + 'px');
  }

  function openReader(a, opts = {}) {
    if (!a) return;
    const wasOpen = !!R.a;
    if (!opts.fromHistory) {
      if (wasOpen) history.replaceState({ doc: a.id }, '', '#doc=' + a.id);
      else history.pushState({ doc: a.id }, '', '#doc=' + a.id);
    }
    if (!wasOpen) R.from = opts.from || document.activeElement;
    R.a = a;
    markRead(a.id);
    const box = $('#reader');
    box.hidden = false;
    document.documentElement.classList.add('reader-open');
    for (const el of $$(BEHIND)) el.inert = true;
    renderReader(a);
    const sc = $('#rdScroll');
    sc.scrollTop = 0;
    $('#rdProgress').style.transform = 'scaleX(0)';
    sc.focus({ preventScroll: true });
    setDocTitle();
    loadArticle(a);
  }

  function closeReader(fromHistory) {
    if (!R.a) return;
    // Mở bằng pushState thì lùi lịch sử (popstate sẽ gọi lại hàm này), để nút Quay lại không bị "thừa" một bước.
    if (!fromHistory && history.state && history.state.doc) { history.back(); return; }
    if (R.ctrl) R.ctrl.abort();
    R.a = null;
    R.ctrl = null;
    $('#reader').hidden = true;
    $('#rdDoc').replaceChildren();
    document.documentElement.classList.remove('reader-open');
    for (const el of $$(BEHIND)) el.inert = false;
    if (/^#doc=/.test(location.hash)) history.replaceState(null, '', '#' + S.tab);
    const back = R.from;
    R.from = null;
    if (back && back.isConnected && back.focus) back.focus({ preventScroll: true });
    setDocTitle();
  }

  function readerImg(src, alt, eager) {
    const img = h('img');
    img.decoding = 'async';
    img.loading = eager ? 'eager' : 'lazy';
    img.referrerPolicy = 'no-referrer';
    img.alt = alt || '';
    img.addEventListener('error', () => (img.closest('figure') || img).remove(), { once: true });
    img.src = src;
    return img;
  }

  function setHero(src, cap) {
    const fig = R.el.hero;
    fig.replaceChildren();
    fig.hidden = !isHttp(src);
    if (fig.hidden) return;
    fig.append(readerImg(src, cap, true));
    if (cap) fig.append(h('figcaption', null, cap));
  }

  function skeleton() {
    const box = h('div', 'rd-skel');
    box.setAttribute('role', 'status');
    box.append(h('span', 'sr-only', 'Đang tải nội dung bài…'));
    for (const w of [100, 97, 99, 64, 0, 100, 95, 98, 88, 40]) {
      const line = h('span', w ? 'rd-skel__line' : 'rd-skel__gap');
      if (w) line.style.width = w + '%';
      box.append(line);
    }
    return box;
  }

  function linkBtn(text, href, cls) {
    const el = h('a', 'btn' + (cls ? ' ' + cls : ''), text);
    if (isHttp(href)) el.href = href;
    return el;
  }

  function renderReader(a) {
    const s = S.sources.get(a.sid) || {};
    $('#rdWhere').replaceChildren(srcTag(a.sid), h('span', 'reader__host', hostOf(a.link)));
    const orig = $('#rdOrig');
    if (isHttp(a.link)) orig.href = a.link; else orig.removeAttribute('href');
    const tr = $('#rdTranslate');
    tr.hidden = a.lang !== 'en' || !isHttp(a.link);
    if (!tr.hidden) tr.href = translateUrl(a);

    const head = h('header', 'rd-head');
    const meta = h('div', 'meta');
    meta.append(srcTag(a.sid), timeEl(a.ts));
    const c = S.clusters.get(a.cid);
    if (c && c.s.length >= 2) {
      if (c.brk) meta.append(badge('Nóng', 'badge--hot'));
      meta.append(verifiedBadge(c));
    }
    if (a.lang === 'en') meta.append(badge('EN', 'badge--en'));
    const title = h('h1', 'rd-title', a.title);
    title.id = 'rdTitle';
    const lead = h('p', 'rd-lead', a.summary || '');
    lead.hidden = !a.summary;
    const byline = h('p', 'rd-byline');
    byline.hidden = true;
    head.append(meta, title, lead, byline);

    const hero = h('figure', 'rd-hero');
    const body = h('div', 'rd-body');
    body.setAttribute('aria-busy', 'true');
    body.append(skeleton());

    const end = h('footer', 'rd-end');
    const credit = h('p', null, `Nguồn: ${s.name || srcName(a.sid)}. Nội dung thuộc bản quyền của tòa soạn; ứng dụng chỉ trình bày lại phần chữ và ảnh của bài cho dễ đọc, không biên tập hay thay đổi nội dung.`);
    end.append(credit);
    const row = h('div', 'rd-actions');
    row.append(linkBtn(`Xem bài gốc tại ${hostOf(a.link) || 'trang của tòa soạn'}`, a.link));
    if (a.lang === 'en') row.append(linkBtn('Dịch sang tiếng Việt', translateUrl(a)));
    end.append(row);

    const doc = $('#rdDoc');
    doc.lang = a.lang === 'en' ? 'en' : 'vi';
    doc.replaceChildren(head, hero, body, end);
    const more = sameEvent(a);
    if (more) doc.append(more);
    R.el = { lead, byline, hero, body, credit, src: s.name || srcName(a.sid) };
    setHero(a.image, '');
  }

  const bigrams = (s) => {
    const w = fold(s).match(/[a-z0-9]+/g) || [];
    return w.slice(1).map((x, i) => w[i] + ' ' + x);
  };
  // Hai đoạn gần như trùng nhau (tóm tắt trong bản tin thường là đoạn mở bài bị cắt ngắn).
  function nearDup(p, q) {
    let x = bigrams(p), y = bigrams(q);
    if (x.length > y.length) [x, y] = [y, x];
    if (x.length < 6) return false;
    const ys = new Set(y);
    return x.filter((g) => ys.has(g)).length >= 0.75 * x.length;
  }

  function sameEvent(a) {
    const c = S.clusters.get(a.cid);
    if (!c) return null;
    const others = members(c).filter((x) => x.id !== a.id).sort((x, y) => x.ts - y.ts);
    if (!others.length) return null;
    const sec = h('section', 'rd-more');
    sec.append(h('h2', null, `Cùng sự kiện · ${c.s.length} cơ quan báo chí đưa tin`));
    const ul = h('ul', 'related');
    for (const x of others) {
      const li = h('li');
      li.append(srcTag(x.sid), articleLink(x), timeEl(x.ts));
      ul.append(li);
    }
    sec.append(ul);
    return sec;
  }

  async function loadArticle(a, fresh) {
    if (R.ctrl) { R.ctrl.abort(); R.ctrl = null; }
    let res = fresh ? null : R.cache.get(a.link);
    if (!res) {
      const ctrl = new AbortController();
      R.ctrl = ctrl;
      const timer = setTimeout(() => ctrl.abort(), 25e3);
      try {
        const r = await fetch('/api/read?u=' + encodeURIComponent(a.link) + (fresh ? '&fresh=1' : ''), { signal: ctrl.signal });
        res = await r.json();
      } catch {
        res = { ok: false, code: 'net', error: ctrl.signal.aborted ? 'Trang của tòa soạn phản hồi quá lâu.' : 'Không kết nối được máy chủ của ứng dụng.' };
      } finally {
        clearTimeout(timer);
      }
      if (R.ctrl !== ctrl) return;   // đã đóng khung đọc hoặc chuyển sang bài khác
      R.ctrl = null;
      if (res.ok) {
        R.cache.set(a.link, res);
        if (R.cache.size > 40) R.cache.delete(R.cache.keys().next().value);
      }
    }
    if (R.a === a) showArticle(a, res);
  }

  function showArticle(a, res) {
    const { lead, byline, body, credit, src } = R.el;
    body.removeAttribute('aria-busy');
    if (!res.ok) {
      body.replaceChildren(readerError(a, res));
      credit.textContent = `Nguồn: ${src}. Tiêu đề, tóm tắt và ảnh lấy từ kênh tin chính thức của tòa soạn.`;
      return;
    }
    const first = (res.blocks || [])[0];
    if (res.lead) { lead.textContent = res.lead; lead.hidden = false; }
    else if (!lead.hidden && first && first.t === 'p' && nearDup(lead.textContent, first.x)) lead.hidden = true;
    const bits = [];
    if (res.author) bits.push(res.author);
    if (res.words > 60) bits.push(`khoảng ${Math.max(1, Math.round(res.words / 230))} phút đọc`);
    byline.textContent = bits.join(' · ');
    byline.hidden = !bits.length;
    setHero(res.image || (res.images ? null : a.image), res.imageCap);
    const frag = document.createDocumentFragment();
    for (const b of res.blocks || []) {
      const n = blockNode(b, a);
      if (n) frag.append(n);
    }
    if ((res.chars || 0) < 500) {
      const note = h('p', 'rd-note');
      note.append(document.createTextNode('Bài này chủ yếu là video hoặc ảnh, phần chữ ngắn. '));
      const go = h('a', null, 'Xem đầy đủ tại trang gốc');
      if (isHttp(a.link)) go.href = a.link;
      note.append(go);
      frag.append(note);
    }
    body.replaceChildren(frag);
  }

  function blockNode(b, a) {
    switch (b.t) {
      case 'h': return h('h2', null, b.x);
      case 'q': return h('blockquote', null, b.x);
      case 'img': {
        if (!isHttp(b.src)) return null;
        const fig = h('figure');
        fig.append(readerImg(b.src, b.cap));
        if (b.cap) fig.append(h('figcaption', null, b.cap));
        return fig;
      }
      case 'list': {
        const l = h(b.o ? 'ol' : 'ul');
        for (const x of b.items || []) l.append(h('li', null, x));
        return l;
      }
      case 'table': {
        const wrap = h('div', 'rd-table');
        const t = h('table');
        const tb = h('tbody');
        for (const row of b.rows || []) {
          const tr = h('tr');
          for (const cell of row) tr.append(h('td', null, cell));
          tb.append(tr);
        }
        t.append(tb);
        wrap.append(t);
        return wrap;
      }
      case 'media': {
        const box = h('div', 'rd-media');
        box.append(icon('play'), h('span', null, b.cap || 'Video hoặc nội dung nhúng'));
        const go = h('a', null, 'Xem tại trang gốc');
        if (isHttp(a.link)) go.href = a.link;
        box.append(go);
        return box;
      }
      default:
        return b.x ? h('p', b.b ? 'rd-strong' : b.c ? 'rd-cap' : null, b.x) : null;
    }
  }

  function readerError(a, res) {
    const box = h('div', 'rd-error');
    box.append(h('strong', null, res.error || 'Chưa tải được nội dung bài.'));
    const c = S.clusters.get(a.cid);
    const others = c ? members(c).filter((x) => x.id !== a.id).length : 0;
    box.append(h('p', null, 'Bạn vẫn có thể đọc bài trên trang của tòa soạn' +
      (others ? ', hoặc đọc tin này từ báo khác ở cuối trang.' : '.')));
    const row = h('div', 'rd-actions');
    const go = linkBtn(`Đọc tại ${hostOf(a.link) || 'trang gốc'}`, a.link, 'btn--primary');
    go.prepend(icon('external'));
    row.append(go);
    if (['fetch', 'busy', 'net'].includes(res.code)) {
      const again = h('button', 'btn', 'Thử lại');
      again.type = 'button';
      again.addEventListener('click', () => { if (R.a === a) { renderReader(a); loadArticle(a, true); } });
      row.append(again);
    }
    box.append(row);
    return box;
  }

  // ------------------------------------------------------------ trạng thái trực tiếp
  function updateLive() {
    const live = $('#live');
    live.classList.toggle('is-on', S.connected);
    live.classList.toggle('is-off', !S.connected);
    let text;
    if (!S.connected) text = 'Mất kết nối, đang thử lại…';
    else if (S.meta.lastPoll) {
      const s = Math.max(0, Math.round((now() - S.meta.lastPoll) / 1000));
      text = `Trực tiếp · quét nguồn ${s < 2 ? 'vừa xong' : s + ' giây trước'}`;
    } else text = 'Trực tiếp';
    $('#liveText').textContent = text;
    live.title = S.connected ? 'Đang nhận tin theo thời gian thực từ máy chủ' : 'Không kết nối được máy chủ';
  }
  function tickTimes() {
    for (const t of $$('time[data-ts]')) t.textContent = (t.dataset.prefix || '') + timeAgo(Number(t.dataset.ts));
  }
  function pruneOld() {
    const cutoff = now() - RETENTION_MS;
    let removed = false;
    for (const [id, a] of S.articles) if (a.ts < cutoff) { S.articles.delete(id); removed = true; }
    if (removed) { S.sorted = null; scheduleRender(); }
  }
  function updateHeaderHeight() {
    const hh = $('.topbar').offsetHeight;
    document.documentElement.style.setProperty('--header-h', hh + 'px');
  }

  // ------------------------------------------------------------ chủ đề sáng / tối
  function applyTheme(t) {
    document.documentElement.dataset.theme = t;
    $('#btnTheme').title = t === 'dark' ? 'Chuyển sang giao diện sáng' : 'Chuyển sang giao diện tối';
  }

  // ------------------------------------------------------------ sự kiện người dùng
  function setTab(tab) {
    if (!TABS[tab]) return;
    S.tab = tab;
    S.limit = PAGE;
    S.away = 0;
    $('#newPill').hidden = true;
    store.set('tab', tab);
    history.replaceState(null, '', '#' + tab);
    window.scrollTo(0, 0);
    closeFilters();
    render();
  }
  function openFilters() {
    $('#sidebar').classList.add('is-open');
    $('#scrim').hidden = false;
    $('#btnFilters').setAttribute('aria-expanded', 'true');
  }
  function closeFilters() {
    $('#sidebar').classList.remove('is-open');
    $('#scrim').hidden = true;
    $('#btnFilters').setAttribute('aria-expanded', 'false');
  }
  function markRead(id) {
    if (!id) return;
    S.read.add(id);
    if (S.read.size > 4000) S.read = new Set([...S.read].slice(-3000));
    store.set('read', [...S.read]);
    for (const el of $$(`#list a[data-id="${id}"]`)) {
      const card = el.closest('.item, .hot');
      if (card && (card.classList.contains('item') || card.dataset.id === id)) card.classList.add('is-read');
    }
  }
  function syncControls() {
    $$('#langSeg button').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.lang === S.lang)));
    $('#onlyVerified').checked = !!S.verified;
    const nb = $('#btnNotify');
    nb.setAttribute('aria-pressed', String(!!S.notify));
    nb.title = S.notify ? 'Đang bật thông báo tin nóng (bấm để tắt)' : 'Bật thông báo và âm báo khi có tin nóng';
  }

  function toast(text) {
    let t = $('#toast');
    if (!t) {
      t = h('div', 'newpill toast');
      t.id = 'toast';
      t.setAttribute('role', 'status');
      document.body.append(t);
    }
    t.textContent = text;
    t.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { t.hidden = true; }, 3500);
  }

  function bind() {
    $('#tabs').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-tab]');
      if (b) setTab(b.dataset.tab);
    });
    document.addEventListener('click', (e) => {
      const go = e.target.closest('[data-goto]');
      if (go) setTab(go.dataset.goto);
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) {
        const a = e.target.closest('a[data-id]');
        if (a) markRead(a.dataset.id);   // mở tab mới theo ý người dùng (Ctrl/giữa chuột)
        return;
      }
      // Bấm vào tin (tiêu đề, nguồn, tin cùng sự kiện, dải tin nóng...): đọc ngay trong tab này.
      let link = e.target.closest('a[data-id]');
      let art = link && S.articles.get(link.dataset.id);
      if (!art) {
        const card = e.target.closest('.hot__sum, .hot__thumb') && e.target.closest('.hot');
        art = card && S.articles.get(card.dataset.id);
        link = card && card.querySelector('.hot__title a');
      }
      if (!art) return;
      e.preventDefault();
      openReader(art, { from: link });
    });
    window.addEventListener('popstate', () => {
      const id = docFromUrl();
      const art = id && S.articles.get(id);
      if (art) {
        // Dán thẳng liên kết "#doc=..." khi ứng dụng đang mở: gắn trạng thái để nút Quay lại vẫn về danh sách.
        if (!(history.state && history.state.doc)) history.replaceState({ doc: art.id }, '', '#doc=' + art.id);
        openReader(art, { fromHistory: true });
      } else {
        closeReader(true);
        if (id) history.replaceState(null, '', '#' + S.tab);
      }
    });
    $('#rdBack').addEventListener('click', () => closeReader());
    $('#rdShare').addEventListener('click', () => { if (R.a) shareArticle(R.a); });
    $('#rdFont').addEventListener('click', () => {
      R.size = (R.size + 1) % RD_SIZES.length;
      store.set('rdSize', R.size);
      applyReaderSize();
      toast(`Cỡ chữ ${RD_SIZES[R.size]} px`);
    });
    $('#rdScroll').addEventListener('scroll', () => {
      const sc = $('#rdScroll');
      const max = sc.scrollHeight - sc.clientHeight;
      $('#rdProgress').style.transform = `scaleX(${max > 0 ? Math.min(1, sc.scrollTop / max) : 0})`;
    }, { passive: true });
    let qTimer = null;
    $('#q').addEventListener('input', (e) => {
      clearTimeout(qTimer);
      qTimer = setTimeout(() => {
        S.q = fold(e.target.value.trim());
        S.limit = PAGE;
        if (S.tab === 'sources') setTab('latest'); else render();
      }, 140);
    });
    $('#q').addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { e.target.value = ''; S.q = ''; render(); e.target.blur(); }
    });
    document.addEventListener('keydown', (e) => {
      if (R.a) {
        if (e.key === 'Escape') { e.preventDefault(); closeReader(); }
        return;
      }
      if (e.key === '/' && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
        e.preventDefault();
        $('#q').focus();
      }
      if (e.key === 'Escape') closeFilters();
    });
    $('#langSeg').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-lang]');
      if (!b) return;
      S.lang = b.dataset.lang;
      store.set('lang', S.lang);
      S.limit = PAGE;
      syncControls();
      render();
    });
    $('#onlyVerified').addEventListener('change', (e) => {
      S.verified = e.target.checked;
      store.set('verified', S.verified);
      S.limit = PAGE;
      render();
    });
    $$('[data-toggle-group]').forEach((btn) => btn.addEventListener('click', () => {
      const group = [...S.sources.values()].filter((s) => s.region === btn.dataset.toggleGroup).map((s) => s.id);
      const allOn = group.every((id) => !S.off.has(id));
      for (const id of group) { if (allOn) S.off.add(id); else S.off.delete(id); }
      store.set('off', [...S.off]);
      S.limit = PAGE;
      render();
    }));
    $('#btnMore').addEventListener('click', () => { S.limit += PAGE; render(); });
    if ('IntersectionObserver' in window) {
      new IntersectionObserver((entries) => {
        if (entries.some((en) => en.isIntersecting) && !$('#more').hidden) { S.limit += PAGE; render(); }
      }, { rootMargin: '600px' }).observe($('#more'));
    }
    $('#newPill').addEventListener('click', () => {
      window.scrollTo({ top: 0, behavior: 'smooth' });
      S.away = 0;
      $('#newPill').hidden = true;
    });
    window.addEventListener('scroll', () => {
      if (window.scrollY < 160 && S.away) { S.away = 0; $('#newPill').hidden = true; }
    }, { passive: true });
    $('#btnFilters').addEventListener('click', openFilters);
    $('#btnCloseFilters').addEventListener('click', closeFilters);
    $('#scrim').addEventListener('click', closeFilters);
    $('#btnTheme').addEventListener('click', () => {
      const t = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      store.set('theme', t);
      applyTheme(t);
    });
    $('#btnNotify').addEventListener('click', async () => {
      if (S.notify) {
        S.notify = false;
        store.set('notify', false);
        syncControls();
        toast('Đã tắt thông báo tin nóng');
        return;
      }
      beep(); // mở khóa âm thanh bằng thao tác của người dùng
      let perm = 'unsupported';
      if ('Notification' in window) {
        perm = Notification.permission === 'default' ? await Notification.requestPermission() : Notification.permission;
      }
      S.notify = true;
      store.set('notify', true);
      syncControls();
      toast(perm === 'granted' ? 'Đã bật: sẽ có thông báo và âm báo khi có tin nóng'
        : 'Trình duyệt chặn thông báo, chỉ bật âm báo khi có tin nóng');
    });
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) { S.hiddenNew = 0; setDocTitle(); watchdog(); }
    });
    window.addEventListener('online', watchdog);
    // Rời trang (mở bài gốc ngay trong tab): đóng kết nối để trình duyệt giữ nguyên trang trong bộ nhớ,
    // bấm Quay lại là về đúng chỗ đang xem; nếu trang phải tải lại thì nhớ vị trí cuộn để khôi phục.
    window.addEventListener('pagehide', () => {
      if (es) { es.close(); es = null; }
      try { sessionStorage.setItem('tn.pos', JSON.stringify({ tab: S.tab, y: window.scrollY, limit: S.limit })); } catch { /* bỏ qua */ }
    });
    window.addEventListener('pageshow', (e) => { if (e.persisted) connect(); });
    window.addEventListener('hashchange', () => { const t = location.hash.slice(1); if (TABS[t] && t !== S.tab) setTab(t); });
    if ('ResizeObserver' in window) new ResizeObserver(updateHeaderHeight).observe($('.topbar'));
    window.addEventListener('resize', updateHeaderHeight);
  }

  // ------------------------------------------------------------ khởi động
  function init() {
    const saved = store.get('theme', null);
    applyTheme(saved || (window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'));
    if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
    applyReaderSize();
    bind();
    syncControls();
    updateHeaderHeight();
    render();
    connect();
    setInterval(updateLive, 1000);
    setInterval(watchdog, 10e3);
    setInterval(tickTimes, 30e3);
    setInterval(() => { S.breakingIdx++; renderBreaking(); }, 8000);
    setInterval(pruneOld, 5 * 60e3);
  }
  init();
})();
