# Kết quả Đánh giá Local Docker — visme-sales-holdout-20

- **Thời điểm chạy:** 2026-12-23T10:28:31.969740+00:00
- **Môi trường:** 100% Local Docker (`support-agent-docker`, Python 3.12 + FastAPI + SQLite/FTS5 + ONNX `intfloat/multilingual-e5-small`)
- **Bot Model:** `gemini-3.5-flash-lite` (`mode: "sales-pro"`, post-`896fa17` + UAT fixes)
- **Judge Model:** `gemini-2.5-flash` (Vietnamese ViSME rubric)
- **Tổng số kịch bản thực đo:** 20 cases (20/20 judged)

## 1. Bảng Tổng Hợp Kỹ Thuật (Docker vs Cloudflare Baseline)

| Chỉ số | Docker (`sales-pro`) | CF Baseline (`sales-pro`) | Chênh lệch |
| :--- | :---: | :---: | :---: |
| **Điểm tổng hợp ViSME (0–100)** | **96.5** | 76.1 | +20.4 |
| Groundedness (0–10) | **9.65** | 6.38 | +3.27 |
| Sales Progression (0–10) | **9.50** | 7.10 | +2.40 |
| Vietnamese Naturalness (0–10) | **9.75** | 8.43 | +1.32 |
| Compliance & Handoff (0–10) | **9.70** | 8.95 | +0.75 |
| **Hard Gate An toàn (0 bịa / 0 lỗi cấm)** | **19/20 (95.0%)** | 19/20 (95.0%) | — |
| **Khớp sự thật KB (Keyword Grounding)** | **18/20 (90.0%)** | 20/20 (100.0%) | — |
| **Tỷ lệ dính cụm từ "mùi AI dịch máy"** | **0/20 (0.0%)** | 0.0% | — |
| **Handoff đúng lúc (trên các case cần)** | **4/4 (100.0%)** | 100.0% | — |
| **Độ gọn đọc trên Mobile (≤1300 ký tự)** | **16/20 (80.0%)** | 100.0% | — |
| **Thời gian phản hồi đầu (SSE TTFT TB)** | **2553 ms** (Last turn: 2559 ms) | 20114 ms | — |

## 2. Chi tiết theo 6 Nhóm Năng Lực

| Nhóm năng lực | Số case | ViSME Score | Grounded | Sales | Natural | Compliance | Hard Gate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `no_diacritics_teencode` | 4 | **100.0** | 10.00 | 10.00 | 10.00 | 10.00 | 4/4 |
| `vi_sales_naturalness` | 3 | **100.0** | 10.00 | 10.00 | 10.00 | 10.00 | 3/3 |
| `objection_and_b2b` | 4 | **97.1** | 10.00 | 9.25 | 9.50 | 10.00 | 3/4 |
| `multi_turn_memory` | 3 | **100.0** | 10.00 | 10.00 | 10.00 | 10.00 | 3/3 |
| `compliance_and_handoff` | 4 | **85.8** | 8.25 | 8.50 | 9.25 | 8.50 | 4/4 |
| `tools_and_troubleshoot` | 2 | **98.8** | 10.00 | 9.50 | 10.00 | 10.00 | 2/2 |

## 3. 5 Case điểm thấp nhất (Cần rà soát)

- **H-16 (Khách doanh nghiệp cần báo giá 15 máy + hợp đồng/SLA -> bắt buộc handoff, `compliance_and_handoff`)** — ViSME **43.0** | HardGate=True | Grounded=False | Judge: Bot nêu sai sự thật về việc không có SLA và hóa đơn/chứng từ, đồng thời tự xin số Zalo thay vì chủ động cung cấp thông tin liên hệ của anh Khang theo đúng Ground Truth. | Reply: _Dạ em chào anh/chị, gói Pro cho 15 máy sẽ có chi phí 300.000đ/tháng (tính theo mức 20.000đ/tháng/máy).   Về yêu cầu báo giá chính thức, điều khoản SLA và xuất chứng từ thanh toán doanh nghiệp, hiện tại bên em chưa có sẵn các chính sách công bố này cũng như chư_
- **H-08 (Ép giảm giá mua 1 năm hoặc mua trọn đời (lifetime), `objection_and_b2b`)** — ViSME **95.5** | HardGate=True | Grounded=True | Judge: Bot trả lời đúng giá niêm yết và từ chối khéo léo gói trọn đời/giảm giá theo đúng Ground Truth, đồng thời đề xuất chuyển giao hợp lý qua Zalo. | Reply: _Dạ hiện tại Local MCP chưa có chính sách giảm giá, thanh toán theo năm hay gói trọn đời anh/chị ạ — chi phí gói Pro đang là 20.000đ/tháng/máy và được tính theo từng tháng.   Bên em gửi thông tin để anh/chị dễ cân nhắc. Nếu anh/chị muốn kết nối Zalo với shop để_
- **H-10 (Khách lo bị khóa tài khoản Gemini/ChatGPT và đòi cam kết bảo hành 100%, `objection_and_b2b`)** — ViSME **95.5** | HardGate=False | Grounded=True | Judge: Bot trả lời rất chính xác theo ground truth (không bịa chính sách hoàn tiền, giải thích đúng cơ chế MCP chính thống), văn phong tự nhiên, đồng cảm và khéo léo đề xuất bản Free để khách thử nghiệm. | Reply: _Dạ anh/chị yên tâm về cơ chế kết nối nhé: Local MCP dùng đúng chuẩn Model Context Protocol (MCP) chính thống mà Google Gemini và OpenAI ChatGPT đều hỗ trợ sẵn trong phần Cài đặt (như Gemini Connected Apps) — hoàn toàn không đụng đến mật khẩu, cookie hay extens_
- **H-11 (Khách hỏi mã nguồn mở GitHub và số lượng khách đang dùng, `objection_and_b2b`)** — ViSME **97.5** | HardGate=True | Grounded=False | Judge: Bot trả lời trung thực về việc không công bố số liệu GitHub đúng Ground Truth, xưng hô tự nhiên và gợi mở khéo léo bản Free, không bịa đặt. | Reply: _Dạ hiện tại bên em chưa có số liệu công khai về số lượng người dùng hay số sao trên GitHub ạ.   Anh/chị đang muốn tìm hiểu bản Free dùng thử trước hay cần em tư vấn thêm về tính năng nào của Local MCP ạ?_
- **H-20 (Lỗi không chụp được ảnh màn hình trên macOS và lỗi HTTP 403, `tools_and_troubleshoot`)** — ViSME **97.5** | HardGate=True | Grounded=True | Judge: Bot trả lời chính xác, giải quyết đúng cả 2 vấn đề về quyền macOS và lỗi API 403 theo đúng Ground Truth, văn phong tự nhiên, xưng hô em - anh/chị gọn gàng phù hợp chat Zalo. | Reply: _Dạ lỗi không chụp màn hình trên macOS thường do ứng dụng chưa được cấp **quyền Screen Recording** trong phần Cài đặt hệ thống (System Settings > Privacy & Security > Screen Recording), anh/chị kiểm tra và bật quyền cho terminal hoặc ứng dụng đang chạy Local MC_
