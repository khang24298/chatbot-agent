"""Self-contained 6-tab Admin Console HTML served at GET /admin (Self-Hosted Docker/SQLite)."""

from __future__ import annotations

_ADMIN_PAGE_HTML = r"""<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Local MCP Support — Admin Console</title>
<style>
  :root {
    --bg: #f8fafc;
    --card: #ffffff;
    --border: #e2e8f0;
    --ink: #0f172a;
    --muted: #64748b;
    --brand: #2563eb;
    --brand-hover: #1d4ed8;
    --ok: #16a34a;
    --ok-bg: #dcfce7;
    --warn: #d97706;
    --warn-bg: #fef3c7;
    --err: #dc2626;
    --err-bg: #fee2e2;
    --radius: 10px;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--ink);
    font-size: 14px;
    line-height: 1.45;
  }
  header {
    background: #0f172a;
    color: #fff;
    padding: 14px 20px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  header h1 { margin: 0; font-size: 17px; font-weight: 700; display: flex; align-items: center; gap: 8px; }
  .auth-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .auth-bar input {
    background: #1e293b;
    border: 1px solid #334155;
    color: #fff;
    padding: 7px 10px;
    border-radius: 7px;
    width: 240px;
    font-size: 13px;
  }
  .btn {
    border: 1px solid var(--border);
    background: #fff;
    color: var(--ink);
    padding: 7px 12px;
    border-radius: 7px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .btn:hover { background: #f1f5f9; }
  .btn:disabled { opacity: 0.55; cursor: not-allowed; }
  .btn.primary { background: var(--brand); border-color: var(--brand); color: #fff; }
  .btn.primary:hover { background: var(--brand-hover); }
  .btn.danger { background: #fff; border-color: #fecaca; color: var(--err); }
  .btn.danger:hover { background: var(--err-bg); }
  .btn.sm { padding: 4px 8px; font-size: 12px; }
  nav.tabs {
    background: #fff;
    border-bottom: 1px solid var(--border);
    padding: 0 20px;
    display: flex;
    gap: 4px;
  }
  nav.tabs button {
    border: none;
    background: none;
    padding: 12px 16px;
    font-size: 14px;
    font-weight: 600;
    color: var(--muted);
    cursor: pointer;
    border-bottom: 2px solid transparent;
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }
  nav.tabs button.active { color: var(--brand); border-bottom-color: var(--brand); }
  .badge {
    display: inline-flex;
    align-items: center;
    padding: 2px 7px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 700;
  }
  .badge.ok { background: var(--ok-bg); color: var(--ok); }
  .badge.warn { background: var(--warn-bg); color: var(--warn); }
  .badge.err { background: var(--err-bg); color: var(--err); }
  .badge.muted { background: #e2e8f0; color: #334155; }
  main { max-width: 1200px; margin: 18px auto; padding: 0 18px 40px; }
  .panel { display: none; }
  .panel.active { display: block; }
  .card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 16px;
    margin-bottom: 14px;
  }
  .row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
  .between { justify-content: space-between; }
  .grid { display: grid; gap: 10px; }
  .grid-2, .grid2 { display: grid; gap: 10px; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); }
  .grid-3 { grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); }
  .grid-4 { grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); }
  .gqa-table { width: 100%; border-collapse: collapse; font-size: 13px; }
  .gqa-table th, .gqa-table td { border-bottom: 1px solid var(--border); padding: 8px; text-align: left; vertical-align: top; }
  .gqa-table th { font-size: 12px; color: var(--muted); font-weight: 600; }
  label.field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; font-weight: 600; color: #334155; }
  label.field input, label.field select, label.field textarea {
    font: inherit;
    font-weight: 400;
    padding: 7px 9px;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    background: #fff;
    color: var(--ink);
  }
  label.check { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; cursor: pointer; }
  .route-card {
    border: 1px solid var(--border);
    border-radius: 9px;
    padding: 12px;
    margin-bottom: 10px;
    background: #fcfdff;
  }
  .route-card.disabled { opacity: 0.65; background: #f8fafc; }
  .route-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 10px; }
  .probe-out { font-size: 12px; margin-top: 8px; padding: 7px 10px; border-radius: 6px; background: #f1f5f9; white-space: pre-wrap; }
  .split { display: grid; grid-template-columns: 340px 1fr; gap: 14px; align-items: start; }
  @media (max-width: 860px) { .split { grid-template-columns: 1fr; } }
  .list-item {
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 12px;
    margin-bottom: 8px;
    cursor: pointer;
    background: #fff;
  }
  .list-item:hover { border-color: #93c5fd; }
  .list-item.selected { border-color: var(--brand); background: #eff6ff; }
  .list-item.flagged { border-left: 4px solid var(--err); }
  .toast {
    position: fixed;
    right: 18px;
    bottom: 18px;
    background: #0f172a;
    color: #fff;
    padding: 10px 14px;
    border-radius: 8px;
    font-size: 13px;
    display: none;
    max-width: 420px;
    z-index: 999;
    box-shadow: 0 10px 25px rgba(15, 23, 42, 0.25);
  }
  .toast.show { display: block; }
  .msg-box { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-bottom: 8px; }
  .msg-box.user { background: #eff6ff; border-color: #bfdbfe; }
  .msg-box.assistant { background: #fff; }
  .msg-box.human-admin { background: #f0fdf4; border-color: #86efac; }
  .msg-box.rated-down { border: 2px solid var(--err); background: #fef2f2; }
  .msg-meta { font-size: 11px; color: var(--muted); margin-bottom: 4px; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .msg-content { white-space: pre-wrap; word-break: break-word; font-size: 13px; }
  .msg-content blockquote { border-left: 3px solid #94a3b8; margin: 4px 0; padding-left: 10px; color: #475569; }
  .takeover-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 10px 12px; border-radius: 10px; border: 1px solid #cbd5e1; background: #f8fafc; margin-bottom: 10px; font-size: 12.5px; }
  .takeover-bar.paused { background: #fffbeb; border-color: #fcd34d; }
  .rte-box { border: 1px solid #cbd5e1; border-radius: 10px; overflow: hidden; margin-bottom: 12px; background: #fff; }
  .rte-toolbar { display: flex; flex-wrap: wrap; gap: 4px; padding: 6px 8px; background: #f8fafc; border-bottom: 1px solid #e2e8f0; }
  .rte-btn { border: 1px solid #cbd5e1; background: #fff; color: #0f172a; border-radius: 6px; padding: 3px 8px; font-size: 12px; cursor: pointer; line-height: 1.4; }
  .rte-btn:hover { background: #e2e8f0; }
  .rte-editor { min-height: 100px; max-height: 240px; overflow-y: auto; padding: 10px 12px; font-size: 13.5px; line-height: 1.5; outline: none; }
  .rte-editor:empty:before { content: attr(data-placeholder); color: #94a3b8; pointer-events: none; }
  .rte-editor ul, .rte-editor ol { margin: 4px 0 4px 20px; padding: 0; }
  .rte-editor blockquote { border-left: 3px solid #94a3b8; margin: 4px 0; padding-left: 10px; color: #475569; }
  .rte-editor code { background: #f1f5f9; padding: 1px 4px; border-radius: 4px; }
  .rte-editor a { color: #2563eb; text-decoration: underline; }
  .rte-color-dot { display: inline-block; width: 12px; height: 12px; border-radius: 50%; vertical-align: middle; border: 1px solid rgba(0,0,0,0.18); }
  .rte-footer { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 10px; background: #f8fafc; border-top: 1px solid #e2e8f0; }
  .rte-preview { padding: 8px 12px; background: #f1f5f9; border-top: 1px solid #e2e8f0; font-size: 12px; white-space: pre-wrap; word-break: break-word; color: #334155; display: none; }
  .muted { color: var(--muted); font-size: 12px; }
  code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
  .perm-hidden { display: none !important; }
  .token-box { border: 1px solid #fcd34d; background: var(--warn-bg); border-radius: 8px; padding: 10px 12px; margin-bottom: 12px; }
  .token-box code { word-break: break-all; }
  select.inline, input.inline { font: inherit; font-size: 13px; padding: 5px 8px; border: 1px solid #cbd5e1; border-radius: 6px; background: #fff; color: var(--ink); max-width: 240px; }
  .inset { border: 1px solid var(--border); border-radius: 8px; padding: 12px; margin-top: 10px; background: #f8fafc; }
  .check-list { display: grid; gap: 6px; max-height: 240px; overflow: auto; }
  .group-title { font-size: 12px; font-weight: 600; color: #334155; margin: 12px 0 6px; }
  details.collapsible { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-top: 10px; background: #f8fafc; }
  details.collapsible > summary { cursor: pointer; font-weight: 600; font-size: 13px; color: #1e293b; list-style: none; display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  details.collapsible > summary::-webkit-details-marker { display: none; }
  details.collapsible > summary::after { content: "▸"; font-size: 12px; color: var(--muted); margin-left: auto; }
  details.collapsible[open] > summary::after { content: "▾"; }
  details.collapsible > .collapsible-body { margin-top: 10px; }
  .preview-grid { display: grid; gap: 8px; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); margin-top: 10px; }
  .preview-box { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; background: #fff; font-size: 12.5px; }
  .preview-box .muted { margin-bottom: 4px; }
</style>
</head>
<body>
<header>
  <h1>Local MCP Support — Admin Console <span class="badge muted" style="font-size:11px">Self-Hosted Docker / SQLite</span></h1>
  <div class="auth-bar">
    <input id="apiKeyInput" type="password" placeholder="Bearer ADMIN_API_KEY" autocomplete="off" />
    <button class="btn primary" id="connectBtn">Connect</button>
    <span id="authStatus" class="badge muted">Disconnected</span>
    <span id="whoAmI" class="badge muted perm-hidden"></span>
  </div>
</header>

<nav class="tabs">
  <button class="active" data-tab="models" data-perm="models:read router:read">Model Fallback</button>
  <button data-tab="kb" data-perm="kb:read">Knowledge Base Docs</button>
  <button data-tab="conversations" data-perm="conversations:read">Conversations <span id="flaggedBadge" class="badge err" style="display:none">0</span></button>
  <button data-tab="bots" data-perm="bots:read channels:read roles:read">Bots &amp; Channels</button>
  <button data-tab="persona" data-perm="persona:read golden:read">Persona &amp; Sales</button>
  <button data-tab="access" data-perm="access:manage audit:read">Access</button>
</nav>

<main>
  <div id="notifyBanner" class="token-box" role="status" style="display:none">
    <strong>Bạn chưa nhận được cảnh báo.</strong> Khi khách cần gặp người hoặc chê câu trả lời, hệ thống chưa có chỗ để báo.
    <span id="notifyMissing"></span>, rồi khởi động lại.
  </div>
  <!-- TAB 1: MODEL FALLBACK -->
  <section id="tab-models" class="panel active">
    <div class="card" id="decisionRouterCard" data-perm="router:read">
      <div class="row between" style="margin-bottom:10px">
        <div>
          <strong>Decision Router</strong>
          <div class="muted" style="font-size:12px">Chọn <code>typesafe-jev</code> để một model nhỏ xem trước từng câu hỏi rồi chọn giọng điệu, có nên tra web, mức reasoning (cho route để <em>auto</em>) và hạng route. Hành động của lượt và phiếu liên hệ vẫn do luật có sẵn quyết định. Không dùng khi persona ở chế độ <code>cost-saver</code>, khi khách gửi ảnh hoặc chỉ chào hỏi. Model lỗi hay quá giờ thì chat chạy như khi chọn <code>heuristic</code>; lỗi 3 lần liền thì nghỉ 1 phút.</div>
        </div>
        <button type="button" class="btn primary sm" id="saveDecisionCfgBtn">Save Decision Config</button>
      </div>
      <div class="grid grid-4" style="margin-bottom:10px">
        <label class="field">
          Provider
          <select id="decProvider">
            <option value="heuristic">heuristic (0đ, 0ms)</option>
            <option value="typesafe-jev">typesafe-jev (jev-1.16.0)</option>
          </select>
        </label>
        <label class="field" id="decEndpointField" style="display:none">
          Jev Endpoint
          <select id="decEndpoint">
            <option value="typesafe">TypeSafe API</option>
            <option value="openrouter">OpenRouter</option>
          </select>
        </label>
        <label class="field" id="decApiKeyEnvField" style="display:none">
          API Key Vault/Env Name
          <input id="decApiKeyEnv" placeholder="TYPESAFE_API_KEY" />
        </label>
        <label class="field">
          Closer Threshold (0.05-0.95)
          <input id="decCloserThreshold" type="number" step="0.05" min="0.05" max="0.95" value="0.35" />
        </label>
        <label class="field">
          Timeout (ms, 150-3000)
          <input id="decTimeoutMs" type="number" step="50" min="150" max="3000" value="650" />
        </label>
      </div>
      <div class="row" style="gap:8px;align-items:end">
        <label class="field" style="flex:1">
          Live Test Decision (nhập thử câu khách hỏi)
          <input id="decTestQuery" placeholder="VD: Bên anh 25 người cần xuất hóa đơn VAT, giá hơi cao em ơi" />
        </label>
        <button type="button" class="btn sm" id="runDecisionTestBtn">Live Test Decision</button>
      </div>
      <pre id="decTestResult" class="muted" style="font-size:11px;margin-top:8px;white-space:pre-wrap;display:none"></pre>
    </div>

    <div class="card" id="vaultCard" data-perm="secrets:read">
      <div class="row between" style="margin-bottom:10px">
        <div>
          <strong>API Keys Vault</strong>
          <div class="muted" style="font-size:12px">Encrypted (AES-256-GCM) in SQLite. Vault keys override container env vars; values are write-only and never returned in plaintext. Add <code>TAVILY_API_KEY</code> (tavily.com) to let the bot search the web.</div>
        </div>
        <button class="btn sm" id="toggleVaultListBtn">Hide Keys</button>
      </div>
      <div class="grid grid-3" style="margin-bottom:10px;align-items:end">
        <label class="field">
          Key Name (A-Z, 0-9, _)
          <input id="vaultKeyName" list="vaultKeyNameList" placeholder="e.g. OPENAI_API_KEY or OPENROUTER_API_KEY" autocomplete="off" />
          <datalist id="vaultKeyNameList"></datalist>
        </label>
        <label class="field">
          Secret Value
          <div class="row" style="gap:4px">
            <input id="vaultKeyValue" type="password" placeholder="Paste API key..." autocomplete="new-password" style="flex:1" />
            <button type="button" class="btn sm" id="toggleVaultValBtn">Show</button>
          </div>
        </label>
        <div class="row" style="padding-bottom:1px">
          <button type="button" class="btn primary" id="saveVaultKeyBtn">Save Key</button>
          <button type="button" class="btn" id="clearVaultFormBtn">Clear</button>
        </div>
      </div>
      <div id="vaultKeysWrap"></div>
    </div>

    <div class="card" id="codexCard" data-perm="models:read">
      <div class="row between" style="margin-bottom:8px">
        <div class="row">
          <strong>OpenAI / ChatGPT (Codex OAuth)</strong>
          <span id="codexStatusBadge" class="badge muted">Disconnected</span>
        </div>
        <div class="row">
          <button type="button" class="btn sm primary" id="codexConnectBtn" data-perm="secrets:write">Connect via Device Code</button>
          <button type="button" class="btn sm" id="codexDiscoverBtn" data-perm="models:write" style="display:none">Discover Models</button>
          <button type="button" class="btn sm danger" id="codexDisconnectBtn" data-perm="secrets:write" style="display:none">Disconnect</button>
        </div>
      </div>
      <div id="codexStatusDetail" class="muted" style="font-size:12px"></div>
      <div id="codexDeviceBox" style="display:none;margin-top:10px;padding:10px;border:1px solid var(--border);border-radius:8px">
        <div class="row between" style="margin-bottom:6px">
          <div>
            1. Open <a id="codexVerifyLink" target="_blank" rel="noopener noreferrer"></a>
            &nbsp;|&nbsp; 2. Enter code: <strong id="codexUserCode" style="font-size:16px;letter-spacing:2px;user-select:all">-</strong>
          </div>
          <button type="button" class="btn sm" id="codexCancelPollBtn">Cancel</button>
        </div>
        <div class="muted" style="font-size:12px">Waiting for sign-in confirmation...</div>
      </div>
      <div id="codexModelsOut" class="row" style="display:none;margin-top:10px;flex-wrap:wrap;gap:6px"></div>
    </div>

    <div class="card" data-perm="models:read">
      <div class="row between" style="margin-bottom:12px">
        <div class="row">
          <strong>Ordered Model Fallback Chain</strong>
          <span id="routingSourceBadge" class="badge muted">-</span>
        </div>
        <div class="row" data-perm="models:write">
          <button class="btn sm" id="presetNimBtn">+ NIM Nemotron VL</button>
          <button class="btn sm" id="presetGeminiBtn">+ Gemini 2.5 Flash</button>
          <button class="btn sm" id="presetOpenAiBtn">+ OpenAI GPT-4o-mini</button>
          <button class="btn sm" id="presetCodexBtn">+ OpenAI Codex (gpt-6-luna)</button>
          <button class="btn sm" id="addRouteBtn">+ Custom Route</button>
        </div>
      </div>

      <div class="grid grid-3" style="margin-bottom:12px">
        <label class="field">
          Cooldown (seconds, 0 = off)
          <input id="cooldownInput" type="number" min="0" max="3600" value="60" />
        </label>
        <label class="field">
          Max Retries / Route (0-1)
          <input id="retriesInput" type="number" min="0" max="1" value="0" />
        </label>
        <div class="field">
          <span>Configured Env / Vault Bindings</span>
          <div id="keyEnvsList" class="row" style="padding-top:4px"></div>
        </div>
      </div>

      <div id="routesContainer"></div>

      <div class="row between" style="margin-top:14px">
        <div class="row">
          <button class="btn primary" id="saveModelsBtn" data-perm="models:write">Save Model Config</button>
          <button class="btn" id="reloadModelsBtn">Reload</button>
          <button class="btn" id="resetCooldownBtn" data-perm="models:write">Reset All Cooldowns</button>
        </div>
        <button class="btn danger" id="revertModelsBtn" data-perm="models:write">Revert to Env Default</button>
      </div>
    </div>
  </section>

  <!-- TAB 2: KNOWLEDGE BASE DOCS + HOT-DATA -->
  <section id="tab-kb" class="panel">
    <div class="card" style="padding:10px 14px">
      <div class="row between">
        <div class="row">
          <button class="btn sm primary" id="subTabRagBtn" data-kb-sub="rag">RAG Docs (SQLite Vector Store)</button>
          <button class="btn sm" id="subTabHotBtn" data-kb-sub="hot" data-perm="hot:read">⚡ Hot-Data (Live / No Vector)</button>
        </div>
        <span class="muted" style="font-size:12px">Dùng <code>{{hot:tag}}</code> trong RAG Doc để gắn nhanh Hot-Data mà không lưu vào Vector Store.</span>
      </div>
    </div>

    <div id="kbSubRag">
    <div class="card">
      <div class="row between">
        <div class="row">
          <strong>Knowledge Base Documents</strong>
          <span id="kbMetaSummary" class="muted"></span>
        </div>
        <div class="row">
          <button class="btn sm primary" id="newDocBtn">+ New Doc</button>
          <label class="btn sm" style="margin:0">
            Upload .md/.txt
            <input id="uploadDocInput" type="file" accept=".md,.markdown,.txt" style="display:none" />
          </label>
          <button class="btn sm" id="reindexAllBtn">Reindex All Vectors</button>
          <button class="btn sm" id="syncDriveBtn">Sync Google Drive</button>
          <button class="btn sm" id="reloadKbBtn">Reload</button>
        </div>
      </div>
      <div class="row" style="margin-top:10px">
        <label class="check">Kho tài liệu <select id="kbBaseFilter" class="inline"></select></label>
        <span id="kbBaseNsBadge" class="badge muted" style="display:none"></span>
        <button class="btn sm" id="newBaseBtn" data-perm="kb:write">+ Kho mới</button>
        <button class="btn sm" id="renameBaseBtn" data-perm="kb:write">Đổi tên</button>
        <button class="btn sm danger" id="deleteBaseBtn" data-perm="kb:write">Xóa kho</button>
        <button class="btn sm" id="openCopyDocsBtn" data-perm="kb:write">Chép tài liệu từ kho khác</button>
      </div>
      <div id="newBaseBox" class="inset" style="display:none">
        <div class="grid grid-3" style="align-items:end">
          <label class="field">
            Tên kho tài liệu mới
            <input id="newBaseName" maxlength="80" placeholder="VD: Tài liệu VIP, Chính sách nội bộ" autocomplete="off" />
          </label>
          <label class="field">
            Embedding Model (tuỳ chọn)
            <input id="newBaseEmbedding" maxlength="120" placeholder="Để trống = dùng mặc định" autocomplete="off" />
          </label>
          <div style="padding-bottom:6px">
            <label class="check"><input type="checkbox" id="newBaseIsolated" /> Tách riêng Vector Namespace (<code>kb:&lt;id&gt;</code>)</label>
          </div>
        </div>
        <div class="row" style="margin-top:8px">
          <button class="btn sm primary" id="createBaseConfirmBtn" type="button">Tạo kho</button>
          <button class="btn sm" id="closeNewBaseBtn" type="button">Đóng</button>
        </div>
      </div>
      <div id="copyDocsBox" class="inset" style="display:none">
        <div class="muted" style="margin-bottom:6px">Tạo bản sao riêng trong kho này. Sửa bản sao không ảnh hưởng bản gốc.</div>
        <div id="copyDocsList" class="check-list"></div>
        <div class="row" style="margin-top:8px">
          <button class="btn sm primary" id="copyDocsBtn">Chép tài liệu đã chọn</button>
          <button class="btn sm" id="closeCopyDocsBtn">Đóng</button>
        </div>
      </div>
    </div>

    <div class="split">
      <div class="card" style="padding:12px">
        <div id="kbList"></div>
      </div>
      <div class="card">
        <div class="grid grid-2" style="margin-bottom:10px">
          <label class="field">
            Source ID (slug)
            <input id="docSourceId" placeholder="e.g. admin-troubleshooting-v2" />
          </label>
          <label class="field">
            Document Name
            <input id="docName" placeholder="e.g. 06-custom-faq.md" />
          </label>
          <label class="field">
            Language
            <select id="docLang">
              <option value="bilingual">bilingual</option>
              <option value="vi">vi</option>
              <option value="en">en</option>
            </select>
          </label>
          <label class="field">
            Category
            <select id="docCategory">
              <option value="general">general</option>
              <option value="pricing">pricing</option>
              <option value="install">install</option>
              <option value="troubleshooting">troubleshooting</option>
              <option value="security">security</option>
              <option value="benchmark">benchmark</option>
              <option value="faq">faq</option>
            </select>
          </label>
          <label class="field">
            Kho tài liệu
            <select id="docAccess"></select>
          </label>
        </div>
        <div class="muted" style="margin-bottom:6px">Bot mặc định chỉ đọc "Kho chung". Kho khác chỉ bot được gán kho đó mới đọc (tab Bots &amp; Channels). "Chỉ nội bộ" thì không bot nào đọc.</div>
        <div id="docReconstructedNote" class="muted" style="margin-bottom:6px;display:none">
          Loaded from existing chunks (legacy seed doc). Saving will store the clean raw Markdown.
        </div>
        <label class="field" style="margin-bottom:10px">
          Markdown Content
          <textarea id="docContent" rows="18" placeholder="# Title&#10;&#10;Write Markdown content here..."></textarea>
        </label>
        <div class="row between">
          <div class="row">
            <button class="btn primary" id="saveDocBtn">Save &amp; Re-index</button>
            <span id="docStats" class="muted"></span>
          </div>
          <button class="btn danger" id="deleteDocBtn">Delete Doc</button>
        </div>
      </div>
    </div>
    </div>

    <!-- SUB-TAB 2B: HOT-DATA (NON-VECTOR LIVE CONTEXT) -->
    <div id="kbSubHot" style="display:none">
      <div class="card">
        <div class="row between">
          <div class="row">
            <strong>⚡ Hot-Data (Non-Vector Live Context)</strong>
            <span id="hotMetaSummary" class="muted"></span>
          </div>
          <div class="row">
            <button class="btn sm primary" id="newHotBtn">+ Add Hot-Data</button>
            <button class="btn sm" id="syncAllHotBtn">Sync All Links</button>
            <button class="btn sm" id="reloadHotBtn">Reload</button>
          </div>
        </div>
        <div id="hotTagFilters" class="row" style="margin-top:8px;flex-wrap:wrap"></div>
      </div>

      <div class="split">
        <div class="card" style="padding:12px">
          <div id="hotList"></div>
        </div>
        <div class="card">
          <div class="grid grid-2" style="margin-bottom:10px">
            <label class="field">
              ID (slug)
              <input id="hotId" placeholder="e.g. pricing-live, changelog" />
            </label>
            <label class="field">
              Display Name
              <input id="hotName" placeholder="e.g. Bảng giá &amp; Khuyến mãi" />
            </label>
            <label class="field">
              Input Mode
              <select id="hotInputMode">
                <option value="url">🔗 Link (Sheet / Excel / CSV / JSON / MD)</option>
                <option value="file">📄 File Upload (.xlsx / .csv / .json / .md) or Quick Text</option>
                <option value="webhook">🪝 Webhook Push (Provider Adapter)</option>
              </select>
            </label>
            <label class="field">
              Tags (comma-separated)
              <input id="hotTags" placeholder="pricing, promo, changelog" />
            </label>
            <label class="field">
              Inject Mode
              <select id="hotInjectMode">
                <option value="always">⚡ always (direct into LLM turn)</option>
                <option value="keyword">🔑 keyword (inject on keywords)</option>
                <option value="on-demand">🔧 on-demand (LLM calls get_hot_data)</option>
              </select>
            </label>
            <label class="field">
              Cache Policy
              <select id="hotCachePolicy">
                <option value="versioned">versioned (auto-invalidate on change)</option>
                <option value="bypass">bypass (always live, skip L0/L1)</option>
              </select>
            </label>
            <label class="field">
              Language
              <select id="hotLang">
                <option value="bilingual">bilingual</option>
                <option value="vi">vi</option>
                <option value="en">en</option>
              </select>
            </label>
            <label class="field">
              Refresh Interval (min, 0 = manual)
              <input id="hotRefreshMin" type="number" min="0" max="10080" value="15" />
            </label>
            <label class="field">
              Kho tài liệu (Policy)
              <select id="hotPolicyId"></select>
            </label>
          </div>

          <div class="grid grid-2" style="margin-bottom:10px">
            <label class="field">
              Trigger Keywords (for keyword / bypass)
              <input id="hotKeywords" placeholder="giá, price, promo, khuyến mãi" />
            </label>
            <div class="row" style="align-items:flex-end;gap:12px">
              <label class="field" style="flex:1">
                Max Chars
                <input id="hotMaxChars" type="number" min="200" max="12000" value="4000" />
              </label>
              <label style="display:flex;align-items:center;gap:6px;padding-bottom:8px;font-weight:600">
                <input id="hotEnabled" type="checkbox" checked /> Enabled
              </label>
            </div>
          </div>

          <!-- URL-specific inputs -->
          <div id="hotUrlSection" style="margin-bottom:10px">
            <label class="field" style="margin-bottom:8px">
              Source URL (Google Sheet, .xlsx, .csv, .json, .md, GitHub...)
              <input id="hotUrl" placeholder="https://docs.google.com/spreadsheets/d/.../edit#gid=0" />
            </label>
            <div class="grid grid-2">
              <label class="field">
                Sheet Name / JSON Path (optional)
                <input id="hotSelector" placeholder="Sheet1 hoặc data.pricing" />
              </label>
              <div class="row" style="align-items:flex-end;gap:10px">
                <label style="display:flex;align-items:center;gap:6px;padding-bottom:8px;font-size:13px">
                  <input id="hotUseSa" type="checkbox" /> Private Sheet (Service Account)
                </label>
                <button class="btn sm" id="previewHotUrlBtn" type="button">Read &amp; Preview Link</button>
              </div>
            </div>
          </div>

          <!-- File-specific inputs -->
          <div id="hotFileSection" style="display:none;margin-bottom:10px">
            <div class="row" style="margin-bottom:8px">
              <label class="btn sm" style="margin:0">
                Choose File (.xlsx, .csv, .json, .md, .txt)
                <input id="hotFileInput" type="file" accept=".xlsx,.csv,.tsv,.json,.md,.markdown,.txt" style="display:none" />
              </label>
              <span id="hotFileNameLabel" class="muted">No file chosen (or edit quick text below)</span>
            </div>
          </div>

          <!-- Webhook-specific inputs -->
          <div id="hotWebhookSection" style="display:none;margin-bottom:10px;background:#f8fafc;border:1px solid var(--border);border-radius:8px;padding:10px">
            <div class="grid grid-2" style="margin-bottom:8px">
              <label class="field">
                Webhook Adapter
                <select id="hotWebhookAdapter">
                  <option value="auto">auto (auto-detect provider)</option>
                  <option value="generic">generic (raw MD/CSV or JSON)</option>
                  <option value="google-apps-script">google-apps-script (Sheets push)</option>
                  <option value="github-release">github-release (auto changelog)</option>
                </select>
              </label>
              <label class="field">
                Secret Env Binding
                <select id="hotWebhookSecretEnv">
                  <option value="HOT_DATA_WEBHOOK_SECRET">HOT_DATA_WEBHOOK_SECRET</option>
                  <option value="HOT_DATA_WEBHOOK_SECRET_1">HOT_DATA_WEBHOOK_SECRET_1</option>
                  <option value="HOT_DATA_WEBHOOK_SECRET_2">HOT_DATA_WEBHOOK_SECRET_2</option>
                  <option value="HOT_DATA_WEBHOOK_SECRET_3">HOT_DATA_WEBHOOK_SECRET_3</option>
                </select>
              </label>
            </div>
            <div class="grid grid-2" style="margin-bottom:6px">
              <label class="field">
                Update Mode
                <select id="hotUpdateMode">
                  <option value="replace">replace (pricing tables, full sync)</option>
                  <option value="prepend">prepend (changelogs, append top)</option>
                </select>
              </label>
              <div class="field">
                Push Endpoint
                <input id="hotWebhookUrlDisplay" readonly style="background:#eef2f7;font-family:monospace;font-size:12px" />
              </div>
            </div>
            <div class="muted" style="font-size:12px">
              Send <code>POST</code> with header <code>X-Webhook-Secret: &lt;secret&gt;</code> or <code>X-HotData-Signature: sha256=&lt;hmac&gt;</code>.
            </div>
          </div>

          <label class="field" style="margin-bottom:10px">
            Cached / Previewed Content (sent directly to LLM — 0 Vector Store)
            <textarea id="hotContentPreview" rows="10" placeholder="Click 'Read & Preview' for links/files, or type quick Markdown here..."></textarea>
          </label>

          <div class="row between">
            <div class="row">
              <button class="btn primary" id="saveHotBtn">Save &amp; Sync</button>
              <button class="btn" id="syncOneHotBtn">Sync Now</button>
              <button class="btn sm" id="copyHotTagBtn">Copy {{hot:id}}</button>
              <span id="hotStats" class="muted"></span>
            </div>
            <button class="btn danger" id="deleteHotBtn">Delete</button>
          </div>
        </div>
      </div>
    </div>
  </section>

  <!-- TAB 3: CONVERSATIONS & FEEDBACK -->
  <section id="tab-conversations" class="panel">
    <div class="card">
      <div class="row between">
        <div class="row">
          <strong>User Conversations</strong>
          <button class="btn sm" data-conv-filter="flagged">Flagged</button>
          <button class="btn sm" data-conv-filter="all">All</button>
          <button class="btn sm" data-conv-filter="open">Open</button>
          <button class="btn sm" data-conv-filter="resolved">Resolved</button>
          <select id="convChannel" class="inline" aria-label="Kênh"></select>
          <input id="convSearch" class="inline" type="search" placeholder="Tìm tên khách" aria-label="Tìm tên khách" autocomplete="off" />
        </div>
        <div class="row">
          <span id="notifyStatusBadge" class="badge muted"></span>
          <button class="btn sm" id="reloadConvBtn">Refresh</button>
        </div>
      </div>
    </div>

    <div class="split">
      <div class="card" style="padding:12px">
        <div id="convList"></div>
      </div>
      <div class="card" id="convDetailPane">
        <div class="muted">Select a conversation on the left to inspect transcript and resolve flagged issues.</div>
      </div>
    </div>
  </section>

  <!-- TAB: BOTS & CHANNELS -->
  <section id="tab-bots" class="panel">
    <div class="card" style="padding:10px 14px">
      <div class="row between">
        <div class="row">
          <button class="btn sm primary" id="subTabBotsBtn" data-bots-sub="channels">Kênh &amp; Bot</button>
          <button class="btn sm" id="subTabRolesBtn" data-bots-sub="roles" data-perm="roles:read">Vai trò &amp; Phân quyền dữ liệu</button>
        </div>
        <span class="muted" style="font-size:12px">Mặc định người dùng mang role <code>guest</code>. Gán role theo User ID để mở rộng dữ liệu &amp; công cụ theo từng khách.</span>
      </div>
    </div>

    <div id="botsSubChannels">
    <div class="card" data-perm="channels:read">
      <div class="row between" style="margin-bottom:10px">
        <div>
          <strong>Kênh chat</strong>
          <div class="muted">Mỗi kênh chọn độc lập Bot trả lời và Role mặc định. "Bot mặc định" là bot trong tab Persona &amp; Sales.</div>
        </div>
        <div class="row">
          <button class="btn sm primary" id="newChannelBtn" data-perm="channels:write">+ Thêm kênh</button>
          <button class="btn sm" id="reloadBotsBtn">Reload</button>
        </div>
      </div>
      <div id="channelsWrap" style="overflow:auto"></div>
      <div id="channelForm" class="inset" style="display:none">
        <strong id="channelFormTitle"></strong>
        <div id="channelHelp" class="muted" style="margin:4px 0 10px"></div>
        <div class="grid grid-2">
          <label class="field" id="channelTypeField">Loại kênh <select id="channelType"></select></label>
          <label class="field">Tên hiển thị <input id="channelName" maxlength="80" autocomplete="off" /></label>
          <label class="field">Bot trả lời <select id="channelAgent"></select></label>
          <label class="field">Role mặc định <select id="channelDefaultRole"></select></label>
        </div>
        <div id="channelCredentials" class="grid grid-2" style="margin-top:10px"></div>
        <label class="field" style="margin-top:10px">
          Lời báo ở tin đầu tiên
          <textarea id="channelDisclosure" rows="2" maxlength="1000" placeholder="Để trống: dùng câu có sẵn, báo khách đây là AI và tin nhắn được lưu."></textarea>
        </label>
        <div class="row" style="margin-top:10px">
          <label class="check"><input type="checkbox" id="channelEnabled" checked /> Đang bật</label>
          <button class="btn sm primary" id="saveChannelBtn">Lưu kênh</button>
          <button class="btn sm" id="closeChannelBtn">Đóng</button>
        </div>
      </div>
      <div id="voiceForm" class="inset" style="display:none">
        <strong id="voiceTitle"></strong>
        <div class="muted" style="margin:4px 0 10px">Ô để trống thì kênh dùng đúng như bot. Chỉ điền chỗ kênh này cần khác. Tài liệu, giá và quy tắc luôn theo bot.</div>
        <div id="voiceFields" class="grid" style="grid-template-columns:repeat(auto-fit,minmax(300px,1fr))"></div>
        <div class="row" style="margin-top:12px">
          <button class="btn sm primary" id="saveVoiceBtn" data-perm="persona:write">Lưu giọng điệu</button>
          <button class="btn sm" id="clearVoiceBtn" data-perm="persona:write">Bỏ hết, dùng như bot</button>
          <button class="btn sm" id="closeVoiceBtn">Đóng</button>
        </div>
      </div>
    </div>

    <div class="split" data-perm="bots:read">
      <div class="card" style="padding:12px">
        <div class="row between" style="margin-bottom:10px">
          <strong>Bot riêng</strong>
          <button class="btn sm primary" id="newAgentBtn" data-perm="bots:write">+ Bot mới</button>
        </div>
        <div id="agentList"></div>
      </div>
      <div class="card">
        <div id="agentEmpty" class="muted">Chọn một bot, hoặc tạo bot mới để gán cho kênh. Bot riêng có hướng dẫn, công cụ và kho tài liệu của mình.</div>
        <div id="agentForm" style="display:none">
          <div class="grid grid-2" style="margin-bottom:10px">
            <label class="field">Tên bot <input id="agentName" maxlength="80" autocomplete="off" /></label>
            <label class="field" id="agentTemplateField">Mẫu có sẵn <select id="agentTemplate"></select></label>
          </div>
          <label class="field">
            Hướng dẫn cho bot
            <textarea id="agentInstructions" rows="12" maxlength="20000" placeholder="Bot là ai, giúp khách việc gì, xưng hô thế nào, khi nào chuyển cho người phụ trách..."></textarea>
          </label>
          <div class="muted" style="margin-top:4px">Hệ thống tự thêm quy tắc chỉ trả lời theo tài liệu và cách viết của từng kênh.</div>

          <div class="group-title">Kho tài liệu bot được đọc</div>
          <div id="agentBases" class="check-list"></div>
          <div class="row" style="margin-top:8px" data-perm="kb:write">
            <input id="agentNewBase" class="inline" maxlength="80" placeholder="Tên kho mới" autocomplete="off" />
            <button class="btn sm" id="agentNewBaseBtn">Tạo và chọn kho này</button>
          </div>

          <div class="group-title">Công cụ</div>
          <div id="agentTools" class="check-list"></div>
          <label class="field" style="margin-top:12px;max-width:420px">
            Khi nào được chuyển cho người phụ trách
            <select id="agentHandoff">
              <option value="always">Khi bot thấy cần</option>
              <option value="after_attempts">Sau 3 lượt hỗ trợ, hoặc khi khách yêu cầu</option>
            </select>
          </label>

          <details class="collapsible" id="agentModelDetails">
            <summary><span>Models &amp; Routing</span> <span id="agentModelBadge" class="badge muted">Mặc định</span></summary>
            <div class="collapsible-body">
              <div class="muted" style="margin-bottom:6px">Chọn các Route ID được phép cho bot này (để trống = dùng chuỗi fallback toàn cục). Thứ tự trong ô văn bản quyết định độ ưu tiên.</div>
              <div id="agentRouteChecks" class="check-list" style="margin-bottom:8px"></div>
              <label class="field" style="margin-bottom:10px">
                Route IDs theo thứ tự ưu tiên (phân tách bởi dấu phẩy)
                <input id="agentRouteIdsInput" placeholder="VD: nim-nemotron, gemini-flash (để trống = toàn cục)" autocomplete="off" />
              </label>
              <div class="grid grid-2">
                <label class="field">
                  Preferred Tier
                  <select id="agentPreferredTier">
                    <option value="auto">auto (theo Decision Router)</option>
                    <option value="fast">fast</option>
                    <option value="closer">closer</option>
                  </select>
                </label>
                <label class="field">
                  Decision Router Mode
                  <select id="agentDecisionRouterMode">
                    <option value="inherit">inherit (theo cấu hình hệ thống)</option>
                    <option value="heuristic">heuristic</option>
                    <option value="typesafe-jev">typesafe-jev</option>
                  </select>
                </label>
                <label class="field">
                  Temperature (0.0 – 2.0, trống = mặc định)
                  <input id="agentTemperature" type="number" step="0.1" min="0" max="2" placeholder="VD: 0.3" />
                </label>
                <label class="field">
                  Max Tokens (64 – 32768, trống = mặc định)
                  <input id="agentMaxTokens" type="number" min="64" max="32768" placeholder="VD: 1024" />
                </label>
              </div>
            </div>
          </details>

          <details class="collapsible" id="agentRetrievalDetails">
            <summary><span>Vector &amp; Retrieval</span> <span id="agentRetrievalBadge" class="badge muted">Mặc định</span></summary>
            <div class="collapsible-body">
              <div class="grid grid-3" style="margin-bottom:10px">
                <label class="field">
                  Top-K chunks (1 – 20)
                  <input id="agentTopK" type="number" min="1" max="20" value="4" />
                </label>
                <label class="field">
                  Max Context Tokens (200 – 8000)
                  <input id="agentMaxContextTokens" type="number" min="200" max="8000" value="1200" />
                </label>
                <label class="field">
                  Search Mode
                  <select id="agentSearchMode">
                    <option value="hybrid">hybrid (FTS5 + Vector)</option>
                    <option value="vector">vector</option>
                    <option value="fts">fts</option>
                  </select>
                </label>
              </div>
              <label class="check"><input type="checkbox" id="agentSemanticCache" checked /> Bật Semantic Cache cho bot này</label>
            </div>
          </details>

          <details class="collapsible" id="agentPersonaDetails">
            <summary><span>Persona mặc định của Bot</span> <span id="agentPersonaBadge" class="badge muted">Kế thừa toàn cục</span></summary>
            <div class="collapsible-body">
              <div class="muted" style="margin-bottom:8px">Ô để trống sẽ kế thừa từ tab Persona &amp; Sales toàn cục. Kênh gắn bot này vẫn có thể ghi đè riêng từng mục.</div>
              <div class="grid grid-3" style="margin-bottom:8px">
                <label class="field">Bot tự xưng <input id="apBotPronoun" maxlength="32" placeholder="em" /></label>
                <label class="field">Gọi khách là <input id="apUserPronoun" maxlength="32" placeholder="anh/chị" /></label>
                <label class="field">Độ thân mật
                  <select id="apWarmthLevel">
                    <option value="">Kế thừa toàn cục</option>
                    <option value="1">1 - Trang trọng</option>
                    <option value="2">2 - Lịch sự</option>
                    <option value="3">3 - Tự nhiên</option>
                    <option value="4">4 - Thân thiện</option>
                    <option value="5">5 - Thân mật</option>
                  </select>
                </label>
                <label class="field">Emoji
                  <select id="apUseEmoji">
                    <option value="">Kế thừa toàn cục</option>
                    <option value="none">none</option>
                    <option value="subtle">subtle</option>
                    <option value="friendly">friendly</option>
                  </select>
                </label>
                <label class="field">Số dòng tối đa / đoạn <input id="apMaxParagraphLines" type="number" min="1" max="10" placeholder="4" /></label>
                <label class="field">Kênh liên hệ ưu tiên
                  <select id="apPrimaryContact">
                    <option value="">Kế thừa toàn cục</option>
                    <option value="zalo">Zalo</option>
                    <option value="telegram">Telegram</option>
                    <option value="email">Email</option>
                  </select>
                </label>
              </div>
              <div class="grid grid-4" style="margin-bottom:8px">
                <label class="field">Zalo Phone <input id="apZaloPhone" maxlength="40" /></label>
                <label class="field">Telegram Handle <input id="apTelegramHandle" maxlength="64" /></label>
                <label class="field">Support Email <input id="apSupportEmail" maxlength="120" /></label>
                <label class="field">Hotline <input id="apHotline" maxlength="40" /></label>
              </div>
              <label class="field" style="margin-bottom:8px">Cách chốt (Closing Style) <textarea id="apClosingStyle" rows="2" maxlength="600"></textarea></label>
              <div class="grid grid-2" style="margin-bottom:8px">
                <label class="field">Cụm từ cấm (mỗi dòng hoặc phân tách dấu phẩy) <textarea id="apBannedPhrases" rows="3"></textarea></label>
                <label class="field">Strict Guardrails (mỗi dòng 1 quy tắc) <textarea id="apStrictGuardrails" rows="3"></textarea></label>
              </div>
              <label class="field">Ghi chú Persona <textarea id="apNotes" rows="2" maxlength="1000"></textarea></label>
            </div>
          </details>

          <div class="row between" style="margin-top:14px">
            <button class="btn primary" id="saveAgentBtn" data-perm="bots:write">Lưu bot</button>
            <button class="btn danger" id="deleteAgentBtn" data-perm="bots:write">Xóa bot</button>
          </div>
        </div>
      </div>
    </div>
    </div>

    <!-- SUB-TAB 2: CHAT ROLES & DATA AUTHORIZATION -->
    <div id="botsSubRoles" style="display:none" data-perm="roles:read">
      <div class="split" style="margin-bottom:14px">
        <div class="card" style="padding:12px">
          <div class="row between" style="margin-bottom:10px">
            <strong>Chat Roles</strong>
            <div class="row" style="gap:6px">
              <button class="btn sm primary" id="newRoleBtn" data-perm="roles:write">+ Vai trò mới</button>
              <button class="btn sm" id="reloadRolesBtn">Reload</button>
            </div>
          </div>
          <div id="roleList"></div>
        </div>
        <div class="card">
          <div id="roleEmpty" class="muted">Chọn một vai trò bên trái hoặc bấm "+ Vai trò mới" để cấu hình quyền đọc KB / Hot-Data, công cụ, model và rate limit.</div>
          <div id="roleForm" style="display:none">
            <div class="grid grid-2" style="margin-bottom:10px">
              <label class="field">
                Role ID (slug: a-z, 0-9, -)
                <input id="roleId" maxlength="40" placeholder="VD: vip, partner, staff" autocomplete="off" />
              </label>
              <label class="field">
                Tên hiển thị
                <input id="roleName" maxlength="80" placeholder="VD: Khách VIP" autocomplete="off" />
              </label>
            </div>
            <label class="field" style="margin-bottom:10px">
              Mô tả
              <input id="roleDescription" maxlength="500" placeholder="Mô tả ngắn gọn về phạm vi quyền của vai trò này..." />
            </label>

            <div class="grid grid-2" style="margin-bottom:8px">
              <label class="field">
                Quyền đọc dữ liệu (KB &amp; Hot-Data)
                <select id="roleKbAccessMode">
                  <option value="all_agent_kbs">all_agent_kbs — Tất cả kho của Bot</option>
                  <option value="allowlist">allowlist — Chỉ các kho được tick (giao với Bot)</option>
                </select>
              </label>
              <label class="field">
                Quyền dùng công cụ (Tools)
                <select id="roleToolsMode">
                  <option value="inherit_agent">inherit_agent — Kế thừa công cụ của Bot</option>
                  <option value="allowlist">allowlist — Chỉ các công cụ được tick</option>
                </select>
              </label>
            </div>

            <div id="roleBasesWrap" class="inset" style="margin-bottom:10px">
              <div class="group-title" style="margin-top:0">Kho tài liệu được phép đọc (áp dụng chung cho RAG &amp; Hot-Data)</div>
              <div id="roleBases" class="check-list"></div>
            </div>

            <div id="roleToolsWrap" class="inset" style="margin-bottom:10px">
              <div class="group-title" style="margin-top:0">Công cụ được phép gọi</div>
              <div id="roleTools" class="check-list"></div>
            </div>

            <div class="grid grid-2" style="margin-bottom:10px">
              <label class="field">
                Handoff Rule
                <select id="roleHandoffRule">
                  <option value="inherit">inherit (theo Bot)</option>
                  <option value="always">always (chuyển ngay khi cần)</option>
                  <option value="after_attempts">after_attempts (sau 3 lượt)</option>
                  <option value="disabled">disabled (tắt chuyển người)</option>
                </select>
              </label>
              <label class="field">
                Preferred Tier
                <select id="rolePreferredTier">
                  <option value="inherit">inherit (theo Bot / Router)</option>
                  <option value="fast">fast</option>
                  <option value="closer">closer</option>
                </select>
              </label>
              <label class="field">
                Rate Limit / 10 phút (trống = mặc định)
                <input id="roleRate10m" type="number" min="1" max="10000" placeholder="VD: 30" />
              </label>
              <label class="field">
                Rate Limit / ngày (trống = mặc định)
                <input id="roleRateDay" type="number" min="1" max="100000" placeholder="VD: 500" />
              </label>
            </div>

            <div class="inset" style="margin-bottom:10px">
              <div class="group-title" style="margin-top:0">Route IDs được phép (để trống = kế thừa Bot/Global)</div>
              <div id="roleRouteChecks" class="check-list" style="margin-bottom:8px"></div>
              <label class="field">
                Allowed Route IDs (phân tách dấu phẩy)
                <input id="roleRouteIdsInput" placeholder="VD: gemini-flash, openai-4o-mini" autocomplete="off" />
              </label>
            </div>

            <div style="margin-bottom:10px">
              <label class="check"><input type="checkbox" id="roleCanUseCache" checked /> Cho phép dùng Cache câu trả lời (<code>canUseCache</code>)</label>
            </div>

            <label class="field" style="margin-bottom:12px">
              Hướng dẫn hành vi bổ sung cho Role (additive, không vượt qua System Guardrails)
              <textarea id="roleInstructions" rows="3" maxlength="4000" placeholder="VD: Ưu tiên trả lời chi tiết về gói Enterprise, xưng hô trang trọng..."></textarea>
            </label>

            <div class="row between">
              <button class="btn primary" id="saveRoleBtn" data-perm="roles:write">Lưu vai trò</button>
              <button class="btn danger" id="deleteRoleBtn" data-perm="roles:write">Xóa vai trò</button>
            </div>
          </div>
        </div>
      </div>

      <div class="card" id="userRolesCard">
        <div class="row between" style="margin-bottom:10px">
          <div>
            <strong>Gán Role theo User ID trên từng kênh</strong>
            <span id="userRoleDefaultBadge" class="badge muted" style="margin-left:6px"></span>
            <div class="muted">User chưa có trong danh sách sẽ tự động dùng Role mặc định của kênh.</div>
          </div>
          <div class="row" style="gap:6px">
            <select id="userRoleChannel" class="inline" aria-label="Chọn kênh"></select>
            <input id="userRoleSearch" class="inline" type="search" placeholder="Tìm User ID / tên..." autocomplete="off" />
            <select id="userRoleFilter" class="inline" aria-label="Lọc theo Role"></select>
            <button class="btn sm" id="reloadUserRolesBtn">Reload</button>
          </div>
        </div>

        <div class="inset" style="margin-bottom:12px" data-perm="roles:write">
          <div class="grid grid-4" style="align-items:end">
            <label class="field">
              User ID trên kênh
              <input id="urUserId" maxlength="200" placeholder="VD: 123456789" autocomplete="off" />
            </label>
            <label class="field">
              Role
              <select id="urRoleId"></select>
            </label>
            <label class="field">
              Tên gợi nhớ (tuỳ chọn)
              <input id="urDisplayName" maxlength="120" placeholder="VD: Anh Minh - VIP" autocomplete="off" />
            </label>
            <label class="field">
              Ghi chú (tuỳ chọn)
              <input id="urNote" maxlength="500" placeholder="VD: Khách doanh nghiệp" autocomplete="off" />
            </label>
          </div>
          <div class="row" style="margin-top:8px">
            <button class="btn sm primary" id="saveUserRoleBtn" type="button">Lưu phân quyền User</button>
            <button class="btn sm" id="clearUserRoleFormBtn" type="button">Xóa trắng</button>
          </div>
        </div>

        <div id="userRolesTableWrap" style="overflow:auto"><div class="muted">Chọn một kênh để xem danh sách phân quyền User.</div></div>
      </div>

      <div class="card" id="rolePreviewCard">
        <div style="margin-bottom:10px">
          <strong>Kiểm tra quyền thực tế (Access Preview Simulator)</strong>
          <div class="muted">Mô phỏng chính xác KB, Hot-Data, Tools, Model Routes và Rate Limit mà hệ thống sẽ áp dụng cho một lượt chat.</div>
        </div>
        <div class="row" style="align-items:end;gap:10px">
          <label class="field" style="min-width:220px">
            Kênh
            <select id="previewChannel"></select>
          </label>
          <label class="field" style="flex:1;min-width:220px">
            User ID (để trống = khách ẩn danh / mặc định kênh)
            <input id="previewUserId" maxlength="200" placeholder="VD: 123456789 hoặc để trống" autocomplete="off" />
          </label>
          <button class="btn primary" id="runRolePreviewBtn" type="button">Kiểm tra quyền</button>
        </div>
        <div id="rolePreviewOut" style="margin-top:10px"></div>
      </div>
    </div>
  </section>

  <!-- TAB 4: PERSONA & SALES STUDIO -->
  <section id="tab-persona" class="panel">
    <div class="card" data-perm="persona:read">
      <div class="row between" style="margin-bottom:12px">
        <div>
          <strong>Sales Persona Studio</strong>
          <div class="muted" style="font-size:12px">Cấu hình chế độ hoạt động (<code>cost-saver</code> / <code>sales-pro</code>), xưng hô tiếng Việt tự nhiên, Sales Playbook và Hội thoại mẫu (byte-stable Prompt Caching).</div>
        </div>
        <div class="row">
          <span id="personaVersionBadge" class="badge muted">v: -</span>
          <button type="button" class="btn sm" id="loadLocalMcpPresetBtn">Preset: Local MCP</button>
          <button type="button" class="btn sm" id="loadEnterprisePresetBtn">Preset: Enterprise</button>
          <button type="button" class="btn primary" id="savePersonaBtn">Save Persona</button>
        </div>
      </div>

      <div class="grid grid-3" style="margin-bottom:10px">
        <label class="field">
          Agent Mode
          <select id="personaMode">
            <option value="cost-saver">cost-saver (SMB / Free Tier)</option>
            <option value="sales-pro">sales-pro (SME / Enterprise Sales)</option>
          </select>
        </label>
        <label class="field">
          Brand Name
          <input id="personaBrandName" placeholder="Local MCP" />
        </label>
        <label class="field">
          Max Paragraph Lines (Mobile)
          <input id="personaMaxLines" type="number" min="1" max="10" value="4" />
        </label>
      </div>

      <label class="field" style="margin-bottom:10px">
        Business Context
        <textarea id="personaBusinessContext" rows="3" placeholder="Mô tả ngắn gọn về doanh nghiệp &amp; sản phẩm..."></textarea>
      </label>

      <div class="grid grid-4" style="margin-bottom:10px">
        <label class="field">
          Bot Pronoun (VI)
          <input id="personaBotPronoun" placeholder="em" />
        </label>
        <label class="field">
          User Pronoun (VI)
          <input id="personaUserPronoun" placeholder="anh/chị" />
        </label>
        <label class="field">
          Warmth Level (1-5)
          <select id="personaWarmth">
            <option value="1">1 - Trang trọng B2B</option>
            <option value="2">2 - Lịch sự chuyên nghiệp</option>
            <option value="3" selected>3 - Tự nhiên chuyên nghiệp</option>
            <option value="4">4 - Thân thiện</option>
            <option value="5">5 - Thân mật chủ shop</option>
          </select>
        </label>
        <label class="field">
          Emoji Style
          <select id="personaEmoji">
            <option value="none">none</option>
            <option value="subtle" selected>subtle</option>
            <option value="friendly">friendly</option>
          </select>
        </label>
      </div>

      <div class="grid grid-3" style="margin-bottom:10px">
        <label class="field">
          Zalo Phone
          <input id="personaZalo" placeholder="Optional Zalo phone" />
        </label>
        <label class="field">
          Telegram Handle
          <input id="personaTelegram" placeholder="@khangnguyen81" />
        </label>
        <label class="field">
          Support Email
          <input id="personaEmail" placeholder="contacts@vietclans.org" />
        </label>
      </div>

      <div class="grid grid-3" style="margin-bottom:10px">
        <label class="field">
          Discovery Rule
          <textarea id="personaDiscovery" rows="3"></textarea>
        </label>
        <label class="field">
          Objection Playbook
          <textarea id="personaObjection" rows="3"></textarea>
        </label>
        <label class="field">
          Closing Style
          <textarea id="personaClosing" rows="3"></textarea>
        </label>
      </div>

      <div class="grid grid-2" style="margin-bottom:10px">
        <label class="field">
          Banned Phrases (mỗi dòng 1 cụm từ cấm)
          <textarea id="personaBanned" rows="4"></textarea>
        </label>
        <label class="field">
          Strict Guardrails (mỗi dòng 1 quy tắc)
          <textarea id="personaGuardrails" rows="4"></textarea>
        </label>
      </div>

      <label class="field">
        Golden Dialogues VI (JSON array: <code>[{"user":"...","assistant":"...","note":"..."}]</code>)
        <textarea id="personaGoldenVi" rows="6" style="font-family:monospace;font-size:12px"></textarea>
      </label>

      <div style="margin-top:16px;padding-top:14px;border-top:1px solid var(--border)">
        <div class="row between" style="margin-bottom:8px">
          <div>
            <strong>Bảng sự thật sản phẩm &amp; Phiên bản dự phòng</strong>
            <div class="muted" style="font-size:12px">Để trống = dùng giá trị mặc định trong code. Khi nhập ở đây, bot áp dụng trực tiếp sau ~15 giây mà <strong>không cần sửa code hay rebuild Docker</strong>.</div>
          </div>
          <div class="row">
            <button type="button" class="btn sm" id="loadDefaultFactsBtn">Nạp bảng mặc định</button>
            <button type="button" class="btn sm" id="clearFactsOverrideBtn">Xóa ghi đè</button>
          </div>
        </div>

        <div class="grid grid-2" style="margin-bottom:10px">
          <label class="field">
            Release Version dự phòng (khi manifest lỗi)
            <input id="personaReleaseVersion" placeholder="Mặc định: 1.2.5" />
          </label>
          <label class="field">
            Ngày phát hành (YYYY-MM-DD)
            <input id="personaReleaseDate" placeholder="Mặc định: 2026-12-19" />
          </label>
        </div>

        <label class="field" style="margin-bottom:10px">
          Bảng sự thật sản phẩm — Tiếng Việt (ghi đè mục ## 0 trong prompt sales-pro)
          <textarea id="personaProductFactsVi" rows="10" style="font-family:monospace;font-size:12px" placeholder="Để trống để dùng bảng mặc định trong code, hoặc bấm 'Nạp bảng mặc định' để lấy mẫu rồi sửa nhanh..."></textarea>
        </label>

        <label class="field">
          Product Facts — English (tuỳ chọn, chèn vào prompt sales-pro tiếng Anh)
          <textarea id="personaProductFactsEn" rows="5" style="font-family:monospace;font-size:12px" placeholder="Optional English facts table injected before Brand &amp; Business Context..."></textarea>
        </label>
      </div>
    </div>

    <div class="card" id="goldenQaCard">
      <div class="row between" style="margin-bottom:12px">
        <div>
          <strong>Golden Q&amp;A Manager ("Dạy Bot" Flywheel)</strong>
          <span id="gqaCountBadge" class="badge muted" style="margin-left:6px">0 active</span>
          <div class="muted" style="font-size:12px">Các câu hỏi/trả lời mẫu được embed vào vector namespace <code>golden_qa</code> và tự động bơm vào ngữ cảnh khi khách hỏi câu tương tự.</div>
        </div>
        <div class="row">
          <button type="button" class="btn sm" id="reloadGqaBtn">Reload</button>
          <button type="button" class="btn sm primary" id="newGqaBtn" data-perm="golden:write">+ Add Golden Q&amp;A</button>
        </div>
      </div>

      <div id="gqaFormBox" style="display:none;border:1px solid #cbd5e1;border-radius:10px;padding:12px;margin-bottom:12px;background:#f8fafc">
        <input type="hidden" id="gqaEditId" value="" />
        <div class="grid grid-3" style="margin-bottom:8px">
          <label class="field">Language
            <select id="gqaLang"><option value="vi">vi</option><option value="en">en</option></select>
          </label>
          <label class="field">Tag
            <select id="gqaTag">
              <option value="objection">objection</option>
              <option value="pricing">pricing</option>
              <option value="product">product</option>
              <option value="greeting">greeting</option>
              <option value="general" selected>general</option>
            </select>
          </label>
          <div class="row" style="padding-top:18px">
            <label class="check"><input type="checkbox" id="gqaEnabled" checked /> Enabled</label>
          </div>
        </div>
        <label class="field" style="margin-bottom:8px">Question
          <textarea id="gqaQuestion" rows="2" placeholder="Câu hỏi của khách..."></textarea>
        </label>
        <label class="field" style="margin-bottom:8px">Golden Answer
          <textarea id="gqaAnswer" rows="3" placeholder="Câu trả lời mẫu chuẩn phong cách..."></textarea>
        </label>
        <div class="row">
          <button type="button" class="btn sm primary" id="saveGqaBtn">Save Golden Q&amp;A</button>
          <button type="button" class="btn sm" id="cancelGqaBtn">Cancel</button>
        </div>
      </div>

      <div id="gqaTableWrap"><div class="muted">Connect to load Golden Q&amp;A entries.</div></div>
    </div>
  </section>

  <!-- TAB 5: ACCESS KEYS & AUDIT LOG -->
  <section id="tab-access" class="panel">
    <div class="card" data-perm="access:manage">
      <div style="margin-bottom:10px">
        <strong>Admin Keys</strong>
        <div class="muted">owner: toàn quyền · editor: tài liệu, bot riêng, hot-data, persona, Golden QA, decision router · agent: hội thoại · auditor: nhật ký, số liệu (chỉ xem)</div>
      </div>
      <div class="grid grid-3" style="margin-bottom:12px;align-items:end">
        <label class="field">
          Name
          <input id="accessKeyName" maxlength="80" placeholder="VD: Lan - CSKH" autocomplete="off" />
        </label>
        <label class="field">
          Role
          <select id="accessKeyRole">
            <option value="agent">agent</option>
            <option value="editor">editor</option>
            <option value="auditor">auditor</option>
            <option value="owner">owner</option>
          </select>
        </label>
        <div class="row">
          <button type="button" class="btn primary" id="createAccessKeyBtn">Create Key</button>
        </div>
      </div>
      <div id="newTokenBox" class="token-box" style="display:none">
        <div style="margin-bottom:6px"><strong>Copy key này ngay — chỉ hiển thị một lần.</strong></div>
        <div class="row">
          <code id="newTokenValue"></code>
          <button type="button" class="btn sm" id="copyTokenBtn">Copy</button>
          <button type="button" class="btn sm" id="hideTokenBtn">Đã lưu, ẩn đi</button>
        </div>
      </div>
      <div id="accessKeysWrap"></div>
    </div>

    <div class="card" data-perm="audit:read">
      <div class="row between" style="margin-bottom:10px">
        <div>
          <strong>Audit Log</strong>
          <div class="muted">Thao tác ghi và lượt xem chi tiết hội thoại, lưu 180 ngày.</div>
        </div>
        <button type="button" class="btn sm" id="reloadAuditBtn">Reload</button>
      </div>
      <div id="auditWrap" style="overflow:auto"></div>
      <button type="button" class="btn sm" id="moreAuditBtn" style="display:none;margin-top:8px">Older entries</button>
    </div>
  </section>
</main>

<div id="toast" class="toast"></div>

<script>
(function () {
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
    el.style.background = isErr ? "#991b1b" : "#0f172a";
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
    }
  }

  async function api(path, opts = {}) {
    if (!apiKey) throw new Error("Please enter ADMIN_API_KEY and click Connect.");
    const headers = Object.assign({ Authorization: "Bearer " + apiKey }, opts.headers || {});
    if (opts.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
    const res = await fetch(path, Object.assign({}, opts, { headers }));
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.detail || "HTTP " + res.status);
    return data;
  }

  // Tabs
  document.querySelectorAll("nav.tabs button").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("nav.tabs button").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll("section.panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $("tab-" + btn.dataset.tab).classList.add("active");
    });
  });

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
      return `
      <div class="route-card ${r.enabled ? "" : "disabled"}" data-idx="${idx}">
        <div class="route-head">
          <div class="row">
            ${roleTag}
            <strong>${esc(r.id)}</strong>
            ${routeHealthBadges(r.id)}
          </div>
          <div class="row">
            <label class="check"><input type="checkbox" data-f="enabled" ${r.enabled ? "checked" : ""} /> Enabled</label>
            <button class="btn sm" data-act="up" ${idx === 0 ? "disabled" : ""}>↑</button>
            <button class="btn sm" data-act="down" ${idx === modelsState.routes.length - 1 ? "disabled" : ""}>↓</button>
            <button class="btn sm" data-act="test-text">Test Text</button>
            <button class="btn sm" data-act="test-vision">Test Vision</button>
            <button class="btn sm danger" data-act="del">Delete</button>
          </div>
        </div>
        <div class="grid grid-3">
          <label class="field">ID <input data-f="id" value="${esc(r.id)}" /></label>
          <label class="field">Label <input data-f="label" value="${esc(r.label || "")}" /></label>
          <label class="field">Provider
            <select data-f="provider">
              <option value="openai-compatible" ${r.provider === "openai-compatible" ? "selected" : ""}>openai-compatible</option>
              <option value="gemini" ${r.provider === "gemini" ? "selected" : ""}>gemini</option>
              <option value="openai" ${r.provider === "openai" ? "selected" : ""}>openai</option>
              <option value="openai-codex" ${r.provider === "openai-codex" ? "selected" : ""}>openai-codex (ChatGPT OAuth)</option>
            </select>
          </label>
          <label class="field">Model ID <input data-f="model" value="${esc(r.model)}" /></label>
          <label class="field">Base URL (https://...) <input data-f="baseUrl" value="${esc(r.baseUrl || "")}" placeholder="Required for openai-compatible" /></label>
          <label class="field">API Key Secret
            <div class="row" style="gap:4px">
              <select data-f="apiKeyEnv" style="flex:1">${envOptions}</select>
              <button type="button" class="btn sm" data-act="edit-key" title="Add or edit this API key in Vault">Set Key</button>
            </div>
          </label>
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
            $("vaultKeysWrap").style.display = "block";
            $("toggleVaultListBtn").textContent = "Hide Keys";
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
    const docs = filter ? kbDocs.filter((d) => d.accessPolicy === filter) : kbDocs;
    if (!docs.length) {
      list.innerHTML = '<div class="muted">' + (filter ? "Kho này chưa có tài liệu." : "No KB documents found.") + "</div>";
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
      const leadSummaryHtml = c.leadState
        ? '<div class="card" style="padding:10px 12px;margin-bottom:10px;background:#f8fafc;font-size:12px">' +
            '<strong>Lead State</strong> ' +
            (c.salesStage ? '<span class="badge warn">' + esc(c.salesStage) + "</span>" : "") +
            '<pre style="margin:6px 0 0;white-space:pre-wrap;font-size:11px;color:#334155">' + esc(JSON.stringify(c.leadState, null, 2)) + "</pre>" +
          "</div>"
        : "";
      const takeoverAndReplyHtml = canReply ? `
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
        <div class="row between" style="margin-bottom:10px">
          <div>
            ${c.customerName ? "<strong>" + esc(c.customerName) + "</strong>" : ""}
            ${channelBadge(c)}
            ${c.agentId ? '<span class="badge muted">Bot: ' + esc(c.agentName || c.agentId) + "</span>" : ""}
            <span class="badge ${c.effectiveRoleId && c.effectiveRoleId !== "guest" ? "ok" : "muted"}">Role: ${esc(c.effectiveRoleId || "guest")}</span>
            ${c.externalUserId ? '<span class="badge muted">User ID: <code>' + esc(c.externalUserId) + "</code></span>" : ""}
            <div class="muted">Session <code>${esc(c.sessionId)}</code></div>
            ${c.salesStage ? '<span class="badge warn">' + esc(c.salesStage) + "</span>" : ""}
            <span class="badge ${c.flagged ? "err" : c.status === "resolved" ? "ok" : "muted"}">${esc(c.flagged ? "FLAGGED" : c.status)}</span>
            ${c.flagReason ? '<div class="muted" style="color:#dc2626;margin-top:4px">Flag reason: ' + esc(c.flagReason) + "</div>" : ""}
            ${convRoleInlineHtml}
          </div>
          <div class="row">
            <button class="btn sm primary" id="resolveConvBtn">Mark Resolved</button>
            <button class="btn sm" id="reopenConvBtn">Re-open</button>
          </div>
        </div>
        ${leadSummaryHtml}
        <div id="convTranscriptBox" style="max-height:420px;overflow:auto;margin-bottom:12px">
          ${renderTranscriptHtml(c, data.messages)}
        </div>
        ${takeoverAndReplyHtml}
        <div id="teachBotBox" style="display:none;border:1px solid #cbd5e1;border-radius:10px;padding:12px;margin-bottom:12px;background:#f8fafc">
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
        <label class="field" style="margin-bottom:8px">
          Admin Notes
          <textarea id="adminNotesInput" rows="3" placeholder="Internal notes on resolution...">${esc(c.adminNotes || "")}</textarea>
        </label>
        <button class="btn sm" id="saveNotesBtn">Save Notes</button>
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
    $("agentList").innerHTML = agents.map((a) => {
      const used = channels.filter((c) => c.agentId === a.id).map((c) => c.name);
      return '<div class="list-item ' + (a.id === editingAgentId ? "selected" : "") + '" data-agent-id="' + esc(a.id) + '">' +
        "<strong>" + esc(a.name) + "</strong>" +
        '<div class="muted">' + (used.length ? "Đang trả lời: " + esc(used.join(", ")) : "Chưa gán kênh nào") + "</div></div>";
    }).join("") || '<div class="muted">Chưa có bot riêng nào.</div>';
    $("agentList").querySelectorAll("[data-agent-id]").forEach((el) =>
      el.addEventListener("click", () => openAgentForm(agents.find((a) => a.id === el.dataset.agentId))));
  }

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
      authStatus.textContent = "Connected";
      authStatus.className = "badge ok";
      toast("Connected to Admin API.");
      const hash = location.hash || "";
      if (can("conversations:read") && hash.startsWith("#conversations/")) {
        const sid = decodeURIComponent(hash.slice("#conversations/".length));
        document.querySelector('nav.tabs button[data-tab="conversations"]').click();
        if (sid) await loadConversationDetail(sid);
      }
    } catch (err) {
      authStatus.textContent = "Auth failed";
      authStatus.className = "badge err";
      toast(err.message, true);
    }
  }

  $("connectBtn").addEventListener("click", connectAll);
  apiKeyInput.addEventListener("keydown", (e) => { if (e.key === "Enter") connectAll(); });
  document.querySelector('[data-conv-filter="flagged"]').classList.add("primary");
  if (apiKey) connectAll();
})();
</script>
</body>
</html>
"""


def render_admin_page() -> str:
    return _ADMIN_PAGE_HTML
