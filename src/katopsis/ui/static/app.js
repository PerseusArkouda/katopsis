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
    window.addEventListener("pagehide", () => {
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
