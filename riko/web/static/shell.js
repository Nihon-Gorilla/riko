// 舞台の土台: 上の帯・字幕・ログ・パネル・入力欄。
// 機能（チャット・キャラ・声など）はこの土台に「足す」だけにして、互いに直接さわらない。
// ほかのアプリ（開発版など）も、同じ土台にボタンやパネルを足して使える。
//
//   const ui = createShell();
//   ui.addButton({ label: '👥 キャラ', onClick: () => ui.panel('chars').toggle() });
//   ui.panel('chars', { side: 'left', title: 'キャラ' }).body.innerHTML = '…';
//   ui.caption.set('リコ', '…'); ui.log.add('char', 'リコ', '…');
//   ui.input.onSend(async (text) => { … });

export const $ = (id) => document.getElementById(id);
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function el(tag, attrs = {}, parent = null) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'text') e.textContent = v;
    else if (k === 'html') e.innerHTML = v;
    else if (k === 'class') e.className = v;
    else e.setAttribute(k, v);
  }
  if (parent) parent.appendChild(e);
  return e;
}

/** 字幕（いちばん新しい返事）と、その下の「自分の声」の行。公開版・開発版で共通。
 *  #capStack・#caption・#youCap があればそれを使い、無ければ作る（開発版は自分の HTML のものを使う）。
 *    const cap = createCaption();
 *    cap.set('リコ', '…', { kind: 'jikkyo' });  // kind: '' | 'jikkyo'（実況の独り言）| 'inner'（心の声）
 *    cap.done();                                  // 言い終わった → 読める長さだけ残して消す
 *    cap.you('🎙 あなた: …');                     // 自分の声の行（6 秒で消える） */
export function createCaption(parent = document.body) {
  const stack = $('capStack') || el('div', { id: 'capStack' }, parent);
  const cap = $('caption') || el('div', { id: 'caption', class: 'fade' }, stack);
  let youEl = $('youCap');
  let t = 0, yt = 0;
  const KINDS = ['jikkyo', 'inner'];
  return {
    el: cap,
    /** who: 名前（空なら付けない）。color: 名前の色（みんなでいるときの色分け）。流している間は何度でも呼ぶ */
    set(who, text, { error = false, kind = '', color = '' } = {}) {
      clearTimeout(t);
      cap.innerHTML = '';
      if (who) {
        const n = el('span', { class: 'who', text: who }, cap);
        if (color) n.style.color = color;
      }
      el('span', { class: 't', text }, cap);
      cap.classList.toggle('err', !!error);
      for (const k of KINDS) cap.classList.toggle(k, kind === k);
      cap.classList.remove('fade');
    },
    /** 言い終わったあと、読める長さだけ残して消す（ms を省くと長さから決める） */
    done(ms) {
      clearTimeout(t);
      const len = cap.textContent.length;
      t = setTimeout(() => cap.classList.add('fade'), ms ?? Math.min(20000, 4000 + len * 180));
    },
    /** いつ消すかを呼ぶ側が決める: until() が true を返したら消す（話し終わってから数秒、など） */
    fadeWhen(until, every = 500, first = 2500) {
      clearTimeout(t);
      const tick = () => { if (until()) cap.classList.add('fade'); else t = setTimeout(tick, every); };
      t = setTimeout(tick, first);
    },
    hide() { clearTimeout(t); cap.classList.add('fade'); },
    /** 自分の声の行（聞き取った言葉）。ms たったら消える */
    you(text, { ms = 6000 } = {}) {
      if (!youEl) youEl = el('div', { id: 'youCap', class: 'fade gone' }, stack);
      youEl.textContent = text;
      youEl.classList.remove('gone');
      void youEl.offsetWidth;                         // 表示してからフェードを外す（アニメーションさせる）
      youEl.classList.remove('fade');
      clearTimeout(yt);
      yt = setTimeout(() => { youEl.classList.add('fade'); yt = setTimeout(() => youEl.classList.add('gone'), 450); }, ms);
    },
    hideYou() { clearTimeout(yt); youEl?.classList.add('fade', 'gone'); },
  };
}

/** パネルのまとめ役。公開版・開発版で共通。すでにあるパネルの要素を登録（adopt）すると、
 *  右上の ×・Esc で手前から 1 枚ずつ閉じる・開いている間ボタンを点ける・上の帯が折り返しても上端を下げる を引き受ける。
 *  開け閉めの印は mode で選ぶ: 'class'（.hide クラス。開発版）か 'attr'（hidden 属性。公開版）。
 *  印を直接書き換えても（classList.toggle('hide') など）、ボタンの点灯と onToggle はついてくる。
 *    const panels = createPanels();
 *    const p = panels.adopt($('mem'), { button: $('btnMem') });
 *    p.toggle(); panels.closeFront(); */
export function createPanels({ top = $('top'), minTop = 56 } = {}) {
  const list = [];
  const z = (p) => +getComputedStyle(p.el).zIndex || 0;
  const api = {
    list,
    adopt(box, { button = null, group = '', mode = 'class', close = true, fit = true, onClose = null } = {}) {
      const isOpen = () => (mode === 'attr' ? !box.hidden : !box.classList.contains('hide'));
      const set = (on) => { if (mode === 'attr') box.hidden = !on; else box.classList.toggle('hide', !on); };
      const listeners = [];
      let was = isOpen();
      const p = {
        el: box, button, group, fit,
        get open() { return isOpen(); },
        show() {
          if (group) for (const q of list) if (q !== p && q.group === group) q.hide();
          set(true);
        },
        /** × や Esc で閉じたときだけ onClose を呼ぶ（中から印を書き換えて閉じたときは呼ばない） */
        hide() { if (!isOpen()) return; set(false); onClose?.(); },
        toggle() { isOpen() ? p.hide() : p.show(); },
        onToggle(f) { listeners.push(f); },
      };
      const sync = () => {
        const now = isOpen();
        p.button?.classList.toggle('on', now);
        if (now !== was) { was = now; listeners.forEach((f) => f(now)); }
      };
      new MutationObserver(sync).observe(box, { attributes: true, attributeFilter: ['class', 'hidden'] });
      sync();
      if (close) {                                   // 右上の ×（中身を描き直しても付け直す）
        const addX = () => {
          if (box.querySelector(':scope > .xClose')) return;
          const x = document.createElement('button');
          x.className = 'xClose'; x.textContent = '×'; x.title = '閉じる（Esc）';
          x.onclick = () => p.hide();
          box.prepend(x);
        };
        addX();
        new MutationObserver(addX).observe(box, { childList: true });
      }
      list.push(p);
      if (fit) api.fitTop();
      return p;
    },
    get(box) { return list.find((p) => p.el === box || p.el.id === box); },
    /** いちばん手前の開いているパネルを閉じる（z-index が同じなら、HTML で後ろに書いてあるほう）。閉じたら true */
    closeFront() {
      const shown = list.filter((p) => p.open);
      if (!shown.length) return false;
      const after = (a, b) => !!(a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING);
      shown.reduce((a, b) => (z(b) > z(a) || (z(b) === z(a) && after(a, b)) ? b : a)).hide();
      return true;
    },
    closeAll() { list.forEach((p) => p.hide()); },
    /** 上の帯が折り返して高くなっても、パネルの上端（×）が隠れないように下げる */
    fitTop() {
      if (!top) return;
      const t = Math.max(minTop, Math.round(top.getBoundingClientRect().bottom + 8));
      for (const p of list) if (p.fit) p.el.style.top = t + 'px';
    },
  };
  if (top) new ResizeObserver(() => api.fitTop()).observe(top);
  addEventListener('resize', () => api.fitTop());
  return api;
}

/** 会話のログ（発言を 1 行ずつ足す）。公開版・開発版で共通。
 *  box: 行を足す要素。scroller: スクロールする要素（省くと box）。max: 残す行の数（0 で無制限。古い行から消す）。
 *  行は <div class="it {cls}"><span class="who">名前</span><span class="t">本文</span></div>。色は画面ごとの css で。
 *    const log = createLog($('log'), { max: 200 });
 *    const t = log.add('user', 'あなた', '…');   // 本文の要素を返す（流しながら書き換えられる） */
export function createLog(box, { scroller = box, max = 0 } = {}) {
  const items = () => box.querySelectorAll(':scope > .it');
  return {
    el: box,
    add(cls, who, text) {
      const d = el('div', { class: `it ${cls}` }, box);
      if (who) el('span', { class: 'who', text: who }, d);
      const t = el('span', { class: 't', text }, d);
      if (max) { const its = items(); for (let i = 0; i < its.length - max; i++) its[i].remove(); }
      scroller.scrollTop = scroller.scrollHeight;
      return t;
    },
    /** 行だけを消す（閉じるボタンなど、ほかの要素は残す） */
    clear() { items().forEach((x) => x.remove()); },
    keepBottom() { scroller.scrollTop = scroller.scrollHeight; },
  };
}

/** 入力欄と送信ボタン。公開版・開発版で共通。
 *  #msg・#btnSend があればそれを使い（開発版は 1 行の input）、無ければ #bottom の中に作る（公開版は textarea）。
 *    const input = createInput();
 *    input.onSend(async (text) => { … });   // Enter（変換中は送らない）か送信ボタン。欄は送る前に空にする
 *    input.setStop(() => …);                 // 返事の最中: 送信ボタンを「■ 止める」に（null で戻す） */
export function createInput(parent = document.body) {
  let msg = $('msg'), sendBtn = $('btnSend'), row;
  if (msg) row = msg.parentElement;
  else {
    const bottom = $('bottom') || el('div', { id: 'bottom' }, parent);
    row = el('div', { id: 'inputRow' }, bottom);
    msg = el('textarea', { id: 'msg', rows: '1', placeholder: '話しかける（Enter で送る・Shift+Enter で改行）' }, row);
  }
  if (!sendBtn) sendBtn = el('button', { class: 'primary', id: 'btnSend', text: '送信' }, row);
  const multi = msg.tagName === 'TEXTAREA';
  const fit = () => {                                // 高さは中身に合わせる（textarea のときだけ）
    if (!multi) return;
    msg.style.height = '44px';
    msg.style.height = Math.min(160, msg.scrollHeight + 2) + 'px';
    msg.classList.toggle('tall', msg.scrollHeight + 2 > 160);
  };
  const input = {
    el: msg, button: sendBtn, row,
    _fn: null, _stop: null,
    onSend(fn) { input._fn = fn; },
    /** 打てるか。打てないあいだも欄は消さず、読み取り専用にする（カーソルが外れないように） */
    setReady(ready, placeholder = '') {
      const was = msg.readOnly;
      msg.readOnly = !ready; sendBtn.disabled = !ready;
      msg.placeholder = placeholder || (ready ? '話しかける（Enter で送る・Shift+Enter で改行）' : '返事を待っているところ…');
      if (was && ready && document.activeElement !== msg) msg.focus();
    },
    focus() { msg.focus(); },
    /** 返事の最中: 送信ボタンを「■ 止める」にする（fn を渡す）。null で元に戻す */
    setStop(fn) {
      if (fn) {
        sendBtn.textContent = '■ 止める'; sendBtn.disabled = false; sendBtn.classList.remove('primary');
        sendBtn.title = '返事をここで止める（Esc）'; sendBtn.onclick = fn; input._stop = fn;
      } else {
        sendBtn.textContent = '送信'; sendBtn.classList.add('primary'); sendBtn.title = ''; sendBtn.onclick = send;
        input._stop = null;
      }
    },
    /** 入力欄の左に道具のボタン（🎙 など）を足す */
    addTool({ id = '', label, title = '', onClick }) {
      const b = el('button', { text: label, class: 'tool' });
      if (id) b.id = id;
      if (title) b.title = title;
      b.onclick = onClick;
      row.insertBefore(b, msg);
      return b;
    },
    /** 文字を入れる（声の聞き取りの途中経過・送れなかったときに戻す など） */
    set(text) { msg.value = text; fit(); },
    get value() { return msg.value; },
    /** 打ってある文字を取り出して欄を空にする（ほかのボタンが送るとき） */
    take() { const t = msg.value.trim(); msg.value = ''; fit(); return t; },
    submit() { return send(); },
  };
  const send = async () => {
    const text = msg.value.trim();
    if (!text || msg.readOnly || !input._fn) return;
    msg.value = ''; fit();
    await input._fn(text);
  };
  msg.addEventListener('input', fit);
  sendBtn.onclick = send;
  // Enter で送る。変換中は送らない（isComposing・古い IME の keyCode 229）。textarea は Shift+Enter で改行
  msg.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !(multi && e.shiftKey) && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); send(); }
  });
  return input;
}

export function createShell({ brand = '' } = {}) {
  const body = document.body;
  const top = $('top') || el('div', { id: 'top' }, body);
  if (brand && !top.querySelector('.brand')) el('span', { class: 'brand', text: brand }, top);
  const left = el('div', { class: 'row' }, top);           // 状態の札
  el('span', { class: 'sp' }, top);
  const right = el('div', { class: 'row' }, top);          // ボタン

  const caption = createCaption(body);
  const input = createInput(body);

  const panels = new Map();
  const pm = createPanels({ top });                 // ×・Esc・ボタンの点灯・上端の位置合わせ（開発版と共通）
  const ui = {
    top, left, right, panels: pm,
    /** 状態の札（文字だけ）。cls: 'live' | 'bad' | '' */
    addPill(id, text = '', { onClick = null } = {}) {
      const p = el(onClick ? 'button' : 'span', { class: 'pill', id, text }, left);
      if (onClick) p.onclick = onClick;
      return {
        el: p,
        set(t, cls = '') { p.textContent = t; p.className = 'pill' + (cls ? ' ' + cls : ''); },
      };
    },
    /** 上の帯の右側にボタンを足す（before: そのボタンの前に入れる） */
    addButton({ id = '', label, title = '', onClick, primary = false, before = null }) {
      const b = el('button', { text: label });
      if (id) b.id = id;
      if (title) b.title = title;
      if (primary) b.classList.add('primary');
      b.onclick = onClick;
      right.insertBefore(b, before || null);
      return b;
    },
    /** 上の帯に、ほかの要素（セレクトなど）をそのまま置く */
    addControl(node, before = null) { right.insertBefore(node, before || null); return node; },

    /** パネル（名前で 1 つ）。同じ側には 1 つだけ開く */
    panel(name, { side = 'right', title = '' } = {}) {
      if (panels.has(name)) return panels.get(name);
      const box = el('div', { class: `panel ${side}`, id: `panel-${name}`, hidden: '' }, body);
      if (title) el('h3', { text: title }, box);
      const inner = el('div', {}, box);
      const p = pm.adopt(box, { mode: 'attr', group: side });   // 同じ側には 1 つだけ開く
      p.body = inner; p.side = side;
      panels.set(name, p);
      return p;
    },
    closePanels() { pm.closeAll(); },

    /** 字幕（いちばん新しい返事）。createCaption を見る */
    caption,

    /** ログ（パネル 'log' の中身）。add は本文の要素を返す（流すときに書き換える） */
    log: null,

    /** 入力欄。createInput を見る */
    input,
  };

  // ログのパネル
  const lp = ui.panel('log', { side: 'right', title: '会話のログ' });
  lp.body.classList.add('log');
  ui.log = { panel: lp, ...createLog(lp.body, { scroller: lp.el }) };


  // Esc: 返事の最中なら止める。そうでなければ、いちばん手前のパネルから 1 枚ずつ閉じる（開発版と同じ）
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || document.querySelector('dialog[open]')) return;
    if (ui.input._stop) ui.input._stop(); else pm.closeFront();
  });
  return ui;
}
