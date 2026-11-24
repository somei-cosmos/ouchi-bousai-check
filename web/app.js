"use strict";

// ---------- 定義 ----------
const TYPE = {
  room: { name: "部屋", color: "#4f46e5" },
  fixture: { name: "設備", color: "#64748b" },
  door: { name: "ドア", color: "#d97706" },
  window: { name: "窓", color: "#0284c7" },
};
const FURNITURE = [
  { key: "bookshelf", name: "本棚", emo: "📚", w: 0.8, d: 0.3, h: 1.8 },
  { key: "fridge", name: "冷蔵庫", emo: "🧊", w: 0.6, d: 0.65, h: 1.7 },
  { key: "cupboard", name: "食器棚", emo: "🍽️", w: 0.9, d: 0.45, h: 1.8 },
  { key: "chest", name: "タンス", emo: "👕", w: 0.8, d: 0.45, h: 1.5 },
  { key: "tv", name: "テレビ", emo: "📺", w: 1.0, d: 0.4, h: 1.0 },
  { key: "bed", name: "ベッド", emo: "🛏️", w: 1.0, d: 2.0, h: 0.5, bed: true },
];
const SUPPLIES = [
  { key: "water", name: "水", emo: "💧" },
  { key: "food", name: "非常食", emo: "🥫" },
  { key: "light", name: "懐中電灯", emo: "🔦" },
  { key: "aid", name: "救急箱", emo: "🩹" },
];
// 設備・防災用品（火災への備え・持ち出し）。持ち出し袋は中身を備蓄品と同じ仕組みで登録するので kind は supply
const EQUIP = [
  { key: "extinguisher", name: "消火器", emo: "🧯", label: true,
    note: "火元（コンロ）から消火器までの距離と、地震後に取りに行けるかを判定します。ラベルの写真から使用期限を読み取ります" },
  { key: "alarm", name: "火災警報器", emo: "🚨", label: true,
    note: "寝る部屋と階段（寝る部屋が2階以上のとき）に付いているかを判定します。交換の目安は製造から10年です" },
  { key: "breaker", name: "分電盤", emo: "⚡", note: "寝る位置から玄関へ行く途中で、どれだけ寄り道すれば届くかを判定します。防災マップの「ブレーカーを落とす」に場所を書きます" },
  { key: "gas", name: "ガスの元栓", emo: "🔥", note: "防災マップに場所を載せます（判定はしません）" },
  { key: "valve", name: "水道の元栓", emo: "🚰", note: "防災マップに場所を載せます（判定はしません）" },
  { key: "bag", name: "持ち出し袋", emo: "🎒", supply: true, note: "玄関の近くにあるか（玄関から3m以内が目安）、地震後に取りに行けるかを判定します" },
  { key: "shoes", name: "靴・スリッパ", emo: "👟", note: "寝る位置から手が届くか（0.6m 以内）を判定します" },
];
const EXT_NEAR_DAYS = 365, ALARM_LIFE = 10;
const DIRS = ["north", "east", "south", "west"];
const DIR_JA = { north: "北", east: "東", south: "南", west: "西" };
const OPP = { north: "south", south: "north", east: "west", west: "east" };
const NS = "http://www.w3.org/2000/svg";

// ---------- 状態 ----------
const state = {
  step: 1,
  house: null,         // 開いている家 {id, name, sample, history...}
  floors: [],          // 階 {id, plan:{id,image_url,width,height,scale_hint}, items, connections, scale:{room,area_m2}, baseView, planBox, view, viewBox}
  fi: 0,               // 表示中の階
  combinedView: null,  // 判定後（全階を並べた表示）の表示範囲
  hidden: new Set(),   // 非表示の type
  sel: null,           // 選択中の区画 index
  objects: [],         // 家具・備蓄品 {id, kind, key, name, emo, floor, cx, cy(その階の画像 px), w, d, h, facing, bed}
  objSel: null,
  judge: null,         // /api/judge の結果 {result, geometry}
  rental: true,
  advice: {},          // 賃貸/持ち家 → /api/advise の結果
  maxStep: 1,
  drag: null,
};
let nextId = 1;

// 表示中の階（判定後は全階を並べた表示）を指す。state.plan / items / connections / view などはここから読む
const cur = () => state.floors[state.fi];
const judgedView = () => state.step >= 4 && state.step <= 5 && state.judge && state.combinedView;
const viewTarget = () => (judgedView() ? state.combinedView : cur());
for (const k of ["plan", "items", "connections"]) {
  Object.defineProperty(state, k, { get: () => cur()?.[k] ?? (k === "plan" ? null : []), set: (v) => { if (cur()) cur()[k] = v; } });
}
for (const k of ["baseView", "planBox", "view", "viewBox"]) {
  Object.defineProperty(state, k, { get: () => viewTarget()?.[k], set: (v) => { if (viewTarget()) viewTarget()[k] = v; } });
}
let U = 0.6; // 「全体表示」のときの、画面 1px あたりの SVG の単位（文字や印の大きさを画面上でそろえる）
function baseUnits() {
  const vb = state.baseView, w = svg.clientWidth || 1, h = svg.clientHeight || 1;
  return vb ? Math.max(vb[2] / w, vb[3] / h) : 0.6;
}
const px = (n) => n * U; // 画面上の n px
let XF = { ox: 0, oy: 0, k: 1 }; // 階の画像の座標 → 表示の座標（全階を並べた表示のとき）
const T = (x, y) => [XF.ox + x * XF.k, XF.oy + y * XF.k];
const TR = (r) => ({ x0: XF.ox + r.x0 * XF.k, y0: XF.oy + r.y0 * XF.k, x1: XF.ox + r.x1 * XF.k, y1: XF.oy + r.y1 * XF.k });

const $ = (id) => document.getElementById(id);
let svg = $("plan"); // 描画先（ビフォー・アフターの表示中は一時的に差し替える）

// 動作モード（URL パラメータ）
//   ?demo=1 … 撮影用。保存済みの検出・助言結果を使い、Gemini をなるべく呼ばない
//   ?live=1 … 保存済みの結果を使わず、検出と助言を必ず Gemini で実行する（実際に動く場面の録画用）
//   なし    … 通常（同じ画像・同じ判定結果なら保存済みを使う）
const params = new URLSearchParams(location.search);
const DEMO = params.has("demo"), LIVE = params.has("live");
const MOCK = params.has("mock"); // 写真の判定を Gemini ではなく仮の判定で行う（写真が届くまでの確認用）
const MODE = DEMO ? "demo" : LIVE ? "live" : "";
const MODE_QS = MODE ? `?mode=${MODE}` : "";
const qs = (extra = {}) => { const q = new URLSearchParams({ ...(MODE ? { mode: MODE } : {}), ...extra }).toString(); return q ? `?${q}` : ""; };

// ---------- ユーティリティ ----------
function el(tag, attrs = {}, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}
function toast(msg, ms = 2600) {
  const t = $("toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), ms);
}
function svgPoint(evt) {
  const pt = svg.createSVGPoint();
  pt.x = evt.clientX;
  pt.y = evt.clientY;
  return pt.matrixTransform(svg.getScreenCTM().inverse());
}
function boxPx(b) {
  const { width: W, height: H } = state.plan;
  return { x0: (b[1] * W) / 1000, y0: (b[0] * H) / 1000, x1: (b[3] * W) / 1000, y1: (b[2] * H) / 1000 };
}
function pxToBox(r) {
  const { width: W, height: H } = state.plan;
  const c = (v, m) => Math.max(0, Math.min(1000, Math.round((v / m) * 1000)));
  return [c(r.y0, H), c(r.x0, W), c(r.y1, H), c(r.x1, W)];
}
const area = (b) => (b[2] - b[0]) * (b[3] - b[1]);

// 縮尺（1m あたりの画像ピクセル）
function ppmOf(f) {
  const sc = f?.scale;
  if (!sc || !(sc.area_m2 > 0)) return null;
  const room = f.items.find((it) => it.type === "room" && it.label === sc.room) || f.items.find((it) => it.type === "room" && it.label.includes(sc.room));
  if (!room) return null;
  const [y0, x0, y1, x1] = room.box_2d, W = f.plan.width, H = f.plan.height;
  return Math.sqrt((((x1 - x0) * W) / 1000) * (((y1 - y0) * H) / 1000) / sc.area_m2);
}
const ppm = () => ppmOf(cur());

// ---------- ステップ ----------
function setStep(n) {
  state.step = n;
  state.maxStep = Math.max(state.maxStep, n);
  document.querySelectorAll("#stepper li").forEach((li) => {
    const s = +li.dataset.step;
    li.classList.toggle("active", s === n);
    li.classList.toggle("done", s < n);
  });
  // 判定前・判定が古いときに 4・5 を開いたら、もう一度判定するよう促す
  const key = state.compare ? "compare" : n >= 4 && n <= 5 && !state.judge ? "stale" : String(n);
  document.querySelectorAll(".step-body").forEach((b) => (b.hidden = b.dataset.body !== key));
  if (n !== 2) state.sel = null;
  if (n !== 3) state.objSel = null;
  if (n === 3 || n === 6) setupScale();
  if (state.floors.length) applyView();
  render();
  if (n === 7) enterGeo();
}
$("stepper").addEventListener("click", (e) => {
  const li = e.target.closest("li");
  if (!li || !state.plan) return;
  const s = +li.dataset.step;
  if ((s >= 1 && s <= state.maxStep) || s === 6 || s === 7) setStep(s);
});

// ---------- STEP 1: 読み込み ----------
function busy(on, text) {
  $("busy").hidden = !on;
  if (text) $("busyText").textContent = text;
}
async function loadHouse(promise, { keepStep = false, selectFloor: selId = null } = {}) {
  $("step1Error").hidden = true;
  busy(true, "Gemini が間取りを読み取っています…");
  try {
    const res = await promise;
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "読み込みに失敗しました");
    state.house = data;
    state.floors = data.floors.map((f) => ({
      id: f.id, plan: f.plan, items: f.plan.items, connections: f.plan.connections || [],
      scale: f.scale || f.plan.scale_hint || null,
    }));
    state.objects = data.objects || [];
    nextId = Math.max(0, ...state.objects.map((o) => o.id)) + 1;
    state.rental = data.rental ?? true;
    state.household = { adult: 1, child: 0, infant: 0, elder: 0, pet: 0, ...(data.household || {}) };
    state.judge = null;
    state.judgeStale = false;
    state.combinedView = null;
    state.advice = {};
    if (!keepStep) state.maxStep = 2;
    state.sel = null;
    state.objSel = null;
    for (let i = 0; i < state.floors.length; i++) { state.fi = i; computeViewBox(); }
    const si = state.floors.findIndex((f) => f.id === selId);
    state.fi = si >= 0 ? si : 0;
    $("stageEmpty").hidden = true;
    svg.removeAttribute("hidden"); // SVG 要素には .hidden プロパティがないので属性を直接外す
    $("zoombar").hidden = false;
    setStep(keepStep ? state.step : 2);
    const live = data.floors.some((f) => !f.plan.cached);
    if (!DEMO) toast(live ? `Gemini（${data.floors.find((f) => !f.plan.cached).plan.model || "Flash"}）で間取りを読み取りました` : `「${data.name}」を開きました`);
  } catch (err) {
    $("step1Error").textContent = err.message;
    $("step1Error").hidden = false;
    toast(err.message, 4000);
  } finally {
    busy(false);
  }
}
async function uploadFile(file) {
  if (!file) return;
  const res = await fetch("/api/houses", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: file.name.replace(/\.\w+$/, "") || "わが家" }),
  });
  const { id } = await res.json();
  const fd = new FormData();
  fd.append("file", file);
  loadHouse(fetch(`/api/houses/${id}/floors${qs({ floor: "1F" })}`, { method: "POST", body: fd }));
}
const openHouse = (hid) => loadHouse(fetch(`/api/houses/${hid}${qs()}`));
$("sampleBtn").onclick = () => openHouse("sample-1k");
$("sampleHouseBtn").onclick = () => openHouse("sample-house");
async function renderHouseList() {
  try {
    const { houses } = await (await fetch("/api/houses")).json();
    const mine = houses.filter((h) => !h.sample);
    $("houseListWrap").hidden = !mine.length;
    $("houseList").innerHTML = mine.map((h) =>
      `<li data-id="${esc(h.id)}"><b>${esc(h.name)}</b><small>${h.floors.join("・") || "間取りなし"}・家具など ${h.objects} 点・${esc(h.updated || "")}</small></li>`).join("");
    $("houseList").querySelectorAll("li").forEach((li) => (li.onclick = () => openHouse(li.dataset.id)));
  } catch { /* 一覧が取れなくても続ける */ }
}

// ---------- 階の切り替え ----------
function selectFloor(i) {
  state.fi = i;
  state.sel = null;
  state.objSel = null;
  if (state.step === 3) setupScale();
  applyView();
  render();
}
function renderFloorTabs() {
  const tabs = $("floorTabs");
  const show = state.floors.length && !judgedView() && !state.compare && (state.floors.length > 1 || state.step === 2);
  tabs.hidden = !show;
  if (!show) return;
  tabs.innerHTML = state.floors.map((f, i) => `<button class="${i === state.fi ? "on" : ""}" data-i="${i}">${esc(f.id)}</button>`).join("") +
    (state.step === 2 ? `<button class="add" id="addFloorBtn" title="階の間取り図を追加">＋ 階を追加</button>` : "");
  tabs.querySelectorAll("button[data-i]").forEach((b) => (b.onclick = () => selectFloor(+b.dataset.i)));
  $("addFloorBtn")?.addEventListener("click", () => $("floorFile").click());
}
$("floorFile").onchange = async (e) => {
  const file = e.target.files[0];
  if (!file || !state.house) return;
  await saveHouseNow();
  const fid = `${state.floors.length + 1}F`;
  const fd = new FormData();
  fd.append("file", file);
  e.target.value = "";
  await loadHouse(fetch(`/api/houses/${state.house.id}/floors${qs({ floor: fid })}`, { method: "POST", body: fd }), { keepStep: true, selectFloor: fid });
};

// ---------- 家の保存（家具・備蓄・縮尺など。少し待ってまとめて保存） ----------
let saveTimer = null;
function scheduleSave() {
  if (!state.house) return;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(saveHouseNow, 600);
}
async function saveHouseNow() {
  clearTimeout(saveTimer);
  if (!state.house) return;
  const scales = Object.fromEntries(state.floors.map((f) => [f.id, f.scale]));
  await fetch(`/api/houses/${state.house.id}`, {
    method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ objects: state.objects.map(({ sendName, analyzing, reading, ...o }) => o), scales, rental: state.rental, household: state.household, inspections: state.house.inspections,
      room_floor: state.floors.length === 1 ? state.house.room_floor || null : null }),
  });
}
$("fileInput").onchange = (e) => uploadFile(e.target.files[0]);
const dz = $("dropzone");
["dragenter", "dragover"].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.add("dragover"); }));
["dragleave", "drop"].forEach((t) => dz.addEventListener(t, () => dz.classList.remove("dragover")));
dz.addEventListener("drop", (e) => { e.preventDefault(); uploadFile(e.dataTransfer.files[0]); });

// ---------- 表示範囲（拡大縮小・パン） ----------
function computeViewBox() {
  const { width: W, height: H } = state.plan;
  let x0 = W, y0 = H, x1 = 0, y1 = 0;
  for (const it of state.items) {
    const r = boxPx(it.box_2d);
    x0 = Math.min(x0, r.x0); y0 = Math.min(y0, r.y0); x1 = Math.max(x1, r.x1); y1 = Math.max(y1, r.y1);
  }
  if (x1 <= x0) { x0 = 0; y0 = 0; x1 = W; y1 = H; }
  state.planBox = { x0, y0, x1, y1 }; // 間取りの外枠（外に出すラベルの基準）
  const m = 14;
  state.baseView = [Math.max(0, x0 - m), Math.max(0, y0 - m), Math.min(W, x1 + m) - Math.max(0, x0 - m), Math.min(H, y1 + m) - Math.max(0, y0 - m)];
  resetView();
}
function resetView() {
  const [x, y, w, h] = state.baseView;
  state.view = { k: 1, cx: x + w / 2, cy: y + h / 2 };
  applyView();
}
function applyView() {
  const [, , w, h] = state.baseView, { k, cx, cy } = state.view;
  state.viewBox = [cx - w / k / 2, cy - h / k / 2, w / k, h / k];
  svg.setAttribute("viewBox", state.viewBox.join(" "));
  $("zoomLevel").textContent = `${Math.round(k * 100)}%`;
}
function zoomAt(factor, x, y) {
  const k = Math.max(0.7, Math.min(6, state.view.k * factor));
  const f = state.view.k / k;
  state.view = { k, cx: x + (state.view.cx - x) * f, cy: y + (state.view.cy - y) * f };
  applyView();
}
svg.addEventListener("wheel", (e) => {
  e.preventDefault();
  const p = svgPoint(e);
  zoomAt(e.deltaY < 0 ? 1.15 : 1 / 1.15, p.x, p.y);
}, { passive: false });
$("zoomIn").onclick = () => zoomAt(1.3, state.view.cx, state.view.cy);
$("zoomOut").onclick = () => zoomAt(1 / 1.3, state.view.cx, state.view.cy);
$("zoomFit").onclick = () => resetView();

// ---------- ラベルの配置（重なりを避け、無理なら引き出し線で外へ） ----------
let labels = [];      // この描画で置くラベル
let obstacles = [];   // ラベルを重ねたくない物 {x0,y0,x1,y1}
function textW(t, fs) {
  let w = 0;
  for (const ch of t) w += /[\x00-\x7f]/.test(ch) ? fs * 0.6 : fs * 1.02;
  return w;
}
function labelBox(text, fs, x, y, anchor) {
  const w = textW(text, fs) + 2;
  const x0 = anchor === "middle" ? x - w / 2 : anchor === "start" ? x : x - w;
  return { x0, y0: y - fs * 0.88, x1: x0 + w, y1: y + fs * 0.22 };
}
const hit = (a, b) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
function addLabel(L) {
  // L = {text, cls, fs, ax, ay（引き出し線の根元）, cands:[[x,y,anchor]], own（自分の物の範囲）, prio, outside, parentCls}
  labels.push(L);
}
function placeLabels(parent) {
  const placed = [];
  const outside = [];
  const pb = state.planBox;
  for (const L of [...labels].sort((a, b) => a.prio - b.prio)) {
    let spot = null;
    if (!L.outside) {
      for (const [x, y, anchor] of L.cands) {
        const b = labelBox(L.text, L.fs, x, y, anchor);
        if (obstacles.some((o) => o !== L.own && !(L.overFall && o.fall) && hit(b, o)) || placed.some((p) => hit(b, p))) continue;
        spot = { x, y, anchor, b };
        break;
      }
    }
    let lead = false;
    if (!spot) {
      // 間取りの外（近い方の左右）へ出し、引き出し線でつなぐ
      const left = L.ax < (pb.x0 + pb.x1) / 2;
      const x = left ? pb.x0 - 12 : pb.x1 + 12, anchor = left ? "end" : "start";
      const step = L.fs + 4;
      for (const dy of [0, step, -step, 2 * step, -2 * step, 3 * step, -3 * step, 4 * step, 5 * step]) {
        const y = L.ay + L.fs * 0.35 + dy;
        const b = labelBox(L.text, L.fs, x, y, anchor);
        if (!outside.some((p) => hit(b, p))) { spot = { x, y, anchor, b }; break; }
      }
      spot ||= { x, y: L.ay, anchor, b: labelBox(L.text, L.fs, x, L.ay, anchor) };
      outside.push(spot.b);
      lead = true;
    }
    placed.push(spot.b);
    const g = el("g", { class: `lbl ${L.parentCls || ""}` }, parent);
    if (lead) {
      const ex = spot.anchor === "end" ? spot.b.x1 + 2 : spot.b.x0 - 2, ey = spot.y - L.fs * 0.33;
      const bend = spot.anchor === "end" ? pb.x0 - 4 : pb.x1 + 4; // 外枠のすぐ外で折る
      el("polyline", { class: `leader tone-${L.tone || "plain"}`, points: `${L.ax},${L.ay} ${bend},${ey} ${ex},${ey}` }, g);
      el("circle", { class: `leader-dot tone-${L.tone || "plain"}`, cx: L.ax, cy: L.ay, r: 2.2 }, g);
    }
    const t = el("text", { class: L.cls, x: spot.x, y: spot.y, "text-anchor": spot.anchor, style: `font-size:${L.fs}px` }, g);
    t.textContent = L.text;
  }
}

// ---------- 描画 ----------
function render() {
  const geoOn = state.step === 7;
  $("geoMap").hidden = !geoOn;
  if (geoOn) {
    svg.setAttribute("hidden", "");
    $("zoombar").hidden = true;
    $("floorTabs").hidden = true;
    $("compareStage").hidden = true;
    renderPanel();
    return;
  }
  if (state.plan && !state.compare) { svg.removeAttribute("hidden"); $("zoombar").hidden = false; }
  if (!state.plan) return;
  if (state.compare) { renderCompare(); renderPanel(); return; }
  drawScene();
  renderFloorTabs();
  renderPanel();
}
function drawScene() {
  svg.innerHTML = "";
  labels = [];
  obstacles = [];
  const judged = !!judgedView();
  svg.setAttribute("viewBox", state.viewBox.join(" "));
  U = baseUnits(); // 拡大中も「全体表示」時の大きさで描く（拡大すると一緒に大きくなる）

  if (judged) {
    // 判定後：全階を左から並べて表示（判定の図形はこの並べた座標で返ってくる）
    const fi0 = state.fi;
    state.judge.transforms.forEach((t) => {
      const i = state.floors.findIndex((f) => f.id === t.id);
      if (i < 0) return;
      state.fi = i;
      XF = t;
      drawFloor(el("g", { transform: `translate(${t.ox} ${t.oy}) scale(${t.k})` }, svg), true);
    });
    state.fi = fi0;
    XF = { ox: 0, oy: 0, k: 1 };
    drawJudgeUnder(svg); // 倒れる範囲はベッドの上にも見えるよう家具より前面に
    drawJudgeOver(svg);
  } else {
    drawFloor(svg, false);
  }
  if (state.step >= 3) placeLabels(el("g", { class: "labels" }, svg));
}

function drawFloor(parent, judged) {
  el("image", { href: state.plan.image_url, x: 0, y: 0, width: state.plan.width, height: state.plan.height }, parent);
  const gBoxes = el("g", { class: judged ? "dim faint" : state.step >= 3 ? "dim" : "" }, parent);
  const order = state.items
    .map((it, i) => ({ it, i }))
    .filter(({ it }) => !state.hidden.has(it.type))
    .filter(({ it }) => !judged || it.type === "room")
    .sort((a, b) => (a.i === state.sel) - (b.i === state.sel) || area(b.it.box_2d) - area(a.it.box_2d));
  for (const { it, i } of order) drawBox(gBoxes, it, i);

  if (state.step >= 3) {
    const gObj = el("g", { class: judged || state.step === 6 ? "locked" : "" }, parent);
    // ベッドを先に描き、ほかの家具の正面（赤い辺）がベッドに隠れないようにする
    const objs = state.objects.filter((o) => (o.floor || state.floors[0].id) === cur().id)
      .sort((a, b) => !!b.bed - !!a.bed || (a.kind === "supply") - (b.kind === "supply"));
    for (const o of objs) (o.kind === "furniture" ? drawFurniture : drawSupply)(gObj, o);
  }
}

function drawBox(parent, it, i) {
  const r = boxPx(it.box_2d);
  const color = TYPE[it.type]?.color || "#999";
  const sel = i === state.sel && state.step === 2;
  const g = el("g", { class: `box ${it.type}${sel ? " sel" : ""}` }, parent);
  el("rect", { class: "body", x: r.x0, y: r.y0, width: r.x1 - r.x0, height: r.y1 - r.y0, fill: color, stroke: color, rx: 1.5 }, g);
  if (it.type === "room" || it.type === "fixture" || sel) {
    const t = el("text", { x: r.x0 + 3, y: r.y0 + 11.5, fill: color }, g);
    t.textContent = it.label;
  }
  if (state.step === 2) {
    g.addEventListener("pointerdown", (e) => startDrag(e, { type: "box", i, mode: "move" }));
    if (sel) {
      const mx = (r.x0 + r.x1) / 2, my = (r.y0 + r.y1) / 2;
      const hs = { nw: [r.x0, r.y0], n: [mx, r.y0], ne: [r.x1, r.y0], e: [r.x1, my], se: [r.x1, r.y1], s: [mx, r.y1], sw: [r.x0, r.y1], w: [r.x0, my] };
      const cursors = { nw: "nwse", se: "nwse", ne: "nesw", sw: "nesw", n: "ns", s: "ns", e: "ew", w: "ew" };
      for (const [h, [x, y]] of Object.entries(hs)) {
        const hd = el("rect", { class: "handle", x: x - 3, y: y - 3, width: 6, height: 6, rx: 1.2, stroke: color, style: `cursor:${cursors[h]}-resize` }, svg);
        hd.addEventListener("pointerdown", (e) => startDrag(e, { type: "box", i, mode: h }));
      }
    }
  }
}

function objRect(o, p) {
  const along = o.w * p, depth = o.d * p;
  const ns = o.facing === "north" || o.facing === "south";
  const w = ns ? along : depth, h = ns ? depth : along;
  return { x0: o.cx - w / 2, y0: o.cy - h / 2, x1: o.cx + w / 2, y1: o.cy + h / 2 };
}
function edge(r, dir, inset = 0) {
  return {
    north: [r.x0 + inset, r.y0, r.x1 - inset, r.y0],
    south: [r.x0 + inset, r.y1, r.x1 - inset, r.y1],
    east: [r.x1, r.y0 + inset, r.x1, r.y1 - inset],
    west: [r.x0, r.y0 + inset, r.x0, r.y1 - inset],
  }[dir];
}
// 物の周りのラベル候補（後ろ側 → 横 → 正面の順。正面は倒れる側なので最後）
function aroundCands(r, fs, back) {
  const cx = (r.x0 + r.x1) / 2, cy = (r.y0 + r.y1) / 2;
  const c = {
    south: [cx, r.y1 + fs + 1, "middle"], north: [cx, r.y0 - 3, "middle"],
    east: [r.x1 + 3, cy + fs * 0.35, "start"], west: [r.x0 - 3, cy + fs * 0.35, "end"],
  };
  const order = back ? [back, ...{ north: ["east", "west"], south: ["east", "west"], east: ["south", "north"], west: ["south", "north"] }[back], OPP[back]]
    : ["south", "north", "east", "west"];
  return order.map((d) => c[d]);
}

function drawFurniture(parent, o) {
  const p = ppm();
  if (!p) return;
  const r = objRect(o, p);
  const R = TR(r); // 表示の座標（ラベル・障害物用）
  obstacles.push(R);
  const [ocx, ocy] = T(o.cx, o.cy);
  const g = el("g", { class: `obj${o.id === state.objSel ? " sel" : ""}` }, parent);
  if (rotAnim?.id === o.id) { // 向きを変えた直後：前の向きから 0.3 秒で回して見せる（途中で描き直しても続きから）
    const t = performance.now() - rotAnim.t;
    if (t < 300) {
      g.classList.add("rotating");
      g.style.setProperty("--rot0", `${-rotAnim.step * 90}deg`);
      g.style.animationDelay = `${-t}ms`;
    } else rotAnim = null;
  }
  el("rect", { class: "base", x: r.x0, y: r.y0, width: r.x1 - r.x0, height: r.y1 - r.y0, rx: 1.5 }, g);
  const fs = px(16);
  if (o.bed) {
    // 枕（頭側 = 正面の反対）
    const head = OPP[o.facing], w = r.x1 - r.x0, h = r.y1 - r.y0, t = 0.35 * p, m = 0.08 * p;
    const pr = {
      north: [r.x0 + m, r.y0 + m, w - 2 * m, t], south: [r.x0 + m, r.y1 - m - t, w - 2 * m, t],
      west: [r.x0 + m, r.y0 + m, t, h - 2 * m], east: [r.x1 - m - t, r.y0 + m, t, h - 2 * m],
    }[head];
    el("rect", { class: "pillow", x: pr[0], y: pr[1], width: pr[2], height: pr[3], rx: 2 }, g);
    // ベッドは大きいので、名前は足側の内側に
    const foot = edge(R, o.facing, 0);
    const inside = { south: [ocx, R.y1 - 4, "middle"], north: [ocx, R.y0 + fs + 3, "middle"],
      east: [R.x1 - 3, ocy + 3, "end"], west: [R.x0 + 3, ocy + 3, "start"] }[o.facing];
    addLabel({ text: `${o.name}（${WHO_JA[o.who || "adult"]}）`, cls: "name", fs, ax: (foot[0] + foot[2]) / 2, ay: (foot[1] + foot[3]) / 2,
      cands: [inside, ...aroundCands(R, fs, o.facing)], own: R, prio: 3 });
  } else {
    const [x1, y1, x2, y2] = edge(r, o.facing, 0.5);
    el("line", { class: "front-bg", x1, y1, x2, y2 }, g); // 白いふち（ベッドや床の上でも見えるように）
    el("line", { class: "front", x1, y1, x2, y2 }, g);
    addLabel({ text: o.name, cls: "name", fs, ax: ocx, ay: ocy, cands: aroundCands(R, fs, OPP[o.facing]), own: R, prio: 2 });
  }
  const emo = el("text", { class: "emo", x: o.cx, y: o.cy }, g);
  emo.textContent = o.emo;
  const lv = measureLevel(o);
  if (!o.bed && lv !== "none") drawShield(g, r.x1, r.y0, px(12) / XF.k, lv);
  g.addEventListener("pointerdown", (e) => startDrag(e, { type: "obj", id: o.id }));
}
// 転倒防止策の盾マーク（緑 = 倒れない、黄 = 倒れにくい）
function drawShield(parent, x, y, s, level) {
  const g = el("g", { class: `shield ${level}`, transform: `translate(${x} ${y}) scale(${s})` }, parent);
  el("path", { class: "sh-body", d: "M0,-1 L0.86,-0.66 L0.78,0.3 Q0.5,0.85 0,1.08 Q-0.5,0.85 -0.78,0.3 L-0.86,-0.66 Z" }, g);
  el("path", { class: "sh-mark", d: level === "strong" ? "M-0.42,0.02 L-0.1,0.34 L0.46,-0.3" : "M0,-0.5 L0,0.18 M0,0.46 L0,0.5" }, g);
  return g;
}

function supplyStatus(o) {
  const r = state.step >= 4 && state.judge?.result["e_備蓄品・懐中電灯"].find((x) => x["名前"] === o.sendName);
  if (!r) return "";
  return r["下敷きになる"].length || !r["地震後に到達できる"] ? " ng" : " ok";
}
function equipStatus(o) {
  const R = state.step >= 4 && state.judge?.result, n = o.sendName;
  const G = R?.["g_火災への備え"], H = R?.["h_持ち出し袋・靴"];
  if (!G && !H) return "";
  const f = (list) => (list || []).find((x) => x["名前"] === n);
  let r;
  if ((r = f(G?.["消火器"]))) return !r["地震後に寝る位置から取りに行ける"] || r["期限の状態"] === "期限切れ" ? " ng" : r["期限の状態"] !== "期限内" ? " warn" : " ok";
  if ((r = f(G?.["住宅用火災警報器"]?.["警報器"]))) return r["交換の目安"].includes("過ぎ") ? " ng" : r["交換の目安"].includes("以内") ? " ok" : " warn";
  if ((r = f(G?.["分電盤"]))) return r["地震後に届く"] ? " ok" : " ng";
  if ((r = f(H?.["靴・スリッパ"]))) return r["手が届く"] ? " ok" : " ng";
  return "";
}
function drawSupply(parent, o) {
  const isE = o.kind === "equip";
  const g = el("g", { class: `obj supply${isE ? " equip" : ""}${o.id === state.objSel ? " sel" : ""}${isE ? equipStatus(o) : supplyStatus(o)}` }, parent);
  const sr = px(14) / XF.k; // 丸の半径（画面で 14px）。設備は角の丸い四角
  if (isE) el("rect", { x: o.cx - sr, y: o.cy - sr, width: sr * 2, height: sr * 2, rx: sr * 0.3 }, g);
  else el("circle", { cx: o.cx, cy: o.cy, r: sr }, g);
  const emo = el("text", { class: "emo", x: o.cx, y: o.cy + 0.5, style: `font-size:${sr * 1.25}px` }, g);
  emo.textContent = o.emo;
  const r = TR({ x0: o.cx - sr, y0: o.cy - sr, x1: o.cx + sr, y1: o.cy + sr });
  obstacles.push(r);
  const [ax, ay] = T(o.cx, o.cy);
  addLabel({ text: o.name, cls: "name", fs: px(16), ax, ay, cands: aroundCands(r, px(16), "south"), own: r, prio: 4 });
  g.addEventListener("pointerdown", (e) => startDrag(e, { type: "obj", id: o.id }));
}

// ---------- STEP 4: 判定結果の描画（SVG） ----------
const ORIGIN = { south: "top", north: "bottom", east: "left", west: "right" };
// 避難経路（玄関・バルコニー・備蓄品）をふさいだ家具の名前
function blockerNames() {
  const R = state.judge.result, names = new Set();
  const add = (r) => (r?.["ふさいでいる家具"] || []).forEach((n) => names.add(n));
  add(R["c_玄関への避難経路"]);
  add(R["d_バルコニーへの避難経路"]);
  R["e_備蓄品・懐中電灯"].forEach(add);
  return names;
}
function drawJudgeUnder(parent) {
  const G = state.judge.geometry, blockers = blockerNames();
  const g = el("g", { class: "jfall" }, parent);
  G.furniture.forEach((f, i) => {
    if (!f.fall) return;
    const [x0, y0, x1, y1] = f.fall;
    el("rect", { class: "fall", x: x0, y: y0, width: x1 - x0, height: y1 - y0, rx: 1.5,
      "data-i": i, style: `transform-origin:${ORIGIN[f.facing]}` }, g);
    obstacles.push({ x0, y0, x1, y1, fall: true });
    if (blockers.has(f.name)) {
      // 経路をふさいだ家具：倒れた瞬間に輪郭を光らせる
      const u = [Math.min(x0, f.rect[0]), Math.min(y0, f.rect[1]), Math.max(x1, f.rect[2]), Math.max(y1, f.rect[3])];
      el("rect", { class: "glow", x: u[0] - 2, y: u[1] - 2, width: u[2] - u[0] + 4, height: u[3] - u[1] + 4, rx: 3, "data-i": i }, g);
    }
  });
}
function polyline(parent, pts, cls) {
  return el("polyline", { class: cls, points: pts.map((p) => p.join(",")).join(" "), pathLength: 1 }, parent);
}
// 並べた表示の座標で、その点を含む階の外枠
function floorBoxAt([x, y]) {
  let best = null, bd = Infinity;
  for (const t of state.judge.transforms) {
    const f = state.floors.find((v) => v.id === t.id);
    if (!f?.planBox) continue;
    const b = { x0: t.ox + f.planBox.x0 * t.k, y0: t.oy + f.planBox.y0 * t.k, x1: t.ox + f.planBox.x1 * t.k, y1: t.oy + f.planBox.y1 * t.k };
    const d = Math.max(b.x0 - x, 0, x - b.x1) + Math.max(b.y0 - y, 0, y - b.y1);
    if (d < bd) { bd = d; best = b; }
  }
  return best;
}
// 経路を階ごとの区間に分ける（階段で別の階へ移ると座標が大きく飛ぶ）
function splitPath(pts) {
  const jump = (state.judge.geometry.ppm || 50) * 0.5;
  const segs = [[pts[0]]];
  for (let i = 1; i < pts.length; i++) {
    const [a, b] = [pts[i - 1], pts[i]];
    if (Math.hypot(b[0] - a[0], b[1] - a[1]) > jump) segs.push([]);
    segs[segs.length - 1].push(b);
  }
  return segs.filter((sg) => sg.length > 1 || segs.length === 1);
}
const pathLen = (pts) => pts.slice(1).reduce((s, p, i) => s + Math.hypot(p[0] - pts[i][0], p[1] - pts[i][1]), 0);
// 区間を描き、区間の間を「階段」の弧でつなぐ。描いた要素を順番どおりに返す（演出用）
function drawRoute(parent, pts, cls, linkCls) {
  const parts = [];
  const segs = splitPath(pts);
  segs.forEach((sg, i) => {
    if (i > 0) {
      const [a, b] = [segs[i - 1][segs[i - 1].length - 1], sg[0]];
      // 部屋に重ならないよう、近い方の外壁から外へ出て、間取りの上を回って次の階へ
      const fa = floorBoxAt(a), fb = floorBoxAt(b), gp = px(20);
      const ex = (p, f) => (p[0] - f.x0 < f.x1 - p[0] ? f.x0 - gp : f.x1 + gp);
      const xa = ex(a, fa), xb = ex(b, fb), top = Math.min(fa.y0, fb.y0) - px(64); // 階の名前・方位記号より上
      const path = el("path", { class: `stair-link ${linkCls}`, pathLength: 1, style: `stroke-width:${px(linkCls === "ok" ? 4 : 3)}px`,
        d: `M${a[0]},${a[1]} L${xa},${a[1]} L${xa},${top} L${xb},${top} L${xb},${b[1]} L${b[0]},${b[1]}` }, parent);
      const t = el("text", { class: `stair-label ${linkCls}`, x: (xa + xb) / 2, y: top - px(8), "text-anchor": "middle", style: `font-size:${px(18)}px` }, parent);
      t.textContent = "階段";
      parts.push({ el: path, label: t, len: 0, link: true });
    }
    const line = polyline(parent, sg, cls);
    line.style.strokeWidth = `${px(cls.includes("sub") ? 3 : cls.includes("blocked") ? 3.5 : 6)}px`; // 画面上の太さ
    parts.push({ el: line, len: pathLen(sg) });
  });
  return parts;
}
function drawJudgeOver(parent) {
  const G = state.judge.geometry, R = state.judge.result;
  const g = el("g", { class: "jroutes" }, parent);
  routeParts = {};
  for (const [name, b] of Object.entries(G.blocked)) {
    if (name !== "玄関" && name !== "バルコニー") continue; // 備蓄品は丸の色で示す（線とラベルが重なるため）
    routeParts[`x:${name}`] = drawRoute(g, b.path, "route-blocked", "ng");
    const [ax, ay] = b.path[b.path.length - 1];
    addLabel({ text: `${name}へ 行けない`, cls: "tag tag-ng", tone: "ng", parentCls: "tag", fs: px(18), ax, ay, cands: [], outside: true, prio: 5 });
  }
  for (const [name, pts] of Object.entries(G.routes)) {
    const main = name === "玄関" || name === "バルコニー";
    routeParts[name] = drawRoute(g, pts, main ? "route" : "route sub", main ? "ok" : "sub");
    if (main) {
      const [ax, ay] = pts[pts.length - 1];
      const d = R[name === "玄関" ? "c_玄関への避難経路" : "d_バルコニーへの避難経路"]["地震後の距離_m"];
      addLabel({ text: `${name}へ ${d}m`, cls: "tag tag-ok", tone: "ok", parentCls: "tag", fs: px(18), ax, ay, cands: [], outside: true, prio: 5 });
    }
  }
  // ✕ と「通行不可」（同じ地点、または同じ家具がふさいでいて 1m 以内のものは1つにまとめる）
  const seen = [];
  const gx = el("g", { class: "jmarks" }, parent);
  const fallOf = (p) => (G.furniture || []).findIndex((f) => f.fall &&
    p[0] >= f.fall[0] - 1 && p[0] <= f.fall[2] + 1 && p[1] >= f.fall[1] - 1 && p[1] <= f.fall[3] + 1);
  const sameMark = (p, q) => {
    const d = Math.hypot(p[0] - q[0], p[1] - q[1]);
    if (d < 12) return true;
    const fp = fallOf(p);
    return fp >= 0 && fp === fallOf(q) && d < (G.ppm || 100) * 1.0;
  };
  for (const b of Object.values(G.blocked)) {
    if (!b.hit || seen.some((p) => sameMark(p, b.hit))) continue;
    seen.push(b.hit);
    const [x, y] = b.hit, r = px(15);
    const m = el("g", { class: "xmark", style: `transform-origin:${x}px ${y}px` }, gx);
    el("circle", { cx: x, cy: y, r: r * 1.45, class: "xbg" }, m);
    for (const cls of ["xw", "xc"]) {
      el("line", { class: cls, x1: x - r, y1: y - r, x2: x + r, y2: y + r }, m);
      el("line", { class: cls, x1: x - r, y1: y + r, x2: x + r, y2: y - r }, m);
    }
    const own = { x0: x - r * 1.45, y0: y - r * 1.45, x1: x + r * 1.45, y1: y + r * 1.45 };
    obstacles.push(own);
    const xf = px(20), gapx = r * 1.7;
    addLabel({ text: "通行不可", cls: "xlabel", tone: "x", parentCls: "xtag", fs: xf, ax: x, ay: y, own, prio: 1, overFall: true,
      cands: [[x + gapx, y + xf * 0.35, "start"], [x - gapx, y + xf * 0.35, "end"], [x, y - gapx, "middle"], [x, y + gapx + xf * 0.8, "middle"]] });
  }
}

let routeParts = {};
// 揺れ → 家具が倒れる（経路をふさぐ家具は一拍置いて強調）→ 経路 → ✕ の順に見せる（約4.5秒）
function animateJudge() {
  const G = state.judge.geometry, blockers = blockerNames();
  const SHAKE = 1200;
  svg.animate(
    Array.from({ length: 15 }, (_, i) => ({
      transform: i === 14 ? "none" : `translate(${(i % 2 ? -1 : 1) * (8 - i * 0.5)}px, ${((i % 3) - 1) * 3}px) rotate(${i % 2 ? -0.5 : 0.5}deg)`,
    })),
    { duration: SHAKE, easing: "linear" });
  svg.querySelectorAll(".obj:not(.supply) .base").forEach((r) =>
    r.animate([{ transform: "rotate(0)" }, { transform: "rotate(3deg)" }, { transform: "rotate(-3deg)" }, { transform: "rotate(0)" }],
      { duration: 300, iterations: 4, easing: "ease-in-out" }));

  // 対策済みの家具は倒れない：揺れが収まったところで盾マークを弾ませる
  svg.querySelectorAll(".shield").forEach((m) =>
    m.animate([{ opacity: 0.4 }, { opacity: 1, filter: "drop-shadow(0 0 6px #22c55e)" }, { opacity: 1 }],
      { duration: 900, delay: SHAKE - 200, easing: "ease-out" }));
  // 倒れる順番：ふさがない家具を先に、経路をふさぐ家具を後に（最後に一拍置く）
  const idx = G.furniture.map((f, i) => i).filter((i) => G.furniture[i].fall)
    .sort((a, b) => blockers.has(G.furniture[a].name) - blockers.has(G.furniture[b].name));
  const ease = "cubic-bezier(.5,0,.9,.5)"; // 倒れる勢い（だんだん速く）
  let t = SHAKE + 100;
  for (const i of idx) {
    const f = G.furniture[i];
    const axis = f.facing === "north" || f.facing === "south" ? "scaleY" : "scaleX";
    svg.querySelector(`rect.fall[data-i="${i}"]`)?.animate(
      [{ transform: `${axis}(0)` }, { transform: `${axis}(1)` }], { duration: 520, delay: t, easing: ease, fill: "backwards" });
    t += 520;
    const glow = svg.querySelector(`rect.glow[data-i="${i}"]`);
    if (glow) {
      // 倒れた瞬間に小さく揺れ、輪郭を光らせて 0.5 秒ほど止める
      svg.animate([{ transform: "translateY(0)" }, { transform: "translateY(3px)" }, { transform: "translateY(-1px)" }, { transform: "none" }],
        { duration: 220, delay: t });
      glow.animate([{ opacity: 0, strokeWidth: 1 }, { opacity: 1, strokeWidth: 6, offset: 0.25 }, { opacity: 0.6, strokeWidth: 3, offset: 0.5 },
        { opacity: 1, strokeWidth: 6, offset: 0.75 }, { opacity: 0, strokeWidth: 2 }], { duration: 1100, delay: t, easing: "ease-in-out" });
      t += 650;
    } else {
      t += 150;
    }
  }
  const t0 = t + 100;
  // 経路は区間ごとに順に描く（階をまたぐときは、階段の弧を挟んで次の階へ）
  let routeEnd = t0 + 900;
  for (const [name, parts] of Object.entries(routeParts)) {
    const total = parts.reduce((s, p) => s + p.len, 0) || 1;
    const multi = parts.some((p) => p.link);
    let tt = t0 + (name.startsWith("x:") ? 200 : 0);
    for (const part of parts) {
      if (part.link) {
        part.el.animate(name.startsWith("x:") ? [{ opacity: 0 }, { opacity: 1 }] : [{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }],
          { duration: 350, delay: tt, easing: "ease-in-out", fill: "backwards" });
        part.label.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 250, delay: tt + 100, fill: "backwards" });
        tt += 350;
        continue;
      }
      const dur = name.startsWith("x:") ? 450 : Math.max(220, ((multi ? 1300 : 900) * part.len) / total);
      if (name.startsWith("x:")) part.el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: dur, delay: tt, fill: "backwards" });
      else part.el.animate([{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }], { duration: dur, delay: tt, easing: multi ? "linear" : "ease-out", fill: "backwards" });
      tt += name.startsWith("x:") ? 0 : dur;
    }
    routeEnd = Math.max(routeEnd, tt);
  }
  svg.querySelectorAll(".lbl.tag").forEach((p) =>
    p.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 450, delay: t0 + 200, fill: "backwards" }));
  const tx = routeEnd - 250; // ✕ は経路を描き終えるころに出す
  svg.querySelectorAll(".xmark").forEach((m) =>
    m.animate([{ transform: "scale(0)", opacity: 0 }, { transform: "scale(1.3)", opacity: 1, offset: 0.7 }, { transform: "scale(1)", opacity: 1 }],
      { duration: 380, delay: tx, easing: "ease-out", fill: "backwards" }));
  svg.querySelectorAll(".lbl.xtag").forEach((m) =>
    m.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 250, delay: tx + 200, fill: "backwards" }));
  svg.querySelectorAll(".supply.ok, .supply.ng").forEach((m) =>
    m.animate([{ opacity: 0.3 }, { opacity: 1 }], { duration: 300, delay: tx, fill: "backwards" }));
  document.querySelectorAll("#judgeCards .hzcard, #judgeCards .rcard, #judgeCards .stockcard, #judgeCards .family, #judgeSummary").forEach((c, i) =>
    c.animate([{ opacity: 0, transform: "translateY(8px)" }, { opacity: 1, transform: "none" }],
      { duration: 350, delay: tx + 50 + i * 100, easing: "ease-out", fill: "backwards" }));
  return tx + 380;
}

// ---------- ドラッグ（枠の移動・変形、家具の移動、背景でパン） ----------
function startDrag(e, target) {
  e.stopPropagation();
  e.preventDefault();
  const p0 = svgPoint(e);
  if (target.type === "box") {
    state.sel = target.i;
    state.drag = { ...target, p0, orig: boxPx(state.items[target.i].box_2d) };
  } else {
    state.objSel = target.id;
    const o = state.objects.find((x) => x.id === target.id);
    state.drag = { ...target, p0, orig: { cx: o.cx, cy: o.cy } };
  }
  render();
}
window.addEventListener("pointermove", (e) => {
  const d = state.drag;
  if (!d) return;
  if (d.type === "pan") {
    const s = 1 / svg.getScreenCTM().a;
    const dx = e.clientX - d.sx, dy = e.clientY - d.sy;
    if (Math.hypot(dx, dy) > 3) d.moved = true;
    state.view.cx = d.cx0 - dx * s;
    state.view.cy = d.cy0 - dy * s;
    applyView();
    return;
  }
  const p = svgPoint(e);
  const dx = p.x - d.p0.x, dy = p.y - d.p0.y;
  if (dx || dy) invalidate();
  if (d.type === "box") {
    const r = { ...d.orig };
    if (d.mode === "move") { r.x0 += dx; r.x1 += dx; r.y0 += dy; r.y1 += dy; }
    else {
      if (d.mode.includes("n")) r.y0 = Math.min(r.y0 + dy, r.y1 - 3);
      if (d.mode.includes("s")) r.y1 = Math.max(r.y1 + dy, r.y0 + 3);
      if (d.mode.includes("w")) r.x0 = Math.min(r.x0 + dx, r.x1 - 3);
      if (d.mode.includes("e")) r.x1 = Math.max(r.x1 + dx, r.x0 + 3);
    }
    state.items[d.i].box_2d = pxToBox(r);
  } else {
    const o = state.objects.find((x) => x.id === d.id);
    o.cx = d.orig.cx + dx;
    o.cy = d.orig.cy + dy;
  }
  render();
});
window.addEventListener("pointerup", () => {
  const d = state.drag;
  state.drag = null;
  svg.classList.remove("panning");
  if (d?.type === "pan" && !d.moved) {
    // 背景をクリックしただけなら選択を外す
    state.sel = null;
    state.objSel = null;
    render();
  }
});
svg.addEventListener("pointerdown", (e) => {
  state.drag = { type: "pan", sx: e.clientX, sy: e.clientY, cx0: state.view.cx, cy0: state.view.cy, moved: false };
  svg.classList.add("panning");
});

// 区画・つながり・家具・備蓄を変えたら、判定と助言の結果を破棄する
function invalidate() {
  scheduleSave();
  if (!state.judge && !Object.keys(state.advice).length) return;
  state.judge = null;
  state.advice = {};
  state.judgeStale = true;
}

// ---------- STEP 2: 枠の確認 ----------
function renderStale() {
  $("staleText").textContent = state.judgeStale
    ? "配置が変わりました。もう一度判定してください"
    : "まだ判定していません。家具と備蓄品を置いてから判定してください";
}
function renderPanel() {
  if (state.compare) { renderCompareStep(); return; }
  if (state.step >= 4 && state.step <= 5 && !state.judge) { renderStale(); return; }
  if (state.step === 2) { renderStep2(); renderConnections(); }
  if (state.step === 3) renderStep3();
  if (state.step === 4) renderStep4();
  if (state.step === 5) renderStep5();
  if (state.step === 6) renderStep6();
  if (state.step === 7) renderStep7();
}
function renderStep2() {
  const chips = $("layerChips");
  chips.innerHTML = "";
  for (const [t, def] of Object.entries(TYPE)) {
    const n = state.items.filter((it) => it.type === t).length;
    const c = document.createElement("button");
    c.className = `chip${state.hidden.has(t) ? " off" : ""}`;
    c.innerHTML = `<i style="background:${def.color}"></i>${def.name} ${n}`;
    c.onclick = () => { state.hidden.has(t) ? state.hidden.delete(t) : state.hidden.add(t); render(); };
    chips.appendChild(c);
  }
  const list = $("itemList");
  list.innerHTML = "";
  state.items.forEach((it, i) => {
    if (state.hidden.has(it.type)) return;
    const li = document.createElement("li");
    li.className = i === state.sel ? "sel" : "";
    li.innerHTML = `<i style="background:${TYPE[it.type]?.color}"></i>${it.label}<small>${TYPE[it.type]?.name || it.type}</small>`;
    li.onclick = () => { state.sel = i; render(); };
    list.appendChild(li);
  });
  const ed = $("boxEditor");
  ed.hidden = state.sel === null;
  if (state.sel !== null) {
    const it = state.items[state.sel];
    if (document.activeElement !== $("boxLabel")) $("boxLabel").value = it.label;
    $("boxType").value = it.type;
  }
}
$("boxLabel").oninput = (e) => {
  const it = state.items[state.sel], old = it.label, nu = e.target.value;
  it.label = nu;
  invalidate();
  // つながりは名前で部屋・ドアを指しているので、一緒に書き換える
  for (const c of state.connections) {
    if (c.from === old) c.from = nu;
    if (c.to === old) c.to = nu;
    if (c.door_label === old) c.door_label = nu;
  }
  render();
};
$("boxType").onchange = (e) => { state.items[state.sel].type = e.target.value; invalidate(); render(); };
$("boxDelete").onclick = () => { state.items.splice(state.sel, 1); state.sel = null; invalidate(); render(); };
$("resetBtn").onclick = async () => {
  await fetch(`/api/plan/${state.plan.id}/fixed`, { method: "DELETE" });
  const res = await fetch(`/api/plan/${state.plan.id}/original`);
  const orig = await res.json();
  state.items = orig.items;
  state.connections = orig.connections || [];
  state.sel = null;
  computeViewBox();
  invalidate();
  render();
  toast("元の検出結果に戻しました");
};
$("confirmBtn").onclick = async () => {
  for (const f of state.floors) {
    await fetch(`/api/plan/${f.plan.id}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ items: f.items, connections: f.connections }),
    });
  }
  toast("枠を保存しました");
  setStep(3);
};

// ---------- STEP 3: 家具と備蓄品 ----------
function setupScale() {
  const f = cur(), sel = $("scaleRoom");
  const rooms = f.items.filter((it) => it.type === "room");
  sel.innerHTML = rooms.map((r) => `<option>${esc(r.label)}</option>`).join("");
  const sc = f.scale || f.plan.scale_hint;
  const pick = (sc && (rooms.find((r) => r.label === sc.room) || rooms.find((r) => r.label.includes(sc.room))))
    || [...rooms].sort((a, b) => area(b.box_2d) - area(a.box_2d))[0];
  if (pick) sel.value = pick.label;
  $("scaleArea").value = sc?.area_m2 ?? "";
  f.scale = { room: sel.value, area_m2: parseFloat($("scaleArea").value) || null };
}
const scaleChanged = () => {
  cur().scale = { room: $("scaleRoom").value, area_m2: parseFloat($("scaleArea").value) || null };
  invalidate();
  render();
};
$("scaleRoom").onchange = scaleChanged;
$("scaleArea").oninput = scaleChanged;

function renderStep3() {
  renderStockSummary();
  renderFamilyNeeds();
  const p = ppm();
  $("scaleOut").innerHTML = p
    ? `${state.floors.length > 1 ? `${esc(cur().id)}：` : ""}1m = <b>${p.toFixed(1)}</b> px（${esc($("scaleRoom").value)} の枠から計算）`
    : "基準の部屋の面積を入れると、家具を実寸で置けます";
  const o = state.objects.find((x) => x.id === state.objSel);
  $("objEditor").hidden = !o;
  if (!o) return;
  $("objTitle").textContent = `${o.emo} ${o.name}`;
  const isF = o.kind === "furniture";
  $("objDims").hidden = !isF;
  $("objRotate").hidden = !isF;
  if (isF) {
    for (const [k, id] of [["w", "objW"], ["d", "objD"], ["h", "objH"]]) {
      if (document.activeElement !== $(id)) $(id).value = o[k];
    }
    $("objHWrap").hidden = !!o.bed;
    $("bedWhoWrap").hidden = !o.bed;
    if (o.bed) $("bedWho").value = o.who || "adult";
    $("objFacing").textContent = o.bed ? `頭の向き：${DIR_JA[OPP[o.facing]]}` : `正面（倒れる方向）：${DIR_JA[o.facing]}`;
  }
  renderMeasure(o);
  renderStock(o);
  renderLabel(o);
}
for (const [k, id] of [["w", "objW"], ["d", "objD"], ["h", "objH"]]) {
  $(id).oninput = (e) => {
    const o = state.objects.find((x) => x.id === state.objSel);
    const v = parseFloat(e.target.value);
    if (o && v > 0) { o[k] = v; invalidate(); render(); }
  };
}
let rotAnim = null; // 向きを変えたときの回転の演出 { id, step, t }
function rotate(step) {
  const o = state.objects.find((x) => x.id === state.objSel);
  if (!o) return;
  o.facing = DIRS[(DIRS.indexOf(o.facing) + step + 4) % 4];
  rotAnim = { id: o.id, step, t: performance.now() };
  invalidate();
  render();
}
$("rotL").onclick = () => rotate(-1);
$("rotR").onclick = () => rotate(1);
$("objDelete").onclick = () => {
  state.objects = state.objects.filter((x) => x.id !== state.objSel);
  invalidate();
  state.objSel = null;
  render();
};
$("backTo2").onclick = () => setStep(2);

function buildPalette() {
  const make = (def, kind, parent) => {
    const d = document.createElement("div");
    d.className = "pal";
    d.draggable = true;
    d.dataset.key = def.key;
    d.dataset.kind = kind;
    d.innerHTML = `<span class="emo">${def.emo}</span><b>${def.name}</b>` +
      (kind === "furniture" ? `<small>${def.bed ? `${def.w}×${def.d}m` : `高さ ${def.h}m`}</small>` : "");
    d.addEventListener("dragstart", (e) => e.dataTransfer.setData("text/plain", `${kind}:${def.key}`));
    parent.appendChild(d);
  };
  FURNITURE.forEach((f) => make(f, "furniture", $("paletteFurniture")));
  SUPPLIES.forEach((s) => make(s, "supply", $("paletteItems")));
  EQUIP.forEach((s) => make(s, s.supply ? "supply" : "equip", $("paletteEquip")));
}
const stage = $("stage");
stage.addEventListener("dragover", (e) => {
  if (state.step !== 3) return;
  e.preventDefault();
  stage.classList.add("dragover");
});
stage.addEventListener("dragleave", () => stage.classList.remove("dragover"));
stage.addEventListener("drop", (e) => {
  stage.classList.remove("dragover");
  if (state.step !== 3) return;
  e.preventDefault();
  const [kind, key] = e.dataTransfer.getData("text/plain").split(":");
  if (kind === "furniture" && !ppm()) { toast("先に縮尺の基準（部屋の面積）を入れてください"); return; }
  const def = (kind === "furniture" ? FURNITURE : [...SUPPLIES, ...EQUIP]).find((x) => x.key === key);
  if (!def) return;
  const p = svgPoint(e);
  const o = { id: nextId++, kind, key, name: def.name, emo: def.emo, floor: cur().id, cx: p.x, cy: p.y };
  if (kind === "furniture") Object.assign(o, { w: def.w, d: def.d, h: def.h, facing: "south", bed: !!def.bed });
  if (def.bed) o.who = "adult";
  state.objects.push(o);
  invalidate();
  state.objSel = o.id;
  render();
});

// ---------- STEP 2: 部屋のつながり ----------
const VIA_JA = { door: "ドア", opening: "ひと続き", window: "窓" };
function esc(t) {
  return String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function renderStairs() {
  const box = $("stairsInfo");
  if (state.floors.length < 2) { box.hidden = true; return; }
  box.hidden = false;
  const rows = [];
  for (let i = 0; i + 1 < state.floors.length; i++) {
    const [a, b] = [state.floors[i], state.floors[i + 1]];
    const sa = a.items.find((it) => it.type === "room" && it.label.includes("階段"));
    const sb = b.items.find((it) => it.type === "room" && it.label.includes("階段"));
    rows.push(sa && sb
      ? `<li><b>${esc(a.id)} ${esc(sa.label)}</b><span class="conn-arrow">⇅</span><b>${esc(b.id)} ${esc(sb.label)}</b><span class="via via-stairs">階段</span></li>`
      : `<li class="bad">${esc(a.id)} と ${esc(b.id)} の間に「階段」の枠がありません（部屋として「階段」を追加してください）</li>`);
  }
  $("stairsList").innerHTML = rows.join("");
}
function renderConnections() {
  renderStairs();
  const rooms = state.items.filter((it) => it.type === "room").map((it) => it.label);
  const list = $("connList");
  list.innerHTML = "";
  if (!state.connections.length) list.innerHTML = `<li class="empty">つながりがありません。下で追加してください</li>`;
  state.connections.forEach((c, i) => {
    const li = document.createElement("li");
    const bad = !rooms.includes(c.from) || !rooms.includes(c.to);
    li.className = bad ? "bad" : "";
    li.innerHTML = `<b>${esc(c.from)}</b><span class="conn-arrow">⇄</span><b>${esc(c.to)}</b>` +
      `<span class="via via-${c.via}">${VIA_JA[c.via] || c.via}${c.door_label ? `：${esc(c.door_label)}` : ""}</span>` +
      `<button class="x" title="削除" aria-label="削除">×</button>`;
    li.querySelector(".x").onclick = () => { state.connections.splice(i, 1); invalidate(); render(); };
    // 一覧で選ぶと、そのドア・窓の枠を選択する
    li.onclick = (e) => {
      if (e.target.closest(".x")) return;
      const k = state.items.findIndex((it) => it.label === c.door_label);
      if (k >= 0) { state.sel = k; render(); }
    };
    list.appendChild(li);
  });
  for (const id of ["connFrom", "connTo"]) {
    const sel = $(id), prev = sel.value;
    sel.innerHTML = rooms.map((r) => `<option>${esc(r)}</option>`).join("");
    if (rooms.includes(prev)) sel.value = prev;
  }
  const via = $("connVia").value, doorSel = $("connDoor");
  const opts = state.items.filter((it) => it.type === (via === "window" ? "window" : "door")).map((it) => it.label);
  const prev = doorSel.value;
  doorSel.innerHTML = opts.map((o) => `<option>${esc(o)}</option>`).join("");
  if (opts.includes(prev)) doorSel.value = prev;
  doorSel.hidden = via === "opening";
}
$("connVia").onchange = () => render();
$("connAdd").onclick = () => {
  const from = $("connFrom").value, to = $("connTo").value, via = $("connVia").value;
  if (!from || !to || from === to) { toast("違う2つの部屋を選んでください"); return; }
  const door_label = via === "opening" ? null : $("connDoor").value || null;
  if (state.connections.some((c) => ((c.from === from && c.to === to) || (c.from === to && c.to === from)) && c.door_label === door_label)) {
    toast("同じつながりがすでにあります"); return;
  }
  state.connections.push({ from, to, via, door_label });
  invalidate();
  render();
};

// ---------- STEP 3 → 4: 判定 ----------
function judgeBody() {
  const fl = (o) => o.floor || state.floors[0].id;
  const furn = state.objects.filter((o) => o.kind === "furniture");
  const bed = furn.find((o) => o.bed);
  // 同じ名前の家具・備蓄品は、置いた部屋の名前で区別する（例：「タンス（洋室6帖(北東)）」）。
  // 同じ部屋に同じ名前が複数あるときだけ番号も付ける（判定結果と結び付けるため、名前は重ならないようにする）
  const roomOf = (o) => {
    const f = state.floors.find((x) => x.id === fl(o)) || state.floors[0];
    const W = f.plan.width, H = f.plan.height;
    const hits = f.items.filter((it) => it.type === "room").filter((it) => {
      const [y0, x0, y1, x1] = it.box_2d;
      return o.cx >= (x0 * W) / 1000 && o.cx <= (x1 * W) / 1000 && o.cy >= (y0 * H) / 1000 && o.cy <= (y1 * H) / 1000;
    });
    hits.sort((a, b) => area(a.box_2d) - area(b.box_2d));
    return hits[0]?.label || f.id;
  };
  const named = state.objects.filter((o) => !o.bed);
  const dupName = (o) => named.filter((x) => x.kind === o.kind && x.name === o.name).length > 1;
  const used = {};
  const uniq = (o) => {
    let n = dupName(o) ? `${o.name}（${roomOf(o)}）` : o.name;
    used[`${o.kind}:${n}`] = (used[`${o.kind}:${n}`] || 0) + 1;
    if (used[`${o.kind}:${n}`] > 1) n = `${n}${used[`${o.kind}:${n}`]}`;
    o.sendName = n;
    return n;
  };
  return {
    house_id: state.house?.id,
    floors: state.floors.map((f) => ({ id: f.id, plan_id: f.plan.id, items: f.items, connections: f.connections, scale: f.scale })),
    bed: bed ? { floor: fl(bed), cx: bed.cx, cy: bed.cy, w: bed.w, d: bed.d, facing: bed.facing } : null,
    beds: furn.filter((o) => o.bed).map((o) => ({ id: o.id, who: o.who || "adult", floor: fl(o), cx: o.cx, cy: o.cy, w: o.w, d: o.d, facing: o.facing })),
    furniture: furn.filter((o) => !o.bed).map((o) => ({ floor: fl(o), name: uniq(o), cx: o.cx, cy: o.cy, w: o.w, d: o.d, h: o.h, facing: o.facing,
      measure: measureLevel(o), measure_types: (o.analysis?.measures || []).map((m) => m.type) })),
    supplies: state.objects.filter((o) => o.kind === "supply").map((o) => ({ floor: fl(o), name: uniq(o), key: o.key, x: o.cx, y: o.cy })),
    equipment: state.objects.filter((o) => o.kind === "equip").map((o) => ({ floor: fl(o), key: o.key, name: uniq(o), x: o.cx, y: o.cy,
      label: o.label ? { made_year: o.label.made_year ?? null, expiry: o.label.expiry || "不明" } : null })),
    rental: state.rental,
  };
}
function snapshot() {
  // 判定の履歴に残す画面の状態（ビフォー・アフターで、そのときの配置を描き直すため）
  return {
    objects: state.objects.map(({ photos, ...o }) => ({ ...o, analysis: o.analysis ? { level: o.analysis.level, measures: o.analysis.measures } : null })),
    floors: state.floors.map((f) => ({ id: f.id, items: f.items })),
  };
}
function computeCombinedView() {
  // 全階を並べた表示の範囲：各階の間取りの外枠を並べた座標で合わせる
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const t of state.judge.transforms) {
    const f = state.floors.find((x) => x.id === t.id);
    if (!f?.planBox) continue;
    const b = f.planBox;
    x0 = Math.min(x0, t.ox + b.x0 * t.k); y0 = Math.min(y0, t.oy + b.y0 * t.k);
    x1 = Math.max(x1, t.ox + b.x1 * t.k); y1 = Math.max(y1, t.oy + b.y1 * t.k);
  }
  // 複数階：左右に外へ出すラベルの余白、上に階段の弧の余白をとる
  const multi = state.judge.transforms.length > 1;
  const w = x1 - x0, mx = multi ? w * 0.17 : 14, mt = multi ? (y1 - y0) * 0.2 : 14, m = 14;
  const v = { planBox: { x0, y0, x1, y1 }, baseView: [x0 - mx, y0 - mt, x1 - x0 + 2 * mx, y1 - y0 + mt + m] };
  v.view = { k: 1, cx: x0 + (x1 - x0) / 2, cy: y0 + (y1 - y0) / 2 };
  state.combinedView = v;
}
async function runJudge() {
  const noScale = state.floors.filter((f) => state.objects.some((o) => (o.floor || state.floors[0].id) === f.id) && !ppmOf(f));
  if (noScale.length || !ppmOf(state.floors[0])) { toast(`先に縮尺の基準（部屋の面積）を入れてください（${(noScale[0] || state.floors[0]).id}）`); return; }
  if (!state.objects.some((o) => o.bed)) { toast("ベッド（寝る位置）を置いてください"); return; }
  $("judgeBtn").disabled = true;
  try {
    const res = await fetch("/api/judge", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...judgeBody(), snapshot: snapshot() }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "判定に失敗しました");
    state.judge = data;
    state.judge.pi = 0;
    state.historyCount = (state.historyCount || 0) + 1;
    computeCombinedView();
    state.judgeStale = false;
    state.advice = {};
    state.maxStep = Math.max(state.maxStep, 4);
    setStep(4);
    animateJudge();
  } catch (err) {
    toast(err.message, 4000);
  } finally {
    $("judgeBtn").disabled = false;
  }
}
$("judgeBtn").onclick = runJudge;

// ---------- STEP 4: 判定の要点 ----------
function routeCard(title, r) {
  if (!r) return null;
  const dest = title.replace(/へ.*$/, ""); // 「玄関へ避難」→「玄関」
  const usual = `地震がなければ${dest}まで ${r["ふだんの距離_m"]}m`;
  if (r["ふだんの距離_m"] == null) {
    return { level: "warn", icon: "?", title, main: "ふだんの経路が見つかりません", sub: "枠や部屋のつながりを確認してください" };
  }
  if (r["地震後に到達できる"]) {
    return { level: "safe", icon: "✓", title, main: `行ける（約 ${r["地震後の距離_m"]}m）`,
      sub: r["地震後の距離_m"] > r["ふだんの距離_m"] + 0.05 ? `倒れた家具をよけて遠回り（${usual}）` : "" };
  }
  return { level: "danger", icon: "✕", title, main: "行けない",
    sub: `${(r["ふさいでいる家具"] || []).join("・")}がふさぐ（${usual}）` };
}
function judgeCards(R) {
  const cards = [];
  const onBed = R["家具ごとの判定"].filter((f) => f["a_寝る位置にかかる"]);
  cards.push(onBed.length
    ? { level: "danger", icon: "✕", title: "寝る位置", main: `${onBed.map((f) => f["家具"]).join("・")}が倒れてくる`,
      sub: onBed.map((f) => `${f["家具"]}：${f["a_頭側にかかる"] ? "頭側" : "ベッド"}にかかる（${f["a_ベッドに重なる面積_m2"]}m²）`).join("<br>") }
    : { level: "safe", icon: "✓", title: "寝る位置", main: "倒れてくる家具はありません", sub: "" });
  cards.push(routeCard("玄関へ避難", R["c_玄関への避難経路"]));
  const balc = routeCard("バルコニーへ避難", R["d_バルコニーへの避難経路"]);
  if (balc) cards.push(balc);
  const items = R["e_備蓄品・懐中電灯"], H = R["h_持ち出し袋・靴"];
  if (items.length || H?.["靴・スリッパ"]?.length) {
    const rows = items.map((it) => {
      const ng = it["下敷きになる"].length ? `${it["下敷きになる"].join("・")}の下敷き`
        : !it["地震後に到達できる"] ? (it["ふだんの距離_m"] == null ? "経路が見つからない" : `届かない（${(it["ふさいでいる家具"] || []).join("・")}）`) : null;
      // 持ち出し袋は、玄関の近くかを同じ行に添える
      const bag = (H?.["非常持ち出し袋"] || []).find((x) => x["名前"] === it["名前"]);
      const bagText = !bag ? "" : bag["玄関の近く"] ? "。玄関の近くにある"
        : `。玄関から${bag["玄関からの距離_m"] == null ? "の経路が見つからない" : ` 約 ${bag["玄関からの距離_m"]}m`}（玄関の近くに置くと持ち出しやすい）`;
      return { ng, warn: !!bag && !bag["玄関の近く"], text: `${esc(it["名前"])}：${ng || `届く（${it["地震後の距離_m"]}m）`}${bagText}` };
    });
    for (const sh of H?.["靴・スリッパ"] || []) {
      const ng = sh["下敷きになる"].length ? `${sh["下敷きになる"].join("・")}の下敷き` : !sh["手が届く"] ? `寝る位置から ${sh["寝る位置からの距離_m"]}m（手が届かない）` : null;
      rows.push({ ng, text: `${esc(sh["名前"])}：${ng || `寝る位置から手が届く（${sh["寝る位置からの距離_m"]}m）`}` });
    }
    const nNg = rows.filter((r) => r.ng).length;
    cards.push({ level: nNg ? "danger" : "safe", icon: nNg ? "✕" : "✓", title: "備蓄品・明かり",
      main: nNg ? `${nNg} 件に手が届かない` : "すべて手が届く",
      sub: rows.map((r) => `<span class="${r.ng ? "ng" : r.warn ? "" : "ok"}">${r.ng ? "✕" : r.warn ? "!" : "✓"} ${r.text}</span>`).join("<br>") });
  }
  const fire = fireCard(R["g_火災への備え"]);
  if (fire) cards.push(fire);
  const F = R["f_階段が使えない場合"];
  if (F) {
    const onStairs = F["階段に倒れてくる家具"] || [];
    const ok = F["階段を使わずにバルコニーへ逃げられる"];
    cards.push({ level: ok ? (onStairs.length ? "warn" : "safe") : "danger", icon: ok ? "✓" : "✕", title: "階段が使えないとき",
      main: ok ? `同じ階のバルコニーへ逃げられる（約 ${F["距離_m"]}m）` : "寝る階に逃げ場がない",
      sub: [onStairs.length ? `階段に倒れてくる家具：${onStairs.map(esc).join("・")}` : "",
        `寝る位置：${esc(F["寝る位置の部屋"] || "?")}`].filter(Boolean).join("<br>") });
  }
  const fixedF = R["家具ごとの判定"].filter((f) => f["転倒防止策"] && f["転倒防止策"] !== "なし");
  if (fixedF.length) {
    cards.push({ level: "safe", icon: "🛡", title: "転倒防止策",
      main: `${fixedF.length} 点の家具に対策あり`,
      sub: fixedF.map((f) => `${esc(f["家具"])}：${esc(f["転倒防止策"])}`).join("<br>") });
  }
  const doorHits = R["家具ごとの判定"].filter((f) => f["b_ふさぐドア"].length);
  if (doorHits.length) {
    cards.push({ level: "warn", icon: "!", title: "ドア", main: "倒れた家具がドアにかかる",
      sub: doorHits.map((f) => `${f["家具"]} → ${f["b_ふさぐドア"].join("・")}`).join("<br>") });
  }
  return cards;
}
// 火災への備え（消火器・火災警報器・分電盤・元栓）
function fireCard(G) {
  if (!G) return null;
  const rows = []; // {lv: ng|warn|ok|info, text}
  if (!G["消火器"].length) rows.push({ lv: "warn", text: "消火器：置かれていません（台所の近くに1本あると安心）" });
  for (const e of G["消火器"]) {
    const ok = e["地震後に寝る位置から取りに行ける"];
    const st = e["期限の状態"];
    const lv = !ok || st === "期限切れ" ? "ng" : st !== "期限内" || ["近い", "遠い"].includes(e["火元からの距離の目安"]) ? "warn" : "ok";
    rows.push({ lv, text: `${esc(e["名前"])}（${esc(e["部屋"].replace(/^\dF:/, ""))}）：${e["火元からの距離_m"] != null ? `火元から歩いて約 ${e["火元からの距離_m"]}m。` : ""}${esc(e["火元からの距離の評価"])}。`
      + `${ok ? "地震後も取りに行ける" : e["下敷きになる"].length ? `${esc(e["下敷きになる"].join("・"))}の下敷き` : "地震後は取りに行けない"}。${esc(st)}${e["使用期限"] !== "不明" ? `（${esc(e["使用期限"])}）` : ""}` });
  }
  const A = G["住宅用火災警報器"];
  for (const room of A["未設置の場所"]) {
    const why = A["設置が必要な場所"].find((n) => n["場所"] === room)?.["理由"] || "";
    rows.push({ lv: "ng", text: `火災警報器：${esc(room.replace(/^\dF:/, ""))}に未設置（${esc(why)}）` });
  }
  for (const a of A["警報器"]) {
    const t = a["交換の目安"];
    rows.push({ lv: t.includes("過ぎ") ? "ng" : t.includes("以内") ? "ok" : "warn",
      text: `${esc(a["名前"])}（${esc(a["部屋"].replace(/^\dF:/, ""))}）：${a["製造年"] ? `${a["製造年"]}年製・` : ""}${esc(t)}` });
  }
  if (!G["分電盤"].length) rows.push({ lv: "info", text: "分電盤：位置が未登録（防災マップに場所を書けます）" });
  for (const b of G["分電盤"]) {
    rows.push({ lv: b["地震後に届く"] ? "ok" : "ng", text: `${esc(b["名前"])}（${esc(b["部屋"].replace(/^\dF:/, ""))}）：`
      + (b["地震後に届く"] ? `地震後も届く。玄関へ行く途中から寄り道 約 ${b["玄関へ行く途中からの寄り道_m"] ?? "?"}m` : "地震後は届かない（家を出るときにブレーカーを落とせない）") });
  }
  for (const k of ["ガスの元栓", "水道の元栓"]) for (const v of G[k]) rows.push({ lv: "info", text: `${esc(v["名前"])}：${esc(v["部屋"].replace(/^\dF:/, ""))}（防災マップに載せます）` });
  const nNg = rows.filter((r) => r.lv === "ng").length, nWarn = rows.filter((r) => r.lv === "warn").length;
  const mark = { ng: "✕", warn: "!", ok: "✓", info: "・" };
  return { level: nNg ? "danger" : nWarn ? "warn" : "safe", icon: nNg ? "✕" : nWarn ? "!" : "✓", title: "火災への備え",
    main: nNg ? `${nNg} 件の見直しが必要` : nWarn ? `${nWarn} 件の確認をおすすめ` : "消火器・警報器・分電盤は問題なし",
    sub: rows.map((r) => `<span class="${r.lv === "ng" ? "ng" : r.lv === "ok" ? "ok" : ""}">${mark[r.lv]} ${r.text}</span>`).join("<br>")
      + (A["設置が必要な場所"].length ? `<br><small>※ 設置が必要な場所は市町村の条例で異なります。詳しくは市町村の消防の案内を確認してください</small>` : "") };
}
function renderStep4() {
  setTimeout(() => document.querySelectorAll("#judgeCards .fam").forEach((b) => (b.onclick = () => selectPerson(+b.dataset.pi))));
  $("compareBtn").hidden = !state.house;
  const cards = judgeCards(state.judge.result);
  const nDanger = cards.filter((c) => c.level === "danger").length;
  $("judgeSummary").innerHTML = nDanger
    ? `<span class="pill danger">危険 ${nDanger} 件</span><span>赤い範囲に家具が倒れます。緑が避難できる道です。</span>`
    : `<span class="pill safe">大きな危険なし</span><span>緑が避難できる道です。</span>`;
  $("judgeCards").innerHTML = hazardCardHtml() + stockCardHtml() + familyHtml() + cards.map((c) => `
    <div class="rcard ${c.level}">
      <div class="ricon">${c.icon}</div>
      <div><div class="rtitle">${c.title}</div><div class="rmain">${c.main}</div>${c.sub ? `<div class="rsub">${c.sub}</div>` : ""}</div>
    </div>`).join("");
}
$("replayBtn").onclick = () => { render(); animateJudge(); };
$("compareBtn").onclick = () => openCompare();
$("backTo3").onclick = () => setStep(3);
$("backTo3b").onclick = () => setStep(3);
$("backTo4").onclick = () => setStep(4);
$("toAdvice").onclick = () => { setStep(5); loadAdvice(); };
$("staleJudge").onclick = () => { setStep(3); runJudge(); };
$("staleBack").onclick = () => setStep(3);

// ---------- STEP 5: 助言 ----------
function md(text) {
  // 見出し・箇条書き・太字・斜体・区切り線だけの小さな Markdown 表示
  const out = [];
  let list = null;
  const close = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const raw of String(text).split(/\r?\n/)) {
    const line = esc(raw).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(^|[^*\w])\*(?!\s)([^*]+?)\*(?!\*)/g, "$1<i>$2</i>");
    let m;
    if ((m = raw.match(/^(#{1,4})\s+/))) { close(); out.push(`<h${Math.min(4, m[1].length + 2)}>${line.replace(/^#{1,4}\s+/, "")}</h${Math.min(4, m[1].length + 2)}>`); }
    else if (/^\s*(-{3,}|\*{3,})\s*$/.test(raw)) { close(); out.push("<hr>"); }
    else if ((m = raw.match(/^(\s*)[-*]\s+/))) {
      if (list !== "ul") { close(); out.push("<ul>"); list = "ul"; }
      out.push(`<li class="${m[1].length >= 2 ? "sub" : ""}">${line.replace(/^\s*[-*]\s+/, "")}</li>`);
    } else if (/^\s*\d+\.\s+/.test(raw)) {
      if (list !== "ol") { close(); out.push("<ol>"); list = "ol"; }
      out.push(`<li>${line.replace(/^\s*\d+\.\s+/, "")}</li>`);
    } else if (!raw.trim()) close();
    else { close(); out.push(`<p>${line}</p>`); }
  }
  close();
  return out.join("");
}
function renderStep5() {
  document.querySelectorAll("#housingSeg button").forEach((b) => b.classList.toggle("on", (b.dataset.rental === "1") === state.rental));
  $("housingNote").textContent = state.rental
    ? "壁に穴を開けない対策（突っ張り棒・耐震マットなど）で考えます"
    : "壁の下地への固定（L字金具など）も含めて考えます";
  const a = state.advice[state.rental];
  const loading = a === "loading";
  $("adviceLoading").hidden = !loading;
  $("adviceBody").innerHTML = a && !loading ? md(a.text) : "";
  $("adviceNotice").hidden = !(a && !loading && a.notice);
  $("adviceNotice").textContent = a?.notice || "";
  $("adviceMeta").textContent = a && !loading
    ? (a.source === "gemini" ? `Gemini（${a.model}）が判定結果をもとに作成${a.cached ? "・保存済みの結果" : ""}` : "定型文（判定結果をそのまま言葉にしたもの）")
    : "";
}
// 助言に渡す備蓄の日数（目安・全体・地震後に使える分）
function adviceStock() {
  const u = usableStock(), n = people();
  if (!u || !n || !supplies().some((o) => o.stock?.items?.length)) return null;
  const tg = stockTarget();
  return {
    "人数": n, "目安_日": tg?.days || REC_DAYS,
    "目安の根拠": tg ? `この場所の浸水継続時間の想定「${tg.cls}」（重ねるハザードマップ）` : "一般的な目安（最低3日・推奨7日）",
    "備蓄全体の水_日": fmtDays(u.dAll.water), "備蓄全体の食料_日": fmtDays(u.dAll.food),
    "地震後に使える水_日": fmtDays(u.dUse.water), "地震後に使える食料_日": fmtDays(u.dUse.food),
  };
}
async function loadAdvice() {
  const rental = state.rental, judge = state.judge;
  if (!judge) return;
  if (state.advice[rental]) { render(); return; }
  state.advice[rental] = "loading";
  render();
  try {
    const res = await fetch("/api/advise", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ result: judge.result, rental, plan_id: state.plan.id, demo: DEMO, live: LIVE, house_id: state.house?.id,
        stock: adviceStock() }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "助言の取得に失敗しました");
    if (state.judge === judge) state.advice[rental] = data;
  } catch (err) {
    if (state.judge === judge) delete state.advice[rental];
    toast(err.message, 4000);
  }
  if (state.step === 5) render();
}
document.querySelectorAll("#housingSeg button").forEach((b) => {
  b.onclick = () => { state.rental = b.dataset.rental === "1"; loadAdvice(); };
});

// ---------- B. 転倒防止策（写真 → Gemini の判定 → 判定での扱い） ----------
// 表示の言葉は過信させないよう控えめに（内部の strong / weak の扱いは変えない）
const LEVEL_JA = { strong: "固定済み（倒れにくい）", weak: "一部対策済み", none: "対策なし" };
const STATUS_JA = { ok: "正しく付いているように見える", concern: "気になる点あり", unknown: "判断できない" };
// 判定で使う扱い：手で設定していればそれ、なければ写真の判定、なければ対策なし
function measureLevel(o) {
  return o.measureOverride || o.analysis?.level || "none";
}
function renderMeasure(o) {
  const box = $("measureBox");
  box.hidden = !(o.kind === "furniture" && !o.bed);
  if (box.hidden) return;
  const photos = o.photos || [];
  $("photoList").innerHTML = photos.map((ph, i) =>
    `<div class="ph"><img src="${esc(ph.url)}" alt="${esc(o.name)}の写真"><button class="x" data-i="${i}" title="写真を外す">×</button></div>`).join("") +
    `<button class="ph add" id="photoAdd" title="写真を追加">＋<small>写真を追加</small></button>`;
  $("photoList").querySelectorAll(".x").forEach((b) => (b.onclick = () => {
    o.photos.splice(+b.dataset.i, 1);
    o.analysis = null;
    invalidate();
    render();
  }));
  $("photoAdd").onclick = () => $("photoInput").click();
  $("analyzeBtn").disabled = !photos.length || o.analyzing;
  $("analyzeBtn").textContent = o.analyzing ? "判定しています…" : MOCK ? "写真から判定（仮の判定）" : "写真から判定（Gemini）";

  const a = o.analysis, lv = measureLevel(o);
  const src = !a ? "" : a.source === "mock" ? "仮の判定（Gemini は使っていません）"
    : `Gemini（${esc(a.model || "")}）${a.cached ? "・保存済みの判定" : ""}`;
  let html = "";
  if (o.analyzing) {
    html = `<div class="advice-loading"><div class="spinner small"></div><span>${MOCK ? "仮の判定を作っています…" : "Gemini が写真を見ています…"}</span></div>`;
  } else if (a) {
    const warn = a.is_target === "no" ? `写真は「${esc(o.name)}」ではないようです（写っているもの：${esc(a.seen_furniture || "不明")}）`
      : a.is_target === "unknown" ? `写真が「${esc(o.name)}」のものか分かりませんでした` : "";
    html = `
      ${warn ? `<div class="notice">${warn}</div>` : ""}
      <div class="m-head"><span class="lv ${a.level}">${LEVEL_JA[a.level]}</span><span class="m-src">${src}</span></div>
      ${a.measures.length ? `<ul class="m-list">${a.measures.map((m) => `
        <li class="${m.status}"><b>${esc(m.type)}</b><span class="st">${STATUS_JA[m.status]}</span>
          ${m.note ? `<div>${esc(m.note)}</div>` : ""}${m.where ? `<div class="where">写真の位置：${esc(m.where)}</div>` : ""}</li>`).join("")}</ul>`
        : `<p class="m-none">転倒防止策は写っていませんでした</p>`}
      <div class="conf"><span>確信度</span><i><b style="width:${Math.round(a.confidence * 100)}%"></b></i><span>${Math.round(a.confidence * 100)}%</span></div>
      ${a.reason ? `<p class="m-reason">根拠：${esc(a.reason)}</p>` : ""}`;
  } else if (photos.length) {
    html = `<p class="m-none">「写真から判定」を押すと、対策の種類と取り付けの状態を調べます</p>`;
  } else {
    html = `<p class="m-none">L字金具・突っ張り棒・粘着マット・ストッパー・ベルトなどが写るように撮ってください（複数枚可）</p>`;
  }
  $("measureResult").innerHTML = html;
  $("measureLevel").value = o.measureOverride || "auto";
  $("measureLevel").querySelector('option[value="auto"]').textContent = `写真の判定に従う（${LEVEL_JA[a?.level || "none"]}）`;
  $("measureNote").textContent = o.measureOverride ? `手で「${LEVEL_JA[lv]}」に設定しています` : "";
}
$("photoInput").onchange = async (e) => {
  const o = state.objects.find((x) => x.id === state.objSel);
  const files = [...e.target.files];
  e.target.value = "";
  if (!o || !files.length) return;
  for (const f of files) {
    const fd = new FormData();
    fd.append("file", f);
    const res = await fetch(`/api/houses/${state.house.id}/photos`, { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) { toast(data.detail || "写真を追加できませんでした", 4000); continue; }
    (o.photos ||= []).push({ id: data.id, url: data.url, name: data.name });
  }
  o.analysis = null; // 写真が変わったら判定し直す
  invalidate();
  render();
};
$("analyzeBtn").onclick = async () => {
  const o = state.objects.find((x) => x.id === state.objSel);
  if (!o?.photos?.length) return;
  o.analyzing = true;
  render();
  try {
    const res = await fetch("/api/measure", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ house_id: state.house.id, photo_ids: o.photos.map((p) => p.id), name: o.name, mock: MOCK, live: LIVE, demo: DEMO }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "判定に失敗しました");
    o.analysis = data;
    invalidate();
    toast(`${o.name}：「${LEVEL_JA[data.level]}」として扱います`);
  } catch (err) {
    toast(err.message, 4500);
  } finally {
    o.analyzing = false;
    render();
  }
};
$("measureLevel").onchange = (e) => {
  const o = state.objects.find((x) => x.id === state.objSel);
  if (!o) return;
  o.measureOverride = e.target.value === "auto" ? null : e.target.value;
  invalidate();
  render();
};

// ---------- 設備・防災用品：ラベルの読み取り（消火器・火災警報器） ----------
const equipDef = (o) => EQUIP.find((d) => d.key === o.key);
// 使用期限：YYYY は年末、YYYY-MM は月末
function eqExpiry(s) {
  const m = /^(\d{4})(?:-(\d{2}))?$/.exec(s || "");
  if (!m) return null;
  const d = new Date(+m[1], m[2] ? +m[2] : 12, 0), today = new Date(); today.setHours(0, 0, 0, 0);
  return Math.round((d - today) / 86400000);
}
// 消火器・警報器の期限の状態 {state: expired|near|ok|unknown, text}
function equipLife(o) {
  const L = o.label || {};
  if (o.key === "extinguisher") {
    const days = eqExpiry(L.expiry);
    if (days == null) return { state: "unknown", text: "ラベルの使用期限を確認してください" };
    return days < 0 ? { state: "expired", text: `使用期限切れ（${L.expiry}）`, days }
      : days <= EXT_NEAR_DAYS ? { state: "near", text: `使用期限が近い（${L.expiry}・あと${days}日）`, days }
        : { state: "ok", text: `使用期限 ${L.expiry}`, days };
  }
  if (o.key === "alarm") {
    if (!L.made_year) return { state: "unknown", text: "製造年が不明です（本体のラベルを確認してください）" };
    const age = new Date().getFullYear() - L.made_year;
    return age >= ALARM_LIFE ? { state: "expired", text: `${L.made_year}年製・${ALARM_LIFE}年を過ぎています（交換の目安）`, days: -1 }
      : age === ALARM_LIFE - 1 ? { state: "near", text: `${L.made_year}年製・まもなく${ALARM_LIFE}年（交換の準備を）`, days: 0 }
        : { state: "ok", text: `${L.made_year}年製（交換の目安まで ${ALARM_LIFE - age} 年）`, days: 9999 };
  }
  return null;
}
function renderLabel(o) {
  const def = (o.kind === "equip" || o.key === "bag") && equipDef(o);
  $("equipNote").hidden = !def;
  if (def) $("equipNote").textContent = def.note;
  const box = $("labelBox");
  box.hidden = !def?.label;
  if (box.hidden) return;
  const photos = (o.labelPhotos ||= []);
  $("labelPhotos").innerHTML = photos.map((ph, i) =>
    `<div class="ph"><img src="${esc(ph.url)}" alt="ラベルの写真"><button class="x" data-i="${i}" title="写真を外す">×</button></div>`).join("") +
    `<button class="ph add" id="labelPhotoAdd">＋<small>写真を追加</small></button>`;
  $("labelPhotos").querySelectorAll(".x").forEach((b) => (b.onclick = () => { photos.splice(+b.dataset.i, 1); scheduleSave(); render(); }));
  $("labelPhotoAdd").onclick = () => $("labelInput").click();
  $("labelReadBtn").disabled = !photos.length || o.reading;
  $("labelReadBtn").textContent = o.reading ? "読み取っています…" : MOCK ? "写真から読み取る（仮の読み取り）" : "写真から読み取る（Gemini）";
  const L = o.label;
  const src = !L?.source ? "" : L.source === "mock" ? "仮の読み取り（Gemini は使っていません）" : `Gemini（${esc(L.model || "")}）${L.cached ? "・保存済みの読み取り" : ""}`;
  $("labelResult").innerHTML = o.reading
    ? `<div class="advice-loading"><div class="spinner small"></div><span>${MOCK ? "仮の読み取りを作っています…" : "Gemini がラベルを読んでいます…"}</span></div>`
    : !L ? `<p class="m-none">${o.key === "extinguisher" ? "本体の側面のラベル（製造年・使用期限の印字）" : "本体の側面・裏のラベル（製造年の印字）"}が写るように撮ってください</p>`
      : `${L.is_target === "no" ? `<div class="notice">写真は「${esc(o.name)}」ではないようです（写っているもの：${esc(L.seen || "不明")}）</div>` : ""}
        ${src ? `<div class="m-head"><span class="m-src">${src}</span></div>` : ""}
        ${L.made_text || L.expiry_text ? `<p class="m-reason">印字：${esc([L.made_text, L.expiry_text].filter(Boolean).join("／"))}</p>` : ""}
        ${L.note ? `<p class="m-reason">${esc(L.note)}</p>` : ""}
        ${L.confidence != null && L.source ? `<div class="conf"><span>確信度</span><i><b style="width:${Math.round(L.confidence * 100)}%"></b></i><span>${Math.round(L.confidence * 100)}%</span></div>` : ""}`;
  $("labelExpWrap").hidden = o.key !== "extinguisher";
  if (document.activeElement !== $("labelYear")) $("labelYear").value = L?.made_year ?? "";
  if (document.activeElement !== $("labelExpiry")) $("labelExpiry").value = L?.expiry && L.expiry !== "不明" ? L.expiry : "";
  const life = equipLife(o);
  $("labelStatus").innerHTML = life ? `<span class="${life.state === "expired" ? "ng" : life.state === "ok" ? "ok" : "warn"}">${esc(life.text)}</span>` : "";
}
$("labelInput").onchange = async (e) => {
  const o = state.objects.find((x) => x.id === state.objSel);
  const files = [...e.target.files];
  e.target.value = "";
  if (!o || !files.length) return;
  for (const f of files) {
    const fd = new FormData();
    fd.append("file", f);
    const res = await fetch(`/api/houses/${state.house.id}/photos`, { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) { toast(data.detail || "写真を追加できませんでした", 4000); continue; }
    (o.labelPhotos ||= []).push({ id: data.id, url: data.url, name: data.name });
  }
  scheduleSave();
  render();
};
$("labelReadBtn").onclick = async () => {
  const o = state.objects.find((x) => x.id === state.objSel);
  if (!o?.labelPhotos?.length) return;
  o.reading = true;
  render();
  try {
    const res = await fetch("/api/label", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ house_id: state.house.id, photo_ids: o.labelPhotos.map((p) => p.id), key: o.key, mock: MOCK, live: LIVE, demo: DEMO }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "読み取りに失敗しました");
    o.label = data;
    invalidate();
    toast(`${o.name}：${data.made_year ? `${data.made_year}年製` : "製造年は不明"}${o.key === "extinguisher" ? `・使用期限 ${data.expiry}` : ""}`);
  } catch (err) {
    toast(err.message, 4500);
  } finally {
    o.reading = false;
    render();
  }
};
$("labelYear").onchange = (e) => {
  const o = state.objects.find((x) => x.id === state.objSel);
  if (!o) return;
  const v = parseInt(e.target.value, 10);
  o.label = { ...(o.label || {}), made_year: v >= 1980 ? v : null, edited: true };
  invalidate();
  render();
};
$("labelExpiry").onchange = (e) => {
  const o = state.objects.find((x) => x.id === state.objSel);
  if (!o) return;
  const v = e.target.value.trim();
  o.label = { ...(o.label || {}), expiry: /^\d{4}(-\d{2})?$/.test(v) ? v : "不明", edited: true };
  invalidate();
  render();
};

// ---------- B. ビフォー・アフター ----------
async function openCompare() {
  const res = await fetch(`/api/houses/${state.house.id}/history`);
  const { history } = await res.json();
  const list = history.filter((h) => h.geometry && h.snapshot);
  if (list.length < 2) { toast("比べるには、2回以上判定してください（対策の前と後）"); return; }
  const after = list[list.length - 1];
  // 対策前：最新より前で、対策の数が少ない最後の判定（なければ1つ前）
  const before = [...list.slice(0, -1)].reverse().find((h) => (h.measured || 0) < (after.measured || 0)) || list[list.length - 2];
  state.compare = { list, a: before.index, b: after.index };
  // 静止画を一瞬見せないよう、パネルの切り替えと演出つきの描画を続けて行う
  setStep(4);
  playCompare();
}
function closeCompare() {
  state.compare = null;
  $("compareStage").hidden = true;
  svg.removeAttribute("hidden");
  $("zoombar").hidden = false;
  setStep(4);
}
// 履歴の1件を、指定した SVG に描く（そのときの配置と判定結果で）
function withEntry(entry, target, fn) {
  const keep = { svg, judge: state.judge, objects: state.objects, combinedView: state.combinedView,
    items: state.floors.map((f) => f.items), routeParts };
  try {
    svg = target;
    state.judge = { result: entry.result, geometry: entry.geometry, transforms: entry.transforms };
    state.objects = entry.snapshot.objects;
    for (const f of state.floors) f.items = entry.snapshot.floors.find((x) => x.id === f.id)?.items || f.items;
    computeCombinedView();
    applyView();
    return fn();
  } finally {
    svg = keep.svg;
    state.judge = keep.judge;
    state.objects = keep.objects;
    state.combinedView = keep.combinedView;
    state.floors.forEach((f, i) => (f.items = keep.items[i]));
    routeParts = keep.routeParts;
  }
}
function renderCompare(animate = false) {
  const c = state.compare;
  $("compareStage").hidden = false;
  $("plan").setAttribute("hidden", "");
  $("zoombar").hidden = true;
  $("floorTabs").hidden = true;
  const ents = [c.list.find((h) => h.index === c.a), c.list.find((h) => h.index === c.b)];
  [["cmpA", "cmpTitleA", "対策前"], ["cmpB", "cmpTitleB", "対策後"]].forEach(([sid, tid, label], k) => {
    const e = ents[k];
    $(tid).innerHTML = `<b>${label}</b><span>${esc(e.at)}・対策 ${e.measured || 0} 点</span>`;
    withEntry(e, $(sid), () => { drawScene(); if (animate) animateJudge(); });
  });
}
function playCompare() { renderCompare(true); }

function verdict(r, dest) {
  if (!r) return null;
  if (r["地震後に到達できる"]) return { ok: true, text: `行ける（${dest}まで ${r["地震後の距離_m"]}m）` };
  return { ok: false, text: r["ふだんの距離_m"] == null ? "経路なし" : "行けない" };
}
function compareRows(A, B) {
  const rows = [];
  const bedHit = (R) => R["家具ごとの判定"].filter((f) => f["a_寝る位置にかかる"]).map((f) => f["家具"]);
  const ba = bedHit(A), bb = bedHit(B);
  rows.push({ k: "寝る位置", a: { ok: !ba.length, text: ba.length ? `${ba.join("・")}が倒れてくる` : "安全" },
    b: { ok: !bb.length, text: bb.length ? `${bb.join("・")}が倒れてくる` : "安全" } });
  rows.push({ k: "玄関へ避難", a: verdict(A["c_玄関への避難経路"], "玄関"), b: verdict(B["c_玄関への避難経路"], "玄関") });
  if (A["d_バルコニーへの避難経路"]) rows.push({ k: "バルコニーへ", a: verdict(A["d_バルコニーへの避難経路"], "バルコニー"), b: verdict(B["d_バルコニーへの避難経路"], "バルコニー") });
  const reach = (R) => R["e_備蓄品・懐中電灯"].filter((i) => i["地震後に到達できる"] && !i["下敷きになる"].length).length;
  const n = B["e_備蓄品・懐中電灯"].length;
  rows.push({ k: "備蓄品・明かり", a: { ok: reach(A) === n, text: `${reach(A)} / ${n} 件に届く` }, b: { ok: reach(B) === n, text: `${reach(B)} / ${n} 件に届く` } });
  const water = (R) => {
    // その判定のときに取りに行けた置き場所の水（置き場所の中身は今の登録内容で数える）
    const byName = Object.fromEntries(R["e_備蓄品・懐中電灯"].map((x) => [x["名前"], x]));
    const ok = supplies().filter((o) => { const r = byName[o.sendName || o.name]; return r && r["地震後に到達できる"] && !r["下敷きになる"].length; });
    return daysOf(totalsOf(ok)).water;
  };
  if (people() && supplies().some((o) => o.stock?.items?.length)) {
    const [wa, wb] = [water(A), water(B)];
    rows.push({ k: "地震後に使える水", a: { ok: wa >= MIN_DAYS, text: `${fmtDays(wa)} 日分` }, b: { ok: wb >= MIN_DAYS, text: `${fmtDays(wb)} 日分` } });
  }
  const doors = (R) => R["家具ごとの判定"].filter((f) => f["b_ふさぐドア"].length).length;
  rows.push({ k: "ドアをふさぐ家具", a: { ok: !doors(A), text: `${doors(A)} 点` }, b: { ok: !doors(B), text: `${doors(B)} 点` } });
  return rows;
}
function renderCompareStep() {
  const c = state.compare;
  const A = c.list.find((h) => h.index === c.a), B = c.list.find((h) => h.index === c.b);
  const opt = (sel) => c.list.map((h) => `<option value="${h.index}" ${h.index === sel ? "selected" : ""}>${esc(h.at)}（対策 ${h.measured || 0} 点）</option>`).join("");
  $("cmpSelA").innerHTML = opt(c.a);
  $("cmpSelB").innerHTML = opt(c.b);
  const rows = compareRows(A.result, B.result);
  const better = rows.filter((r) => r.a && r.b && !r.a.ok && r.b.ok).length;
  $("cmpSummary").innerHTML = better
    ? `<span class="pill safe">改善 ${better} 件</span><span>対策で、危険がこれだけ減りました</span>`
    : `<span class="pill neutral">変化なし</span><span>判定の結論は変わっていません</span>`;
  $("cmpTable").innerHTML = rows.map((r) => {
    const cell = (v) => v ? `<td class="${v.ok ? "ok" : "ng"}">${v.ok ? "✓" : "✕"} ${esc(v.text)}</td>` : "<td>—</td>";
    const up = r.a && r.b && !r.a.ok && r.b.ok;
    return `<tr class="${up ? "up" : ""}"><th>${r.k}</th>${cell(r.a)}<td class="arrow">${up ? "➜" : "→"}</td>${cell(r.b)}</tr>`;
  }).join("");
  const measures = B.result["家具ごとの判定"].filter((f) => f["転倒防止策"] && f["転倒防止策"] !== "なし");
  $("cmpMeasures").innerHTML = measures.length
    ? measures.map((f) => `<li><b>${esc(f["家具"])}</b>：${esc(f["転倒防止策"])}</li>`).join("")
    : "<li>対策済みの家具はありません</li>";
}
$("cmpSelA").onchange = (e) => { state.compare.a = +e.target.value; render(); };
$("cmpSelB").onchange = (e) => { state.compare.b = +e.target.value; render(); };
$("cmpReplay").onclick = () => playCompare();
$("cmpClose").onclick = () => closeCompare();

// ---------- C. 備蓄品（写真 → 品名・数量・期限 → 日数） ----------
const CATS = ["水", "主食", "おかず", "ミルク", "薬", "電池", "明かり", "衛生用品", "乳幼児用品", "介護用品", "ペットフード", "ペット用品", "その他"];
const HH = [["adult", "大人"], ["child", "子ども"], ["infant", "乳幼児"], ["elder", "高齢者"], ["pet", "ペット"]];
const WATER_PER_DAY = 3, MEALS_PER_DAY = 3, MIN_DAYS = 3, REC_DAYS = 7, NEAR_DAYS = 30;

const people = () => ["adult", "child", "infant", "elder"].reduce((s, k) => s + (+state.household?.[k] || 0), 0);
function totalsOf(objs) {
  const t = { water: 0, meals: 0, side: 0, cats: {} };
  for (const o of objs) {
    for (const it of o.stock?.items || []) {
      const n = +it.count || 0;
      t.cats[it.category] = (t.cats[it.category] || 0) + n;
      if (it.category === "水") t.water += n * (+it.volume_l || 0);
      if (it.category === "主食" || it.category === "ミルク") t.meals += n * (+it.meals || 1);
      if (it.category === "おかず") t.side += n * (+it.meals || 1);
    }
  }
  return t;
}
function daysOf(t) {
  const n = people();
  if (!n) return { water: null, food: null };
  return { water: t.water / (WATER_PER_DAY * n), food: t.meals / (MEALS_PER_DAY * n) };
}
const fmtDays = (d) => (d == null ? "—" : d >= 10 ? `${Math.round(d)}` : d.toFixed(1));
// 期限：YYYY-MM は月末、YYYY-MM-DD はその日
function expiryDate(s) {
  let m;
  if ((m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s))) return new Date(+m[1], +m[2] - 1, +m[3]);
  if ((m = /^(\d{4})-(\d{2})$/.exec(s))) return new Date(+m[1], +m[2], 0);
  return null;
}
function expiryState(s) {
  const d = expiryDate(s);
  if (!d) return { state: "unknown", days: null };
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const days = Math.round((d - today) / 86400000);
  return { state: days < 0 ? "expired" : days <= NEAR_DAYS ? "near" : "ok", days };
}
const supplies = () => state.objects.filter((o) => o.kind === "supply");
const spotLabel = (o) => `${o.name}${state.floors.length > 1 ? `（${o.floor || state.floors[0].id}）` : ""}`;

// 日数のバー（3日・7日の目盛り付き）
function dayBar(label, days, sub) {
  const goal = stockTarget()?.days || REC_DAYS; // 浸水が長く続く想定なら、その日数を目安に
  const w = days == null ? 0 : Math.min(100, (days / goal) * 100);
  const lv = days == null ? "none" : days >= goal ? "good" : days >= MIN_DAYS ? "min" : "low";
  return `<div class="dbar ${lv}">
    <div class="dbar-head"><b>${label}</b><span class="dval">${fmtDays(days)}<small> 日分</small></span></div>
    <div class="dbar-track"><i style="width:${w}%"></i><span class="tick" style="left:calc(${(MIN_DAYS / goal) * 100}% - 1px)" title="最低3日"></span><span class="tick t7" title="目安 ${goal}日"></span></div>
    ${sub ? `<div class="dbar-sub">${sub}</div>` : ""}</div>`;
}

// 置き場所の編集（画面 3 で備蓄品のアイコンを選んだとき）
function renderStock(o) {
  const box = $("stockBox");
  box.hidden = o.kind !== "supply";
  if (box.hidden) return;
  const st = (o.stock ||= { photos: [], items: [] });
  $("stockPhotos").innerHTML = st.photos.map((ph, i) =>
    `<div class="ph"><img src="${esc(ph.url)}" alt="備蓄品の写真"><button class="x" data-i="${i}" title="写真を外す">×</button></div>`).join("") +
    `<button class="ph add" id="stockPhotoAdd">＋<small>写真を追加</small></button>`;
  $("stockPhotos").querySelectorAll(".x").forEach((b) => (b.onclick = () => { st.photos.splice(+b.dataset.i, 1); scheduleSave(); render(); }));
  $("stockPhotoAdd").onclick = () => $("stockInput").click();
  $("stockReadBtn").disabled = !st.photos.length || o.reading;
  $("stockReadBtn").textContent = o.reading ? "読み取っています…" : MOCK ? "写真から読み取る（仮の読み取り）" : "写真から読み取る（Gemini）";
  const src = st.source === "mock" ? "仮の読み取り（Gemini は使っていません）" : st.source === "gemini" ? `Gemini（${esc(st.model || "")}）が読み取り` : "";
  $("stockMeta").innerHTML = o.reading
    ? `<div class="advice-loading"><div class="spinner small"></div><span>${MOCK ? "仮の読み取りを作っています…" : "Gemini が写真を読んでいます…"}</span></div>`
    : [src, st.note ? esc(st.note) : ""].filter(Boolean).map((t) => `<div>${t}</div>`).join("");
  const rows = st.items.map((it, i) => {
    const ex = expiryState(it.expiry);
    const amount = it.category === "水"
      ? `<input data-i="${i}" data-k="volume_l" type="number" step="0.1" min="0" value="${it.volume_l ?? ""}" title="1つあたりの容量（L）"><small>L</small>`
      : ["主食", "おかず", "ミルク"].includes(it.category)
        ? `<input data-i="${i}" data-k="meals" type="number" step="0.5" min="0" value="${it.meals ?? 1}" title="1つあたりの食数"><small>食</small>` : "";
    return `<tr class="ex-${ex.state}">
      <td class="name"><textarea data-i="${i}" data-k="name" rows="1" title="品名">${esc(it.name)}</textarea></td>
      <td><select data-i="${i}" data-k="category">${CATS.map((c) => `<option ${c === it.category ? "selected" : ""}>${c}</option>`).join("")}</select></td>
      <td class="qty"><input data-i="${i}" data-k="count" type="number" min="0" value="${it.count}"><small>${esc(it.unit || "個")}</small></td>
      <td class="qty">${amount}</td>
      <td><input data-i="${i}" data-k="expiry" value="${esc(it.expiry)}" placeholder="2030-08 / 不明" title="YYYY-MM-DD・YYYY-MM・不明">
        ${ex.state === "expired" ? '<em class="exp">期限切れ</em>' : ex.state === "near" ? `<em class="near">あと${ex.days}日</em>` : ""}</td>
      <td><button class="x" data-del="${i}" title="削除">×</button></td></tr>`;
  }).join("");
  $("stockItems").innerHTML = st.items.length
    ? `<table class="stock-table"><thead><tr><th>品名</th><th>種類</th><th>数</th><th>容量・食数</th><th>期限</th><th></th></tr></thead><tbody>${rows}</tbody></table>`
    : `<p class="m-none">中身が未登録です。写真から読み取るか、「＋ 手で追加」で入力してください</p>`;
  $("stockItems").querySelectorAll("[data-k]").forEach((inp) => (inp.onchange = (e) => {
    const it = st.items[+e.target.dataset.i], k = e.target.dataset.k;
    let v = e.target.value;
    if (k === "name") v = v.replace(/\s*\n\s*/g, " ").trim();
    if (["count", "volume_l", "meals"].includes(k)) v = v === "" ? null : +v;
    if (k === "expiry" && !/^\d{4}-\d{2}(-\d{2})?$/.test(v)) v = "不明";
    it[k] = v;
    it.edited = true; // 手で直した印
    scheduleSave();
    render();
  }));
  $("stockItems").querySelectorAll("textarea").forEach((t) => (t.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); t.blur(); } }));
  $("stockItems").querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => { st.items.splice(+b.dataset.del, 1); scheduleSave(); render(); }));
  const t = totalsOf([o]);
  $("stockSpotTotal").textContent = st.items.length ? `この置き場所：水 ${+t.water.toFixed(1)}L・主食 ${t.meals}食・おかず ${t.side}食` : "";
}
$("stockInput").onchange = async (e) => {
  const o = state.objects.find((x) => x.id === state.objSel);
  const files = [...e.target.files];
  e.target.value = "";
  if (!o || !files.length) return;
  const st = (o.stock ||= { photos: [], items: [] });
  for (const f of files) {
    const fd = new FormData();
    fd.append("file", f);
    const res = await fetch(`/api/houses/${state.house.id}/photos`, { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) { toast(data.detail || "写真を追加できませんでした", 4000); continue; }
    st.photos.push({ id: data.id, url: data.url, name: data.name });
  }
  scheduleSave();
  render();
};
$("stockReadBtn").onclick = async () => {
  const o = state.objects.find((x) => x.id === state.objSel);
  if (!o?.stock?.photos?.length) return;
  o.reading = true;
  render();
  try {
    const res = await fetch("/api/stock", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ house_id: state.house.id, photo_ids: o.stock.photos.map((p) => p.id), spot: o.name, mock: MOCK, live: LIVE, demo: DEMO }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "読み取りに失敗しました");
    // 手で直した品は残し、読み取った品で置き換える
    o.stock.items = [...o.stock.items.filter((it) => it.manual), ...data.items];
    Object.assign(o.stock, { source: data.source, model: data.model, note: data.note });
    scheduleSave();
    toast(`${o.name}：${data.items.length} 品を読み取りました`);
  } catch (err) {
    toast(err.message, 4500);
  } finally {
    o.reading = false;
    render();
  }
};
$("stockAddBtn").onclick = () => {
  const o = state.objects.find((x) => x.id === state.objSel);
  if (!o) return;
  const cat = o.key === "water" ? "水" : o.key === "food" ? "主食" : o.key === "light" ? "明かり" : "その他";
  (o.stock ||= { photos: [], items: [] }).items.push({ name: "", category: cat, count: 1, unit: cat === "水" ? "本" : "個",
    volume_l: cat === "水" ? 2 : null, meals: ["主食", "おかず", "ミルク"].includes(cat) ? 1 : null, expiry: "不明", manual: true });
  scheduleSave();
  render();
};

// 備蓄のまとめ（家族構成・日数・期限・提案）
function renderStockSummary() {
  const box = $("stockSummary");
  if (!box || !state.house) return;
  const hh = state.household;
  $("hhInputs").innerHTML = HH.map(([k, l]) =>
    `<label>${l}<input type="number" min="0" data-hh="${k}" value="${+hh[k] || 0}"></label>`).join("");
  $("hhInputs").querySelectorAll("[data-hh]").forEach((inp) => (inp.onchange = (e) => {
    state.household[e.target.dataset.hh] = Math.max(0, +e.target.value || 0);
    scheduleSave();
    render();
  }));
  const t = totalsOf(supplies()), d = daysOf(t), n = people();
  const tg = stockTarget();
  $("stockTarget").innerHTML = tg ? `<div class="hz-target">この場所では浸水が「${esc(tg.cls)}」続くおそれがあるため、
    備蓄は<b>${tg.days}日分${tg.open ? "以上" : ""}</b>が目安です。<small>根拠：重ねるハザードマップの浸水継続時間（想定最大規模）。
    ${tg.open ? "区分の下限" : "区分の上限"}の日数を目安にしています。${esc(HZ_NOTICE)}</small></div>` : "";
  $("stockDays").innerHTML = !n ? `<p class="m-none">家族の人数を入れると、何日分あるかを計算します</p>` :
    dayBar("水", d.water, `合計 ${+t.water.toFixed(1)}L ／ 1日 ${WATER_PER_DAY * n}L（${n}人）`) +
    dayBar("食料（主食）", d.food, `主食 ${t.meals}食 ／ 1日 ${MEALS_PER_DAY * n}食（${n}人）${t.side ? `・おかず ${t.side}食` : ""}`);
  // 期限
  const rows = [];
  for (const o of supplies()) for (const it of o.stock?.items || []) {
    const ex = expiryState(it.expiry);
    if (ex.state === "expired" || ex.state === "near") rows.push({ o, it, ex });
  }
  rows.sort((a, b) => a.ex.days - b.ex.days);
  $("stockExpiry").innerHTML = rows.length ? rows.map(({ o, it, ex }) =>
    `<li class="${ex.state}"><b>${esc(it.name)}</b> ×${it.count}<span>${esc(spotLabel(o))}</span>
      <em>${ex.state === "expired" ? `期限切れ（${esc(it.expiry)}）` : `あと ${ex.days} 日（${esc(it.expiry)}）`}</em></li>`).join("")
    : `<li class="none">1か月以内に期限が来るものはありません</li>`;
  const unknown = supplies().flatMap((o) => (o.stock?.items || []).filter((it) => expiryState(it.expiry).state === "unknown"));
  // 提案
  const tips = [];
  if (rows.some((r) => r.ex.state === "near")) tips.push("期限が近いものは、普段の食事で使ってから買い足しましょう（ローリングストック）。");
  if (rows.some((r) => r.ex.state === "expired")) tips.push("期限が切れたものは入れ替えてください。水は飲用以外（トイレ・手洗い）に回せます。");
  const goal = tg?.days;
  if (goal && n && d.water != null && d.water < goal) tips.push(`浸水が続く想定に合わせると、水はあと ${Math.ceil((goal - d.water) * WATER_PER_DAY * n)}L、主食はあと ${Math.max(0, Math.ceil((goal - (d.food || 0)) * MEALS_PER_DAY * n))}食 で ${goal}日分になります。`);
  const fr = floodRisk();
  if (fr?.above) {
    const lower = state.floors.length > 1 ? supplies().filter((o) => (o.floor || state.floors[0].id) === state.floors[0].id).map((o) => o.name) : [];
    const rf = state.floors.length === 1 ? state.house?.room_floor : null;
    // 部屋の床の高さの目安：1階は地面、2階は約3m、3階は約6m（1階分 約3m として）
    const roomFlooded = rf ? fr.depth_max_m > (rf - 1) * 3 + 0.5 : null;
    if (state.floors.length > 1) {
      tips.push(`洪水で ${fr.class}（${DEPTH_IMPACT[fr.code]}）の浸水が想定されています。${lower.length ? `1階の置き場所（${lower.join("・")}）の備蓄は、` : "備蓄は"}2階や高い棚にも分けて置きましょう。`);
      if (fr.second) tips.push("2階まで浸水するおそれがあります。家にとどまらず、早めの立ち退き避難（避難所・親戚や知人の家など）を検討してください。");
    } else if (!rf) {
      tips.push(`洪水で ${fr.class}（${DEPTH_IMPACT[fr.code]}）の浸水が想定されています。「家の場所」の画面で部屋の階を入れると、部屋に合わせた提案になります。`);
    } else if (roomFlooded) {
      tips.push(`${rf}階のこの部屋も、洪水で ${fr.class} の浸水が想定される高さです。備蓄は高い棚へ。上の階の知人宅などへの分散や、早めの立ち退き避難も検討してください。`);
    } else {
      tips.push(`${rf}階の部屋は、洪水（${fr.class}）でも浸水しにくい高さですが、建物の出入口や道路が水につかり孤立するおそれがあります。孤立に備えて備蓄を多めにしましょう。`);
    }
  }
  if (goal) { /* 浸水が続く想定の目安を出したので、推奨7日の提案は省く */ }
  else if (n && d.water != null && d.water < MIN_DAYS) tips.push(`水があと ${Math.ceil((MIN_DAYS - d.water) * WATER_PER_DAY * n)}L で最低3日分、${Math.ceil((REC_DAYS - d.water) * WATER_PER_DAY * n)}L で推奨7日分になります。`);
  else if (n && d.water != null && d.water < REC_DAYS) tips.push(`水があと ${Math.ceil((REC_DAYS - d.water) * WATER_PER_DAY * n)}L で推奨7日分になります。`);
  if (goal) { /* 同上 */ }
  else if (n && d.food != null && d.food < MIN_DAYS) tips.push(`主食があと ${Math.ceil((MIN_DAYS - d.food) * MEALS_PER_DAY * n)}食 で最低3日分になります。`);
  else if (n && d.food != null && d.food < REC_DAYS) tips.push(`主食があと ${Math.ceil((REC_DAYS - d.food) * MEALS_PER_DAY * n)}食 で推奨7日分になります。`);
  if (!t.cats["明かり"]) tips.push("明かり（懐中電灯・ランタン）が登録されていません。");
  if (t.cats["明かり"] && !t.cats["電池"]) tips.push("明かりの予備の電池を用意しましょう。");
  if ((+hh.infant || 0) > 0 && !t.cats["ミルク"]) tips.push("乳幼児がいるので、ミルク（液体ミルク・粉ミルク）を用意しましょう。");
  if (unknown.length) tips.push(`期限が読み取れなかった品が ${unknown.length} 件あります。手で入力すると期限の管理ができます。`);
  $("stockTips").innerHTML = tips.map((x) => `<li>${esc(x)}</li>`).join("") || "<li>大きな不足はありません。</li>";
}

// 判定との連携：地震後に取りに行ける置き場所の分だけで、何日分あるか
function usableStock() {
  const R = state.judge?.result;
  if (!R) return null;
  const byName = Object.fromEntries(R["e_備蓄品・懐中電灯"].map((x) => [x["名前"], x]));
  const ok = [], ng = [];
  for (const o of supplies()) {
    const r = byName[o.sendName || o.name];
    const usable = r && r["地震後に到達できる"] && !r["下敷きになる"].length;
    (usable ? ok : ng).push({ o, r });
  }
  const all = totalsOf(supplies()), use = totalsOf(ok.map((x) => x.o));
  return { all, use, dAll: daysOf(all), dUse: daysOf(use), ng };
}
function stockCardHtml() {
  const u = usableStock();
  if (!u || !supplies().some((o) => o.stock?.items?.length)) return "";
  const n = people();
  const lost = u.ng.filter(({ o }) => o.stock?.items?.length).map(({ o, r }) => {
    const t = totalsOf([o]);
    const why = r?.["下敷きになる"]?.length ? `${r["下敷きになる"].join("・")}の下敷き` : `${(r?.["ふさいでいる家具"] || []).join("・") || "経路"}で取りに行けない`;
    const where = r?.["部屋"] ? `${r["部屋"]}の「${o.name}」` : `「${spotLabel(o)}」`;
    return `<li><b>${esc(where)}</b>：${[t.water ? `水 ${+t.water.toFixed(1)}L` : "", t.meals ? `主食 ${t.meals}食` : ""].filter(Boolean).join("・") || "中身"}が使えない（${esc(why)}）</li>`;
  }).join("");
  const goal = stockTarget()?.days || REC_DAYS;
  const level = (d) => (d == null ? "" : d >= goal ? "good" : d >= MIN_DAYS ? "min" : "low");
  return `<div class="stockcard">
    <div class="sc-title">地震後に<b>実際に使える</b>備蓄 <small>（倒れた家具で取りに行けない分を除いた日数・${n}人分）</small></div>
    <div class="sc-grid">
      <div class="sc-item ${level(u.dUse.water)}"><span>水</span><strong>${fmtDays(u.dUse.water)}<small>日分</small></strong><em>備蓄全体では ${fmtDays(u.dAll.water)} 日分</em></div>
      <div class="sc-item ${level(u.dUse.food)}"><span>食料（主食）</span><strong>${fmtDays(u.dUse.food)}<small>日分</small></strong><em>備蓄全体では ${fmtDays(u.dAll.food)} 日分</em></div>
    </div>
    ${lost ? `<ul class="sc-lost">${lost}</ul>` : `<p class="sc-ok">すべての置き場所に、地震後も手が届きます</p>`}
    <p class="sc-note">目安：水は1人1日${WATER_PER_DAY}L、食料は1人1日${MEALS_PER_DAY}食（主食の食数）。最低${MIN_DAYS}日分・推奨${REC_DAYS}日分。${stockTarget() ? `<b>この場所では浸水が「${esc(stockTarget().cls)}」続く想定のため、目安は${stockTarget().days}日分${stockTarget().open ? "以上" : ""}</b>（重ねるハザードマップの浸水継続時間）。` : ""}</p>
  </div>`;
}

// ---------- D. 印刷用の防災マップ ----------
// 分電盤の場所（防災マップの「ブレーカーを落とす」に添える）
function breakerWhere(R) {
  const b = R["g_火災への備え"]?.["分電盤"]?.[0];
  if (!b) return "";
  return `分電盤は${b["部屋"].replace(/^(\dF):/, "$1の")}${b["地震後に届く"] ? "" : "。地震後は届かないおそれ"}。`;
}
function equipPayload(R) {
  const G = R["g_火災への備え"] || {}, H = R["h_持ち出し袋・靴"] || {};
  const f = (list, n) => (list || []).find((x) => x["名前"] === n);
  return state.objects.filter((o) => o.kind === "equip").map((o) => {
    const n = o.sendName || o.name;
    let label = o.name, unusable = false, r;
    if ((r = f(G["消火器"], n))) {
      unusable = !r["地震後に寝る位置から取りに行ける"];
      if (r["使用期限"] !== "不明") label += ` 期限${r["使用期限"]}`;
    } else if ((r = f(G["住宅用火災警報器"]?.["警報器"], n))) {
      if (r["製造年"]) label += ` ${r["製造年"]}年製`;
      if (r["交換の目安"].includes("過ぎ")) label += "（交換時期）";
    } else if ((r = f(G["分電盤"], n))) unusable = !r["地震後に届く"];
    else if ((r = f(H["靴・スリッパ"], n))) unusable = !r["手が届く"];
    return { name: n, key: o.key, label, unusable };
  });
}
function mapPayload() {
  const R = state.judge.result, J = state.judge;
  const byName = Object.fromEntries(R["e_備蓄品・懐中電灯"].map((x) => [x["名前"], x]));
  const usableOf = (o) => { const r = byName[o.sendName || o.name]; return !!(r && r["地震後に到達できる"] && !r["下敷きになる"].length); };
  const sup = supplies().map((o) => {
    const t = totalsOf([o]);
    const parts = [t.water ? `${+t.water.toFixed(1)}L` : "", t.meals ? `主食${t.meals}食` : ""].filter(Boolean);
    return { name: o.sendName || o.name, key: o.key, label: `${o.name}${parts.length ? ` ${parts.join("・")}` : ""}`, unusable: !usableOf(o) };
  });
  // 地震が起きたら（家の状態に合わせて）
  const light = supplies().find((o) => o.key === "light" && usableOf(o));
  const lightRoom = light && byName[light.sendName || light.name]?.["部屋"];
  const c = R["c_玄関への避難経路"], d = R["d_バルコニーへの避難経路"], f = R["f_階段が使えない場合"];
  const steps = [
    "まず頭を守る。布団や枕をかぶり、揺れが収まるまで動かない。",
    light ? `明かりを取る（${lightRoom ? `${lightRoom.replace(/^\dF:/, "")}の` : ""}${light.name}）。` : "明かりを取る。懐中電灯がなければスマホのライトを短く使う。",
    "靴やスリッパをはく（割れたガラスや食器でけがをしないように）。",
    `①の道で玄関へ。${d ? "ふさがっていたら②のバルコニーへ。" : "ふさがっていたら、無理に家具を動かさず助けを呼ぶ。"}`,
    `家を離れるときは、ブレーカーを落とす（${breakerWhere(R)}停電からの復旧時の火災を防ぐため）。`,
  ];
  // 逃げ道（階ごと。家族が複数なら人ごと）
  const persons = (J.persons || []).map((p) => ({ who_ja: p.who_ja, room: (p.room || "").replace(/^\dF:/, ""),
    geometry: { bed: p.geometry.bed, routes: p.geometry.routes, blocked: p.geometry.blocked }, result: p.result }));
  const lines = [];
  const routeLines = (cc, dd, who) => {
    const out = [];
    out.push(`${who}① 玄関へ：` + (cc["地震後に到達できる"] ? `約 ${cc["地震後の距離_m"]}m（地震後も通れる想定）`
      : `地震がなければ約 ${cc["ふだんの距離_m"]}m。${(cc["ふさいでいる家具"] || []).join("・")}が倒れるとふさがる（×の所）。`));
    if (dd) out.push(`${who}② ` + (dd["地震後に到達できる"] ? `玄関が使えないとき：バルコニーへ 約 ${dd["地震後の距離_m"]}m` : "バルコニーへも行けない想定です。"));
    return out;
  };
  // 家族が複数なら、人ごとに1行（その人が寝る階のページにだけ載せる）
  const personLine = (p) => {
    const cc = p.result["c_玄関への避難経路"], dd = p.result["d_バルコニーへの避難経路"];
    const one = cc["地震後に到達できる"] ? `① 玄関 約${cc["地震後の距離_m"]}m` : `① 玄関 ×（${(cc["ふさいでいる家具"] || []).join("・")}）`;
    const two = dd ? (dd["地震後に到達できる"] ? `② バルコニー 約${dd["地震後の距離_m"]}m` : "② なし") : "";
    return `${p.who_ja}（${p.room}）：${one}　${two}`;
  };
  const bedFloorOf = (p) => (p.result["寝る位置"]["場所"].match(/^(\dF):/) || [])[1] || state.floors[0].id;
  // 同じ部屋で寝る人は、逃げ道が同じなのでまとめる
  const groups = [];
  for (const p of persons) {
    const g = groups.find((x) => x.room === p.room);
    if (g) g.members.push(p); else groups.push({ room: p.room, members: [p] });
  }
  const groupLine = (g) => personLine({ ...g.members[0], who_ja: g.members.map((m) => m.who_ja).join("・") });
  if (persons.length <= 1) lines.push(...routeLines(c, d, ""));
  const escape = {};
  for (const fl of state.floors) {
    const extra = [];
    if (f && state.floors.length > 1) {
      const bedFloor = (f["寝る位置の部屋"] || "").split(":")[0];
      // 家族が複数のときは、人ごとの行に②（別の逃げ道）を書いているので、代表の人の「階段が使えないとき」は出さない
      const fIdx = (id) => state.floors.findIndex((x) => x.id === id);
      if (persons.length > 1) { if (persons.some((p) => fIdx(bedFloorOf(p)) > fIdx(fl.id))) extra.push("上の階からは階段を下りて、①の道で玄関へ。"); }
      else if (fl.id === bedFloor) extra.push(f["階段を使わずにバルコニーへ逃げられる"] ? "階段が使えないとき：この階のバルコニーへ。" : "階段が使えないとき：この階に逃げ場がありません。避難はしごなどを検討してください。");
      else extra.push("上の階からは階段を下りて、①の道で玄関へ。");
      if ((f["階段に倒れてくる家具"] || []).length) extra.push(`階段に倒れてくる家具：${f["階段に倒れてくる家具"].join("・")}`);
    }
    const mine = persons.length > 1 ? groups.filter((g) => bedFloorOf(g.members[0]) === fl.id).map(groupLine) : [];
    escape[fl.id] = [...lines, ...mine, ...extra];
  }
  // 備蓄のまとめ
  const u = usableStock();
  const n = people();
  const expiring = [];
  for (const o of supplies()) for (const it of o.stock?.items || []) {
    const ex = expiryState(it.expiry);
    if (ex.state === "expired") expiring.push([ex.days, `${it.name} ×${it.count}（${o.name}・期限切れ）`]);
    if (ex.state === "near") expiring.push([ex.days, `${it.name} ×${it.count}（${o.name}・あと${ex.days}日）`]);
  }
  for (const o of state.objects.filter((x) => x.kind === "equip")) {
    const life = equipLife(o);
    if (life && (life.state === "expired" || life.state === "near")) expiring.push([life.days, `${o.name}：${life.text}`]);
  }
  expiring.sort((a, b) => a[0] - b[0]);
  const stock = n && u ? { people: n, target_days: stockTarget()?.days || null, target_class: stockTarget()?.cls || null,
    water_days: fmtDays(u.dAll.water), water_usable: fmtDays(u.dUse.water),
    food_days: fmtDays(u.dAll.food), food_usable: fmtDays(u.dUse.food), expiring: expiring.map((e) => e[1]) } : {};
  const today = new Date();
  return {
    house_id: state.house?.id, house_name: state.house?.name || "わが家",
    created: `${today.getFullYear()}年${today.getMonth() + 1}月${today.getDate()}日`,
    floors: state.floors.map((fl) => ({ id: fl.id, plan_id: fl.plan.id, items: fl.items })),
    transforms: J.transforms, geometry: J.geometry, result: R, supplies: sup, equipment: equipPayload(R), steps, escape, stock,
    hazard_line: hazardCompact(),
    hazard_notes: hz() ? [HZ_NOTICE, HZ_SOURCES_SHORT] : [],
    persons: persons.length > 1 ? groups.map((g) => ({ who_ja: g.members.map((m) => m.who_ja).join("・"), room: g.room,
      geometry: { routes: g.members[0].geometry.routes, blocked: g.members[0].geometry.blocked } })) : [],
    beds: persons.length > 1 ? persons.map((p) => ({ who_ja: p.who_ja, bed: p.geometry.bed })) : [],
  };
}
async function printMap(btn) {
  if (!state.judge) { toast("先に「深夜2時に震度6強」で判定してください"); return; }
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = "防災マップを作っています…";
  try {
    const res = await fetch("/api/map", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(mapPayload()) });
    if (!res.ok) throw new Error((await res.json()).detail || "防災マップを作れませんでした");
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = (res.headers.get("Content-Disposition") || "").match(/filename="(.+)"/)?.[1] || "bousai_map.pdf";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    toast("防災マップ（PDF）をダウンロードしました。A4 で印刷してください");
  } catch (err) {
    toast(err.message, 4500);
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}
$("mapBtn").onclick = (e) => printMap(e.currentTarget);
$("mapBtn2").onclick = (e) => printMap(e.currentTarget);

// ---------- E-1. 家族全員の寝る位置 ----------
const WHO = [["adult", "大人"], ["child", "子ども"], ["infant", "乳幼児"], ["elder", "高齢者"]];
const WHO_JA = Object.fromEntries(WHO);
const VULNERABLE = new Set(["infant", "elder"]);
$("bedWho").innerHTML = WHO.map(([k, l]) => `<option value="${k}">${l}</option>`).join("");
$("bedWho").onchange = (e) => {
  const o = state.objects.find((x) => x.id === state.objSel);
  if (!o) return;
  o.who = e.target.value;
  invalidate();
  render();
};
function selectPerson(i) {
  const p = state.judge.persons?.[i];
  if (!p) return;
  state.judge.pi = i;
  state.judge.result = p.result;
  state.judge.geometry = p.geometry;
  render();
}
// 人ごとの要点（1〜2行）と危険度
function personSummary(p) {
  const R = p.result, c = R["c_玄関への避難経路"], d = R["d_バルコニーへの避難経路"], f = R["f_階段が使えない場合"];
  const room = (p.room || "").replace(/^\dF:/, "");
  const lines = [];
  const onBed = R["家具ごとの判定"].filter((x) => x["a_寝る位置にかかる"]);
  if (onBed.length) lines.push(`${onBed.map((x) => x["家具"]).join("・")}が倒れると${onBed.some((x) => x["a_頭側にかかる"]) ? "頭側" : "寝る位置"}にかかる`);
  if (!c["地震後に到達できる"] && c["ふだんの距離_m"] != null) {
    lines.push(`${(c["ふさいでいる家具"] || []).join("・")}が倒れると玄関への道がふさがる`);
    const alt = d?.["地震後に到達できる"] || f?.["階段を使わずにバルコニーへ逃げられる"];
    lines.push(alt ? "バルコニーへは逃げられる" : "ほかの逃げ道がない");
  }
  const danger = onBed.length > 0 || (!c["地震後に到達できる"] && !(d?.["地震後に到達できる"]));
  const warn = !danger && !c["地震後に到達できる"];
  if (!lines.length) lines.push(`玄関へ行ける（約 ${c["地震後の距離_m"]}m）`);
  return { room, lines, level: danger ? "danger" : warn ? "warn" : "safe", priority: (danger || warn) && VULNERABLE.has(p.who) };
}
function familyHtml() {
  const ps = state.judge?.persons || [];
  if (ps.length < 2) return "";
  return `<div class="family"><div class="sc-title">家族の判定 <small>（寝る位置ごと。押すと地図がその人の逃げ道に変わります）</small></div>` +
    ps.map((p, i) => {
      const s_ = personSummary(p);
      return `<button class="fam ${s_.level}${i === (state.judge.pi || 0) ? " on" : ""}" data-pi="${i}">
        <span class="who">${esc(p.who_ja)}</span>${s_.priority ? '<span class="prio">優先</span>' : ""}
        <b>${esc(s_.room)}</b><span class="fl">${s_.lines.map(esc).join("<br>")}</span></button>`;
    }).join("") + "</div>";
}

// ---------- E-2. 家族構成に合わせた備蓄 ----------
const NEEDS = [
  { who: "infant", name: "ミルク（粉ミルク・液体ミルク）", test: (it) => it.category === "ミルク" || /ミルク/.test(it.name) },
  { who: "infant", name: "哺乳瓶（使い捨て）", test: (it) => /哺乳/.test(it.name) },
  { who: "infant", name: "おむつ", test: (it) => /おむつ|オムツ/.test(it.name) && !/大人/.test(it.name) },
  { who: "infant", name: "おしりふき", test: (it) => /おしりふき|ウェット/.test(it.name) },
  { who: "elder", name: "常備薬（お薬手帳の写しも）", test: (it) => it.category === "薬" || /薬/.test(it.name) },
  { who: "elder", name: "入れ歯の手入れ用品", test: (it) => /入れ歯|義歯/.test(it.name) },
  { who: "elder", name: "介護用品（大人用おむつなど）", test: (it) => it.category === "介護用品" || /介護|大人用/.test(it.name) },
  { who: "pet", name: "ペットフード", test: (it) => it.category === "ペットフード" },
  { who: "pet", name: "ペット用の水", test: (it) => /ペット/.test(it.name) && it.category === "水" },
  { who: "pet", name: "ペットのトイレ用品（シーツ・猫砂など）", test: (it) => it.category === "ペット用品" || /シーツ|猫砂/.test(it.name) },
];
const NEED_NOTE = {
  infant: "人数分を用意してください（量は月齢や体格で変わります）。",
  elder: "人数分を用意してください（常備薬は医師・薬剤師に相談し、数日分を手元に）。",
  pet: "環境省のガイドラインでは、フードと水は少なくとも5日分（できれば7日分以上）とされています。",
};
function familyNeeds() {
  const hh = state.household || {};
  const items = supplies().flatMap((o) => o.stock?.items || []);
  const out = [];
  for (const [who, label] of [["infant", "乳幼児"], ["elder", "高齢者"], ["pet", "ペット"]]) {
    if (!(+hh[who] > 0)) continue;
    const missing = NEEDS.filter((n) => n.who === who && !items.some(n.test)).map((n) => n.name);
    out.push({ who, label, n: +hh[who], missing, note: NEED_NOTE[who] });
  }
  return out;
}
function renderFamilyNeeds() {
  const box = $("familyNeeds");
  if (!box) return;
  const needs = familyNeeds();
  $("familyNeedsWrap").hidden = !needs.length;
  box.innerHTML = needs.map((x) => `<li><b>${x.label}（${x.n}人）</b>
    ${x.missing.length ? `<span class="miss">足りないもの：${x.missing.map(esc).join("・")}</span>` : `<span class="ok">登録済み</span>`}
    <small>${esc(x.note)}</small></li>`).join("");
}

// ---------- E-3. 定期点検 ----------
const DEFAULT_INSPECTIONS = [{ md: "09-01", name: "防災の日" }, { md: "01-17", name: "阪神・淡路大震災の日" }, { md: "03-11", name: "東日本大震災の日" }];
const inspections = () => (state.house.inspections ||= DEFAULT_INSPECTIONS.map((x) => ({ ...x })));
function nextInspection() {
  const today = new Date(); today.setHours(0, 0, 0, 0);
  let best = null;
  for (const x of inspections()) {
    const [m, d] = x.md.split("-").map(Number);
    for (const y of [today.getFullYear(), today.getFullYear() + 1]) {
      const dt = new Date(y, m - 1, d);
      const days = Math.round((dt - today) / 86400000);
      if (days >= -7 && (!best || days < best.days)) best = { ...x, date: dt, days };
    }
  }
  return best;
}
let inspTarget = null; // 今回の写真を追加する対象（家具・置き場所の id）
function inspectables() {
  const list = [];
  for (const o of state.objects) {
    if (o.kind === "furniture" && !o.bed) list.push({ o, kind: "furniture", prev: o.photos || [] });
    if (o.kind === "supply") list.push({ o, kind: "stock", prev: o.stock?.photos || [] });
  }
  return list;
}
function renderStep6() {
  const nx = nextInspection();
  $("nextInsp").innerHTML = !nx ? "" : nx.days <= 0
    ? `<span class="pill danger">点検の時期です</span><b>${nx.date.getMonth() + 1}月${nx.date.getDate()}日（${esc(nx.name)}）</b>`
    : `<span class="pill neutral">次の点検</span><b>${nx.date.getFullYear()}年${nx.date.getMonth() + 1}月${nx.date.getDate()}日（${esc(nx.name)}）</b><span>あと ${nx.days} 日</span>`;
  $("inspDates").innerHTML = inspections().map((x, i) =>
    `<li><b>${esc(x.md.replace("-", "月"))}日</b><span>${esc(x.name || "")}</span><button class="x" data-i="${i}" title="削除">×</button></li>`).join("");
  $("inspDates").querySelectorAll(".x").forEach((b) => (b.onclick = () => { inspections().splice(+b.dataset.i, 1); scheduleSave(); render(); }));

  const rows = inspectables();
  const withPrev = rows.filter((r) => r.prev.length), noPrev = rows.filter((r) => !r.prev.length);
  $("inspList").innerHTML = withPrev.map(({ o, kind, prev }) => {
    const ins = o.inspect || {};
    const res = ins.result;
    const src = res ? (res.source === "mock" ? "仮の指摘（Gemini は使っていません）" : `Gemini（${esc(res.model || "")}）`) : "";
    return `<div class="insp" data-id="${o.id}">
      <div class="insp-head"><span class="emo">${o.emo}</span><b>${esc(o.name)}</b><small>${esc(kind === "furniture" ? "転倒防止策" : "備蓄品")}${state.floors.length > 1 ? `・${esc(o.floor || "")}` : ""}</small></div>
      <div class="insp-photos">
        <figure><img src="${esc(prev[prev.length - 1].url)}" alt="前回の写真"><figcaption>前回</figcaption></figure>
        <span class="arrow">→</span>
        ${ins.photos?.length ? `<figure><img src="${esc(ins.photos[ins.photos.length - 1].url)}" alt="今回の写真"><figcaption>今回</figcaption></figure>`
          : `<button class="ph add insp-add" data-id="${o.id}">＋<small>今回の写真</small></button>`}
      </div>
      <div class="insp-btns">
        ${ins.photos?.length ? `<button class="btn ghost small insp-add" data-id="${o.id}">撮り直す</button>` : ""}
        <button class="btn secondary small insp-run" data-id="${o.id}" ${ins.photos?.length && !ins.running ? "" : "disabled"}>
          ${ins.running ? "比べています…" : MOCK ? "前回と比べる（仮の指摘）" : "前回と比べる（Gemini）"}</button>
      </div>
      ${res ? `<div class="insp-res">
        ${!res.comparable ? `<div class="notice">前回と同じ物・同じ場所の写真か分からず、比べられませんでした</div>` : ""}
        ${res.changes.length ? `<ul>${res.changes.map((c) => `<li class="${c.severity}"><b>${esc(c.type)}</b>${esc(c.detail)}</li>`).join("")}</ul>` : ""}
        <p>${esc(res.summary)}</p><small class="m-src">${src}・確信度 ${Math.round(res.confidence * 100)}%</small>
        <button class="btn ghost small insp-adopt" data-id="${o.id}">今回の写真を最新にする</button></div>` : ""}
    </div>`;
  }).join("") || `<p class="m-none">写真を登録した家具・備蓄品がまだありません（家具と備蓄品の画面で写真を追加すると、ここで前回と比べられます）</p>`;
  $("inspNoPrev").textContent = noPrev.length ? `写真がまだない物：${noPrev.map((r) => r.o.name).join("・")}` : "";
  $("inspList").querySelectorAll(".insp-add").forEach((b) => (b.onclick = () => { inspTarget = +b.dataset.id; $("inspInput").click(); }));
  $("inspList").querySelectorAll(".insp-run").forEach((b) => (b.onclick = () => runInspect(+b.dataset.id)));
  $("inspList").querySelectorAll(".insp-adopt").forEach((b) => (b.onclick = () => adoptInspect(+b.dataset.id)));

  // 期限が近い備蓄品（点検の画面でも）
  const ex = [];
  for (const o of supplies()) for (const it of o.stock?.items || []) {
    const e = expiryState(it.expiry);
    if (e.state === "expired" || e.state === "near") ex.push({ o, it, e });
  }
  ex.sort((a, b) => a.e.days - b.e.days);
  // 消火器（使用期限が1年以内・切れ・不明）と火災警報器（製造から10年）
  const eq = state.objects.filter((o) => o.kind === "equip").map((o) => ({ o, life: equipLife(o) })).filter((x) => x.life && x.life.state !== "ok");
  eq.sort((a, b) => (a.life.days ?? 1e9) - (b.life.days ?? 1e9));
  $("inspExpiry").innerHTML = [
    ...eq.map(({ o, life }) => `<li class="${life.state === "unknown" ? "near" : life.state}"><b>${esc(o.name)}</b><span>${esc(spotLabel(o))}</span><em>${esc(life.text)}</em></li>`),
    ...ex.map(({ o, it, e }) => `<li class="${e.state}"><b>${esc(it.name)}</b> ×${it.count}<span>${esc(spotLabel(o))}</span>
    <em>${e.state === "expired" ? `期限切れ（${esc(it.expiry)}）` : `あと ${e.days} 日`}</em></li>`)].join("")
    || `<li class="none">1か月以内に期限が来る備蓄品・交換時期の設備はありません</li>`;
}
$("inspInput").onchange = async (e) => {
  const o = state.objects.find((x) => x.id === inspTarget);
  const files = [...e.target.files];
  e.target.value = "";
  if (!o || !files.length) return;
  o.inspect = { photos: [] };
  for (const f of files) {
    const fd = new FormData();
    fd.append("file", f);
    const res = await fetch(`/api/houses/${state.house.id}/photos`, { method: "POST", body: fd });
    const data = await res.json();
    if (res.ok) o.inspect.photos.push({ id: data.id, url: data.url });
  }
  scheduleSave();
  render();
};
async function runInspect(id) {
  const o = state.objects.find((x) => x.id === id);
  const kind = o.kind === "supply" ? "stock" : "furniture";
  const prev = kind === "stock" ? o.stock.photos : o.photos;
  o.inspect.running = true;
  render();
  try {
    const res = await fetch("/api/inspect", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ house_id: state.house.id, kind, name: o.name, before_ids: prev.map((p) => p.id),
        after_ids: o.inspect.photos.map((p) => p.id), mock: MOCK, live: LIVE, demo: DEMO }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "比べられませんでした");
    o.inspect.result = data;
    o.inspect.at = new Date().toISOString().slice(0, 10);
    scheduleSave();
  } catch (err) {
    toast(err.message, 4500);
  } finally {
    o.inspect.running = false;
    render();
  }
}
function adoptInspect(id) {
  // 今回の写真を「前回」にする。家具は写真が変わったので、転倒防止策の判定をやり直してもらう
  const o = state.objects.find((x) => x.id === id);
  if (o.kind === "supply") o.stock.photos = o.inspect.photos;
  else { o.photos = o.inspect.photos; o.analysis = null; }
  o.inspect = null;
  invalidate();
  render();
  toast(o.kind === "supply" ? "今回の写真を最新にしました。中身は「写真から読み取る」で更新できます"
    : "今回の写真を最新にしました。家具と備蓄品の画面で「写真から判定」をやり直してください", 4500);
}
$("inspAdd").onclick = () => {
  const md = $("inspMd").value.trim().replace(/[/月]/, "-").replace("日", "");
  const m = /^(\d{1,2})-(\d{1,2})$/.exec(md);
  if (!m || +m[1] < 1 || +m[1] > 12 || +m[2] < 1 || +m[2] > 31) { toast("「9-1」や「09-01」の形で入れてください"); return; }
  inspections().push({ md: `${m[1].padStart(2, "0")}-${m[2].padStart(2, "0")}`, name: $("inspName").value.trim() || "点検日" });
  inspections().sort((a, b) => a.md.localeCompare(b.md));
  $("inspMd").value = "";
  $("inspName").value = "";
  scheduleSave();
  render();
};
$("icsBtn").onclick = async () => {
  await saveHouseNow();
  const res = await fetch(`/api/houses/${state.house.id}/calendar.ics`);
  const blob = await res.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "bousai_tenken.ics";
  document.body.appendChild(a);
  a.click();
  a.remove();
  toast("点検日の予定（.ics）をダウンロードしました。カレンダーアプリで開くと毎年の予定として登録されます", 4500);
};

// ---------- F. 家の場所とハザード情報 ----------
let geo = null, geoPin = null, geoFlood = null, pendingLoc = null;
const HZ_SOURCES_SHORT = "出典：ハザードマップポータルサイト（国土交通省・国土地理院）、防災科研 J-SHIS（2024年版）を加工して作成";
const HZ_NOTICE = "最新・詳細はお住まいの市町村のハザードマップで確認してください。想定区域外でも安全とは限りません。";
const DEPTH_IMPACT = { "0-0.3": "床下浸水程度", "0-0.5": "床下浸水程度", "0.5-1": "1階の床上まで", "0.5-3": "1階の床上まで",
  "3-5": "2階の床上まで", "5-10": "2階の軒下以上", "10-20": "2階の軒下以上", "20-": "2階の軒下以上" };
const hz = () => state.house?.hazard || null;
const hzWord = (l) => (!l ? "取得できない" : l.status === "in" ? l.class : l.status === "out" ? "想定区域外（安全とは限りません）"
  : l.status === "unknown" ? "判定できない（凡例と一致しない色）" : "取得できない");
// 浸水の想定（0.5m 以上＝床上浸水のおそれ）
function floodRisk() {
  const f = hz()?.layers?.flood;
  if (f?.status !== "in") return null;
  return { ...f, above: !["0-0.3", "0-0.5"].includes(f.code), second: (f.depth_max_m || 0) >= 5 };
}
// 浸水継続時間から、備蓄の目安日数を引き上げる
function stockTarget() {
  const d = hz()?.layers?.duration;
  if (d?.status !== "in" || !(d.target_days > MIN_DAYS)) return null;
  return { days: d.target_days, cls: d.class, open: d.open_ended };
}
function hazardRows() {
  const h = hz();
  if (!h) return [];
  const L = h.layers || {}, q = h.quake || {};
  const rows = [];
  rows.push({ k: "揺れ（今後30年）", st: q.status, v: q.status === "in" ? `震度6弱以上 ${Math.round(q.p6l * 100)}%（6強以上 ${Math.round(q.p6u * 100)}%）` : "取得できない" });
  if (q.arv != null) rows.push({ k: "地盤の揺れやすさ", st: "in", v: `増幅率 ${q.arv}（大きいほど揺れやすい）${q.landform ? `・${q.landform}` : ""}` });
  const fl = L.flood;
  rows.push({ k: "洪水の浸水深", st: fl?.status, v: hzWord(fl) + (fl?.status === "in" ? `（${DEPTH_IMPACT[fl.code] || ""}）` : "") });
  const du = L.duration;
  rows.push({ k: "浸水が続く時間", st: du?.status, v: hzWord(du) + (stockTarget() ? ` → 備蓄の目安 ${stockTarget().days}日分${stockTarget().open ? "以上" : ""}` : "") });
  rows.push({ k: "津波", st: L.tsunami?.status, v: hzWord(L.tsunami) });
  rows.push({ k: "高潮", st: L.hightide?.status, v: hzWord(L.hightide) });
  const ls = ["dosekiryu", "kyukeisha", "jisuberi"].map((k) => L[k]).filter(Boolean);
  const inLs = ls.filter((x) => x.status === "in");
  rows.push({ k: "土砂災害", st: inLs.length ? "in" : ls.some((x) => x.status === "error") ? "error" : ls.some((x) => x.status === "unknown") ? "unknown" : "out",
    v: inLs.length ? inLs.map((x) => `${x.title.replace("土砂災害警戒区域", "")}：${x.class}`).join("・")
      : ls.some((x) => x.status === "error") ? "一部取得できない" : ls.some((x) => x.status === "unknown") ? "判定できない" : "警戒区域外（安全とは限りません）" });
  return rows;
}
// 防災マップ用の短い1行（区域外は「区域外」。「安全とは限らない」はページ下の注意書きで）
function hazardCompact() {
  const h = hz();
  if (!h) return "";
  const q = h.quake || {}, L = h.layers || {};
  const short = (l) => (l?.status === "in" ? l.class : l?.status === "out" ? "区域外" : l?.status === "unknown" ? "判定できない" : "取得できない");
  const parts = [];
  if (q.status === "in") parts.push(`揺れ：震度6弱以上 ${Math.round(q.p6l * 100)}%（今後30年）${q.arv != null ? `・地盤の増幅率 ${q.arv}` : ""}`);
  parts.push(`洪水：${short(L.flood)}${L.duration?.status === "in" ? `・${L.duration.class.replace(/（.*）/, "")}続く` : ""}`);
  parts.push(`高潮：${short(L.hightide)}`, `津波：${short(L.tsunami)}`);
  const inLs = ["dosekiryu", "kyukeisha", "jisuberi"].map((k) => L[k]).filter((x) => x?.status === "in");
  parts.push(`土砂：${inLs.length ? inLs.map((x) => x.class).join("・") : "警戒区域外"}`);
  return parts.join("｜");
}
function hazardTable(rows) {
  return `<table class="hz-table">${rows.map((r) => `<tr class="st-${r.st || "error"}"><th>${esc(r.k)}</th><td>${esc(r.v)}</td></tr>`).join("")}</table>`;
}
function hazardFoot() {
  return `<p class="hz-foot">${esc(HZ_NOTICE)}<br>${esc(HZ_SOURCES_SHORT)}${hz()?.fetched_at ? `（${esc(hz().fetched_at)} 取得）` : ""}</p>`;
}
// 判定画面の冒頭
function hazardCardHtml() {
  if (!state.house) return "";
  if (!state.house.location) {
    return `<div class="hzcard empty"><b>家の場所を設定すると</b>、地震の確率や浸水の想定もあわせて表示します。
      <button class="btn ghost small" onclick="setStep(7)">📍 家の場所を設定</button></div>`;
  }
  if (!hz()) return `<div class="hzcard empty">ハザード情報をまだ取得していません。<button class="btn ghost small" onclick="setStep(7)">📍 家の場所の画面へ</button></div>`;
  return `<div class="hzcard"><div class="sc-title">あなたの家のある場所では</div>${hazardTable(hazardRows())}${hazardFoot()}</div>`;
}

// 地図（地理院タイル）とピン
function ensureMap() {
  if (geo || !window.L) return;
  geo = L.map("geoMap", { zoomControl: true }).setView([36.2, 138.2], 5);
  L.tileLayer("https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png", {
    maxZoom: 18, attribution: '<a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank">地理院タイル</a>',
  }).addTo(geo);
  geo.on("click", (e) => setPin(e.latlng.lat, e.latlng.lng));
}
function setPin(lat, lon) {
  pendingLoc = { lat, lon };
  if (!geoPin) {
    geoPin = L.marker([lat, lon], { draggable: true }).addTo(geo);
    geoPin.on("dragend", (e) => { const p = e.target.getLatLng(); pendingLoc = { lat: p.lat, lon: p.lng }; renderPanel(); });
  } else geoPin.setLatLng([lat, lon]);
  renderPanel();
}
function enterGeo() {
  ensureMap();
  if (!geo) return;
  setTimeout(() => {
    geo.invalidateSize();
    const loc = state.house?.location;
    if (loc && !pendingLoc) { geo.setView([loc.lat, loc.lon], 16); setPin(loc.lat, loc.lon); }
  }, 0);
}
function toggleFloodLayer(on) {
  if (!geo) return;
  if (on && !geoFlood) {
    geoFlood = L.tileLayer("https://disaportaldata.gsi.go.jp/raster/01_flood_l2_shinsuishin_data/{z}/{x}/{y}.png",
      { opacity: 0.6, maxNativeZoom: 17, maxZoom: 18, attribution: "ハザードマップポータルサイト" }).addTo(geo);
  } else if (!on && geoFlood) { geo.removeLayer(geoFlood); geoFlood = null; }
}
function renderStep7() {
  const loc = state.house?.location;
  $("roomFloorWrap").hidden = state.floors.length !== 1;
  if (document.activeElement !== $("roomFloor")) $("roomFloor").value = state.house?.room_floor || "";
  if (document.activeElement !== $("addrInput")) $("addrInput").value = loc?.address || "";
  $("mapMissing").hidden = !!window.L;
  const p = pendingLoc;
  $("pinInfo").innerHTML = p ? `ピン：北緯 ${p.lat.toFixed(4)}・東経 ${p.lon.toFixed(4)}` : "地図をクリックすると、家の場所にピンを置きます";
  const changed = p && (!loc || Math.abs(p.lat - loc.lat) > 1e-6 || Math.abs(p.lon - loc.lon) > 1e-6);
  $("locSave").disabled = !p || (!changed && !!hz());
  $("locSave").textContent = changed || !hz() ? "この場所で保存して調べる" : "保存済み";
  $("hzResult").innerHTML = hz() ? hazardTable(hazardRows()) + hazardFoot()
    : loc ? `<p class="m-none">「この場所で保存して調べる」でハザード情報を取得します</p>` : "";
  $("hzRefresh").hidden = !hz();
  $("locDemo").hidden = !loc?.demo;
}
$("addrBtn").onclick = async () => {
  const address = $("addrInput").value.trim();
  if (!address) return;
  try {
    const res = await fetch("/api/geocode", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ address }) });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "住所を探せませんでした");
    $("geoSent").textContent = `外部（国土地理院の住所検索）に送ったのは「${data.sent}」までです`;
    if (!data.found) { toast("見つかりませんでした。地図を動かしてピンを置いてください"); return; }
    ensureMap();
    geo?.setView([data.lat, data.lon], 16);
    toast("町名・丁目の中心に移動しました。家の場所をクリックしてピンを合わせてください", 4000);
  } catch (err) {
    toast(err.message, 4000);
  }
};
$("locSave").onclick = async () => {
  if (!pendingLoc) return;
  $("locSave").disabled = true;
  $("locSave").textContent = "ハザード情報を調べています…";
  try {
    const res = await fetch(`/api/houses/${state.house.id}/location`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lat: pendingLoc.lat, lon: pendingLoc.lon, address: $("addrInput").value.trim() || null }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "保存できませんでした");
    state.house.location = data.location;
    if (!data.hazard_kept) state.house.hazard = null;
    await fetchHazard(false);
  } catch (err) {
    toast(err.message, 4000);
  } finally {
    render();
  }
};
async function fetchHazard(refresh) {
  const res = await fetch(`/api/houses/${state.house.id}/hazard${refresh ? "?refresh=true" : ""}`, { method: "POST" });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "取得できませんでした");
  state.house.hazard = data;
  state.advice = {}; // 助言はハザード情報を含めて作り直す
  toast(data.saved === false ? "ハザード情報を取得できませんでした（通信を確認してください）。今までどおり使えます" : data.cached ? "保存済みのハザード情報を表示しています" : "ハザード情報を取得しました", 4000);
}
$("hzRefresh").onclick = async () => { try { await fetchHazard(true); } catch (e) { toast(e.message, 4000); } render(); };
$("floodLayer").onchange = (e) => toggleFloodLayer(e.target.checked);
$("roomFloor").onchange = (e) => {
  const v = parseInt(e.target.value, 10);
  state.house.room_floor = v > 0 ? v : null;
  state.advice = {};
  scheduleSave();
  render();
};

// ---------- キーボード ----------
window.addEventListener("keydown", (e) => {
  if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
  if (e.key === "Escape") { state.sel = null; state.objSel = null; render(); }
  if (e.key === "Delete" || e.key === "Backspace") {
    if (state.step === 2 && state.sel !== null) $("boxDelete").click();
    if (state.step === 3 && state.objSel !== null) $("objDelete").click();
  }
  if (state.step === 3 && state.objSel !== null && (e.key === "r" || e.key === "R")) rotate(e.shiftKey ? -1 : 1);
});

buildPalette();
setStep(1);
renderHouseList();
