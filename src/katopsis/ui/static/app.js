function getSessionToken() {
  const meta = document.querySelector('meta[name="katopsis-token"]');
  return meta ? meta.getAttribute("content") || "" : "";
}

function apiHeaders(isJson = false) {
  const headers = { "X-Katopsis-Token": getSessionToken() };
  if (isJson) headers["Content-Type"] = "application/json";
  return headers;
}

const RECENT_KEY = "katopsis_recent_paths";

const state = {
  markdown: "",
  jsonText: "",
  data: null,
  scanSeq: 0,
  scanController: null,
};

const $ = (id) => document.getElementById(id);

function setStatus(msg, kind = "") {
  const el = $("status-msg");
  el.textContent = msg;
  el.className = "status" + (kind ? ` ${kind}` : "");
}

function getRecentPaths() {
  try {
    const raw = localStorage.getItem(RECENT_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function saveRecentPath(path) {
  if (!path) return;
  const list = [path, ...getRecentPaths().filter((p) => p !== path)].slice(0, 5);
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(list));
  } catch {
    // Ignore storage quota errors
  }
  renderRecentPaths();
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
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip clickable";
    const parts = p.replace(/\\/g, "/").split("/").filter(Boolean);
    btn.textContent = parts[parts.length - 1] || p;
    btn.title = p;
    btn.addEventListener("click", () => {
      $("path-input").value = p;
      runScan();
    });
    container.appendChild(btn);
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
    span.textContent = "None detected";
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
  }
  if (!hubsBody.children.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 4;
    td.className = "muted";
    td.textContent = "No internal dependency hubs detected";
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
    td.textContent = "No cross-folder links detected";
    tr.appendChild(td);
    layersBody.appendChild(tr);
  }
}

function renderSymbols(filter = "") {
  const container = $("symbols-list");
  const routesBox = $("routes-box");
  const routesList = $("routes-list");
  container.innerHTML = "";
  routesList.innerHTML = "";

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
    meta.textContent = `${f.language} · ${f.loc} lines · importance ${f.centrality}`;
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
    setStatus("Enter or browse to a project folder first.", "err");
    return;
  }
  if (state.scanController) {
    state.scanController.abort();
  }
  const seq = ++state.scanSeq;
  const controller = new AbortController();
  state.scanController = controller;

  $("scan-btn").disabled = true;
  setStatus(`Scanning ${path}...`);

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
      }),
    });
    const payload = await res.json();
    if (seq !== state.scanSeq) return;
    if (!res.ok || !payload.ok) {
      throw new Error(payload.error || "Scan failed");
    }

    state.markdown = payload.markdown;
    state.jsonText = payload.json_text;
    state.data = payload.data;

    saveRecentPath(state.data.root_path || path);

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

    setStatus(`Ready — scanned ${state.data.total_files.toLocaleString()} files.`, "ok");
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

async function init() {
  const infoRes = await fetch("/api/info", { headers: apiHeaders() });
  const info = await infoRes.json();
  $("version-badge").textContent = `v${info.version}`;
  $("path-input").value = info.initial_path || ".";
  renderRecentPaths();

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
    const res = await fetch("/api/pick-folder", {
      method: "POST",
      headers: apiHeaders(true),
      body: JSON.stringify({ current_path: $("path-input").value }),
    });
    const data = await res.json();
    if (data.path) {
      $("path-input").value = data.path;
      runScan();
    }
  });

  $("scan-btn").addEventListener("click", runScan);

  $("update-btn").addEventListener("click", async () => {
    const btn = $("update-btn");
    const link = $("update-link");
    btn.disabled = true;
    setStatus("Checking GitHub for updates...");
    try {
      const res = await fetch("/api/check-update", { headers: apiHeaders() });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || "Update check failed");
      }
      if (data.update_available) {
        link.href = data.release_url;
        link.textContent = `Get v${data.latest_version}`;
        link.hidden = false;
        setStatus(
          `Update available: v${data.current_version} -> v${data.latest_version}.`,
          "ok"
        );
      } else {
        link.hidden = true;
        setStatus(`You are up to date (v${data.current_version}).`, "ok");
      }
    } catch (err) {
      setStatus(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("prompt-btn").addEventListener("click", async () => {
    const promptText =
      "Here is the deterministic codebase map for my project. Use it as ground truth to understand the architecture, files, routes, and commands before answering my request:\n\n" +
      state.markdown;
    await navigator.clipboard.writeText(promptText);
    setStatus("Copied ready-to-paste AI prompt + map to clipboard.", "ok");
  });

  $("copy-btn").addEventListener("click", async () => {
    await navigator.clipboard.writeText(state.markdown);
    setStatus("Copied AI_CODEBASE_MAP.md to clipboard.", "ok");
  });

  $("save-btn").addEventListener("click", async () => {
    const res = await fetch("/api/save", {
      method: "POST",
      headers: apiHeaders(true),
      body: JSON.stringify({
        path: $("path-input").value,
        filename: "AI_CODEBASE_MAP.md",
        content: state.markdown,
      }),
    });
    const data = await res.json();
    if (data.ok) {
      setStatus(`Saved to ${data.saved_to}`, "ok");
    } else {
      setStatus(data.error || "Save failed", "err");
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

  runScan();
}

init();
