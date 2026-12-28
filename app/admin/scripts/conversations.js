  // ---------------------------------------------------------------------------
  // Tab 3: Conversations & Feedback
  // ---------------------------------------------------------------------------
  document.querySelectorAll("[data-conv-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      convFilter = btn.dataset.convFilter;
      document.querySelectorAll("[data-conv-filter]").forEach((b) => b.classList.toggle("primary", b.dataset.convFilter === convFilter));
      loadConversations().catch((e) => toast(e.message, true));
    });
  });

  let convConnections = [];
  const connectionName = (id) => (convConnections.find((k) => k.id === id) || { name: id }).name;
  const channelBadge = (c) => '<span class="badge muted">' + esc(connectionName(c.connectionId)) + "</span>";

  $("convChannel").addEventListener("change", () => loadConversations().catch((e) => toast(e.message, true)));
  $("convSearch").addEventListener("input", (e) => {
    clearTimeout(e.target._t);
    e.target._t = setTimeout(() => loadConversations().catch((err) => toast(err.message, true)), 300);
  });

  let convPollTimer = null;
  function clearConvPoll() {
    if (convPollTimer) { clearInterval(convPollTimer); convPollTimer = null; }
  }

  function isBotPaused(iso) {
    if (!iso) return false;
    const t = Date.parse(iso);
    return !Number.isNaN(t) && t > Date.now();
  }

  function formatPauseLabel(iso) {
    if (!isBotPaused(iso)) return "AI đang tự động trả lời";
    if (String(iso).startsWith("9999-")) return "AI đang tạm dừng vô thời hạn (Nhân viên tiếp quản)";
    const d = new Date(iso);
    return "AI đang tạm dừng đến " + d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) + " " + d.toLocaleDateString();
  }

  function renderRichMarkdown(md) {
    let s = String(md || "").replace(/\r\n/g, "\n");
    const blocks = [];
    s = s.replace(/```[^\n]*\n?([\s\S]*?)```/g, (_, code) => {
      const idx = blocks.length;
      blocks.push("<pre style=\"background:#0f172a;color:#e2e8f0;padding:8px 10px;border-radius:6px;overflow:auto;margin:6px 0\"><code>" + esc(code.replace(/\n$/, "")) + "</code></pre>");
      return "@@CODEBLOCK_" + idx + "@@";
    });
    s = esc(s);
    s = s.replace(/`([^`\n]+)`/g, "<code>$1</code>");
    s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    s = s.replace(/\{big\}([\s\S]+?)\{\/big\}/g, '<span style="font-size:1.18em;font-weight:600">$1</span>');
    s = s.replace(/\{underline\}([\s\S]+?)\{\/underline\}/g, "<u>$1</u>");
    s = s.replace(/\{red\}([\s\S]+?)\{\/red\}/g, '<span style="color:#db342e">$1</span>');
    s = s.replace(/\{orange\}([\s\S]+?)\{\/orange\}/g, '<span style="color:#f27806">$1</span>');
    s = s.replace(/\{yellow\}([\s\S]+?)\{\/yellow\}/g, '<span style="color:#d99a00">$1</span>');
    s = s.replace(/\{green\}([\s\S]+?)\{\/green\}/g, '<span style="color:#15a85f">$1</span>');
    s = s.replace(/~~([^\n~]+?)~~/g, "<s>$1</s>");
    s = s.replace(/\*\*([^\n*]+?)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])/g, "$1<em>$2</em>");
    s = s.replace(/^&gt;\s?(.*)$/gm, "<blockquote>$1</blockquote>");
    blocks.forEach((html, idx) => { s = s.replace("@@CODEBLOCK_" + idx + "@@", html); });
    return s;
  }

  function htmlToMarkdown(root) {
    function wrapRich(el, inner) {
      if (!inner) return "";
      const c = (el.getAttribute && el.getAttribute("data-rich-color")) || "";
      if (c === "red" || c === "orange" || c === "yellow" || c === "green") {
        return "{" + c + "}" + inner + "{/" + c + "}";
      }
      if (el.getAttribute && el.getAttribute("data-rich-big") === "1") {
        return "{big}" + inner + "{/big}";
      }
      return inner;
    }
    function walk(node, listCtx) {
      if (node.nodeType === 3) return (node.nodeValue || "").replace(/\u00a0/g, " ");
      if (node.nodeType !== 1) return "";
      const tag = node.tagName.toUpperCase();
      if (tag === "BR") return "\n";
      const children = Array.from(node.childNodes).map((ch) => walk(ch, listCtx)).join("");
      if (tag === "STRONG" || tag === "B") return children.trim() ? "**" + children + "**" : children;
      if (tag === "EM" || tag === "I") return children.trim() ? "*" + children + "*" : children;
      if (tag === "S" || tag === "STRIKE" || tag === "DEL") return children.trim() ? "~~" + children + "~~" : children;
      if (tag === "U") return children.trim() ? "{underline}" + children + "{/underline}" : children;
      if (tag === "CODE") return children.trim() ? "`" + children + "`" : children;
      if (tag === "A") {
        const href = (node.getAttribute("href") || "").trim();
        return href ? "[" + (children.trim() || href) + "](" + href + ")" : children;
      }
      if (tag === "BLOCKQUOTE") {
        const lines = children.trim().split("\n").map((ln) => "> " + ln).join("\n");
        return lines ? "\n" + lines + "\n" : "";
      }
      if (tag === "UL") {
        const items = Array.from(node.children).filter((el) => el.tagName === "LI").map((li) => "- " + walk(li, "ul").trim());
        return "\n" + items.join("\n") + "\n";
      }
      if (tag === "OL") {
        const items = Array.from(node.children).filter((el) => el.tagName === "LI").map((li, i) => (i + 1) + ". " + walk(li, "ol").trim());
        return "\n" + items.join("\n") + "\n";
      }
      if (tag === "DIV" || tag === "P") return (children ? children + "\n" : "\n");
      if (tag === "SPAN") return wrapRich(node, children);
      return children;
    }
    return walk(root, null).replace(/\r\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
  }

  function formatChannelPreview(md, richFormat) {
    let text = String(md || "").replace(/\r\n/g, "\n").replace(/^```.*$\n?/gm, "");
    text = text.replace(/!?\[([^\]\n]*)\]\(([^)\s]+)\)/g, (_, label, url) => (!label || label === url ? url : label + ": " + url));
    if (richFormat === "zalo-markdown") {
      text = text.replace(/^#{5,6}\s+/gm, "#### ").replace(/^(\s*)[*+]\s+/gm, "$1- ");
    } else if (richFormat === "plain") {
      text = text.replace(/^#{1,6}\s+/gm, "").replace(/^>\s?/gm, "").replace(/^(\s*)[*+]\s+/gm, "$1- ");
      text = text.replace(/\*\*([^\n]+?)\*\*/g, "$1").replace(/(^|[^\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])/g, "$1$2");
      text = text.replace(/`([^`\n]+)`/g, "$1");
    }
    return text.replace(/\n{3,}/g, "\n\n").trim();
  }

  let convRequest = 0;
  async function loadConversations() {
    const request = ++convRequest;
    const data = await api("/api/admin/conversations?" + new URLSearchParams({
      status: convFilter, limit: 50, connection: $("convChannel").value, q: $("convSearch").value.trim(),
    }));
    // A slower, older search must not replace the newest one.
    if (request !== convRequest) return;
    convConnections = data.connections || [];
    $("convChannel").innerHTML = options(
      [["", "Tất cả kênh"], ...convConnections.map((k) => [k.id, k.name + " (" + k.total + ")"])],
      $("convChannel").value);
    const badge = $("flaggedBadge");
    if (data.flaggedCount > 0) {
      badge.textContent = String(data.flaggedCount);
      badge.style.display = "inline-flex";
    } else {
      badge.style.display = "none";
    }
    const notifyBadge = $("notifyStatusBadge");
    if (data.emailNotification) {
      const notify = data.emailNotification;
      notifyBadge.textContent = !notify.configured ? "Chưa gửi được cảnh báo"
        : "Cảnh báo gửi tới: " + (notify.channel === "webhook" ? "webhook" : notify.recipient + " (" + notify.channel + ")");
      notifyBadge.className = "badge " + (notify.configured ? "ok" : "warn");
      $("notifyBanner").style.display = notify.configured ? "none" : "";
      $("notifyMissing").textContent = notify.missing === "recipient"
        ? "Điền email của bạn vào ADMIN_NOTIFY_EMAIL trong file .env"
        : "Trong file .env, điền ADMIN_NOTIFY_EMAIL cùng RESEND_API_KEY hoặc SMTP_HOST, hoặc chỉ điền NOTIFY_WEBHOOK_URL";
    }

    const list = $("convList");
    const items = data.conversations || [];
    if (!items.length) {
      const other = $("convChannel").value || $("convSearch").value.trim();
      list.innerHTML = '<div class="muted">No conversations matching filter "' + esc(convFilter) + '"' +
        (other ? " trong kênh hoặc tên đang tìm" : "") + ".</div>";
      return;
    }

    list.innerHTML = items.map((c) => `
      <div class="list-item ${c.flagged ? "flagged" : ""} ${c.sessionId === selectedSessionId ? "selected" : ""}" data-sid="${esc(c.sessionId)}">
        <div class="row between">
          <strong>${esc(c.customerName || c.sessionId.slice(0, 10))}</strong>
          <div class="row" style="gap:4px">
            ${channelBadge(c)}
            ${c.effectiveRoleId && c.effectiveRoleId !== "guest" ? '<span class="badge ok">' + esc(c.effectiveRoleId) + "</span>" : ""}
            ${isBotPaused(c.botPausedUntil) ? '<span class="badge warn">Tạm dừng AI</span>' : ""}
            ${c.salesStage ? '<span class="badge warn">' + esc(c.salesStage) + "</span>" : ""}
            <span class="badge ${c.flagged ? "err" : c.status === "resolved" ? "ok" : "muted"}">${esc(c.flagged ? (c.lastRating === "down" ? "FLAGGED 👎" : "FLAGGED") : c.status)}</span>
          </div>
        </div>
        <div style="margin:4px 0;font-size:13px">${esc((c.lastUserMessage || "").slice(0, 90))}</div>
        <div class="muted">${c.messageCount} msgs · ${esc(c.lang)} · ${esc(c.updatedAt.replace("T", " ").slice(0, 16))}</div>
      </div>`).join("");

    list.querySelectorAll(".list-item").forEach((el) => {
      el.addEventListener("click", () => loadConversationDetail(el.dataset.sid));
    });
  }

  function renderTranscriptHtml(c, messages) {
    return (messages || []).map((m, idx, arr) => {
      const prevUser = m.role === "assistant"
        ? [...arr.slice(0, idx)].reverse().find((x) => x.role === "user")
        : null;
      const isHumanAdmin = m.layer === "human_admin";
      const costStr = typeof m.estCostUsd === "number" ? "$" + m.estCostUsd.toFixed(6) : "";
      const roleLabel = isHumanAdmin ? "NHÂN VIÊN" : m.role.toUpperCase();
      return `
      <div class="msg-box ${m.role} ${isHumanAdmin ? "human-admin" : ""} ${m.rating === "down" ? "rated-down" : ""}">
        <div class="msg-meta">
          <strong>${roleLabel}</strong>
          ${isHumanAdmin ? '<span class="badge ok">Trả lời trực tiếp</span>' : ""}
          <span>${esc(m.createdAt.replace("T", " ").slice(0, 19))}</span>
          ${m.hasImages ? '<span class="badge muted">' + m.imageCount + " img</span>" : ""}
          ${!isHumanAdmin && m.model ? "<span>" + esc(m.provider || "") + "/" + esc(m.model) + (m.fallbackUsed ? " (fallback)" : "") + "</span>" : ""}
          ${m.tierUsed ? '<span class="badge muted">tier: ' + esc(m.tierUsed) + "</span>" : ""}
          ${costStr ? '<span class="badge muted">' + esc(costStr) + "</span>" : ""}
          ${m.rating ? '<span class="badge ' + (m.rating === "down" ? "err" : "ok") + '">Rated: ' + (m.rating === "down" ? "👎" : "👍") + "</span>" : ""}
          ${m.role === "assistant" && !isHumanAdmin && !c.agentId && can("golden:write") ? '<button class="btn sm teach-bot-btn" data-msg-id="' + esc(m.id) + '" data-q="' + esc(prevUser ? prevUser.content : "") + '" data-a="' + esc(m.content) + '" data-lang="' + esc(c.lang || "vi") + '">Dạy Bot / Lưu câu mẫu</button>' : ""}
        </div>
        <div class="msg-content">${isHumanAdmin ? renderRichMarkdown(m.content) : esc(m.content)}</div>
        ${m.feedbackNote ? '<div class="muted" style="color:#b91c1c;margin-top:6px"><strong>User note:</strong> ' + esc(m.feedbackNote) + "</div>" : ""}
      </div>`;
    }).join("");
  }

  async function loadConversationDetail(sessionId) {
    clearConvPoll();
    try {
      const data = await api("/api/admin/conversations/" + encodeURIComponent(sessionId));
      selectedSessionId = sessionId;
      const c = data.conversation;
      const pane = $("convDetailPane");
      const canReply = Boolean(c.canReply && can("conversations:write"));
      const channelLabel = c.connectionName || c.channel || "kênh";
      const maxReplyChars = Number(c.maxReplyChars || 2000);
      const richFormat = c.richFormat || "plain";
      const showZaloExtras = richFormat === "zalo-markdown";
      const leadChips = c.leadState && typeof c.leadState === "object"
        ? Object.entries(c.leadState)
            .filter(([, v]) => v !== null && v !== undefined && v !== "" && !(Array.isArray(v) && !v.length))
            .map(([k, v]) => '<span class="lead-chip"><strong>' + esc(k) + ":</strong>" + esc(typeof v === "object" ? JSON.stringify(v) : String(v)) + "</span>")
            .join("")
        : "";
      const leadSummaryHtml = c.leadState
        ? '<div class="lead-chips">' +
            (c.salesStage ? '<span class="badge warn">' + esc(c.salesStage) + "</span>" : "") +
            leadChips +
          "</div>" +
          '<details class="collapsible" style="margin-top:8px;padding:6px 10px"><summary style="font-size:12px">Xem JSON Lead State đầy đủ</summary><pre style="margin:6px 0 0;white-space:pre-wrap;font-size:11px;color:var(--muc-nhat)">' + esc(JSON.stringify(c.leadState, null, 2)) + "</pre></details>"
        : "";
      const takeoverAndReplyHtml = canReply ? `
        <div class="conv-composer-dock">
          <div class="takeover-bar ${isBotPaused(c.botPausedUntil) ? "paused" : ""}" id="channelTakeoverBar">
            <div id="channelPauseLabel"><strong>${esc(formatPauseLabel(c.botPausedUntil))}</strong></div>
            <div class="row" style="gap:6px">
              <button class="btn sm" id="pauseBot60Btn" type="button">Tạm dừng AI 1h</button>
              <button class="btn sm" id="pauseBotInfBtn" type="button">Tạm dừng vô thời hạn</button>
              <button class="btn sm primary" id="resumeBotBtn" type="button">Bật lại AI</button>
            </div>
          </div>
          <div class="rte-box" id="channelReplyBox">
            <div class="rte-toolbar">
              <button class="rte-btn" type="button" data-cmd="bold" title="Đậm"><b>B</b></button>
              <button class="rte-btn" type="button" data-cmd="italic" title="Nghiêng"><i>I</i></button>
              <button class="rte-btn" type="button" data-cmd="strikeThrough" title="Gạch ngang"><s>S</s></button>
              <button class="rte-btn" type="button" data-cmd="blockquote" title="Trích dẫn">&gt; Quote</button>
              <button class="rte-btn" type="button" data-cmd="insertUnorderedList" title="Danh sách">• List</button>
              <button class="rte-btn" type="button" data-cmd="insertOrderedList" title="Đánh số">1. List</button>
              <button class="rte-btn" type="button" data-cmd="createLink" title="Chèn link">Link</button>
              ${showZaloExtras ? `
                <button class="rte-btn" type="button" data-cmd="underline" title="Gạch chân"><u>U</u></button>
                <button class="rte-btn" type="button" data-cmd="richBig" title="Chữ lớn">A+</button>
                <button class="rte-btn" type="button" data-cmd="richColor" data-val="red" title="Màu đỏ"><span class="rte-color-dot" style="background:#db342e"></span></button>
                <button class="rte-btn" type="button" data-cmd="richColor" data-val="orange" title="Màu cam"><span class="rte-color-dot" style="background:#f27806"></span></button>
                <button class="rte-btn" type="button" data-cmd="richColor" data-val="yellow" title="Màu vàng"><span class="rte-color-dot" style="background:#d99a00"></span></button>
                <button class="rte-btn" type="button" data-cmd="richColor" data-val="green" title="Màu xanh"><span class="rte-color-dot" style="background:#15a85f"></span></button>
              ` : ""}
            </div>
            <div class="rte-editor" id="channelRteEditor" contenteditable="true" data-placeholder="Nhập tin nhắn trả lời trực tiếp cho khách qua ${esc(channelLabel)}... (Ctrl+Enter để gửi)"></div>
            <div class="rte-preview" id="channelRtePreview"></div>
            <div class="rte-footer">
              <div class="row" style="gap:8px">
                <span class="muted" id="channelRteCount">0 / ${maxReplyChars} ký tự · 0 tin</span>
                <button class="btn sm" id="channelRtePreviewToggle" type="button">Xem trước bản gửi</button>
              </div>
              <div class="row" style="gap:8px">
                <select class="inline" id="channelPauseDuration" style="font-size:12px">
                  <option value="60" selected>Tạm dừng AI 60 phút</option>
                  <option value="30">Tạm dừng AI 30 phút</option>
                  <option value="1440">Tạm dừng AI 24 giờ</option>
                  <option value="indefinite">Tạm dừng AI vô thời hạn</option>
                  <option value="0">Không tạm dừng AI</option>
                </select>
                <button class="btn sm primary" id="channelSendReplyBtn" type="button">Gửi qua ${esc(channelLabel)}</button>
              </div>
            </div>
          </div>
        </div>
      ` : "";
      const canEditConvRole = Boolean(c.connectionId && c.connectionId !== "website" && c.externalUserId && can("roles:write"));
      const convRoleInlineHtml = canEditConvRole
        ? '<div class="row" style="gap:6px;margin-top:6px">' +
            '<span class="muted">Đổi Role User:</span>' +
            '<select class="inline" id="convRoleSelect" aria-label="Role của user">' + roleOptions(c.effectiveRoleId || "guest") + "</select>" +
            '<button class="btn sm primary" id="convSaveRoleBtn" type="button">Lưu Role</button>' +
            '<button class="btn sm" id="convResetRoleBtn" type="button">Về mặc định</button>' +
          "</div>"
        : "";
      pane.innerHTML = `
        <div class="conv-header">
          <div class="row between">
            <div class="row" style="gap:6px">
              ${c.customerName ? "<strong>" + esc(c.customerName) + "</strong>" : "<strong>Khách ẩn danh</strong>"}
              ${channelBadge(c)}
              ${c.agentId ? '<span class="badge muted">Bot: ' + esc(c.agentName || c.agentId) + "</span>" : ""}
              <span class="badge ${c.effectiveRoleId && c.effectiveRoleId !== "guest" ? "ok" : "muted"}">Role: ${esc(c.effectiveRoleId || "guest")}</span>
              <span class="badge ${c.flagged ? "err" : c.status === "resolved" ? "ok" : "muted"}">${esc(c.flagged ? "FLAGGED" : c.status)}</span>
            </div>
            <div class="row">
              <button class="btn sm primary" id="resolveConvBtn">Đánh dấu đã xong</button>
              <button class="btn sm" id="reopenConvBtn">Mở lại</button>
            </div>
          </div>
          ${c.flagReason ? '<div class="muted" style="color:var(--son);margin-top:5px"><strong>Lý do gắn cờ:</strong> ' + esc(c.flagReason) + "</div>" : ""}
          ${leadSummaryHtml}
          <details class="collapsible" style="margin-top:8px;padding:6px 10px">
            <summary style="font-size:12px">Thông tin phiên, Role &amp; Ghi chú nội bộ${c.adminNotes ? " (có ghi chú)" : ""}</summary>
            <div class="collapsible-body" style="margin-top:8px;padding-top:8px">
              <div class="muted" style="margin-bottom:6px">Session <code>${esc(c.sessionId)}</code>${c.externalUserId ? " · User ID: <code>" + esc(c.externalUserId) + "</code>" : ""}</div>
              ${convRoleInlineHtml}
              <label class="field" style="margin-top:8px;margin-bottom:8px">
                Ghi chú nội bộ (Admin Notes)
                <textarea id="adminNotesInput" rows="2" placeholder="Ghi chú xử lý nội bộ...">${esc(c.adminNotes || "")}</textarea>
              </label>
              <button class="btn sm" id="saveNotesBtn">Lưu ghi chú</button>
            </div>
          </details>
        </div>
        <div id="convTranscriptBox" class="conv-thread">
          ${renderTranscriptHtml(c, data.messages)}
          <div id="teachBotBox" class="inset" style="display:none;margin-top:10px">
            <div class="row between" style="margin-bottom:8px">
              <strong>Dạy Bot / Lưu câu trả lời mẫu (Golden QA)</strong>
              <button class="btn sm" id="closeTeachBotBtn" type="button">Đóng</button>
            </div>
            <div class="grid2" style="margin-bottom:8px">
              <label class="field">Ngôn ngữ
                <select id="teachLang"><option value="vi">Tiếng Việt (vi)</option><option value="en">English (en)</option></select>
              </label>
              <label class="field">Tag tình huống
                <select id="teachTag">
                  <option value="objection">objection (Xử lý từ chối / chê đắt)</option>
                  <option value="pricing">pricing (Báo giá / gói cước)</option>
                  <option value="product">product (Sản phẩm / tính năng)</option>
                  <option value="greeting">greeting (Chào hỏi)</option>
                  <option value="general">general (Khác)</option>
                </select>
              </label>
            </div>
            <label class="field" style="margin-bottom:8px">Câu hỏi chuẩn hóa của khách
              <textarea id="teachQuestion" rows="2"></textarea>
            </label>
            <label class="field" style="margin-bottom:8px">Câu trả lời mẫu chuẩn phong cách của bạn
              <textarea id="teachAnswer" rows="4"></textarea>
            </label>
            <input type="hidden" id="teachSourceMsgId" value="" />
            <div class="row">
              <button class="btn sm primary" id="saveTeachBotBtn" type="button">Lưu &amp; Embed vào Golden QA</button>
              <span id="teachBotStatus" class="muted"></span>
            </div>
          </div>
        </div>
        ${takeoverAndReplyHtml}
      `;

      $("resolveConvBtn").addEventListener("click", async () => {
        try {
          await api("/api/admin/conversations/" + encodeURIComponent(sessionId), {
            method: "PATCH",
            body: JSON.stringify({ status: "resolved", flagged: false, adminNotes: $("adminNotesInput").value }),
          });
          toast("Conversation marked resolved.");
          await loadConversations();
          await loadConversationDetail(sessionId);
        } catch (err) { toast(err.message, true); }
      });
      $("reopenConvBtn").addEventListener("click", async () => {
        try {
          await api("/api/admin/conversations/" + encodeURIComponent(sessionId), {
            method: "PATCH",
            body: JSON.stringify({ status: "open", flagged: false }),
          });
          toast("Conversation reopened.");
          await loadConversations();
          await loadConversationDetail(sessionId);
        } catch (err) { toast(err.message, true); }
      });
      $("saveNotesBtn").addEventListener("click", async () => {
        try {
          await api("/api/admin/conversations/" + encodeURIComponent(sessionId), {
            method: "PATCH",
            body: JSON.stringify({ adminNotes: $("adminNotesInput").value }),
          });
          toast("Notes saved.");
        } catch (err) { toast(err.message, true); }
      });

      if (canEditConvRole) {
        $("convSaveRoleBtn").addEventListener("click", async () => {
          const roleId = $("convRoleSelect").value;
          try {
            await api(
              "/api/admin/channels/" + encodeURIComponent(c.connectionId) + "/user-roles/" + encodeURIComponent(c.externalUserId),
              {
                method: "PUT",
                body: JSON.stringify({
                  roleId,
                  displayName: c.customerName || undefined,
                }),
              }
            );
            toast('Đã gán role "' + roleId + '" cho user ' + c.externalUserId + ".");
            await Promise.all([
              loadConversationDetail(sessionId),
              loadConversations(),
              can("roles:read") ? loadRoles() : Promise.resolve(),
            ]);
          } catch (err) { toast(err.message, true); }
        });
        $("convResetRoleBtn").addEventListener("click", async () => {
          try {
            await api(
              "/api/admin/channels/" + encodeURIComponent(c.connectionId) + "/user-roles/" + encodeURIComponent(c.externalUserId),
              { method: "DELETE" }
            );
            toast("Đã gỡ role riêng — user quay về role mặc định của kênh.");
            await Promise.all([
              loadConversationDetail(sessionId),
              loadConversations(),
              can("roles:read") ? loadRoles() : Promise.resolve(),
            ]);
          } catch (err) { toast(err.message, true); }
        });
      }

      if (canReply) {
        const editor = $("channelRteEditor");
        const previewEl = $("channelRtePreview");
        const countEl = $("channelRteCount");
        const sendBtn = $("channelSendReplyBtn");
        const takeoverBar = $("channelTakeoverBar");
        const pauseLabel = $("channelPauseLabel");
        let previewVisible = false;
        let lastMsgCount = (data.messages || []).length;

        function updateTakeoverBarUI(pausedUntil) {
          const paused = isBotPaused(pausedUntil);
          takeoverBar.classList.toggle("paused", paused);
          pauseLabel.innerHTML = "<strong>" + esc(formatPauseLabel(pausedUntil)) + "</strong>";
        }

        async function refreshTranscriptOnly() {
          if (selectedSessionId !== sessionId) return;
          try {
            const latest = await api("/api/admin/conversations/" + encodeURIComponent(sessionId));
            updateTakeoverBarUI(latest.conversation.botPausedUntil);
            const msgs = latest.messages || [];
            if (msgs.length !== lastMsgCount) {
              lastMsgCount = msgs.length;
              const box = $("convTranscriptBox");
              if (box) {
                box.innerHTML = renderTranscriptHtml(latest.conversation, msgs);
                box.scrollTop = box.scrollHeight;
              }
            }
          } catch {}
        }

        convPollTimer = setInterval(refreshTranscriptOnly, 8000);

        async function setBotPause(paused, minutes) {
          try {
            const res = await api("/api/admin/conversations/" + encodeURIComponent(sessionId) + "/bot-pause", {
              method: "POST",
              body: JSON.stringify({ paused, minutes }),
            });
            updateTakeoverBarUI(res.botPausedUntil);
            toast(paused ? "Đã tạm dừng AI cho hội thoại này." : "Đã bật lại AI tự động.");
            await loadConversations();
          } catch (err) { toast(err.message, true); }
        }

        $("pauseBot60Btn").addEventListener("click", () => setBotPause(true, 60));
        $("pauseBotInfBtn").addEventListener("click", () => setBotPause(true, null));
        $("resumeBotBtn").addEventListener("click", () => setBotPause(false, null));

        function updateRteMeta() {
          const md = htmlToMarkdown(editor);
          const formatted = formatChannelPreview(md, richFormat);
          const len = formatted.length;
          const chunks = len === 0 ? 0 : Math.ceil(len / maxReplyChars);
          countEl.textContent = len + " / " + maxReplyChars + " ký tự · " + chunks + " tin";
          if (previewVisible) previewEl.textContent = formatted || "(Trống)";
        }

        editor.addEventListener("input", updateRteMeta);
        editor.addEventListener("paste", (ev) => {
          ev.preventDefault();
          const text = (ev.clipboardData || window.clipboardData).getData("text/plain") || "";
          document.execCommand("insertText", false, text);
          updateRteMeta();
        });

        const RICH_COLORS = { red: "#db342e", orange: "#f27806", yellow: "#d99a00", green: "#15a85f" };
        $("channelReplyBox").querySelectorAll(".rte-btn").forEach((btn) => {
          btn.addEventListener("mousedown", (ev) => ev.preventDefault());
          btn.addEventListener("click", () => {
            editor.focus();
            const cmd = btn.getAttribute("data-cmd");
            const val = btn.getAttribute("data-val");
            if (cmd === "richColor" && val && RICH_COLORS[val]) {
              const sel = window.getSelection();
              const selectedText = sel ? sel.toString() : "";
              if (!selectedText) { toast("Hãy bôi đen đoạn chữ trước khi đổi màu.", true); return; }
              document.execCommand("insertHTML", false, '<span data-rich-color="' + val + '" style="color:' + RICH_COLORS[val] + '">' + esc(selectedText) + "</span>");
            } else if (cmd === "richBig") {
              const sel = window.getSelection();
              const selectedText = sel ? sel.toString() : "";
              if (!selectedText) { toast("Hãy bôi đen đoạn chữ trước khi tăng cỡ chữ.", true); return; }
              document.execCommand("insertHTML", false, '<span data-rich-big="1" style="font-size:1.18em;font-weight:600">' + esc(selectedText) + "</span>");
            } else if (cmd === "blockquote") {
              document.execCommand("formatBlock", false, "BLOCKQUOTE");
            } else if (cmd === "createLink") {
              const url = window.prompt("Nhập URL (https://...):", "https://");
              if (url && /^https?:\/\//i.test(url.trim())) {
                const sel = window.getSelection();
                const selectedText = sel && sel.toString().trim() ? sel.toString().trim() : url.trim();
                document.execCommand("insertHTML", false, '<a href="' + esc(url.trim()) + '" target="_blank" rel="noopener noreferrer">' + esc(selectedText) + "</a>");
              }
            } else {
              document.execCommand(cmd, false, null);
            }
            updateRteMeta();
          });
        });

        $("channelRtePreviewToggle").addEventListener("click", () => {
          previewVisible = !previewVisible;
          previewEl.style.display = previewVisible ? "block" : "none";
          $("channelRtePreviewToggle").textContent = previewVisible ? "Ẩn xem trước" : "Xem trước bản gửi";
          updateRteMeta();
        });

        async function sendChannelReply() {
          const md = htmlToMarkdown(editor);
          if (!md.trim()) { toast("Vui lòng nhập nội dung tin nhắn.", true); return; }
          const durVal = $("channelPauseDuration").value;
          const pauseMinutes = durVal === "indefinite" ? null : Number(durVal);
          sendBtn.disabled = true;
          sendBtn.textContent = "Đang gửi...";
          try {
            const res = await api("/api/admin/conversations/" + encodeURIComponent(sessionId) + "/reply", {
              method: "POST",
              body: JSON.stringify({ markdown: md, pauseMinutes }),
            });
            editor.innerHTML = "";
            updateRteMeta();
            updateTakeoverBarUI(res.botPausedUntil);
            toast("Đã gửi qua " + channelLabel + " (" + res.chunksSent + " tin).");
            await refreshTranscriptOnly();
            await loadConversations();
          } catch (err) {
            toast(err.message, true);
          } finally {
            sendBtn.disabled = false;
            sendBtn.textContent = "Gửi qua " + channelLabel;
          }
        }

        sendBtn.addEventListener("click", sendChannelReply);
        editor.addEventListener("keydown", (ev) => {
          if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") {
            ev.preventDefault();
            sendChannelReply();
          }
        });
      }

      pane.querySelectorAll(".teach-bot-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          $("teachSourceMsgId").value = btn.getAttribute("data-msg-id") || "";
          $("teachQuestion").value = btn.getAttribute("data-q") || "";
          $("teachAnswer").value = btn.getAttribute("data-a") || "";
          $("teachLang").value = btn.getAttribute("data-lang") || "vi";
          $("teachBotStatus").textContent = "";
          $("teachBotBox").style.display = "block";
        });
      });
      $("closeTeachBotBtn").addEventListener("click", () => {
        $("teachBotBox").style.display = "none";
      });
      $("saveTeachBotBtn").addEventListener("click", async () => {
        const questionText = $("teachQuestion").value.trim();
        const answerText = $("teachAnswer").value.trim();
        if (!questionText || !answerText) {
          toast("Vui lòng nhập đủ câu hỏi và câu trả lời mẫu.", true);
          return;
        }
        $("teachBotStatus").textContent = "Đang lưu & embed...";
        try {
          const res = await api("/api/admin/golden-qa", {
            method: "POST",
            body: JSON.stringify({
              lang: $("teachLang").value,
              tag: $("teachTag").value,
              questionText,
              answerText,
              sourceMessageId: $("teachSourceMsgId").value || undefined,
            }),
          });
          $("teachBotStatus").textContent = "Đã lưu! Tổng Golden QA đang bật: " + (res.count ?? 0);
          toast("Đã lưu câu mẫu vào Golden QA.");
          if (can("golden:read")) loadGoldenQa().catch(() => {});
        } catch (err) {
          $("teachBotStatus").textContent = "";
          toast(err.message, true);
        }
      });
    } catch (err) { toast(err.message, true); }
  }

  $("reloadConvBtn").addEventListener("click", () => loadConversations().catch((e) => toast(e.message, true)));

