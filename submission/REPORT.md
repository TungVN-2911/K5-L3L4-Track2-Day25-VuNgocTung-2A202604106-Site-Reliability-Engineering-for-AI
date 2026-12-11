# Báo cáo Day 25: SRE cho dịch vụ LLM

Họ tên: Vũ Ngọc Tùng · MSSV: 2A202604106 · Máy đo (CPU, số lõi, OS, Python): CPU: 11th Gen Intel(R) Core(TM) i5-11400H @ 2.70GHz (12 luồng / logical cores), OS: Windows 11 (Windows-11-10.0.26300-SP0), Python: 3.12.10

Mọi số liệu dẫn kèm đường dẫn tệp trong `results/`.

## Phần A: SLI, SLO và baseline

**A1. SLI đã chọn và lý do tách TTFT/TPOT:** Availability SLI là tỷ lệ request HTTP 200, đạt **100% (137/137)**, đáp ứng SLO ≥ 99%; số liệu tổng hợp lấy từ `results/baseline.json`. Latency SLI sử dụng p95 TTFT = **203.0 ms**, đạt SLO ≤ 800 ms; TPOT p50/p95 lần lượt là **8.58/8.58 ms** (`results/baseline.json`). Tách TTFT và TPOT giúp phân biệt thời gian chờ token đầu tiên (queue, retry, prefill) với tốc độ decode. Không dùng total latency làm SLI chính vì thời gian này còn phụ thuộc số token đầu ra.

**A2. p95 TTFT tự tính:** Từ `results/baseline.requests.jsonl`, lọc 137 request có `status == 200`, sắp xếp TTFT tăng dần và lấy phần tử tại index `int(0.95 × 137) = 130` (đánh chỉ số từ 0), thu được **203.0 ms**. Kết quả khớp với p95 trong `results/baseline.json`. Phương pháp nội suy percentile có thể cho kết quả khác.

**A3. Error budget 30 ngày:** Availability SLO 99% tương ứng error budget 1%: **432 phút** trong 43.200 phút, hoặc tối đa **129.600 request lỗi** trên tổng 12.960.000 request nếu tải là 300 req/phút.

## Phần B: Resilience dưới chaos

### B1. Bảng kết quả hai cấu hình

Nguồn số liệu: `results/before/chaos.json` (Starter) và `results/chaos.json` (Current). `N/A` được giữ nguyên khi không có mẫu request thành công để tính p95; không thay bằng giá trị ước tính.

| Cấu hình | Errors: success / p95 / amp | Outage: success / p95 / amp | Ratelimit: success / p95 / amp |
|---|---|---|---|
| Starter | 0.7681 / 172.0 / 1.000 | 0.0000 / N/A / 1.000 | 0.8519 / 187.0 / 1.000 |
| Current | 1.0000 / 265.0 / 1.290 | 1.0000 / 266.0 / 1.304 | 0.8272 / 187.0 / 1.025 |

Trong bảng:
- `success`: tỷ lệ request thành công.
- `p95`: p95 TTFT (ms).
- `amp`: amplification (số provider call trung bình trên mỗi request).

### B2. Retry policy

Retry `502`, `503`, `504` với số lần giới hạn và exponential backoff có jitter vì đây thường là lỗi tạm thời từ server/provider. Không retry 4xx thông thường (ví dụ 400, 401, 403) vì chúng thường xuất phát từ request không hợp lệ hoặc thiếu quyền; gửi lại cùng request không làm nguyên nhân biến mất. `429` là trường hợp riêng: request bị giới hạn quota/rate, chỉ retry theo `Retry-After` nếu thời gian chờ còn nằm trong latency budget; nếu không thì trả lỗi để tránh khuếch đại tải.

### B3. Phân tích kết quả

- **Errors:** success rate tăng 0.7681→1.0; amplification 1.00→1.29 và p95 TTFT 172→265 ms. Số đo cho thấy cấu hình Current phục hồi được nhiều request hơn trong kịch bản lỗi, nhưng phải đánh đổi bằng provider calls và latency cao hơn.
- **Outage:** success rate 0→1.0, `fallback_share=1.0`; p95 266 ms, amplification 1.304. Số đo phù hợp với việc fallback duy trì phục vụ khi model chính lỗi, đồng thời tăng provider calls.
- **Ratelimit:** success rate giảm 0.8519→0.8272, p95 giữ 187 ms, amplification tăng 1.00→1.025. Vì success giảm và p95 không cải thiện, không thể nói retry đã cứu success trong kịch bản này; quota ITPM dùng chung API key vẫn giới hạn request.

## Phần C: Fairness và bảo vệ tenant

### C1. Lựa chọn rate limit và burst

Chọn `tenant_rate_per_s = 9.5` và `tenant_burst = 13` như cấu hình giới hạn ban đầu; mức rate có cơ sở từ tải baseline và capacity đo được, còn burst 13 chưa được chứng minh là tối ưu.

`results/baseline.json` ghi nhận 137 request trong 15 giây, tương đương khoảng 9.13 req/s. Rate 9.5 req/s cao hơn nhẹ mức trung bình baseline, nhằm hạn chế việc chặn nhầm tải thông thường. Đây là lựa chọn cấu hình theo workload baseline, không phải giới hạn phù hợp cho mọi tenant hoặc mọi thời điểm.

Theo capacity provider phân tích tại D2, throughput lý thuyết khoảng 16.30 req/s. Hai lượt ramp (`results/before/ramp.csv`, `results/ramp.csv`) có goodput đỉnh 17.00 và 16.83 req/s; mức offered load cao nhất còn `good_rate >= 0.99` là 12 req/s, được chọn làm safe capacity thực nghiệm mỗi provider replica. Hai tệp metadata có cùng `policy_sha256`.

Không có output lưu để kiểm chứng các lần thử burst 3, 8, 10 hoặc so sánh chúng với burst 13; vì vậy, không dùng các kết quả này làm bằng chứng. Burst 13 chỉ là cấu hình ban đầu cho phép hấp thụ cụm request ngắn hạn, chưa được chứng minh tối ưu. Baseline khoảng 9.13 req/s và safe offered load của provider là 12 req/s hỗ trợ lựa chọn rate, nhưng chưa đủ xác định burst tối ưu; cần benchmark riêng nhiều mức burst và lưu output.

`max_inflight=12` giới hạn concurrency tại gateway.

### C2. Vì sao shed bằng 503 thay vì tiếp tục queue?

Khi provider gần đạt giới hạn concurrency, tiếp tục queue request có thể làm tăng thời gian chờ và khiến TTFT vượt SLO.

Gateway sử dụng `max_inflight = 12` để giới hạn concurrency. Khi tải cao, gateway có thể trả về HTTP 503 sớm thay vì tiếp tục nhận request mà chưa thể xử lý.

Khi `recent_p95_ttft_ms >= 800` và `inflight >= 6`, gateway shed thêm request. Trong `fairness.json`, Shop: `good_rate=0.9444`, `ttft_ms.p95=375 ms`, status `{200:34, 503:2}`; Noisy: `good_rate=0.3311`, `ttft_ms.p95=406 ms`, status `{200:101, 503:6, 429:198}`. Đây là kết quả phục vụ của hai tenant trong lượt chạy, không chứng minh shed 503 làm giảm queue/TTFT vì không có lượt đối chứng tắt shed. Điều kiện shed cần kết hợp `inflight`, tránh chỉ dựa vào p95 khi tải đã giảm.

### C3. Giới hạn của token bucket và hướng cải thiện

Token bucket trong bộ nhớ từng gateway không giới hạn tổng thể giữa replicas. Với 3 replicas, cấu hình 9.5 req/s và burst 13 có thể thành tổng 28.5 req/s và burst 39. Production nên dùng Redis/Lua để kiểm tra, trừ token nguyên tử; đồng thời giới hạn ITPM, OTPM hoặc TPM vì request có token usage khác nhau.

### C4. Đánh giá kết quả fairness

Nguồn: `results/before/fairness.json` và `results/fairness.json`.

| Metric | Lượt đo 1 | Lượt đo 2 |
|---|---:|---:|
| Shop good_rate | 0.9444 | 0.9444 |
| Shop p95 TTFT | 375 ms | 375 ms |
| Noisy good_rate | 0.3311 | 0.3311 |
| Noisy p95 TTFT | 406 ms | 406 ms |

Các chỉ số không đổi giữa hai lượt: Shop thành công 34/36; Noisy 101/305, gồm 198 HTTP 429 và 6 HTTP 503. Kết quả cho thấy Noisy chịu nhiều giới hạn hơn, nhưng không chứng minh fairness được cải thiện. Hai kết quả có cùng `policy_sha256`, nên **không chứng minh được cải thiện do đổi policy**. Cần thử các rate/burst khác nhau trong workload và điều kiện cố định.

## Phần D: Capacity, đầu gối và Little's Law

### D1. Đầu gối và đường cong goodput

Hai bộ dữ liệu `results/before/ramp.csv` và `results/ramp.csv` là hai lượt đo ramp. Tuy nhiên, `ramp_meta.json` của hai lượt có cùng `policy_sha256`. Vì vậy, đây là hai lần đo với cùng policy, không phải bằng chứng so sánh trước và sau khi thay đổi policy.

Theo SLO availability `good_rate >= 0.99`, cả hai lượt đều đạt SLO tại 4, 8 và 12 req/s, nhưng không đạt tại 16 req/s. Do đó, điểm đầu tiên vi phạm SLO ở cả hai lượt là **16 req/s**, và vùng đầu gối nằm trong khoảng **12–16 req/s**.

Goodput đỉnh ghi nhận:
- Lượt đo thứ nhất: 17.00 req/s.
- Lượt đo thứ hai: 16.83 req/s.

Từ 16–28 req/s, goodput bão hòa khoảng 16–17 req/s. TTFT p95 ở vùng này là 469–516 ms, vẫn dưới 800 ms, nhưng availability đã vi phạm SLO từ 16 req/s. Như vậy, availability là giới hạn xuất hiện trước TTFT trong thử nghiệm. Hai lượt dùng cùng policy hash; chênh lệch nhỏ là biến động giữa lượt chạy, không phải cải thiện do sửa policy.

### D2. Kiểm chứng định luật Little: L = λ × W

Provider `main-large` có tối đa **6 decode slots đồng thời** (`vlab/provider.py`). Với `max_tokens = 32`, thời gian giữ một slot ước tính theo thông số provider là:

`W = TTFT + (max_tokens - 1) × TPOT`

`W = 0.12 + 31 × 0.008 = 0.368 s`

Theo định luật Little, thông lượng lý thuyết tại trạng thái bão hòa là:

`λ_max = L / W = 6 / 0.368 ≈ 16.30 req/s`

Trong đó, `L = 6` là số slot tối đa có thể hoạt động đồng thời, không phải số request inflight trung bình của gateway.

Kết quả ramp ghi nhận:

- Lượt đo thứ nhất (`results/before/ramp.csv`): `max_goodput_rps = 17.00 req/s`.
- Lượt đo thứ hai (`results/ramp.csv`): `max_goodput_rps = 16.83 req/s`.

Hai tệp `results/before/ramp_meta.json` và `results/ramp_meta.json` có cùng `policy_sha256`; đây là hai lượt đo cùng policy.

Chênh lệch so với lý thuyết là khoảng 4.3% và 3.3%; biến động đo có thể góp phần tạo sai lệch. Đây là goodput thực nghiệm, không phải công suất lý thuyết chính xác.

Theo Little's Law, `W_gw = L_avg / λ`. Nếu inflight trung bình là 12 và throughput 16.5 req/s thì `W_gw ≈ 0.727 s`. Đây chỉ là giả định: `max_inflight=12` là giới hạn, không phải inflight trung bình. `W_gw` cũng khác TTFT; TTFT p95 vùng tải cao khoảng 500 ms, dưới SLO 800 ms.

### D3. Sizing provider và gateway replicas

**Provider:** Safe capacity đo được là `C_safe = 12 req/s` cho mỗi provider replica. Với tải mục tiêu 60 req/s:

`N_provider = ceil(60 / C_safe) = ceil(60 / 12) = 5 replicas`

Nếu yêu cầu N+1 để vẫn phục vụ đủ 60 req/s khi mất một replica:

`N_provider_N+1 = ceil(60 / 12) + 1 = 6 replicas`

Giả định các replica có capacity tương đương và load được phân phối đều; sau khi mất một replica, 5 replica còn lại cung cấp tổng safe capacity khoảng 60 req/s. Đây là phép sizing theo safe capacity của ramp test, không phải benchmark triển khai production.

**Gateway:** Chưa có benchmark capacity mỗi gateway, nên chưa thể xác nhận số replica đủ tải 60 req/s. Cần đo `C_gw` khi vẫn đạt SLO, gồm throughput, SSE concurrency/connection time, CPU, memory, network và tải khi một instance lỗi. Khi có số đo, áp dụng:

`N_gw = ceil(60 / C_gw)`

Nếu cần N+1: `N_gw_N+1 = ceil(60 / C_gw) + 1`. Vì chưa biết `C_gw`, không thể kết luận 2 gateway đủ tải; 2 chỉ là giả định HA tối thiểu để tránh single point of failure. Các gateway nên dùng Redis chung cho TokenBucket để rate limit nhất quán giữa replicas.

## Phần E: Cảnh báo, runbook, postmortem

### E1. Ngưỡng cảnh báo và Error Budget

Hệ thống sử dụng Multi-window Multi-burn-rate alerting. Một rule chỉ kích hoạt khi burn rate vượt ngưỡng trong **cả cửa sổ dài và cửa sổ ngắn**.

SLO availability là 99%, Error Budget trong cửa sổ 30 ngày là 1%, tương đương 432 phút.

Công thức tính tỷ lệ Error Budget tiêu hao tại ngưỡng cấu hình:

`Budget tiêu hao (%) = burn rate × long_window_minutes / 43200 × 100`

| Rule | Severity | Long / Short window | Burn rate | Budget tại ngưỡng |
|---|---|---:|---:|---:|
| `fast-burn-page` | Page | 60m / 5m | 14.4× | 2% |
| `slow-burn-page` | Page | 360m / 30m | 6× | 5% |
| `chronic-burn-ticket` | Ticket | 4320m / 360m | 1.5× | 15% |

Fast burn page để xử lý sự cố nghiêm trọng; slow burn page để điều tra suy giảm kéo dài; chronic burn tạo ticket theo dõi vấn đề dai dẳng.

**Kết quả đối chiếu `results/alerts.json`:**

| Incident | Error ratio | Duration | Budget consumed | Kết quả mong đợi | Kết quả |
|---|---:|---:|---:|---|---|
| `fast_burn` | 25% | 60m | 4.66% | Page | Page sau 34m |
| `slow_burn` | 8% | 360m | 2.40% | Page | Page sau 273m |
| `blip` | 30% | 3m | 0.29% | None | Không page |
| `chronic` | 2% | 4320m | 19.13% | Ticket | Ticket sau 3422m, không page |

`summary` xác nhận: fast/slow burn được page; chronic được ticket nhưng không page; blip không page; `noise_pages=0`. Budget tại ngưỡng là phép tính từ cấu hình, còn `budget_consumed` là kết quả mô phỏng trong JSON; hai đại lượng không đồng nhất.

### E2. Runbook xử lý fast-burn-page

**Bước 1 – Xác nhận page và tác động**

- **Tín hiệu:** kiểm tra burn rate ở hai cửa sổ, availability, TTFT p95 và tỷ lệ HTTP lỗi.
- **Hành động:** xác nhận alert, xác định model/tenant bị ảnh hưởng, mở incident và ghi thời điểm bắt đầu.
- **Owner:** On-call SRE; Incident Commander điều phối nếu ảnh hưởng diện rộng.

**Bước 2 – Phân loại nguyên nhân**

On-call SRE kiểm tra `results/*.requests.jsonl` theo `status`, `reason`, `tenant`, `model`, `fallback`, `attempts`, `ttft_ms`; đối chiếu `results/*.spans.jsonl` theo model, status code, tenant và attempts. Kiểm tra `/healthz`, `/readyz` và phân loại:

| Nhóm | Tín hiệu | Mitigation | Owner |
|---|---|---|---|
| Provider/model | 5xx hoặc `provider_503` tăng; lỗi tập trung ở model/provider. | Kiểm tra provider và breaker; xác minh fallback; hạn chế retry nếu attempts tăng mà success không cải thiện. | Backend on-call |
| Tenant | 429 tập trung ở tenant; request rate vượt quota. | Xác định tenant; áp dụng quota đã phê duyệt; bảo vệ tài nguyên tenant khác. | SRE on-call |
| Gateway | Inflight gần `max_inflight`; health check lỗi; nhiều tenant cùng tăng latency/lỗi. | Kiểm tra CPU, memory, connections và instance health; giảm concurrency hoặc shed theo chính sách ưu tiên. | Platform on-call |

**Bước 3 – Escalation**

Nếu burn rate vẫn vượt ngưỡng sau mitigation hoặc ảnh hưởng lan rộng, On-call SRE báo Incident Commander. Backend on-call liên hệ provider khi log/trace chỉ ra lỗi phía provider.

**Bước 4 – Đóng incident**

Chỉ đóng khi burn rate cửa sổ ngắn không còn vượt ngưỡng, availability ≥ 99%, TTFT p95 ≤ 800 ms và các chỉ số ổn định liên tục 15–30 phút. On-call SRE lưu log, trace, mitigation và thời gian xử lý; Incident Commander xác nhận đóng.

### E3. Blameless Postmortem – fast_burn

**Tóm tắt và timeline:** Theo `results/alerts.json`, incident bắt đầu ở phút 7800, kéo dài 60 phút, error ratio 25%, budget consumed 4.66%; `fast-burn-page` page ở T+34 phút (phút 7834). Incident kết thúc ở T+60 (phút 7860). JSON không ghi nhận hành động mitigation, nên không suy luận thời điểm fallback hoặc provider recovery.

**Phân tích nguyên nhân**
- **Dữ kiện:** error ratio 25%, duration 60 phút, budget consumed 4.66%, page delay 34 phút.
- **Giả thuyết:** provider/model suy giảm; breaker, retry hoặc fallback có thể chưa cô lập lỗi đủ nhanh.
- **Cần xác minh:** đối chiếu status, `reason`, model/provider, attempts và fallback trong request log/trace. `alerts.json` không chứng minh provider trả 503, traffic đạt 300 req/phút hoặc fallback thất bại.

**Điều làm tốt:** Multi-window alerting page được fast burn; `noise_pages=0`; mô phỏng lưu được page delay và budget consumed.

**Cần cải thiện:** 34 phút là thời gian phát hiện dài với error ratio 25%. Cần dashboard theo provider/model/status/reason và kiểm thử fallback/retry.

**Action items**

| Việc cần làm | Owner | Deadline | Tiêu chí hoàn tất |
|---|---|---|---|
| Rà soát Circuit Breaker. | Backend | 1 tuần | Cấu hình được review; test xác nhận breaker mở/đóng đúng. |
| Dashboard provider/model/status/reason. | Observability | 2 tuần | Dashboard hiển thị đủ chiều và được kiểm tra bằng lỗi mẫu. |
| Test fallback/retry với provider failure. | Backend | 2 tuần | Có test report về fallback, attempts và 429/5xx. |
| Diễn tập runbook provider/gateway. | SRE | Hàng quý | Có biên bản, thời gian phát hiện/mitigation và follow-up. |

## Ghi chú dùng AI

**Công cụ sử dụng:** ChatGPT (GPT-6).

AI được sử dụng như một công cụ hỗ trợ trong quá trình thực hiện bài lab, cụ thể:

- Hỗ trợ giải thích các khái niệm SRE như SLI, SLO, Error Budget, Burn Rate, Multi-window Alerting và Little’s Law.
- Hỗ trợ phân tích benchmark; người thực hiện đối chiếu phép tính slot occupancy `0.12 + 31 × 0.008`, throughput lý thuyết `6 / 0.368` và xác định vùng SLO bị vi phạm từ ramp data.
- Hỗ trợ đọc fairness và alert outputs; người thực hiện đối chiếu `good_rate`, p95, status codes, `policy_sha256` và các cờ trong `alerts.json` với số liệu được cung cấp.
- Hỗ trợ đề xuất ngưỡng cảnh báo, cấu trúc runbook và nội dung postmortem; người thực hiện giữ riêng dữ kiện trong JSON với giả thuyết chưa được xác minh.
- Hỗ trợ rà soát logic retry, shed và token bucket; các đề xuất chỉ được đưa vào báo cáo sau khi đối chiếu với mã nguồn/cấu hình và kết quả chạy có sẵn.

**Vai trò của người thực hiện:**

Người thực hiện chủ động cung cấp yêu cầu, kiểm tra kết quả chạy thực tế, đối chiếu các đề xuất của AI với mã nguồn và dữ liệu đầu ra, sau đó quyết định nội dung được sử dụng trong submission.

AI chỉ hỗ trợ; người thực hiện chịu trách nhiệm về tính chính xác của mã nguồn, cấu hình, kết quả kiểm thử và báo cáo.
