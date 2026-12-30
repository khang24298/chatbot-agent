  const KEY_STORAGE = "lmcp_admin_api_key";
  let apiKey = sessionStorage.getItem(KEY_STORAGE) || "";
  let modelsState = { routes: [], cooldownSeconds: 60, maxRetriesPerRoute: 0, availableKeyEnvs: [], health: [] };
  let kbDocs = [];
  let selectedDocId = null;
  let convFilter = "flagged";
  let selectedSessionId = null;
  let permissions = new Set();

  const $ = (id) => document.getElementById(id);
  const apiKeyInput = $("apiKeyInput");
  const authStatus = $("authStatus");
  apiKeyInput.value = apiKey;

  function toast(msg, isErr) {
    const el = $("toast");
    el.textContent = msg;
    el.style.background = isErr ? "#a9211a" : "#183a2b";
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("show"), 3600);
  }

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  const can = (perm) => permissions.has(perm);

  // Dirty state & sticky save bar per tab
  const dirtyTabs = new Map();
  function updateDirtyBar() {
    const activeBtn = document.querySelector("nav.tabs button.active");
    const activeTab = activeBtn ? activeBtn.dataset.tab : null;
    const entry = activeTab ? dirtyTabs.get(activeTab) : null;
    const bar = $("dirtyBar");
    if (!bar) return;
    if (entry && !document.body.classList.contains("is-disconnected")) {
      $("dirtyBarText").textContent = entry.label || "Có thay đổi chưa lưu.";
      bar.classList.add("show");
    } else {
      bar.classList.remove("show");
    }
  }
  function markDirty(tabId, saveBtnId, label) {
    dirtyTabs.set(tabId, { saveBtnId, label });
    updateDirtyBar();
  }
  function clearDirty(tabId) {
    if (tabId) dirtyTabs.delete(tabId);
    else dirtyTabs.clear();
    updateDirtyBar();
  }
  if ($("dirtySaveBtn")) {
    $("dirtySaveBtn").addEventListener("click", () => {
      const activeBtn = document.querySelector("nav.tabs button.active");
      const entry = activeBtn ? dirtyTabs.get(activeBtn.dataset.tab) : null;
      if (entry && $(entry.saveBtnId)) $(entry.saveBtnId).click();
    });
  }

  function syncTopbar(btn) {
    if (!btn) return;
    if ($("pageTitle")) $("pageTitle").textContent = btn.dataset.title || btn.textContent.trim();
    if ($("pageDesc")) $("pageDesc").textContent = btn.dataset.desc || "";
  }

  function activateTab(tabName) {
    const btn = document.querySelector('nav.tabs button[data-tab="' + tabName + '"]');
    if (!btn || btn.classList.contains("perm-hidden")) return false;
    document.querySelectorAll("nav.tabs button").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll("section.panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    const panel = $("tab-" + btn.dataset.tab);
    if (panel) panel.classList.add("active");
    syncTopbar(btn);
    document.body.classList.remove("sidebar-open");
    updateDirtyBar();
    return true;
  }

  // data-perm lists the permissions of which any one makes the element usable.
  function applyPermissions() {
    document.querySelectorAll("[data-perm]").forEach((el) => {
      el.classList.toggle("perm-hidden", !el.dataset.perm.split(" ").some(can));
    });
    $("saveDecisionCfgBtn").classList.toggle("perm-hidden", !can("router:write"));
    $("runDecisionTestBtn").classList.toggle("perm-hidden", !can("router:write"));
    $("savePersonaBtn").classList.toggle("perm-hidden", !can("persona:write"));
    const active = document.querySelector("nav.tabs button.active");
    if (!active || active.classList.contains("perm-hidden")) {
      const first = document.querySelector("nav.tabs button:not(.perm-hidden)");
      if (first) first.click();
    } else {
      syncTopbar(active);
    }
  }

  async function api(path, opts = {}) {
    if (!apiKey) throw new Error("Vui lòng nhập ADMIN_API_KEY và bấm Kết nối.");
    const headers = Object.assign({ Authorization: "Bearer " + apiKey }, opts.headers || {});
    if (opts.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
    const res = await fetch(path, Object.assign({}, opts, { headers }));
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.detail || "HTTP " + res.status);
    return data;
  }

  // Sidebar navigation
  document.querySelectorAll("nav.tabs button").forEach((btn) => {
    btn.addEventListener("click", () => activateTab(btn.dataset.tab));
  });

  // Mobile sidebar drawer
  if ($("mobileMenuBtn")) {
    $("mobileMenuBtn").addEventListener("click", () => document.body.classList.toggle("sidebar-open"));
  }
  if ($("sidebarBackdrop")) {
    $("sidebarBackdrop").addEventListener("click", () => document.body.classList.remove("sidebar-open"));
  }

  // Global keyboard shortcuts: Ctrl/Cmd+S, Esc, /
  document.addEventListener("keydown", (e) => {
    if (document.body.classList.contains("is-disconnected")) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      const activeBtn = document.querySelector("nav.tabs button.active");
      const tab = activeBtn ? activeBtn.dataset.tab : "";
      const map = {
        models: "saveModelsBtn",
        persona: "savePersonaBtn",
        kb: $("kbSubHot") && $("kbSubHot").style.display !== "none" ? "saveHotBtn" : "saveDocBtn",
        bots: $("botsSubRoles") && $("botsSubRoles").style.display !== "none" ? "saveRoleBtn" : "saveAgentBtn",
        learning: "learnSaveConfigBtn",
      };
      const targetId = map[tab];
      if (targetId && $(targetId) && !$(targetId).classList.contains("perm-hidden")) {
        e.preventDefault();
        $(targetId).click();
      }
      return;
    }
    if (e.key === "Escape") {
      document.body.classList.remove("sidebar-open");
      ["channelForm", "voiceForm", "newBaseBox", "copyDocsBox", "gqaFormBox"].forEach((id) => {
        const el = $(id);
        if (el && el.style.display !== "none") el.style.display = "none";
      });
      return;
    }
    if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const tag = (document.activeElement && document.activeElement.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select" || (document.activeElement && document.activeElement.isContentEditable)) return;
      const activeBtn = document.querySelector("nav.tabs button.active");
      const tab = activeBtn ? activeBtn.dataset.tab : "";
      const searchMap = { conversations: "convSearch", kb: "kbSearchInput", bots: "agentSearchInput" };
      const target = searchMap[tab] ? $(searchMap[tab]) : null;
      if (target && target.offsetParent !== null) {
        e.preventDefault();
        target.focus();
      }
    }
  });
