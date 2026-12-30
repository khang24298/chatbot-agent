/* Local MCP Embeddable Support Widget — Vanilla TS + Shadow DOM (Clean Bright VI/EN) */

type Lang = "vi" | "en";
type ImageMime = "image/png" | "image/jpeg" | "image/webp";

interface PendingImg {
  mimeType: ImageMime;
  data: string;
  preview: string;
}

interface ProactiveQuickAction {
  id: string;
  label: string;
  action: "feedback_up" | "prefill" | "feedback_down";
  prompt?: string;
}

interface ChatMsg {
  role: "user" | "assistant";
  text: string;
  images?: string[];
  handoff?: HandoffCard | null;
  messageId?: string;
  rating?: "up" | "down";
  feedbackOpen?: boolean;
  feedbackSent?: boolean;
  feedbackHandoffShown?: boolean;
  pending?: boolean;
  isProactive?: boolean;
  proactiveTargetId?: string;
  quickActions?: ProactiveQuickAction[];
  quickActionUsed?: boolean;
}

interface HandoffCard {
  channel: "zalo" | "telegram" | "email";
  intent?: string;
  lang?: Lang;
  title?: string;
  contactValue: string;
  contactUrl: string;
  summary?: string;
  copyText?: string;
  secondaryChannel?: {
    channel: "zalo" | "telegram" | "email";
    contactValue: string;
    contactUrl: string;
  };
}

interface SessionData {
  token: string;
  expiresAt: number;
}

interface WidgetCopy {
  title: string;
  subtitle: string;
  welcome: string;
  placeholder: string;
  send: string;
  openAria: string;
  closeAria: string;
  fabLabel: string;
  resetAria: string;
  thinking: string;
  copy: string;
  copied: string;
  contactLabel: string;
  errorGeneric: string;
  errorRate: string;
  handoffFallbackTitle: string;
  handoffFallbackSummary: string;
  attachAria: string;
  removeImgAria: string;
  imgLimit: string;
  imgInvalid: string;
  imgOnlyLabel: string;
  fbUpAria: string;
  fbDownAria: string;
  fbThanks: string;
  fbFlagged: string;
  fbDownReply: string;
  fbPlaceholder: string;
  fbSend: string;
  chips: string[];
}

const MAX_IMAGES = 3;
const MAX_IMG_EDGE = 1280;
const ALLOWED_IMG_MIMES = new Set<string>(["image/png", "image/jpeg", "image/webp"]);
const DEFAULT_PROACTIVE_IDLE_SECONDS = 90;

const TG_HANDLE = "@khangnguyen81";
const TG_URL = "https://t.me/khangnguyen81";
const EMAIL_ADDR = "contacts@vietclans.org";
const EMAIL_URL = "mailto:contacts@vietclans.org";
const SESSION_KEY = "lmcp_support_session";
const LANG_KEY = "lmcp_support_lang";

const COPY: Record<Lang, WidgetCopy> = {
  vi: {
    title: "Hỗ trợ Local MCP",
    subtitle: "Trợ lý AI · Free / Pro / Cài đặt",
    welcome:
      "Chào bạn! Mình hỗ trợ nhanh về cài đặt, lỗi kết nối, so sánh Free/Pro và đặt lịch cài hộ Local MCP.",
    placeholder: "Nhập câu hỏi của bạn...",
    send: "Gửi",
    openAria: "Mở chat hỗ trợ Local MCP",
    closeAria: "Đóng chat hỗ trợ",
    fabLabel: "Hỏi Trợ lý AI",
    resetAria: "Cuộc trò chuyện mới",
    thinking: "Đang trả lời...",
    copy: "Sao chép",
    copied: "Đã chép!",
    contactLabel: "Liên hệ trực tiếp:",
    errorGeneric:
      "Hiện chưa kết nối được trợ lý. Bạn có thể liên hệ trực tiếp bên dưới để được hỗ trợ ngay.",
    errorRate:
      "Bạn gửi hơi nhanh rồi. Vui lòng thử lại sau ít phút hoặc liên hệ trực tiếp bên dưới.",
    handoffFallbackTitle: "Hỗ trợ trực tiếp qua Telegram / Email",
    handoffFallbackSummary: "Cần hỗ trợ Local MCP (mua Pro, cài hộ 100.000đ hoặc xử lý lỗi).",
    attachAria: "Đính kèm ảnh chụp màn hình",
    removeImgAria: "Xóa ảnh",
    imgLimit: "Tối đa 3 ảnh mỗi lần gửi.",
    imgInvalid: "Chỉ hỗ trợ ảnh PNG, JPG hoặc WebP.",
    imgOnlyLabel: "[Ảnh chụp màn hình]",
    fbUpAria: "Câu trả lời hữu ích",
    fbDownAria: "Câu trả lời chưa đúng",
    fbThanks: "Cảm ơn bạn đã đánh giá!",
    fbFlagged: "Đã báo cho admin kiểm tra sớm.",
    fbDownReply:
      "Xin lỗi vì câu trả lời chưa hỗ trợ được bạn. Mình đã chuyển phản hồi này cho đội ngũ kỹ thuật kiểm tra — bạn có thể liên hệ trực tiếp với người hỗ trợ bên dưới để được xử lý nhanh hơn nhé:",
    fbPlaceholder: "Ghi chú thêm cho admin (tùy chọn)...",
    fbSend: "Gửi",
    chips: [
      "Free vs Pro khác gì nhau?",
      "Cách tải và cài bản Free",
      "Hỗ trợ OS và AI client nào?",
      "Lỗi 401/403 hoặc tunnel",
      "Mua Pro / Cài hộ 100.000đ",
    ],
  },
  en: {
    title: "Local MCP Support",
    subtitle: "AI Assistant · Free / Pro / Setup",
    welcome:
      "Hi! Ask me about installing Local MCP, connection errors, Free vs Pro, or booking setup help.",
    placeholder: "Type your question...",
    send: "Send",
    openAria: "Open Local MCP support chat",
    closeAria: "Close support chat",
    fabLabel: "Ask AI Support",
    resetAria: "New conversation",
    thinking: "Replying...",
    copy: "Copy",
    copied: "Copied!",
    contactLabel: "Direct contact:",
    errorGeneric:
      "Unable to reach the assistant right now. Reach us directly below for quick help.",
    errorRate:
      "Too many requests. Please wait a moment or contact us directly below.",
    handoffFallbackTitle: "Direct Support via Telegram / Email",
    handoffFallbackSummary: "Need Local MCP help (Pro plan, 100,000 VND setup, or troubleshooting).",
    attachAria: "Attach screenshot",
    removeImgAria: "Remove image",
    imgLimit: "Max 3 images per message.",
    imgInvalid: "Only PNG, JPG, or WebP images are supported.",
    imgOnlyLabel: "[Screenshot]",
    fbUpAria: "Helpful answer",
    fbDownAria: "Not helpful",
    fbThanks: "Thanks for your feedback!",
    fbFlagged: "Flagged for admin review.",
    fbDownReply:
      "Sorry that answer wasn't helpful. I've flagged it for our team to review — you can also reach a human support specialist directly below for faster help:",
    fbPlaceholder: "Optional note for admin...",
    fbSend: "Send",
    chips: [
      "Free vs Pro differences?",
      "How to download & install Free",
      "Supported OS & AI clients",
      "Fix 401/403 or tunnel error",
      "Buy Pro / 100,000 VND setup",
    ],
  },
};

const STYLES = `
:host{all:initial;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Inter,Arial,sans-serif;color:#0f172a;font-size:14px;line-height:1.5}
*{box-sizing:border-box}
.fab{position:fixed;right:20px;bottom:20px;z-index:2147483600;height:50px;padding:0 18px 0 14px;border-radius:999px;border:none;background:linear-gradient(135deg,#4f46e5 0%,#2563eb 100%);color:#fff;font-family:inherit;font-size:13.5px;font-weight:600;letter-spacing:-.01em;box-shadow:0 12px 28px rgba(79,70,229,.42),0 2px 6px rgba(15,23,42,.14);cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:9px;transition:transform .18s ease,box-shadow .18s ease,background .18s ease,padding .18s ease}
.fab::before{content:"";position:absolute;inset:-3px;border-radius:999px;border:2px solid rgba(79,70,229,.45);animation:fabPulse 2.6s ease-out infinite;pointer-events:none}
.fab:hover{background:linear-gradient(135deg,#4338ca 0%,#1d4ed8 100%);transform:translateY(-2px) scale(1.02);box-shadow:0 16px 32px rgba(79,70,229,.48),0 4px 10px rgba(15,23,42,.16)}
.fab.open{width:50px;padding:0;gap:0;background:#0f172a;box-shadow:0 8px 20px rgba(15,23,42,.24)}
.fab.open:hover{background:#1e293b}
.fab.open::before,.fab.open .fab-lbl,.fab.open .fab-dot,.fab.open .fab-ico-open{display:none}
.fab-ico-close{display:none}
.fab.open .fab-ico-close{display:block}
.fab-lbl{white-space:nowrap}
.fab-dot{width:9px;height:9px;border-radius:999px;background:#10b981;box-shadow:0 0 0 2px rgba(37,99,235,.85);flex-shrink:0;animation:fabDot 2.2s ease-in-out infinite}
@keyframes fabPulse{0%{transform:scale(1);opacity:.65}70%,100%{transform:scale(1.16,1.42);opacity:0}}
@keyframes fabDot{0%,100%{transform:scale(1);opacity:1}50%{transform:scale(1.22);opacity:.78}}
@media(prefers-reduced-motion:reduce){.fab::before,.fab-dot{animation:none}}
.fab:focus-visible,.icon-btn:focus-visible,.chip:focus-visible,.send-btn:focus-visible,.lang-btn:focus-visible,.hc-btn:focus-visible{outline:2px solid #4f46e5;outline-offset:2px}
.panel{position:fixed;right:20px;bottom:84px;z-index:2147483601;width:376px;max-width:calc(100vw - 24px);height:540px;max-height:calc(100vh - 108px);background:#fff;border:1px solid #e2e8f0;border-radius:18px;box-shadow:0 20px 50px rgba(15,23,42,.16),0 4px 12px rgba(15,23,42,.06);display:none;flex-direction:column;overflow:hidden}
.panel.open{display:flex;animation:pop .18s ease}
.panel.drag{border-color:#4f46e5;box-shadow:0 0 0 3px rgba(79,70,229,.22),0 20px 50px rgba(15,23,42,.16)}
@keyframes pop{from{opacity:0;transform:translateY(10px) scale(.98)}to{opacity:1;transform:none}}
.hdr{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:12px 14px;background:#fff;border-bottom:1px solid #e2e8f0}
.hdr-l{display:flex;align-items:center;gap:10px;min-width:0}
.dot{width:34px;height:34px;border-radius:11px;background:#eef2ff;border:1px solid #c7d2fe;color:#4f46e5;display:flex;align-items:center;justify-content:center;flex-shrink:0}
.title{font-weight:700;font-size:14px;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sub{font-size:11.5px;color:#64748b;display:flex;align-items:center;gap:5px}
.live{width:7px;height:7px;border-radius:50%;background:#059669;display:inline-block}
.hdr-r{display:flex;align-items:center;gap:4px;flex-shrink:0}
.lang-btn{border:1px solid #e2e8f0;background:#f8fafc;color:#334155;font-size:11px;font-weight:700;border-radius:7px;padding:4px 7px;cursor:pointer}
.lang-btn:hover{border-color:#c7d2fe;color:#4f46e5;background:#eef2ff}
.icon-btn{width:30px;height:30px;border:none;background:transparent;color:#64748b;border-radius:8px;cursor:pointer;display:flex;align-items:center;justify-content:center}
.icon-btn:hover{background:#f1f5f9;color:#0f172a}
.msgs{flex:1;overflow-y:auto;padding:14px;background:#f8fafc;display:flex;flex-direction:column;gap:10px}
.msg{max-width:88%;padding:9px 12px;border-radius:14px;font-size:13.5px;line-height:1.5;word-wrap:break-word;overflow-wrap:anywhere}
.msg.bot{align-self:flex-start;background:#fff;border:1px solid #e2e8f0;color:#0f172a;border-bottom-left-radius:4px}
.msg.bot.proactive{background:#f5f3ff;border-color:#ddd6fe}
.msg.user{align-self:flex-end;background:#4f46e5;color:#fff;border-bottom-right-radius:4px}
.msg p{margin:0 0 6px}.msg p:last-child{margin:0}
.msg h3{margin:8px 0 4px;font-size:14px;font-weight:700;line-height:1.35;color:#0f172a}
.msg h4{margin:7px 0 3px;font-size:13px;font-weight:700;line-height:1.35;color:#1e293b}
.msg h3:first-child,.msg h4:first-child{margin-top:0}
.msg hr{border:none;border-top:1px solid #e2e8f0;margin:8px 0}
.msg blockquote{margin:6px 0;padding:5px 9px;border-left:3px solid #818cf8;background:#f8fafc;color:#334155;border-radius:0 6px 6px 0;font-size:12.5px}
.msg del{opacity:.7}
.msg .tbl-wrap{margin:6px 0;overflow-x:auto;border:1px solid #e2e8f0;border-radius:8px;background:#fff}
.msg table{width:100%;border-collapse:collapse;font-size:12px;line-height:1.4}
.msg th,.msg td{padding:5px 8px;border-bottom:1px solid #e2e8f0;text-align:left;vertical-align:top}
.msg th{background:#f1f5f9;font-weight:700;color:#0f172a;white-space:nowrap}
.msg tr:last-child td{border-bottom:none}
.msg ul,.msg ol{margin:4px 0 6px;padding-left:18px}.msg li{margin:2px 0}
.msg code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;background:#f1f5f9;color:#0f172a;padding:1px 4px;border-radius:4px}
.msg.user code{background:rgba(255,255,255,.2);color:#fff}
.msg pre{margin:6px 0;padding:8px 10px;background:#0f172a;color:#f8fafc;border-radius:8px;overflow-x:auto;font-size:11.5px;line-height:1.45}
.msg pre code{background:transparent;color:inherit;padding:0}
.msg a{color:#4f46e5;text-decoration:underline;font-weight:500}
.msg.user a{color:#eef2ff}
.msg-imgs{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:4px}.msg-imgs:last-child{margin-bottom:0}
.msg-imgs img{max-width:110px;max-height:110px;border-radius:8px;object-fit:cover;display:block;border:1px solid rgba(255,255,255,.28)}
.previews{display:none;flex-wrap:wrap;gap:6px}
.previews.has{display:flex}
.pv-item{position:relative;width:48px;height:48px;border-radius:8px;overflow:visible;border:1px solid #cbd5e1;background:#f8fafc}
.pv-item img{width:100%;height:100%;object-fit:cover;border-radius:7px;display:block}
.pv-rm{position:absolute;top:-6px;right:-6px;width:18px;height:18px;border-radius:999px;border:none;background:#0f172a;color:#fff;font-size:12px;line-height:1;cursor:pointer;display:flex;align-items:center;justify-content:center}
.pv-rm:hover{background:#dc2626}
.img-note{display:none;font-size:11.5px;color:#dc2626}
.img-note.show{display:block}
.attach-btn{width:34px;height:38px;flex-shrink:0}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:2px}
.chip{border:1px solid #c7d2fe;background:#eef2ff;color:#3730a3;border-radius:999px;padding:6px 11px;font-size:12px;font-weight:500;cursor:pointer;text-align:left;transition:background .15s ease}
.chip:hover{background:#e0e7ff;border-color:#a5b4fc}
.hc{margin-top:8px;padding:10px;border:1px solid #c7d2fe;background:#eef2ff;border-radius:12px;display:flex;flex-direction:column;gap:6px}
.hc-t{font-size:12.5px;font-weight:700;color:#1e1b4b}
.hc-s{font-size:12px;color:#475569}
.hc-acts{display:flex;flex-wrap:wrap;gap:6px;margin-top:2px}
.hc-btn{display:inline-flex;align-items:center;gap:4px;padding:5px 9px;border-radius:8px;font-size:12px;font-weight:600;text-decoration:none;border:1px solid #c7d2fe;background:#fff;color:#4f46e5;cursor:pointer}
.hc-btn.primary{background:#4f46e5;border-color:#4f46e5;color:#fff}
.hc-btn.primary:hover{background:#4338ca}
.hc-btn:hover{background:#f8fafc}
.fb-row{display:flex;align-items:center;gap:6px;margin-top:8px;padding-top:6px;border-top:1px solid #f1f5f9;flex-wrap:wrap}
.fb-btn{border:1px solid #e2e8f0;background:#fff;color:#64748b;border-radius:7px;padding:2px 7px;font-size:12px;cursor:pointer;line-height:1.3}
.fb-btn:hover{border-color:#c7d2fe;color:#4f46e5;background:#eef2ff}
.fb-btn.active-up{border-color:#86efac;background:#dcfce7;color:#15803d}
.fb-btn.active-down{border-color:#fca5a5;background:#fee2e2;color:#b91c1c}
.fb-stat{font-size:11.5px;color:#64748b}
.fb-form{display:flex;gap:5px;width:100%;margin-top:4px}
.fb-input{flex:1;min-width:0;border:1px solid #cbd5e1;border-radius:7px;padding:5px 8px;font-size:12px;font-family:inherit}
.fb-send{border:none;background:#4f46e5;color:#fff;border-radius:7px;padding:5px 10px;font-size:12px;font-weight:600;cursor:pointer}
.qa-row{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;padding-top:6px;border-top:1px solid #ede9fe}
.qa-btn{border:1px solid #c7d2fe;background:#fff;color:#3730a3;border-radius:999px;padding:4px 10px;font-size:12px;font-weight:500;cursor:pointer;transition:background .15s ease,border-color .15s ease}
.qa-btn:hover{background:#eef2ff;border-color:#818cf8}
.typing{display:inline-flex;align-items:center;gap:4px;font-size:12.5px;color:#64748b}
.typing i{width:6px;height:6px;border-radius:50%;background:#94a3b8;display:inline-block;animation:b 1.1s infinite ease-in-out}
.typing i:nth-child(2){animation-delay:.15s}.typing i:nth-child(3){animation-delay:.3s}
@keyframes b{0%,80%,100%{transform:scale(.6);opacity:.5}40%{transform:scale(1);opacity:1}}
.comp{padding:10px 12px;background:#fff;border-top:1px solid #e2e8f0;display:flex;flex-direction:column;gap:7px}
.row{display:flex;align-items:flex-end;gap:8px}
textarea{flex:1;resize:none;min-height:38px;max-height:96px;padding:8px 11px;border:1px solid #cbd5e1;border-radius:11px;font:inherit;font-size:13.5px;color:#0f172a;background:#fff;outline:none}
textarea:focus{border-color:#4f46e5;box-shadow:0 0 0 3px rgba(79,70,229,.12)}
.send-btn{height:38px;padding:0 14px;border:none;border-radius:11px;background:#4f46e5;color:#fff;font-weight:600;font-size:13px;cursor:pointer;flex-shrink:0}
.send-btn:hover:not(:disabled){background:#4338ca}
.send-btn:disabled{opacity:.55;cursor:not-allowed}
.foot{display:flex;flex-wrap:wrap;align-items:center;gap:6px;font-size:11px;color:#64748b}
.foot a{color:#475569;text-decoration:none;font-weight:500}
.foot a:hover{color:#4f46e5;text-decoration:underline}
@media(max-width:480px){.panel{right:10px;left:10px;bottom:76px;width:auto;max-width:none;height:72vh;max-height:calc(100vh - 96px)}.fab{right:14px;bottom:14px;width:52px;height:52px;padding:0;gap:0}.fab::before{animation-name:fabPulseRound}.fab-lbl{display:none}.fab-dot{position:absolute;top:2px;right:2px;width:11px;height:11px;box-shadow:0 0 0 2px #fff}}
@keyframes fabPulseRound{0%{transform:scale(1);opacity:.65}70%,100%{transform:scale(1.38);opacity:0}}
`;

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function sanitizeUrl(url: string): string | null {
  const trimmed = url.trim();
  if (/^(https?:\/\/|mailto:|tel:)/i.test(trimmed)) return trimmed;
  return null;
}

function renderInlineMarkdown(raw: string): string {
  const inlineTokens: string[] = [];
  const hold = (html: string) => {
    const idx = inlineTokens.push(html) - 1;
    return `\u0000I${idx}\u0000`;
  };

  // Extract inline code first so contents are never formatted.
  // Links and phone numbers are the exception: the model often wraps them in backticks,
  // which left customers unable to tap the download link or the Zalo number.
  let text = raw.replace(/`([^`\n]+)`/g, (_, code: string) => {
    const value = code.trim();
    if (/^https?:\/\/[^\s<>]+$/.test(value)) return value;
    if (/^0\d{9}$/.test(value)) return `[${value}](https://zalo.me/${value})`;
    return hold(`<code>${escapeHtml(code)}</code>`);
  });

  // Escape all remaining raw HTML.
  text = escapeHtml(text);

  // Markdown links [label](url) with strict scheme allowlist.
  text = text.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label: string, rawUrl: string) => {
    const decoded = rawUrl.replace(/&amp;/g, "&");
    const safe = sanitizeUrl(decoded);
    if (!safe) return label;
    const isExt = /^https?:/i.test(safe);
    return hold(
      `<a href="${escapeHtml(safe)}"${isExt ? ' target="_blank" rel="noopener noreferrer"' : ""}>${label}</a>`,
    );
  });

  // Auto-link bare http(s) URLs.
  text = text.replace(/(^|[\s(>])(https?:\/\/[^\s<)]+)/g, (_, prefix: string, rawUrl: string) => {
    let url = rawUrl;
    let trail = "";
    const m = url.match(/[.,;:!?]+$/);
    if (m) {
      trail = m[0];
      url = url.slice(0, -trail.length);
    }
    const decoded = url.replace(/&amp;/g, "&");
    const safe = sanitizeUrl(decoded);
    if (!safe) return `${prefix}${rawUrl}`;
    return `${prefix}${hold(`<a href="${escapeHtml(safe)}" target="_blank" rel="noopener noreferrer">${escapeHtml(safe)}</a>`)}${trail}`;
  });

  // Bold, strikethrough, italic.
  text = text.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/~~([^~\n]+)~~/g, "<del>$1</del>");
  text = text.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");

  return text.replace(/\u0000I(\d+)\u0000/g, (_, idx: string) => inlineTokens[Number(idx)] ?? "");
}

function isTableSeparator(line: string): boolean {
  return /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(line);
}

function splitTableRow(line: string): string[] {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
  return trimmed.split("|").map((cell) => cell.trim());
}

function isBlockStarter(lines: string[], idx: number): boolean {
  const line = lines[idx] ?? "";
  const trimmed = line.trim();
  if (!trimmed) return true;
  if (/^\u0000B\d+\u0000$/.test(trimmed)) return true;
  if (/^#{1,6}\s+/.test(trimmed)) return true;
  if (/^(\*{3,}|-{3,}|_{3,})$/.test(trimmed)) return true;
  if (/^>\s?/.test(trimmed)) return true;
  if (/^\s*[-*•]\s+/.test(line)) return true;
  if (/^\s*\d+[.)]\s+/.test(line)) return true;
  if (line.includes("|") && idx + 1 < lines.length && isTableSeparator(lines[idx + 1] ?? "")) return true;
  return false;
}

/**
 * Escapes HTML first, then transforms a safe rich-text subset of Markdown
 * (headings, tables, fenced/inline code, links, bold/italic/strike, lists, blockquotes, hr).
 */
function renderSafeMarkdown(source: string): string {
  const blockTokens: string[] = [];
  const holdBlock = (html: string) => {
    const idx = blockTokens.push(html) - 1;
    return `\n\u0000B${idx}\u0000\n`;
  };

  // Extract fenced code blocks before line parsing.
  const normalized = source
    .replace(/\r\n?/g, "\n")
    .replace(/```[\w-]*[ \t]*\n?([\s\S]*?)```/g, (_, code: string) => {
      return holdBlock(`<pre><code>${escapeHtml(code.replace(/\n$/, ""))}</code></pre>`);
    });

  const lines = normalized.split("\n");
  const out: string[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i] ?? "";
    const trimmed = line.trim();
    if (!trimmed) {
      i += 1;
      continue;
    }

    const blockMatch = trimmed.match(/^\u0000B(\d+)\u0000$/);
    if (blockMatch) {
      out.push(blockTokens[Number(blockMatch[1])] ?? "");
      i += 1;
      continue;
    }

    if (/^(\*{3,}|-{3,}|_{3,})$/.test(trimmed)) {
      out.push("<hr>");
      i += 1;
      continue;
    }

    const headMatch = trimmed.match(/^(#{1,6})\s+(.+?)\s*#*$/);
    if (headMatch) {
      const tag = headMatch[1].length <= 2 ? "h3" : "h4";
      out.push(`<${tag}>${renderInlineMarkdown(headMatch[2])}</${tag}>`);
      i += 1;
      continue;
    }

    // Markdown table.
    if (line.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1] ?? "")) {
      const headers = splitTableRow(line);
      i += 2;
      const bodyRows: string[][] = [];
      while (i < lines.length) {
        const rowLine = lines[i] ?? "";
        if (!rowLine.trim() || !rowLine.includes("|")) break;
        bodyRows.push(splitTableRow(rowLine));
        i += 1;
      }
      const thead = `<thead><tr>${headers.map((h) => `<th>${renderInlineMarkdown(h)}</th>`).join("")}</tr></thead>`;
      const tbody = bodyRows.length
        ? `<tbody>${bodyRows.map((r) => `<tr>${headers.map((_, c) => `<td>${renderInlineMarkdown(r[c] ?? "")}</td>`).join("")}</tr>`).join("")}</tbody>`
        : "";
      out.push(`<div class="tbl-wrap"><table>${thead}${tbody}</table></div>`);
      continue;
    }

    // Blockquote.
    if (/^>\s?/.test(trimmed)) {
      const quoteLines: string[] = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i] ?? "")) {
        quoteLines.push(renderInlineMarkdown((lines[i] ?? "").replace(/^\s*>\s?/, "")));
        i += 1;
      }
      out.push(`<blockquote>${quoteLines.join("<br>")}</blockquote>`);
      continue;
    }

    // Unordered list.
    if (/^\s*[-*•]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i] ?? "")) {
        items.push(`<li>${renderInlineMarkdown((lines[i] ?? "").replace(/^\s*[-*•]\s+/, ""))}</li>`);
        i += 1;
      }
      out.push(`<ul>${items.join("")}</ul>`);
      continue;
    }

    // Ordered list.
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i] ?? "")) {
        items.push(`<li>${renderInlineMarkdown((lines[i] ?? "").replace(/^\s*\d+[.)]\s+/, ""))}</li>`);
        i += 1;
      }
      out.push(`<ol>${items.join("")}</ol>`);
      continue;
    }

    // Paragraph (stop cleanly before any new block starter).
    const paraLines: string[] = [];
    while (i < lines.length && !isBlockStarter(lines, i)) {
      paraLines.push(renderInlineMarkdown(lines[i] ?? ""));
      i += 1;
    }
    if (paraLines.length > 0) {
      out.push(`<p>${paraLines.join("<br>")}</p>`);
    } else {
      out.push(`<p>${renderInlineMarkdown(line)}</p>`);
      i += 1;
    }
  }

  return out.join("");
}

function getCurrentScript(): HTMLScriptElement | null {
  const cur = document.currentScript;
  if (cur instanceof HTMLScriptElement) return cur;
  const scripts = document.querySelectorAll<HTMLScriptElement>("script[src*='widget']");
  return scripts.length > 0 ? scripts[scripts.length - 1] : null;
}

function resolveApiBase(script: HTMLScriptElement | null): string {
  const custom = script?.dataset.apiBase?.trim();
  if (custom) return custom.replace(/\/+$/, "");
  if (script?.src) {
    try {
      return new URL(script.src, window.location.href).origin;
    } catch {
      // fall through
    }
  }
  return window.location.origin;
}

function detectInitialLang(script: HTMLScriptElement | null): Lang {
  const attr = script?.dataset.lang?.toLowerCase();
  if (attr === "en" || attr === "vi") return attr;
  const qs = new URLSearchParams(window.location.search).get("lang")?.toLowerCase();
  if (qs === "en" || qs === "vi") return qs;
  const docLang = (document.documentElement.lang || "").toLowerCase();
  if (docLang.startsWith("en")) return "en";
  if (docLang.startsWith("vi")) return "vi";
  try {
    const saved = localStorage.getItem(LANG_KEY);
    if (saved === "en" || saved === "vi") return saved;
  } catch {
    // ignore storage errors
  }
  return "vi";
}

function defaultHandoffCard(lang: Lang, summary?: string): HandoffCard {
  const t = COPY[lang];
  return {
    channel: "telegram",
    title: t.handoffFallbackTitle,
    contactValue: `Telegram ${TG_HANDLE}`,
    contactUrl: TG_URL,
    summary: summary || t.handoffFallbackSummary,
    copyText: summary || t.handoffFallbackSummary,
    secondaryChannel: {
      channel: "email",
      contactValue: EMAIL_ADDR,
      contactUrl: EMAIL_URL,
    },
  };
}

function copyTextSafe(value: string): Promise<boolean> {
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(value).then(
      () => true,
      () => false,
    );
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = value;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return Promise.resolve(ok);
  } catch {
    return Promise.resolve(false);
  }
}

function compressImage(file: File): Promise<PendingImg | null> {
  if (!ALLOWED_IMG_MIMES.has(file.type)) return Promise.resolve(null);
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      try {
        let w = img.naturalWidth || img.width;
        let h = img.naturalHeight || img.height;
        if (!w || !h) {
          resolve(null);
          return;
        }
        const scale = Math.min(1, MAX_IMG_EDGE / Math.max(w, h));
        w = Math.max(1, Math.round(w * scale));
        h = Math.max(1, Math.round(h * scale));
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext("2d");
        if (!ctx) {
          resolve(null);
          return;
        }
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, w, h);
        ctx.drawImage(img, 0, 0, w, h);
        const preview = canvas.toDataURL("image/jpeg", 0.82);
        const comma = preview.indexOf(",");
        if (comma < 0) {
          resolve(null);
          return;
        }
        resolve({ mimeType: "image/jpeg", data: preview.slice(comma + 1), preview });
      } catch {
        resolve(null);
      } finally {
        URL.revokeObjectURL(url);
      }
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      resolve(null);
    };
    img.src = url;
  });
}

function mount(): void {
  const w = window as unknown as Record<string, unknown>;
  if (w.__LOCAL_MCP_WIDGET__) return;
  w.__LOCAL_MCP_WIDGET__ = true;

  const script = getCurrentScript();
  const apiBase = resolveApiBase(script);
  let lang: Lang = detectInitialLang(script);
  let open = false;
  let busy = false;
  let session: SessionData | null = null;
  let messages: ChatMsg[] = [];
  let liveStreamMsg: ChatMsg | null = null;
  let pendingImages: PendingImg[] = [];
  let noteTimer: number | undefined;
  let proactiveTimer: number | undefined;
  let proactiveTargetMsgId: string | null = null;

  const rawIdleAttr = Number(script?.dataset.proactiveIdleSeconds || "");
  const proactiveIdleMs =
    Number.isFinite(rawIdleAttr) && rawIdleAttr >= 30 && rawIdleAttr <= 600
      ? rawIdleAttr * 1000
      : DEFAULT_PROACTIVE_IDLE_SECONDS * 1000;

  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as SessionData;
      if (parsed.token && parsed.expiresAt > Date.now() + 10_000) session = parsed;
    }
  } catch {
    // ignore
  }

  const host = document.createElement("div");
  host.id = "local-mcp-support-widget";
  const shadow = host.attachShadow({ mode: "open" });

  const styleEl = document.createElement("style");
  styleEl.textContent = STYLES;
  shadow.appendChild(styleEl);

  const fab = document.createElement("button");
  fab.className = "fab";
  fab.type = "button";
  fab.setAttribute("aria-expanded", "false");
  fab.innerHTML =
    '<svg class="fab-ico-open" width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9L12 3z"/><path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15z"/></svg>' +
    '<svg class="fab-ico-close" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>' +
    '<span class="fab-lbl" data-el="fabLabel"></span>' +
    '<span class="fab-dot" aria-hidden="true"></span>';

  const panel = document.createElement("div");
  panel.className = "panel";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-modal", "false");

  panel.innerHTML = `
    <div class="hdr">
      <div class="hdr-l">
        <div class="dot" aria-hidden="true">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2z"/></svg>
        </div>
        <div style="min-width:0">
          <div class="title" data-el="title"></div>
          <div class="sub"><span class="live"></span><span data-el="subtitle"></span></div>
        </div>
      </div>
      <div class="hdr-r">
        <button type="button" class="lang-btn" data-el="lang"></button>
        <button type="button" class="icon-btn" data-el="reset">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></svg>
        </button>
        <button type="button" class="icon-btn" data-el="close">
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18M6 6l12 12"/></svg>
        </button>
      </div>
    </div>
    <div class="msgs" data-el="msgs" aria-live="polite"></div>
    <div class="comp">
      <div class="img-note" data-el="imgNote"></div>
      <div class="previews" data-el="previews"></div>
      <div class="row">
        <input type="file" accept="image/png,image/jpeg,image/webp" multiple hidden data-el="file" />
        <button type="button" class="icon-btn attach-btn" data-el="attach">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/></svg>
        </button>
        <textarea rows="1" maxlength="1000" data-el="input"></textarea>
        <button type="button" class="send-btn" data-el="send"></button>
      </div>
      <div class="foot">
        <span data-el="contact"></span>
        <a href="${TG_URL}" target="_blank" rel="noopener noreferrer">TG ${TG_HANDLE}</a>·
        <a href="${EMAIL_URL}">${EMAIL_ADDR}</a>
      </div>
    </div>
  `;

  shadow.appendChild(panel);
  shadow.appendChild(fab);
  document.body.appendChild(host);

  const q = <T extends HTMLElement>(name: string) => panel.querySelector(`[data-el="${name}"]`) as T;
  const titleEl = q<HTMLDivElement>("title");
  const subEl = q<HTMLSpanElement>("subtitle");
  const langBtn = q<HTMLButtonElement>("lang");
  const resetBtn = q<HTMLButtonElement>("reset");
  const closeBtn = q<HTMLButtonElement>("close");
  const msgsEl = q<HTMLDivElement>("msgs");
  const inputEl = q<HTMLTextAreaElement>("input");
  const sendBtn = q<HTMLButtonElement>("send");
  const contactEl = q<HTMLSpanElement>("contact");
  const fileEl = q<HTMLInputElement>("file");
  const attachBtn = q<HTMLButtonElement>("attach");
  const previewsEl = q<HTMLDivElement>("previews");
  const imgNoteEl = q<HTMLDivElement>("imgNote");
  const fabLabelEl = fab.querySelector('[data-el="fabLabel"]') as HTMLSpanElement;

  function saveSession(data: SessionData | null): void {
    session = data;
    try {
      if (data) sessionStorage.setItem(SESSION_KEY, JSON.stringify(data));
      else sessionStorage.removeItem(SESSION_KEY);
    } catch {
      // ignore
    }
  }

  function applyCopy(): void {
    const t = COPY[lang];
    titleEl.textContent = t.title;
    subEl.textContent = t.subtitle;
    langBtn.textContent = lang === "vi" ? "VI · EN" : "EN · VI";
    inputEl.placeholder = t.placeholder;
    sendBtn.textContent = t.send;
    contactEl.textContent = t.contactLabel;
    fabLabelEl.textContent = t.fabLabel;
    fab.setAttribute("aria-label", open ? t.closeAria : t.openAria);
    closeBtn.setAttribute("aria-label", t.closeAria);
    resetBtn.setAttribute("aria-label", t.resetAria);
    attachBtn.setAttribute("aria-label", t.attachAria);
    attachBtn.title = t.attachAria;
    panel.setAttribute("aria-label", t.title);
  }

  function showImgNote(msg: string): void {
    imgNoteEl.textContent = msg;
    imgNoteEl.classList.add("show");
    if (noteTimer) window.clearTimeout(noteTimer);
    noteTimer = window.setTimeout(() => imgNoteEl.classList.remove("show"), 3000);
  }

  function renderPreviews(): void {
    const t = COPY[lang];
    previewsEl.innerHTML = "";
    previewsEl.classList.toggle("has", pendingImages.length > 0);
    pendingImages.forEach((img, idx) => {
      const item = document.createElement("div");
      item.className = "pv-item";
      const el = document.createElement("img");
      el.src = img.preview;
      el.alt = t.imgOnlyLabel;
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "pv-rm";
      rm.textContent = "×";
      rm.setAttribute("aria-label", t.removeImgAria);
      rm.addEventListener("click", () => {
        pendingImages.splice(idx, 1);
        renderPreviews();
      });
      item.appendChild(el);
      item.appendChild(rm);
      previewsEl.appendChild(item);
    });
  }

  async function addImageFiles(fileList: FileList | File[] | null | undefined): Promise<void> {
    if (!fileList || fileList.length === 0) return;
    const t = COPY[lang];
    const files = Array.from(fileList);
    for (const file of files) {
      if (pendingImages.length >= MAX_IMAGES) {
        showImgNote(t.imgLimit);
        break;
      }
      if (!ALLOWED_IMG_MIMES.has(file.type)) {
        showImgNote(t.imgInvalid);
        continue;
      }
      const compressed = await compressImage(file);
      if (compressed && pendingImages.length < MAX_IMAGES) {
        pendingImages.push(compressed);
      }
    }
    renderPreviews();
  }

  function buildHandoffEl(card: HandoffCard): HTMLDivElement {
    const t = COPY[lang];
    const box = document.createElement("div");
    box.className = "hc";

    const title = document.createElement("div");
    title.className = "hc-t";
    title.textContent = card.title || card.contactValue;
    box.appendChild(title);

    if (card.summary) {
      const sum = document.createElement("div");
      sum.className = "hc-s";
      sum.textContent = card.summary;
      box.appendChild(sum);
    }

    const acts = document.createElement("div");
    acts.className = "hc-acts";

    const safePrimary = sanitizeUrl(card.contactUrl);
    if (safePrimary) {
      const a = document.createElement("a");
      a.className = "hc-btn primary";
      a.href = safePrimary;
      if (/^https?:/i.test(safePrimary)) {
        a.target = "_blank";
        a.rel = "noopener noreferrer";
      }
      a.textContent = card.contactValue;
      acts.appendChild(a);
    }

    if (card.secondaryChannel) {
      const safeSec = sanitizeUrl(card.secondaryChannel.contactUrl);
      if (safeSec) {
        const s = document.createElement("a");
        s.className = "hc-btn";
        s.href = safeSec;
        if (/^https?:/i.test(safeSec)) {
          s.target = "_blank";
          s.rel = "noopener noreferrer";
        }
        s.textContent = card.secondaryChannel.contactValue;
        acts.appendChild(s);
      }
    }

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "hc-btn";
    copyBtn.textContent = t.copy;
    copyBtn.addEventListener("click", () => {
      void copyTextSafe(card.copyText || `${card.contactValue} — ${card.summary || ""}`).then((ok) => {
        if (ok) {
          copyBtn.textContent = t.copied;
          setTimeout(() => (copyBtn.textContent = t.copy), 1500);
        }
      });
    });
    acts.appendChild(copyBtn);

    box.appendChild(acts);
    return box;
  }

  function renderMessages(): void {
    const t = COPY[lang];
    msgsEl.innerHTML = "";

    const welcome = document.createElement("div");
    welcome.className = "msg bot";
    welcome.textContent = t.welcome;
    msgsEl.appendChild(welcome);

    if (messages.length === 0) {
      const chipsWrap = document.createElement("div");
      chipsWrap.className = "chips";
      for (const chipText of t.chips) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "chip";
        btn.textContent = chipText;
        btn.addEventListener("click", () => void sendMessage(chipText));
        chipsWrap.appendChild(btn);
      }
      msgsEl.appendChild(chipsWrap);
    }

    for (const m of messages) {
      const bubble = document.createElement("div");
      bubble.className = `msg ${m.role === "user" ? "user" : m.isProactive ? "bot proactive" : "bot"}`;
      if (m.role === "user") {
        if (m.images && m.images.length > 0) {
          const grid = document.createElement("div");
          grid.className = "msg-imgs";
          for (const src of m.images) {
            const img = document.createElement("img");
            img.src = src;
            img.alt = t.imgOnlyLabel;
            grid.appendChild(img);
          }
          bubble.appendChild(grid);
        }
        if (m.text) {
          const p = document.createElement("div");
          p.textContent = m.text;
          bubble.appendChild(p);
        }
      } else if (m.pending) {
        bubble.innerHTML = `<span class="typing">${escapeHtml(m.text)} <i></i><i></i><i></i></span>`;
      } else {
        bubble.innerHTML = renderSafeMarkdown(m.text);
        if (m.handoff) bubble.appendChild(buildHandoffEl(m.handoff));
        if (m.isProactive && m.quickActions && m.quickActions.length > 0 && !m.quickActionUsed) {
          bubble.appendChild(buildQuickActionsEl(m));
        }
        if (m.messageId && !m.isProactive) {
          bubble.appendChild(buildFeedbackEl(m));
        }
      }
      msgsEl.appendChild(bubble);
    }

    if (busy && !liveStreamMsg) {
      const wait = document.createElement("div");
      wait.className = "msg bot";
      wait.innerHTML = `<span class="typing">${escapeHtml(t.thinking)} <i></i><i></i><i></i></span>`;
      msgsEl.appendChild(wait);
    }

    msgsEl.scrollTop = msgsEl.scrollHeight;
  }

  async function ensureSession(forceNew = false): Promise<string | null> {
    if (!forceNew && session && session.expiresAt > Date.now() + 10_000) {
      return session.token;
    }
    const turnstileToken = script?.dataset.turnstileToken?.trim() || undefined;
    try {
      const res = await fetch(`${apiBase}/api/chat/session`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lang, ...(turnstileToken ? { turnstileToken } : {}) }),
      });
      if (!res.ok) return null;
      const data = (await res.json()) as {
        token?: string;
        sessionToken?: string;
        expiresAt?: string | number;
        expiresIn?: number;
      };
      const token = data.token || data.sessionToken;
      if (!token) return null;
      let expiresAt = Date.now() + 55 * 60 * 1000;
      if (typeof data.expiresAt === "number") expiresAt = data.expiresAt;
      else if (typeof data.expiresAt === "string") {
        const parsed = Date.parse(data.expiresAt);
        if (Number.isFinite(parsed)) expiresAt = parsed;
      } else if (typeof data.expiresIn === "number") {
        expiresAt = Date.now() + data.expiresIn * 1000;
      }
      saveSession({ token, expiresAt });
      return token;
    } catch {
      return null;
    }
  }

  async function callChat(
    text: string,
    historyPayload: Array<{ role: string; content: string }>,
    imagesPayload?: Array<{ mimeType: ImageMime; data: string }>,
    retried = false,
  ): Promise<void> {
    const token = await ensureSession(retried);
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (token) headers.Authorization = `Bearer ${token}`;

    const body: Record<string, unknown> = {
      message: text,
      lang,
      history: historyPayload,
    };
    if (imagesPayload && imagesPayload.length > 0) {
      body.images = imagesPayload;
    }

    const applyJsonPayload = (data: {
      messageId?: string;
      answer?: string;
      reply?: string;
      message?: string;
      handoffCard?: HandoffCard;
      handoff?: HandoffCard;
      handoffCards?: HandoffCard[];
    }, targetMsg?: ChatMsg) => {
      const answer = (data.answer || data.reply || data.message || "").trim();
      const handoff =
        data.handoffCard ||
        data.handoff ||
        (Array.isArray(data.handoffCards) ? data.handoffCards[0] : undefined) ||
        null;
      if (targetMsg) {
        targetMsg.pending = false;
        targetMsg.text = answer || targetMsg.text || COPY[lang].errorGeneric;
        targetMsg.handoff = handoff;
        targetMsg.messageId = data.messageId;
        renderMessages();
      } else {
        messages.push({
          role: "assistant",
          text: answer || COPY[lang].errorGeneric,
          handoff,
          messageId: data.messageId,
        });
      }
    };

    // Try SSE streaming first for low TTFT; gracefully fall back to standard JSON.
    const streamHeaders: Record<string, string> = {
      ...headers,
      Accept: "text/event-stream, application/json",
    };

    let res: Response | null = null;
    try {
      res = await fetch(`${apiBase}/api/chat?stream=1`, {
        method: "POST",
        headers: streamHeaders,
        body: JSON.stringify(body),
      });
    } catch {
      res = null;
    }

    if (res && res.status === 401 && !retried) {
      saveSession(null);
      return callChat(text, historyPayload, imagesPayload, true);
    }

    if (res && res.status === 429) {
      messages.push({
        role: "assistant",
        text: COPY[lang].errorRate,
        handoff: defaultHandoffCard(lang, text),
      });
      return;
    }

    const contentType = res?.headers.get("content-type") || "";
    if (res && res.ok && contentType.includes("text/event-stream") && res.body) {
      const liveMsg: ChatMsg = {
        role: "assistant",
        text: lang === "vi" ? "Đang tra cứu thông tin..." : "Looking up information...",
        pending: true,
      };
      liveStreamMsg = liveMsg;
      messages.push(liveMsg);
      renderMessages();

      let receivedDelta = false;
      let receivedDone = false;
      try {
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let currentEvent = "message";

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });

          const lines = buffer.split("\n");
          buffer = lines.pop() ?? "";
          for (const rawLine of lines) {
            const line = rawLine.trimEnd();
            if (!line) {
              currentEvent = "message";
              continue;
            }
            if (line.startsWith("event:")) {
              currentEvent = line.slice(6).trim();
              continue;
            }
            if (!line.startsWith("data:")) continue;
            const jsonStr = line.slice(5).trim();
            if (!jsonStr) continue;
            try {
              const payload = JSON.parse(jsonStr) as Record<string, unknown>;
              if (currentEvent === "status" && !receivedDelta && typeof payload.message === "string") {
                liveMsg.text = payload.message;
                liveMsg.pending = true;
                renderMessages();
              } else if (currentEvent === "reset") {
                // Text so far came before a tool call; the answer follows.
                liveMsg.text = "";
              } else if (currentEvent === "delta" && typeof payload.text === "string") {
                if (!receivedDelta) {
                  liveMsg.text = "";
                  liveMsg.pending = false;
                  receivedDelta = true;
                }
                liveMsg.text += payload.text;
                renderMessages();
              } else if (currentEvent === "error") {
                // Final: the server kept the message for a person, sending it again would double it.
                receivedDone = true;
                const reason =
                  typeof payload.message === "string" ? payload.message : COPY[lang].errorGeneric;
                liveMsg.text = receivedDelta ? `${liveMsg.text}\n\n${reason}` : reason;
                liveMsg.handoff = defaultHandoffCard(lang, text || COPY[lang].imgOnlyLabel);
              } else if (currentEvent === "done") {
                receivedDone = true;
                applyJsonPayload(payload as Parameters<typeof applyJsonPayload>[0], liveMsg);
              }
            } catch {
              // ignore malformed SSE JSON frame
            }
          }
        }
        if (receivedDone || receivedDelta) {
          liveMsg.pending = false;
          return;
        }
      } catch {
        // Stream interrupted before completion -> fall back to JSON if nothing received
        if (receivedDelta) {
          liveMsg.pending = false;
          return;
        }
      } finally {
        liveStreamMsg = null;
      }
      // Remove empty placeholder before JSON fallback
      const idx = messages.indexOf(liveMsg);
      if (idx >= 0) messages.splice(idx, 1);
    } else if (res && res.ok && contentType.includes("application/json")) {
      const data = (await res.json()) as Parameters<typeof applyJsonPayload>[0];
      applyJsonPayload(data);
      return;
    }

    // Fallback to standard JSON endpoint
    const jsonRes = await fetch(`${apiBase}/api/chat`, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
    });

    if (jsonRes.status === 401 && !retried) {
      saveSession(null);
      return callChat(text, historyPayload, imagesPayload, true);
    }

    if (jsonRes.status === 429) {
      messages.push({
        role: "assistant",
        text: COPY[lang].errorRate,
        handoff: defaultHandoffCard(lang, text),
      });
      return;
    }

    if (!jsonRes.ok) {
      throw new Error(`HTTP ${jsonRes.status}`);
    }

    const data = (await jsonRes.json()) as Parameters<typeof applyJsonPayload>[0];
    applyJsonPayload(data);
  }

  async function submitFeedback(
    msg: ChatMsg,
    rating: "up" | "down",
    note?: string,
  ): Promise<void> {
    if (!msg.messageId) return;
    clearProactiveTimer(true);
    msg.rating = rating;
    if (rating === "down" && !note) {
      msg.feedbackOpen = true;
    } else if (note) {
      msg.feedbackOpen = false;
      msg.feedbackSent = true;
    } else {
      msg.feedbackOpen = false;
      msg.feedbackSent = true;
    }
    if (rating === "down" && !msg.feedbackHandoffShown) {
      msg.feedbackHandoffShown = true;
      messages.push({
        role: "assistant",
        text: COPY[lang].fbDownReply,
        handoff: defaultHandoffCard(lang, note || undefined),
      });
    }
    renderMessages();

    const token = await ensureSession(false);
    if (!token) return;
    try {
      await fetch(`${apiBase}/api/chat/feedback`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          messageId: msg.messageId,
          rating,
          ...(note ? { note } : {}),
        }),
      });
    } catch {
      // Non-blocking feedback
    }
  }

  function buildFeedbackEl(msg: ChatMsg): HTMLDivElement {
    const t = COPY[lang];
    const row = document.createElement("div");
    row.className = "fb-row";

    const up = document.createElement("button");
    up.type = "button";
    up.className = `fb-btn${msg.rating === "up" ? " active-up" : ""}`;
    up.textContent = "👍";
    up.setAttribute("aria-label", t.fbUpAria);
    up.addEventListener("click", () => void submitFeedback(msg, "up"));

    const down = document.createElement("button");
    down.type = "button";
    down.className = `fb-btn${msg.rating === "down" ? " active-down" : ""}`;
    down.textContent = "👎";
    down.setAttribute("aria-label", t.fbDownAria);
    down.addEventListener("click", () => void submitFeedback(msg, "down"));

    row.appendChild(up);
    row.appendChild(down);

    if (msg.rating === "up") {
      const stat = document.createElement("span");
      stat.className = "fb-stat";
      stat.textContent = t.fbThanks;
      row.appendChild(stat);
    } else if (msg.rating === "down") {
      const stat = document.createElement("span");
      stat.className = "fb-stat";
      stat.textContent = t.fbFlagged;
      row.appendChild(stat);
    }

    if (msg.feedbackOpen && msg.rating === "down") {
      const form = document.createElement("form");
      form.className = "fb-form";
      const inp = document.createElement("input");
      inp.type = "text";
      inp.className = "fb-input";
      inp.maxLength = 400;
      inp.placeholder = t.fbPlaceholder;
      const btn = document.createElement("button");
      btn.type = "submit";
      btn.className = "fb-send";
      btn.textContent = t.fbSend;
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        const note = inp.value.trim();
        if (note) {
          void submitFeedback(msg, "down", note);
        } else {
          msg.feedbackOpen = false;
          renderMessages();
        }
      });
      form.appendChild(inp);
      form.appendChild(btn);
      row.appendChild(form);
    }

    return row;
  }

  function clearProactiveTimer(clearTarget = false): void {
    if (proactiveTimer !== undefined) {
      window.clearTimeout(proactiveTimer);
      proactiveTimer = undefined;
    }
    if (clearTarget) {
      proactiveTargetMsgId = null;
    }
  }

  function scheduleProactiveTimer(targetMsg: ChatMsg | undefined): void {
    clearProactiveTimer(true);
    if (
      !targetMsg ||
      targetMsg.role !== "assistant" ||
      targetMsg.pending ||
      targetMsg.isProactive ||
      !targetMsg.messageId ||
      targetMsg.rating ||
      targetMsg.text.trim().length < 20
    ) {
      return;
    }
    const targetId = targetMsg.messageId;
    proactiveTargetMsgId = targetId;
    proactiveTimer = window.setTimeout(() => {
      void triggerProactiveCheck(targetId);
    }, proactiveIdleMs);
  }

  function resetProactiveTimerIfActive(): void {
    if (!proactiveTargetMsgId || busy) return;
    const last = messages[messages.length - 1];
    if (!last || last.messageId !== proactiveTargetMsgId || last.rating) {
      clearProactiveTimer(true);
      return;
    }
    scheduleProactiveTimer(last);
  }

  async function triggerProactiveCheck(targetMessageId: string): Promise<void> {
    clearProactiveTimer(true);
    if (busy) return;
    const last = messages[messages.length - 1];
    if (!last || last.messageId !== targetMessageId || last.rating) return;

    const token = await ensureSession(false);
    if (!token) return;
    try {
      const res = await fetch(`${apiBase}/api/chat/proactive`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ lastMessageId: targetMessageId }),
      });
      if (!res.ok) return;
      const data = (await res.json()) as {
        sent?: boolean;
        messageId?: string;
        targetMessageId?: string;
        content?: string;
        quickActions?: ProactiveQuickAction[];
      };
      if (!data.sent || !data.content) return;
      // Ensure user did not send another message while request was in flight
      const latest = messages[messages.length - 1];
      if (!latest || latest.messageId !== targetMessageId || latest.rating) return;
      messages.push({
        role: "assistant",
        text: data.content,
        isProactive: true,
        proactiveTargetId: data.targetMessageId || targetMessageId,
        quickActions: Array.isArray(data.quickActions) ? data.quickActions : [],
      });
      renderMessages();
    } catch {
      // Non-blocking proactive check
    }
  }

  function buildQuickActionsEl(msg: ChatMsg): HTMLDivElement {
    const row = document.createElement("div");
    row.className = "qa-row";
    for (const qa of msg.quickActions || []) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "qa-btn";
      btn.textContent = qa.label;
      btn.addEventListener("click", () => {
        msg.quickActionUsed = true;
        const target = msg.proactiveTargetId
          ? messages.find((m) => m.messageId === msg.proactiveTargetId)
          : undefined;
        if (qa.action === "feedback_up") {
          if (target) void submitFeedback(target, "up");
          else renderMessages();
        } else if (qa.action === "feedback_down") {
          if (target) void submitFeedback(target, "down");
          else renderMessages();
        } else if (qa.action === "prefill") {
          const prompt = qa.prompt ? `${qa.prompt} ` : "";
          inputEl.value = prompt;
          inputEl.style.height = "auto";
          inputEl.style.height = `${Math.min(inputEl.scrollHeight, 96)}px`;
          renderMessages();
          inputEl.focus();
        }
      });
      row.appendChild(btn);
    }
    return row;
  }

  async function sendMessage(raw: string): Promise<void> {
    const text = raw.trim();
    if ((!text && pendingImages.length === 0) || busy) return;
    clearProactiveTimer(true);

    const historyPayload = messages.slice(-8).map((m) => ({
      role: m.role,
      content: m.text || COPY[lang].imgOnlyLabel,
    }));

    const sentImages = pendingImages.map(({ mimeType, data }) => ({ mimeType, data }));
    const previewUrls = pendingImages.map((img) => img.preview);
    pendingImages = [];
    renderPreviews();

    messages.push({
      role: "user",
      text,
      ...(previewUrls.length > 0 ? { images: previewUrls } : {}),
    });
    inputEl.value = "";
    inputEl.style.height = "auto";
    busy = true;
    sendBtn.disabled = true;
    renderMessages();

    try {
      await callChat(text, historyPayload, sentImages.length > 0 ? sentImages : undefined);
    } catch {
      messages.push({
        role: "assistant",
        text: COPY[lang].errorGeneric,
        handoff: defaultHandoffCard(lang, text || COPY[lang].imgOnlyLabel),
      });
    } finally {
      busy = false;
      sendBtn.disabled = false;
      renderMessages();
      scheduleProactiveTimer(messages[messages.length - 1]);
      if (open) inputEl.focus();
    }
  }

  function setOpen(next: boolean): void {
    open = next;
    panel.classList.toggle("open", open);
    fab.classList.toggle("open", open);
    fab.setAttribute("aria-expanded", String(open));
    applyCopy();
    if (open) {
      renderMessages();
      setTimeout(() => inputEl.focus(), 40);
    }
  }

  function setLang(next: Lang, persist: boolean): void {
    if (lang === next) return;
    lang = next;
    if (persist) {
      try {
        localStorage.setItem(LANG_KEY, lang);
      } catch {
        // ignore
      }
    }
    applyCopy();
    renderMessages();
  }

  fab.addEventListener("click", () => setOpen(!open));
  closeBtn.addEventListener("click", () => setOpen(false));
  resetBtn.addEventListener("click", () => {
    // The server keeps the history by session, so a new conversation needs a new one.
    clearProactiveTimer(true);
    saveSession(null);
    messages = [];
    pendingImages = [];
    renderPreviews();
    renderMessages();
  });
  attachBtn.addEventListener("click", () => fileEl.click());
  fileEl.addEventListener("change", () => {
    void addImageFiles(fileEl.files);
    fileEl.value = "";
  });
  panel.addEventListener("paste", (e) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    const imgFiles: File[] = [];
    for (const item of Array.from(items)) {
      if (item.kind === "file" && item.type.startsWith("image/")) {
        const f = item.getAsFile();
        if (f) imgFiles.push(f);
      }
    }
    if (imgFiles.length > 0) {
      e.preventDefault();
      void addImageFiles(imgFiles);
    }
  });
  panel.addEventListener("dragover", (e) => {
    e.preventDefault();
    panel.classList.add("drag");
  });
  panel.addEventListener("dragleave", (e) => {
    if (!panel.contains(e.relatedTarget as Node | null)) panel.classList.remove("drag");
  });
  panel.addEventListener("drop", (e) => {
    e.preventDefault();
    panel.classList.remove("drag");
    void addImageFiles(e.dataTransfer?.files);
  });
  langBtn.addEventListener("click", () => setLang(lang === "vi" ? "en" : "vi", true));
  sendBtn.addEventListener("click", () => void sendMessage(inputEl.value));
  inputEl.addEventListener("input", () => {
    inputEl.style.height = "auto";
    inputEl.style.height = `${Math.min(inputEl.scrollHeight, 96)}px`;
    resetProactiveTimerIfActive();
  });
  inputEl.addEventListener("focus", () => {
    resetProactiveTimerIfActive();
  });
  inputEl.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void sendMessage(inputEl.value);
    }
  });
  panel.addEventListener("keydown", (e) => {
    if (e.key === "Escape") setOpen(false);
  });

  // Auto-sync language whenever host site toggles <html lang="vi|en">.
  const mo = new MutationObserver(() => {
    const docLang = (document.documentElement.lang || "").toLowerCase();
    if (docLang.startsWith("en")) setLang("en", false);
    else if (docLang.startsWith("vi")) setLang("vi", false);
  });
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ["lang"] });

  applyCopy();
  renderMessages();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", mount, { once: true });
} else {
  mount();
}
