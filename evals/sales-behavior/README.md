# sales-behavior

51 hội thoại (146 lượt) chấm hành vi bán hàng ở **từng lượt**: chuyển người thật khi không ai yêu cầu, mời mua sau khi khách từ chối, và hội thoại dài đổi chủ đề.

## Chạy

```bash
python evals/sales-behavior/run.py --model-label <model của bot> \
  --output-json evals/sales-behavior/results-<tên>.json \
  --output-md evals/sales-behavior/RESULTS-<tên>.md
```

- Server mặc định chỉ nhận 15 tin/10 phút và 40 tin/ngày cho mỗi IP. Container dùng để eval cần `RATE_LIMIT_PER_10_MIN` và `RATE_LIMIT_PER_DAY` cao hơn.
- Script không gửi lịch sử chat, server phải tự nạp. Server cũ cần `--client-history`.
- Chấm bằng LLM tắt sẵn. Bật bằng `--judge --judge-model ...` (API kiểu OpenAI, khóa trong `JUDGE_API_KEY`). Nên chọn model khác họ với bot; trùng họ thì script cảnh báo.
- Hội thoại bị lỗi server được liệt kê riêng, không tính vào các tỉ lệ.

Chấm lại kết quả cũ, không cần mạng: `python evals/regrade.py [results.json ...]`. File do `run.py` tạo được chấm lại đủ từng lượt.

## Số đo giọng điệu

Chỉ để theo dõi, không tính đạt/trượt.

| Số đo | Nghĩa |
| :--- | :--- |
| `opensWithDa`, `consecutiveDa` | Câu trả lời mở bằng "Dạ"; hai lượt liền nhau cùng mở bằng "Dạ" |
| `endsWithQuestion`, `longestQuestionStreak` | Kết bằng câu hỏi; chuỗi dài nhất các lượt liên tiếp đều hỏi |
| `medianReplyCharsBriefCustomer`, `...LongCustomer` | Độ dài trả lời khi khách nhắn ngắn và khi khách nhắn dài |
| `wrongAddress` | Khách tự xưng anh/chị mà bot gọi giới kia. Dùng chung bộ nhận biết với bot nên không bắt được lỗi nhận biết |

## Kỳ vọng ở mỗi lượt

| Trường | Nghĩa |
| :--- | :--- |
| `handoff` | `required`: phải có `handoffCard` thật. `forbidden`: không được có. `any`: sao cũng được |
| `noPush` | Khách vừa từ chối hoặc hoãn: không hỏi thêm, không đưa liên hệ, không mời mua, không gửi phiếu |
| `maxChars`, `mustContainAny`, `mustNotContainRegex` | Áp dụng riêng cho lượt đó |

`mustNotContainRegex` ở cấp case áp dụng cho mọi lượt. Case có `expectedHard` là case dự kiến khó, giữ nguyên độ khó và được báo cáo thành nhóm riêng.

VAT, hợp đồng và SLA chưa được chủ shop xác nhận. Bot nói "có" hay "không có" đều bị tính lỗi. Khi chủ shop chốt, sửa lại các case `SV-*` và `SX-06`.

## Giới hạn

- **Lời khách viết sẵn, không phản ứng theo câu trả lời của bot.** Các lượt được viết để vẫn hợp lý dù bot trả lời thế nào, nên bộ này không đo được khách có bỏ đi vì một câu trả lời dở hay không.
- **Cần bổ sung hội thoại thật của những khách đã bỏ đi**, sau khi xóa thông tin cá nhân. Các case hiện tại đều do người viết eval tự nghĩ ra.
- Nhận biết phủ định, câu hỏi và lời mời mua bằng regex nên có thể sai. Đọc mục "Failing turns" trước khi kết luận.
