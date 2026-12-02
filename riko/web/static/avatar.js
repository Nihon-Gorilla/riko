/* VRM の表示（three.js + three-vrm）。キャラを 1 人ずつ表示し、待機の動き・まばたき・視線・表情・口の動きを付ける。
   声は無いので、口は「文字が流れているあいだ」開け閉めする（talk(true/false)）。
   使い方:
     const stage = await createStage(document.getElementById('stage'));
     await stage.show('riko', '/api/vrm/riko');   // 表示するキャラを切り替える（読んだモデルは 2 体まで覚えておく）
     stage.emote('嬉しい'); stage.talk(true); stage.gesture('wave');
     stage.view('full');                          // 見え方（face・bust・full）。ドラッグで回す・ホイールで寄る・ダブルクリックで戻す
     stage.background({kind: 'preset', name: 'sunset'});   // 背景（preset・pano・image・なし）
   GPU が使えず CPU で描いている（WARP・SwiftShader）ときは、3D を止めて知らせる。
   CPU 描画で毎秒 60 回描くと、Chrome のメモリが数十 GB まで膨らむことがあるため。 */
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { makeVrmLoader, prepareVrm, idleClip, loadVrmaClip, disposeVrm, softwareRenderer, setExpr, easeExpr, applyBlink,
  openMouthShape, framing, makeBlob, placeBlob, makePanorama, disposePanorama } from './vrmkit.js?v=20261203a';   // 開発版の舞台と共通
export { VIEWS } from './vrmkit.js?v=20261203a';

// 感情タグ → 表情（three-vrm の表情名。VRM0 の joy/sorrow などは読み替えられる）
export const EMOTIONS = {
  '普通': {}, 'ツッコミ': { angry: 0.35 }, '呆れ': { relaxed: 0.55 }, '嬉しい': { happy: 0.8 }, '照れ': { happy: 0.45 },
  '心配': { sad: 0.6 }, '驚き': { surprised: 0.8 }, '怒り': { angry: 0.8 }, '悲しい': { sad: 0.8 },
};
// 感情タグ → ときどき添える動き（同梱のモーション）
const EMO_MOTION = { '驚き': 'Surprised', '照れ': 'Blush', '悲しい': 'Sad', '怒り': 'Angry' };
const GESTURES = { wave: 'Goodbye', clap: 'Clapping', jump: 'Jump', think: 'Thinking', look: 'LookAround',
  stretch: 'Relax', surprised: 'Surprised', sleepy: 'Sleepy', shy: 'Blush', sad: 'Sad', angry: 'Angry' };
const MOTION_URL = (name) => `/static/motions/${name}.vrma`;
const MAX_CACHED = 2;

/* 同梱の背景（絵の素材を使わず、色だけで描く。だれでも配れる）。sky: 上・地平線、floor: 足元・遠く、stars: 夜空の点 */
export const BACKDROPS = {
  studio: { label: 'スタジオ', sky: ['#e9ecf3', '#c9cfdb'], floor: ['#d9dde6', '#c9cfdb'] },
  day: { label: '青空', sky: ['#4f8fe0', '#cfe6ff'], floor: ['#9cc98a', '#cfe6ff'] },
  sunset: { label: '夕方', sky: ['#3b2f6b', '#ffb07a'], floor: ['#5a3f4a', '#ffb07a'] },
  night: { label: '夜', sky: ['#05081a', '#1d2a55'], floor: ['#10142a', '#1d2a55'], stars: true },
};
function makeBackdrop(spec) {
  const g = new THREE.Group();
  const c = (x) => new THREE.Color(x);
  const sky = new THREE.Mesh(new THREE.SphereGeometry(40, 32, 16), new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false,
    uniforms: { top: { value: c(spec.sky[0]) }, hor: { value: c(spec.sky[1]) }, low: { value: c(spec.floor[1]) } },
    vertexShader: 'varying vec3 vP; void main(){ vP = normalize(position); gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: `uniform vec3 top; uniform vec3 hor; uniform vec3 low; varying vec3 vP;
      void main(){ float y = vP.y; vec3 col = y > 0.0 ? mix(hor, top, pow(clamp(y, 0.0, 1.0), 0.6)) : low;
        gl_FragColor = vec4(col, 1.0);
        #include <colorspace_fragment>
      }`,
  }));
  sky.renderOrder = -2;
  g.add(sky);
  // 床: 足元の色から、遠くは地平線の色へなじませる（境目を見せない）
  const floor = new THREE.Mesh(new THREE.CircleGeometry(30, 64), new THREE.ShaderMaterial({
    uniforms: { near: { value: c(spec.floor[0]) }, far: { value: c(spec.floor[1]) } },
    vertexShader: 'varying vec2 vU; void main(){ vU = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: `uniform vec3 near; uniform vec3 far; varying vec2 vU;
      void main(){ float d = smoothstep(2.0, 22.0, length(vU)); gl_FragColor = vec4(mix(near, far, d), 1.0);
        #include <colorspace_fragment>
      }`,
  }));
  floor.rotation.x = -Math.PI / 2;
  floor.renderOrder = -1;
  g.add(floor);
  if (spec.stars) {
    const n = 500, pos = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      const u = Math.random() * 2 * Math.PI, y = 0.08 + Math.random() * 0.92, r = Math.sqrt(1 - y * y);
      pos.set([35 * r * Math.cos(u), 35 * y, 35 * r * Math.sin(u)], i * 3);
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    g.add(new THREE.Points(geo, new THREE.PointsMaterial({ color: 0xffffff, size: 0.12, transparent: true, opacity: 0.8, depthWrite: false })));
  }
  return g;
}
function disposeGroup(g) {
  if (!g) return;
  if (g.parent) g.parent.remove(g);
  g.traverse((o) => { o.geometry?.dispose(); o.material?.dispose(); });
}

function note(box, text) {
  let b = box.querySelector('.stage-note');
  if (!b) { b = document.createElement('div'); b.className = 'stage-note'; box.appendChild(b); }
  b.textContent = text;
  b.hidden = !text;
}

export async function createStage(box) {
  const canvas = document.createElement('canvas');
  box.appendChild(canvas);
  const off = { show: async () => {}, cast: async () => {}, speaker() {}, talk() {}, emote() {}, gesture() {}, play() {}, view() {}, background: async () => {}, ok: false };
  if (!document.createElement('canvas').getContext('webgl2')) {
    note(box, '3D 表示（WebGL）が使えないので、キャラの表示を止めています。チャットはそのまま使えます。');
    canvas.remove();
    return off;
  }
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  // CPU 描画なら止める
  const soft = softwareRenderer(renderer);
  if (soft) {
    note(box, `GPU が使えず CPU で描いているので、3D を止めました（${soft}）。ブラウザを再起動すると戻ることがあります。チャットはそのまま使えます。`);
    renderer.dispose(); canvas.remove();
    return off;
  }

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(26, 1, 0.1, 100);
  // カメラ: ドラッグで回す・ホイール（2 本指）で寄る・右ドラッグ（3 本指）でずらす。ダブルクリックで今の見え方に戻す
  const controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.screenSpacePanning = true;
  controls.minDistance = 0.3; controls.maxDistance = 9;
  controls.maxPolarAngle = Math.PI * 0.58;          // 床の下へは回り込まない
  let viewName = 'bust';
  canvas.addEventListener('dblclick', () => frameView(true));
  const light = new THREE.DirectionalLight(0xffffff, Math.PI * 0.9);
  light.position.set(0.6, 1.4, 1.2);
  scene.add(light, new THREE.AmbientLight(0xffffff, 0.6));
  const lookTarget = new THREE.Object3D();
  scene.add(lookTarget);
  const loader = makeVrmLoader();

  const models = new Map();       // url → av（読んだモデル。場にいない子は、新しい順に少しだけ覚えておく）
  let cast = [];                  // 場にいる子の av（先頭がメイン）
  let cur = null;                 // 話している子（いなければメイン）
  let talking = false, talkUntil = 0, running = true, castGen = 0;
  let backdrop = null, pano = null, bgSpec = null;
  const clock = new THREE.Clock();

  function resize() {
    const w = box.clientWidth || 300, h = box.clientHeight || 300;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  }
  let camFrom = null, camTo = null;
  function frameView(smooth = false) {     // 今の見え方の位置へカメラを置く（メインの背の高さに合わせる。人数が多いほど引く）
    const main = cast[0];
    if (!main) return;
    const f = framing(main.vrm, viewName, camera.fov, camera.aspect);
    if (cast.length > 1) {                 // みんなが横に収まるまで引く（両端の子の肩まで入れる）
      const span = Math.max(...cast.map((a) => Math.abs(a.root.position.x))) * 2 + 0.75;
      const need = span / 2 / (Math.tan(camera.fov * Math.PI / 360) * Math.max(0.3, camera.aspect));
      f.p[2] = Math.max(f.p[2] + 0.3 * (cast.length - 1), need);
    }
    if (smooth) { camFrom = { p: camera.position.clone(), t: controls.target.clone(), k: 0 }; camTo = f; return; }
    camFrom = null;
    camera.position.fromArray(f.p);
    controls.target.fromArray(f.t);
    controls.update();
  }
  function camStep(dt) {                   // 見え方を変えたとき、0.5 秒ほどで移る
    if (!camFrom) return;
    camFrom.k = Math.min(1, camFrom.k + dt / 0.5);
    const e = 1 - Math.pow(1 - camFrom.k, 3);
    camera.position.lerpVectors(camFrom.p, new THREE.Vector3().fromArray(camTo.p), e);
    controls.target.lerpVectors(camFrom.t, new THREE.Vector3().fromArray(camTo.t), e);
    if (camFrom.k >= 1) camFrom = null;
  }
  new ResizeObserver(resize).observe(box);
  window.addEventListener('resize', resize);   // 画面の大きさが変わったとき（ResizeObserver が届かないことがある）
  resize();

  function dispose(av) {
    disposeVrm(av.root, av.mixer);
    scene.remove(av.blob); av.blob.geometry.dispose(); av.blob.material.dispose();
  }
  /* 並べ方（開発版の舞台と同じ）: 1 人は真ん中、2 人は左右、3 人はメインが真ん中でゲストは少し奥。内側を向く */
  function layout() {
    const n = cast.length;
    cast.forEach((av, i) => {
      let x = 0, z = 0;
      if (n === 2) x = i === 0 ? -0.38 : 0.38;
      else if (n >= 3) { x = i === 0 ? 0 : (i % 2 ? -0.75 : 0.75) * Math.ceil(i / 2); z = i === 0 ? 0 : -0.15; }
      av.root.position.set(x, 0, z);
      av.root.rotation.y = -x * 0.35;
    });
  }

  async function load(url) {
    note(box, '読み込み中…');
    const gltf = await loader.loadAsync(url, (ev) => { if (ev.total) note(box, `読み込み中… ${Math.round(ev.loaded / ev.total * 100)}%`); });
    const v = prepareVrm(gltf);
    const root = new THREE.Group();
    root.add(v.scene);
    const mixer = new THREE.AnimationMixer(v.scene);
    const av = { url, vrm: v, root, mixer, clips: new Map(), exprW: {}, mouth: 0, blinkT: 0, nextBlink: 2 + Math.random() * 3,
      base: {}, baseAt: 0, oneShot: null, names: {}, blob: makeBlob() };
    av.blob.visible = false;
    scene.add(av.blob);
    av.idle = mixer.clipAction(idleClip(v));
    av.idle.time = Math.random() * 4;        // みんなで同じ揺れ方にならないように
    av.idle.play();
    av.active = av.idle;
    mixer.addEventListener('finished', (ev) => { if (ev.action === av.oneShot) { av.oneShot = null; fade(av, av.idle, 0.6); } });
    if (v.lookAt) v.lookAt.target = lookTarget;
    note(box, '');
    return av;
  }

  function fade(av, action, dur) {
    action.enabled = true; action.setEffectiveTimeScale(1); action.setEffectiveWeight(1); action.play();
    if (av.active && av.active !== action) av.active.crossFadeTo(action, dur, false);
    av.active = action;
  }

  async function playMotion(av, name) {
    if (!av || !name) return;
    const url = name.includes('/') ? name : MOTION_URL(name);   // 同梱の名前か、.vrma の URL（自分で足した動き）
    try {
      const clip = await loadVrmaClip(loader, url, av.vrm, av.clips);
      const a = av.mixer.clipAction(clip);
      a.reset(); a.setLoop(THREE.LoopOnce, 1); a.clampWhenFinished = true;
      av.oneShot = a;
      fade(av, a, 0.35);
    } catch (e) { console.warn('モーションを読めない', name, e); }
  }

  let gazeT = 0;
  const gazeOff = new THREE.Vector3();
  function frame(dt) {
    const now = performance.now();
    gazeT -= dt;
    if (gazeT <= 0) { gazeT = 0.8 + Math.random() * 2.5; gazeOff.set((Math.random() - 0.5) * 0.25, (Math.random() - 0.5) * 0.12, 0); }
    lookTarget.position.copy(camera.position).add(gazeOff);
    camStep(dt);
    controls.update();
    const floor = !!(backdrop || pano);              // 床があるときだけ足元に影
    for (const av of cast) {
      const me = av === cur;                         // 口を動かすのは話している子だけ
      av.mixer.update(dt);
      const em = av.vrm.expressionManager;
      if (em) {
        // 表情: 話している間と、話し終えて 5 秒は感情の顔。そのあと普通の顔へ
        const keep = (me && talking) || now - Math.max(me ? talkUntil : 0, av.baseAt) < 5000;
        easeExpr(av, keep ? av.base : {}, dt);
        applyBlink(av, dt);              // まばたき（笑顔が強いときは控えめ）
        // 口: 文字が流れているあいだ、ゆらぎのある開け閉め
        const lvl = me && talking ? 0.35 + 0.35 * Math.abs(Math.sin(now / 95) * Math.sin(now / 230 + 1)) : 0;
        av.mouth += (lvl - av.mouth) * Math.min(1, dt * 18);
        for (const [k, w] of Object.entries(openMouthShape(av.mouth, now))) setExpr(av, k, w);
      }
      av.vrm.update(dt);
      av.blob.visible = floor;
      if (floor) placeBlob(av.blob, av.vrm);
    }
    renderer.render(scene, camera);
  }
  renderer.setAnimationLoop(() => { if (running) frame(Math.min(clock.getDelta(), 0.1)); });
  // 隠れている間は描かない（タブが裏・パネルが閉じている）
  document.addEventListener('visibilitychange', () => { running = !document.hidden; clock.getDelta(); });
  canvas.addEventListener('webglcontextlost', (ev) => {
    ev.preventDefault();
    renderer.setAnimationLoop(null);
    note(box, 'GPU が落ちたので 3D を止めました。ページを読み直すと戻ります。');
  });

  if (new URLSearchParams(location.search).get('debug') === '1') {   // 確かめる用: ?debug=1 で中を覗ける
    window.__stage = { camera, controls, get cast() { return cast; }, get cur() { return cur; }, models };
  }
  return {
    ok: true,
    /** キャラを表示する（url は VRM。null なら何も出さない） */
    async show(cid, url) { return this.cast(url ? [{ cid, url }] : []); },
    /** 場にいる子を並べる。members: [{cid, url}]（先頭がメイン。url が無い子は出さない） */
    async cast(members) {
      const gen = ++castGen;
      const want = (members || []).filter((m) => m && m.url);
      const same = want.length === cast.length && want.every((m, i) => cast[i].url === m.url);
      if (same) { want.forEach((m, i) => { cast[i].cid = m.cid; }); return; }
      const next = [];
      for (const m of want) {
        let av = models.get(m.url);
        if (!av) {
          try { av = await load(m.url); } catch (e) { note(box, `VRM を読めない: ${e.message}`); continue; }
          if (gen !== castGen) { dispose(av); return; }   // 読んでいる間に顔ぶれが変わった
          models.set(m.url, av);
          scene.add(av.root);
        }
        av.cid = m.cid;
        next.push(av);
      }
      if (gen !== castGen) return;
      const before = cast[0];
      cast = next;
      for (const av of models.values()) { av.root.visible = cast.includes(av); if (!av.root.visible) av.blob.visible = false; }
      // 場にいない子は、新しい順に MAX_CACHED 体まで覚えておき、それより古いモデルは GPU から捨てる
      const idle = [...models.entries()].filter(([, av]) => !cast.includes(av));
      for (const [k, old] of idle.slice(0, Math.max(0, idle.length - MAX_CACHED))) { models.delete(k); dispose(old); }
      for (const av of cast) { models.delete(av.url); models.set(av.url, av); }   // 使った順に並べ直す
      if (!cast.includes(cur)) cur = cast[0] || null;
      layout();
      frameView(!!before && before === cast[0]);   // 呼んだ・帰したときはなめらかに引く。最初とメインを替えたときはすぐ
    },
    /** 話す子を替える（口と表情はこの子が動かす） */
    speaker(cid) { const av = cast.find((a) => a.cid === cid); if (av) cur = av; },
    /** 見え方（face・bust・full）。同じものをもう一度選ぶと、動かしたカメラを戻す */
    view(name) { viewName = name in { face: 1, bust: 1, full: 1 } ? name : 'bust'; frameView(true); },
    /** 背景。{kind:'preset', name} / {kind:'pano', url, height, rot}（360° の写真）/ {kind:'image', url}（ふつうの絵。画面の後ろに敷く）/ null（なし） */
    async background(spec) {
      bgSpec = spec || null;
      disposeGroup(backdrop); backdrop = null;
      disposePanorama(pano); pano = null;
      box.style.backgroundImage = '';
      if (!spec) return;
      if (spec.kind === 'preset' && BACKDROPS[spec.name]) { backdrop = makeBackdrop(BACKDROPS[spec.name]); scene.add(backdrop); return; }
      if (spec.kind === 'image' && spec.url) { box.style.backgroundImage = `url("${spec.url}")`; return; }
      if (spec.kind === 'pano' && spec.url) {
        let tex;
        try { tex = await new THREE.TextureLoader().loadAsync(spec.url); } catch (e) { note(box, '背景の画像を読めない'); return; }
        if (bgSpec !== spec) { tex.dispose(); return; }   // 読んでいる間に別の背景が選ばれた
        pano = makePanorama(tex, spec);
        scene.add(pano);
      }
    },
    /** 話している（文字が流れている）あいだ true */
    talk(on) { talking = !!on; if (!on) talkUntil = performance.now(); },
    /** 感情タグ（嬉しい・照れ…）を表情に。ときどき動きも添える */
    emote(tag) {
      if (!cur) return;
      cur.base = EMOTIONS[tag] || {};
      cur.baseAt = performance.now();
      if (EMO_MOTION[tag] && !cur.oneShot && Math.random() < 0.5) playMotion(cur, EMO_MOTION[tag]);
    },
    /** 動き（wave・clap・jump・think…） */
    gesture(name) {
      if (!cur || !name) return;
      if (GESTURES[name]) playMotion(cur, GESTURES[name]);
      else if (name.startsWith('/')) playMotion(cur, name);
    },
    /** .vrma の URL の動きを、いま話している子（いなければメイン）にさせる */
    play(url) { if (cur && url) playMotion(cur, url); },
  };
}

// 動作のタグ [動作:手を振る] の名前 → gesture の名前。サーバーの riko/chat/session.py の ACTION_TAGS とそろえる
export const ACTIONS = { '手を振る': 'wave', '拍手': 'clap', 'ジャンプ': 'jump', '考える': 'think', '見回す': 'look',
  '伸び': 'stretch', '眠い': 'sleepy' };
const BUILTIN_ACTIONS = { ...ACTIONS };
/** 自分で足した動き（/api/motions の一覧）を、動作のタグの名前として使えるようにする（値は .vrma の URL） */
export function setMotions(items) {
  for (const k of Object.keys(ACTIONS)) if (!(k in BUILTIN_ACTIONS)) delete ACTIONS[k];
  for (const m of items || []) if (!m.builtin) ACTIONS[m.name] = m.url;
}
// タグの読み方はサーバーの riko/core/tags.py と同じ（頭の気持ちのタグ ＋ 文中の [動作:名前]）
const HEAD_RE = /^\s*[[［【]([^\]］】\s]{1,8})[\]］】]\s*/;
const ACT_RE = /[[［【]\s*(?:動作|动作)\s*[:：]\s*([^\]］】]{1,120}?)\s*[\]］】]/g;
const HOLD = 24;

/** 返事の気持ちのタグと動作のタグを取り出す → {emo, actions, rest, pending}。
    actions: 動作の gesture 名（知らない名前は外す）。
    pending: タグが届ききっていない（流している途中で "[動作:手を" まで来た）。その部分は rest に入れない。
    final: 返事を全部受け取ったあと（閉じないまま終わった動作のタグは捨て、ほかの括弧は本文に戻す） */
export function splitTags(text, final = false) {
  let s = text || '', emo = '';
  const head = s.trimStart();
  if (head && '[［【'.includes(head[0])) {
    const m = HEAD_RE.exec(head);
    if (m && !/[:：]/.test(m[1])) { emo = m[1]; s = head.slice(m[0].length); }
    else if (!m && head.length <= 12 && !final) return { emo: '', actions: [], rest: '', pending: true };
  }
  const actions = [];
  s = s.replace(ACT_RE, (_, name) => { if (ACTIONS[name.trim()]) actions.push(ACTIONS[name.trim()]); return ''; });
  let pending = false;
  const i = Math.max(s.lastIndexOf('['), s.lastIndexOf('［'), s.lastIndexOf('【'));
  if (i >= 0 && !/[\]］】]/.test(s.slice(i))) {
    const tail = s.slice(i + 1).trimStart();
    const isAct = !tail || ['動作', '动作'].some((w) => w.startsWith(tail) || tail.startsWith(w));
    if (final) { if (isAct && tail) s = s.slice(0, i); }
    else if (s.length - i <= (isAct ? 140 : HOLD)) { s = s.slice(0, i); pending = true; }
  }
  return { emo, actions, rest: s, pending };
}

/** 返事の先頭の感情タグ [嬉しい] を取り出す → [タグ, 残りの文] */
export function splitEmotion(text) {
  const m = /^\s*[[［]([^\]］]{1,6})[\]］]\s*/.exec(text || '');
  return m && m[1] in EMOTIONS ? [m[1], text.slice(m[0].length)] : ['', text || ''];
}
