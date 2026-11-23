/* GM 役「はね」の 2D 表示（パーツ別の SVG ＋ ピボットの定義。生成 AI は使わず、変形と差し替えだけで動かす）。
   - static/gm/hane_rig.svg … パーツ別の <g id>（rig.json に pivot・parent）
   - static/gm/hane_faces.svg … 口・目・マークの差分（faces.json の決まり: 同じ座標系で重ね、使う差分だけ表示）
   使い方: const gm = await createHane(box); gm.show(); gm.talk(true); gm.hide();
   回転は transform の rotate(deg px py) に一元化する（CSS の transform-origin は使わない。二重に効いて位置がずれるため）
   ※ はねの素材（static/gm/）は AGPL の対象外。フォークでの表示は自由、ほかの製品への組み込みと改変は禁止
     （static/gm/LICENSE.txt）。このコード自体は AGPL */

const NS = 'http://www.w3.org/2000/svg';
const MOUTHS = ['mouth_a', 'mouth_i', 'mouth_u', 'mouth_e', 'mouth_o', 'mouth_closed'];

export async function createHane(box) {
  const [rigText, facesText, rig] = await Promise.all([
    fetch('/static/gm/hane_rig.svg').then((r) => r.text()),
    fetch('/static/gm/hane_faces.svg').then((r) => r.text()),
    fetch('/static/gm/rig.json').then((r) => r.json()),
  ]);
  const parser = new DOMParser();
  const svg = parser.parseFromString(rigText, 'image/svg+xml').documentElement;
  const faces = parser.parseFromString(facesText, 'image/svg+xml').documentElement;
  svg.querySelectorAll('metadata, title').forEach((x) => x.remove());
  svg.removeAttribute('width'); svg.removeAttribute('height');
  svg.setAttribute('preserveAspectRatio', 'xMidYMax meet');
  svg.setAttribute('class', 'hane');

  const parts = rig.parts;                       // id → {pivot, parent}
  const g = (id) => svg.querySelector(`#${id}`);
  // 差分を本体の同じ重なり位置へ差し込む（口は mouth_default の直後、目はそれぞれの目の直後、マークは最前面）
  for (const grp of [...faces.querySelectorAll('g[id]')]) {
    const id = grp.id;
    const node = document.importNode(grp, true);
    node.setAttribute('display', 'none');
    let after = null, parent = 'head';
    if (id.startsWith('mouth_')) { after = g('mouth_default'); parent = 'muzzle'; }
    else if (id.startsWith('eye_L')) { after = g('eye_L'); parent = 'head'; }
    else if (id.startsWith('eye_R')) { after = g('eye_R'); parent = 'head'; }
    if (after) after.after(node); else svg.appendChild(node);
    parts[id] = { pivot: (grp.getAttribute('data-pivot') || '800 800').split(' ').map(Number), parent };
  }
  const el = {};
  for (const id of Object.keys(parts)) el[id] = g(id);

  const wrap = document.createElement('div');
  wrap.className = 'hane-wrap';
  wrap.hidden = true;
  wrap.appendChild(svg);
  box.appendChild(wrap);

  // 祖先から順に、自分の動きを積む（親が回れば子もついてくる）
  const chain = (id) => { const out = []; for (let p = id; p; p = parts[p]?.parent) out.unshift(p); return out; };
  const chains = Object.fromEntries(Object.keys(parts).map((id) => [id, chain(id)]));

  let talking = false, running = false, raf = 0, blinkUntil = 0, nextBlink = performance.now() + 2500;
  let mouth = 'mouth_default', mouthAt = 0;
  const show1 = (id, on) => { if (el[id]) el[id].setAttribute('display', on ? 'inline' : 'none'); };

  function own(id, t) {                          // パーツ自身の動き（度）
    const s = (k, ph = 0) => Math.sin(t / 1000 * k + ph);
    switch (id) {
      case 'body': return { dy: s(2.2) * 6 };
      case 'head': return { r: s(1.3) * 3 + (talking ? s(7.5) * 1.5 : 0) };
      case 'wing_L': return { r: -4 + s(2.6) * 5 };
      case 'wing_R': return { r: 4 - s(2.6) * 5 };
      case 'tail': return { r: s(1.9, 1) * 8 };
      case 'arm_L': return { r: s(2.2, 0.5) * 3 + (talking ? s(5.3) * 4 : 0) };
      case 'arm_R': return { r: -s(2.2, 0.5) * 3 - (talking ? s(4.7, 1) * 4 : 0) };
      default: return {};
    }
  }

  function frame(now) {
    if (!running) return;
    const tr = {};
    for (const id of Object.keys(parts)) {
      const m = own(id, now);
      const [px, py] = parts[id].pivot;
      tr[id] = (m.dy ? `translate(0 ${m.dy.toFixed(2)}) ` : '') + (m.r ? `rotate(${m.r.toFixed(2)} ${px} ${py})` : '');
    }
    for (const id of Object.keys(parts)) {
      if (!el[id]) continue;
      el[id].setAttribute('transform', chains[id].map((p) => tr[p]).filter(Boolean).join(' '));
    }
    // まばたき（目を閉じた形の差分に一瞬だけ差し替える）
    if (now > nextBlink) { blinkUntil = now + 130; nextBlink = now + 1800 + Math.random() * 3500; }
    const blink = now < blinkUntil;
    show1('eye_L', !blink); show1('eye_R', !blink); show1('eye_L_happy', blink); show1('eye_R_happy', blink);
    // 口: 話している間は口の形を入れ替える。黙っているときはふつうの口
    let want = 'mouth_default';
    if (talking) {
      if (now - mouthAt > 95 + Math.random() * 60) { mouth = MOUTHS[Math.floor(Math.random() * MOUTHS.length)]; mouthAt = now; }
      want = mouth;
    }
    show1('mouth_default', want === 'mouth_default');
    show1('fang', want === 'mouth_default');     // 話している口（丸い o など）に牙が残るので、話すあいだは牙を隠す
    for (const k of MOUTHS) show1(k, want === k);
    raf = requestAnimationFrame(frame);
  }

  return {
    show() { wrap.hidden = false; if (!running) { running = true; raf = requestAnimationFrame(frame); } },
    hide() { wrap.hidden = true; running = false; cancelAnimationFrame(raf); talking = false; },
    talk(on) { talking = !!on; },
    get visible() { return !wrap.hidden; },
  };
}
