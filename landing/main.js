/* Tương tác cho landing page Support Agent */
(function () {
  // 1. Trình diễn 4 tình huống thật ở Hero
  const HERO_DEMOS = {
    "cam-xuc": {
      meta: [
        { text: "Kênh: Zalo Bot" },
        { text: "Giọng: Tự nhiên (sales-pro)" },
      ],
      messages: [
        { role: "khach", text: "shop oi e cai mai ko dc, chan qua" },
        {
          role: "bot",
          text: "Ôi, loay hoay mãi mà chưa chạy được thì nản thật ạ. Mình đừng lo, anh/chị chụp giúp em dòng báo lỗi, em xem cùng mình ngay nhé.",
        },
      ],
      caption: "Hiểu tiếng Việt không dấu, nhận ra khách đang nản và hạ giọng để trấn an trước.",
    },
    drive: {
      meta: [
        { text: "Nguồn: Google Drive + Sheet bảng giá" },
        { text: "Cập nhật nóng · 0 re-index" },
      ],
      messages: [
        { role: "khach", text: "bên mình gói năm đang ưu đãi mấy tháng vậy shop?" },
        {
          role: "bot",
          text: "Dạ theo bảng giá mới cập nhật hôm nay trên hệ thống, gói Pro theo năm đang ưu đãi tặng thêm 2 tháng sử dụng ạ. Anh/chị đang cần cài cho 1 máy hay cho cả team ạ?",
        },
      ],
      caption: "Sửa số liệu trên Google Sheet hoặc Google Drive là bot trả lời khớp ngay, không bịa giá.",
    },
    handoff: {
      meta: [
        { text: "Quyết định: Chuyển người", warn: true },
        { text: "Tự tạo Phiếu liên hệ" },
      ],
      messages: [
        { role: "khach", text: "bên anh 25 máy cần xuất hóa đơn VAT, có giá riêng cho doanh nghiệp không?" },
        {
          role: "bot",
          text: "Dạ nhu cầu 25 máy kèm xuất VAT em không tự chốt giá được, em gửi phiếu để bạn phụ trách doanh nghiệp liên hệ báo gói tốt nhất cho anh ngay nhé ạ.",
        },
        {
          role: "phieu",
          title: "Phiếu liên hệ · Đã báo chủ shop",
          text: "Tóm tắt: 25 máy, cần xuất VAT · Nhân viên có thể bấm Tạm dừng AI 1h để nhắn thẳng.",
        },
      ],
      caption: "AI tự biết giới hạn của mình, báo ngay cho bạn qua Email/Telegram kèm đầy đủ ngữ cảnh.",
    },
    "da-bot": {
      meta: [
        { text: "Kênh: Telegram Đại lý" },
        { text: "Bot: Chính sách VIP · Role: vip" },
      ],
      messages: [
        { role: "khach", text: "cho mình xem mức chiết khấu đại lý cấp 2 tháng này" },
        {
          role: "bot",
          text: "Chào anh Minh, với tài khoản Đại lý cấp 2 (role VIP), mức chiết khấu tháng này là 25% cho đơn từ 10 gói trở lên theo tài liệu nội bộ đại lý ạ.",
        },
      ],
      caption: "Khách thường (guest) không bao giờ đọc được kho tài liệu nội bộ của Đại lý hay VIP.",
    },
  };

  const heroTabs = document.querySelectorAll(".demo-tabs [data-demo]");
  const heroMeta = document.querySelector("#heroDemoMeta");
  const heroMessages = document.querySelector("#heroDemoMessages");
  const heroCaption = document.querySelector("#heroDemoCaption");

  function renderHeroDemo(key) {
    const item = HERO_DEMOS[key];
    if (!item || !heroMeta || !heroMessages || !heroCaption) return;

    heroTabs.forEach((btn) => {
      btn.setAttribute("aria-selected", btn.dataset.demo === key ? "true" : "false");
    });

    heroMeta.textContent = "";
    item.meta.forEach((m) => {
      const span = document.createElement("span");
      span.textContent = m.text;
      if (m.warn) span.className = "canh-bao";
      heroMeta.appendChild(span);
    });

    heroMessages.textContent = "";
    item.messages.forEach((msg) => {
      const p = document.createElement("p");
      p.className = msg.role;
      if (msg.role === "phieu") {
        const strong = document.createElement("strong");
        strong.textContent = msg.title;
        p.appendChild(strong);
        p.appendChild(document.createTextNode(msg.text));
      } else {
        p.textContent = msg.text;
      }
      heroMessages.appendChild(p);
    });

    heroCaption.textContent = item.caption;
  }

  heroTabs.forEach((btn) => {
    btn.addEventListener("click", () => renderHeroDemo(btn.dataset.demo));
  });

  // 2. Chuyển đổi Trước / Sau khi bấm "Dạy Bot" (Golden Q&A)
  const TEACH_STATES = {
    before: {
      reply:
        "Sản phẩm hỗ trợ hệ điều hành macOS và Windows. Bạn có thể tham khảo tài liệu hướng dẫn cài đặt.",
      note: "Hơi chung chung, chưa nêu rõ điểm khách dùng MacBook M1 đang quan tâm.",
    },
    after: {
      reply:
        "Dạ chạy mượt trên MacBook M1 (Apple Silicon) luôn anh/chị ạ, cài mất khoảng 2 phút và không tốn RAM. Em gửi mình link tải https://chat-agent.vietclans.org/downloads/macos nhé ạ.",
      note: "Sau 1 cú bấm “Dạy Bot / Lưu câu mẫu”: trả lời đúng trọng tâm, đúng văn phong shop.",
    },
  };

  const teachButtons = document.querySelectorAll(".day-bot-nut [data-teach]");
  const teachReply = document.querySelector("#teachDemoReply");
  const teachNote = document.querySelector("#teachDemoNote");

  teachButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const state = TEACH_STATES[btn.dataset.teach];
      if (!state || !teachReply || !teachNote) return;
      teachButtons.forEach((b) => b.classList.toggle("active", b === btn));
      teachReply.textContent = state.reply;
      teachNote.textContent = state.note;
    });
  });

  // 3. Giả lập Model Fallback
  const simBtn = document.querySelector("#simFallbackBtn");
  const simStatus = document.querySelector("#simFallbackStatus");
  const chainItems = document.querySelectorAll("#fallbackChain li");
  let simStage = 0;

  function renderFallbackStage() {
    if (!chainItems.length || !simBtn || !simStatus) return;
    chainItems.forEach((li, idx) => {
      li.className = "";
      const span = li.querySelector("span");
      if (idx < simStage) {
        li.classList.add("loi");
        span.textContent = "đang lỗi · cooldown 60s";
      } else if (idx === simStage) {
        li.classList.add("chay");
        span.textContent = "đang trả lời khách";
      } else {
        span.textContent = "chờ sẵn";
      }
    });

    if (simStage === 0) {
      simBtn.textContent = "Giả lập lỗi Model chính";
      simStatus.textContent = "Model chính đang hoạt động bình thường.";
    } else if (simStage === 1) {
      simBtn.textContent = "Giả lập lỗi tiếp Dự phòng 1";
      simStatus.textContent = "Model chính lỗi → tự chuyển sang Dự phòng 1 ngay lập tức.";
    } else {
      simBtn.textContent = "Khôi phục Model chính";
      simStatus.textContent = "Dự phòng 1 lỗi → Dự phòng 2 tiếp tục trả lời khách không gián đoạn.";
    }
  }

  if (simBtn) {
    simBtn.addEventListener("click", () => {
      simStage = (simStage + 1) % 3;
      renderFallbackStage();
    });
  }

  // 4. Chép email đăng ký dùng thử
  const nutEmail = document.querySelector("#chep-email");
  const trangThai = document.querySelector("#chep");
  if (nutEmail && trangThai) {
    nutEmail.addEventListener("click", async () => {
      const email = nutEmail.dataset.email;
      try {
        await navigator.clipboard.writeText(email);
        trangThai.textContent = `Đã chép ${email}. Nhắn kèm mô tả shop hoặc website bạn muốn gắn bot.`;
      } catch {
        trangThai.textContent = `Email liên hệ: ${email}`;
      }
    });
  }
})();
