  // ---------------------------------------------------------------------------
  // Tab 1: Model Fallback
  // ---------------------------------------------------------------------------
  function renderKeyEnvs() {
    const wrap = $("keyEnvsList");
    const keys = modelsState.availableKeyEnvs || [];
    wrap.innerHTML = keys
      .map((k) => {
        const srcTag = k.source === "vault+env" ? " (vault*)" : k.source === "vault" ? " (vault)" : k.source === "env" ? " (env)" : "";
        return '<span class="badge ' + (k.configured ? "ok" : "muted") + '">' + esc(k.name) + (k.configured ? " ✓" + srcTag : "") + "</span>";
      })
      .join("");
    const dl = $("vaultKeyNameList");
    if (dl) {
      dl.innerHTML = keys.map((k) => '<option value="' + esc(k.name) + '"></option>').join("");
    }
    renderVaultKeys();
  }

  function renderVaultKeys() {
    const wrap = $("vaultKeysWrap");
    if (!wrap) return;
    const keys = modelsState.availableKeyEnvs || [];
    const countBadge = $("vaultCountBadge");
    if (countBadge) {
      const configuredCount = keys.filter((k) => k.configured).length;
      countBadge.textContent = configuredCount + " khóa đã cấu hình";
      countBadge.className = "badge " + (configuredCount > 0 ? "ok" : "muted");
    }
    if (!keys.length) {
      wrap.innerHTML = '<div class="muted">No keys loaded.</div>';
      return;
    }
    wrap.innerHTML = '<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:8px">' +
      keys.map((k) => {
        const badgeClass = k.source === "vault" || k.source === "vault+env" ? "ok" : k.source === "env" ? "warn" : "muted";
        const badgeText = k.source === "vault+env" ? "Vault (overrides Env)" : k.source === "vault" ? "Vault" : k.source === "env" ? "Env Var" : "Missing";
        const canDel = k.source === "vault" || k.source === "vault+env";
        return '<div class="row between" style="border:1px solid #e2e8f0;border-radius:8px;padding:7px 10px;background:#f8fafc">' +
          '<div style="min-width:0">' +
            '<div class="row" style="gap:6px"><code style="font-size:12px;font-weight:600">' + esc(k.name) + '</code><span class="badge ' + badgeClass + '">' + badgeText + '</span></div>' +
            '<div class="muted" style="font-size:11px;margin-top:2px">' + (k.maskedPreview ? esc(k.maskedPreview) : "Not configured") + '</div>' +
          '</div>' +
          '<div class="row" style="gap:4px">' +
            '<button type="button" class="btn sm" data-vact="edit" data-vname="' + esc(k.name) + '">' + (k.configured ? "Edit" : "Set") + '</button>' +
            (canDel ? '<button type="button" class="btn sm danger" data-vact="del" data-vname="' + esc(k.name) + '">Del</button>' : "") +
          '</div>' +
        '</div>';
      }).join("") +
    '</div>';

    wrap.querySelectorAll("[data-vact]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const act = btn.dataset.vact;
        const name = btn.dataset.vname;
        if (act === "edit") {
          $("vaultKeyName").value = name;
          $("vaultKeyValue").value = "";
          $("vaultKeyValue").focus();
          $("vaultCard").scrollIntoView({ behavior: "smooth", block: "nearest" });
        } else if (act === "del") {
          if (!confirm('Remove "' + name + '" from encrypted SQLite Vault?')) return;
          try {
            const res = await api("/api/admin/keys/" + encodeURIComponent(name), { method: "DELETE" });
            modelsState.availableKeyEnvs = res.keys || [];
            renderKeyEnvs();
            renderRoutes();
            toast('Removed "' + name + '" from Vault.');
          } catch (err) { toast(err.message, true); }
        }
      });
    });
  }

  function routeHealthBadges(routeId) {
    const items = (modelsState.health || []).filter((h) => h.routeId === routeId);
    if (!items.length) return '<span class="badge muted">No traffic yet</span>';
    const now = Date.now();
    return items.map((h) => {
      const cdMs = h.cooldownUntil ? Date.parse(h.cooldownUntil) - now : 0;
      if (cdMs > 0) {
        return '<span class="badge err">' + esc(h.modality) + ": Cooldown " + Math.ceil(cdMs / 1000) + "s (HTTP " + esc(h.lastErrorStatus || "err") + ")</span>";
      }
      return '<span class="badge ok">' + esc(h.modality) + ": OK (" + h.totalOk + "/" + (h.totalOk + h.totalFail) + ")</span>";
    }).join(" ");
  }

  function renderRoutes() {
    const container = $("routesContainer");
    const knownKeys = modelsState.availableKeyEnvs || [];
    const knownSet = new Set(knownKeys.map((k) => k.name));
    const extraNames = Array.from(new Set(
      (modelsState.routes || []).map((r) => r.apiKeyEnv).filter((n) => n && !knownSet.has(n))
    ));
    const formatKeyLabel = (k) => {
      if (k.source === "vault+env") return k.name + " (vault, overrides env)";
      if (k.source === "vault") return k.name + " (vault)";
      if (k.source === "env") return k.name + " (env)";
      return k.name + (k.configured ? " (configured)" : " (missing)");
    };
    const envOptions = ['<option value="">(provider default)</option>']
      .concat(knownKeys.map((k) => '<option value="' + esc(k.name) + '">' + esc(formatKeyLabel(k)) + "</option>"))
      .concat(extraNames.map((n) => '<option value="' + esc(n) + '">' + esc(n) + (can("secrets:read") ? " (missing)" : "") + "</option>"))
      .join("");

    if (!modelsState.routes.length) {
      container.innerHTML = '<div class="muted">No routes configured yet. Click a preset or + Custom Route.</div>';
      return;
    }

    container.innerHTML = modelsState.routes.map((r, idx) => {
      const roleTag = idx === 0 ? '<span class="badge ok">#1 Primary</span>' : '<span class="badge warn">#' + (idx + 1) + " Fallback</span>";
      const tierTag = r.tier && r.tier !== "any" ? '<span class="badge muted">' + esc(r.tier) + "</span>" : "";
      return `
      <div class="route-card ${r.enabled ? "" : "disabled"}" data-idx="${idx}">
        <div class="route-head">
          <div class="row">
            ${roleTag}
            <strong>${esc(r.label || r.id)}</strong>
            <span class="muted"><code>${esc(r.id)}</code></span>
            ${tierTag}
            ${routeHealthBadges(r.id)}
          </div>
          <div class="row">
            <label class="check"><input type="checkbox" data-f="enabled" ${r.enabled ? "checked" : ""} /> Bật</label>
            <button class="btn sm" data-act="up" title="Đưa lên ưu tiên cao hơn" ${idx === 0 ? "disabled" : ""}>↑</button>
            <button class="btn sm" data-act="down" title="Đưa xuống ưu tiên thấp hơn" ${idx === modelsState.routes.length - 1 ? "disabled" : ""}>↓</button>
            <button class="btn sm" data-act="test-text">Test Text</button>
            <button class="btn sm" data-act="test-vision">Test Vision</button>
            <button class="btn sm danger" data-act="del">Xóa</button>
          </div>
        </div>
        <div class="route-primary-row">
          <label class="field">Provider
            <select data-f="provider">
              <option value="openai-compatible" ${r.provider === "openai-compatible" ? "selected" : ""}>openai-compatible</option>
              <option value="gemini" ${r.provider === "gemini" ? "selected" : ""}>gemini</option>
              <option value="openai" ${r.provider === "openai" ? "selected" : ""}>openai</option>
              <option value="openai-codex" ${r.provider === "openai-codex" ? "selected" : ""}>openai-codex (ChatGPT OAuth)</option>
            </select>
          </label>
          <label class="field">Model ID <input data-f="model" value="${esc(r.model)}" /></label>
          <label class="field">API Key Secret
            <div class="row" style="gap:4px">
              <select data-f="apiKeyEnv" style="flex:1">${envOptions}</select>
              <button type="button" class="btn sm" data-act="edit-key" title="Thêm hoặc sửa khóa trong Vault">Set Key</button>
            </div>
          </label>
        </div>
        <details class="collapsible route-advanced">
          <summary><span class="summary-left"><span>Cài đặt nâng cao</span> <span class="muted" style="font-weight:400">(Base URL, Wire API, Timeout, Reasoning, Tier, Chi phí, Vision/Tools/Cache)</span></span></summary>
          <div class="collapsible-body">
            <div class="grid grid-3">
              <label class="field">ID <input data-f="id" value="${esc(r.id)}" /></label>
              <label class="field">Label <input data-f="label" value="${esc(r.label || "")}" /></label>
              <label class="field">Base URL (https://...) <input data-f="baseUrl" value="${esc(r.baseUrl || "")}" placeholder="Required for openai-compatible" /></label>
              <label class="field">Wire API
                <select data-f="wireApi">
                  <option value="chat" ${(r.wireApi || "chat") === "chat" ? "selected" : ""}>chat</option>
                  <option value="responses" ${r.wireApi === "responses" ? "selected" : ""}>responses</option>
                </select>
              </label>
              <label class="field">Timeout (ms) <input type="number" min="3000" max="60000" data-f="timeoutMs" value="${esc(r.timeoutMs || 20000)}" /></label>
              <label class="field" title="Auto picks an effort suited to each known model: low, or what the Decision Router suggests for the message. Higher is slower and costs more. OpenAI models from GPT-5.4 on can only reason while using tools when Wire API is responses.">Reasoning effort
                <select data-f="reasoningEffort">
                  ${["auto", "default", "none", "minimal", "low", "medium", "high", "xhigh", "max"].map((e) =>
                    '<option value="' + e + '"' + ((r.reasoningEffort || "auto") === e ? " selected" : "") + ">" +
                    (e === "auto" ? "auto (recommended)" : e === "default" ? "provider default" : e) + "</option>").join("")}
                </select>
              </label>
              <label class="field">Tier
                <select data-f="tier">
                  <option value="any" ${(r.tier || "any") === "any" ? "selected" : ""}>any</option>
                  <option value="fast" ${r.tier === "fast" ? "selected" : ""}>fast</option>
                  <option value="closer" ${r.tier === "closer" ? "selected" : ""}>closer</option>
                </select>
              </label>
              <label class="field">Cost Input ($/1M) <input type="number" step="0.01" min="0" data-f="costInputPer1M" value="${esc(r.costInputPer1M ?? "")}" placeholder="e.g. 0.15" /></label>
              <label class="field">Cost Output ($/1M) <input type="number" step="0.01" min="0" data-f="costOutputPer1M" value="${esc(r.costOutputPer1M ?? "")}" placeholder="e.g. 0.60" /></label>
              <div class="row" style="padding-top:16px">
                <label class="check"><input type="checkbox" data-f="supportsVision" ${r.supportsVision !== false ? "checked" : ""} /> Vision</label>
                <label class="check"><input type="checkbox" data-f="supportsTools" ${r.supportsTools !== false ? "checked" : ""} /> Tools</label>
                <label class="check"><input type="checkbox" data-f="cacheEligible" ${r.cacheEligible !== false ? "checked" : ""} /> Cache Eligible</label>
              </div>
            </div>
          </div>
        </details>
        <div class="probe-out" id="probe-${idx}" style="display:none"></div>
      </div>`;
    }).join("");

    if (!can("models:write")) {
      container.querySelectorAll("input, select").forEach((el) => { el.disabled = true; });
      container.querySelectorAll("button").forEach((el) => el.classList.add("perm-hidden"));
    }

    container.querySelectorAll(".route-card").forEach((card) => {
      const idx = Number(card.dataset.idx);
      const sel = card.querySelector('select[data-f="apiKeyEnv"]');
      if (sel) sel.value = modelsState.routes[idx].apiKeyEnv || "";

      card.querySelectorAll("[data-f]").forEach((input) => {
        input.addEventListener("change", () => {
          const f = input.dataset.f;
          const r = modelsState.routes[idx];
          if (input.type === "checkbox") r[f] = input.checked;
          else if (input.type === "number") r[f] = Number(input.value) || undefined;
          else r[f] = input.value.trim() || undefined;
          if (f === "provider" && r.provider === "openai-codex") {
            // Another provider's URL must not receive the ChatGPT token.
            r.baseUrl = undefined;
            r.apiKeyEnv = undefined;
            renderRoutes();
          }
          if (f === "enabled") renderRoutes();
        });
      });

      card.querySelectorAll("[data-act]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const act = btn.dataset.act;
          if (act === "up" && idx > 0) {
            const tmp = modelsState.routes[idx - 1];
            modelsState.routes[idx - 1] = modelsState.routes[idx];
            modelsState.routes[idx] = tmp;
            renderRoutes();
          } else if (act === "down" && idx < modelsState.routes.length - 1) {
            const tmp = modelsState.routes[idx + 1];
            modelsState.routes[idx + 1] = modelsState.routes[idx];
            modelsState.routes[idx] = tmp;
            renderRoutes();
          } else if (act === "del") {
            modelsState.routes.splice(idx, 1);
            renderRoutes();
          } else if (act === "edit-key") {
            const r = modelsState.routes[idx];
            const fallbackName = r.apiKeyEnv || (r.provider === "gemini" ? "GEMINI_API_KEY" : r.provider === "openai" ? "OPENAI_API_KEY" : "LLM_API_KEY");
            $("vaultKeyName").value = fallbackName;
            $("vaultKeyValue").value = "";
            $("vaultCard").open = true;
            $("vaultKeysWrap").style.display = "block";
            $("toggleVaultListBtn").textContent = "Ẩn danh sách";
            $("vaultCard").scrollIntoView({ behavior: "smooth", block: "nearest" });
            $("vaultKeyValue").focus();
          } else if (act === "test-text" || act === "test-vision") {
            const out = $("probe-" + idx);
            out.style.display = "block";
            out.textContent = "Testing " + (act === "test-vision" ? "vision (1x1 PNG)" : "text") + "...";
            try {
              const res = await api("/api/admin/models/test", {
                method: "POST",
                body: JSON.stringify({
                  mode: act === "test-vision" ? "vision" : "text",
                  route: modelsState.routes[idx],
                }),
              });
              out.textContent = (res.ok ? "OK" : "FAILED") + " (" + res.latencyMs + "ms)" +
                (res.status ? " HTTP " + res.status : "") +
                (res.preview ? " — " + res.preview : "") +
                (res.error ? " — " + res.error : "");
            } catch (err) {
              out.textContent = "ERROR: " + err.message;
            }
          }
        });
      });
    });
  }

  async function loadModels() {
    const data = await api("/api/admin/models");
    modelsState = {
      routes: data.config.routes || [],
      cooldownSeconds: data.config.cooldownSeconds ?? 60,
      maxRetriesPerRoute: data.config.maxRetriesPerRoute ?? 0,
      availableKeyEnvs: data.availableKeyEnvs || [],
      health: data.health || [],
    };
    const isDbOverride = data.source === "db" || data.source === "d1";
    $("routingSourceBadge").textContent = isDbOverride ? "SQLite Override" : "Env Default";
    $("routingSourceBadge").className = "badge " + (isDbOverride ? "ok" : "muted");
    $("cooldownInput").value = modelsState.cooldownSeconds;
    $("retriesInput").value = modelsState.maxRetriesPerRoute;
    renderKeyEnvs();
    renderRoutes();
    renderCodexConnection(data.codexConnection);
    renderAgentRouteChecks();
    renderRoleRouteChecks();
  }

  // OpenAI / ChatGPT account for openai-codex routes
  let codexPollTimer = null;
  let codexLogin = null;

  function stopCodexLogin() {
    clearTimeout(codexPollTimer);
    codexLogin = null;
    $("codexDeviceBox").style.display = "none";
  }

  function renderCodexConnection(conn) {
    const connected = Boolean(conn && conn.connected);
    $("codexStatusBadge").textContent = connected ? "Connected" + (conn.email ? " (" + conn.email + ")" : "") : "Disconnected";
    $("codexStatusBadge").className = "badge " + (connected ? "ok" : "muted");
    $("codexStatusDetail").textContent = connected
      ? (conn.accountIdMasked ? "Account: " + conn.accountIdMasked + " • " : "") +
        (conn.expiresAt ? "Token expires: " + new Date(conn.expiresAt).toLocaleString() + " • " : "") + "Renews itself."
      : "Signs in with a ChatGPT subscription to use models such as gpt-6-luna. Tokens are AES-256-GCM encrypted in SQLite. While signed out, openai-codex routes are skipped and the next route answers.";
    $("codexDisconnectBtn").style.display = connected ? "" : "none";
    $("codexDiscoverBtn").style.display = connected ? "" : "none";
    if (!connected) $("codexModelsOut").style.display = "none";
  }

  function codexPreset(modelId) {
    addPreset({
      id: ("codex-" + modelId).toLowerCase().replace(/[^a-z0-9._-]+/g, "-").slice(0, 45),
      label: "OpenAI Codex (" + modelId + ")", provider: "openai-codex", model: modelId,
      supportsVision: true, supportsTools: true, timeoutMs: 30000, enabled: true
    });
  }

  $("codexConnectBtn").addEventListener("click", async () => {
    stopCodexLogin();
    try {
      const login = await api("/api/admin/openai-codex/device/start", { method: "POST" });
      codexLogin = login;
      $("codexVerifyLink").href = login.verificationUrl;
      $("codexVerifyLink").textContent = login.verificationUrl;
      $("codexUserCode").textContent = login.userCode;
      $("codexDeviceBox").style.display = "block";
      const poll = async () => {
        if (codexLogin !== login) return;
        if (Date.now() / 1000 >= login.expiresAt) {
          stopCodexLogin();
          return toast("OpenAI sign-in timed out.", true);
        }
        try {
          const res = await api("/api/admin/openai-codex/device/poll", {
            method: "POST",
            body: JSON.stringify({ deviceAuthId: login.deviceAuthId, userCode: login.userCode }),
          });
          if (res.status === "connected") {
            stopCodexLogin();
            renderCodexConnection(res.connection);
            return toast("OpenAI / ChatGPT account connected.");
          }
          if (codexLogin === login) codexPollTimer = setTimeout(poll, Math.max(2, login.interval) * 1000);
        } catch (err) {
          stopCodexLogin();
          toast("OpenAI sign-in failed: " + err.message, true);
        }
      };
      codexPollTimer = setTimeout(poll, Math.max(2, login.interval) * 1000);
    } catch (err) { toast("OpenAI sign-in failed: " + err.message, true); }
  });
  $("codexCancelPollBtn").addEventListener("click", stopCodexLogin);
  $("codexDisconnectBtn").addEventListener("click", async () => {
    if (!confirm("Disconnect the OpenAI / ChatGPT account and delete its stored tokens?")) return;
    try {
      await api("/api/admin/openai-codex/disconnect", { method: "POST" });
      renderCodexConnection(null);
      toast("OpenAI / ChatGPT account disconnected.");
    } catch (err) { toast(err.message, true); }
  });
  $("codexDiscoverBtn").addEventListener("click", async () => {
    const box = $("codexModelsOut");
    box.style.display = "flex";
    box.textContent = "Loading models...";
    try {
      const models = (await api("/api/admin/openai-codex/models")).models || [];
      box.innerHTML = models.map((m) =>
        '<button type="button" class="btn sm" data-codex-model="' + esc(m.id) + '">+ ' + esc(m.id) + "</button>"
      ).join("") || "No models returned.";
      box.querySelectorAll("[data-codex-model]").forEach((btn) => {
        btn.addEventListener("click", () => codexPreset(btn.dataset.codexModel));
      });
    } catch (err) { box.textContent = "Discovery failed: " + err.message; }
  });

  function addPreset(route) {
    let id = route.id;
    let n = 2;
    while (modelsState.routes.some((r) => r.id === id)) { id = route.id + "-" + (n++); }
    modelsState.routes.push(Object.assign({}, route, { id }));
    renderRoutes();
  }

  $("presetNimBtn").addEventListener("click", () => addPreset({
    id: "nim-nemotron", label: "NVIDIA NIM Nemotron VL", provider: "openai-compatible",
    model: "nvidia/nemotron-3.5-super-vl-120b-a12b", baseUrl: "https://integrate.api.nvidia.com/v1",
    wireApi: "chat", apiKeyEnv: "LLM_API_KEY", supportsVision: true, supportsTools: true, timeoutMs: 20000, enabled: true
  }));
  $("presetGeminiBtn").addEventListener("click", () => addPreset({
    id: "gemini-flash", label: "Google Gemini 2.5 Flash", provider: "gemini",
    model: "gemini-2.5-flash", apiKeyEnv: "GEMINI_API_KEY",
    supportsVision: true, supportsTools: true, timeoutMs: 20000, enabled: true
  }));
  $("presetOpenAiBtn").addEventListener("click", () => addPreset({
    id: "openai-4o-mini", label: "OpenAI GPT-4o-mini", provider: "openai",
    model: "gpt-4o-mini", wireApi: "chat", apiKeyEnv: "OPENAI_API_KEY",
    supportsVision: true, supportsTools: true, timeoutMs: 20000, enabled: true
  }));
  $("presetCodexBtn").addEventListener("click", () => codexPreset("gpt-6-luna"));
  $("addRouteBtn").addEventListener("click", () => addPreset({
    id: "custom-route", label: "Custom Route", provider: "openai-compatible",
    model: "", baseUrl: "https://", wireApi: "chat", apiKeyEnv: "FALLBACK_API_KEY_1",
    supportsVision: true, supportsTools: true, timeoutMs: 20000, enabled: true
  }));

  $("toggleVaultListBtn").addEventListener("click", () => {
    const wrap = $("vaultKeysWrap");
    const hidden = wrap.style.display === "none";
    wrap.style.display = hidden ? "block" : "none";
    $("toggleVaultListBtn").textContent = hidden ? "Hide Keys" : "Show Keys";
  });
  $("toggleVaultValBtn").addEventListener("click", () => {
    const inp = $("vaultKeyValue");
    const isPw = inp.type === "password";
    inp.type = isPw ? "text" : "password";
    $("toggleVaultValBtn").textContent = isPw ? "Hide" : "Show";
  });
  $("clearVaultFormBtn").addEventListener("click", () => {
    $("vaultKeyName").value = "";
    $("vaultKeyValue").value = "";
  });
  $("saveVaultKeyBtn").addEventListener("click", async () => {
    const name = $("vaultKeyName").value.trim().toUpperCase();
    const value = $("vaultKeyValue").value.trim();
    if (!name) return toast("Key Name is required (e.g. OPENAI_API_KEY).", true);
    if (!value) return toast("Secret Value is required.", true);
    try {
      const res = await api("/api/admin/keys/" + encodeURIComponent(name), {
        method: "PUT",
        body: JSON.stringify({ value }),
      });
      $("vaultKeyName").value = name;
      $("vaultKeyValue").value = "";
      modelsState.availableKeyEnvs = res.keys || [];
      renderKeyEnvs();
      renderRoutes();
      toast('Saved API key "' + name + '" (' + (res.key?.maskedPreview || "encrypted") + ").");
    } catch (err) { toast(err.message, true); }
  });

  $("saveModelsBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/admin/models", {
        method: "PUT",
        body: JSON.stringify({
          cooldownSeconds: Number($("cooldownInput").value) || 0,
          maxRetriesPerRoute: Number($("retriesInput").value) || 0,
          routes: modelsState.routes,
        }),
      });
      toast("Saved model config!" + (res.warnings?.length ? " Warnings: " + res.warnings.join("; ") : ""));
      await loadModels();
    } catch (err) { toast(err.message, true); }
  });
  $("reloadModelsBtn").addEventListener("click", () => loadModels().catch((e) => toast(e.message, true)));
  $("resetCooldownBtn").addEventListener("click", async () => {
    try {
      await api("/api/admin/models/reset-cooldown", { method: "POST", body: JSON.stringify({}) });
      toast("All route cooldowns cleared.");
      await loadModels();
    } catch (err) { toast(err.message, true); }
  });
  $("revertModelsBtn").addEventListener("click", async () => {
    if (!confirm("Revert model routing to .env defaults?")) return;
    try {
      await api("/api/admin/models", { method: "DELETE" });
      toast("Reverted to env defaults.");
      await loadModels();
    } catch (err) { toast(err.message, true); }
  });

