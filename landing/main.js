// Bảng viết tắt và cách thay chép từ app/rag/vietnamese.py (VI_SLANG_MAP, expand_vietnamese_slang).
// Sửa bên đó thì sửa cả ở đây, để ô thử trên trang luôn giống bot thật.
const VIET_TAT = {
  ko: "không", k: "không", kh: "khách hàng", dc: "được", đc: "được", bn: "bao nhiêu",
  ib: "nhắn tin", bh: "bảo hành", sp: "sản phẩm", cty: "công ty", hd: "hóa đơn", hđ: "hợp đồng",
  ck: "chuyển khoản", nt: "nhắn tin", tl: "trả lời", rep: "trả lời", sdt: "số điện thoại",
  sđt: "số điện thoại", dt: "điện thoại", đt: "điện thoại", sl: "số lượng", gd: "giao dịch",
  tk: "tài khoản", mk: "mật khẩu", lh: "liên hệ", mn: "mọi người", vs: "với", dk: "đăng ký",
  đk: "đăng ký", zl: "zalo", fb: "facebook", nv: "nhân viên", tv: "tư vấn", dv: "dịch vụ",
  gt: "giới thiệu", tt: "thanh toán", km: "khuyến mãi", gg: "giảm giá", nd: "nội dung",
  pm: "phần mềm", ht: "hỗ trợ",
};

/** Tách câu thành các đoạn { goc, doc }; `doc` khác null khi đoạn đó là chữ viết tắt. */
function docCau(cau) {
  return cau
    .normalize("NFC")
    .split(/([\p{L}\p{N}_]+)/u)
    .filter(Boolean)
    .map((goc) => {
      const thuong = goc.toLowerCase();
      const maKyThuat =
        goc.includes("_") || (goc.length >= 2 && goc === goc.toUpperCase() && /[A-Z]/.test(goc));
      const co = !maKyThuat && Object.hasOwn(VIET_TAT, thuong);
      return { goc, doc: co ? VIET_TAT[thuong] : null };
    });
}

if (typeof document !== "undefined") {
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => [...document.querySelectorAll(s)];
  const itDong = matchMedia("(prefers-reduced-motion: reduce)");
  const EM = "cubic-bezier(0.16, 1, 0.3, 1)";

  /* 1. Gõ tắt: chữ tắt bung ra tại chỗ, chữ bên cạnh trượt đi nhường chỗ */
  const to = $("#to");
  const tin = $("#tin");
  const CAU = ["sp nay ck dc ko", "gg bn vay shop", "cho xin sdt nv tv", "cty minh can hd", "quen mk tk roi, ht voi"];
  let hen = [];
  let thu = 0;

  const lat = (nut, bung) => {
    const cum = [...to.children];
    const truoc = cum.map((c) => c.getBoundingClientRect());
    nut.textContent = bung ? nut.dataset.doc : nut.dataset.goc;
    nut.classList.toggle("ra", bung);
    if (itDong.matches) return;
    cum.forEach((c, i) => {
      const sau = c.getBoundingClientRect();
      const x = truoc[i].left - sau.left;
      const y = truoc[i].top - sau.top;
      if (x || y)
        c.animate([{ transform: `translate(${x}px, ${y}px)` }, { transform: "none" }], { duration: 480, easing: EM });
    });
    nut.animate([{ clipPath: "inset(-20% 100% -20% 0)" }, { clipPath: "inset(-20% -5% -20% 0)" }], {
      duration: 520,
      easing: EM,
    });
  };

  const ve = (cau, cho) => {
    hen.forEach(clearTimeout);
    hen = [];
    to.replaceChildren();
    const doan = docCau(cau);
    $("#nghe").textContent = doan.map((d) => d.doc ?? d.goc).join("");
    let cum = null;
    const nut = [];
    for (const { goc, doc } of doan) {
      for (const manh of doc ? [goc] : goc.split(/(\s+)/).filter(Boolean)) {
        if (/^\s+$/.test(manh)) {
          to.append(" ");
          cum = null;
          continue;
        }
        if (!cum) {
          cum = document.createElement("span");
          cum.className = "cum";
          to.append(cum);
        }
        if (!doc) {
          cum.append(manh);
          continue;
        }
        const b = document.createElement("button");
        b.type = "button";
        b.className = "tu";
        b.textContent = goc;
        Object.assign(b.dataset, { goc, doc });
        b.addEventListener("click", () => lat(b, !b.classList.contains("ra")));
        cum.append(b);
        nut.push(b);
      }
    }
    nut.forEach((b, i) => hen.push(setTimeout(() => lat(b, true), cho + i * 260)));
  };

  tin.addEventListener("input", () => ve(tin.value, 450));
  $("#khac").addEventListener("click", () => {
    thu = (thu + 1) % CAU.length;
    tin.value = CAU[thu];
    ve(tin.value, 600);
  });
  document.fonts.ready.then(() => ve(tin.value, 900));

  /* 2. Bắt lỗi */
  const loi = $$(".nhap [data-loi]");
  const bao = $("#bao");
  const deBot = $("#de-bot");
  const bat = (b) => b.classList.add("bat");
  const con = () => loi.filter((b) => !b.classList.contains("bat")).length;
  const xong = (cau) => {
    bao.textContent = cau;
    deBot.disabled = true;
  };

  $$(".nhap button").forEach((b) =>
    b.addEventListener("click", () => {
      if (b.classList.contains("bat")) return;
      if (!b.dataset.loi) {
        bao.textContent = "Chỗ này không sai.";
        if (!itDong.matches)
          b.animate([0, -5, 5, -3, 0].map((x) => ({ transform: `translateX(${x}px)` })), { duration: 260 });
        return;
      }
      bat(b);
      const n = con();
      if (n) bao.textContent = `${b.dataset.loi} Còn ${n} chỗ.`;
      else xong("Đủ 4. Bot cũng bắt được cả 4.");
    }),
  );
  deBot.addEventListener("click", () => {
    loi.forEach((b, i) => setTimeout(() => bat(b), itDong.matches ? 0 : i * 220));
    xong("Bot bắt đủ 4. Bật chế độ enforce để chặn trước khi gửi.");
  });

  /* 3. Rút dây: kéo phích xuống, hoặc bấm */
  const RA = 78;
  const phich = $$(".phich").map((nut) => ({ nut, y: 0, cam: true, khung: 0 }));

  const veDay = (p) => {
    const dau = 160 + p.y;
    const cong = p.y * 0.75;
    p.nut.querySelector(".dau-phich").setAttribute("transform", `translate(0 ${p.y})`);
    p.nut
      .querySelector(".day")
      .setAttribute("d", `M80 ${dau}C${80 - cong} ${dau + 45} ${80 + cong} ${330 - p.y * 0.2} 80 340`);
  };
  const truot = (p) => {
    cancelAnimationFrame(p.khung);
    const dich = p.cam ? 0 : RA;
    const buoc = () => {
      p.y += (dich - p.y) * 0.24;
      if (Math.abs(dich - p.y) < 0.5 || itDong.matches) p.y = dich;
      veDay(p);
      if (p.y !== dich) p.khung = requestAnimationFrame(buoc);
    };
    buoc();
  };
  const chay = () => {
    const dau = phich.find((p) => p.cam);
    phich.forEach((p) => {
      p.nut.setAttribute("aria-checked", String(p.cam));
      p.nut.classList.toggle("dang-chay", p === dau);
    });
    const cau = dau ? `${dau.nut.getAttribute("aria-label")} đang trả lời` : "Hết model để trả lời";
    if ($("#ai").textContent !== cau) {
      $("#ai").textContent = cau;
      if (!itDong.matches)
        $("#ai").animate([{ clipPath: "inset(-20% 100% -20% 0)" }, { clipPath: "inset(-20% -5% -20% 0)" }], {
          duration: 520,
          easing: EM,
        });
    }
  };
  phich.forEach((p) => {
    let keo = null;
    let daKeo = false;
    p.nut.addEventListener("pointerdown", (e) => {
      if (e.button) return;
      cancelAnimationFrame(p.khung);
      p.nut.setPointerCapture(e.pointerId);
      keo = { tu: e.clientY, y: p.y, tiLe: 160 / p.nut.clientWidth };
      daKeo = false;
    });
    p.nut.addEventListener("pointermove", (e) => {
      if (!keo) return;
      const d = (e.clientY - keo.tu) * keo.tiLe;
      if (Math.abs(d) > 5) daKeo = true;
      p.y = Math.min(110, Math.max(0, keo.y + d));
      veDay(p);
    });
    const tha = () => {
      if (!keo) return;
      keo = null;
      if (daKeo) p.cam = p.y < RA / 2;
      truot(p);
      chay();
    };
    p.nut.addEventListener("pointerup", tha);
    p.nut.addEventListener("pointercancel", tha);
    p.nut.addEventListener("click", () => {
      if (daKeo) return void (daKeo = false);
      p.cam = !p.cam;
      truot(p);
      chay();
    });
  });
  chay();

  /* 4. 60 câu */
  $(".o-cau").addEventListener("change", (e) => {
    const [hoi, dap, ly = ""] = CAU_THU[e.target.value];
    $("#hoi").textContent = hoi;
    $("#dap").textContent = dap;
    $("#ly").textContent = ly;
  });

  /* 5. Chép email đăng ký dùng thử */
  const nutEmail = $("#chep-email");
  if (nutEmail) {
    nutEmail.addEventListener("click", async () => {
      const email = nutEmail.dataset.email || "contacts@vietclans.org";
      try {
        await navigator.clipboard.writeText(email);
        $("#chep").textContent = `Đã chép ${email}. Nhắn kèm mô tả shop hoặc website bạn muốn gắn bot.`;
      } catch {
        $("#chep").textContent = `Email liên hệ: ${email}`;
      }
    });
  }
}

if (typeof module !== "undefined") module.exports = { docCau };
