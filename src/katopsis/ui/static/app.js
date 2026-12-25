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
  projectPrefs: {},
  userLocalesDir: "",
  appWindow: false,
  hook: { is_git_repo: false, installed: false, hook_path: "", refresh_on_move: false, map_tracked: false },
  cliCommand: "katopsis",
  agentRulesSnippet: "",
  agentRulesSnippetLocal: "",
  selectedNode: "",
  bench: {
    status: "idle",
    pollTimer: null,
    envKeys: {},
    savedKeys: {},
    savedPrefs: {},
    connected: false,
    connectedRunner: "",
    connState: "disconnected",
    connError: "",
    models: [],
    report: null,
    markdown: "",
    anonReport: null,
    anonMarkdown: "",
  },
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
  renderCopyLocalCliOption();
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
  updateBenchRunnerUI();
  if (state.bench.report) {
    renderBenchmarkResults();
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

function applyProjectPrefs(projectPath) {
  if (!projectPath) return;
  const normalized = projectPath.trim();
  const prefs =
    (state.projectPrefs && state.projectPrefs[normalized]) ||
    (state.projectPrefs && state.projectPrefs[normalized.replace(/[\\/]+$/, "")]) ||
    null;

  const budget = prefs && Number.isFinite(Number(prefs.budget)) ? Number(prefs.budget) : 10000;
  const ignores = prefs && typeof prefs.ignores === "string" ? prefs.ignores : "";
  const includeGit = prefs && typeof prefs.include_git === "boolean" ? prefs.include_git : true;
  const focus = prefs && typeof prefs.focus === "string" ? prefs.focus : "";

  $("budget-input").value = String(budget);
  $("budget-val").textContent = budget.toLocaleString();
  syncPresetButtons(budget);
  if ($("ignores-input")) $("ignores-input").value = ignores;
  if ($("git-input")) $("git-input").checked = includeGit;
  if ($("focus-input")) $("focus-input").value = focus;
  if ($("advanced-options")) {
    $("advanced-options").open = Boolean(focus || ignores);
  }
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
      applyProjectPrefs(p);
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

function renderCopyLocalCliOption() {
  const wrap = $("copy-local-cli-wrap");
  if (!wrap) return;
  const hasLocalPath = Boolean(
    state.cliCommand &&
    state.cliCommand !== "katopsis" &&
    state.agentRulesSnippetLocal &&
    state.agentRulesSnippetLocal !== state.agentRulesSnippet
  );
  wrap.hidden = !hasLocalPath;
  const label = wrap.querySelector("span");
  if (label && hasLocalPath) {
    label.setAttribute("title", `${t("copy_local_cli_title")}\n${state.cliCommand}`);
  }
}

function renderHookStatus() {
  const badge = $("hook-badge");
  const btn = $("hook-toggle-btn");
  const moveCb = $("hook-move-checkbox");
  if (!badge || !btn) return;
  const h = state.hook || { is_git_repo: false, installed: false, refresh_on_move: false };
  if (!h.is_git_repo) {
    badge.className = "hook-badge disabled";
    badge.textContent = t("hook_not_git");
    btn.disabled = true;
    btn.textContent = t("btn_hook_install");
    if (moveCb) {
      moveCb.disabled = true;
      moveCb.checked = false;
    }
    return;
  }
  btn.disabled = false;
  if (moveCb) {
    moveCb.disabled = false;
    if (h.installed) {
      moveCb.checked = Boolean(h.refresh_on_move);
    }
  }
  if (h.installed) {
    badge.className = "hook-badge active";
    badge.textContent = t(h.refresh_on_move ? "hook_active_move" : "hook_active");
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
    state.hook = payload.hook || { is_git_repo: false, installed: false, hook_path: "", refresh_on_move: false, map_tracked: false };
    const moveCb = $("hook-move-checkbox");
    if (moveCb) {
      moveCb.checked = Boolean(state.hook.refresh_on_move);
    }
    state.selectedNode = "";

    if (Array.isArray(payload.recent_paths)) {
      setRecentPaths(payload.recent_paths, false);
    } else {
      saveRecentPath(state.data.root_path || path);
    }
    if (payload.project_prefs && typeof payload.project_prefs === "object") {
      state.projectPrefs = payload.project_prefs;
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

    const isLargeRepo =
      state.data.detail_tier === "hierarchical" || state.data.total_files >= 1000;
    const hasFocus = Boolean(($("focus-input") && $("focus-input").value.trim()) || state.data.focus_query);
    if ($("large-repo-tip")) {
      $("large-repo-tip").hidden = !(isLargeRepo && !hasFocus);
    }
    if ($("bench-large-repo-tip")) {
      const benchFocusOn = Boolean($("bench-focus") && $("bench-focus").checked);
      $("bench-large-repo-tip").hidden = !(isLargeRepo && !benchFocusOn);
    }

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

function populateLocaleSelect() {
  const select = $("lang-select");
  if (!select) return;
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

  populateLocaleSelect();

  const savedLang = state.savedLang || "";

  const browserLang = (navigator.language || "en").split("-")[0].toLowerCase();
  if (savedLang && state.locales[savedLang]) {
    state.lang = savedLang;
  } else if (state.locales[browserLang]) {
    state.lang = browserLang;
  } else {
    state.lang = "en";
  }

  const select = $("lang-select");
  if (select) select.value = state.lang;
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
  state.projectPrefs = (info.project_prefs && typeof info.project_prefs === "object") ? info.project_prefs : {};
  state.bench.savedPrefs = (info.bench_prefs && typeof info.bench_prefs === "object") ? info.bench_prefs : {};
  state.bench.savedKeys = (info.saved_keys && typeof info.saved_keys === "object") ? info.saved_keys : {};
  state.cliCommand = info.cli_command || "katopsis";
  state.agentRulesSnippet = info.agent_rules_snippet || "";
  state.agentRulesSnippetLocal = info.agent_rules_snippet_local || state.agentRulesSnippet;

  await migrateLegacyLocalStorage();

  const startPath = info.initial_path || info.last_project || "";
  $("path-input").value = startPath;
  if (startPath) applyProjectPrefs(startPath);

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

  if ($("copy-locale-btn")) {
    $("copy-locale-btn").addEventListener("click", async () => {
      try {
        const enPack = state.locales.en || {};
        await navigator.clipboard.writeText(JSON.stringify(enPack, null, 2) + "\n");
        setStatus(t("status_copied_locale_template"), "ok");
      } catch (err) {
        setStatus(err.message || "Clipboard write failed", "err");
      }
    });
  }

  if ($("save-locale-btn")) {
    $("save-locale-btn").addEventListener("click", async () => {
      const editor = $("locale-editor");
      const raw = editor ? editor.value.trim() : "";
      if (!raw) {
        setStatus(t("status_locale_save_failed"), "err");
        return;
      }
      const btn = $("save-locale-btn");
      btn.disabled = true;
      try {
        const res = await fetch("/api/locales", {
          method: "POST",
          headers: apiHeaders(true),
          body: JSON.stringify({ json_text: raw }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
          throw new Error(data.error || t("status_locale_save_failed"));
        }
        state.locales = data.locales || state.locales;
        state.lang = data.code;
        state.savedLang = data.code;
        populateLocaleSelect();
        $("lang-select").value = state.lang;
        await persistState({ lang: state.lang });
        applyTranslations();
        if (editor) editor.value = "";
        setStatus(t("status_locale_saved", { code: data.code }), "ok");
        if (state.data) runScan();
      } catch (err) {
        setStatus(err.message || t("status_locale_save_failed"), "err");
      } finally {
        btn.disabled = false;
      }
    });
  }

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
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || t("status_scan_failed"));
      if (data.path) {
        $("path-input").value = data.path;
        applyProjectPrefs(data.path);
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
      if ($("advanced-options")) $("advanced-options").open = true;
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

  async function applyHookToggle(enable, refreshOnMove) {
    const targetPath = state.scannedPath || $("path-input").value;
    if (!targetPath) return;
    const btn = $("hook-toggle-btn");
    const moveCb = $("hook-move-checkbox");
    btn.disabled = true;
    if (moveCb) moveCb.disabled = true;
    try {
      const res = await fetch("/api/hook-toggle", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({
          path: targetPath,
          enable,
          refresh_on_move: Boolean(refreshOnMove),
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
        refresh_on_move: Boolean(data.refresh_on_move),
        map_tracked: Boolean(data.map_tracked),
      };
      renderHookStatus();
      const statusKey = !state.hook.installed
        ? "status_hook_removed"
        : state.hook.refresh_on_move
          ? "status_hooks_enabled_move"
          : "status_hook_enabled";
      setStatus(t(statusKey), "ok");
    } catch (err) {
      setStatus(err.message || t("status_save_failed"), "err");
      renderHookStatus();
    }
  }

  $("hook-toggle-btn").addEventListener("click", async () => {
    const moveCb = $("hook-move-checkbox");
    const enable = !state.hook.installed;
    await applyHookToggle(enable, Boolean(moveCb && moveCb.checked));
  });

  if ($("hook-move-checkbox")) {
    $("hook-move-checkbox").addEventListener("change", async (e) => {
      if (state.hook && state.hook.is_git_repo && state.hook.installed) {
        await applyHookToggle(true, Boolean(e.target.checked));
      }
    });
  }

  if ($("copy-agent-rules-btn")) {
    $("copy-agent-rules-btn").addEventListener("click", async () => {
      const useLocal = Boolean(
        $("copy-local-cli-wrap") &&
        !$("copy-local-cli-wrap").hidden &&
        $("copy-local-cli-checkbox") &&
        $("copy-local-cli-checkbox").checked
      );
      const snippet = useLocal ? state.agentRulesSnippetLocal : state.agentRulesSnippet;
      if (!snippet) return;
      try {
        await navigator.clipboard.writeText(snippet);
        setStatus(t("status_copied_agent_rules"), "ok");
      } catch (err) {
        setStatus(err.message || "Clipboard write failed", "err");
      }
    });
  }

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
          refresh_on_move: Boolean($("hook-move-checkbox") && $("hook-move-checkbox").checked),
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

  initBenchmarkUI();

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

const BENCH_ENV_NAMES = {
  gemini: "GEMINI_API_KEY",
  openai: "OPENAI_API_KEY",
  anthropic: "ANTHROPIC_API_KEY",
};

function benchEsc(val) {
  return String(val ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function populateBenchModels(models, preserveValue = "") {
  const selectEl = $("bench-model");
  if (!selectEl) return;
  selectEl.innerHTML = "";
  if (!models || !models.length) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "--";
    selectEl.appendChild(opt);
    return;
  }
  models.forEach((item) => {
    const opt = document.createElement("option");
    opt.value = item.id;
    opt.textContent = item.label || item.id || "default";
    selectEl.appendChild(opt);
  });
  if (preserveValue && models.some((m) => m.id === preserveValue)) {
    selectEl.value = preserveValue;
  } else {
    selectEl.value = models[0].id;
  }
}

function updateBenchStartGate() {
  const runnerEl = $("bench-runner");
  if (!runnerEl) return;
  const runner = runnerEl.value;
  const isMock = runner === "mock";
  const isApi = Object.prototype.hasOwnProperty.call(BENCH_ENV_NAMES, runner);
  const isRunning = state.bench.status === "running";
  const isConn = isMock || (state.bench.connected && state.bench.connectedRunner === runner);

  const connectBtn = $("bench-connect-btn");
  const modelEl = $("bench-model");
  const startBtn = $("bench-start-btn");
  const badge = $("bench-conn-badge");
  const connText = $("bench-conn-text");

  connectBtn.hidden = isMock;
  connectBtn.disabled = isRunning || state.bench.connState === "connecting";
  if (!isMock) {
    if (isConn) {
      connectBtn.textContent = t("btn_bench_refresh_models");
    } else if (!isApi) {
      connectBtn.textContent = t("btn_bench_check_cli");
    } else {
      connectBtn.textContent = t("btn_bench_connect");
    }
  }

  modelEl.disabled = !isConn || isRunning;
  const hasModel = isMock || !isApi || Boolean(modelEl.value);
  startBtn.disabled = isRunning || !isConn || !hasModel;

  if (isMock) {
    badge.className = "conn-badge connected";
    connText.textContent = t("bench_conn_mock");
  } else if (state.bench.connState === "connecting") {
    badge.className = "conn-badge connecting";
    connText.textContent = t("bench_conn_connecting");
  } else if (isConn) {
    badge.className = "conn-badge connected";
    connText.textContent = t("bench_conn_ok", { count: state.bench.models.length });
  } else if (state.bench.connState === "error") {
    badge.className = "conn-badge error";
    connText.textContent = state.bench.connError || t("bench_conn_failed");
  } else {
    badge.className = "conn-badge disconnected";
    connText.textContent = isApi ? t("bench_conn_idle") : t("bench_cli_hint");
  }
}

function updateBenchKeyUI() {
  const runnerEl = $("bench-runner");
  const keyInput = $("bench-apikey");
  const clearBtn = $("bench-clear-key-btn");
  if (!runnerEl || !keyInput) return;
  const runner = runnerEl.value;
  const hasSaved = Boolean(state.bench.savedKeys && state.bench.savedKeys[runner]);
  keyInput.setAttribute("placeholder", t(hasSaved ? "bench_ph_apikey_saved" : "bench_ph_apikey"));
  if (clearBtn) {
    clearBtn.hidden = !hasSaved;
  }
}

function updateBenchRunnerUI() {
  const runnerEl = $("bench-runner");
  if (!runnerEl) return;
  const runner = runnerEl.value;
  const isApi = Object.prototype.hasOwnProperty.call(BENCH_ENV_NAMES, runner);
  $("bench-apikey-wrap").hidden = !isApi;
  $("bench-baseurl-wrap").hidden = runner !== "openai";
  if ($("bench-isolate-wrap")) {
    $("bench-isolate-wrap").hidden = isApi || runner === "mock";
  }
  updateBenchKeyUI();

  if (runner === "mock") {
    populateBenchModels([{ id: "mock-v1", label: "mock-v1 (offline demo)" }], "mock-v1");
  } else if (!(state.bench.connected && state.bench.connectedRunner === runner)) {
    populateBenchModels([]);
  }
  updateBenchStartGate();
}

function collectBenchPrefs() {
  return {
    runner: $("bench-runner") ? $("bench-runner").value : "gemini",
    model: $("bench-model") ? $("bench-model").value : "",
    base_url: $("bench-baseurl") ? $("bench-baseurl").value.trim() : "",
    runs: $("bench-runs") ? Number($("bench-runs").value || 1) : 1,
    use_focus: $("bench-focus") ? Boolean($("bench-focus").checked) : false,
    use_cache: $("bench-cache") ? Boolean($("bench-cache").checked) : false,
    isolate_cli_map: $("bench-isolate-map") ? Boolean($("bench-isolate-map").checked) : true,
    remember_key: $("bench-remember-key") ? Boolean($("bench-remember-key").checked) : true,
  };
}

function persistBenchPrefs() {
  const prefs = collectBenchPrefs();
  state.bench.savedPrefs = prefs;
  persistState({ bench_prefs: prefs });
}

function updateBenchReportPreview() {
  const outEl = $("bench-report-output");
  if (!outEl || !state.bench.report) return;
  const anon = $("bench-anon-toggle").checked;
  const fmt = $("bench-format-select").value;
  if (fmt === "json") {
    const obj = anon ? state.bench.anonReport : state.bench.report;
    outEl.textContent = JSON.stringify(obj, null, 2);
  } else {
    outEl.textContent = anon ? state.bench.anonMarkdown : state.bench.markdown;
  }
}

function verdictClass(verdict) {
  if (verdict === "NET POSITIVE") return "positive";
  if (verdict === "NET NEGATIVE") return "negative";
  return "neutral";
}

function renderBenchBarCard(title, nVal, kVal, deltaText, deltaKind, formatter) {
  const maxVal = Math.max(Number(nVal) || 0, Number(kVal) || 0, 0.0001);
  const nPct = Math.max(2, Math.min(100, ((Number(nVal) || 0) / maxVal) * 100));
  const kPct = Math.max(2, Math.min(100, ((Number(kVal) || 0) / maxVal) * 100));
  const kBarCls = deltaKind === "good" ? "good" : deltaKind === "bad" ? "bad" : "";
  return `
    <div class="bench-chart-card">
      <div class="bench-chart-head">
        <span class="bench-chart-title">${benchEsc(title)}</span>
        <span class="bench-delta ${benchEsc(deltaKind)}">${benchEsc(deltaText)}</span>
      </div>
      <div class="bench-bar-row">
        <div class="bench-bar-meta"><span>${benchEsc(t("bench_arm_naked"))}</span><span>${benchEsc(formatter(nVal))}</span></div>
        <div class="bench-bar-track"><div class="bench-bar-fill naked" style="width:${nPct.toFixed(1)}%"></div></div>
      </div>
      <div class="bench-bar-row">
        <div class="bench-bar-meta"><span>${benchEsc(t("bench_arm_katopsis"))}</span><span>${benchEsc(formatter(kVal))}</span></div>
        <div class="bench-bar-track"><div class="bench-bar-fill katopsis ${kBarCls}" style="width:${kPct.toFixed(1)}%"></div></div>
      </div>
    </div>`;
}

function renderBenchmarkResults() {
  const report = state.bench.report;
  const resultsEl = $("bench-results");
  if (!report || !resultsEl) return;
  resultsEl.hidden = false;

  const ov = report.overall;
  const nOv = ov.naked;
  const kOv = ov.katopsis;
  const meta = report.metadata;

  const badge = $("bench-verdict-badge");
  badge.textContent = ov.verdict;
  badge.className = `verdict-badge ${verdictClass(ov.verdict)}`;
  $("bench-meta-line").textContent =
    `${meta.runner} / ${meta.model || "default"} | ${meta.total_files} files | ${meta.total_loc.toLocaleString()} LOC | prep ${Math.round(kOv.prep_time_ms.mean)}ms`;
  $("bench-hash").textContent = `sha256:${String(report.metrics_hash || "").slice(0, 12)}`;

  const warnEl = $("bench-warnings");
  if (warnEl) {
    const warnings = Array.isArray(report.warnings) ? report.warnings.filter(Boolean) : [];
    if (warnings.length) {
      warnEl.innerHTML = warnings.map((w) => `<div>${benchEsc(w)}</div>`).join("");
      warnEl.hidden = false;
    } else {
      warnEl.innerHTML = "";
      warnEl.hidden = true;
    }
  }

  const deltaScore = Number(ov.delta_score || 0);
  const deltaUncached = Number(ov.delta_uncached_tokens_pct || 0);
  const deltaWall = Number(ov.delta_wall_ms_pct || 0);
  const deltaTools = Number(ov.delta_tool_calls_pct || 0);

  const charts = [
    renderBenchBarCard(
      t("bench_chart_score"),
      nOv.score.mean,
      kOv.score.mean,
      `${deltaScore >= 0 ? "+" : ""}${deltaScore.toFixed(3)}`,
      deltaScore > 0.01 ? "good" : deltaScore < -0.01 ? "bad" : "flat",
      (v) => Number(v).toFixed(3)
    ),
    renderBenchBarCard(
      t("bench_chart_wall"),
      nOv.total_wall_ms.mean,
      kOv.total_wall_ms.mean,
      `${deltaWall >= 0 ? "+" : ""}${deltaWall.toFixed(1)}%`,
      deltaWall < -5 ? "good" : deltaWall > 5 ? "bad" : "flat",
      (v) => `${Math.round(v).toLocaleString()} ms`
    ),
    renderBenchBarCard(
      t("bench_chart_uncached"),
      nOv.effective_tokens ? nOv.effective_tokens.mean : nOv.total_tokens.mean,
      kOv.effective_tokens ? kOv.effective_tokens.mean : kOv.total_tokens.mean,
      `${deltaUncached >= 0 ? "+" : ""}${deltaUncached.toFixed(1)}%`,
      deltaUncached < -5 ? "good" : deltaUncached > 5 ? "bad" : "flat",
      (v) => Math.round(v).toLocaleString()
    ),
    renderBenchBarCard(
      t("bench_chart_tools"),
      nOv.tool_calls.mean,
      kOv.tool_calls.mean,
      `${deltaTools >= 0 ? "+" : ""}${deltaTools.toFixed(1)}%`,
      deltaTools < -5 ? "good" : deltaTools > 5 ? "bad" : "flat",
      (v) => Number(v).toFixed(2)
    ),
  ];
  $("bench-charts").innerHTML = charts.join("");

  const tbody = $("bench-task-tbody");
  tbody.innerHTML = (report.tasks || [])
    .map((task) => {
      const nt = task.naked;
      const kt = task.katopsis;
      const cls = verdictClass(task.verdict);
      return `<tr>
        <td><code>${benchEsc(task.task_id)}</code></td>
        <td><code>${benchEsc(task.category)}</code></td>
        <td>${Math.round(nt.total_tokens.mean).toLocaleString()} -&gt; ${Math.round(kt.total_tokens.mean).toLocaleString()} (${task.delta_tokens_pct >= 0 ? "+" : ""}${Number(task.delta_tokens_pct).toFixed(1)}%)</td>
        <td>${Math.round(nt.total_wall_ms.mean).toLocaleString()} -&gt; ${Math.round(kt.total_wall_ms.mean).toLocaleString()} (${task.delta_wall_ms_pct >= 0 ? "+" : ""}${Number(task.delta_wall_ms_pct).toFixed(1)}%)</td>
        <td>${Number(nt.tool_calls.mean).toFixed(1)} -&gt; ${Number(kt.tool_calls.mean).toFixed(1)}</td>
        <td>${Number(nt.score.mean).toFixed(2)} -&gt; ${Number(kt.score.mean).toFixed(2)}</td>
        <td><span class="verdict-badge ${cls}">${benchEsc(task.verdict)}</span></td>
      </tr>`;
    })
    .join("");

  updateBenchReportPreview();
}

function applyBenchSnapshot(snap) {
  state.bench.status = snap.status || "idle";
  if (snap.env_keys) {
    state.bench.envKeys = snap.env_keys;
  }
  if (snap.saved_keys && typeof snap.saved_keys === "object") {
    state.bench.savedKeys = snap.saved_keys;
  }
  updateBenchRunnerUI();

  const isRunning = state.bench.status === "running";
  $("bench-cancel-btn").hidden = !isRunning;
  updateBenchStartGate();

  if (state.bench.status !== "idle") {
    $("bench-progress-card").hidden = false;
    const total = Number(snap.total_steps || 0);
    const step = Number(snap.step || 0);
    const pct = Number(snap.percent || 0);
    const isErr = state.bench.status === "error";
    $("bench-progress-label").textContent = `${step} / ${total} (${pct}%)`;
    $("bench-elapsed").textContent = `${(Number(snap.elapsed_ms || 0) / 1000).toFixed(1)}s`;
    const fillEl = $("bench-progress-fill");
    fillEl.style.width = `${Math.max(0, Math.min(100, pct))}%`;
    fillEl.classList.toggle("error", isErr);
    const stepEl = $("bench-current-step");
    stepEl.textContent = snap.current_message || "";
    stepEl.classList.toggle("err", isErr);
    const logEl = $("bench-live-log");
    logEl.textContent = Array.isArray(snap.log) ? snap.log.join("\n") : "";
    logEl.scrollTop = logEl.scrollHeight;
  }

  if (state.bench.status === "error" || state.bench.status === "cancelled") {
    state.bench.report = null;
    $("bench-results").hidden = true;
    return;
  }

  if (snap.status === "done" && snap.report) {
    if (snap.report.overall && snap.report.overall.verdict === "ERROR / INVALID") {
      state.bench.report = null;
      $("bench-results").hidden = true;
      $("bench-progress-fill").classList.add("error");
      $("bench-current-step").classList.add("err");
      return;
    }
    state.bench.report = snap.report;
    state.bench.markdown = snap.markdown || "";
    state.bench.anonReport = snap.anonymized_report || snap.report;
    state.bench.anonMarkdown = snap.anonymized_markdown || snap.markdown || "";
    renderBenchmarkResults();
  }
}

function stopBenchPolling() {
  if (state.bench.pollTimer !== null) {
    clearInterval(state.bench.pollTimer);
    state.bench.pollTimer = null;
  }
}

async function pollBenchmarkStatus() {
  try {
    const res = await fetch("/api/benchmark/status", { headers: apiHeaders() });
    if (!res.ok) return;
    const data = await res.json();
    if (!data.ok) return;
    applyBenchSnapshot(data);
    if (data.status !== "running") {
      stopBenchPolling();
      if (data.status === "done" && data.report) {
        const verdict = data.report.overall && data.report.overall.verdict;
        if (verdict === "ERROR / INVALID") {
          setStatus("Benchmark failed: invalid or errored results.", "err");
        } else {
          setStatus(`Benchmark complete: ${verdict}`, "ok");
        }
      } else if (data.status === "error" && data.error) {
        setStatus(data.error, "err");
      }
    }
  } catch {
    // Ignore transient local polling errors
  }
}

function startBenchPolling() {
  stopBenchPolling();
  state.bench.pollTimer = setInterval(pollBenchmarkStatus, 700);
}

function resetBenchConnection() {
  state.bench.connected = false;
  state.bench.connectedRunner = "";
  state.bench.models = [];
  state.bench.connState = "disconnected";
  state.bench.connError = "";
  updateBenchRunnerUI();
}

async function connectAndLoadBenchModels(opts = {}) {
  const silent = Boolean(opts.silent);
  const runner = $("bench-runner").value;
  const apiKey = $("bench-apikey").value.trim();
  const baseUrl = $("bench-baseurl").value.trim();
  const rememberKey = $("bench-remember-key") ? $("bench-remember-key").checked : true;
  const prevModel = opts.preferredModel || $("bench-model").value;

  state.bench.connState = "connecting";
  state.bench.connError = "";
  updateBenchStartGate();

  try {
    const res = await fetch("/api/benchmark/models", {
      method: "POST",
      headers: apiHeaders(true),
      body: JSON.stringify({
        runner,
        api_key: apiKey,
        base_url: baseUrl,
        remember_key: rememberKey,
        use_saved_session_key: !apiKey,
      }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok || !data.connected) {
      throw new Error(data.error || t("bench_conn_failed"));
    }
    state.bench.connected = true;
    state.bench.connectedRunner = runner;
    state.bench.models = Array.isArray(data.models) ? data.models : [];
    state.bench.connState = "connected";
    state.bench.connError = "";
    if (data.saved_keys && typeof data.saved_keys === "object") {
      state.bench.savedKeys = data.saved_keys;
    }
    populateBenchModels(state.bench.models, prevModel);
    updateBenchKeyUI();
    updateBenchStartGate();
    if (!silent) {
      setStatus(t("bench_conn_ok", { count: state.bench.models.length }), "ok");
    }
  } catch (err) {
    state.bench.connected = false;
    state.bench.connectedRunner = "";
    state.bench.models = [];
    state.bench.connState = "error";
    state.bench.connError = err.message || t("bench_conn_failed");
    populateBenchModels([]);
    updateBenchKeyUI();
    updateBenchStartGate();
    if (!silent) {
      setStatus(state.bench.connError, "err");
    }
  }
}

function initBenchmarkUI() {
  if (!$("bench-runner")) return;

  const saved = state.bench.savedPrefs || {};
  if (saved.runner) {
    $("bench-runner").value = saved.runner;
  }
  if (typeof saved.base_url === "string") {
    $("bench-baseurl").value = saved.base_url;
  }
  if (saved.runs) {
    $("bench-runs").value = String(saved.runs);
  }
  if (typeof saved.use_focus === "boolean") {
    $("bench-focus").checked = saved.use_focus;
  }
  if (typeof saved.use_cache === "boolean") {
    $("bench-cache").checked = saved.use_cache;
  }
  if (typeof saved.isolate_cli_map === "boolean" && $("bench-isolate-map")) {
    $("bench-isolate-map").checked = saved.isolate_cli_map;
  }
  if (typeof saved.remember_key === "boolean" && $("bench-remember-key")) {
    $("bench-remember-key").checked = saved.remember_key;
  }
  updateBenchRunnerUI();

  $("bench-runner").addEventListener("change", () => {
    resetBenchConnection();
    persistBenchPrefs();
    const runner = $("bench-runner").value;
    const isApi = Object.prototype.hasOwnProperty.call(BENCH_ENV_NAMES, runner);
    if ((!isApi && runner !== "mock") || (isApi && state.bench.savedKeys[runner])) {
      connectAndLoadBenchModels({ silent: true });
    }
  });
  $("bench-apikey").addEventListener("input", () => {
    if (state.bench.connected || state.bench.connState === "error") {
      state.bench.connected = false;
      state.bench.connectedRunner = "";
      state.bench.connState = "disconnected";
      state.bench.connError = "";
      populateBenchModels([]);
      updateBenchStartGate();
    }
  });
  $("bench-baseurl").addEventListener("input", () => {
    if (state.bench.connected || state.bench.connState === "error") {
      state.bench.connected = false;
      state.bench.connectedRunner = "";
      state.bench.connState = "disconnected";
      state.bench.connError = "";
      populateBenchModels([]);
      updateBenchStartGate();
    }
  });
  $("bench-model").addEventListener("change", () => {
    updateBenchStartGate();
    persistBenchPrefs();
  });
  ["bench-runs", "bench-focus", "bench-cache", "bench-isolate-map", "bench-remember-key"].forEach((id) => {
    const el = $(id);
    if (el) el.addEventListener("change", persistBenchPrefs);
  });
  if ($("bench-clear-key-btn")) {
    $("bench-clear-key-btn").addEventListener("click", async () => {
      const runner = $("bench-runner").value;
      try {
        const res = await fetch("/api/benchmark/clear-key", {
          method: "POST",
          headers: apiHeaders(true),
          body: JSON.stringify({ runner }),
        });
        const data = await res.json();
        if (res.ok && data.ok) {
          if (data.saved_keys && typeof data.saved_keys === "object") {
            state.bench.savedKeys = data.saved_keys;
          }
          $("bench-apikey").value = "";
          resetBenchConnection();
          setStatus(t("bench_status_key_cleared"), "ok");
        }
      } catch {
        // Ignore transient local errors
      }
    });
  }
  $("bench-connect-btn").addEventListener("click", () => {
    connectAndLoadBenchModels();
  });

  $("bench-anon-toggle").addEventListener("change", updateBenchReportPreview);
  $("bench-format-select").addEventListener("change", updateBenchReportPreview);

  $("bench-start-btn").addEventListener("click", async () => {
    const targetPath = state.scannedPath || $("path-input").value.trim();
    if (!targetPath) {
      setStatus(t("bench_status_select_folder"), "err");
      return;
    }
    const runner = $("bench-runner").value;
    const payload = {
      path: targetPath,
      runner,
      model: $("bench-model").value,
      api_key: $("bench-apikey").value.trim(),
      base_url: $("bench-baseurl").value.trim(),
      runs: Number($("bench-runs").value || 1),
      budget: Number($("budget-input").value || 10000),
      use_focus: $("bench-focus").checked,
      use_cache: $("bench-cache").checked,
      isolate_cli_map: $("bench-isolate-wrap") ? (!$("bench-isolate-wrap").hidden && $("bench-isolate-map").checked) : false,
      remember_key: $("bench-remember-key") ? $("bench-remember-key").checked : true,
    };
    $("bench-results").hidden = true;
    $("bench-progress-card").hidden = false;
    $("bench-target-hint").textContent = targetPath;
    try {
      const res = await fetch("/api/benchmark/start", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || "Failed to start benchmark.");
      }
      setStatus(t("bench_status_started"));
      await pollBenchmarkStatus();
      startBenchPolling();
    } catch (err) {
      setStatus(err.message || "Failed to start benchmark.", "err");
    }
  });

  $("bench-cancel-btn").addEventListener("click", async () => {
    try {
      await fetch("/api/benchmark/cancel", {
        method: "POST",
        headers: apiHeaders(true),
        body: JSON.stringify({}),
      });
      setStatus(t("bench_status_cancelling"));
    } catch {
      // Ignore cancel error
    }
  });

  $("bench-copy-report-btn").addEventListener("click", async () => {
    if (!state.bench.report) return;
    try {
      await navigator.clipboard.writeText($("bench-report-output").textContent);
      setStatus(t("bench_status_copied"), "ok");
    } catch (err) {
      setStatus(err.message || "Clipboard write failed", "err");
    }
  });

  $("bench-copy-anon-btn").addEventListener("click", async () => {
    if (!state.bench.anonMarkdown) return;
    try {
      await navigator.clipboard.writeText(state.bench.anonMarkdown);
      setStatus(t("bench_status_copied_anon"), "ok");
    } catch (err) {
      setStatus(err.message || "Clipboard write failed", "err");
    }
  });

  $("bench-download-md-btn").addEventListener("click", () => {
    if (!state.bench.report) return;
    const anon = $("bench-anon-toggle").checked;
    const content = anon ? state.bench.anonMarkdown : state.bench.markdown;
    const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = anon ? "katopsis_benchmark_anonymized.md" : "katopsis_benchmark_report.md";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  });

  pollBenchmarkStatus().then(() => {
    if (state.bench.status === "running") {
      startBenchPolling();
      return;
    }
    const runner = $("bench-runner").value;
    const isApi = Object.prototype.hasOwnProperty.call(BENCH_ENV_NAMES, runner);
    if ((!isApi && runner !== "mock") || (isApi && state.bench.savedKeys[runner])) {
      connectAndLoadBenchModels({ silent: true, preferredModel: saved.model || "" });
    }
  });
}

init();
