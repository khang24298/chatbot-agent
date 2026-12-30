  // ---------------------------------------------------------------------------
  // Active Learning Tab
  // ---------------------------------------------------------------------------
  let learnFilter = "fixes";
  let learnTargetFilter = "all";
  let selectedProposalId = null;
  let currentProposalData = null;
  let learnPollTimer = null;
  let learnActiveRunId = null;
  const LEARN_RUN_BTN_DEFAULT = "Chạy tổng hợp ngay";

  const TARGET_WRITE_PERM = {
    kb: "kb:write",
    hot_data: "hot:write",
    persona: "persona:write",
    golden_qa: "golden:write",
  };

  const SIGNAL_BADGE_MAP = {
    flagged: { icon: "🚩", label: "Flagged", cls: "err" },
    rating_down: { icon: "👎", label: "Dislike", cls: "err" },
    implicit_dissatisfied: { icon: "🧠", label: "Decision+LLM", cls: "warn" },
    rating_up: { icon: "👍", label: "Helpful", cls: "ok" },
    implicit_positive: { icon: "✨", label: "Positive", cls: "ok" },
  };

  function safeParseJson(raw, fallback) {
    if (!raw) return fallback;
    try { return JSON.parse(raw); } catch { return fallback; }
  }

  function proposalQueryParams() {
    const p = new URLSearchParams();
    if (learnFilter === "fixes") {
      p.set("status", "pending");
      p.set("kind", "fix");
    } else if (learnFilter === "wins") {
      p.set("status", "pending");
      p.set("kind", "reinforce");
    } else if (learnFilter === "applied") {
      p.set("status", "applied");
    } else if (learnFilter === "rejected") {
      p.set("status", "rejected");
    }
    if (learnTargetFilter && learnTargetFilter !== "all") {
      p.set("targetType", learnTargetFilter);
    }
    return p.toString();
  }

  function populateLearningConfigForm(cfg) {
    if (!cfg) return;
    $("learnCfgEnabled").checked = Boolean(cfg.enabled);
    $("learnCfgImplicit").checked = Boolean(cfg.implicitSignalsEnabled);
    $("learnCfgEmailDigest").checked = Boolean(cfg.emailDigestEnabled);
    $("learnCfgHour").value = cfg.dailyRunHourLocal ?? 2;
    $("learnCfgTimezone").value = cfg.timezone || "Asia/Ho_Chi_Minh";
    $("learnCfgMaxConv").value = cfg.maxConversationsPerRun ?? 40;
    $("learnCfgMaxSignals").value = cfg.maxSignalsPerRun ?? 60;

    const pro = cfg.proactive || {};
    $("learnCfgWidgetEnabled").checked = Boolean(pro.widgetEnabled);
    $("learnCfgChannelsEnabled").checked = Boolean(pro.channelsEnabled);
    $("learnCfgWidgetIdle").value = pro.widgetIdleSeconds ?? 90;
    $("learnCfgChannelIdle").value = pro.channelIdleMinutes ?? 20;
    $("learnCfgMinChars").value = pro.minAssistantChars ?? 80;
    $("learnCfgWidgetMax").value = pro.widgetMaxPerSession ?? 2;
    $("learnCfgChannelMax").value = pro.channelMaxPerSession ?? 1;
    $("learnCfgChannelWindow").value = pro.channelMaxWindowHours ?? 12;
    $("learnCfgActiveStart").value = pro.activeHoursStart || "08:00";
    $("learnCfgActiveEnd").value = pro.activeHoursEnd || "21:30";
    $("learnCfgGenMode").value = pro.generationMode || "template";
    $("learnCfgCustomPrompt").value = pro.customPrompt || "";
  }

  function readLearningConfigForm() {
    return {
      enabled: $("learnCfgEnabled").checked,
      dailyRunHourLocal: Number($("learnCfgHour").value || 2),
      timezone: $("learnCfgTimezone").value.trim() || "Asia/Ho_Chi_Minh",
      maxConversationsPerRun: Number($("learnCfgMaxConv").value || 40),
      maxSignalsPerRun: Number($("learnCfgMaxSignals").value || 60),
      implicitSignalsEnabled: $("learnCfgImplicit").checked,
      emailDigestEnabled: $("learnCfgEmailDigest").checked,
      proactive: {
        widgetEnabled: $("learnCfgWidgetEnabled").checked,
        channelsEnabled: $("learnCfgChannelsEnabled").checked,
        widgetIdleSeconds: Number($("learnCfgWidgetIdle").value || 90),
        channelIdleMinutes: Number($("learnCfgChannelIdle").value || 20),
        minAssistantChars: Number($("learnCfgMinChars").value || 80),
        widgetMaxPerSession: Number($("learnCfgWidgetMax").value || 2),
        channelMaxPerSession: Number($("learnCfgChannelMax").value || 1),
        channelMaxWindowHours: Number($("learnCfgChannelWindow").value || 12),
        activeHoursStart: $("learnCfgActiveStart").value.trim() || "08:00",
        activeHoursEnd: $("learnCfgActiveEnd").value.trim() || "21:30",
        timezone: $("learnCfgTimezone").value.trim() || "Asia/Ho_Chi_Minh",
        generationMode: $("learnCfgGenMode").value || "template",
        customPrompt: $("learnCfgCustomPrompt").value || "",
      },
    };
  }

  function stopLearningRunPoll() {
    if (learnPollTimer !== null) {
      clearInterval(learnPollTimer);
      learnPollTimer = null;
    }
  }

  function startLearningRunPoll() {
    if (learnPollTimer !== null) return;
    learnPollTimer = setInterval(() => {
      if (document.body.classList.contains("is-disconnected") || !$("learnRunNowBtn")) {
        stopLearningRunPoll();
        return;
      }
      loadLearningOverview().catch(() => {});
    }, 3000);
  }

  function syncLearningRunState(lr) {
    const btn = $("learnRunNowBtn");
    const banner = $("learnRunStatusBanner");
    const bannerText = $("learnRunStatusText");
    const isRunning = Boolean(lr && lr.status === "running");

    if (isRunning) {
      learnActiveRunId = lr.id || lr.runId || "running";
      if (btn) {
        btn.disabled = true;
        btn.classList.add("is-running");
        btn.innerHTML = '<span class="learn-spinner" aria-hidden="true"></span><span>Đang chạy nền…</span>';
      }
      if (banner) {
        const started = (lr.startedAt || "").slice(11, 19);
        const msg = "Đang tổng hợp nền" + (started ? " (bắt đầu " + started + " UTC)" : "") + ". Hệ thống sẽ tự làm mới và thông báo khi hoàn tất — bạn có thể chuyển tab khác.";
        if (bannerText) bannerText.textContent = msg;
        else banner.textContent = msg;
        banner.style.display = "flex";
      }
      startLearningRunPoll();
      return;
    }

    if (btn) {
      btn.disabled = false;
      btn.classList.remove("is-running");
      btn.textContent = LEARN_RUN_BTN_DEFAULT;
    }
    if (banner) {
      banner.style.display = "none";
      if (bannerText) bannerText.textContent = "";
      else banner.textContent = "";
    }

    if (learnActiveRunId !== null) {
      stopLearningRunPoll();
      learnActiveRunId = null;
      if (lr && lr.status === "failed") {
        toast("Tổng hợp nền thất bại: " + (lr.errorMessage || "Lỗi không xác định"), true);
      } else if (lr) {
        const errNote = lr.errorMessage ? " (có cảnh báo fallback)" : "";
        toast(`Tổng hợp hoàn tất: quét ${lr.signalsScanned ?? 0} tín hiệu, tạo ${lr.proposalsCreated ?? 0} đề xuất${errNote}.`);
      }
      loadLearningProposals().catch(() => {});
    } else {
      stopLearningRunPoll();
    }
  }

  async function loadLearningOverview() {
    const data = await api("/api/admin/learning/overview");
    const pending = data.pending || { fixes: 0, wins: 0, total: 0 };
    $("learnKpiFixes").textContent = String(pending.fixes ?? 0);
    $("learnKpiWins").textContent = String(pending.wins ?? 0);
    $("learnKpiApplied").textContent = String(data.applied7d ?? 0);

    const lr = data.lastRun;
    if (lr) {
      const when = lr.finishedAt || lr.startedAt || "";
      if (lr.status === "running") {
        $("learnKpiLastRun").textContent = `Đang chạy nền… (${when.slice(11, 19)} UTC)`;
      } else {
        $("learnKpiLastRun").textContent = `${lr.status} · +${lr.proposalsCreated} đề xuất (${when.slice(0, 16).replace("T", " ")})`;
      }
    } else {
      $("learnKpiLastRun").textContent = "Chưa chạy lần nào";
    }

    const badge = $("learningBadge");
    if (badge) {
      const total = Number(pending.total || 0);
      badge.textContent = String(total);
      badge.style.display = total > 0 ? "" : "none";
    }
    populateLearningConfigForm(data.config);
    syncLearningRunState(lr);
  }

  async function loadLearningProposals() {
    const qs = proposalQueryParams();
    const data = await api("/api/admin/learning/proposals" + (qs ? "?" + qs : ""));
    const list = data.proposals || [];
    const wrap = $("learnProposalList");
    if (!list.length) {
      wrap.innerHTML = '<div class="empty-state"><strong>Không có đề xuất nào</strong><span>Thử đổi bộ lọc hoặc bấm "Chạy tổng hợp ngay".</span></div>';
      return;
    }
    wrap.innerHTML = list.map((p) => {
      const active = p.id === selectedProposalId ? " active" : "";
      const kindBadge = p.kind === "fix"
        ? '<span class="badge err">Cần sửa</span>'
        : '<span class="badge ok">Đáng khen</span>';
      const prioCls = p.priority === "high" ? "err" : (p.priority === "medium" ? "warn" : "muted");
      return `
        <button type="button" class="conv-item${active}" data-proposal-id="${esc(p.id)}" style="width:100%;text-align:left">
          <div class="row between" style="margin-bottom:4px">
            <div class="row" style="gap:4px">${kindBadge}<span class="badge muted">${esc(p.targetType)}</span></div>
            <span class="badge ${prioCls}">${esc(p.priority)} · ${esc(p.signalCount)}x</span>
          </div>
          <div style="font-weight:600;margin-bottom:2px">${esc(p.title)}</div>
          <div class="muted" style="font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(p.targetId || p.topicKey)}</div>
        </button>
      `;
    }).join("");

    wrap.querySelectorAll("[data-proposal-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        loadLearningProposalDetail(btn.dataset.proposalId).catch((e) => toast(e.message, true));
      });
    });
  }

  function renderPayloadEditor(prop, payload) {
    const t = prop.targetType;
    if (t === "kb") {
      return `
        <div class="grid-2" style="gap:8px;margin-bottom:8px">
          <label class="field">Chế độ
            <select id="lpKbMode">
              <option value="append_section"${payload.mode === "append_section" ? " selected" : ""}>append_section</option>
              <option value="replace_section"${payload.mode === "replace_section" ? " selected" : ""}>replace_section</option>
              <option value="create_doc"${payload.mode === "create_doc" ? " selected" : ""}>create_doc</option>
            </select>
          </label>
          <label class="field">Source ID
            <input id="lpKbSourceId" type="text" value="${esc(payload.sourceId || "")}" />
          </label>
          <label class="field">Tên tài liệu
            <input id="lpKbDocName" type="text" value="${esc(payload.docName || "")}" />
          </label>
          <label class="field">Section Heading
            <input id="lpKbHeading" type="text" value="${esc(payload.sectionHeading || "")}" />
          </label>
        </div>
        <div class="learning-diff-grid">
          <div class="learning-diff-box">
            <div class="muted" style="margin-bottom:4px">Trước (Original Snippet)</div>
            <pre class="learning-pre">${esc(payload.originalSnippet || "(Không có)")}</pre>
          </div>
          <div class="learning-diff-box">
            <label class="field">Sau (Proposed Markdown)
              <textarea id="lpKbMarkdown" rows="8">${esc(payload.proposedMarkdown || "")}</textarea>
            </label>
          </div>
        </div>
      `;
    }
    if (t === "hot_data") {
      return `
        <div class="grid-2" style="gap:8px;margin-bottom:8px">
          <label class="field">Hot Source ID
            <input id="lpHotSourceId" type="text" value="${esc(payload.hotSourceId || "")}" />
          </label>
          <label class="field">Chế độ
            <select id="lpHotMode">
              <option value="append"${payload.mode === "append" ? " selected" : ""}>append</option>
              <option value="replace_full"${payload.mode === "replace_full" ? " selected" : ""}>replace_full</option>
            </select>
          </label>
        </div>
        <div class="learning-diff-grid">
          <div class="learning-diff-box">
            <div class="muted" style="margin-bottom:4px">Trước (Original Content)</div>
            <pre class="learning-pre">${esc(payload.originalContent || "(Không có)")}</pre>
          </div>
          <div class="learning-diff-box">
            <label class="field">Sau (Proposed Content)
              <textarea id="lpHotContent" rows="8">${esc(payload.proposedContent || "")}</textarea>
            </label>
          </div>
        </div>
      `;
    }
    if (t === "persona") {
      const fields = ["customInstructions", "objectionPlaybook", "salesPlaybook", "productFactsVi", "productFactsEn"];
      return `
        <div class="grid-2" style="gap:8px;margin-bottom:8px">
          <label class="field">Trường Persona
            <select id="lpPersonaField">
              ${fields.map((f) => `<option value="${f}"${payload.field === f ? " selected" : ""}>${f}</option>`).join("")}
            </select>
          </label>
          <label class="field">Chế độ
            <select id="lpPersonaMode">
              <option value="append"${payload.mode === "append" ? " selected" : ""}>append</option>
              <option value="replace"${payload.mode === "replace" ? " selected" : ""}>replace</option>
            </select>
          </label>
        </div>
        <div class="learning-diff-grid">
          <div class="learning-diff-box">
            <div class="muted" style="margin-bottom:4px">Trước (Original Value)</div>
            <pre class="learning-pre">${esc(payload.originalValue || "(Không có)")}</pre>
          </div>
          <div class="learning-diff-box">
            <label class="field">Sau (Proposed Value)
              <textarea id="lpPersonaValue" rows="8">${esc(payload.proposedValue || "")}</textarea>
            </label>
          </div>
        </div>
      `;
    }
    // golden_qa
    const tags = ["general", "pricing", "objection", "product", "greeting"];
    return `
      <div class="grid-2" style="gap:8px;margin-bottom:8px">
        <label class="field">Ngôn ngữ
          <select id="lpGqaLang">
            <option value="vi"${payload.lang === "vi" ? " selected" : ""}>vi</option>
            <option value="en"${payload.lang === "en" ? " selected" : ""}>en</option>
          </select>
        </label>
        <label class="field">Tag
          <select id="lpGqaTag">
            ${tags.map((tg) => `<option value="${tg}"${payload.tag === tg ? " selected" : ""}>${tg}</option>`).join("")}
          </select>
        </label>
      </div>
      <label class="field" style="margin-bottom:8px">Câu hỏi mẫu (Question)
        <textarea id="lpGqaQuestion" rows="3">${esc(payload.questionText || "")}</textarea>
      </label>
      <label class="field">Câu trả lời mẫu (Answer)
        <textarea id="lpGqaAnswer" rows="6">${esc(payload.answerText || "")}</textarea>
      </label>
    `;
  }

  function collectEditedPayload(prop, basePayload) {
    const t = prop.targetType;
    if (t === "kb") {
      return Object.assign({}, basePayload, {
        mode: $("lpKbMode").value,
        sourceId: $("lpKbSourceId").value.trim(),
        docName: $("lpKbDocName").value.trim(),
        sectionHeading: $("lpKbHeading").value.trim(),
        proposedMarkdown: $("lpKbMarkdown").value,
      });
    }
    if (t === "hot_data") {
      return Object.assign({}, basePayload, {
        hotSourceId: $("lpHotSourceId").value.trim(),
        mode: $("lpHotMode").value,
        proposedContent: $("lpHotContent").value,
      });
    }
    if (t === "persona") {
      return Object.assign({}, basePayload, {
        field: $("lpPersonaField").value,
        mode: $("lpPersonaMode").value,
        proposedValue: $("lpPersonaValue").value,
      });
    }
    return Object.assign({}, basePayload, {
      lang: $("lpGqaLang").value,
      tag: $("lpGqaTag").value,
      questionText: $("lpGqaQuestion").value,
      answerText: $("lpGqaAnswer").value,
    });
  }

  async function loadLearningProposalDetail(proposalId) {
    selectedProposalId = proposalId;
    document.querySelectorAll("#learnProposalList [data-proposal-id]").forEach((b) => {
      b.classList.toggle("active", b.dataset.proposalId === proposalId);
    });

    const data = await api("/api/admin/learning/proposals/" + encodeURIComponent(proposalId));
    currentProposalData = data;
    const prop = data.proposal;
    const signals = data.signals || [];
    const evidence = data.evidence || [];
    const payload = safeParseJson(prop.adminEditedPayloadJson || prop.proposedPayloadJson, {});

    const canWriteLearning = can("learning:write");
    const targetPerm = TARGET_WRITE_PERM[prop.targetType];
    const canApplyTarget = canWriteLearning && (!targetPerm || can(targetPerm));
    const isPending = prop.status === "pending" || prop.status === "approved";
    const isApplied = prop.status === "applied";

    const signalBadgesHtml = signals.map((s) => {
      const meta = SIGNAL_BADGE_MAP[s.signalType] || { icon: "•", label: s.signalType, cls: "muted" };
      return `
        <div class="card" style="padding:8px 10px;margin-bottom:6px;background:var(--surface-subtle)">
          <div class="row between" style="margin-bottom:4px">
            <span class="badge ${meta.cls}">${meta.icon} ${esc(meta.label)}</span>
            <a href="#conversations/${encodeURIComponent(s.sessionId)}" class="learn-conv-link" data-jump-session="${esc(s.sessionId)}">Mở hội thoại ${esc(s.sessionId.slice(0, 12))}…</a>
          </div>
          ${s.userQuestion ? `<div style="font-size:12.5px"><strong>Khách:</strong> ${esc(s.userQuestion)}</div>` : ""}
          ${s.assistantAnswer ? `<div style="font-size:12.5px;margin-top:2px"><strong>Bot:</strong> ${esc(s.assistantAnswer.slice(0, 240))}</div>` : ""}
          ${s.reason ? `<div class="muted" style="margin-top:2px">Lý do: ${esc(s.reason)}</div>` : ""}
        </div>
      `;
    }).join("");

    const evidenceFallbackHtml = !signals.length && evidence.length ? evidence.map((ev) => `
      <div class="card" style="padding:8px 10px;margin-bottom:6px;background:var(--surface-subtle)">
        <div class="row between">
          <span class="badge muted">${esc(ev.signalType || "signal")}</span>
          ${ev.sessionId ? `<a href="#conversations/${encodeURIComponent(ev.sessionId)}" class="learn-conv-link" data-jump-session="${esc(ev.sessionId)}">Mở hội thoại</a>` : ""}
        </div>
        ${ev.snippet ? `<div style="font-size:12.5px;margin-top:4px">${esc(ev.snippet)}</div>` : ""}
      </div>
    `).join("") : "";

    const pane = $("learnDetailPane");
    pane.innerHTML = `
      <div class="conv-header">
        <div class="row between" style="align-items:flex-start">
          <div>
            <div class="row" style="gap:6px;margin-bottom:4px">
              <span class="badge ${prop.kind === "fix" ? "err" : "ok"}">${prop.kind === "fix" ? "Cần sửa" : "Đáng khen"}</span>
              <span class="badge muted">${esc(prop.targetType)}</span>
              <span class="badge muted">${esc(prop.status)}</span>
              <span class="badge muted">Confidence: ${Math.round((prop.confidence || 0) * 100)}%</span>
            </div>
            <h3 style="margin:0">${esc(prop.title)}</h3>
          </div>
        </div>
      </div>
      <div class="learning-detail-body">
        <div class="card" style="margin-bottom:12px">
          <div style="font-weight:600;margin-bottom:4px">Chẩn đoán</div>
          <div>${esc(prop.diagnosis)}</div>
          ${prop.rootCause ? `<div class="muted" style="margin-top:4px">Nguyên nhân gốc: <code>${esc(prop.rootCause)}</code></div>` : ""}
        </div>

        <div style="margin-bottom:12px">
          <div style="font-weight:600;margin-bottom:6px">Bằng chứng (${signals.length || evidence.length})</div>
          ${signalBadgesHtml || evidenceFallbackHtml || '<div class="muted">Không có tín hiệu đính kèm.</div>'}
        </div>

        <div class="card" style="margin-bottom:12px">
          <div style="font-weight:600;margin-bottom:8px">Nội dung đề xuất (Có thể chỉnh sửa trước khi áp dụng)</div>
          ${renderPayloadEditor(prop, payload)}
        </div>

        <label class="field" style="margin-bottom:12px">Ghi chú duyệt (Review Note)
          <input id="learnReviewNote" type="text" value="${esc(prop.reviewNote || "")}" placeholder="Ghi chú lý do duyệt / từ chối..." />
        </label>

        <div class="row" style="gap:8px;flex-wrap:wrap">
          ${isPending && canApplyTarget ? '<button class="btn primary" id="learnApproveBtn" type="button">Duyệt &amp; Áp dụng (Approve &amp; Apply)</button>' : ""}
          ${isPending && canWriteLearning ? '<button class="btn danger" id="learnRejectBtn" type="button">Từ chối (Reject)</button>' : ""}
          ${isApplied && canApplyTarget ? '<button class="btn danger" id="learnRollbackBtn" type="button">Hoàn tác (Rollback)</button>' : ""}
        </div>
      </div>
    `;

    pane.querySelectorAll("[data-jump-session]").forEach((a) => {
      a.addEventListener("click", (e) => {
        e.preventDefault();
        const sid = a.dataset.jumpSession;
        if (sid && can("conversations:read")) {
          activateTab("conversations");
          if (typeof loadConversationDetail === "function") {
            loadConversationDetail(sid).catch((err) => toast(err.message, true));
          }
        }
      });
    });

    if ($("learnApproveBtn")) {
      $("learnApproveBtn").addEventListener("click", async () => {
        try {
          const editedPayload = collectEditedPayload(prop, payload);
          const reviewNote = ($("learnReviewNote").value || "").trim() || null;
          await api(`/api/admin/learning/proposals/${encodeURIComponent(prop.id)}/approve`, {
            method: "POST",
            body: JSON.stringify({ editedPayload, reviewNote }),
          });
          toast("Đã duyệt và áp dụng đề xuất.");
          await Promise.all([loadLearningOverview(), loadLearningProposals(), loadLearningProposalDetail(prop.id)]);
        } catch (err) { toast(err.message, true); }
      });
    }

    if ($("learnRejectBtn")) {
      $("learnRejectBtn").addEventListener("click", async () => {
        try {
          const reviewNote = ($("learnReviewNote").value || "").trim() || null;
          await api(`/api/admin/learning/proposals/${encodeURIComponent(prop.id)}/reject`, {
            method: "POST",
            body: JSON.stringify({ reviewNote }),
          });
          toast("Đã từ chối đề xuất.");
          await Promise.all([loadLearningOverview(), loadLearningProposals(), loadLearningProposalDetail(prop.id)]);
        } catch (err) { toast(err.message, true); }
      });
    }

    if ($("learnRollbackBtn")) {
      $("learnRollbackBtn").addEventListener("click", async () => {
        try {
          const reason = ($("learnReviewNote").value || "").trim() || null;
          await api(`/api/admin/learning/proposals/${encodeURIComponent(prop.id)}/rollback`, {
            method: "POST",
            body: JSON.stringify({ reason }),
          });
          toast("Đã hoàn tác đề xuất.");
          await Promise.all([loadLearningOverview(), loadLearningProposals(), loadLearningProposalDetail(prop.id)]);
        } catch (err) { toast(err.message, true); }
      });
    }
  }

  async function loadLearningAll() {
    await Promise.all([loadLearningOverview(), loadLearningProposals()]);
  }

  document.querySelectorAll("[data-learn-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      learnFilter = btn.dataset.learnFilter;
      document.querySelectorAll("[data-learn-filter]").forEach((b) => {
        b.classList.toggle("primary", b.dataset.learnFilter === learnFilter);
      });
      loadLearningProposals().catch((e) => toast(e.message, true));
    });
  });

  if ($("learnTargetFilter")) {
    $("learnTargetFilter").addEventListener("change", (e) => {
      learnTargetFilter = e.target.value;
      loadLearningProposals().catch((err) => toast(err.message, true));
    });
  }

  if ($("learnReloadBtn")) {
    $("learnReloadBtn").addEventListener("click", () => {
      loadLearningAll().catch((e) => toast(e.message, true));
    });
  }

  if ($("learnToggleSettingsBtn")) {
    $("learnToggleSettingsBtn").addEventListener("click", () => {
      const p = $("learnSettingsPanel");
      p.style.display = p.style.display === "none" ? "" : "none";
    });
  }
  if ($("learnCloseSettingsBtn")) {
    $("learnCloseSettingsBtn").addEventListener("click", () => {
      $("learnSettingsPanel").style.display = "none";
    });
  }

  if ($("learnSaveConfigBtn")) {
    $("learnSaveConfigBtn").addEventListener("click", async () => {
      try {
        const cfg = readLearningConfigForm();
        const res = await api("/api/admin/learning/config", {
          method: "PUT",
          body: JSON.stringify(cfg),
        });
        populateLearningConfigForm(res.config);
        toast("Đã lưu cấu hình Active Learning.");
      } catch (err) { toast(err.message, true); }
    });
  }

  if ($("learnRunNowBtn")) {
    $("learnRunNowBtn").addEventListener("click", async () => {
      const btn = $("learnRunNowBtn");
      btn.disabled = true;
      btn.classList.add("is-running");
      btn.innerHTML = '<span class="learn-spinner" aria-hidden="true"></span><span>Đang gửi yêu cầu…</span>';
      try {
        const res = await api("/api/admin/learning/run", {
          method: "POST",
          body: JSON.stringify({}),
        });
        toast(res.message || "Đã bắt đầu tổng hợp nền — hệ thống sẽ thông báo khi hoàn tất.");
        syncLearningRunState(res.run || { status: "running" });
        await loadLearningOverview();
      } catch (err) {
        if (String(err.message || "").includes("đang chạy")) {
          toast("Đang có lượt tổng hợp chạy nền — đang theo dõi tiến độ.");
          loadLearningOverview().catch(() => {});
        } else {
          toast(err.message, true);
          btn.disabled = false;
          btn.classList.remove("is-running");
          btn.textContent = LEARN_RUN_BTN_DEFAULT;
        }
      }
    });
  }
