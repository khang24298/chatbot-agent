  // ---------------------------------------------------------------------------
  // Tab 2: Knowledge Base Docs
  // ---------------------------------------------------------------------------
  let kbBases = [];
  const baseName = (id) => (kbBases.find((b) => b.id === id) || { name: id }).name;
  const options = (items, selected) => items.map(([value, label]) =>
    '<option value="' + esc(value) + '"' + (value === selected ? " selected" : "") + ">" + esc(label) + "</option>").join("");

  // The base a document is in may be gone (a Drive file came back), so it is always offered.
  function fillDocAccess(selected) {
    const items = kbBases.map((b) => [b.id, b.name]);
    if (!kbBases.some((b) => b.id === selected)) items.push([selected, selected]);
    $("docAccess").innerHTML = options(items, selected);
  }
  const newDocBase = () => $("kbBaseFilter").value || "public";

  async function loadKbBases() {
    kbBases = (await api("/api/admin/kb/bases")).bases || [];
    const filter = $("kbBaseFilter").value;
    $("kbBaseFilter").innerHTML = options(
      [["", "Tất cả"], ...kbBases.map((b) => [b.id, b.name + " (" + b.docCount + ")"])], filter);
    fillDocAccess($("docAccess").value || newDocBase());
    fillHotPolicyOptions($("hotPolicyId").value || "public");
    updateBaseButtons();
    renderAgentBases();
    renderRoleBases();
  }

  function updateBaseButtons() {
    const base = kbBases.find((b) => b.id === $("kbBaseFilter").value);
    $("renameBaseBtn").disabled = !base;
    $("deleteBaseBtn").disabled = !base || base.builtin;
    $("openCopyDocsBtn").disabled = !base;
    const nsBadge = $("kbBaseNsBadge");
    if (base) {
      const ns = base.vectorNamespace || "kb";
      nsBadge.textContent = "ns: " + ns + (base.embeddingModel ? " · " + base.embeddingModel : "");
      nsBadge.className = "badge " + (ns !== "kb" ? "ok" : "muted");
      nsBadge.style.display = "inline-flex";
    } else {
      nsBadge.style.display = "none";
    }
    if (!base) $("copyDocsBox").style.display = "none";
  }

  function renderKbList() {
    const list = $("kbList");
    const filter = $("kbBaseFilter").value;
    const q = ($("kbSearchInput") ? $("kbSearchInput").value : "").trim().toLowerCase();
    let docs = filter ? kbDocs.filter((d) => d.accessPolicy === filter) : kbDocs;
    if (q) {
      docs = docs.filter((d) =>
        (d.name || "").toLowerCase().includes(q) ||
        (d.sourceId || "").toLowerCase().includes(q) ||
        (d.category || "").toLowerCase().includes(q) ||
        (d.lang || "").toLowerCase().includes(q)
      );
    }
    if (!docs.length) {
      list.innerHTML = '<div class="muted">' + (q ? "Không tìm thấy tài liệu khớp từ khóa." : filter ? "Kho này chưa có tài liệu." : "Chưa có tài liệu nào.") + "</div>";
      return;
    }
    list.innerHTML = docs.map((d) => `
      <div class="list-item ${d.sourceId === selectedDocId ? "selected" : ""}" data-doc-id="${esc(d.sourceId)}">
        <div class="row between"><strong>${esc(d.name)}</strong><div class="row" style="gap:4px">${d.accessPolicy === "public" ? "" : '<span class="badge warn">' + esc(baseName(d.accessPolicy)) + "</span>"}<span class="badge muted">${esc(d.chunkCount)} chunks</span></div></div>
        <div class="muted">${esc(d.sourceId)} · ${esc(d.lang)} · ${esc(d.category)} · ${esc(d.provider)}</div>
      </div>`).join("");

    list.querySelectorAll(".list-item").forEach((el) => {
      el.addEventListener("click", () => loadKbDocDetail(el.dataset.docId));
    });
  }
  if ($("kbSearchInput")) $("kbSearchInput").addEventListener("input", renderKbList);

  async function loadKbDocs() {
    const [data] = await Promise.all([api("/api/admin/kb/docs"), loadKbBases()]);
    kbDocs = data.docs || [];
    $("kbMetaSummary").textContent = "kbVersion=" + (data.kbVersion || "-") + " · " + kbDocs.length + " docs";
    renderKbList();
  }

  async function loadKbDocDetail(sourceId) {
    try {
      const doc = await api("/api/admin/kb/docs/" + encodeURIComponent(sourceId));
      selectedDocId = doc.sourceId;
      $("docSourceId").value = doc.sourceId;
      $("docSourceId").readOnly = true;
      $("docName").value = doc.name;
      $("docLang").value = doc.lang;
      $("docCategory").value = doc.category;
      fillDocAccess(doc.accessPolicy || "public");
      $("docContent").value = doc.content;
      $("docReconstructedNote").style.display = doc.reconstructed ? "block" : "none";
      $("docStats").textContent = doc.content.length + " chars · " + doc.chunkCount + " chunks";
      renderKbList();
    } catch (err) { toast(err.message, true); }
  }

  $("newDocBtn").addEventListener("click", () => {
    selectedDocId = null;
    $("docSourceId").value = "admin-doc-" + Date.now().toString(36);
    $("docSourceId").readOnly = false;
    $("docName").value = "";
    $("docLang").value = "bilingual";
    $("docCategory").value = "general";
    fillDocAccess(newDocBase());
    $("docContent").value = "";
    $("docReconstructedNote").style.display = "none";
    $("docStats").textContent = "New document";
    renderKbList();
  });

  $("uploadDocInput").addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    const text = await file.text();
    const slug = file.name.toLowerCase().replace(/\.(md|markdown|txt)$/i, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "uploaded-doc";
    if (!selectedDocId) {
      $("docSourceId").value = "admin-" + slug;
      $("docSourceId").readOnly = false;
    }
    if (!$("docName").value.trim()) $("docName").value = file.name;
    $("docContent").value = text;
    $("docStats").textContent = text.length + " chars (unsaved)";
    e.target.value = "";
  });

  $("saveDocBtn").addEventListener("click", async () => {
    const sourceId = $("docSourceId").value.trim();
    if (!sourceId) return toast("Source ID is required.", true);
    try {
      const res = await api("/api/admin/kb/docs/" + encodeURIComponent(sourceId), {
        method: "PUT",
        body: JSON.stringify({
          name: $("docName").value.trim(),
          lang: $("docLang").value,
          category: $("docCategory").value,
          content: $("docContent").value,
          // Saving over a document that was never loaded may restrict it, never open it up.
          accessPolicy: $("docAccess").value === "internal" || sourceId === selectedDocId || !kbDocs.some((d) => d.sourceId === sourceId) ? $("docAccess").value : undefined,
        }),
      });
      selectedDocId = res.sourceId;
      $("docSourceId").readOnly = true;
      $("docReconstructedNote").style.display = "none";
      toast("Saved & re-indexed " + res.chunkCount + " chunks (kbVersion=" + res.kbVersion + ").");
      await loadKbDocs();
    } catch (err) { toast(err.message, true); }
  });

  $("deleteDocBtn").addEventListener("click", async () => {
    const sourceId = $("docSourceId").value.trim();
    if (!sourceId) return;
    if (!confirm("Delete KB doc '" + sourceId + "' and remove its vectors?")) return;
    try {
      await api("/api/admin/kb/docs/" + encodeURIComponent(sourceId), { method: "DELETE" });
      selectedDocId = null;
      $("docSourceId").value = "";
      $("docSourceId").readOnly = false;
      $("docName").value = "";
      $("docContent").value = "";
      toast("Deleted KB doc.");
      await loadKbDocs();
    } catch (err) { toast(err.message, true); }
  });

  $("reindexAllBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/admin/kb/reindex", { method: "POST" });
      toast("Reindexed " + res.indexed + " chunks.");
    } catch (err) { toast(err.message, true); }
  });

  $("syncDriveBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/admin/kb/sync", { method: "POST", body: JSON.stringify({ force: false }) });
      toast("Drive sync done (kbVersion=" + (res.kbVersion || "-") + ").");
      await loadKbDocs();
    } catch (err) { toast(err.message, true); }
  });
  $("reloadKbBtn").addEventListener("click", () => loadKbDocs().catch((e) => toast(e.message, true)));

  $("kbBaseFilter").addEventListener("change", () => {
    $("copyDocsBox").style.display = "none";
    updateBaseButtons();
    renderKbList();
    if (!selectedDocId) fillDocAccess(newDocBase());
  });
  $("newBaseBtn").addEventListener("click", () => {
    $("copyDocsBox").style.display = "none";
    const box = $("newBaseBox");
    const opening = box.style.display === "none";
    box.style.display = opening ? "block" : "none";
    if (opening) {
      $("newBaseName").value = "";
      $("newBaseEmbedding").value = "";
      $("newBaseIsolated").checked = false;
      $("newBaseName").focus();
    }
  });
  $("closeNewBaseBtn").addEventListener("click", () => { $("newBaseBox").style.display = "none"; });
  $("createBaseConfirmBtn").addEventListener("click", async () => {
    const name = $("newBaseName").value.trim();
    if (!name) return toast("Nhập tên kho tài liệu mới.", true);
    const isolatedVector = $("newBaseIsolated").checked;
    const embeddingModel = $("newBaseEmbedding").value.trim() || null;
    try {
      const res = await api("/api/admin/kb/bases", {
        method: "POST",
        body: JSON.stringify({ name, isolatedVector, embeddingModel }),
      });
      $("newBaseBox").style.display = "none";
      await loadKbBases();
      $("kbBaseFilter").value = res.id;
      $("kbBaseFilter").dispatchEvent(new Event("change"));
      toast('Đã tạo kho "' + name + '"' + (isolatedVector ? " (vector namespace riêng: kb:" + res.id + ")" : "") + ".");
    } catch (err) { toast(err.message, true); }
  });
  $("renameBaseBtn").addEventListener("click", async () => {
    const base = kbBases.find((b) => b.id === $("kbBaseFilter").value);
    const name = base && (prompt("Tên kho tài liệu", base.name) || "").trim();
    if (!name || name === base.name) return;
    try {
      await api("/api/admin/kb/bases/" + encodeURIComponent(base.id), {
        method: "PUT", body: JSON.stringify({ name, description: base.description }),
      });
      await loadKbDocs();
    } catch (err) { toast(err.message, true); }
  });
  $("deleteBaseBtn").addEventListener("click", async () => {
    const base = kbBases.find((b) => b.id === $("kbBaseFilter").value);
    if (!base || !confirm('Xóa kho "' + base.name + '"?')) return;
    try {
      await api("/api/admin/kb/bases/" + encodeURIComponent(base.id), { method: "DELETE" });
      $("kbBaseFilter").value = "";
      await loadKbDocs();
      toast("Đã xóa kho.");
    } catch (err) { toast(err.message, true); }
  });
  $("openCopyDocsBtn").addEventListener("click", () => {
    const target = $("kbBaseFilter").value;
    const docs = kbDocs.filter((d) => d.accessPolicy !== target);
    $("copyDocsList").innerHTML = docs.length
      ? docs.map((d) => '<label class="check"><input type="checkbox" value="' + esc(d.sourceId) + '" /> ' + esc(d.name) +
          ' <span class="muted">' + esc(baseName(d.accessPolicy)) + "</span></label>").join("")
      : '<div class="muted">Các kho khác chưa có tài liệu.</div>';
    $("copyDocsBox").style.display = "block";
  });
  $("closeCopyDocsBtn").addEventListener("click", () => { $("copyDocsBox").style.display = "none"; });
  $("copyDocsBtn").addEventListener("click", async () => {
    const sourceIds = checkedValues("copyDocsList");
    if (!sourceIds.length) return toast("Chưa chọn tài liệu nào.", true);
    $("copyDocsBtn").disabled = true;
    try {
      const res = await api("/api/admin/kb/bases/" + encodeURIComponent($("kbBaseFilter").value) + "/copy", {
        method: "POST", body: JSON.stringify({ sourceIds }),
      });
      $("copyDocsBox").style.display = "none";
      await loadKbDocs();
      toast("Đã chép " + res.copied.length + " tài liệu." +
        (res.skipped.length ? " Bỏ qua " + res.skipped.length + " tài liệu đã chép trước đó." : ""));
    } catch (err) { toast(err.message, true); }
    finally { $("copyDocsBtn").disabled = false; }
  });

  // ---------------------------------------------------------------------------
  // Tab 2B: Hot-Data (Non-Vector Live Context)
  // ---------------------------------------------------------------------------
  let hotSources = [];
  let selectedHotId = null;
  let activeHotTagFilter = "";
  let pendingHotFile = null;

  function switchKbSubTab(sub) {
    $("kbSubRag").style.display = sub === "rag" ? "block" : "none";
    $("kbSubHot").style.display = sub === "hot" ? "block" : "none";
    $("subTabRagBtn").classList.toggle("primary", sub === "rag");
    $("subTabHotBtn").classList.toggle("primary", sub === "hot");
    if (sub === "hot") loadHotData().catch((e) => toast(e.message, true));
  }
  $("subTabRagBtn").addEventListener("click", () => switchKbSubTab("rag"));
  $("subTabHotBtn").addEventListener("click", () => switchKbSubTab("hot"));

  function updateHotModeSections() {
    const mode = $("hotInputMode").value;
    $("hotUrlSection").style.display = mode === "url" ? "block" : "none";
    $("hotFileSection").style.display = mode === "file" ? "block" : "none";
    $("hotWebhookSection").style.display = mode === "webhook" ? "block" : "none";
    const idVal = $("hotId").value.trim() || "<id>";
    $("hotWebhookUrlDisplay").value = location.origin + "/api/hot-data/webhook/" + encodeURIComponent(idVal);
  }
  $("hotInputMode").addEventListener("change", updateHotModeSections);
  $("hotId").addEventListener("input", updateHotModeSections);

  async function loadHotData() {
    const data = await api("/api/admin/hot-data");
    hotSources = data.sources || [];
    $("hotMetaSummary").textContent =
      "hotVersion=" + (data.hotVersion || "h0") +
      " · always=" + (data.activeAlwaysChars || 0) + "/" + (data.maxTotalChars || 8000) + " chars";
    renderHotTagFilters();
    renderHotList();
  }

  function renderHotTagFilters() {
    const tags = Array.from(new Set(hotSources.flatMap((s) => s.tags || []))).sort();
    const wrap = $("hotTagFilters");
    if (tags.length === 0) { wrap.innerHTML = ""; return; }
    wrap.innerHTML =
      '<button class="btn sm ' + (activeHotTagFilter === "" ? "primary" : "") + '" data-hot-tag="">All (' + hotSources.length + ')</button>' +
      tags.map((t) => '<button class="btn sm ' + (activeHotTagFilter === t ? "primary" : "") + '" data-hot-tag="' + esc(t) + '">#' + esc(t) + '</button>').join("");
    wrap.querySelectorAll("[data-hot-tag]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeHotTagFilter = btn.dataset.hotTag || "";
        renderHotTagFilters();
        renderHotList();
      });
    });
  }

  function fillHotPolicyOptions(selected) {
    const el = $("hotPolicyId");
    if (!el) return;
    const target = selected || "public";
    const items = kbBases.length
      ? kbBases.filter((b) => b.assignable).map((b) => [b.id, b.name])
      : [["public", "Kho chung (public)"]];
    if (!items.some(([id]) => id === target)) items.push([target, target]);
    el.innerHTML = options(items, target);
  }

  function renderHotList() {
    const box = $("hotList");
    const filtered = activeHotTagFilter
      ? hotSources.filter((s) => (s.tags || []).includes(activeHotTagFilter))
      : hotSources;
    if (filtered.length === 0) {
      box.innerHTML = '<div class="muted">No hot-data sources yet. Click "+ Add Hot-Data" to attach a Google Sheet, Excel/CSV file, or Webhook.</div>';
      return;
    }
    box.innerHTML = filtered.map((s) => {
      const active = s.id === selectedHotId ? " selected" : "";
      const errBadge = s.lastError ? ' <span class="badge err">ERR</span>' : "";
      const modeBadge = '<span class="badge ' + (s.enabled ? "ok" : "muted") + '">' + esc(s.injectMode) + '</span>';
      const policyId = s.policyId || "public";
      const policyBadge = '<span class="badge ' + (policyId !== "public" ? "warn" : "muted") + '">KB: ' + esc(baseName(policyId)) + '</span>';
      const tagsHtml = (s.tags || []).map((t) => '<span class="badge muted">#' + esc(t) + '</span>').join(" ");
      return '<div class="list-item' + active + '" data-hot-id="' + esc(s.id) + '">' +
        '<div><strong>' + esc(s.name) + '</strong>' + errBadge + '</div>' +
        '<div class="muted" style="font-size:12px">' + esc(s.id) + ' · ' + esc(s.inputMode) + '/' + esc(s.detectedFormat) + ' · ' + s.cachedChars + ' chars</div>' +
        '<div style="margin-top:4px">' + modeBadge + ' ' + policyBadge + ' ' + tagsHtml + '</div>' +
      '</div>';
    }).join("");
    box.querySelectorAll("[data-hot-id]").forEach((el) => {
      el.addEventListener("click", () => selectHotSource(el.dataset.hotId));
    });
  }

  async function selectHotSource(id) {
    try {
      const s = await api("/api/admin/hot-data/" + encodeURIComponent(id));
      selectedHotId = s.id;
      pendingHotFile = null;
      $("hotId").value = s.id;
      $("hotId").readOnly = true;
      $("hotName").value = s.name;
      $("hotInputMode").value = s.inputMode;
      $("hotTags").value = (s.tags || []).join(", ");
      $("hotInjectMode").value = s.injectMode;
      $("hotCachePolicy").value = s.cachePolicy;
      $("hotLang").value = s.lang;
      $("hotRefreshMin").value = s.refreshIntervalMinutes;
      fillHotPolicyOptions(s.policyId || "public");
      $("hotKeywords").value = (s.triggerKeywords || []).join(", ");
      $("hotMaxChars").value = s.maxChars;
      $("hotEnabled").checked = Boolean(s.enabled);
      $("hotUrl").value = (s.sourceConfig && s.sourceConfig.url) || "";
      $("hotSelector").value = (s.sourceConfig && (s.sourceConfig.sheetName || s.sourceConfig.jsonPath)) || "";
      $("hotUseSa").checked = Boolean(s.sourceConfig && s.sourceConfig.useServiceAccount);
      $("hotFileNameLabel").textContent = (s.sourceConfig && s.sourceConfig.fileName) || "No file chosen";
      $("hotWebhookAdapter").value = (s.sourceConfig && s.sourceConfig.webhookAdapter) || "auto";
      $("hotWebhookSecretEnv").value = (s.sourceConfig && s.sourceConfig.webhookSecretEnv) || "HOT_DATA_WEBHOOK_SECRET";
      $("hotUpdateMode").value = (s.sourceConfig && s.sourceConfig.updateMode) || "replace";
      $("hotContentPreview").value = s.cachedContent || "";
      $("hotStats").textContent = (s.cachedContent || "").length + " chars · " + s.rowCount + " rows" + (s.lastError ? " · ERR: " + s.lastError : "");
      updateHotModeSections();
      renderHotList();
    } catch (err) { toast(err.message, true); }
  }

  $("newHotBtn").addEventListener("click", () => {
    selectedHotId = null;
    pendingHotFile = null;
    $("hotId").value = "hot-" + Date.now().toString(36);
    $("hotId").readOnly = false;
    $("hotName").value = "";
    $("hotInputMode").value = "url";
    $("hotTags").value = "pricing";
    $("hotInjectMode").value = "always";
    $("hotCachePolicy").value = "versioned";
    $("hotLang").value = "bilingual";
    $("hotRefreshMin").value = "15";
    fillHotPolicyOptions("public");
    $("hotKeywords").value = "";
    $("hotMaxChars").value = "4000";
    $("hotEnabled").checked = true;
    $("hotUrl").value = "";
    $("hotSelector").value = "";
    $("hotUseSa").checked = false;
    $("hotFileNameLabel").textContent = "No file chosen";
    $("hotContentPreview").value = "";
    $("hotStats").textContent = "New hot-data source";
    updateHotModeSections();
    renderHotList();
  });

  $("previewHotUrlBtn").addEventListener("click", async () => {
    const url = $("hotUrl").value.trim();
    if (!url) return toast("Enter a URL first.", true);
    try {
      const sel = $("hotSelector").value.trim();
      const res = await api("/api/admin/hot-data/preview", {
        method: "POST",
        body: JSON.stringify({
          url,
          useServiceAccount: $("hotUseSa").checked,
          sheetName: sel && !sel.includes(".") ? sel : undefined,
          jsonPath: sel && sel.includes(".") ? sel : undefined,
          maxChars: Number($("hotMaxChars").value) || 4000,
        }),
      });
      $("hotContentPreview").value = res.previewMarkdown || "";
      $("hotStats").textContent = "Preview OK: " + res.detectedFormat + " · " + res.rowCount + " rows · " + res.chars + " chars";
      toast("Read & previewed (" + res.detectedFormat + ").");
    } catch (err) { toast(err.message, true); }
  });

  $("hotFileInput").addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    $("hotFileNameLabel").textContent = file.name + " (" + Math.round(file.size / 1024) + " KB)";
    const buf = await file.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let bin = "";
    for (let i = 0; i < bytes.length; i += 1) bin += String.fromCharCode(bytes[i]);
    const b64 = btoa(bin);
    pendingHotFile = { fileName: file.name, contentBase64: b64 };
    try {
      const res = await api("/api/admin/hot-data/preview", {
        method: "POST",
        body: JSON.stringify({
          fileName: file.name,
          contentBase64: b64,
          maxChars: Number($("hotMaxChars").value) || 4000,
        }),
      });
      $("hotContentPreview").value = res.previewMarkdown || "";
      if (!$("hotName").value.trim()) $("hotName").value = file.name;
      $("hotStats").textContent = "Parsed " + res.detectedFormat + " · " + res.rowCount + " rows · " + res.chars + " chars (unsaved)";
      toast("File parsed (" + res.detectedFormat + "). Click Save to persist.");
    } catch (err) { toast(err.message, true); }
    e.target.value = "";
  });

  $("saveHotBtn").addEventListener("click", async () => {
    const id = $("hotId").value.trim();
    if (!id) return toast("Hot-Data ID is required.", true);
    const mode = $("hotInputMode").value;
    const sel = $("hotSelector").value.trim();
    const tags = $("hotTags").value.split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
    const triggerKeywords = $("hotKeywords").value.split(",").map((s) => s.trim()).filter(Boolean);
    const sourceConfig = {};
    if (mode === "url") {
      sourceConfig.url = $("hotUrl").value.trim();
      sourceConfig.useServiceAccount = $("hotUseSa").checked;
      if (sel) {
        if (sel.includes(".")) sourceConfig.jsonPath = sel;
        else sourceConfig.sheetName = sel;
      }
    } else if (mode === "webhook") {
      sourceConfig.webhookEnabled = true;
      sourceConfig.webhookAdapter = $("hotWebhookAdapter").value;
      sourceConfig.webhookSecretEnv = $("hotWebhookSecretEnv").value;
      sourceConfig.updateMode = $("hotUpdateMode").value;
    } else if (mode === "file" && pendingHotFile) {
      sourceConfig.fileName = pendingHotFile.fileName;
    }

    try {
      const body = {
        name: $("hotName").value.trim(),
        policyId: $("hotPolicyId").value || "public",
        inputMode: mode,
        tags,
        lang: $("hotLang").value,
        injectMode: $("hotInjectMode").value,
        triggerKeywords,
        cachePolicy: $("hotCachePolicy").value,
        sourceConfig,
        maxChars: Number($("hotMaxChars").value) || 4000,
        refreshIntervalMinutes: Number($("hotRefreshMin").value) || 0,
        enabled: $("hotEnabled").checked,
        syncNow: mode === "url",
      };
      if (mode === "file" && !pendingHotFile) {
        body.inlineContent = $("hotContentPreview").value;
      }
      const res = await api("/api/admin/hot-data/" + encodeURIComponent(id), {
        method: "PUT",
        body: JSON.stringify(body),
      });
      if (mode === "file" && pendingHotFile) {
        await api("/api/admin/hot-data/" + encodeURIComponent(id) + "/upload", {
          method: "POST",
          body: JSON.stringify(pendingHotFile),
        });
        pendingHotFile = null;
      }
      selectedHotId = id;
      $("hotId").readOnly = true;
      toast("Saved hot-data (hotVersion=" + (res.hotVersion || "-") + ").");
      await loadHotData();
      await selectHotSource(id);
    } catch (err) { toast(err.message, true); }
  });

  $("syncOneHotBtn").addEventListener("click", async () => {
    const id = $("hotId").value.trim();
    if (!id) return;
    try {
      const res = await api("/api/admin/hot-data/" + encodeURIComponent(id) + "/sync", { method: "POST" });
      toast(res.changed ? "Synced & updated (hotVersion=" + res.hotVersion + ")." : "Checked: no changes.");
      await loadHotData();
      await selectHotSource(id);
    } catch (err) { toast(err.message, true); }
  });

  $("syncAllHotBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/admin/hot-data/sync-all", { method: "POST" });
      toast("Synced " + res.checked + " links (" + res.updated + " updated, " + res.failed + " failed).");
      await loadHotData();
    } catch (err) { toast(err.message, true); }
  });

  $("copyHotTagBtn").addEventListener("click", async () => {
    const tags = $("hotTags").value.split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
    const ref = tags[0] || $("hotId").value.trim() || "pricing";
    const snippet = "{{hot:" + ref + "}}";
    try { await navigator.clipboard.writeText(snippet); toast("Copied " + snippet); }
    catch { toast("Snippet: " + snippet); }
  });

  $("deleteHotBtn").addEventListener("click", async () => {
    const id = $("hotId").value.trim();
    if (!id) return;
    if (!confirm("Delete hot-data source '" + id + "'?")) return;
    try {
      await api("/api/admin/hot-data/" + encodeURIComponent(id), { method: "DELETE" });
      selectedHotId = null;
      $("hotId").value = "";
      $("hotId").readOnly = false;
      $("hotContentPreview").value = "";
      toast("Deleted hot-data source.");
      await loadHotData();
    } catch (err) { toast(err.message, true); }
  });

  $("reloadHotBtn").addEventListener("click", () => loadHotData().catch((e) => toast(e.message, true)));

