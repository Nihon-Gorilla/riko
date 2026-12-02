/* VRM の下ごしらえ（公開版 avatar.js と、開発版の舞台 stage/vrm.html で共通）。
   どれも状態を持たない小さな関数。画面ごとに違うところ（複数キャラ・眠い目・カメラなど）は呼ぶ側に残す。 */
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';
import { VRMAnimationLoaderPlugin, createVRMAnimationClip } from '@pixiv/three-vrm-animation';
import { GroundedSkybox } from 'three/addons/objects/GroundedSkybox.js';

/** VRM と VRMA（モーション）を読めるローダー */
export function makeVrmLoader() {
  const loader = new GLTFLoader();
  loader.register((p) => new VRMLoaderPlugin(p));
  loader.register((p) => new VRMAnimationLoaderPlugin(p));
  return loader;
}

/** 読んだ gltf を表示できる形に整えて VRM を返す（VRM でなければ例外） */
export function prepareVrm(gltf) {
  const v = gltf.userData.vrm;
  if (!v) throw new Error('VRM ではないファイル');
  try { VRMUtils.removeUnnecessaryVertices(gltf.scene); } catch (e) { /* noop */ }
  try { VRMUtils.combineSkeletons(gltf.scene); } catch (e) { /* noop */ }
  VRMUtils.rotateVRM0(v);                       // VRM0.x は -Z 向きなので回す
  v.scene.traverse((o) => { o.frustumCulled = false; });
  return v;
}

/** VRM0.x の正規化ボーンは Y 軸 180° 回った座標系なので、X/Z 回転の符号が逆になる */
export function vrmSign(v) {
  return (v.meta && v.meta.metaVersion === '0') ? -1 : 1;
}

/** 素材なしで動く待機: 腕を下ろす＋呼吸＋小さな揺れ（4 秒ループ） */
export function idleClip(v) {
  const L = 4, N = 16, times = [];
  for (let i = 0; i <= N; i++) times.push(L * i / N);
  const s = (t, k = 1, ph = 0) => Math.sin(2 * Math.PI * k * t / L + ph);
  const spec = {
    spine: (t) => [0.015 * s(t), 0, 0],
    chest: (t) => [0.012 * s(t, 1, 0.4), 0, 0.006 * s(t, 1, 1.2)],
    neck: (t) => [0.01 * s(t, 1, 0.8), 0.03 * s(t, 1, 0.3), 0],
    head: (t) => [0.015 * s(t, 1, 1.1), 0.02 * s(t, 1, 2.0), 0.015 * s(t, 1, 0.6)],
    leftShoulder: () => [0, 0, -0.05],
    rightShoulder: () => [0, 0, 0.05],
    leftUpperArm: (t) => [0.05, 0, -1.2 + 0.025 * s(t, 1, 0.5)],
    rightUpperArm: (t) => [0.05, 0, 1.2 - 0.025 * s(t, 1, 0.5)],
    leftLowerArm: () => [0, -0.32, 0],
    rightLowerArm: () => [0, 0.32, 0],
    leftHand: () => [0, 0, -0.1],
    rightHand: () => [0, 0, 0.1],
  };
  const sg = vrmSign(v);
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

/** VRMA を読んで、この VRM 用のクリップにする（cache は Map。同じ url は 1 回だけ読む） */
export async function loadVrmaClip(loader, url, vrm, cache) {
  if (cache && cache.has(url)) return cache.get(url);
  const g = await loader.loadAsync(url);
  const anim = (g.userData.vrmAnimations || [])[0];
  if (!anim) throw new Error('VRMA が入っていません: ' + url);
  const clip = createVRMAnimationClip(anim, vrm);
  if (cache) cache.set(url, clip);
  return clip;
}

/** 表示から外して、モデル・テクスチャを GPU から捨てる（捨てないと入れ替えるたびに溜まる） */
export function disposeVrm(root, mixer) {
  if (root && root.parent) root.parent.remove(root);
  try { if (mixer) { mixer.stopAllAction(); mixer.uncacheRoot(mixer.getRoot()); } } catch (e) { /* noop */ }
  try { if (root) VRMUtils.deepDispose(root); } catch (e) { /* noop */ }
}

/* ⚠ Chrome の GPU が落ちると、3D を CPU で描く（WARP / SwiftShader）。この状態で毎秒 60 回描くと、
   Chrome の GPU プロセスのメモリが 1 分に数 GB ずつ増えて 40GB を超えた（2026-11-08）。 */
/** CPU で描いているなら、その描画器の名前を返す（GPU なら ""） */
export function softwareRenderer(renderer) {
  try {
    const gl = renderer.getContext();
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    const s = String(ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER));
    return /warp|basic render|swiftshader|llvmpipe|software/i.test(s) ? s : '';
  } catch (e) { return ''; }      // 調べられなければ続ける
}

/** 表情の名前を VRM の中の名前に読み替える（happy / Happy / happy の小文字。見つけた名前は av.names に覚える） */
export function exprName(av, k) {
  const names = av.names || (av.names = {});
  if (k in names) return names[k];
  const em = av.vrm && av.vrm.expressionManager;
  const n = em ? [k, k[0].toUpperCase() + k.slice(1), k.toLowerCase()].find((c) => em.getExpression(c)) || null : null;
  names[k] = n;
  return n;
}
export function setExpr(av, k, w) { const n = exprName(av, k); if (n) av.vrm.expressionManager.setValue(n, w); }

/** まばたきの閉じ具合（0〜1）。av.blinkT と av.nextBlink を進める。0.16 秒で閉じて開き、次は 1.8〜6 秒後 */
export function blinkStep(av, dt) {
  av.blinkT = (av.blinkT || 0) + dt;
  if (av.nextBlink == null) av.nextBlink = 2 + Math.random() * 3;
  if (av.blinkT <= av.nextBlink) return 0;
  const p = (av.blinkT - av.nextBlink) / 0.16;
  if (p >= 1) { av.blinkT = 0; av.nextBlink = 1.8 + Math.random() * 4.2; }
  return p < 0.5 ? p * 2 : Math.max(0, 2 - p * 2);
}

/** 感情の表情（three-vrm の名前。VRM0 の joy/sorrow などは読み替えられる） */
export const EMO_KEYS = ['happy', 'angry', 'sad', 'relaxed', 'surprised'];

/** 表情を目標へなめらかに寄せる（約 0.17 秒）。target は {表情: 重み}。
    floor は「下回らない重み」（開発版の酔い・眠いなど、ほかから来る表情。blink はここでは扱わない）。
    目標に無い感情の表情は 0 へ戻る。重みは av.exprW に持つ */
export function easeExpr(av, target, dt, floor = {}) {
  const w = av.exprW || (av.exprW = {});
  const keys = new Set([...EMO_KEYS, ...Object.keys(target), ...Object.keys(floor)]);
  keys.delete('blink');
  for (const k of keys) {
    const t = Math.max(+(target[k] || 0), +(floor[k] || 0));
    const c = w[k] || 0;
    w[k] = c + (t - c) * Math.min(1, dt * 6);
    setExpr(av, k, w[k]);
  }
}

/** まばたきを進めて当てる（笑顔が強いときは控えめ）。floor は下回らない閉じ具合（眠いと半目） */
export function applyBlink(av, dt, floor = 0) {
  const b = blinkStep(av, dt) * (1 - Math.min(0.8, (av.exprW && av.exprW.happy) || 0));
  setExpr(av, 'blink', Math.max(b, +floor || 0));
}

/** 母音が分からないときの口の形（開き具合 0〜1 から「あ」寄りに。少し「お」を揺らす） */
export function openMouthShape(open, now = performance.now()) {
  return { aa: open * 0.85, oh: open * 0.25 * (0.5 + 0.5 * Math.sin(now / 90)) };
}

/* ───────── カメラ・足元の影・背景（開発版の舞台と共通） ───────── */

/** 見え方の名前（画面の選択肢の順） */
export const VIEWS = { face: '顔', bust: '上半身', full: '全身' };

/** 見え方ごとのカメラの位置と注視点 → {p:[x,y,z], t:[x,y,z]}。fov は縦の画角（度）、aspect は横/縦。
    VRM の頭の高さから決める（背の高さが違うキャラでも同じ写り方になる） */
export function framing(v, view = 'bust', fov = 26, aspect = 1) {
  v.scene.updateMatrixWorld(true);
  const head = v.humanoid.getNormalizedBoneNode('head'), p = new THREE.Vector3();
  if (head) head.getWorldPosition(p); else p.set(0, 1.4, 0);
  const hy = p.y, tan = Math.tan(fov * Math.PI / 360);
  // 縦に入れたい高さ（m）→ 距離。横長でない画面（スマホの縦）では、横幅で切れないよう遠ざける
  const dist = (h, w) => Math.max(h / 2 / tan, w / 2 / (tan * Math.max(0.2, aspect)));
  if (view === 'face') return { p: [0, hy + 0.01, dist(0.56, 0.5)], t: [0, hy - 0.02, 0] };   // 頭と肩
  if (view === 'full') {
    // 頭のてっぺん（少し余白）。上の帯と下の入力欄に隠れないよう、上下に余白をとって少し上に寄せる
    const top = hy + 0.16;
    return { p: [0, top * 0.5, dist(top * 1.4, 0.9)], t: [0, top * 0.45, 0] };
  }
  return { p: [0, hy - 0.05, dist(0.7, 0.75)], t: [0, hy - 0.09, 0] };   // 上半身（胸から上）
}

let _blobTex = null;
function blobTex() {                              // 接地影（ぼかした丸）
  if (_blobTex) return _blobTex;
  const c = document.createElement('canvas'); c.width = c.height = 128;
  const g = c.getContext('2d'), gr = g.createRadialGradient(64, 64, 4, 64, 64, 62);
  gr.addColorStop(0, 'rgba(0,0,0,0.55)'); gr.addColorStop(0.55, 'rgba(0,0,0,0.25)'); gr.addColorStop(1, 'rgba(0,0,0,0)');
  g.fillStyle = gr; g.fillRect(0, 0, 128, 128);
  _blobTex = new THREE.CanvasTexture(c); _blobTex.colorSpace = THREE.SRGBColorSpace;
  return _blobTex;
}
/** 足元の影（床の上のぼかした丸）。scene に足して、毎フレーム placeBlob で腰の下へ動かす */
export function makeBlob() {
  const m = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({ map: blobTex(), transparent: true, depthWrite: false }));
  m.rotation.x = -Math.PI / 2; m.renderOrder = 1;
  return m;
}
const _bp = new THREE.Vector3();
/** 影を腰の真下に置く。sit なら座った形（前に少しずらして楕円に） */
export function placeBlob(blob, v, sit = false) {
  const hp = v && v.humanoid.getNormalizedBoneNode('hips');
  if (!hp) return;
  const p = hp.getWorldPosition(_bp);
  blob.position.set(p.x, 0.003, p.z + (sit ? 0.12 : 0));
  const k = sit ? 0.95 : 0.6;
  blob.scale.set(k, k * (sit ? 1.3 : 1), 1);
}

/** 360° パノラマ（横:縦 = 2:1）の背景。下半分を地面に投影するので、写っている床の上にキャラが立つ。
    height = パノラマを撮ったカメラの床からの高さ（m。合っていると床が自然な大きさになる）、radius = 地面に投影する広さ、rot = 向き（度） */
export function makePanorama(tex, { height = 1.6, radius = 20, rot = 0 } = {}) {
  tex.mapping = THREE.EquirectangularReflectionMapping;
  tex.colorSpace = THREE.SRGBColorSpace;
  const h = +height || 1.6;
  const sky = new GroundedSkybox(tex, h, +radius || 20);
  sky.position.y = h - 0.01;
  sky.rotation.y = (+rot || 0) * Math.PI / 180;
  return sky;
}
/** makePanorama で作ったものを捨てる */
export function disposePanorama(sky) {
  if (!sky) return;
  if (sky.parent) sky.parent.remove(sky);
  sky.material.map?.dispose(); sky.geometry.dispose(); sky.material.dispose();
}
