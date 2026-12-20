function getSessionToken() {
  const meta = document.querySelector('meta[name="katopsis-token"]');
  return meta ? meta.getAttribute("content") || "" : "";
}

function apiHeaders(isJson = false) {
  const headers = { "X-Katopsis-Token": getSessionToken() };
  if (isJson) headers["Content-Type"] = "application/json";
  return headers;
}

const LEGACY_RECENT_KEY = "katopsis_recent_paths";
const LEGACY_LANG_KEY = "katopsis_lang";

const state = {
  markdown: "",
  jsonText: "",
  data: null,
  scannedPath: "",
  scanSeq: 0,
  scanController: null,
  locales: {},
  lang: "en",
  savedLang: "",
  recentPaths: [],
  userLocalesDir: "",
  appWindow: false,
  hook: { is_git_repo: false, installed: false, hook_path: "" },
  selectedNode: "",
};

const $ = (id) => document.getElementById(id);

function t(key, vars = {}) {
  const pack = state.locales[state.lang] || state.locales.en || {};
  const fallback = state.locales.en || {};
  let text = pack[key] ?? fallback[key] ?? key;
  for (const [k, v] of Object.entries(vars)) {
    text = text.replaceAll(`{${k}}`, String(v));
  }
  return text;
}

function applyTranslations() {
  document.documentElement.lang = state.lang;
  document.title = t("page_title");

  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.getAttribute("data-i18n");
    if (!key) return;
    if (el.id === "md-output" && state.markdown) return;
    el.textContent = t(key);
  });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
    const key = el.getAttribute("data-i18n-placeholder");
    if (key) el.setAttribute("placeholder", t(key));
  });
  document.querySelectorAll("[data-i18n-title]").forEach((el) => {
    const key = el.getAttribute("data-i18n-title");
    if (key) el.setAttribute("title", t(key));
  });

  renderRecentPaths();
  if (state.data) {
    renderChips(
      "lang-list",
      (state.data.stack.languages || []).slice(0, 6).map(([l, , p]) => `${l} ${p}%`)
    );
    renderChips("fw-list", state.data.stack.frameworks);
    renderChips("inst-list", state.data.stack.instruction_files);
    renderArchitecture(state.data);
    renderSymbols($("symbol-filter").value);
    renderHookStatus();
  }
}

function setStatus(msg, kind = "") {
  const el = $("status-msg");
  el.textContent = msg;
  el.title = msg;
  el.className = "status" + (kind ? ` ${kind}` : "");
}

async function persistState(patch) {
  try {
    const res = await fetch("/api/state", {
      method: "POST",
      headers: apiHeaders(true),
      body: JSON.stringify(patch),
    });
    if (res.ok) {
      const data = await res.json();
      if (Array.isArray(data.recent_paths)) {
        state.recentPaths = data.recent_paths;
      }
      if (typeof data.lang === "string") {
        state.savedLang = data.lang;
      }
    }
  } catch {
    // Ignore transient local server errors
  }
}

async function migrateLegacyLocalStorage() {
  let legacyLang = "";
  let legacyRecents = [];
  try {
    legacyLang = localStorage.getItem(LEGACY_LANG_KEY) || "";
    const raw = localStorage.getItem(LEGACY_RECENT_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    if (Array.isArray(parsed)) {
      legacyRecents = parsed.filter((p) => typeof p === "string" && p.trim());
    }
  } catch {
    return;
  }

  const patch = {};
  if (!state.savedLang && legacyLang) {
    patch.lang = legacyLang;
    state.savedLang = legacyLang;
  }
  if (!state.recentPaths.length && legacyRecents.length) {
    patch.recent_paths = legacyRecents.slice(0, 5);
    state.recentPaths = patch.recent_paths;
  }

  if (Object.keys(patch).length) {
    await persistState(patch);
  }

  try {
    localStorage.removeItem(LEGACY_LANG_KEY);
    localStorage.removeItem(LEGACY_RECENT_KEY);
  } catch {
    // Ignore storage cleanup errors
  }
}

function getRecentPaths() {
  return Array.isArray(state.recentPaths) ? state.recentPaths : [];
}

function setRecentPaths(list, persist = true) {
  state.recentPaths = Array.isArray(list) ? list.slice(0, 5) : [];
  renderRecentPaths();
  if (persist) {
    persistState({ recent_paths: state.recentPaths });
  }
}

function saveRecentPath(path) {
  if (!path) return;
  const list = [path, ...getRecentPaths().filter((p) => p !== path)].slice(0, 5);
  setRecentPaths(list, false);
}

function removeRecentPath(path) {
  setRecentPaths(getRecentPaths().filter((p) => p !== path), true);
}

function renderRecentPaths() {
  const wrap = $("recent-wrap");
  const container = $("recent-list");
  const paths = getRecentPaths();
  container.innerHTML = "";
  if (!paths.length) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;
  for (const p of paths) {
    const chip = document.createElement("span");
    chip.className = "chip recent-chip";

    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "recent-open";
    const parts = p.replace(/\\/g, "/").split("/").filter(Boolean);
    openBtn.textContent = parts[parts.length - 1] || p;
    openBtn.title = p;
    openBtn.addEventListener("click", () => {
      $("path-input").value = p;
      runScan();
    });

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "recent-remove";
    removeBtn.textContent = "×";
    removeBtn.title = t("btn_remove_recent");
    removeBtn.setAttribute("aria-label", t("btn_remove_recent"));
    removeBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      removeRecentPath(p);
    });

    chip.appendChild(openBtn);
    chip.appendChild(removeBtn);
    container.appendChild(chip);
  }
}

function syncPresetButtons(budget) {
  document.querySelectorAll(".preset").forEach((btn) => {
    btn.classList.toggle("active", Number(btn.dataset.budget) === Number(budget));
  });
}

function renderChips(containerId, items) {
  const el = $(containerId);
  el.innerHTML = "";
  if (!items || items.length === 0) {
    const span = document.createElement("span");
    span.className = "muted";
    span.textContent = t("none_detected");
    el.appendChild(span);
    return;
  }
  for (const text of items) {
    const span = document.createElement("span");
    span.className = "chip";
    span.textContent = text;
    el.appendChild(span);
  }
}

function appendTextRow(tbody, cells) {
  const tr = document.createElement("tr");
  for (const value of cells) {
    const td = document.createElement("td");
    td.textContent = String(value);
    tr.appendChild(td);
  }
  tbody.appendChild(tr);
}

function renderArchitecture(data) {
  const hubsBody = $("hubs-tbody");
  hubsBody.innerHTML = "";
  const byPath = new Map(data.files.map((f) => [f.rel_path, f]));

  for (const path of data.hub_files || []) {
    const rec = byPath.get(path);
    if (!rec) continue;
    appendTextRow(hubsBody, [rec.rel_path, rec.in_degree, rec.out_degree, rec.centrality]);
    const tr = hubsBody.lastElementChild;
    if (tr) {
      tr.className = "clickable-row";
      tr.title = t("graph_hint");
      tr.addEventListener("click", () => selectGraphNode(rec.rel_path));
    }
  }
  if (!hubsBody.children.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 4;
    td.className = "muted";
    td.textContent = t("no_hubs");
    tr.appendChild(td);
    hubsBody.appendChild(tr);
  }

  const layersBody = $("layers-tbody");
  layersBody.innerHTML = "";
  for (const [src, dst, count] of data.layer_edges || []) {
    appendTextRow(layersBody, [src, dst, count]);
  }
  if (!layersBody.children.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 3;
    td.className = "muted";
    td.textContent = t("no_layers");
    tr.appendChild(td);
    layersBody.appendChild(tr);
  }

  renderHealth(data.health || {});
  renderDependencyGraph(data);
}

const SVG_NS = "http://www.w3.org/2000/svg";

function _svgEl(tag, attrs = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  return el;
}

function _computeBlastSets(rootNode, edges) {
  const outMap = new Map();
  const inMap = new Map();
  for (const [src, dst] of edges || []) {
    if (src === dst) continue;
    if (!outMap.has(src)) outMap.set(src, new Set());
    outMap.get(src).add(dst);
    if (!inMap.has(dst)) inMap.set(dst, new Set());
    inMap.get(dst).add(src);
  }
  const bfs = (adj) => {
    const visited = new Set([rootNode]);
    const queue = [rootNode];
    const reached = new Set();
    while (queue.length) {
      const cur = queue.shift();
      for (const nxt of adj.get(cur) || []) {
        if (!visited.has(nxt)) {
          visited.add(nxt);
          reached.add(nxt);
          queue.push(nxt);
        }
      }
    }
    return reached;
  };
  return { upstream: bfs(inMap), downstream: bfs(outMap) };
}

function _shortNodeLabel(relPath) {
  const parts = relPath.split("/");
  if (parts.length <= 2) return relPath;
  return `${parts[parts.length - 2]}/${parts[parts.length - 1]}`;
}

function renderBlastBox(data) {
  const box = $("blast-box");
  const focusBtn = $("graph-focus-btn");
  if (!box || !focusBtn) return;

  const sel = state.selectedNode;
  if (!sel || !data) {
    box.hidden = true;
    box.innerHTML = "";
    focusBtn.disabled = true;
    return;
  }

  focusBtn.disabled = false;
  const { upstream, downstream } = _computeBlastSets(sel, data.dependency_edges || []);
  box.innerHTML = "";
  box.hidden = false;

  const makeRow = (labelText, labelCls, items, emptyText) => {
    const row = document.createElement("div");
    row.className = "blast-row";
    const lbl = document.createElement("span");
    lbl.className = `blast-label ${labelCls}`;
    lbl.textContent = labelText;
    row.appendChild(lbl);
    if (!items.length) {
      const span = document.createElement("span");
      span.className = "muted";
      span.textContent = emptyText;
      row.appendChild(span);
      return row;
    }
    for (const p of items.slice(0, 12)) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip clickable";
      chip.textContent = _shortNodeLabel(p);
      chip.title = p;
      chip.addEventListener("click", () => selectGraphNode(p));
      row.appendChild(chip);
    }
    if (items.length > 12) {
      const more = document.createElement("span");
      more.className = "muted";
      more.textContent = `+${items.length - 12}`;
      row.appendChild(more);
    }
    return row;
  };

  const titleRow = document.createElement("div");
  titleRow.className = "blast-row";
  const strong = document.createElement("strong");
  strong.style.fontFamily = "var(--mono)";
  strong.textContent = sel;
  titleRow.appendChild(strong);
  box.appendChild(titleRow);

  box.appendChild(
    makeRow(
      `${t("legend_upstream")} (${upstream.size}):`,
      "up",
      [...upstream].sort(),
      t("none_detected")
    )
  );
  box.appendChild(
    makeRow(
      `${t("legend_downstream")} (${downstream.size}):`,
      "down",
      [...downstream].sort(),
      t("none_detected")
    )
  );
}

function selectGraphNode(nodePath) {
  state.selectedNode = state.selectedNode === nodePath ? "" : nodePath;
  if (state.data) {
    renderDependencyGraph(state.data);
  }
}

function renderDependencyGraph(data) {
  const wrap = $("graph-wrap");
  const svg = $("dep-graph");
  if (!wrap || !svg) return;
  svg.innerHTML = "";

  const oldEmpty = wrap.querySelector(".graph-empty");
  if (oldEmpty) oldEmpty.remove();

  const edgesAll = (data && Array.isArray(data.dependency_edges)) ? data.dependency_edges : [];
  const byPath = new Map(((data && data.files) || []).map((f) => [f.rel_path, f]));

  const prodEdges = edgesAll.filter(([src, dst]) => {
    const sf = byPath.get(src);
    const df = byPath.get(dst);
    return src !== dst && sf && df && !sf.is_test && !df.is_test;
  });

  if (!prodEdges.length) {
    svg.style.display = "none";
    const p = document.createElement("p");
    p.className = "graph-empty";
    p.textContent = t("graph_empty");
    wrap.appendChild(p);
    renderBlastBox(null);
    return;
  }
  svg.style.display = "block";

  const involved = new Set();
  for (const [src, dst] of prodEdges) {
    involved.add(src);
    involved.add(dst);
  }

  // Pick top 24 nodes by centrality + connectivity, always keeping selectedNode if present
  const sortedNodes = [...involved].sort((a, b) => {
    const fa = byPath.get(a);
    const fb = byPath.get(b);
    return (fb ? fb.centrality : 0) - (fa ? fa.centrality : 0) || a.localeCompare(b);
  });
  const keepSet = new Set(sortedNodes.slice(0, 24));
  if (state.selectedNode && involved.has(state.selectedNode)) {
    keepSet.add(state.selectedNode);
  }

  const edges = prodEdges.filter(([s, d]) => keepSet.has(s) && keepSet.has(d));
  const nodeIds = [...keepSet].sort();

  // Assign deterministic architectural columns (0 = callers/entrypoints, 3 = core hubs)
  const cols = [[], [], [], []];
  for (const id of nodeIds) {
    const rec = byPath.get(id);
    const inD = rec ? rec.in_degree : 0;
    const outD = rec ? rec.out_degree : 0;
    let col = 1;
    if (rec && (rec.is_entrypoint || rec.routes.length > 0)) {
      col = 0;
    } else if (inD === 0 && outD > 0) {
      col = 0;
    } else if (outD === 0 && inD > 0) {
      col = 3;
    } else if (inD > outD) {
      col = 2;
    }
    cols[col].push(id);
  }

  const nonEmptyCols = cols.filter((c) => c.length > 0);
  for (const c of nonEmptyCols) {
    c.sort((a, b) => {
      const fa = byPath.get(a);
      const fb = byPath.get(b);
      return (fb ? fb.centrality : 0) - (fa ? fa.centrality : 0) || a.localeCompare(b);
    });
  }

  const maxRows = Math.max(...nonEmptyCols.map((c) => c.length), 1);
  const nodeW = 166;
  const nodeH = 30;
  const colGap = 54;
  const rowGap = 14;
  const padX = 22;
  const padY = 22;

  const width = padX * 2 + nonEmptyCols.length * nodeW + Math.max(0, nonEmptyCols.length - 1) * colGap;
  const height = Math.max(180, padY * 2 + maxRows * nodeH + Math.max(0, maxRows - 1) * rowGap);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("width", String(width));
  svg.setAttribute("height", String(height));

  const defs = _svgEl("defs");
  const makeMarker = (id, color) => {
    const marker = _svgEl("marker", {
      id,
      viewBox: "0 0 10 10",
      refX: "9",
      refY: "5",
      markerWidth: "6",
      markerHeight: "6",
      orient: "auto-start-reverse",
    });
    marker.appendChild(_svgEl("path", { d: "M 0 1 L 10 5 L 0 9 z", fill: color }));
    return marker;
  };
  defs.appendChild(makeMarker("arrow-default", "#586069"));
  defs.appendChild(makeMarker("arrow-up", "#d29922"));
  defs.appendChild(makeMarker("arrow-down", "#22d3ee"));
  svg.appendChild(defs);

  const pos = new Map();
  nonEmptyCols.forEach((colNodes, ci) => {
    const colHeight = colNodes.length * nodeH + Math.max(0, colNodes.length - 1) * rowGap;
    const startY = (height - colHeight) / 2;
    const x = padX + ci * (nodeW + colGap);
    colNodes.forEach((id, ri) => {
      pos.set(id, { x, y: startY + ri * (nodeH + rowGap) });
    });
  });

  const sel = state.selectedNode && keepSet.has(state.selectedNode) ? state.selectedNode : "";
  const blast = sel ? _computeBlastSets(sel, prodEdges) : { upstream: new Set(), downstream: new Set() };

  const edgeLayer = _svgEl("g");
  for (const [src, dst] of edges) {
    const p1 = pos.get(src);
    const p2 = pos.get(dst);
    if (!p1 || !p2) continue;
    const sameCol = Math.abs(p1.x - p2.x) < 2;
    let d;
    if (sameCol) {
      const x = p1.x + nodeW;
      const y1 = p1.y + nodeH / 2;
      const y2 = p2.y + nodeH / 2;
      const bend = 34;
      d = `M ${x} ${y1} C ${x + bend} ${y1}, ${x + bend} ${y2}, ${x} ${y2}`;
    } else if (p1.x < p2.x) {
      const x1 = p1.x + nodeW;
      const y1 = p1.y + nodeH / 2;
      const x2 = p2.x;
      const y2 = p2.y + nodeH / 2;
      const mid = (x1 + x2) / 2;
      d = `M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`;
    } else {
      const x1 = p1.x;
      const y1 = p1.y + nodeH / 2;
      const x2 = p2.x + nodeW;
      const y2 = p2.y + nodeH / 2;
      const mid = (x1 + x2) / 2;
      d = `M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`;
    }

    let cls = "graph-edge";
    let marker = "url(#arrow-default)";
    if (sel) {
      const isUpEdge = (dst === sel || blast.upstream.has(dst)) && blast.upstream.has(src);
      const isDownEdge = (src === sel || blast.downstream.has(src)) && blast.downstream.has(dst);
      if (isUpEdge) {
        cls += " up";
        marker = "url(#arrow-up)";
      } else if (isDownEdge) {
        cls += " down";
        marker = "url(#arrow-down)";
      } else {
        cls += " dim";
      }
    }
    edgeLayer.appendChild(_svgEl("path", { d, class: cls, "marker-end": marker }));
  }
  svg.appendChild(edgeLayer);

  const nodeLayer = _svgEl("g");
  for (const id of nodeIds) {
    const p = pos.get(id);
    if (!p) continue;
    let cls = "graph-node";
    if (sel) {
      if (id === sel) cls += " selected";
      else if (blast.upstream.has(id)) cls += " up";
      else if (blast.downstream.has(id)) cls += " down";
      else cls += " dim";
    }
    const g = _svgEl("g", { class: cls, transform: `translate(${p.x}, ${p.y})` });
    const title = _svgEl("title");
    const rec = byPath.get(id);
    title.textContent = rec
      ? `${id} (${rec.in_degree} in / ${rec.out_degree} out, score ${rec.centrality})`
      : id;
    g.appendChild(title);
    g.appendChild(_svgEl("rect", { width: nodeW, height: nodeH }));
    const label = _svgEl("text", { x: nodeW / 2, y: nodeH / 2 + 4, "text-anchor": "middle" });
    const short = _shortNodeLabel(id);
    label.textContent = short.length > 22 ? "…" + short.slice(-21) : short;
    g.appendChild(label);
    g.addEventListener("click", () => selectGraphNode(id));
    nodeLayer.appendChild(g);
  }
  svg.appendChild(nodeLayer);

  renderBlastBox(data);
}

function renderHookStatus() {
  const badge = $("hook-badge");
  const btn = $("hook-toggle-btn");
  if (!badge || !btn) return;
  const h = state.hook || { is_git_repo: false, installed: false };
  if (!h.is_git_repo) {
    badge.className = "hook-badge disabled";
    badge.textContent = t("hook_not_git");
    btn.disabled = true;
    btn.textContent = t("btn_hook_install");
    return;
  }
  btn.disabled = false;
  if (h.installed) {
    badge.className = "hook-badge active";
    badge.textContent = t("hook_active");
    btn.textContent = t("btn_hook_remove");
  } else {
    badge.className = "hook-badge inactive";
    badge.textContent = t("hook_inactive");
    btn.textContent = t("btn_hook_install");
  }
}

function _appendHealthGroup(container, title, items) {
  if (!items || !items.length) return;
  const group = document.createElement("div");
  group.className = "health-group";
  const label = document.createElement("div");
  label.className = "health-label";
  label.textContent = title;
  const ul = document.createElement("ul");
  ul.className = "health-list";
  for (const text of items) {
    const li = document.createElement("li");
    li.textContent = text;
    ul.appendChild(li);
  }
  group.appendChild(label);
  group.appendChild(ul);
  container.appendChild(group);
}

function renderHealth(health) {
  const body = $("health-body");
  if (!body) return;
  body.innerHTML = "";
  const cycles = Array.isArray(health.cycles) ? health.cycles : [];
  const gods = Array.isArray(health.god_files) ? health.god_files : [];
  const orphans = Array.isArray(health.orphan_files) ? health.orphan_files : [];

  if (!cycles.length && !gods.length && !orphans.length) {
    const p = document.createElement("p");
    p.className = "health-ok";
    p.textContent = t("health_clean");
    body.appendChild(p);
    return;
  }

  _appendHealthGroup(
    body,
    t("health_cycles"),
    cycles.map((c) => c.join(" -> "))
  );
  _appendHealthGroup(
    body,
    t("health_god_files"),
    gods.map(([path, loc, inDeg, outDeg]) => `${path} (${loc.toLocaleString()} LOC, ${inDeg} in / ${outDeg} out)`)
  );
  _appendHealthGroup(body, t("health_orphans"), orphans);
}

function renderSymbols(filter = "") {
  const container = $("symbols-list");
  const routesBox = $("routes-box");
  const routesList = $("routes-list");
  const modelsBox = $("models-box");
  const modelsList = $("models-list");
  container.innerHTML = "";
  routesList.innerHTML = "";
  if (modelsList) modelsList.innerHTML = "";

  if (!state.data) return;
  const q = filter.trim().toLowerCase();

  const routes = (state.data.routes || []).filter(
    (r) => !q || `${r.method} ${r.path} ${r.file} ${r.handler}`.toLowerCase().includes(q)
  );
  if (routes.length) {
    routesBox.hidden = false;
    for (const r of routes) {
      const div = document.createElement("div");
      div.className = "sym-items";
      const suffix = r.handler && r.handler !== r.method ? ` (${r.handler})` : "";
      div.textContent = `${r.method} ${r.path}  ->  ${r.file}:${r.line}${suffix}`;
      routesList.appendChild(div);
    }
  } else {
    routesBox.hidden = true;
  }

  if (modelsBox && modelsList) {
    const models = (state.data.data_models || []).filter(
      (m) =>
        !q ||
        `${m.kind} ${m.name} ${m.file} ${(m.fields || []).join(" ")}`.toLowerCase().includes(q)
    );
    if (models.length) {
      modelsBox.hidden = false;
      for (const m of models) {
        const div = document.createElement("div");
        div.className = "sym-items";
        const fStr = m.fields && m.fields.length ? `: ${m.fields.join(", ")}` : "";
        div.textContent = `[${m.kind}] ${m.name}  (${m.file}:${m.line})${fStr}`;
        modelsList.appendChild(div);
      }
    } else {
      modelsBox.hidden = true;
    }
  }

  const files = [...state.data.files]
    .filter((f) => f.symbols && f.symbols.length > 0)
    .sort((a, b) => b.centrality - a.centrality || a.rel_path.localeCompare(b.rel_path));

  for (const f of files) {
    const matchingSyms = f.symbols.filter(
      (s) => !q || f.rel_path.toLowerCase().includes(q) || s.signature.toLowerCase().includes(q)
    );
    if (!matchingSyms.length) continue;

    const card = document.createElement("div");
    card.className = "sym-file";

    const header = document.createElement("div");
    header.className = "sym-header";
    const strong = document.createElement("strong");
    strong.textContent = f.rel_path;
    const meta = document.createElement("span");
    meta.className = "muted";
    meta.textContent = `${f.language} · ${f.loc} ${t("sym_lines")} · ${t("sym_importance")} ${f.centrality}`;
    header.appendChild(strong);
    header.appendChild(meta);
    card.appendChild(header);

    const list = document.createElement("div");
    list.className = "sym-items";
    for (const s of matchingSyms.slice(0, 25)) {
      const row = document.createElement("div");
      row.textContent = `L${s.line}: ${s.signature}`;
      list.appendChild(row);
    }
    card.appendChild(list);
    container.appendChild(card);
  }
}

async function runScan() {
  const path = $("path-input").value.trim();
  if (!path) {
    setStatus(t("status_enter_folder"), "err");
    return;
  }
  if (state.scanController) {
    state.scanController.abort();
  }
  const seq = ++state.scanSeq;
  const controller = new AbortController();
  state.scanController = controller;

  $("scan-btn").disabled = true;
  setStatus(t("status_scanning", { path }));

  try {
    const budget = Number($("budget-input").value);
    const res = await fetch("/api/scan", {
      method: "POST",
      headers: apiHeaders(true),
      signal: controller.signal,
      body: JSON.stringify({
        path,
        budget,
        ignores: $("ignores-input").value,
        include_git: $("git-input").checked,
        lang: state.lang,
        focus: $("focus-input") ? $("focus-input").value.trim() : "",
      }),
    });
    const payload = await res.json();
    if (seq !== state.scanSeq) return;
    if (!res.ok || !payload.ok) {
      throw new Error(payload.error || t("status_scan_failed"));
    }

    state.markdown = payload.markdown;
    state.jsonText = payload.json_text;
    state.data = payload.data;
    state.scannedPath = state.data.root_path || path;
    state.hook = payload.hook || { is_git_repo: false, installed: false, hook_path: "" };
    state.selectedNode = "";

    if (Array.isArray(payload.recent_paths)) {
      setRecentPaths(payload.recent_paths, false);
    } else {
      saveRecentPath(state.data.root_path || path);
    }

    $("md-output").textContent = state.markdown;
    $("json-output").textContent = state.jsonText;
    $("prompt-btn").disabled = false;
    $("copy-btn").disabled = false;
    $("save-btn").disabled = false;

    $("summary-panel").hidden = false;
    $("kpi-files").textContent = state.data.total_files.toLocaleString();
    $("kpi-loc").textContent = state.data.total_loc.toLocaleString();
    $("kpi-tier").textContent = state.data.detail_tier;
    $("kpi-tokens").textContent = `~${payload.estimated_tokens.toLocaleString()} tok`;

    const pct = Math.min(100, Math.round((payload.estimated_tokens / Math.max(1, budget)) * 100));
    $("meter-pct").textContent = `${pct}%`;
    const fill = $("meter-fill");
    fill.style.width = `${pct}%`;
    fill.classList.toggle("warn", pct >= 90);

    renderChips(
      "lang-list",
      (state.data.stack.languages || []).slice(0, 6).map(([l, , p]) => `${l} ${p}%`)
    );
    renderChips("fw-list", state.data.stack.frameworks);
    renderChips("inst-list", state.data.stack.instruction_files);
    renderArchitecture(state.data);
    renderSymbols($("symbol-filter").value);
    renderHookStatus();

    setStatus(t("status_ready", { count: state.data.total_files.toLocaleString() }), "ok");
  } catch (err) {
    if (err.name === "AbortError" || seq !== state.scanSeq) return;
    setStatus(err.message, "err");
  } finally {
    if (seq === state.scanSeq) {
      state.scanController = null;
      $("scan-btn").disabled = false;
    }
  }
}

async function initLocales() {
  try {
    const res = await fetch("/api/locales", { headers: apiHeaders() });
    const data = await res.json();
    if (data.ok && data.locales) {
      state.locales = data.locales;
      state.userLocalesDir = data.user_locales_dir || "";
    }
  } catch {
    state.locales = {};
  }

  const select = $("lang-select");
  select.innerHTML = "";
  const codes = Object.keys(state.locales).sort((a, b) => {
    if (a === "en") return -1;
    if (b === "en") return 1;
    return a.localeCompare(b);
  });

  for (const code of codes) {
    const meta = state.locales[code]._meta || { code, name: code.toUpperCase() };
    const opt = document.createElement("option");
    opt.value = code;
    opt.textContent = meta.name;
    select.appendChild(opt);
  }

  const savedLang = state.savedLang || "";

  const browserLang = (navigator.language || "en").split("-")[0].toLowerCase();
  if (savedLang && state.locales[savedLang]) {
    state.lang = savedLang;
  } else if (state.locales[browserLang]) {
    state.lang = browserLang;
  } else {
    state.lang = "en";
  }

  select.value = state.lang;
  if ($("locales-dir-box")) {
    $("locales-dir-box").textContent = state.userLocalesDir || "~/.katopsis/locales";
  }
  applyTranslations();
}

async function init() {
  let info;
  try {
    const infoRes = await fetch("/api/info", { headers: apiHeaders() });
    if (!infoRes.ok) {
      throw new Error(`Server returned HTTP ${infoRes.status}`);
    }
    info = await infoRes.json();
  } catch (err) {
    setStatus(err.message || "Failed to initialize UI", "err");
    return;
  }
  $("version-badge").textContent = `v${info.version}`;
  state.appWindow = Boolean(info.app_window);
  state.savedLang = info.lang || "";
  state.recentPaths = Array.isArray(info.recent_paths) ? info.recent_paths : [];

  await migrateLegacyLocalStorage();

  const startPath = info.initial_path || info.last_project || "";
  $("path-input").value = startPath;

  await initLocales();

  if (state.appWindow) {
    const availW = (window.screen && window.screen.availWidth) || 1440;
    const availH = (window.screen && window.screen.availHeight) || 900;
    const targetW = Math.min(Number(info.window_width) || 1280, Math.max(760, availW - 40));
    const targetH = Math.min(Number(info.window_height) || 820, Math.max(580, availH - 40));
    try {
      window.resizeTo(targetW, targetH);
    } catch {
      // Ignore if host window manager disallows programmatic resize
    }

    let resizeTimer = null;
    let trackingEnabled = false;
    setTimeout(() => {
      trackingEnabled = true;
    }, 600);

    const captureSize = () => {
      const w = Math.round(window.outerWidth || 0);
      const h = Math.round(window.outerHeight || 0);
      if (w >= 600 && h >= 450) {
        return { window_width: w, window_height: h };
      }
      return null;
    };

    window.addEventListener("resize", () => {
      if (!trackingEnabled) return;
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        const size = captureSize();
        if (size) persistState(size);
      }, 350);
    });

    window.addEventListener("pagehide", () => {
      const size = captureSize();
      if (size) {
        fetch("/api/state", {
          method: "POST",
          headers: apiHeaders(true),
          body: JSON.stringify(size),
          keepalive: true,
        }).catch(() => {});
      }
      fetch("/api/shutdown", {
        method: "POST",
        headers: apiHeaders(true),
        body: "{}",
        keepalive: true,
      }).catch(() => {});
    });
  }

  $("lang-select").addEventListener("change", async (e) => {
    state.lang = e.target.value;
    state.savedLang = state.lang;
    await persistState({ lang: state.lang });
    applyTranslations();
    if (state.data) runScan();
  });

  $("recent-clear-btn").addEventListener("click", () => {
    setRecentPaths([]);
  });

  $("download-locale-btn").addEventListener("click", () => {
    const enPack = state.locales.en || {};
    const blob = new Blob([JSON.stringify(enPack, null, 2) + "\n"], {
      type: "application/json;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "en.json";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    setStatus(t("status_downloaded_template"), "ok");
  });

  $("budget-input").addEventListener("input", (e) => {
    const val = Number(e.target.value);
    $("budget-val").textContent = val.toLocaleString();
    syncPresetButtons(val);
  });

  document.querySelectorAll(".preset").forEach((btn) => {
    btn.addEventListener("click", () => {
      const val = Number(btn.dataset.budget);
      $("budget-input").value = String(val);
      $("budget-val").textContent = val.toLocaleString();
      syncPresetButtons(val);
      if (state.data) runScan();
    });
  });

  $("browse-btn").addEventListener("click", async () => {
    try {
      const res = await fetch("/api/pick-folder", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({ current_path: $("path-input").value }),
      });
      if (!res.ok) throw new Error(t("status_scan_failed"));
      const data = await res.json();
      if (data.path) {
        $("path-input").value = data.path;
        runScan();
      }
    } catch (err) {
      setStatus(err.message || t("status_scan_failed"), "err");
    }
  });

  $("scan-btn").addEventListener("click", runScan);

  if ($("focus-input")) {
    $("focus-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        runScan();
      }
    });
  }

  if ($("graph-reset-btn")) {
    $("graph-reset-btn").addEventListener("click", () => {
      state.selectedNode = "";
      if (state.data) renderDependencyGraph(state.data);
    });
  }

  if ($("graph-focus-btn")) {
    $("graph-focus-btn").addEventListener("click", () => {
      if (!state.selectedNode) return;
      $("focus-input").value = state.selectedNode;
      runScan();
    });
  }

  $("update-btn").addEventListener("click", async () => {
    const btn = $("update-btn");
    const link = $("update-link");
    btn.disabled = true;
    setStatus(t("status_checking_updates"));
    try {
      const res = await fetch("/api/check-update", { headers: apiHeaders() });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || t("status_update_failed"));
      }
      if (data.update_available) {
        const safeUrl =
          typeof data.release_url === "string" && data.release_url.startsWith("https://")
            ? data.release_url
            : "";
        if (safeUrl) {
          link.href = safeUrl;
          link.textContent = `v${data.latest_version}`;
          link.hidden = false;
        } else {
          link.hidden = true;
        }
        setStatus(
          t("status_update_available", {
            current: data.current_version,
            latest: data.latest_version,
          }),
          "ok"
        );
      } else {
        link.hidden = true;
        setStatus(t("status_up_to_date", { current: data.current_version }), "ok");
      }
    } catch (err) {
      setStatus(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("prompt-btn").addEventListener("click", async () => {
    try {
      const promptText = t("ai_prompt_prefix") + "\n\n" + state.markdown;
      await navigator.clipboard.writeText(promptText);
      setStatus(t("status_copied_prompt"), "ok");
    } catch (err) {
      setStatus(err.message || "Clipboard write failed", "err");
    }
  });

  $("copy-btn").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(state.markdown);
      setStatus(t("status_copied_md"), "ok");
    } catch (err) {
      setStatus(err.message || "Clipboard write failed", "err");
    }
  });

  $("save-btn").addEventListener("click", async () => {
    try {
      const targetPath = state.scannedPath || $("path-input").value;
      const res = await fetch("/api/save", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({
          path: targetPath,
          filename: "AI_CODEBASE_MAP.md",
          content: state.markdown,
        }),
      });
      const data = await res.json();
      if (data.ok) {
        setStatus(t("status_saved", { path: data.saved_to }), "ok");
      } else {
        setStatus(data.error || t("status_save_failed"), "err");
      }
    } catch (err) {
      setStatus(err.message || t("status_save_failed"), "err");
    }
  });

  $("hook-toggle-btn").addEventListener("click", async () => {
    const targetPath = state.scannedPath || $("path-input").value;
    if (!targetPath) return;
    const btn = $("hook-toggle-btn");
    const enable = !state.hook.installed;
    btn.disabled = true;
    try {
      const res = await fetch("/api/hook-toggle", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({
          path: targetPath,
          enable,
          budget: Number($("budget-input").value),
          lang: state.lang,
          ignores: $("ignores-input").value,
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || t("status_save_failed"));
      }
      state.hook = {
        is_git_repo: Boolean(data.is_git_repo),
        installed: Boolean(data.installed),
        hook_path: data.hook_path || "",
      };
      renderHookStatus();
      setStatus(t(state.hook.installed ? "status_hook_enabled" : "status_hook_removed"), "ok");
    } catch (err) {
      setStatus(err.message || t("status_save_failed"), "err");
      renderHookStatus();
    }
  });

  $("init-btn").addEventListener("click", async () => {
    const targetPath = state.scannedPath || $("path-input").value;
    if (!targetPath) {
      setStatus(t("status_enter_folder"), "err");
      return;
    }
    const btn = $("init-btn");
    btn.disabled = true;
    try {
      const res = await fetch("/api/init-project", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({
          path: targetPath,
          budget: Number($("budget-input").value),
          lang: state.lang,
          ignores: $("ignores-input").value,
          include_git: $("git-input").checked,
          install_hook: true,
          add_agent_rule: true,
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || t("status_save_failed"));
      }
      if (data.hook) {
        state.hook = data.hook;
        renderHookStatus();
      }
      setStatus(
        t("status_init_done", {
          rule: data.rule_file || "AGENTS.md",
          hook: data.hook_status,
        }),
        "ok"
      );
    } catch (err) {
      setStatus(err.message || t("status_save_failed"), "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("symbol-filter").addEventListener("input", (e) => renderSymbols(e.target.value));

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
    });
  });

  if (info.auto_scan && startPath) {
    runScan();
  }
}

init();
