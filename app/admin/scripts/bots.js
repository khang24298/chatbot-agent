  // ---------------------------------------------------------------------------
  // Tab: Bots & Channels (+ Chat Roles & Per-Channel User Roles)
  // ---------------------------------------------------------------------------
  const TOOL_LABELS = {
    search_kb: "Tra cứu tài liệu nội bộ (search_kb)",
    build_handoff_card: "Chuyển khách cho người phụ trách (kèm thông tin liên hệ)",
    get_hot_data: "Đọc dữ liệu sống (Hot-Data)",
    get_latest_release: "Tra phiên bản Local MCP mới nhất",
    diagnose_setup: "Chẩn đoán lỗi cài đặt Local MCP",
    web_search: "Tra cứu web (cần TAVILY_API_KEY trong Vault)",
  };
  let channels = [];
  let channelAdapters = [];
  let agents = [];
  let agentTemplates = [];
  let agentToolNames = [];
  let editingChannel = null;
  // null: no form open; "" is a new bot.
  let editingAgentId = null;
  let agentBaseIds = new Set();

  let chatRoles = [];
  let roleToolNames = ["search_kb", "build_handoff_card", "get_hot_data", "get_latest_release", "diagnose_setup", "web_search"];
  let editingRoleId = null;
  let roleBaseIds = new Set();
  let channelUserRoles = [];

  const checkedValues = (id) => [...$(id).querySelectorAll("input:checked")].map((el) => el.value);
  const agentOptions = (selected) => options([["", "Bot mặc định"], ...agents.map((a) => [a.id, a.name])], selected || "");
  const roleOptions = (selected) => {
    const target = selected || "guest";
    const items = chatRoles.length
      ? chatRoles.map((r) => [r.id, r.name + " (" + r.id + ")"])
      : [["guest", "Khách (guest)"]];
    if (!items.some(([id]) => id === target)) items.push([target, target]);
    return options(items, target);
  };
  const roleName = (id) => (chatRoles.find((r) => r.id === id) || { name: id }).name;
  const adapterOf = (type) => channelAdapters.find((a) => a.type === type);
  const parseCsvIds = (val) => Array.from(new Set(String(val || "").split(",").map((s) => s.trim()).filter(Boolean)));
  const parseLines = (val) => String(val || "").split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
  const parsePhrases = (val) => String(val || "").split(/[\r\n,]+/).map((s) => s.trim()).filter(Boolean);

  function switchBotsSubTab(sub) {
    $("botsSubChannels").style.display = sub === "channels" ? "block" : "none";
    $("botsSubRoles").style.display = sub === "roles" ? "block" : "none";
    $("subTabBotsBtn").classList.toggle("primary", sub === "channels");
    $("subTabRolesBtn").classList.toggle("primary", sub === "roles");
    if (sub === "roles" && can("roles:read")) {
      loadRoles().catch((e) => toast(e.message, true));
    }
  }
  $("subTabBotsBtn").addEventListener("click", () => switchBotsSubTab("channels"));
  $("subTabRolesBtn").addEventListener("click", () => switchBotsSubTab("roles"));

  async function loadBots() {
    const [botData, channelData] = await Promise.all([
      can("bots:read") ? api("/api/admin/agents") : Promise.resolve(null),
      can("channels:read") ? api("/api/admin/channels") : Promise.resolve(null),
    ]);
    if (botData) {
      agents = botData.agents || [];
      agentTemplates = botData.templates || [];
      agentToolNames = botData.tools || [];
    }
    if (channelData) {
      channels = channelData.connections || [];
      channelAdapters = channelData.adapters || [];
    }
    renderChannels();
    renderAgentList();
    renderUserRoleSelectors();
  }

  function channelStatus(c) {
    if (c.id === "website") return '<span class="badge ok">Luôn bật</span>';
    const adapter = adapterOf(c.adapter);
    if (!c.available) return '<span class="badge err">Thiếu adapter</span>';
    if (!c.enabled) return '<span class="badge muted">Đang tắt</span>';
    const badges = [];
    if (c.pausedUntil && new Date(c.pausedUntil) > new Date()) badges.push('<span class="badge err">Hết hạn mức tin nhắn</span>');
    if (adapter && adapter.canConnect && !c.webhookConnectedAt) badges.push('<span class="badge warn">Chưa kết nối webhook</span>');
    if (c.lastError) badges.push('<span class="badge err">Lỗi gửi tin</span><div class="muted">' + esc(c.lastError) + " · " + fmtTime(c.lastErrorAt) + "</div>");
    return badges.join(" ") || '<span class="badge ok">Hoạt động</span>';
  }

  function renderChannels() {
    if (!channels.length && !can("channels:read")) return;
    const editable = can("channels:write");
    const canRoles = can("roles:read");
    $("channelsWrap").innerHTML = '<table class="gqa-table"><thead><tr><th>Kênh</th><th>Bot trả lời</th><th>Role mặc định</th><th>Trạng thái</th><th>Tin gần nhất</th><th></th></tr></thead><tbody>' +
      channels.map((c) => {
        const adapter = adapterOf(c.adapter);
        const own = (c.personaOverrides || []).length;
        const defRole = c.defaultRoleId || "guest";
        const voice = can("persona:read")
          ? '<button class="btn sm" data-voice="' + esc(c.id) + '">Giọng điệu riêng' + (own ? " (" + own + ")" : "") + "</button>" : "";
        const userRolesBtn = canRoles && c.id !== "website"
          ? '<button class="btn sm" data-user-roles="' + esc(c.id) + '">Phân quyền User</button>' : "";
        const actions = '<div class="row" style="gap:6px">' + voice + userRolesBtn + (!editable || c.id === "website" ? "" :
          (adapter && adapter.canConnect ? '<button class="btn sm" data-connect="' + esc(c.id) + '">Kết nối webhook</button>' : "") +
          '<button class="btn sm" data-edit="' + esc(c.id) + '">Sửa</button>' +
          '<button class="btn sm danger" data-delete="' + esc(c.id) + '">Xóa</button>') + "</div>";
        return "<tr><td><strong>" + esc(c.name) + "</strong>" +
          (c.webhookPath
            ? '<div class="muted">' + esc(adapter ? adapter.label : c.adapter) + " · Webhook: <code>" + esc(c.webhookPath) + "</code></div>"
            : '<div class="muted">Khung chat trên website</div>') + "</td>" +
          '<td><select class="inline" data-agent-for="' + esc(c.id) + '" aria-label="Bot trả lời ' + esc(c.name) + '"' + (editable ? "" : " disabled") + ">" + agentOptions(c.agentId) + "</select></td>" +
          '<td><div class="row" style="gap:6px"><span class="badge ' + (defRole !== "guest" ? "ok" : "muted") + '">' + esc(defRole) + '</span><select class="inline" data-role-for="' + esc(c.id) + '" aria-label="Role mặc định ' + esc(c.name) + '"' + (editable ? "" : " disabled") + ">" + roleOptions(defRole) + "</select></div></td>" +
          "<td>" + channelStatus(c) + "</td>" +
          "<td>" + fmtTime(c.lastMessageAt) + "</td><td>" + actions + "</td></tr>";
      }).join("") + "</tbody></table>";

    const wrap = $("channelsWrap");
    const byId = (id) => channels.find((c) => c.id === id);
    wrap.querySelectorAll("[data-agent-for]").forEach((el) => el.addEventListener("change", async () => {
      const c = byId(el.dataset.agentFor);
      if (!confirmVoiceKept(c, el.value)) { el.value = c.agentId || ""; return; }
      try {
        await api("/api/admin/channels/" + encodeURIComponent(c.id), {
          method: "PUT",
          body: JSON.stringify({
            name: c.name,
            agentId: el.value || null,
            defaultRoleId: c.defaultRoleId || "guest",
            enabled: c.enabled,
            disclosure: c.disclosure,
          }),
        });
        toast("Đã đổi bot trả lời trên " + c.name + ".");
      } catch (err) { toast(err.message, true); }
      await loadBots().catch((e) => toast(e.message, true));
    }));
    wrap.querySelectorAll("[data-role-for]").forEach((el) => el.addEventListener("change", async () => {
      const c = byId(el.dataset.roleFor);
      try {
        await api("/api/admin/channels/" + encodeURIComponent(c.id), {
          method: "PUT",
          body: JSON.stringify({
            name: c.name,
            agentId: c.agentId || null,
            defaultRoleId: el.value || "guest",
            enabled: c.enabled,
            disclosure: c.disclosure,
          }),
        });
        toast("Đã đổi Role mặc định trên " + c.name + " thành " + (el.value || "guest") + ".");
      } catch (err) { toast(err.message, true); }
      await Promise.all([
        loadBots().catch((e) => toast(e.message, true)),
        can("roles:read") ? loadRoles().catch(() => {}) : Promise.resolve(),
      ]);
    }));
    wrap.querySelectorAll("[data-user-roles]").forEach((el) => el.addEventListener("click", () => {
      const connId = el.dataset.userRoles;
      switchBotsSubTab("roles");
      $("userRoleChannel").value = connId;
      loadChannelUserRoles().catch((e) => toast(e.message, true));
      $("userRolesCard").scrollIntoView({ behavior: "smooth", block: "start" });
    }));
    wrap.querySelectorAll("[data-edit]").forEach((el) => el.addEventListener("click", () => openChannelForm(byId(el.dataset.edit))));
    wrap.querySelectorAll("[data-voice]").forEach((el) => el.addEventListener("click", () =>
      openVoiceForm(byId(el.dataset.voice)).catch((e) => toast(e.message, true))));
    wrap.querySelectorAll("[data-connect]").forEach((el) => el.addEventListener("click", () => connectChannel(byId(el.dataset.connect))));
    wrap.querySelectorAll("[data-delete]").forEach((el) => el.addEventListener("click", async () => {
      const c = byId(el.dataset.delete);
      if (!confirm('Xóa kênh "' + c.name + '"? Token bị xóa và bot ngừng trả lời. Hội thoại cũ được giữ lại.')) return;
      try {
        await api("/api/admin/channels/" + encodeURIComponent(c.id), { method: "DELETE" });
        if (editingChannel && editingChannel.id === c.id) closeChannelForm();
        if (voiceChannel && voiceChannel.id === c.id) closeVoiceForm();
        toast("Đã xóa kênh.");
        await loadBots();
      } catch (err) { toast(err.message, true); }
    }));
  }

  async function connectChannel(c) {
    const known = (c.publicUrl || "").startsWith("https://") ? c.publicUrl : location.origin;
    const publicUrl = prompt("Địa chỉ public (https) của máy chủ này. Kênh sẽ gửi tin nhắn tới đây.", known);
    if (!publicUrl) return;
    try {
      await api("/api/admin/channels/" + encodeURIComponent(c.id) + "/connect", {
        method: "POST", body: JSON.stringify({ publicUrl }),
      });
      toast("Đã kết nối. Nhắn thử cho bot để kiểm tra.");
    } catch (err) { toast(err.message, true); }
    await loadBots().catch((e) => toast(e.message, true));
  }

  function renderChannelAdapter(type, saved) {
    const adapter = adapterOf(type);
    $("channelHelp").textContent = adapter ? adapter.setupHelp : "";
    $("channelCredentials").innerHTML = (adapter ? adapter.credentialFields : []).map((f) =>
      '<label class="field">' + esc(f.label) + (f.required ? "" : " (không bắt buộc)") +
      '<input type="password" autocomplete="new-password" data-credential="' + esc(f.name) + '" placeholder="' +
      esc(saved && saved[f.name] ? "Đã lưu " + saved[f.name] + ", để trống nếu không đổi" : f.help) + '" /></label>').join("");
  }

  function openChannelForm(channel) {
    closeVoiceForm();
    editingChannel = channel;
    $("channelFormTitle").textContent = channel ? "Sửa kênh " + channel.name : "Thêm kênh";
    $("channelTypeField").style.display = channel ? "none" : "";
    $("channelType").innerHTML = options(channelAdapters.map((a) => [a.type, a.label]), channel ? channel.adapter : "");
    $("channelName").value = channel ? channel.name : (channelAdapters[0] || { label: "" }).label;
    $("channelAgent").innerHTML = agentOptions(channel && channel.agentId);
    $("channelDefaultRole").innerHTML = roleOptions(channel ? channel.defaultRoleId : "guest");
    $("channelDisclosure").value = channel ? channel.disclosure : "";
    $("channelEnabled").checked = channel ? channel.enabled : true;
    renderChannelAdapter(channel ? channel.adapter : $("channelType").value, channel && channel.credentials);
    $("channelForm").style.display = "block";
  }
  function closeChannelForm() {
    editingChannel = null;
    $("channelCredentials").innerHTML = "";
    $("channelForm").style.display = "none";
  }
  $("channelType").addEventListener("change", (e) => {
    const labels = channelAdapters.map((a) => a.label);
    if (labels.includes($("channelName").value)) $("channelName").value = adapterOf(e.target.value).label;
    renderChannelAdapter(e.target.value);
  });
  $("newChannelBtn").addEventListener("click", () => openChannelForm(null));
  $("closeChannelBtn").addEventListener("click", closeChannelForm);
  $("reloadBotsBtn").addEventListener("click", () => loadBots().catch((e) => toast(e.message, true)));
  $("saveChannelBtn").addEventListener("click", async () => {
    const credentials = {};
    $("channelCredentials").querySelectorAll("[data-credential]").forEach((el) => {
      if (el.value.trim()) credentials[el.dataset.credential] = el.value.trim();
    });
    const body = {
      name: $("channelName").value.trim(),
      agentId: $("channelAgent").value || null,
      defaultRoleId: $("channelDefaultRole").value || "guest",
      enabled: $("channelEnabled").checked,
      disclosure: $("channelDisclosure").value.trim(),
      credentials,
    };
    const existing = editingChannel;
    if (existing && !confirmVoiceKept(existing, $("channelAgent").value)) return;
    try {
      if (existing) {
        await api("/api/admin/channels/" + encodeURIComponent(existing.id), { method: "PUT", body: JSON.stringify(body) });
      } else {
        await api("/api/admin/channels", { method: "POST", body: JSON.stringify({ ...body, adapter: $("channelType").value }) });
      }
      closeChannelForm();
      await loadBots();
      if (can("roles:read")) loadRoles().catch(() => {});
      toast(existing ? "Đã lưu kênh." : 'Đã thêm kênh. Bấm "Kết nối webhook" để nhận tin nhắn.');
    } catch (err) { toast(err.message, true); }
  });

  // What a channel may have of its own. An empty field is inherited from the bot.
  const WARMTH = [["1", "1 - Trang trọng"], ["2", "2 - Lịch sự"], ["3", "3 - Tự nhiên"], ["4", "4 - Thân thiện"], ["5", "5 - Thân mật"]];
  const EMOJI = [["none", "Không dùng"], ["subtle", "Ít, khi thật tự nhiên"], ["friendly", "Thân thiện, 1-2 emoji"]];
  const CONTACT = [["zalo", "Zalo"], ["telegram", "Telegram"], ["email", "Email"]];
  const VOICE_FIELDS = [
    { name: "botPronoun", label: "Bot tự xưng", max: 32 },
    { name: "userPronoun", label: "Gọi khách là", max: 32 },
    { name: "warmthLevel", label: "Độ thân mật", choices: WARMTH, number: true },
    { name: "useEmoji", label: "Emoji", choices: EMOJI },
    { name: "maxParagraphLines", label: "Số dòng tối đa mỗi đoạn", number: true },
    { name: "primaryContact", label: "Mời khách liên hệ qua", choices: CONTACT, none: "Zalo cho khách Việt, Telegram cho khách nước ngoài" },
    { name: "zaloPhone", label: "Số Zalo", max: 40 },
    { name: "telegramHandle", label: "Telegram", max: 64 },
    { name: "supportEmail", label: "Email hỗ trợ", max: 120 },
    { name: "hotline", label: "Hotline", max: 40, none: "Chưa có" },
    { name: "closingStyle", label: "Cách chốt", max: 600, rows: 3 },
    { name: "extraBannedPhrases", label: "Cụm từ cấm thêm", rows: 3, lines: true, none: "Mỗi dòng một cụm. Danh sách cấm của bot vẫn áp dụng." },
    { name: "notes", label: "Ghi chú cách viết cho kênh này", max: 1000, rows: 3, none: "Ví dụ: trả lời thật ngắn, tối đa 3 câu." },
  ];
  let voiceChannel = null;

  function confirmVoiceKept(channel, newAgentId) {
    if ((channel.agentId || "") === newAgentId || !channel.personaOverrides.length) return true;
    const labels = VOICE_FIELDS.filter((f) => channel.personaOverrides.includes(f.name)).map((f) => f.label);
    return confirm("Kênh " + channel.name + " đang có giọng điệu riêng: " + labels.join(", ") + ". Phần này sẽ áp dụng cho cả bot mới. Tiếp tục đổi bot?");
  }

  function markVoiceField(el) {
    const own = el.value.trim() !== "";
    const box = el.closest("[data-voice-box]");
    const badge = box.querySelector(".badge");
    badge.textContent = own ? "Riêng" : "Theo bot";
    badge.className = "badge " + (own ? "ok" : "muted");
    box.querySelector("[data-voice-reset]").style.display = own && can("persona:write") ? "" : "none";
  }

  async function openVoiceForm(channel) {
    const data = await api("/api/admin/channels/" + encodeURIComponent(channel.id) + "/persona");
    closeChannelForm();
    voiceChannel = channel;
    $("voiceTitle").textContent = "Giọng điệu riêng của " + channel.name;
    const locked = can("persona:write") ? "" : " disabled";
    $("voiceFields").innerHTML = VOICE_FIELDS.map((f) => {
      const base = data.inherited[f.name];
      const chosen = (f.choices || []).find(([value]) => value === String(base));
      const inherited = base == null ? f.none || "Theo hướng dẫn của bot" : chosen ? chosen[1] : String(base);
      const own = data.override[f.name];
      const value = own == null ? "" : f.lines ? own.join("\n") : String(own);
      const attrs = ' id="voice-' + f.name + '" data-voice-field="' + f.name + '"' + locked;
      const limit = f.max ? ' maxlength="' + f.max + '"' : "";
      const input = f.choices
        ? "<select" + attrs + ">" + options([["", chosen ? "Theo bot: " + inherited : inherited], ...f.choices], value) + "</select>"
        : f.rows
          ? "<textarea" + attrs + limit + ' rows="' + f.rows + '" placeholder="' + esc(inherited) + '">' + esc(value) + "</textarea>"
          : "<input" + attrs + limit + (f.number ? ' type="number" min="1" max="10"' : "") + ' autocomplete="off" placeholder="' + esc(inherited) + '" value="' + esc(value) + '" />';
      return '<div data-voice-box><div class="row between" style="margin-bottom:4px;min-height:30px"><span class="row" style="gap:6px"><label for="voice-' + f.name + '" style="font-size:12px;font-weight:600">' + esc(f.label) +
        '</label><span class="badge"></span></span><button type="button" class="btn sm" data-voice-reset="' + f.name + '">Về mặc định</button></div><label class="field">' + input + "</label></div>";
    }).join("");
    $("voiceFields").querySelectorAll("[data-voice-field]").forEach((el) => {
      markVoiceField(el);
      el.addEventListener("input", () => markVoiceField(el));
    });
    $("voiceFields").querySelectorAll("[data-voice-reset]").forEach((el) => el.addEventListener("click", () => {
      const field = $("voice-" + el.dataset.voiceReset);
      field.value = "";
      markVoiceField(field);
      field.focus();
    }));
    $("voiceForm").style.display = "block";
    $("voiceForm").scrollIntoView({ block: "nearest" });
  }
  function closeVoiceForm() {
    voiceChannel = null;
    $("voiceForm").style.display = "none";
  }
  async function saveVoice(body, message) {
    const channel = voiceChannel;
    try {
      await api("/api/admin/channels/" + encodeURIComponent(channel.id) + "/persona", { method: "PUT", body: JSON.stringify(body) });
      closeVoiceForm();
      toast(message);
      await loadBots();
    } catch (err) { toast(err.message, true); }
  }
  $("closeVoiceBtn").addEventListener("click", closeVoiceForm);
  $("clearVoiceBtn").addEventListener("click", () => {
    if (confirm("Bỏ mọi thiết lập riêng của kênh " + voiceChannel.name + "?")) saveVoice({}, "Kênh này lại dùng đúng như bot.");
  });
  $("saveVoiceBtn").addEventListener("click", () => {
    const body = {};
    for (const f of VOICE_FIELDS) {
      const value = $("voice-" + f.name).value.trim();
      if (!value) continue;
      body[f.name] = f.lines ? value.split("\n").map((l) => l.trim()).filter(Boolean) : f.number ? Number(value) : value;
    }
    saveVoice(body, "Đã lưu giọng điệu riêng của kênh.");
  });

  function renderAgentList() {
    const q = ($("agentSearchInput") ? $("agentSearchInput").value : "").trim().toLowerCase();
    const list = q ? agents.filter((a) => (a.name || "").toLowerCase().includes(q) || (a.id || "").toLowerCase().includes(q)) : agents;
    $("agentList").innerHTML = list.map((a) => {
      const used = channels.filter((c) => c.agentId === a.id).map((c) => c.name);
      return '<div class="list-item ' + (a.id === editingAgentId ? "selected" : "") + '" data-agent-id="' + esc(a.id) + '">' +
        "<strong>" + esc(a.name) + "</strong>" +
        '<div class="muted">' + (used.length ? "Đang trả lời: " + esc(used.join(", ")) : "Chưa gán kênh nào") + "</div></div>";
    }).join("") || '<div class="muted">' + (q ? "Không tìm thấy bot khớp từ khóa." : "Chưa có bot riêng nào.") + "</div>";
    $("agentList").querySelectorAll("[data-agent-id]").forEach((el) =>
      el.addEventListener("click", () => openAgentForm(agents.find((a) => a.id === el.dataset.agentId))));
  }
  if ($("agentSearchInput")) $("agentSearchInput").addEventListener("input", renderAgentList);

  function renderAgentBases() {
    if (editingAgentId === null) return;
    $("agentBases").innerHTML = kbBases.filter((b) => b.assignable).map((b) =>
      '<label class="check"><input type="checkbox" value="' + esc(b.id) + '"' + (agentBaseIds.has(b.id) ? " checked" : "") + " /> " +
      esc(b.name) + ' <span class="muted">' + b.docCount + " tài liệu</span>" +
      ' <button type="button" class="btn sm" data-open-base="' + esc(b.id) + '">Mở kho</button></label>').join("");
    $("agentBases").querySelectorAll("[data-open-base]").forEach((el) => el.addEventListener("click", (e) => {
      e.preventDefault();
      document.querySelector('nav.tabs button[data-tab="kb"]').click();
      switchKbSubTab("rag");
      $("kbBaseFilter").value = el.dataset.openBase;
      $("kbBaseFilter").dispatchEvent(new Event("change"));
    }));
  }
  $("agentBases").addEventListener("change", () => { agentBaseIds = new Set(checkedValues("agentBases")); });

  function renderRouteCheckboxes(containerId, inputId) {
    const box = $(containerId);
    const inp = $(inputId);
    if (!box || !inp) return;
    const selected = parseCsvIds(inp.value);
    const routes = modelsState.routes || [];
    if (!routes.length) {
      box.innerHTML = '<div class="muted">Chưa tải danh sách route toàn cục (hoặc nhập trực tiếp Route ID bên dưới).</div>';
      return;
    }
    box.innerHTML = routes.map((r) =>
      '<label class="check"><input type="checkbox" value="' + esc(r.id) + '"' + (selected.includes(r.id) ? " checked" : "") + " /> " +
      "<code>" + esc(r.id) + "</code> " + esc(r.label || r.model || "") +
      ' <span class="badge ' + (r.enabled ? "ok" : "muted") + '">' + esc(r.tier || "any") + "</span></label>"
    ).join("");
    box.querySelectorAll("input[type=checkbox]").forEach((cb) => {
      cb.addEventListener("change", () => {
        const cur = parseCsvIds(inp.value);
        const next = cb.checked
          ? (cur.includes(cb.value) ? cur : [...cur, cb.value])
          : cur.filter((id) => id !== cb.value);
        inp.value = next.join(", ");
      });
    });
  }

  function renderAgentRouteChecks() {
    if (editingAgentId === null) return;
    renderRouteCheckboxes("agentRouteChecks", "agentRouteIdsInput");
  }

  function renderRoleRouteChecks() {
    if (editingRoleId === null) return;
    renderRouteCheckboxes("roleRouteChecks", "roleRouteIdsInput");
  }

  $("agentRouteIdsInput").addEventListener("input", renderAgentRouteChecks);
  $("roleRouteIdsInput").addEventListener("input", renderRoleRouteChecks);

  function fillAgent(a) {
    $("agentName").value = a.name || "";
    $("agentInstructions").value = a.instructions || "";
    $("agentHandoff").value = a.handoffRule || "always";
    agentBaseIds = new Set(a.knowledgeBaseIds || []);
    $("agentTools").innerHTML = agentToolNames.map((name) =>
      '<label class="check"><input type="checkbox" value="' + esc(name) + '"' + ((a.tools || []).includes(name) ? " checked" : "") + " /> " +
      esc(TOOL_LABELS[name] || name) + "</label>").join("");
    renderAgentBases();

    // Models & Routing
    const mc = a.modelConfig || {};
    $("agentRouteIdsInput").value = (mc.routeIds || []).join(", ");
    $("agentPreferredTier").value = mc.preferredTier || "auto";
    $("agentDecisionRouterMode").value = mc.decisionRouterMode || "inherit";
    $("agentTemperature").value = mc.temperature != null ? String(mc.temperature) : "";
    $("agentMaxTokens").value = mc.maxTokens != null ? String(mc.maxTokens) : "";
    renderAgentRouteChecks();
    const hasModelCustom = Boolean(
      (mc.routeIds && mc.routeIds.length) ||
      (mc.preferredTier && mc.preferredTier !== "auto") ||
      (mc.decisionRouterMode && mc.decisionRouterMode !== "inherit") ||
      mc.temperature != null ||
      mc.maxTokens != null
    );
    $("agentModelBadge").textContent = hasModelCustom ? "Tùy chỉnh" : "Mặc định";
    $("agentModelBadge").className = "badge " + (hasModelCustom ? "ok" : "muted");
    $("agentModelDetails").open = hasModelCustom;

    // Vector & Retrieval
    const rc = a.retrievalConfig || {};
    $("agentTopK").value = String(rc.topK ?? 4);
    $("agentMaxContextTokens").value = String(rc.maxContextTokens ?? 1200);
    $("agentSearchMode").value = rc.searchMode || "hybrid";
    $("agentSemanticCache").checked = rc.semanticCacheEnabled !== false;
    const hasRetrievalCustom = Boolean(
      (rc.topK != null && rc.topK !== 4) ||
      (rc.maxContextTokens != null && rc.maxContextTokens !== 1200) ||
      (rc.searchMode && rc.searchMode !== "hybrid") ||
      rc.semanticCacheEnabled === false
    );
    $("agentRetrievalBadge").textContent = hasRetrievalCustom ? "Tùy chỉnh" : "Mặc định";
    $("agentRetrievalBadge").className = "badge " + (hasRetrievalCustom ? "ok" : "muted");
    $("agentRetrievalDetails").open = hasRetrievalCustom;

    // Agent Persona Override
    const p = a.persona || {};
    $("apBotPronoun").value = p.botPronoun || "";
    $("apUserPronoun").value = p.userPronoun || "";
    $("apWarmthLevel").value = p.warmthLevel != null ? String(p.warmthLevel) : "";
    $("apUseEmoji").value = p.useEmoji || "";
    $("apMaxParagraphLines").value = p.maxParagraphLines != null ? String(p.maxParagraphLines) : "";
    $("apPrimaryContact").value = p.primaryContact || "";
    $("apZaloPhone").value = p.zaloPhone || "";
    $("apTelegramHandle").value = p.telegramHandle || "";
    $("apSupportEmail").value = p.supportEmail || "";
    $("apHotline").value = p.hotline || "";
    $("apClosingStyle").value = p.closingStyle || "";
    $("apBannedPhrases").value = (p.bannedPhrases || []).join("\n");
    $("apStrictGuardrails").value = (p.strictGuardrails || []).join("\n");
    $("apNotes").value = p.notes || "";
    const hasPersonaCustom = Object.keys(p).length > 0;
    $("agentPersonaBadge").textContent = hasPersonaCustom ? "Tùy chỉnh (" + Object.keys(p).length + ")" : "Kế thừa toàn cục";
    $("agentPersonaBadge").className = "badge " + (hasPersonaCustom ? "ok" : "muted");
    $("agentPersonaDetails").open = hasPersonaCustom;
  }

  function collectAgentModelConfig() {
    const tempRaw = $("agentTemperature").value.trim();
    const maxTokRaw = $("agentMaxTokens").value.trim();
    return {
      routeIds: parseCsvIds($("agentRouteIdsInput").value),
      preferredTier: $("agentPreferredTier").value || "auto",
      decisionRouterMode: $("agentDecisionRouterMode").value || "inherit",
      temperature: tempRaw === "" ? null : Number(tempRaw),
      maxTokens: maxTokRaw === "" ? null : Number(maxTokRaw),
    };
  }

  function collectAgentRetrievalConfig() {
    return {
      topK: Number($("agentTopK").value) || 4,
      maxContextTokens: Number($("agentMaxContextTokens").value) || 1200,
      searchMode: $("agentSearchMode").value || "hybrid",
      semanticCacheEnabled: $("agentSemanticCache").checked,
    };
  }

  function collectAgentPersona() {
    const out = {};
    const strFields = [
      ["botPronoun", "apBotPronoun"],
      ["userPronoun", "apUserPronoun"],
      ["useEmoji", "apUseEmoji"],
      ["primaryContact", "apPrimaryContact"],
      ["zaloPhone", "apZaloPhone"],
      ["telegramHandle", "apTelegramHandle"],
      ["supportEmail", "apSupportEmail"],
      ["hotline", "apHotline"],
      ["closingStyle", "apClosingStyle"],
      ["notes", "apNotes"],
    ];
    for (const [key, id] of strFields) {
      const v = $(id).value.trim();
      if (v) out[key] = v;
    }
    const warmth = $("apWarmthLevel").value.trim();
    if (warmth) out.warmthLevel = Number(warmth);
    const maxLines = $("apMaxParagraphLines").value.trim();
    if (maxLines) out.maxParagraphLines = Number(maxLines);
    const banned = parsePhrases($("apBannedPhrases").value);
    if (banned.length) out.bannedPhrases = banned;
    const guardrails = parseLines($("apStrictGuardrails").value);
    if (guardrails.length) out.strictGuardrails = guardrails;
    return out;
  }

  const BLANK_AGENT = {
    name: "", instructions: "", handoffRule: "always", knowledgeBaseIds: [], tools: ["build_handoff_card"],
    modelConfig: {}, retrievalConfig: {}, persona: {},
  };
  function openAgentForm(agent) {
    editingAgentId = agent ? agent.id : "";
    $("agentTemplateField").style.display = agent ? "none" : "";
    $("agentTemplate").innerHTML = options([["", "Tự viết"], ...agentTemplates.map((t) => [t.id, t.label])], "");
    $("deleteAgentBtn").style.display = agent ? "" : "none";
    fillAgent(agent || BLANK_AGENT);
    $("agentEmpty").style.display = "none";
    $("agentForm").style.display = "block";
    renderAgentList();
  }
  function closeAgentForm() {
    editingAgentId = null;
    $("agentForm").style.display = "none";
    $("agentEmpty").style.display = "block";
  }
  $("newAgentBtn").addEventListener("click", () => openAgentForm(null));
  $("agentTemplate").addEventListener("change", (e) => {
    fillAgent(agentTemplates.find((t) => t.id === e.target.value) || BLANK_AGENT);
  });
  $("agentNewBaseBtn").addEventListener("click", async () => {
    const name = $("agentNewBase").value.trim();
    if (!name) return toast("Nhập tên kho mới.", true);
    try {
      const res = await api("/api/admin/kb/bases", { method: "POST", body: JSON.stringify({ name }) });
      agentBaseIds.add(res.id);
      $("agentNewBase").value = "";
      await loadKbBases();
      toast('Đã tạo kho "' + name + '". Lưu bot, rồi bấm "Mở kho" để thêm tài liệu.');
    } catch (err) { toast(err.message, true); }
  });
  $("saveAgentBtn").addEventListener("click", async () => {
    const existing = new Set(kbBases.map((b) => b.id));
    try {
      const res = await api("/api/admin/agents" + (editingAgentId ? "/" + encodeURIComponent(editingAgentId) : ""), {
        method: editingAgentId ? "PUT" : "POST",
        body: JSON.stringify({
          name: $("agentName").value.trim(),
          instructions: $("agentInstructions").value.trim(),
          tools: checkedValues("agentTools"),
          handoffRule: $("agentHandoff").value,
          // A template may name a base that was never loaded here.
          knowledgeBaseIds: [...agentBaseIds].filter((id) => existing.has(id)),
          modelConfig: collectAgentModelConfig(),
          retrievalConfig: collectAgentRetrievalConfig(),
          persona: collectAgentPersona(),
        }),
      });
      await loadBots();
      openAgentForm(agents.find((a) => a.id === res.agent.id));
      toast("Đã lưu bot.");
    } catch (err) { toast(err.message, true); }
  });
  $("deleteAgentBtn").addEventListener("click", async () => {
    const agent = agents.find((a) => a.id === editingAgentId);
    if (!agent || !confirm('Xóa bot "' + agent.name + '"? Kho tài liệu và hội thoại được giữ lại.')) return;
    try {
      await api("/api/admin/agents/" + encodeURIComponent(agent.id), { method: "DELETE" });
      closeAgentForm();
      await loadBots();
      toast("Đã xóa bot.");
    } catch (err) { toast(err.message, true); }
  });

  // ---------------------------------------------------------------------------
  // Tab: Bots & Channels — Sub-tab 2: Chat Roles, User Overrides & Simulator
  // ---------------------------------------------------------------------------
  async function loadRoles() {
    const data = await api("/api/admin/roles");
    chatRoles = data.roles || [];
    if (Array.isArray(data.tools) && data.tools.length) roleToolNames = data.tools;
    renderRoleList();
    renderChannels();
    renderUserRoleSelectors();
    if ($("channelForm").style.display !== "none") {
      $("channelDefaultRole").innerHTML = roleOptions($("channelDefaultRole").value || "guest");
    }
  }

  function renderRoleList() {
    const wrap = $("roleList");
    if (!wrap) return;
    wrap.innerHTML = chatRoles.map((r) => {
      const usage = r.usage || { channels: 0, users: 0 };
      const sysBadge = r.isSystem ? ' <span class="badge warn">Hệ thống</span>' : "";
      const modeBadge = r.kbAccessMode === "allowlist"
        ? '<span class="badge ok">allowlist (' + (r.knowledgeBaseIds || []).length + " KB)</span>"
        : '<span class="badge muted">all_agent_kbs</span>';
      return '<div class="list-item ' + (r.id === editingRoleId ? "selected" : "") + '" data-role-id="' + esc(r.id) + '">' +
        '<div class="row between"><strong>' + esc(r.name) + sysBadge + "</strong>" + modeBadge + "</div>" +
        '<div class="muted"><code>' + esc(r.id) + "</code> · " + usage.channels + " kênh · " + usage.users + " user</div>" +
      "</div>";
    }).join("") || '<div class="muted">Chưa có vai trò nào.</div>';
    wrap.querySelectorAll("[data-role-id]").forEach((el) =>
      el.addEventListener("click", () => openRoleForm(chatRoles.find((r) => r.id === el.dataset.roleId))));
  }

  function renderRoleBases() {
    if (editingRoleId === null) return;
    const bases = kbBases.filter((b) => b.assignable);
    $("roleBases").innerHTML = bases.map((b) =>
      '<label class="check"><input type="checkbox" value="' + esc(b.id) + '"' + (roleBaseIds.has(b.id) ? " checked" : "") + " /> " +
      esc(b.name) + ' <span class="muted">(' + esc(b.id) + " · " + b.docCount + " tài liệu)</span></label>"
    ).join("") || '<div class="muted">Chưa có kho tài liệu nào.</div>';
    syncRoleModeVisibility();
  }
  $("roleBases").addEventListener("change", () => { roleBaseIds = new Set(checkedValues("roleBases")); });

  function syncRoleModeVisibility() {
    const kbAllow = $("roleKbAccessMode").value === "allowlist";
    $("roleBasesWrap").style.opacity = kbAllow ? "1" : "0.55";
    $("roleBases").querySelectorAll("input").forEach((el) => { el.disabled = !kbAllow || !can("roles:write"); });
    const toolsAllow = $("roleToolsMode").value === "allowlist";
    $("roleToolsWrap").style.opacity = toolsAllow ? "1" : "0.55";
    $("roleTools").querySelectorAll("input").forEach((el) => { el.disabled = !toolsAllow || !can("roles:write"); });
  }
  $("roleKbAccessMode").addEventListener("change", syncRoleModeVisibility);
  $("roleToolsMode").addEventListener("change", syncRoleModeVisibility);

  const BLANK_ROLE = {
    id: "", name: "", description: "", isSystem: false,
    kbAccessMode: "allowlist", knowledgeBaseIds: ["public"],
    toolsMode: "inherit_agent", allowedTools: [],
    handoffRule: "inherit", preferredTier: "inherit", allowedRouteIds: [],
    rateLimitPer10Min: null, rateLimitPerDay: null, canUseCache: true, instructions: "",
  };

  function openRoleForm(role) {
    const r = role || BLANK_ROLE;
    editingRoleId = role ? role.id : "";
    $("roleId").value = r.id || "";
    $("roleId").readOnly = Boolean(role);
    $("roleName").value = r.name || "";
    $("roleDescription").value = r.description || "";
    $("roleKbAccessMode").value = r.kbAccessMode || "allowlist";
    roleBaseIds = new Set(r.knowledgeBaseIds || []);
    $("roleToolsMode").value = r.toolsMode || "inherit_agent";
    $("roleTools").innerHTML = roleToolNames.map((name) =>
      '<label class="check"><input type="checkbox" value="' + esc(name) + '"' + ((r.allowedTools || []).includes(name) ? " checked" : "") + " /> " +
      esc(TOOL_LABELS[name] || name) + "</label>"
    ).join("");
    $("roleHandoffRule").value = r.handoffRule || "inherit";
    $("rolePreferredTier").value = r.preferredTier || "inherit";
    $("roleRouteIdsInput").value = (r.allowedRouteIds || []).join(", ");
    $("roleRate10m").value = r.rateLimitPer10Min != null ? String(r.rateLimitPer10Min) : "";
    $("roleRateDay").value = r.rateLimitPerDay != null ? String(r.rateLimitPerDay) : "";
    $("roleCanUseCache").checked = r.canUseCache !== false;
    $("roleInstructions").value = r.instructions || "";

    $("deleteRoleBtn").style.display = role ? "" : "none";
    $("deleteRoleBtn").disabled = Boolean(r.isSystem);
    $("deleteRoleBtn").title = r.isSystem ? "Không thể xóa role hệ thống (guest)" : "";

    renderRoleBases();
    renderRoleRouteChecks();
    syncRoleModeVisibility();
    $("roleEmpty").style.display = "none";
    $("roleForm").style.display = "block";
    renderRoleList();
  }

  function closeRoleForm() {
    editingRoleId = null;
    $("roleForm").style.display = "none";
    $("roleEmpty").style.display = "block";
  }

  $("newRoleBtn").addEventListener("click", () => openRoleForm(null));
  $("reloadRolesBtn").addEventListener("click", () => loadRoles().catch((e) => toast(e.message, true)));

  $("saveRoleBtn").addEventListener("click", async () => {
    const rate10Raw = $("roleRate10m").value.trim();
    const rateDayRaw = $("roleRateDay").value.trim();
    const payload = {
      name: $("roleName").value.trim(),
      description: $("roleDescription").value.trim(),
      kbAccessMode: $("roleKbAccessMode").value,
      knowledgeBaseIds: $("roleKbAccessMode").value === "allowlist" ? [...roleBaseIds] : [],
      toolsMode: $("roleToolsMode").value,
      allowedTools: $("roleToolsMode").value === "allowlist" ? checkedValues("roleTools") : [],
      handoffRule: $("roleHandoffRule").value,
      preferredTier: $("rolePreferredTier").value,
      allowedRouteIds: parseCsvIds($("roleRouteIdsInput").value),
      rateLimitPer10Min: rate10Raw === "" ? null : Number(rate10Raw),
      rateLimitPerDay: rateDayRaw === "" ? null : Number(rateDayRaw),
      canUseCache: $("roleCanUseCache").checked,
      instructions: $("roleInstructions").value.trim(),
    };
    if (!editingRoleId) {
      const rawId = $("roleId").value.trim();
      if (rawId) payload.id = rawId;
    }
    try {
      const res = await api("/api/admin/roles" + (editingRoleId ? "/" + encodeURIComponent(editingRoleId) : ""), {
        method: editingRoleId ? "PUT" : "POST",
        body: JSON.stringify(payload),
      });
      await loadRoles();
      openRoleForm(chatRoles.find((r) => r.id === res.role.id));
      toast('Đã lưu vai trò "' + res.role.name + '".');
    } catch (err) { toast(err.message, true); }
  });

  $("deleteRoleBtn").addEventListener("click", async () => {
    const role = chatRoles.find((r) => r.id === editingRoleId);
    if (!role || role.isSystem) return;
    if (!confirm('Xóa vai trò "' + role.name + '" (' + role.id + ")?")) return;
    try {
      await api("/api/admin/roles/" + encodeURIComponent(role.id), { method: "DELETE" });
      closeRoleForm();
      await loadRoles();
      toast("Đã xóa vai trò.");
    } catch (err) { toast(err.message, true); }
  });

  function renderUserRoleSelectors() {
    const chSel = $("userRoleChannel");
    const pvSel = $("previewChannel");
    const urRoleSel = $("urRoleId");
    const urFilterSel = $("userRoleFilter");
    if (!chSel || !pvSel) return;

    const nonWeb = channels.filter((c) => c.id !== "website");
    const chItems = nonWeb.length
      ? nonWeb.map((c) => [c.id, c.name + " (" + c.adapter + ")"])
      : channels.map((c) => [c.id, c.name]);
    const prevCh = chSel.value;
    chSel.innerHTML = options(chItems, chItems.some(([id]) => id === prevCh) ? prevCh : (chItems[0] ? chItems[0][0] : ""));

    const allChItems = channels.map((c) => [c.id, c.name + " (" + c.id + ")"]);
    const prevPv = pvSel.value;
    pvSel.innerHTML = options(allChItems, allChItems.some(([id]) => id === prevPv) ? prevPv : (allChItems[0] ? allChItems[0][0] : ""));

    if (urRoleSel) urRoleSel.innerHTML = roleOptions(urRoleSel.value || (chatRoles[0] ? chatRoles[0].id : "guest"));
    if (urFilterSel) {
      urFilterSel.innerHTML = options(
        [["", "Tất cả Role"], ...chatRoles.map((r) => [r.id, r.name + " (" + r.id + ")"])],
        urFilterSel.value
      );
    }

    if (chSel.value && $("botsSubRoles").style.display !== "none" && can("roles:read")) {
      loadChannelUserRoles().catch(() => {});
    }
  }

  async function loadChannelUserRoles() {
    const connId = $("userRoleChannel").value;
    const wrap = $("userRolesTableWrap");
    if (!connId) {
      $("userRoleDefaultBadge").textContent = "";
      wrap.innerHTML = '<div class="muted">Chưa có kênh nào được chọn.</div>';
      return;
    }
    const params = new URLSearchParams();
    const q = $("userRoleSearch").value.trim();
    const rf = $("userRoleFilter").value;
    if (q) params.set("q", q);
    if (rf) params.set("roleId", rf);
    const qs = params.toString();
    const data = await api("/api/admin/channels/" + encodeURIComponent(connId) + "/user-roles" + (qs ? "?" + qs : ""));
    channelUserRoles = data.assignments || [];
    $("userRoleDefaultBadge").textContent = "Mặc định kênh: " + (data.defaultRoleId || "guest");
    renderUserRolesTable(connId);
  }

  function renderUserRolesTable(connId) {
    const wrap = $("userRolesTableWrap");
    const editable = can("roles:write");
    if (!channelUserRoles.length) {
      wrap.innerHTML = '<div class="muted">Chưa có user nào được gán role riêng trên kênh này.</div>';
      return;
    }
    wrap.innerHTML = '<table class="gqa-table"><thead><tr><th>User ID</th><th>Tên gợi nhớ</th><th>Role</th><th>Ghi chú</th><th>Cập nhật</th>' +
      (editable ? "<th></th>" : "") + "</tr></thead><tbody>" +
      channelUserRoles.map((a) =>
        "<tr><td><code>" + esc(a.userId) + "</code></td>" +
        "<td>" + esc(a.displayName || "-") + "</td>" +
        '<td><span class="badge ok">' + esc(roleName(a.roleId)) + " (" + esc(a.roleId) + ")</span></td>" +
        "<td>" + esc(a.note || "") + "</td>" +
        "<td>" + fmtTime(a.updatedAt) + (a.updatedBy ? '<div class="muted">' + esc(a.updatedBy) + "</div>" : "") + "</td>" +
        (editable ? '<td><div class="row" style="gap:6px">' +
          '<button type="button" class="btn sm" data-ur-edit="' + esc(a.userId) + '">Sửa</button>' +
          '<button type="button" class="btn sm danger" data-ur-del="' + esc(a.userId) + '">Gỡ về mặc định</button>' +
        "</div></td>" : "") + "</tr>"
      ).join("") + "</tbody></table>";

    wrap.querySelectorAll("[data-ur-edit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = channelUserRoles.find((x) => x.userId === btn.dataset.urEdit);
        if (!item) return;
        $("urUserId").value = item.userId;
        $("urRoleId").value = item.roleId;
        $("urDisplayName").value = item.displayName || "";
        $("urNote").value = item.note || "";
        $("urUserId").focus();
      });
    });
    wrap.querySelectorAll("[data-ur-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const uid = btn.dataset.urDel;
        if (!confirm('Gỡ role riêng của user "' + uid + '" để quay về role mặc định của kênh?')) return;
        try {
          await api("/api/admin/channels/" + encodeURIComponent(connId) + "/user-roles/" + encodeURIComponent(uid), { method: "DELETE" });
          toast("Đã gỡ role riêng của user " + uid + ".");
          await Promise.all([loadChannelUserRoles(), loadRoles()]);
        } catch (err) { toast(err.message, true); }
      });
    });
  }

  $("userRoleChannel").addEventListener("change", () => loadChannelUserRoles().catch((e) => toast(e.message, true)));
  $("userRoleFilter").addEventListener("change", () => loadChannelUserRoles().catch((e) => toast(e.message, true)));
  $("userRoleSearch").addEventListener("input", (e) => {
    clearTimeout(e.target._t);
    e.target._t = setTimeout(() => loadChannelUserRoles().catch((err) => toast(err.message, true)), 300);
  });
  $("reloadUserRolesBtn").addEventListener("click", () => loadChannelUserRoles().catch((e) => toast(e.message, true)));
  $("clearUserRoleFormBtn").addEventListener("click", () => {
    $("urUserId").value = "";
    $("urDisplayName").value = "";
    $("urNote").value = "";
  });
  $("saveUserRoleBtn").addEventListener("click", async () => {
    const connId = $("userRoleChannel").value;
    const userId = $("urUserId").value.trim();
    const roleId = $("urRoleId").value;
    if (!connId) return toast("Chọn kênh trước.", true);
    if (!userId) return toast("Nhập User ID trên kênh.", true);
    try {
      await api("/api/admin/channels/" + encodeURIComponent(connId) + "/user-roles/" + encodeURIComponent(userId), {
        method: "PUT",
        body: JSON.stringify({
          roleId,
          displayName: $("urDisplayName").value.trim() || null,
          note: $("urNote").value.trim(),
        }),
      });
      $("urUserId").value = "";
      $("urDisplayName").value = "";
      $("urNote").value = "";
      toast('Đã gán role "' + roleId + '" cho user ' + userId + ".");
      await Promise.all([loadChannelUserRoles(), loadRoles()]);
    } catch (err) { toast(err.message, true); }
  });

  $("runRolePreviewBtn").addEventListener("click", async () => {
    const connectionId = $("previewChannel").value;
    const userId = $("previewUserId").value.trim() || null;
    if (!connectionId) return toast("Chọn một kênh để kiểm tra.", true);
    const out = $("rolePreviewOut");
    out.innerHTML = '<div class="muted">Đang mô phỏng quyền thực tế...</div>';
    try {
      const res = await api("/api/admin/roles/preview", {
        method: "POST",
        body: JSON.stringify({ connectionId, userId }),
      });
      const ep = res.executionPolicy || {};
      const pr = res.principal || {};
      const agentObj = agents.find((a) => a.id === res.agentId);
      const agentLabel = res.agentId ? (agentObj ? agentObj.name + " (" + res.agentId + ")" : res.agentId) : "Bot mặc định";
      const kbs = (ep.effectivePolicyIds || []).map((id) => '<span class="badge ok">' + esc(baseName(id)) + " (" + esc(id) + ")</span>").join(" ") || '<span class="badge err">Không được đọc kho nào</span>';
      const hots = (res.effectiveHotDataIds || []).map((id) => '<span class="badge warn">' + esc(id) + "</span>").join(" ") || '<span class="muted">Không có Hot-Data nào khớp</span>';
      const tools = ep.effectiveTools == null
        ? '<span class="badge muted">Kế thừa toàn bộ tools của Bot mặc định</span>'
        : (ep.effectiveTools.length
            ? ep.effectiveTools.map((t) => '<span class="badge muted">' + esc(t) + "</span>").join(" ")
            : '<span class="badge err">Không có tool nào</span>');
      const routes = (ep.effectiveRouteIds && ep.effectiveRouteIds.length)
        ? ep.effectiveRouteIds.map((r) => '<span class="badge muted">' + esc(r) + "</span>").join(" ")
        : '<span class="muted">Chuỗi fallback toàn cục</span>';
      const srcBadge = res.roleSource === "override"
        ? '<span class="badge ok">override (gán riêng)</span>'
        : '<span class="badge muted">channel_default</span>';
      out.innerHTML = '<div class="preview-grid">' +
        '<div class="preview-box"><div class="muted">Agent &amp; Vai trò</div>' +
          "<div><strong>Bot:</strong> " + esc(agentLabel) + "</div>" +
          "<div><strong>Role:</strong> " + esc((res.role && res.role.name) || pr.roleId) + " (<code>" + esc(pr.roleId) + "</code>) " + srcBadge + "</div>" +
          '<div class="muted">Subject: <code>' + esc(pr.subject) + "</code> · assurance: <code>" + esc(pr.assurance) + "</code></div>" +
        "</div>" +
        '<div class="preview-box"><div class="muted">Kho dữ liệu hiệu lực (KB)</div><div class="row" style="gap:4px">' + kbs + "</div></div>" +
        '<div class="preview-box"><div class="muted">Hot-Data hiệu lực</div><div class="row" style="gap:4px">' + hots + "</div></div>" +
        '<div class="preview-box"><div class="muted">Tools hiệu lực</div><div class="row" style="gap:4px">' + tools + "</div></div>" +
        '<div class="preview-box"><div class="muted">Models &amp; Handoff</div>' +
          "<div><strong>Routes:</strong> " + routes + "</div>" +
          "<div><strong>Tier:</strong> <code>" + esc(ep.preferredTier || "auto") + "</code> · <strong>Handoff:</strong> <code>" + esc(ep.effectiveHandoffRule || "default") + "</code></div>" +
        "</div>" +
        '<div class="preview-box"><div class="muted">Rate Limits &amp; Cache</div>' +
          "<div><strong>10 phút:</strong> " + esc(ep.rateLimitPer10Min ?? "mặc định") + " · <strong>Ngày:</strong> " + esc(ep.rateLimitPerDay ?? "mặc định") + "</div>" +
          "<div><strong>Cache:</strong> " + (ep.canUseCache ? '<span class="badge ok">Bật</span>' : '<span class="badge warn">Tắt</span>') + ' · scope: <code>' + esc(pr.cacheScope || "-") + "</code></div>" +
        "</div>" +
      "</div>";
    } catch (err) {
      out.innerHTML = '<div class="badge err">' + esc(err.message) + "</div>";
    }
  });

