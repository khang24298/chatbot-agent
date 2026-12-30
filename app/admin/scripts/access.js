  // ---------------------------------------------------------------------------
  // Tab 5: Access keys & audit log
  // ---------------------------------------------------------------------------
  const fmtTime = (t) => (t ? esc(t.replace("T", " ").slice(0, 19)) + " UTC" : "-");
  let auditEntries = [];
  let auditNextBefore = null;

  async function loadAccessKeys() {
    const data = await api("/api/admin/access/keys");
    const keys = data.keys || [];
    const wrap = $("accessKeysWrap");
    if (!keys.length) {
      wrap.innerHTML = '<div class="muted">Chưa có key nào. ADMIN_API_KEY trong .env vẫn là owner.</div>';
      return;
    }
    wrap.innerHTML = '<table class="gqa-table"><thead><tr><th>Name</th><th>Role</th><th>Key</th><th>Created</th><th>Last used</th><th></th></tr></thead><tbody>' +
      keys.map((k) =>
        "<tr><td>" + esc(k.name) + "</td>" +
        '<td><span class="badge muted">' + esc(k.role) + "</span></td>" +
        "<td><code>" + esc(k.keyPrefix) + "…</code></td>" +
        "<td>" + fmtTime(k.createdAt) + '<div class="muted">' + esc(k.createdBy) + "</div></td>" +
        "<td>" + fmtTime(k.lastUsedAt) + "</td>" +
        "<td>" + (k.revokedAt
          ? '<span class="badge err">Revoked</span>'
          : '<button type="button" class="btn sm danger" data-revoke-id="' + esc(k.id) + '" data-revoke-name="' + esc(k.name) + '">Revoke</button>') +
        "</td></tr>"
      ).join("") + "</tbody></table>";
    wrap.querySelectorAll("[data-revoke-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm('Revoke key "' + btn.dataset.revokeName + '"? Key này ngừng hoạt động ngay.')) return;
        try {
          await api("/api/admin/access/keys/" + encodeURIComponent(btn.dataset.revokeId), { method: "DELETE" });
          toast("Key revoked.");
          await loadAccessKeys();
          await loadAudit();
        } catch (err) { toast(err.message, true); }
      });
    });
  }

  function renderAudit() {
    const wrap = $("auditWrap");
    $("moreAuditBtn").style.display = auditNextBefore ? "inline-flex" : "none";
    if (!auditEntries.length) {
      wrap.innerHTML = '<div class="muted">No entries yet.</div>';
      return;
    }
    wrap.innerHTML = '<table class="gqa-table"><thead><tr><th>Time</th><th>Who</th><th>Action</th><th>Target</th><th>Status</th></tr></thead><tbody>' +
      auditEntries.map((e) =>
        "<tr><td>" + fmtTime(e.at) + "</td>" +
        "<td>" + esc(e.actorName) + ' <span class="badge muted">' + esc(e.role) + "</span></td>" +
        "<td><code>" + esc(e.action) + "</code></td>" +
        "<td><code>" + esc(e.target) + "</code></td>" +
        '<td><span class="badge ' + (e.status < 400 ? "ok" : "err") + '">' + esc(e.status) + "</span></td></tr>"
      ).join("") + "</tbody></table>";
  }

  async function loadAudit(older) {
    const query = older && auditNextBefore ? "&before=" + encodeURIComponent(auditNextBefore) : "";
    const data = await api("/api/admin/access/audit?limit=50" + query);
    auditEntries = older ? auditEntries.concat(data.entries || []) : data.entries || [];
    auditNextBefore = data.nextBefore;
    renderAudit();
  }

  function hideNewToken() {
    $("newTokenValue").textContent = "";
    $("newTokenBox").style.display = "none";
  }

  $("createAccessKeyBtn").addEventListener("click", async () => {
    const name = $("accessKeyName").value.trim();
    if (!name) return toast("Name is required.", true);
    try {
      const res = await api("/api/admin/access/keys", {
        method: "POST",
        body: JSON.stringify({ name, role: $("accessKeyRole").value }),
      });
      $("newTokenValue").textContent = res.token;
      $("newTokenBox").style.display = "block";
      $("accessKeyName").value = "";
      await loadAccessKeys();
      if (can("audit:read")) await loadAudit();
    } catch (err) { toast(err.message, true); }
  });
  $("copyTokenBtn").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText($("newTokenValue").textContent); toast("Copied key."); }
    catch { toast("Không copy tự động được — hãy bôi đen và copy.", true); }
  });
  $("hideTokenBtn").addEventListener("click", hideNewToken);
  $("reloadAuditBtn").addEventListener("click", () => loadAudit().catch((e) => toast(e.message, true)));
  $("moreAuditBtn").addEventListener("click", () => loadAudit(true).catch((e) => toast(e.message, true)));

  // Drop whatever a previous, more privileged key had on screen.
  function clearPrivilegedViews() {
    hideNewToken();
    stopCodexLogin();
    renderCodexConnection(null);
    ["accessKeysWrap", "auditWrap", "convList", "vaultKeysWrap", "kbList", "gqaTableWrap", "channelsWrap", "agentList", "convChannel", "roleList", "userRolesTableWrap", "rolePreviewOut"].forEach((id) => { $(id).innerHTML = ""; });
    $("convDetailPane").innerHTML = '<div class="muted">Select a conversation on the left to inspect transcript and resolve flagged issues.</div>';
    $("flaggedBadge").style.display = "none";
    if ($("learningBadge")) $("learningBadge").style.display = "none";
    if ($("learnProposalList")) $("learnProposalList").innerHTML = "";
    if ($("learnDetailPane")) {
      $("learnDetailPane").innerHTML = '<div class="empty-state"><strong>Chọn một đề xuất bên trái</strong><span>Xem chẩn đoán, bằng chứng hội thoại, chỉnh sửa nội dung đề xuất và duyệt áp dụng hoặc hoàn tác.</span></div>';
    }
    selectedProposalId = null;
    closeChannelForm();
    closeAgentForm();
    closeRoleForm();
    chatRoles = [];
    channelUserRoles = [];
    $("agentInstructions").value = "";
    $("docContent").value = "";
    selectedDocId = null;
    selectedSessionId = null;
  }

  async function connectAll() {
    apiKey = apiKeyInput.value.trim();
    if (!apiKey) return toast("Enter ADMIN_API_KEY first.", true);
    sessionStorage.setItem(KEY_STORAGE, apiKey);
    clearPrivilegedViews();
    $("whoAmI").classList.add("perm-hidden");
    try {
      const me = await api("/api/admin/me");
      permissions = new Set(me.permissions || []);
      $("whoAmI").textContent = me.name + " · " + me.role;
      $("whoAmI").classList.remove("perm-hidden");
      applyPermissions();
      const loaders = [
        ["models:read", loadModels],
        ["router:read", loadDecisionConfig],
        ["kb:read", loadKbDocs],
        ["conversations:read", loadConversations],
        ["learning:read", loadLearningAll],
        ["bots:read", loadBots],
        ["roles:read", loadRoles],
        ["persona:read", loadPersona],
        ["golden:read", loadGoldenQa],
        ["access:manage", loadAccessKeys],
        ["audit:read", () => loadAudit()],
      ];
      const ranBots = can("bots:read");
      const toRun = loaders.filter(([perm]) => can(perm)).map(([, load]) => load());
      if (!ranBots && can("channels:read")) toRun.push(loadBots());
      await Promise.all(toRun);
      authStatus.textContent = "Đã kết nối";
      authStatus.className = "badge ok";
      document.body.classList.remove("is-disconnected");
      clearDirty();
      toast("Đã kết nối Admin API.");
      const hash = location.hash || "";
      if (can("conversations:read") && hash.startsWith("#conversations/")) {
        const sid = decodeURIComponent(hash.slice("#conversations/".length));
        activateTab("conversations");
        if (sid) await loadConversationDetail(sid);
      } else if (can("conversations:read")) {
        activateTab("conversations");
      } else {
        const first = document.querySelector("nav.tabs button:not(.perm-hidden)");
        if (first) activateTab(first.dataset.tab);
      }
    } catch (err) {
      document.body.classList.add("is-disconnected");
      authStatus.textContent = "Lỗi xác thực";
      authStatus.className = "badge err";
      toast(err.message, true);
    }
  }

  if ($("disconnectBtn")) {
    $("disconnectBtn").addEventListener("click", () => {
      sessionStorage.removeItem(KEY_STORAGE);
      apiKey = "";
      apiKeyInput.value = "";
      permissions = new Set();
      clearPrivilegedViews();
      clearDirty();
      $("whoAmI").classList.add("perm-hidden");
      authStatus.textContent = "Chưa kết nối";
      authStatus.className = "badge muted";
      document.body.classList.add("is-disconnected");
      if ($("pageTitle")) $("pageTitle").textContent = "Kết nối quản trị";
      if ($("pageDesc")) $("pageDesc").textContent = "Nhập khóa quản trị để bắt đầu vận hành hệ thống.";
      apiKeyInput.focus();
    });
  }

  // Track unsaved edits on long forms (Persona & Models)
  const personaPanel = $("tab-persona");
  if (personaPanel) {
    personaPanel.addEventListener("input", (e) => {
      if (e.target.closest("#gqaFormBox")) return;
      if (can("persona:write")) markDirty("persona", "savePersonaBtn", "Persona & Sales có thay đổi chưa lưu.");
    });
  }
  const routesWrap = $("routesContainer");
  if (routesWrap) {
    routesWrap.addEventListener("change", () => {
      if (can("models:write")) markDirty("models", "saveModelsBtn", "Chuỗi Model Fallback có thay đổi chưa lưu.");
    });
  }
  if ($("saveModelsBtn")) $("saveModelsBtn").addEventListener("click", () => clearDirty("models"));
  if ($("savePersonaBtn")) $("savePersonaBtn").addEventListener("click", () => clearDirty("persona"));

  $("connectBtn").addEventListener("click", connectAll);
  apiKeyInput.addEventListener("keydown", (e) => { if (e.key === "Enter") connectAll(); });
  document.querySelector('[data-conv-filter="flagged"]').classList.add("primary");
  if (apiKey) connectAll();
