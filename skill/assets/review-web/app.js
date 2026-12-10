"use strict";

const byId = (id) => document.getElementById(id);
const offlinePayload = byId("offline-review");
const ui = Object.fromEntries([
  "project", "mode", "page-name", "metrics", "load-error", "workbench", "blocks",
  "part-search", "parts", "view-title", "view-note", "current-view", "original-view", "compare-view",
  "stage", "original-pane", "original-caption", "original-diagram", "current-caption", "diagram", "canvas-hint", "focus-change", "reset-view", "net-select", "members", "label-select",
  "label-help", "coordinates", "position-x", "position-y", "preview", "comparison",
  "before-label", "after-label", "before", "after", "comparison-note", "apply", "cancel-preview", "undo", "message", "result-pane", "part-move",
  "move-designator", "move-help", "move-axis", "part-position", "preview-part", "offline-download", "label-change",
].map((id) => [id, byId(id)]));
const viewModes = [["current-view", "current"], ["original-view", "original"], ["compare-view", "compare"]];
const images = { current: new Image(), original: new Image() };
const transforms = new Map();
const view = { block: -1, part: "", net: "", label: -1, mode: "current", focusChange: false, draft: null, busy: false };
let data;

function el(tag, text, attrs = {}) {
  const node = document.createElement(tag);
  if (text !== null) node.textContent = text;
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}

async function request(path, fields) {
  const options = fields === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(fields),
  };
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error);
  return body;
}

function inRectangle(x, y, bounds) {
  return x >= bounds[0] && x <= bounds[2] && y >= bounds[1] && y <= bounds[3];
}

function area() {
  return data.blocks[view.block];
}

function networkNames() {
  const partSet = area() ? new Set(area().components) : null;
  return Object.keys(data.nets).filter((name) => !partSet || data.nets[name].some(
    (pin) => partSet.has(pin.split(".")[0]),
  )).sort((a, b) => a.localeCompare(b));
}

function labelOptions() {
  return data.labels.map((label, index) => ({ ...label, index })).filter(
    (label) => label.net === view.net && (!area() || inRectangle(...label.point, area().bounds)),
  );
}

function notice(message = "", error = false) {
  ui.message.hidden = !message;
  ui.message.classList.toggle("error", error);
  ui.message.textContent = message;
  ui["result-pane"].hidden = !message && !view.draft && !data.change;
}

function discardPreview() {
  if (!view.draft) return;
  view.mode = view.draft.previousMode;
  view.focusChange = view.draft.previousFocus;
  view.draft = null;
}

function activateBlock(index) {
  if (view.busy) return;
  discardPreview();
  view.block = index;
  view.focusChange = false;
  if (!area()?.components.includes(view.part)) view.part = "";
  if (view.net && !networkNames().includes(view.net)) view.net = "";
  notice();
  refresh();
}

function selectPart(name) {
  if (view.busy) return;
  discardPreview();
  view.part = name;
  if (area() && !area().components.includes(name)) {
    view.block = data.blocks.findIndex((block) => block.components.includes(name));
    view.focusChange = false;
  }
  const attached = Object.keys(data.nets).filter(
    (net) => data.nets[net].some((pin) => pin.startsWith(name + ".")),
  );
  if (!attached.includes(view.net)) view.net = attached[0] || "";
  notice();
  refresh();
}

function renderBlocks() {
  ui.blocks.replaceChildren();
  for (const [index, block] of [{ title: "全頁原理圖" }, ...data.blocks].entries()) {
    const id = index - 1;
    const button = el("button", block.title, { "aria-pressed": String(view.block === id) });
    if (id >= 0) button.append(el("small", block.components.length + " 個元件"));
    button.addEventListener("click", () => activateBlock(id));
    ui.blocks.append(button);
  }
}

function renderParts() {
  const term = ui["part-search"].value.trim().toLocaleLowerCase();
  const scope = !term && area() ? new Set(area().components) : null;
  const visible = data.components.filter((part) =>
    (!scope || scope.has(part.designator)) &&
    [part.designator, part.name, part.lcsc].some(
      (field) => String(field || "").toLocaleLowerCase().includes(term),
    ),
  );
  ui.parts.replaceChildren();
  for (const part of visible) {
    const item = el("li", null);
    const button = el("button", null, { "aria-pressed": String(view.part === part.designator) });
    button.append(el("strong", part.designator), el("span", [part.name, part.lcsc].filter(Boolean).join(" · ")));
    button.addEventListener("click", () => selectPart(part.designator));
    item.append(button);
    ui.parts.append(item);
  }
  if (!visible.length) ui.parts.append(el("li", "找不到符合的元件", { class: "small" }));
}

function renderInspector(resetPosition = true) {
  const names = networkNames();
  ui["net-select"].replaceChildren(el("option", "選擇網路", { value: "" }));
  for (const name of names) {
    ui["net-select"].append(el("option", name + " · " + data.nets[name].length + " 腳", { value: name }));
  }
  ui["net-select"].value = view.net;
  ui.members.replaceChildren();
  for (const pin of data.nets[view.net] || []) {
    const item = el("li", null);
    const button = el("button", pin, { title: "檢視 " + pin.split(".")[0] });
    button.addEventListener("click", () => selectPart(pin.split(".")[0]));
    item.append(button);
    ui.members.append(item);
  }
  if (offlinePayload) {
    renderComparison();
    return;
  }
  const options = labelOptions();
  if (!options.some((item) => item.index === view.label)) view.label = options[0]?.index ?? -1;
  ui["label-select"].replaceChildren();
  for (const option of options) {
    ui["label-select"].append(el("option", option.net + " " + formatPoint(option.point), { value: option.index }));
  }
  if (!options.length) ui["label-select"].append(el("option", "選擇有網標的網路", { value: "" }));
  ui["label-select"].disabled = !options.length || view.busy;
  ui["label-select"].value = options.length ? view.label : "";
  const label = data.labels[view.label];
  ui["label-help"].textContent = label
    ? "點選原導線上的新位置，或輸入座標。"
    : "選取區塊與網路後，可調整圖中指定的網標。";
  ui.coordinates.hidden = !label;
  ui.preview.hidden = !label;
  ui.preview.disabled = view.busy;
  ui["net-select"].disabled = view.busy;
  ui["position-x"].disabled = view.busy;
  ui["position-y"].disabled = view.busy;
  if (label && resetPosition) {
    ui["position-x"].value = label.point[0];
    ui["position-y"].value = label.point[1];
  }
  renderPartMove(resetPosition);
  renderComparison();
}

function renderPartMove(resetPosition) {
  const part = data.components.find((item) => item.designator === view.part);
  const move = data.movable?.[view.part];
  ui["part-move"].hidden = !part;
  if (!part) return;
  ui["move-designator"].textContent = part.designator;
  ui["move-help"].textContent = move
    ? "沿兩端導線微調，座標範圍 " + move.limits.join(" 至 ") + "，步進 5。"
    : "目前可微調兩端各接一條同軸直線的雙腳元件。";
  ui["part-position"].parentElement.hidden = !move;
  ui["preview-part"].hidden = !move;
  if (!move) return;
  const input = ui["part-position"];
  input.min = move.limits[0];
  input.max = move.limits[1];
  input.disabled = view.busy;
  ui["preview-part"].disabled = view.busy;
  ui["move-axis"].textContent = move.axis === 0 ? "X" : "Y";
  if (resetPosition) input.value = move.axis === 0 ? part.x : part.y;
}

function formatPoint(point) {
  return "(" + point.join(", ") + ")";
}

function renderComparison() {
  const draft = view.draft;
  const change = draft || data.change;
  ui.comparison.hidden = !change;
  ui["result-pane"].hidden = !change && ui.message.hidden;
  ui.apply.hidden = !draft || !data.writeEnabled;
  ui.apply.disabled = view.busy;
  ui["cancel-preview"].hidden = !draft;
  ui["cancel-preview"].disabled = view.busy;
  ui.undo.hidden = Boolean(draft) || !data.undoAvailable;
  ui.undo.disabled = view.busy;
  if (!change) return;
  ui["before-label"].textContent = draft ? "目前位置" : change.undone ? "撤銷前" : "修改前";
  ui["after-label"].textContent = draft ? "預計位置" : change.undone ? "撤銷後" : "修改後";
  ui.before.textContent = formatPoint(change.before);
  ui.after.textContent = formatPoint(change.after);
  const subject = change.part || change.net + " 網標";
  const shared = draft && change.wires?.some(
    (wire) => data.segments.filter((segment) => segment.id === wire.id).length > 1,
  );
  let detail = "預計只修改網標位置";
  if (change.part) detail = shared ? "兩端導線將伸縮，母線接點固定" : "兩端導線將隨位置伸縮";
  if (!draft) {
    const action = change.undone ? "已撤銷" : "已存檔";
    const verified = change.part ? "，網表一致" : "，導線與網表一致";
    detail = action + (change.rendered ? verified : "，預覽暫未更新");
  }
  ui["comparison-note"].textContent = subject + " · " + detail;
}

function refresh(resetPosition = true) {
  renderBlocks();
  renderParts();
  ui["view-title"].textContent = area()?.title || "全頁原理圖";
  ui["view-note"].textContent = area()?.note || "";
  const comparing = view.mode === "compare";
  const previewing = comparing && Boolean(view.draft);
  ui.stage.classList.toggle("is-comparing", comparing);
  ui.stage.classList.toggle("is-draft", previewing);
  ui["original-pane"].hidden = !comparing;
  ui["current-caption"].hidden = !comparing;
  const previousTitle = data.change?.undone ? "撤銷前" : "修改前";
  const leftCaption = previewing ? "目前圖面" : previousTitle;
  const rightCaption = previewing ? "預計位置 · 草稿" : data.change?.undone ? "撤銷後" : "修改後";
  ui["original-view"].textContent = previousTitle;
  ui["original-caption"].textContent = leftCaption;
  ui["original-diagram"].setAttribute("aria-label", leftCaption);
  ui["current-caption"].textContent = rightCaption;
  ui.diagram.setAttribute("aria-label", comparing ? rightCaption : "嘉立創 EDA 原理圖預覽");
  ui["focus-change"].hidden = !comparing;
  ui["focus-change"].disabled = view.busy;
  ui["focus-change"].textContent = view.focusChange ? (area() ? "回到區塊" : "回到全頁") : "放大變更";
  ui["focus-change"].setAttribute("aria-pressed", String(view.focusChange));
  ui["reset-view"].hidden = comparing && view.focusChange && !area();
  ui["compare-view"].hidden = !view.draft && !data.change?.rendered;
  ui["compare-view"].textContent = view.draft ? "預覽並排" : "並排";
  for (const [id, mode] of viewModes) {
    ui[id].setAttribute("aria-pressed", String(view.mode === mode));
    ui[id].disabled = view.busy || (mode === "original" && !data.revision);
  }
  ui["canvas-hint"].classList.toggle("change-hint", comparing);
  const comparisonHint = data.change?.part ? "橘色標出變更" : "橘色圈出網標位置";
  ui["canvas-hint"].textContent = previewing ? "右側橘線和標記為草稿 · 尚未寫回"
    : comparing ? comparisonHint + " · 左右同步檢視"
    : view.mode === "original" ? previousTitle + "的原理圖"
    : view.draft ? "選擇預覽並排可查看草稿"
    : view.net ? "藍線為選取的網路" : "選擇區塊可放大檢視";
  renderInspector(resetPosition);
  paint();
}

function paint() {
  if (!data || ui.workbench.hidden) return;
  const region = data.region;
  const full = [region.minX, region.minY, region.maxX, region.maxY];
  const whole = area()?.bounds || full;
  const comparing = view.mode === "compare";
  const change = comparing ? view.draft || data.change : null;
  const bounds = change && view.focusChange ? changeBounds(full, change) : whole;
  const panels = comparing ? [[ui["original-diagram"], true], [ui.diagram, false]]
    : [[ui.diagram, view.mode === "original"]];
  const boxes = panels.map(([canvas]) => canvas.getBoundingClientRect());
  const availableWidth = Math.min(...boxes.map((box) => box.width)) - 24;
  const availableHeight = Math.min(...boxes.map((box) => box.height)) - 24;
  if (availableWidth <= 0 || availableHeight <= 0) return;
  const scale = Math.min(availableWidth / (bounds[2] - bounds[0]), availableHeight / (bounds[3] - bounds[1]));
  panels.forEach(([canvas, original], i) => paintSheet(canvas, boxes[i], original, full, bounds, scale, change));
}

function changeBounds(whole, change) {
  const points = [change.before, change.after];
  for (const wire of change.wires || []) {
    points.push(wire.before.slice(0, 2), wire.before.slice(2), wire.after.slice(0, 2), wire.after.slice(2));
  }
  const [x, y] = [0, 1].map((axis) => {
    const values = points.map((point) => point[axis]);
    const start = Math.min(...values), end = Math.max(...values);
    const span = Math.min(whole[axis + 2] - whole[axis], Math.max(axis === 0 ? 210 : 145, end - start + 64));
    const low = Math.max(whole[axis], Math.min(whole[axis + 2] - span, (start + end - span) / 2));
    return [low, low + span];
  });
  return [x[0], y[0], x[1], y[1]];
}

function sameLine(left, right) {
  return left.every((value, i) => value === right[i]) ||
    left.every((value, i) => value === right[(i + 2) % 4]);
}

function versionLine(segment, original) {
  if (!original) return segment.line;
  const change = data.change?.wires?.find(
    (wire) => wire.net === segment.net && sameLine(segment.line, wire.after),
  );
  return change?.before || segment.line;
}

function versionPosition(part, original) {
  return original && data.change?.part === part.designator ? data.change.before : [part.x, part.y];
}

function paintSheet(canvas, box, original, full, bounds, scale, change) {
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(box.width * dpr);
  canvas.height = Math.round(box.height * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const width = bounds[2] - bounds[0];
  const height = bounds[3] - bounds[1];
  const left = (box.width - width * scale) / 2;
  const top = (box.height - height * scale) / 2;
  const x = (value) => left + (value - bounds[0]) * scale;
  const y = (value) => top + (bounds[3] - value) * scale;
  const previewing = Boolean(change && view.draft);
  const proposed = previewing && !original;
  const previous = original && !previewing;
  const sheet = { x, y, scale, bounds, left, top, original: previous };
  transforms.set(canvas, sheet);
  ctx.save();
  ctx.beginPath();
  ctx.rect(left, top, width * scale, height * scale);
  ctx.clip();
  ctx.fillStyle = "#fff";
  ctx.fillRect(left, top, width * scale, height * scale);
  const image = images[previous ? "original" : "current"];
  if (image.complete && image.naturalWidth) {
    if (proposed) ctx.globalAlpha = 0.48;
    ctx.drawImage(image, x(full[0]), y(full[3]), (full[2] - full[0]) * scale, (full[3] - full[1]) * scale);
    ctx.globalAlpha = 1;
  }
  if (view.net) {
    const lines = data.segments.filter((segment) => segment.net === view.net);
    drawSegments(ctx, sheet, lines.map((segment) => versionLine(segment, previous)), "#1e75e77a", 4);
  }
  const part = data.components.find((item) => item.designator === view.part);
  if (part && part.designator !== change?.part) {
    const [partX, partY] = versionPosition(part, previous);
    marker(ctx, x(partX), y(partY), 9, "#235db8");
  }
  const label = data.labels[view.label];
  if (change) {
    drawChange(ctx, sheet, change, original ? "before" : "after", proposed);
  } else if (!original && label) {
    marker(ctx, x(label.point[0]), y(label.point[1]), 6, "#235db8");
  }
  ctx.restore();
}

function drawSegments(ctx, { x, y }, lines, color, width) {
  ctx.beginPath();
  for (const [x1, y1, x2, y2] of lines) {
    ctx.moveTo(x(x1), y(y1));
    ctx.lineTo(x(x2), y(y2));
  }
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.stroke();
}

function drawChange(ctx, sheet, change, version, draft = false) {
  const { x, y } = sheet;
  const [cx, cy] = change[version];
  const color = "#c45a12";
  if (draft) {
    ctx.setLineDash([3, 3]);
    drawSegments(ctx, sheet, [[...change.before, ...change.after]], color, 2);
    ctx.setLineDash([]);
  }
  const lines = (change.wires || []).map((wire) => wire[version]);
  drawSegments(ctx, sheet, lines, "#c45a12b8", 4);
  if (change.part && lines.length) {
    const tips = lines.map(([x1, y1, x2, y2]) => Math.hypot(x1 - cx, y1 - cy) < Math.hypot(x2 - cx, y2 - cy)
      ? [x(x1), y(y1)] : [x(x2), y(y2)]);
    const halfW = Math.max(7, ...tips.map(([tip]) => Math.abs(tip - x(cx)) - 5));
    const halfH = Math.max(7, ...tips.map(([, tip]) => Math.abs(tip - y(cy)) - 5));
    ctx.lineWidth = 2;
    ctx.strokeStyle = color;
    if (draft) {
      ctx.fillStyle = "#fff6e6c0";
      ctx.fillRect(x(cx) - halfW, y(cy) - halfH, halfW * 2, halfH * 2);
    }
    ctx.strokeRect(x(cx) - halfW, y(cy) - halfH, halfW * 2, halfH * 2);
  } else {
    marker(ctx, x(cx), y(cy), 8, color);
  }
  if (draft) {
    ctx.fillStyle = "#85440e";
    ctx.font = "bold 12px Consolas, monospace";
    ctx.fillText(change.part || change.net, x(cx) + 12, y(cy) - 10);
  }
}

function marker(ctx, x, y, radius, color) {
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.lineWidth = 1.75;
  ctx.strokeStyle = color;
  ctx.stroke();
}

function candidateForClick(x, y, wire) {
  const candidates = [];
  for (const segment of data.segments) {
    if (segment.id !== wire) continue;
    const [x1, y1, x2, y2] = segment.line;
    if (x1 !== x2 && y1 !== y2) continue;
    const clamp = (value, a, b) => Math.max(Math.min(a, b), Math.min(Math.max(a, b), value));
    const point = [Math.round(clamp(x, x1, x2)), Math.round(clamp(y, y1, y2))];
    candidates.push({ point, distance: Math.hypot(point[0] - x, point[1] - y) });
  }
  return candidates.sort((a, b) => a.distance - b.distance)[0];
}

function preview() {
  const x = ui["position-x"].valueAsNumber;
  const y = ui["position-y"].valueAsNumber;
  return previewChange({ label: view.label, point: [x, y] });
}

function previewPart() {
  const move = data.movable?.[view.part];
  if (!move) return;
  const part = data.components.find((item) => item.designator === view.part);
  const point = [part.x, part.y];
  const value = ui["part-position"].valueAsNumber;
  point[move.axis] = value;
  return previewChange({ part: view.part, point });
}

async function previewChange(change) {
  if (view.busy) return;
  discardPreview();
  notice();
  if (!change.point.every(Number.isInteger)) {
    notice("請輸入整數座標。", true);
    refresh(false);
    return;
  }
  view.busy = true;
  refresh(false);
  try {
    const draft = await request("/api/preview", { ...change, revision: data.revision });
    view.draft = { ...draft, previousMode: view.mode, previousFocus: view.focusChange };
    view.mode = "compare";
    view.focusChange = true;
  } catch (error) {
    notice(error.message, true);
  } finally {
    view.busy = false;
    refresh(false);
  }
}

function openSavedComparison() {
  if (!data.change?.rendered) {
    view.mode = "current";
    view.focusChange = false;
    return;
  }
  const { before, after, label } = data.change;
  view.mode = "compare";
  view.block = data.blocks.findIndex((block) => inRectangle(...before, block.bounds) && inRectangle(...after, block.bounds));
  view.focusChange = Number.isInteger(label);
}

async function saveChange(path, fields, progress, success) {
  if (view.busy) return;
  view.busy = true;
  renderInspector(false);
  notice(progress);
  try {
    data = await request(path, { ...fields, revision: data.revision });
    view.draft = null;
    openSavedComparison();
    images.original.src = "/previous.png?revision=" + data.revision;
    if (data.change.rendered) images.current.src = "/current.png?revision=" + data.revision;
    notice(success);
  } catch (error) {
    notice(error.message, true);
  } finally {
    view.busy = false;
    refresh();
  }
}

function chooseInSheet(event) {
  const sheet = transforms.get(event.currentTarget);
  if (!sheet || view.busy || (view.mode === "compare" && view.draft)) return;
  const { left, top, bounds, scale, original } = sheet;
  const x = (event.offsetX - left) / scale + bounds[0];
  const y = bounds[3] - (event.offsetY - top) / scale;
  if (!inRectangle(x, y, bounds)) return;
  if (view.label >= 0 && !original && view.mode !== "compare") {
    const nearest = candidateForClick(x, y, data.labels[view.label].wire);
    if (nearest && nearest.distance * scale < 10) {
      ui["position-x"].value = nearest.point[0];
      ui["position-y"].value = nearest.point[1];
      preview();
      return;
    }
  }
  const block = data.blocks.findIndex((item) => inRectangle(x, y, item.bounds));
  if (view.block < 0 && block >= 0) {
    activateBlock(block);
    return;
  }
  const part = data.components.find((item) => {
    const [partX, partY] = versionPosition(item, original);
    return Math.hypot(partX - x, partY - y) * scale < 14;
  });
  if (part) selectPart(part.designator);
}
ui.diagram.addEventListener("click", chooseInSheet);
ui["original-diagram"].addEventListener("click", chooseInSheet);

ui["part-search"].addEventListener("input", renderParts);
ui["reset-view"].addEventListener("click", () => activateBlock(-1));
ui["focus-change"].addEventListener("click", () => {
  if (view.busy) return;
  if (!view.draft && !view.focusChange) {
    const changedBlock = data.blocks.findIndex((block) => inRectangle(...data.change.after, block.bounds));
    if (changedBlock !== view.block) activateBlock(changedBlock);
  }
  view.focusChange = !view.focusChange;
  refresh(!view.draft);
});
ui["net-select"].addEventListener("change", () => {
  view.net = ui["net-select"].value;
  view.part = "";
  discardPreview();
  notice();
  refresh();
});
ui["label-select"].addEventListener("change", () => {
  view.label = Number(ui["label-select"].value);
  discardPreview();
  notice();
  refresh();
});
function dropEditedPreview() {
  if (!view.draft) return;
  discardPreview();
  notice();
  refresh(false);
}

for (const id of ["position-x", "position-y"]) {
  ui[id].addEventListener("input", dropEditedPreview);
  ui[id].addEventListener("keydown", (event) => {
    if (event.key === "Enter") preview();
  });
}
ui["part-position"].addEventListener("input", dropEditedPreview);
ui["part-position"].addEventListener("keydown", (event) => {
  if (event.key === "Enter") previewPart();
});
ui["preview-part"].addEventListener("click", previewPart);
ui.preview.addEventListener("click", preview);
ui.apply.addEventListener("click", () => {
  const draft = view.draft;
  if (!draft) return;
  saveChange("/api/apply", {
    ...(draft.part ? { part: draft.part } : { label: draft.label }), point: draft.after,
  }, "正在儲存工程並重開核對網表…", "已存入原工程，重開後網表一致。");
});
ui["cancel-preview"].addEventListener("click", () => {
  discardPreview();
  notice();
  refresh();
});
ui.undo.addEventListener("click", () => {
  if (!data.undoAvailable) return;
  saveChange("/api/undo", {}, "正在回復上一次改圖並重開核對網表…", "已撤銷上一次改圖，重開後網表一致。");
});
for (const [id, mode] of viewModes) {
  ui[id].addEventListener("click", () => {
    if (view.busy) return;
    view.mode = mode;
    refresh(!view.draft);
  });
}

async function start() {
  try {
    const saved = offlinePayload ? JSON.parse(offlinePayload.textContent) : null;
    data = saved ? saved.state : await request("/api/state");
    if (data.revision) openSavedComparison();
    ui.project.textContent = data.project;
    ui.project.title = data.project;
    ui.mode.textContent = saved ? "離線 · 檢視" : data.writeEnabled ? "本機 · 可寫回" : "本機 · 審查";
    ui["offline-download"].hidden = Boolean(saved);
    ui["label-change"].hidden = Boolean(saved);
    ui["page-name"].textContent = data.page ? "圖頁 " + data.page : "原理圖";
    const metrics = [
      ["元件", data.components.length],
      ["網路", Object.keys(data.nets).length],
      ["已接腳位", Object.values(data.nets).reduce((sum, pins) => sum + pins.length, 0)],
    ];
    for (const [label, count] of metrics) {
      const item = el("div", null);
      item.append(el("dt", label), el("dd", String(count)));
      ui.metrics.append(item);
    }
    ui.workbench.hidden = false;
    images.current.addEventListener("load", paint);
    images.original.addEventListener("load", paint);
    images.current.src = saved ? saved.currentImage : "/current.png?revision=" + data.revision;
    images.original.src = saved ? saved.previousImage : "/previous.png?revision=" + data.revision;
    new ResizeObserver(paint).observe(ui.stage);
    refresh();
  } catch (error) {
    ui["load-error"].hidden = false;
    ui["load-error"].textContent = "無法載入原理圖資料。 " + error.message;
  }
}

start();
