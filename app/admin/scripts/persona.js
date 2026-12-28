  // ---------------------------------------------------------------------------
  // Tab 4: Persona & Sales Studio + Golden Q&A Manager + Decision Router
  // ---------------------------------------------------------------------------
  let personaPresets = {};
  let personaDefaults = {};
  let currentPersonaEnDialogues = [];
  let goldenQaItems = [];

  function fillPersonaForm(p) {
    if (!p) return;
    $("personaVersionBadge").textContent = "v: " + (p.version || "draft");
    $("personaMode").value = p.mode || "cost-saver";
    $("personaBrandName").value = p.brandName || "";
    $("personaBusinessContext").value = p.businessContext || "";
    $("personaMaxLines").value = String((p.salesPlaybook && p.salesPlaybook.maxParagraphLines) || 4);
    $("personaBotPronoun").value = (p.viRegister && p.viRegister.botPronoun) || "em";
    $("personaUserPronoun").value = (p.viRegister && p.viRegister.userPronoun) || "anh/chị";
    $("personaWarmth").value = String((p.viRegister && p.viRegister.warmthLevel) || 3);
    $("personaEmoji").value = (p.viRegister && p.viRegister.useEmoji) || "subtle";
    $("personaZalo").value = (p.contacts && p.contacts.zaloPhone) || "";
    $("personaTelegram").value = (p.contacts && p.contacts.telegramHandle) || "";
    $("personaEmail").value = (p.contacts && p.contacts.supportEmail) || "";
    $("personaDiscovery").value = (p.salesPlaybook && p.salesPlaybook.discoveryRule) || "";
    $("personaObjection").value = (p.salesPlaybook && p.salesPlaybook.objectionPlaybook) || "";
    $("personaClosing").value = (p.salesPlaybook && p.salesPlaybook.closingStyle) || "";
    $("personaBanned").value = ((p.viRegister && p.viRegister.bannedPhrases) || []).join("\n");
    $("personaGuardrails").value = (p.strictGuardrails || []).join("\n");
    $("personaGoldenVi").value = JSON.stringify(p.goldenDialoguesVi || [], null, 2);
    $("personaProductFactsVi").value = p.productFactsVi || "";
    $("personaProductFactsEn").value = p.productFactsEn || "";
    $("personaReleaseVersion").value = (p.lastKnownRelease && p.lastKnownRelease.version) || "";
    $("personaReleaseDate").value = (p.lastKnownRelease && p.lastKnownRelease.publishedAt) || "";
    currentPersonaEnDialogues = p.goldenDialoguesEn || [];
    const factsBadge = $("personaFactsBadge");
    if (factsBadge) {
      const hasOverride = Boolean(p.productFactsVi || p.productFactsEn || (p.lastKnownRelease && (p.lastKnownRelease.version || p.lastKnownRelease.publishedAt)));
      factsBadge.textContent = hasOverride ? "Đang ghi đè" : "Mặc định code";
      factsBadge.className = "badge " + (hasOverride ? "warn" : "muted");
    }
    clearDirty("persona");
  }

  async function loadPersona() {
    const data = await api("/api/admin/persona");
    personaPresets = data.presets || {};
    personaDefaults = data.defaults || {};
    fillPersonaForm(data.persona);
  }

  $("loadDefaultFactsBtn").addEventListener("click", () => {
    if (personaDefaults.productFactsVi) {
      $("personaProductFactsVi").value = personaDefaults.productFactsVi;
    }
    if (personaDefaults.lastKnownRelease) {
      $("personaReleaseVersion").value = personaDefaults.lastKnownRelease.version || "";
      $("personaReleaseDate").value = personaDefaults.lastKnownRelease.publishedAt || "";
    }
    toast("Đã nạp bảng sự thật mặc định — sửa xong bấm Save Persona để áp dụng.");
  });
  $("clearFactsOverrideBtn").addEventListener("click", () => {
    $("personaProductFactsVi").value = "";
    $("personaProductFactsEn").value = "";
    $("personaReleaseVersion").value = "";
    $("personaReleaseDate").value = "";
    toast("Đã xóa ghi đè — bấm Save Persona để quay về mặc định trong code.");
  });

  $("loadLocalMcpPresetBtn").addEventListener("click", () => {
    if (personaPresets.localMcp) {
      fillPersonaForm(personaPresets.localMcp);
      toast("Loaded Local MCP preset (click Save Persona to apply).");
    }
  });
  $("loadEnterprisePresetBtn").addEventListener("click", () => {
    if (personaPresets.enterpriseSales) {
      fillPersonaForm(personaPresets.enterpriseSales);
      toast("Loaded Enterprise Sales preset (click Save Persona to apply).");
    }
  });
  $("savePersonaBtn").addEventListener("click", async () => {
    try {
      let goldenVi = [];
      const rawGolden = $("personaGoldenVi").value.trim();
      if (rawGolden) goldenVi = JSON.parse(rawGolden);
      const relVer = $("personaReleaseVersion").value.trim();
      const relDate = $("personaReleaseDate").value.trim();
      if ((relVer && !relDate) || (!relVer && relDate)) {
        toast("Vui lòng nhập đủ cả Release Version và Ngày phát hành (hoặc để trống cả hai).", true);
        return;
      }
      const payload = {
        mode: $("personaMode").value,
        brandName: $("personaBrandName").value.trim(),
        businessContext: $("personaBusinessContext").value.trim(),
        viRegister: {
          botPronoun: $("personaBotPronoun").value.trim(),
          userPronoun: $("personaUserPronoun").value.trim(),
          warmthLevel: Number($("personaWarmth").value) || 3,
          useEmoji: $("personaEmoji").value,
          bannedPhrases: $("personaBanned").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean),
        },
        salesPlaybook: {
          discoveryRule: $("personaDiscovery").value.trim(),
          objectionPlaybook: $("personaObjection").value.trim(),
          closingStyle: $("personaClosing").value.trim(),
          maxParagraphLines: Number($("personaMaxLines").value) || 4,
        },
        contacts: {
          zaloPhone: $("personaZalo").value.trim() || undefined,
          telegramHandle: $("personaTelegram").value.trim() || undefined,
          supportEmail: $("personaEmail").value.trim() || undefined,
        },
        goldenDialoguesVi: goldenVi,
        goldenDialoguesEn: currentPersonaEnDialogues,
        strictGuardrails: $("personaGuardrails").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean),
        productFactsVi: $("personaProductFactsVi").value.trim() || undefined,
        productFactsEn: $("personaProductFactsEn").value.trim() || undefined,
        lastKnownRelease: relVer && relDate ? { version: relVer, publishedAt: relDate } : undefined,
      };
      const res = await api("/api/admin/persona", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      fillPersonaForm(res.persona);
      toast("Persona saved (version " + res.persona.version + ").");
    } catch (err) {
      toast("Failed to save persona: " + err.message, true);
    }
  });

  function renderGoldenQaTable() {
    const wrap = $("gqaTableWrap");
    if (!goldenQaItems.length) {
      wrap.innerHTML = '<div class="muted">Chưa có Golden Q&amp;A nào. Nhấn "+ Add Golden Q&amp;A" hoặc dùng nút "Dạy Bot" trong tab Conversations.</div>';
      return;
    }
    wrap.innerHTML = `
      <table class="gqa-table">
        <thead>
          <tr>
            <th>Lang / Tag</th>
            <th>Question</th>
            <th>Golden Answer</th>
            <th>Hits</th>
            <th>Status</th>
            ${can("golden:write") ? "<th>Actions</th>" : ""}
          </tr>
        </thead>
        <tbody>
          ${goldenQaItems.map((item) => `
            <tr>
              <td><span class="badge muted">${esc(item.lang)}</span> <span class="badge warn">${esc(item.tag)}</span></td>
              <td>${esc(item.questionText)}</td>
              <td>${esc(item.answerText)}</td>
              <td>${esc(item.hitCount ?? 0)}</td>
              <td><span class="badge ${item.enabled ? "ok" : "muted"}">${item.enabled ? "Enabled" : "Disabled"}</span></td>
              ${can("golden:write") ? `<td>
                <div class="row" style="gap:4px">
                  <button type="button" class="btn sm" data-gqa-act="edit" data-gqa-id="${esc(item.id)}">Edit</button>
                  <button type="button" class="btn sm danger" data-gqa-act="del" data-gqa-id="${esc(item.id)}">Del</button>
                </div>
              </td>` : ""}
            </tr>
          `).join("")}
        </tbody>
      </table>`;

    wrap.querySelectorAll("[data-gqa-act]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const act = btn.dataset.gqaAct;
        const id = btn.dataset.gqaId;
        const found = goldenQaItems.find((x) => x.id === id);
        if (act === "edit" && found) {
          $("gqaEditId").value = found.id;
          $("gqaLang").value = found.lang || "vi";
          $("gqaTag").value = found.tag || "general";
          $("gqaEnabled").checked = found.enabled !== false;
          $("gqaQuestion").value = found.questionText || "";
          $("gqaAnswer").value = found.answerText || "";
          $("gqaFormBox").style.display = "block";
        } else if (act === "del") {
          if (!confirm("Delete this Golden Q&A entry?")) return;
          try {
            await api("/api/admin/golden-qa/" + encodeURIComponent(id), { method: "DELETE" });
            toast("Deleted Golden Q&A.");
            await loadGoldenQa();
          } catch (err) { toast(err.message, true); }
        }
      });
    });
  }

  async function loadGoldenQa() {
    const data = await api("/api/admin/golden-qa?all=1");
    goldenQaItems = data.items || [];
    $("gqaCountBadge").textContent = (data.count ?? 0) + " active";
    renderGoldenQaTable();
  }

  $("reloadGqaBtn").addEventListener("click", () => loadGoldenQa().catch((e) => toast(e.message, true)));
  $("newGqaBtn").addEventListener("click", () => {
    $("gqaEditId").value = "";
    $("gqaLang").value = "vi";
    $("gqaTag").value = "general";
    $("gqaEnabled").checked = true;
    $("gqaQuestion").value = "";
    $("gqaAnswer").value = "";
    $("gqaFormBox").style.display = "block";
  });
  $("cancelGqaBtn").addEventListener("click", () => {
    $("gqaFormBox").style.display = "none";
  });
  $("saveGqaBtn").addEventListener("click", async () => {
    const id = $("gqaEditId").value.trim();
    const payload = {
      lang: $("gqaLang").value,
      tag: $("gqaTag").value,
      enabled: $("gqaEnabled").checked,
      questionText: $("gqaQuestion").value.trim(),
      answerText: $("gqaAnswer").value.trim(),
    };
    if (!payload.questionText || !payload.answerText) {
      return toast("Question and Golden Answer are required.", true);
    }
    try {
      if (id) {
        await api("/api/admin/golden-qa/" + encodeURIComponent(id), {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        toast("Updated Golden Q&A.");
      } else {
        await api("/api/admin/golden-qa", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        toast("Created Golden Q&A.");
      }
      $("gqaFormBox").style.display = "none";
      await loadGoldenQa();
    } catch (err) { toast(err.message, true); }
  });

  function syncDecisionFieldVisibility() {
    const provider = $("decProvider").value;
    $("decEndpointField").style.display = provider === "typesafe-jev" ? "" : "none";
    $("decApiKeyEnvField").style.display = provider === "typesafe-jev" ? "" : "none";
    const badge = $("decProviderBadge");
    if (badge) {
      badge.textContent = provider;
      badge.className = "badge " + (provider === "typesafe-jev" ? "ok" : "muted");
    }
  }

  $("decProvider").addEventListener("change", syncDecisionFieldVisibility);

  async function loadDecisionConfig() {
    const data = await api("/api/admin/decision-router");
    const c = data.config || {};
    $("decProvider").value = c.provider === "typesafe-jev" ? "typesafe-jev" : "heuristic";
    $("decEndpoint").value = c.endpoint || "typesafe";
    $("decApiKeyEnv").value = c.apiKeyEnv || "TYPESAFE_API_KEY";
    $("decCloserThreshold").value = String(c.closerThreshold ?? 0.35);
    $("decTimeoutMs").value = String(c.timeoutMs ?? 650);
    syncDecisionFieldVisibility();
  }

  $("saveDecisionCfgBtn").addEventListener("click", async () => {
    try {
      const provider = $("decProvider").value;
      const payload = {
        provider,
        closerThreshold: Number($("decCloserThreshold").value) || 0.35,
        timeoutMs: Math.max(150, Math.min(3000, Number($("decTimeoutMs").value) || 650)),
      };
      if (provider === "typesafe-jev") {
        payload.endpoint = $("decEndpoint").value;
        payload.apiKeyEnv = $("decApiKeyEnv").value.trim() || undefined;
      }
      const res = await api("/api/admin/decision-router", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      if (res && res.config) {
        $("decTimeoutMs").value = String(res.config.timeoutMs ?? 650);
      }
      toast("Decision router config saved.");
    } catch (err) { toast(err.message, true); }
  });

  $("runDecisionTestBtn").addEventListener("click", async () => {
    const query = $("decTestQuery").value.trim();
    if (!query) return toast("Nhập câu hỏi để test trước.", true);
    try {
      const res = await api("/api/admin/decision-router/test", {
        method: "POST",
        body: JSON.stringify({ query, lang: "vi", mode: "sales-pro" }),
      });
      const out = $("decTestResult");
      out.style.display = "block";
      out.textContent = JSON.stringify({ effectiveTier: res.effectiveTier, outcome: res.outcome }, null, 2);
    } catch (err) { toast(err.message, true); }
  });

