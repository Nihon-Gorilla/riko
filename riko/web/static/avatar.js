/* VRM の表示（three.js + three-vrm）。キャラを 1 人ずつ表示し、待機の動き・まばたき・視線・表情・口の動きを付ける。
   声は無いので、口は「文字が流れているあいだ」開け閉めする（talk(true/false)）。
   使い方:
     const stage = await createStage(document.getElementById('stage'));
     await stage.show('riko', '/api/vrm/riko');   // 表示するキャラを切り替える（読んだモデルは 2 体まで覚えておく）
     stage.emote('嬉しい'); stage.talk(true); stage.gesture('wave');
   GPU が使えず CPU で描いている（WARP・SwiftShader）ときは、3D を止めて知らせる。
   CPU 描画で毎秒 60 回描くと、Chrome のメモリが数十 GB まで膨らむことがあるため。 */
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';
import { VRMAnimationLoaderPlugin, createVRMAnimationClip } from '@pixiv/three-vrm-animation';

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
const EMO_KEYS = ['happy', 'angry', 'sad', 'relaxed', 'surprised'];
const MAX_CACHED = 2;

function note(box, text) {
  let b = box.querySelector('.stage-note');
  if (!b) { b = document.createElement('div'); b.className = 'stage-note'; box.appendChild(b); }
  b.textContent = text;
  b.hidden = !text;
}

export async function createStage(box) {
  const canvas = document.createElement('canvas');
  box.appendChild(canvas);
  const off = { show: async () => {}, talk() {}, emote() {}, gesture() {}, ok: false };
  if (!document.createElement('canvas').getContext('webgl2')) {
    note(box, '3D 表示（WebGL）が使えないので、キャラの表示を止めています。チャットと TRPG はそのまま使えます。');
    canvas.remove();
    return off;
  }
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  // CPU 描画なら止める
  try {
    const gl = renderer.getContext();
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    const s = String(ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER));
    if (/warp|basic render|swiftshader|llvmpipe|software/i.test(s)) {
      note(box, `GPU が使えず CPU で描いているので、3D を止めました（${s}）。ブラウザを再起動すると戻ることがあります。チャットと TRPG はそのまま使えます。`);
      renderer.dispose(); canvas.remove();
      return off;
    }
  } catch (e) { /* 調べられなければ続ける */ }

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(26, 1, 0.1, 20);
  const light = new THREE.DirectionalLight(0xffffff, Math.PI * 0.9);
  light.position.set(0.6, 1.4, 1.2);
  scene.add(light, new THREE.AmbientLight(0xffffff, 0.6));
  const lookTarget = new THREE.Object3D();
  scene.add(lookTarget);
  const loader = new GLTFLoader();
  loader.register((p) => new VRMLoaderPlugin(p));
  loader.register((p) => new VRMAnimationLoaderPlugin(p));

  const models = new Map();       // url → av
  let cur = null, talking = false, talkUntil = 0, running = true;
  const clock = new THREE.Clock();

  function resize() {
    const w = box.clientWidth || 300, h = box.clientHeight || 300;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  }
  new ResizeObserver(resize).observe(box);
  window.addEventListener('resize', resize);   // 画面の大きさが変わったとき（ResizeObserver が届かないことがある）
  resize();

  function idleClip(v) {         // 素材なしで動く待機: 腕を下ろす＋呼吸＋小さな揺れ（4 秒）
    const L = 4, N = 16, times = [];
    for (let i = 0; i <= N; i++) times.push(L * i / N);
    const s = (t, k = 1, ph = 0) => Math.sin(2 * Math.PI * k * t / L + ph);
    const spec = {
      spine: (t) => [0.015 * s(t), 0, 0], chest: (t) => [0.012 * s(t, 1, 0.4), 0, 0.006 * s(t, 1, 1.2)],
      neck: (t) => [0.01 * s(t, 1, 0.8), 0.03 * s(t, 1, 0.3), 0], head: (t) => [0.015 * s(t, 1, 1.1), 0.02 * s(t, 1, 2), 0.015 * s(t, 1, 0.6)],
      leftShoulder: () => [0, 0, -0.05], rightShoulder: () => [0, 0, 0.05],
      leftUpperArm: (t) => [0.05, 0, -1.2 + 0.025 * s(t, 1, 0.5)], rightUpperArm: (t) => [0.05, 0, 1.2 - 0.025 * s(t, 1, 0.5)],
      leftLowerArm: () => [0, -0.32, 0], rightLowerArm: () => [0, 0.32, 0], leftHand: () => [0, 0, -0.1], rightHand: () => [0, 0, 0.1],
    };
    const sg = (v.meta && v.meta.metaVersion === '0') ? -1 : 1;   // VRM0 は X/Z の符号が逆
    const tracks = [], e = new THREE.Euler(), q = new THREE.Quaternion();
    for (const [bone, fn] of Object.entries(spec)) {
      const node = v.humanoid.getNormalizedBoneNode(bone);
      if (!node) continue;
      const vals = [];
      for (const t of times) { const [x, y, z] = fn(t); e.set(sg * x, y, sg * z); q.setFromEuler(e); vals.push(q.x, q.y, q.z, q.w); }
      tracks.push(new THREE.QuaternionKeyframeTrack(`${node.name}.quaternion`, times, vals));
    }
    return new THREE.AnimationClip('idle', L, tracks);
  }

  function dispose(av) {
    scene.remove(av.root);
    try { av.mixer.stopAllAction(); av.mixer.uncacheRoot(av.mixer.getRoot()); } catch (e) { /* noop */ }
    try { VRMUtils.deepDispose(av.root); } catch (e) { /* noop */ }
  }

  async function load(url) {
    note(box, '読み込み中…');
    const gltf = await loader.loadAsync(url, (ev) => { if (ev.total) note(box, `読み込み中… ${Math.round(ev.loaded / ev.total * 100)}%`); });
    const v = gltf.userData.vrm;
    if (!v) throw new Error('VRM ではないファイル');
    try { VRMUtils.removeUnnecessaryVertices(gltf.scene); } catch (e) { /* noop */ }
    try { VRMUtils.combineSkeletons(gltf.scene); } catch (e) { /* noop */ }
    VRMUtils.rotateVRM0(v);
    v.scene.traverse((o) => { o.frustumCulled = false; });
    const root = new THREE.Group();
    root.add(v.scene);
    const mixer = new THREE.AnimationMixer(v.scene);
    const av = { url, vrm: v, root, mixer, clips: new Map(), exprW: {}, mouth: 0, blinkT: 0, nextBlink: 2 + Math.random() * 3,
      base: {}, baseAt: 0, oneShot: null, names: {} };
    av.idle = mixer.clipAction(idleClip(v));
    av.idle.play();
    av.active = av.idle;
    mixer.addEventListener('finished', (ev) => { if (ev.action === av.oneShot) { av.oneShot = null; fade(av, av.idle, 0.6); } });
    if (v.lookAt) v.lookAt.target = lookTarget;
    // 頭の高さに合わせてカメラを置く（胸から上）
    v.scene.updateMatrixWorld(true);
    const head = v.humanoid.getNormalizedBoneNode('head'), p = new THREE.Vector3();
    if (head) head.getWorldPosition(p); else p.set(0, 1.4, 0);
    av.cam = { p: [0, p.y - 0.05, 1.5], t: [0, p.y - 0.09, 0] };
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
    const url = MOTION_URL(name);
    try {
      let clip = av.clips.get(url);
      if (!clip) {
        const g = await loader.loadAsync(url);
        const anim = (g.userData.vrmAnimations || [])[0];
        if (!anim) return;
        clip = createVRMAnimationClip(anim, av.vrm);
        av.clips.set(url, clip);
      }
      const a = av.mixer.clipAction(clip);
      a.reset(); a.setLoop(THREE.LoopOnce, 1); a.clampWhenFinished = true;
      av.oneShot = a;
      fade(av, a, 0.35);
    } catch (e) { console.warn('モーションを読めない', name, e); }
  }

  function exprName(av, k) {
    if (k in av.names) return av.names[k];
    const em = av.vrm.expressionManager;
    const n = em ? [k, k[0].toUpperCase() + k.slice(1)].find((c) => em.getExpression(c)) || null : null;
    av.names[k] = n;
    return n;
  }
  function setExpr(av, k, w) { const n = exprName(av, k); if (n) av.vrm.expressionManager.setValue(n, w); }

  let gazeT = 0;
  const gazeOff = new THREE.Vector3();
  function frame(dt) {
    const now = performance.now();
    gazeT -= dt;
    if (gazeT <= 0) { gazeT = 0.8 + Math.random() * 2.5; gazeOff.set((Math.random() - 0.5) * 0.25, (Math.random() - 0.5) * 0.12, 0); }
    lookTarget.position.copy(camera.position).add(gazeOff);
    const av = cur;
    if (av) {
      av.mixer.update(dt);
      const em = av.vrm.expressionManager;
      if (em) {
        // 表情: 話している間と、話し終えて 5 秒は感情の顔。そのあと普通の顔へ
        const keep = talking || now - Math.max(talkUntil, av.baseAt) < 5000;
        const target = keep ? av.base : {};
        for (const k of EMO_KEYS) {
          const c = av.exprW[k] || 0, t = +(target[k] || 0);
          av.exprW[k] = c + (t - c) * Math.min(1, dt * 6);
          setExpr(av, k, av.exprW[k]);
        }
        // まばたき（笑顔が強いときは控えめ）
        av.blinkT += dt;
        let blink = 0;
        if (av.blinkT > av.nextBlink) {
          const p = (av.blinkT - av.nextBlink) / 0.16;
          blink = p < 0.5 ? p * 2 : Math.max(0, 2 - p * 2);
          if (p >= 1) { av.blinkT = 0; av.nextBlink = 1.8 + Math.random() * 4.2; }
        }
        setExpr(av, 'blink', blink * (1 - Math.min(0.8, av.exprW.happy || 0)));
        // 口: 文字が流れているあいだ、ゆらぎのある開け閉め
        const lvl = talking ? 0.35 + 0.35 * Math.abs(Math.sin(now / 95) * Math.sin(now / 230 + 1)) : 0;
        av.mouth += (lvl - av.mouth) * Math.min(1, dt * 18);
        setExpr(av, 'aa', av.mouth * 0.85);
        setExpr(av, 'oh', av.mouth * 0.25 * (0.5 + 0.5 * Math.sin(now / 90)));
      }
      av.vrm.update(dt);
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

  return {
    ok: true,
    /** キャラを表示する（url は VRM。null なら何も出さない） */
    async show(cid, url) {
      if (!url) { if (cur) cur.root.visible = false; cur = null; note(box, ''); return; }
      if (cur && cur.url === url) return;
      let av = models.get(url);
      if (!av) {
        try { av = await load(url); } catch (e) { note(box, `VRM を読めない: ${e.message}`); return; }
        models.set(url, av);
        scene.add(av.root);
        while (models.size > MAX_CACHED) {   // 古いモデルは GPU から捨てる
          const [k, old] = models.entries().next().value;
          if (old === av) break;
          models.delete(k); dispose(old);
        }
      }
      for (const m of models.values()) m.root.visible = m === av;
      cur = av;
      camera.position.fromArray(av.cam.p);
      camera.lookAt(new THREE.Vector3().fromArray(av.cam.t));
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
    gesture(name) { if (cur && GESTURES[name]) playMotion(cur, GESTURES[name]); },
  };
}

/** 返事の先頭の感情タグ [嬉しい] を取り出す → [タグ, 残りの文] */
export function splitEmotion(text) {
  const m = /^\s*[[［]([^\]］]{1,6})[\]］]\s*/.exec(text || '');
  return m && m[1] in EMOTIONS ? [m[1], text.slice(m[0].length)] : ['', text || ''];
}
