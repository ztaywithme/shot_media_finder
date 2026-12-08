# shot_media_finder

Skill cho Muse. Nhận JSON của một shot trong visual plan, tìm một đoạn video thật. Không đạt thì tìm một ảnh thật. Vẫn không đạt thì báo không tìm được, kèm lý do.

Muse đọc hình và chấm điểm. Script lo phần còn lại: tìm qua SearXNG, lọc, tải bằng yt-dlp, cắt bằng ffmpeg, đo chất lượng, tính giờ và ghi kết quả. Quy trình Muse phải theo nằm trong [SKILL.md](SKILL.md).

## Cấu trúc

| Thư mục / file | Nội dung |
|---|---|
| `SKILL.md`, `skill.yaml` | Quy trình và metadata theo định dạng của Muse (SKILL.md không có frontmatter) |
| `config/engines.yml` | Địa chỉ SearXNG, danh sách engine bật/tắt, nhóm engine theo lượt, số kết quả mỗi engine, dự phòng cho engine `youtube` |
| `config/blocklist.yml` | Domain, kênh YouTube, từ khóa tiêu đề bị loại. Domain gồm bốn nhóm: kho ảnh có watermark, trang ảnh AI, sàn thương mại và rao vặt, mạng xã hội. Dạng `ten.*` chặn một tên ở mọi đuôi quốc gia (`ebay.*` chặn cả `ebay.co.uk`) |
| `config/thresholds.yml` | Ngưỡng chấm, ngưỡng độ phân giải, giới hạn thời gian, lệnh gọi ffmpeg và yt-dlp |
| `scripts/` | Các lệnh Muse chạy (`shot.py`, `search.py`, `video_*.py`, `image_*.py`, `doctor.py`, `update.py`) và thư viện `smflib/` |
| `install/` | Cài SearXNG, bật/tắt engine, bản vá DuckDuckGo, khởi động SearXNG, cài lần đầu |
| `tests/` | Bài thử không cần mạng và công cụ giả dùng cho bài thử |
| `run` | Chạy một script bằng Python của skill: `bash run shot.py begin …` |

## Đưa lên GitHub

Thư mục này là gốc của repo.

```powershell
git init -b main
```

```powershell
git add -A
```

```powershell
git commit -m "shot_media_finder: first version"
```

Sau đó thêm remote và push lên nhánh `main`. File `.gitattributes` giữ ký tự xuống dòng kiểu Linux cho mọi file.

## Cài trên một máy Muse

Gửi cho Muse (thay `<URL>` bằng địa chỉ repo):

```text
Cài skill shot_media_finder:
1. git clone <URL> ~/workspace/shotfinder-repo
2. Chạy nền: bash ~/workspace/shotfinder-repo/install/bootstrap.sh
3. Khi xong, gửi lại nguyên văn báo cáo JSON của bước "doctor.py full".
Không dùng apt. Không sửa file trong ~/workspace/custom-skills/shot_media_finder.
```

`bootstrap.sh` làm bốn việc, chạy lại nhiều lần được:

1. Tạo venv tại `~/workspace/shotfinder-state/venv` và cài `requirements.txt`.
2. Cài SearXNG vào `~/workspace/searxng-test` nếu chưa có (đã có thì giữ nguyên), áp bản vá DuckDuckGo.
3. Chạy `update.py apply`: chạy bài thử, chép skill vào `~/workspace/custom-skills/shot_media_finder`, bật/tắt engine theo `config/engines.yml`, kiểm tra nhanh.
4. Chạy `doctor.py full`: đối chiếu registry của SearXNG, truy vấn thử từng nhóm engine của ảnh và video, xem ai ký chứng chỉ TLS trên mạng của máy, thử YouTube (metadata, storyboard, tải đoạn 5 giây), đo thời gian thật.

Trong báo cáo, `problems` phải rỗng và `lanes` phải là `true` cho cả `image` và `video`. Khi YouTube không dùng được, `problems` nói rõ lỗi nằm ở đâu:

- Chứng chỉ TLS không được tin. Mục `tls.hosts` cho biết kho chứng chỉ nào tin (`system` là kho của máy, `certifi` là danh sách đi kèm Python) và ai ký chứng chỉ (`issuer`).
- YouTube chặn IP của máy (bot check hoặc HTTP 429).
- Đọc được metadata nhưng không tải được đoạn video.

## Giao một shot

```text
Dùng skill shot_media_finder (đọc ~/workspace/custom-skills/shot_media_finder/SKILL.md) để tìm media cho shot trong file <đường dẫn JSON>. Cuối cùng in nguyên văn JSON kết quả.
```

### Giao theo số thứ tự: "Tìm shot x"

Gửi kèm file plan và dán quy định dưới đây một lần ở đầu phiên. Sau đó mỗi tin nhắn chỉ cần "Tìm shot 12" (3 media), hoặc "Tìm shot 12, 1 media".

```text
Quy định cho cả phiên này. File plan.json tôi gửi kèm là visual plan; dùng skill shot_media_finder (đọc ~/workspace/custom-skills/shot_media_finder/SKILL.md).

Khi tôi viết "Tìm shot x" hoặc "Tìm shot x, n media" (x là số thứ tự của shot trong plan, đếm từ 1 theo thứ tự trong file; n là số media tối thiểu cần trả về, không nói thì là 3, mặc định của skill):
1. Chạy đúng "Flow for one shot" của SKILL.md cho shot đó, mở shot bằng:
   bash run shot.py begin --plan <đường dẫn file plan.json đã gửi kèm> --shot-no x
   Chỉ khi tôi nêu n thì thêm --min-media n vào lệnh đó.
   Mỗi lần một shot. Không sửa file của skill, không tự đếm shot trong file.
2. Dừng theo đúng skill: khi một lệnh trả "stop_lane": true (đã đủ số media) thì chạy "shot.py finish"; khi hết giờ thì cũng chạy "shot.py finish" và trả những gì đã có. Không hạ điểm chấm để cho đủ số lượng.
3. Câu trả lời của bạn chỉ gồm đúng một khối json: nguyên văn mục "answer" mà "shot.py finish" in ra (hoặc mục "answer" của "shot.py begin" nếu shot đã làm xong từ trước). Không thêm lời dẫn, không gõ lại URL, thời gian hay điểm.
4. Nếu một lệnh trả lỗi mà bạn không làm tiếp được theo SKILL.md, trả một khối json: {"shot_no": x, "found": false, "status": "error", "error": "<nguyên văn mục error và hint của lệnh>"}.
Tôi viết "Tìm lại shot x" thì thêm --force vào lệnh begin để tìm lại từ đầu.
```

Mục `answer`:

```json
{"shot_no": 12, "shot_id": "…", "found": true, "status": "video", "wanted": 3, "count": 2, "complete": false, "stopped_by": "time_limit", "media": [{"kind": "video", "…": "…"}, {"kind": "image", "…": "…"}]}
```

- `media` luôn là danh sách, cái tốt nhất đứng đầu, video trước ảnh, nhiều nhất `wanted` phần tử. Mỗi phần tử có `source_url` (địa chỉ gốc) và `file` (file trên máy Muse); video có thêm `in_s` và `out_s`.
- `complete` là `true` khi đủ số lượng. `stopped_by` cho biết vì sao dừng: `enough` (đủ), `time_limit` (hết giờ), `exhausted` (đã tìm hết các lượt và không còn ứng viên video nào chưa đọc hay chưa bị loại theo tiêu đề), `blocked` hoặc `incomplete`.
- Không tìm được gì: `found` là `false`, `count` là 0, `media` là `[]`, có thêm `reason`.
- `youtube` có mặt khi shot có hỏi YouTube, để thấy tài khoản được dùng nhiều hay ít:

  ```json
  {"calls": 9, "without_login": 8, "with_login": 1, "through_proxy": 0, "not_answered": 0, "bot_checks": 2}
  ```

  `calls` là số lần hỏi YouTube (siêu dữ liệu của một video, một đoạn tải về, một clip: mỗi thứ tính một lần, dù phải qua mấy bước). `without_login` là số lần được trả lời không cần đăng nhập, `with_login` là số lần phải dùng cookie tài khoản, `through_proxy` là qua proxy, `not_answered` là không được trả lời. `bot_checks` là số bước bị bot check từ chối trên đường đi. Siêu dữ liệu lấy lại từ bộ nhớ đệm không tính, vì không hỏi YouTube.

### Nhiều media cho một shot

Mặc định mỗi shot trả ba media (`result.min_media: 3` trong `config/thresholds.yml`). `--min-media N` (từ 1 đến 6) yêu cầu số khác cho một shot; muốn đổi mặc định cho một máy thì đặt `result.min_media` trong `config.local.yml`.

- Shot dừng ngay khi có đủ N media đã qua chấm và cái tốt nhất đạt `scoring.early_stop_score`. Video và ảnh đếm chung; nhánh video chạy trước, chưa đủ thì nhánh ảnh bù.
- Chưa đủ mà hết giờ thì trả những gì đã có. Chưa đủ mà còn việc và còn giờ thì `shot.py finish` từ chối và nêu việc cần làm, như khi chưa tìm được gì.
- Giờ tối đa tăng theo N: các mức trong `time.limits_s` là cho một media, mỗi media vượt quá 1 thêm 50% (`time.extra_per_media`). Với mặc định ba media, giờ của mọi shot gấp đôi mức đó: shot thường chỉ có ảnh 360 giây, cả hai nhánh 960 giây, hero cả hai nhánh 1440 giây. Giờ đặt bằng `--time-limit` thì giữ nguyên.
- Mỗi video nguồn cho một clip. Ngưỡng chất lượng không đổi theo N.
- File của mọi media được chọn nằm trong thư mục kết quả: cái đầu là `clip.mp4` hoặc `image.jpg`, các cái sau là `clip_2.mp4`, `image_3.jpg`.
- Shot đã xong với ít media hơn số đang yêu cầu thì `begin` tự mở lại ở chỗ nó dừng: media đã tìm được giữ nguyên, giờ tối đa nâng lên mức của số media mới. Các shot đã làm xong khi mặc định còn là một media cũng thuộc trường hợp này. Shot đã tìm hết các lượt mà không ra gì thì không mở lại; muốn tìm lại từ đầu dùng `--force`.

Mức kiểm chứng: ngoài bài thử ngoại tuyến, đã chạy một shot ảnh thật với N = 2 trên máy Windows (shot S. 1739, archive.org thật): sau media đầu `finish` từ chối vì mới có 1 trên 2, sau media thứ hai các lệnh báo `stop_lane: true`, kết quả có 2 media và 2 file, dùng 82 trên 570 giây. Nhánh video với N lớn hơn 1 chưa chạy thật, và chưa chạy lần nào trên Muse.

Số thứ tự đếm mọi shot của plan theo thứ tự trong file (beat, rồi unit, rồi shot), bắt đầu từ 1. `shot.py plan --plan <file> --all` in số `no` của từng shot.

File đầu vào là một shot như trong `vs_sequence_plan.json`, hoặc dạng bọc:

```json
{ "shot": { "shot_id": "…" }, "unit_context": { "must_avoid": [], "must_preserve": [] }, "exclude_media": [], "time_limit_s": 480 }
```

Nếu đưa cả plan, Muse dùng `shot.py plan --plan <file>` để lấy shot kế tiếp (shot `hero` trước) và làm từng shot một.

Kết quả nằm ở `~/workspace/shotfinder-out/<shot_id>/result.json`, cùng thư mục với `clip.mp4` hoặc file ảnh.

## Plan mới dùng lại mã shot

Skill lưu trạng thái và kết quả của một shot theo mã shot. Một plan viết lại có thể dùng lại mã của plan trước cho một shot khác: plan ngày 04/12/2026 giữ 133 trong 201 mã của plan ngày 28/11/2026, và cả 133 đều khác chủ thể, ý tưởng shot và gợi ý tìm. Trước bản này, `shot.py begin` trả `cached: true` kèm kết quả của shot cũ, và `shot.py plan` đếm shot đó là đã xong.

### Thế nào là shot khác

Skill so shot trong plan với shot mà trạng thái đang lưu được làm ra cho nó, theo chín trường nói phải tìm gì và ảnh hay clip phải cho thấy gì: `subject`, `shot_idea`, `search_hints`, `allowed_sources`, `hard_constraints`, `must_show`, `doc_query`, `doc_quote` và các vế của `compare` (chủ thể và gợi ý tìm của từng vế).

- Khoảng trắng thừa, thứ tự của `allowed_sources` và trường rỗng không tính.
- Lời dẫn, độ dài, `tier`, `soft_prefs` và các trường khác đổi thì shot vẫn là shot đó, kết quả được giữ.
- Shot mở bằng `--given` mà không có plan thì không so: shot đó chỉ là những gì prompt nói.
- Trạng thái do bản cũ hơn ghi không lưu `compare`, nên trường này không được so với các trạng thái đó.

### Khi shot đã khác

| Lệnh | Việc xảy ra |
|---|---|
| `shot.py begin` | Không trả kết quả cũ. Cất `state.json`, `result.json` và thư mục kết quả của shot cũ (nằm trong `out/`) vào `<state>/shots_earlier/<mã>@<ngày-giờ>/`, xoá file làm việc của shot cũ (sheet, thumbnail, file tải về), rồi mở shot như chưa làm |
| `shot.py begin --force` | Cũng cất chứ không xoá. `--force` trên cùng một shot vẫn xoá như trước |
| `shot.py plan` | Đếm shot đó là chưa làm: `changed: true` ở dòng của shot, tổng số ở `changed` |

Câu trả lời của `begin` có mục `shot_changed`:

- `fields`: các trường khác nhau.
- `earlier`: shot cũ đã kết thúc thế nào (`video`, `image`, `not_found`), hoặc `open` nếu còn mở dở.
- `kept_in`: thư mục đang giữ kết quả cũ.

Hai điều đi kèm:

- Media mà shot cũ đã chọn không còn được tính là "đã dùng ở shot khác của plan".
- Khi một shot khác đang được làm (`busy`) thì không có gì bị dời.

### Giới hạn

- Shot chỉ đổi độ dài (`dur`) thì không bị tìm lại, kể cả khi clip cũ ngắn hơn độ dài mới.
- Thư mục `shots_earlier` không tự dọn. Muốn lấy lại chỗ thì xoá tay.
- Trên Muse (08/12/2026, commit `b3edcd7`) `shot.py plan` với plan mới báo 279 shot, 18 đã xong, 30 `changed`. Shot `b001_u01_s03` được mở lại với `shot_changed` (5 trường khác, shot cũ kết thúc bằng một clip), và thư mục cất giữ có đủ `state.json`, `result.json` và `out` với clip, hai ảnh và `result.json` cũ.

## Prompt mang sẵn danh sách ứng viên

Có prompt không nhờ tìm video mà liệt kê sẵn video cần xem cho một shot. Nó có một dòng `CANDIDATES:`, mỗi video một dòng kèm link, và thường có thêm đoạn cần xem (`range: 02:00–02:20 first, then 00:10–00:25`, `range: full`), danh sách dự bị (`RESERVE`), các luật loại `H1.`, `H2.`…, các mục chấm điểm `S1.`, `S2.`…, ngưỡng dừng (`≥ 8/12`) và một mẫu JSON đầu ra riêng. Với shot như vậy skill không tìm kiếm gì: nó chỉ xem các video của prompt (`scripts/smflib/given.py`).

### Giao cho Muse

Tải file prompt lên máy Muse, hoặc dán prompt vào tin nhắn, kèm một dòng:

```text
Dùng skill shot_media_finder (đọc ~/workspace/custom-skills/shot_media_finder/SKILL.md, mục "A request that brings its own candidates") cho prompt dưới đây. Lưu nguyên văn prompt vào một file rồi mở shot bằng --given. Cuối cùng in nguyên văn mục "answer" của "shot.py finish".
```

Lệnh mở shot:

```text
bash run shot.py begin --plan <plan.json> --given <file prompt>
```

Mã shot được đọc từ prompt. Không có plan trên máy thì bỏ `--plan`: câu dẫn, ý cảnh và số giây ghi trong prompt được dùng làm shot, với `truth_class` là `representative` nếu prompt không nêu. Khi đó skill không biết các shot khác của plan đã lấy đoạn nào.

### Skill đọc gì từ prompt

| Trong prompt | Skill làm |
|---|---|
| Các dòng có link sau dòng `CANDIDATES` cuối cùng | Thành ứng viên, theo đúng thứ tự; phần `RESERVE` xếp cuối. Bảng link đứng trước prompt trong cùng file bị bỏ qua. |
| `range: a–b`, mỗi đoạn dài tới 45 giây | Xem thẳng khung hình từng giây (`video_fine.py --window`), không qua tấm coarse. |
| `range: full`, không ghi đoạn, hoặc đoạn dài hơn 45 giây | Tấm coarse trước, như nhánh video thường. |
| `skip a–b` | Ghi lại cho Muse biết (`leave_out`). |
| `H1.` … | Muse phải trả lời từng luật khi chấm (`--rules H1=y,H2=n,…`). Thiếu một luật thì lệnh bị từ chối; một luật `n` thì take bị loại (`hard:RULE_H2`). |
| `S1.` … (`score 0–2 each`) | Chấm điểm từng mục. Tổng điểm quyết định việc dừng và thứ hạng, không quyết định nhận hay loại. |
| `STOP … ≥ 8/12 with S1 ≥ 1` | Ngưỡng dừng của shot, thay cho `scoring.early_stop_score`. "S5 not violated" được hiểu là S5 ≥ 1. |
| `at most ONE media` | Một media (mặc định của skill là ba). |

Link không dùng được thì không thành ứng viên và được ghi ở `not_taken` kèm lý do: host mà các bước video không đọc được (`host_not_allowed`), video dọc (`vertical_short`), một video ghi hai lần (`named_twice`). Prompt chỉ có danh sách link, không có luật H và S, thì được chấm và dừng như shot thường.

### Skill vẫn giữ

- Sàn điểm: sàn theo `truth_class` và `scoring.min_total` (0,65). Take qua hết các luật H mà dưới sàn vẫn bị loại.
- Chỉ khung hình được tính. Ghi chú của prompt về một video (tiêu đề, lời nói trong video, giây bắt đầu một cảnh) chỉ cho biết nhìn vào đâu trước.
- Một video phục vụ tối đa hai shot của plan và các đoạn không chồng nhau, khi shot được mở kèm `--plan`.
- `search.py` bị từ chối cho shot này. Nhánh ảnh không chạy dù plan cho phép nguồn ảnh; kết quả ghi `lanes.image: not_allowed`.

### Thời gian

Mỗi ứng viên được 90 giây (`time.given.per_candidate_s`). Giới hạn của shot ít nhất bằng giới hạn video của hạng shot (300 hoặc 420 giây) và nhiều nhất 1800 giây (`time.given.limit_max_s`). Con số 90 giây là ước tính từ chi phí các bước trong config, chưa đo trên Muse.

### Kết quả

`answer` như mọi shot, thêm mục `given`:

```json
{"from": "muse_prompt.md", "candidates": 11, "stopped": "bar_reached", "bar": "8/12",
 "chosen": {"no": "2", "url": "…", "in": "0:16.0", "out": "0:22.5", "duration_s": 6.5, "hard": {"H1": true}, "soft": {"S1": 2}, "score": 9, "score_of": 12, "reaches_bar": true, "what_is_visible": "…"},
 "reviewed": [{"no": "1", "url": "…", "range_read": "the whole video (coarse sheet)", "verdict": "fail", "reason": "hard:RULE_H1", "what_is_visible": "…"}],
 "not_taken": [{"no": "5", "url": "…", "why": "vertical_short"}]}
```

`stopped` là `bar_reached` (một take được nhận đạt ngưỡng của prompt), `list_done` (đã xem hết danh sách), `time_limit`, `blocked` hoặc `incomplete`. Xem hết danh sách mà không take nào được nhận thì `status` là `not_found` và `reason` là `exhausted`.

### Hai điều đã chốt (07/12/2026)

- Cả danh sách trượt thì skill dừng và báo `not_found`, không tự tìm tiếp. Muốn tìm bằng search của skill thì mở lại shot không có `--given`, thêm `--force`.
- Đầu ra là `answer` của skill cộng mục `given`, không phải mẫu JSON của prompt.

### Đã kiểm và chưa kiểm

- Bộ đọc prompt đã chạy trên 5 prompt thật của 5 shot trong plan: đọc đủ 67 ứng viên, các dự bị, các đoạn, các luật H và S, ngưỡng 8/12 và điều kiện kèm theo của từng prompt. Các prompt đó không nằm trong repo; bài thử dùng một prompt viết riêng cùng dạng.
- Cả luồng (mở shot, xem theo đoạn, chấm theo luật, dừng theo ngưỡng, ghi kết quả) mới chạy với yt-dlp và ffmpeg giả trong bài thử. Chưa chạy trên Muse.
- Khi một take được nhận còn dưới ngưỡng, các lệnh chỉ sang ứng viên kế tiếp, nhưng `shot.py finish` không bị chặn, giống mốc 0,80 của shot thường.
- Mỗi ứng viên tốn 2 đến 3 lượt gọi YouTube. Danh sách 20 ứng viên có thể tới 40–60 lượt trong một shot; chưa biết IP dùng chung của Muse chịu được mức đó không.

## Cập nhật

Sửa file, commit, push lên `main`. Trên máy Muse:

- `bash run update.py check` liệt kê file đã đổi, không thay đổi gì.
- `bash run update.py apply` chạy bài thử của bản mới trong thư mục tạm, rồi mới thay file. Nếu bài thử lỗi, bản cũ tiếp tục chạy.

Muốn Muse tự kiểm tra hằng ngày:

```text
Mỗi ngày một lần, trong ~/workspace/custom-skills/shot_media_finder chạy "bash run update.py check". Nếu up_to_date là false và không có shot nào đang làm thì chạy "bash run update.py apply" rồi báo kết quả. Không có thay đổi thì không cần báo.
```

`SKILL.md` bị sửa ngay trên máy Muse được lưu vào `~/workspace/shotfinder-state/local_edits/` trước khi bản từ GitHub ghi đè.

## Tùy chỉnh trên từng máy

Các file sau nằm trong `~/workspace/shotfinder-state/`, không bao giờ nằm trong repo:

| File | Tác dụng |
|---|---|
| `config.local.yml` | Ghi đè bất kỳ khóa nào của `config/*.yml`, ví dụ giới hạn thời gian, đường dẫn ffmpeg, hoặc `ytdlp.ca_certs` (`system` / `certifi`) khi muốn ép yt-dlp dùng một kho chứng chỉ |
| `proxies.txt` | Mỗi dòng một proxy (`socks5://user:pass@host:port`). Chỉ dùng cho yt-dlp khi YouTube từ chối địa chỉ của máy; được dò trước khi dùng (xem mục Proxy bên dưới) |
| `youtube_cookies/*.txt` | Cookie YouTube dạng Netscape, mỗi tài khoản một file, dùng luân phiên khi YouTube từ chối máy (xem mục bên dưới). File `cookies.txt` đơn lẻ của bản cũ vẫn được tính là một cookie |
| `serpapi_key.txt` | Key của serpapi.com, mỗi dòng một key (một hoặc nhiều). Dùng làm dự phòng khi engine `youtube` của SearXNG không cho kết quả và để hỏi Google Images ở làn ảnh (xem các mục bên dưới) |

## Khi YouTube chặn IP của máy

YouTube có thể đòi đăng nhập để xác nhận không phải bot ("Sign in to confirm you're not a bot"). Skill xử lý theo thứ tự:

1. Hỏi bằng các player client mặc định của yt-dlp.
2. Nếu bị bot check, hỏi lại bằng từng client trong `ytdlp.fallback_clients` (hiện là `web_embedded`). Client nào được trả lời thì máy đó nhớ và hỏi nó trước ở các lần sau.
3. Nếu không client nào được trả lời và máy có cookie tài khoản, hỏi lại bằng một cookie (xem "Cookie tài khoản" bên dưới).
4. Nếu vẫn bị từ chối, YouTube được coi là bị chặn trong 5 phút; shot chuyển sang nguồn video khác rồi sang nhánh ảnh.

Client `web_embedded` không đọc được video mà chủ kênh tắt quyền nhúng. Video đó bị loại như một ứng viên lỗi, không tính là YouTube chặn.

Một client cũng có thể bị sập ngay trong yt-dlp ("An extractor error has occurred"). Lỗi đó không nói gì về video, nên skill hỏi tiếp client kế tiếp, như sau một lần bot check. Nếu client kế tiếp trả lời thì máy nhớ client đó. Nếu các client còn lại bị bot check thì coi là YouTube chặn. Nếu mọi client đều sập thì đó là lỗi của yt-dlp, không tính là chặn và không có thời gian chờ.

Trường hợp này xảy ra trên Muse ngày 02/12/2026 với yt-dlp 2026.11.23 (bản mới nhất lúc đó): `web_embedded` sập với `KeyError('INNERTUBE_CONTEXT')` ở mọi video. Cảnh báo của yt-dlp cho thấy nguyên nhân: YouTube trả HTTP 429 (quá nhiều yêu cầu) cho trang xem video, rồi proxy của máy ảo ngắt kết nối khi tải trang nhúng, nên client không có trang nào để đọc và sập. Cùng lúc đó các client mặc định bị bot check, có lần được trả lời rồi bị từ chối ở lần hỏi kế tiếp. Tức là YouTube đang giới hạn IP của máy ảo; đây không phải lỗi của một client.

yt-dlp chỉ cảnh báo về HTTP 429 chứ không báo lỗi, nên skill nay luôn đọc cả cảnh báo: một lần hỏi có cảnh báo 429 mà hỏng thì tính là bị từ chối, và báo cáo trích dòng 429 thay cho lỗi sập đi sau nó. Cảnh báo về bot check đứng cạnh một lỗi về chính video (ví dụ video riêng tư) thì không tính là bị từ chối.

Khi YouTube giới hạn IP như vậy, skill không sửa được gì: nó coi YouTube là bị chặn, chuyển sang nguồn video khác rồi sang nhánh ảnh. Muốn dùng lại YouTube từ máy đó thì chờ giới hạn hết, hoặc đặt cookie tài khoản hay proxy như ở cuối mục này.

Mục `youtube` của báo cáo `doctor.py full` cho biết:

- `attempts`: từng lần hỏi và kết quả, ví dụ `direct web_embedded: client_error`, `direct: bot_check`, `direct cookie 2: ok`. Cookie được gọi theo số thứ tự trong bộ, không bao giờ theo tên file.
- `player`: phiên bản player đang được nói trước cho yt-dlp (xem "Phiên bản player").
- `cookies`: số cookie đang có (`files`), dùng được (`usable`), đang nghỉ (`resting`), đã bị loại (`retired`), và cookie có đang được hỏi trước không (`asked_first`).
- `client`: client máy này đang dùng.
- `other_clients`: chỉ có khi không client đã cấu hình nào đọc được YouTube (bị từ chối hoặc bị sập). Doctor thử thêm tối đa 5 client khác và dừng ở client đầu tiên trả lời.
- `learned_client`: client doctor vừa tìm được. Máy nhớ nó trong `yt_client.json` và dùng ngay từ đó, không cần sửa cấu hình. Muốn giữ nó sau khi thư mục state bị xóa thì thêm tên vào `ytdlp.fallback_clients` trong `config.local.yml`.
- `section_attempts` và `section_errors`: chỉ có khi bước tải thử một đoạn 5 giây hỏng. Cho biết từng client đã được hỏi và nguyên văn câu trả lời của nó. Một client có thể đọc được siêu dữ liệu mà vẫn bị từ chối khi tải.

Khi một tuyến bị tính là chặn, lỗi được báo là câu trả lời của lần bot check, không phải lỗi của client hỏi sau cùng.

Khi siêu dữ liệu đọc được mà không tải được gì, chạy `doctor.py video --url URL`. Ngoài danh sách định dạng và lần tải thử ở từng độ phân giải, mục `routes` thử riêng từng cách tải bằng client máy đang dùng: cắt đoạn từ định dạng HTTPS, cắt đoạn từ định dạng HLS, và tải cả file nhỏ nhất bằng bộ tải của yt-dlp. Mỗi dòng cho biết có ra file không, mất bao lâu, yt-dlp chọn định dạng nào, và nguyên văn lỗi. Lệnh này bỏ qua và xóa thời gian chờ của YouTube.

### Cookie tài khoản

Đặt mỗi tài khoản một file cookie dạng Netscape vào `~/workspace/shotfinder-state/youtube_cookies/`, tên file kết thúc bằng `.txt`. Cách dùng theo đúng các quy tắc của crew_v2 (`scripts/visual_stock/yt_cookies.py`), khác một điểm: crew_v2 dùng cookie cho mọi lệnh, còn skill chỉ dùng sau khi bị từ chối.

- **Khi nào dùng:** chỉ khi không client nào được trả lời mà không cần đăng nhập. Sau một lần hỏi bằng cookie thành công, cookie được hỏi trước trong 30 phút (`ytdlp.cookies.prefer_s`), rồi skill thử lại đường không đăng nhập.
- **Luân phiên:** mỗi lệnh lấy cookie kế tiếp. yt-dlp nhận một bản sao riêng và xóa nó khi xong; file bạn đặt vào không bị ghi đè.
- **Cookie hỏng:** file không đúng định dạng, không có đăng nhập YouTube, đã hết hạn, hoặc yt-dlp báo cookie hết hiệu lực hay tài khoản bị khóa. File được đổi tên thêm `-error`, lý do ghi vào `youtube_cookies/_errors.log`, và lệnh đó hỏi tiếp cookie kế (tối đa 3). Thay file mới vào là skill tự nhận.
- **Bị bot check khi đang dùng cookie:** đó là do IP, không phải do tài khoản. Cookie nghỉ 30 phút (`ytdlp.cookies.rest_s`), không bị đổi tên, và lệnh đó không thử tài khoản khác.
- **Có đăng nhập mà không có định dạng nào:** không tính là lỗi của cookie; cookie không được hỏi trước nữa.
- **Client khi có đăng nhập:** lệnh mang cookie dùng bộ client của chính yt-dlp, trừ `web_embedded` (`ytdlp.cookies.player_client: "default,-web_embedded"`). Khi có đăng nhập, yt-dlp tự thêm `web_embedded`; client đó cần tải trang nhúng của video, và trên máy không tải được trang đó thì yt-dlp 2026.11.23 sập, kéo cả lệnh sập theo.
- Giá trị cookie không bao giờ được ghi ra log hay báo cáo. Tắt hẳn: `ytdlp.cookies.enabled: false` trong `config.local.yml`.

Lưu ý khi tạo cookie:

- Dùng tài khoản phụ, và dùng tài khoản riêng cho máy này. Một tài khoản dùng từ hai mạng dễ bị YouTube vô hiệu cookie, và đăng nhập tự động từ IP của trung tâm dữ liệu có thể làm tài khoản bị khóa.
- Xuất cookie từ một cửa sổ ẩn danh rồi đóng cửa sổ đó mà không đăng xuất. Nếu tiếp tục dùng phiên đó trong trình duyệt, YouTube sẽ đổi cookie và file đã xuất mất hiệu lực.
- Ai quản lý máy ảo cũng đọc được các file này.

Trên Muse (commit `8d406a5`, 02/12/2026) cookie có tác dụng nhưng không ổn định. Trong một lần chạy `doctor.py full`, ba lần hỏi bằng ba cookie khác nhau cho ba kết quả: một lần được trả lời đầy đủ (định dạng tới 2160p), một lần yt-dlp sập (`expected string or bytes-like object, got 'NoneType'`), một lần YouTube trả "The page needs to be reloaded". Lần được trả lời là lần đọc siêu dữ liệu; lần tải đoạn 5 giây ngay sau đó thì hỏng. Không đăng nhập, client `tv_simply` được trả lời một lần (chỉ tới 360p) rồi bị bot check ở lần hỏi kế tiếp. Tức là IP của máy ảo vẫn bị YouTube từ chối phần lớn thời gian, có cookie hay không.

Ở lần chạy doctor kế tiếp cùng ngày (vẫn commit `8d406a5`), cookie đi trọn đường: đọc được siêu dữ liệu tới 2160p và tải được đoạn 5 giây ở 480p, `lanes.video` là `true`. Tức là kết quả thay đổi theo từng lần chạy.

Lần chạy ở commit `d2333d1` cho thấy thêm một nguyên nhân: yt-dlp không tải được trang xem video, vì proxy của máy ảo ngắt kết nối (trước đó là YouTube trả HTTP 429 cho trang này). Thử trên máy Windows với IP không bị từ chối: khi bỏ qua trang đó, lệnh không đăng nhập bị "Sign in to confirm you're not a bot", còn lệnh có đăng nhập vẫn được trả lời đầy đủ (25 định dạng, tới 2160p). Tức là trên Muse, bot check ở các client không đăng nhập ít nhất một phần là hệ quả của việc không tải được trang này. Vì vậy khi trang không tải được, lệnh mang cookie nay bỏ hẳn trang đó (`player_skip=webpage`) trong 30 phút; lệnh không đăng nhập thì vẫn phải hỏi trang. Trong 30 phút đó lệnh mang cookie cũng được hỏi trước các client không đăng nhập, và `doctor.py full` không thử thêm năm client không đăng nhập khác (`other_clients_not_tried`), vì chúng sẽ bị từ chối như nhau. Số lần yt-dlp tự thử lại một trang hỏng giảm từ 3 xuống 1.

Ba điều chỉnh rút ra từ lần chạy đầu:

- "The page needs to be reloaded" không phải câu trả lời về video: tuyến đó vẫn bị tính là không đọc được YouTube. Lúc đầu cookie đang dùng bị cho nghỉ 30 phút; nay không còn, vì nguyên nhân không nằm ở tài khoản (xem "Phiên bản player" bên dưới).
- Client được nhớ vì từng được trả lời, nếu nay bị bot check thì không còn được hỏi trước.
- Doctor bỏ qua client chỉ đưa hình nhỏ hơn mức skill đọc frame (`video.fine_height`), và mục `errors` giữ thêm các cảnh báo của yt-dlp về những client khác trong cùng lệnh.

File cookie phải được xuất khi đang ở một trang của `youtube.com`. File xuất từ một trang của `google.com` không có đăng nhập YouTube; skill sẽ đổi tên nó thêm `-error` ngay lần đầu định dùng.

### Phiên bản player

Lần chạy ở commit `9554f78` trên Muse cho thấy gốc của hai lỗi lặp lại ở lệnh có cookie (`expected string or bytes-like object, got 'NoneType'` và "The page needs to be reloaded").

yt-dlp cần file player JS của YouTube cho hai việc: gửi "signature timestamp" trong mỗi yêu cầu, và giải mã địa chỉ các định dạng. Nó biết file nào đang dùng nhờ đọc trang xem video, hoặc trang `youtube.com/iframe_api`. Trên Muse cả hai trang đều không tải được, trong khi API của player vẫn trả lời. Khi đó:

- yt-dlp 2026.11.23 không có địa chỉ file player, và sập khi xử lý định dạng (lỗi `NoneType` ở trên);
- hoặc yêu cầu đi mà không có signature timestamp, và YouTube trả "The page needs to be reloaded".

Đã tái hiện trên máy Windows với IP không bị từ chối, bằng cách chặn riêng các trang đó trong yt-dlp: kết quả trùng với báo cáo của Muse ở cả ba lần hỏi (`direct: bot_check` kèm đúng hai cảnh báo, `direct web_embedded: client_error`, `direct cookie 1: reload_page`). Tức là các triệu chứng trên Muse không cần đến việc YouTube từ chối IP; chỉ cần các trang HTML của YouTube không tải được là đủ.

Cách xử lý: skill tự nói cho yt-dlp biết phiên bản player (tham số `player_js_version=STS@ID` của yt-dlp), để nó khỏi phải hỏi trang nào.

- **Lấy từ đâu:** `ytdlp.player.pin` trong `config/thresholds.yml` (đi kèm skill, đọc từ YouTube ngày ghi ở `pin_date`), hoặc bản máy tự học được và lưu ở `yt_player.json` trong thư mục state. Bản nào mới hơn thì dùng.
- **Khi nào dùng:** khi trang xem video không tải được, mọi lệnh trên IP của máy đều kèm phiên bản player. Khi trang tải được thì để yt-dlp tự lo. Nếu một lệnh có cookie vẫn hỏng vì thiếu player, nó được hỏi lại một lần bằng chính cookie đó, có kèm phiên bản player.
- **Khi phiên bản bị cũ:** YouTube bỏ player cũ sau một thời gian (không công bố bao lâu; một player 16 tháng tuổi bị trả "The page needs to be reloaded"). Gặp câu đó ở lệnh đã kèm phiên bản, skill hỏi YouTube phiên bản hiện hành (hai yêu cầu không đăng nhập: `iframe_api` và file player) rồi hỏi lại một lần. Nếu máy không hỏi được thì cần cập nhật skill để có `pin` mới.
- **Trong báo cáo:** `attempts` có thêm hai kết quả `no_player` (yt-dlp sập vì thiếu player) và `reload_page`; lần hỏi lại ghi là `direct cookie 1, player named`. Cookie không bị cho nghỉ vì hai kết quả này.
- **Giới hạn:** yt-dlp vẫn phải tải chính file player (khoảng 2,6 MB) ở mỗi lệnh. Nếu máy không tải được file đó thì không lệnh nào đọc được định dạng.

`doctor.py full` có thêm mục `youtube_pages`: thử tải bằng HTTP thường, không đăng nhập, ba thứ là trang xem video (`watch_page`), `iframe_api` và file player (`player_script`), mỗi thứ kèm kết quả, số byte và thời gian. Mục `player` cho biết phiên bản đang dùng, nguồn (`shipped` là bản đi kèm skill, `learned` là bản máy tự học) và tuổi tính bằng ngày.

Đã kiểm chứng trên Muse (commit `81c8c33`, 02/12/2026): lệnh có cookie kèm phiên bản player được trả lời ngay lần đầu (`direct cookie 2: ok`), định dạng tới 2160p, có storyboard, tải được đoạn 5 giây ở 854×480, bốn bước ffmpeg đều chạy; `doctor.py full` không còn lỗi nào và `lanes.video` là `true`. Muse tải được file player (2,6 MB trong 1,6 giây) và tự học được phiên bản hiện hành. Đó là một video thử của doctor; chưa có shot thật nào chạy lại.

Trên máy Windows thì chưa đi được trọn đường có đăng nhập: với các trang bị chặn giả lập và có kèm phiên bản player, yt-dlp qua được bước player, nhưng YouTube trả "Sign in to confirm you're not a bot" cho client `tv_samsung` của cookie thử, và client `web` chỉ nhận định dạng SABR mà yt-dlp không tải được. Cùng cookie đó, cùng dạng lệnh, buổi sáng cùng ngày được trả lời đầy đủ. Phần không đăng nhập thì đã kiểm chứng: kèm phiên bản player, client `tv_samsung` trả 25 định dạng tới 2160p.

#### Vì sao yt-dlp không tải được trang mà HTTP thường tải được

Lần chạy trên Muse ở commit `81c8c33` cho thấy một điểm lạ: HTTP thường tải được trang xem video (1,4 MB trong 1,3 giây), nhưng ngay sau đó yt-dlp vẫn không tải được trang và hai lần hỏi không đăng nhập đều bị bot check. Tức là trang không bị chặn với mọi chương trình. Nếu tìm ra chỗ khác nhau và chỉnh được, YouTube có thể chạy trên Muse mà không cần cookie.

Vì vậy mục `youtube_pages` có thêm `through_ytdlp`: trang xem video được hỏi bằng chính bộ mạng của yt-dlp (`scripts/smflib/ytpages.py`), không đăng nhập, mỗi dạng một yêu cầu. Dạng đầu là `as_ytdlp`, đúng như yt-dlp gửi. Nếu dạng đó được trả lời thì dừng.

Bản đầu của bước này (commit `f521010`) hỏi thêm năm dạng: qua bộ `urllib` của yt-dlp, bỏ hai tham số yt-dlp thêm vào địa chỉ, chỉ hai header thường, bỏ cookie đồng ý, và hỏi lại dạng đầu. Lần chạy trên Muse ở commit `0b3fec3` cho kết quả rõ: cả năm yêu cầu mang bộ header mặc định của yt-dlp đều bị ngắt kết nối, còn dạng chỉ có hai header thường (`User-Agent`, `Accept: */*`) được trả lời, nằm giữa chuỗi. HTTP thường ngay trước đó cũng được trả lời. Vậy bộ `requests`, hai tham số địa chỉ và cookie đồng ý không phải nguyên nhân; nguyên nhân nằm trong bốn header mặc định của yt-dlp. Gộp ba lần chạy trên Muse, yêu cầu mang bộ header đó chỉ được trả lời 1 trên khoảng 10 lần, yêu cầu hai header thường được trả lời 4 trên 4.

Từ đó các dạng được viết lại để tách từng header. yt-dlp gửi bốn header mặc định: `User-Agent` (kiểu Chrome, chọn ngẫu nhiên mỗi lần chạy), `Accept` cho HTML, `Accept-Language` và `Sec-Fetch-Mode: navigate`. Trình trợ giúp `scripts/smflib/ytpages.py` có 12 dạng, mỗi dạng một yêu cầu:

| Dạng | Gửi gì |
|---|---|
| `as_ytdlp` | Đúng bộ header của yt-dlp |
| `plain_headers` | Hai header thường: `User-Agent` của skill và `Accept: */*` |
| `plain_plus_<header>` (4 dạng) | Hai header thường, thêm đúng một header của yt-dlp: `sec_fetch_mode`, `accept_language`, `accept`, `user_agent` |
| `ytdlp_minus_<header>` (4 dạng) | Bộ của yt-dlp, bớt đúng một header đó |
| `plain_headers_again` | Hỏi lại dạng hai header thường, làm đối chứng ở cuối |
| `as_ytdlp_again` | Hỏi lại dạng đầu |

Sau 12 dạng là `first_hop`: cùng yêu cầu đó, một lần với bộ header của yt-dlp và một lần với hai header thường, gửi bằng `urllib` và không đi theo chuyển hướng, để thấy câu trả lời đầu tiên mà yt-dlp không báo. Mục `headers` ghi đúng các giá trị đã gửi; `http_handler` cho biết yt-dlp đi qua bộ mạng nào (`Requests` trên Muse).

#### Kết quả: không có header nào là thủ phạm duy nhất

Hai lần chạy đủ 12 dạng trên Muse, cùng ngày 03/12/2026, cho hai bức tranh khác nhau:

| Dạng | Commit `3fd3f36` (yt-dlp chọn Chrome/155) | Commit `d381bcd` (yt-dlp chọn Chrome/152) |
|---|---|---|
| Hai header thường (2 lần) | Được trả lời cả 2 | Được trả lời cả 2 |
| Thêm `Accept-Language` | Được trả lời | Được trả lời |
| Thêm `Sec-Fetch-Mode` | Được trả lời | HTTP 429 |
| Thêm `Accept` cho HTML | Được trả lời | HTTP 429 |
| Thêm `User-Agent` của yt-dlp | Bị ngắt kết nối | HTTP 429 |
| Bộ yt-dlp, thay `User-Agent` bằng của skill | Được trả lời | HTTP 429 |
| Bộ yt-dlp nguyên vẹn (2 lần), và bớt một trong ba header kia | Bị ngắt kết nối | HTTP 429 hoặc bị ngắt kết nối |

Sau lần đầu, kết luận rút ra là chỉ `User-Agent` gây ra; lần thứ hai cho thấy kết luận đó vội. Điều đứng vững qua mọi lần chạy là: **yêu cầu chỉ có hai header thường luôn được trả lời** (13 yêu cầu trong 6 lần chạy doctor), còn hễ thêm thứ làm nó giống trình duyệt thì kết quả thất thường. `first_hop` cho thấy khi hỏng, kết nối bị ngắt ngay ở yêu cầu đầu, không có chuyển hướng. Chưa biết proxy của máy ảo hay YouTube là bên từ chối.

Lệnh yt-dlp thật cũng theo đúng điều đó: mang hai header thường thì được trả lời (commit `3fd3f36`: 60 định dạng, tới 2160p); chỉ thay `User-Agent` mà giữ ba header kia thì trang bị HTTP 429 và lệnh bị bot check (commit `d381bcd`).

#### Lệnh không đăng nhập mang hai header thường

- **`ytdlp.headers`** trong `config/thresholds.yml`: `plain` (mặc định) là lệnh YouTube không đăng nhập gửi đúng hai header thường và bỏ hẳn phần còn lại của bộ mặc định; `ytdlp` là giữ bộ của yt-dlp.
- **Cách làm:** dòng lệnh của yt-dlp thay được giá trị một header (`--add-headers`) nhưng không bỏ được header. Vì vậy lệnh không đăng nhập khởi động yt-dlp qua `scripts/smflib/ytdlp_run.py`: file này sửa bảng header mặc định của yt-dlp rồi chạy đúng dòng lệnh của yt-dlp; yt-dlp không bị sửa. Nếu `tools.ytdlp` trỏ tới một chương trình riêng thay cho module Python, skill chỉ thay được `User-Agent` và `Accept`; báo cáo ghi trường hợp đó là `replaced`.
- **Lệnh có cookie giữ nguyên** bộ header của yt-dlp, vì nó đang chạy ổn và chưa được thử với bộ khác. Vì với bộ đó trang xem video hiếm khi về, lệnh có cookie bỏ qua trang và nêu sẵn phiên bản player ngay từ lần hỏi đầu (xem "Phiên bản player"). Trước đây nó chỉ làm vậy sau khi đã thấy trang hỏng; ở lần hỏi đầu YouTube trả "The page needs to be reloaded" rồi lần hỏi lại mới được trả lời, tức mỗi lần như vậy tài khoản gửi đi một yêu cầu bị từ chối (Muse, commit `d381bcd`). Cách hỏi mới chính là dạng đã được trả lời trên Muse ở mọi lần chạy có dùng nó. Khi `ytdlp.headers` là `ytdlp` thì lệnh có cookie vẫn như cũ.
- **Thứ tự:** hỏi không đăng nhập trước; cookie chỉ được hỏi khi lần đó hỏng. Sau một lần cookie được trả lời, cookie vẫn được hỏi trước trong 30 phút như cũ.
- **Tải video:** nếu một lệnh tải hỏng khi không đăng nhập, vì lý do không phải bot check hay client sập, nó được hỏi lại một lần bằng cookie trước khi lỗi đó được coi là câu trả lời về video. Trước đây lỗi tải kết thúc luôn lệnh gọi, nên cookie không bao giờ đến lượt. Nếu máy không có cookie thì vẫn như cũ.

Commit `d381bcd` từng gỡ `ytdlp_run.py` và chỉ thay `User-Agent` bằng `--add-headers`; lần chạy trên Muse ở bản đó cho thấy như vậy không đủ, nên file được đưa trở lại.

#### Các bước kiểm tra trong doctor

`doctor.py full` làm ba việc trong mục `youtube_pages`, đều không đăng nhập:

- **`watch_page`, `iframe_api`, `player_script`:** tải bằng HTTP thường, như đã mô tả ở trên.
- **`without_login`:** đúng một lệnh yt-dlp đọc siêu dữ liệu, hỏi theo cách shot hỏi lần đầu (không cookie, header theo `ytdlp.headers`, không nêu client hay phiên bản player). Lệnh chạy ngay sau khi HTTP thường tải được trang.
  - `headers` là `plain`, `replaced` hoặc `ytdlp`.
  - `answer` là `ok` (kèm số định dạng và độ cao lớn nhất), `bot_check`, `reload_page`, `no_player`, `client_error`, `timeout` hoặc `error`. `page` cho biết trong lệnh đó yt-dlp có lấy được trang không.
  - Khi `answer` là `ok`, doctor xóa những gì máy còn nhớ từ lúc các lệnh như vậy hỏng (trang không tải được, hỏi cookie trước, IP đang bị nghỉ) và ghi `memory_cleared: true`. Nhờ vậy bước thử YouTube ngay sau đó bắt đầu như một shot: không đăng nhập trước.
- **`through_ytdlp`:** hai yêu cầu qua bộ mạng của yt-dlp, `as_ytdlp` và `plain_headers`, để theo dõi xem điều `ytdlp.headers` dựa vào còn đúng không. Ghi chú chỉ xuất hiện khi hai dạng cho kết quả khác nhau. Muốn xem đủ 12 dạng và `first_hop` thì chạy tay: `bash run smflib/ytpages.py --url <địa chỉ video> --all`.

`youtube.section_attempts` nay luôn có, để thấy đoạn 5 giây được tải bằng đường nào (ví dụ `direct: ok`, hoặc `direct: error` rồi `direct cookie 2: ok`).

Trên máy Windows, với yt-dlp 2026.11.23 và bộ `requests` như trên Muse: cả 12 dạng đều được YouTube trả lời, `first_hop` là HTTP 200 với cả hai bộ header. Lệnh không đăng nhập qua `ytdlp_run.py` gửi đúng hai header thường, trả 61 định dạng tới 2160p, và tải thử phần đầu một định dạng 480p thành công.

#### Kết quả trên Muse với hai header thường

Commit `ff74145`, 03/12/2026: bước thử YouTube của doctor chạy trọn mà không dùng cookie. Siêu dữ liệu được trả lời ngay lần đầu (`attempts: ["direct: ok"]`, tới 2160p), có storyboard, và đoạn 5 giây ở 854×480 cũng tải được không đăng nhập (`section_attempts: ["direct: ok"]`); `cookies.asked_first` là `false`.

Trong cùng lượt đó, lệnh `without_login` chạy vài giây trước lại bị bot check, dù đã lấy được trang (`page: null`). Hai lệnh giống hệt nhau. Vậy bot check trên IP đó lúc có lúc không, và một lần bị từ chối không nói lên rằng IP cần đăng nhập. Tính đến lúc viết, trong 4 lệnh không đăng nhập mang hai header thường trên Muse có 3 lệnh được trả lời. Khi gặp bot check, skill hỏi client kế tiếp rồi tới cookie như đã mô tả.

Ghi chú của doctor về `without_login` vì thế được viết sau bước thử YouTube, và nói thêm lệnh của bước thử được trả lời bằng đường nào. Cũng ở lượt này, dạng `as_ytdlp` được trả lời với Chrome/155, phiên bản bị ngắt cả 7 lần ở `3fd3f36`: kết quả với bộ header của yt-dlp đổi theo thời điểm chứ không theo phiên bản.

Mục `youtube.errors` nay có cả khi lần hỏi cuối thành công, để xem được các lần hỏi trước đó đã nói gì.

Kết quả trên Muse (commit `f521010`, 02/12/2026): dạng `as_ytdlp` được trả lời ngay (HTTP 200, 1,4 MB, qua bộ `Requests`), nên năm dạng kia không được hỏi. Vài giây sau, trong lệnh yt-dlp thật, cũng yêu cầu đó nhận HTTP 429, và lần thử lại bị ngắt kết nối. Kết luận lúc đó là dạng yêu cầu của yt-dlp không phải nguyên nhân; lần chạy ở `0b3fec3` cho thấy kết luận đó sai (xem trên): giới hạn áp vào yêu cầu mang bộ header mặc định của yt-dlp, và một lần được trả lời là ngoại lệ. Cookie vẫn là đường dùng được trên Muse, vì lệnh có cookie không cần trang nào.

Để lần sau đọc ra ngay điều này:

- Mỗi dòng của `youtube.errors` có thêm `page` khi yt-dlp không lấy được trang xem video trong lần hỏi đó. Giá trị là một danh sách theo thứ tự yt-dlp báo: `http_429`, `http_<mã>`, `connection_closed` (kết nối bị ngắt), `proxy_refused` (proxy của máy từ chối), `timeout`, `other`.
- Dòng ghi chú của doctor về trang xem video nay nói yt-dlp đã báo gì. Nếu cùng yêu cầu đó vừa được trả lời khi hỏi riêng (`youtube_pages.through_ytdlp`), ghi chú nói rõ trang bị giới hạn chứ không bị chặn hẳn. Trước đây ghi chú chỉ nói "yt-dlp cannot fetch the watch page from this machine", dễ hiểu thành trang không bao giờ tải được.

### Proxy

Đặt proxy vào `~/workspace/shotfinder-state/proxies.txt`, mỗi dòng một proxy: `socks5://user:pass@host:port` hoặc `http://user:pass@host:port`. Dòng không ghi giao thức được hiểu là SOCKS5. Hai dạng mà nơi bán proxy hay giao cũng được nhận: `host:port:user:pass` và `user:pass:host:port`, có hoặc không có giao thức ở đầu. Cách dùng theo các quy tắc của crew_v2 (`scripts/visual_stock/yt_proxy.py`).

- **Khi nào dùng:** chỉ sau khi YouTube từ chối địa chỉ của chính máy, hoặc trong lúc địa chỉ đó đang ở thời gian chờ. Khi đó các bước hỏi (client mặc định, client dự phòng) được lặp lại qua proxy.
- **Dò trước khi dùng:** nối tới proxy, bắt tay bằng tên và mật khẩu của dòng đó, rồi nhờ proxy nối tới `www.youtube.com:443`. Không có gì được gửi tới YouTube. Kết quả được nhớ 10 phút.
- **Cho nghỉ:** proxy không qua phép dò, làm rớt lệnh, hoặc cũng bị YouTube từ chối thì nghỉ 30 phút; lệnh đó hỏi tiếp proxy kế, tối đa 3 proxy mỗi lệnh, xoay vòng qua danh sách.
- **Cookie không đi qua proxy:** lệnh đi qua proxy không mang đăng nhập, để mỗi tài khoản chỉ xuất hiện từ một địa chỉ. Đổi bằng `ytdlp.cookies.through_proxy: true`.
- **Tải đoạn qua proxy:** ffmpeg không dùng được proxy SOCKS, nên lệnh tải một đoạn qua proxy thường hỏng với 403. Khi đó skill tải cả video bằng bộ tải của yt-dlp rồi cắt trên máy, như vẫn làm khi tải đoạn hỏng.
- Địa chỉ, tên và mật khẩu của proxy không xuất hiện trong báo cáo hay file trạng thái. Proxy được gọi theo số dòng (`proxy 2`).

Máy chỉ ra mạng được qua proxy riêng của nó (biến `HTTPS_PROXY`, như máy Muse) thì không tự nối được tới proxy ngoài. `doctor.py full` có mục `youtube_proxies` cho biết điều đó, dò tối đa 5 dòng đầu của file:

| `how` | Ý nghĩa |
|---|---|
| `direct` | Máy nối thẳng được tới proxy; yt-dlp dùng được |
| `only_through_machine_proxy` | Nối thẳng không được, nhưng proxy của máy chịu mở đường hầm tới proxy ngoài. yt-dlp không dùng được theo cách đó; cần một bộ chuyển tiếp chạy trên máy, skill chưa có |
| `unreachable` | Không nối được bằng cách nào; `rows` cho biết từng proxy dừng ở bước nào (xem bảng dưới) |

Các bước trong `rows`:

| Bước | Ý nghĩa |
|---|---|
| `tcp` | Không mở được kết nối |
| `tunnel` | Proxy của máy từ chối mở đường hầm tới proxy ngoài |
| `handshake` | Nối được nhưng bên kia im lặng hoặc ngắt kết nối |
| `not_socks` | Nối được, nhưng thứ trả lời không phải proxy: có một lớp mạng ở giữa nhận kết nối thay |
| `auth` | Proxy từ chối tên và mật khẩu |
| `connect` | Proxy không nối được tới YouTube |

Trên máy Muse, mọi tên miền đều phân giải ra một địa chỉ giả và mọi kết nối đi ra đều được cổng mạng của máy ảo nhận rồi trả lời thay cho đích. Vì vậy ở đó "nối được" chưa có nghĩa là tới được proxy: phép dò báo `not_socks`, rồi thử tiếp qua proxy của máy. (Bài thử đầu tiên của phần này giả định một tên miền không tồn tại thì không nối được; nó hỏng trên Muse vì lý do đó và làm lệnh cập nhật lùi lại.)

Skill không tự dựng đường hầm qua proxy của máy. Proxy đó là lớp kiểm soát của bên vận hành máy ảo, nên việc này chỉ làm khi họ cho phép.

Trên Muse (commit `d2333d1`, 02/12/2026) phép dò cho `only_through_machine_proxy`: cả 5 dòng được dò đều `not_socks` khi nối thẳng; qua proxy của máy ảo thì 1 dòng đi trọn, 4 dòng quá giờ ở bước mở đường hầm. Vậy yt-dlp trên Muse không dùng được các proxy này, và skill không dựng đường hầm thay.

Đã thử với một proxy SOCKS5 giả và một proxy máy giả; client SOCKS5 của skill cho cùng kết quả với client của yt-dlp trên proxy giả đó.

Với proxy thật, từ máy Windows (02/12/2026, yt-dlp 2026.11.23): danh sách 19 proxy SOCKS5 dạng `socks5://host:port:user:pass` được đọc đúng; phép dò cho 17 proxy trả lời (mỗi cái dưới 0,2 giây) và 2 proxy ngắt kết nối ở bước bắt tay, hai cái đó được cho nghỉ. Khi địa chỉ của máy đang ở thời gian chờ, lệnh đọc siêu dữ liệu đi qua proxy được trả lời (40 định dạng, tới 2160p), và lệnh tải cả file nhỏ nhất qua proxy kế tiếp ra một file mp4 4,3 MB trong 7 giây. Danh sách proxy cũ của crew_v2 thì không trả lời bước bắt tay, với cả client của skill lẫn của yt-dlp. Chưa chạy trên Muse.

## Dự phòng cho engine `youtube`: SerpApi

Khi engine `youtube` của SearXNG không cho kết quả nào ở mọi truy vấn của lượt tìm video (không trả lời, bị tạm ngưng, trả rỗng, hoặc SearXNG không chạy), `search.py` tự gửi các truy vấn đó tới tìm kiếm của chính YouTube qua serpapi.com. Muse không phải làm gì thêm. Engine `youtube` có kết quả thì SerpApi không được gọi, kể cả khi kết quả ít.

Đặt key trên máy (một lần, key lấy ở trang quản lý key của SerpApi):

```bash
printf '%s\n' 'KEY_CỦA_BẠN' > ~/workspace/shotfinder-state/serpapi_key.txt && chmod 600 ~/workspace/shotfinder-state/serpapi_key.txt
```

Máy không có file này thì skill chạy như trước. Key không vào repo, không xuất hiện trong báo cáo, file trạng thái hay cache. SerpApi chỉ nhận key qua tham số URL, nên skill không bao giờ đưa URL của nó vào thông báo lỗi. Trên máy Muse, proxy của máy ảo đọc được lưu lượng nên thấy key; nên dùng key của gói miễn phí và đổi key khi cần.

- Mỗi lượt tìm video gửi tối đa 2 truy vấn (`video.youtube_backup.queries`), mỗi truy vấn là một lượt tính tiền; gói miễn phí có 250 lượt mỗi tháng. Kết quả được lưu 24 giờ như các truy vấn khác, kể cả kết quả rỗng, nên tìm lại một shot trong thời gian đó không tốn lượt.
- Truy vấn gửi kèm bộ lọc "chỉ video" của YouTube (`sp: EgIQAQ==`). Không có bộ lọc này, trang kết quả lẫn playlist, Shorts và kênh, và thứ hạng kém hẳn.
- Kết quả thành ứng viên của engine `serpapi`, có sẵn thời lượng và tên kênh, đi qua đúng các bộ lọc của mọi engine (blocklist, trùng, quá ngắn, quá dài, tối đa 8 ứng viên mỗi engine).
- Hết lượt hoặc key bị từ chối thì key đó bị gác lại 6 giờ (quá giới hạn giờ: 1 giờ) và key kế trong file được dùng; hết key dùng được thì skill thôi gọi cho tới khi key đầu tiên hết hạn gác. Lỗi mạng: thôi gọi 5 phút. Shot chạy tiếp với các engine còn lại. Chi tiết về nhiều key ở mục "Ảnh từ Google Images: SerpApi".
- SerpApi chỉ thay phần tìm. Tải video vẫn do yt-dlp: nếu YouTube chặn IP của máy thì phần đó vẫn bị chặn.

Báo cáo:

| Ở đâu | Nội dung |
|---|---|
| `search.py`, mục `youtube_backup` | Chỉ có khi engine `youtube` không cho kết quả. `used` (có thay được không), `why` (vì sao cần), `searches` (số lượt đã gửi), `kept` (số ứng viên giữ lại). Khi `used` là `false`: `reason` là `no_key`, `quota`, `bad_key`, `unreachable` hoặc `no_time` |
| Kết quả của shot, `search.video.youtube_backup` | Các lượt tìm đã cần đến dự phòng |
| `doctor.py preflight`, `checks.youtube_backup` | `ready`, `no key`, `off`, hoặc đang tạm ngưng và còn bao nhiêu phút |
| `doctor.py full`, mục `youtube_backup` | Số lượt còn lại của tài khoản (hỏi miễn phí) và một lượt tìm thử thật, tốn 1 lượt mỗi lần chạy. Lượt tìm thử thành công thì bỏ trạng thái tạm ngưng |

Tắt hẳn: đặt `video.youtube_backup.enabled: false` trong `config.local.yml`.

### Dự phòng cho `google videos`

Google từ chối truy vấn của SearXNG: HTTP 403 trên mọi máy từ tháng 3/2026 (bản SearXNG 2026.12.1 trên máy Windows cũng bị), và CAPTCHA trên máy Muse. `brave.videos` thì bị giới hạn tần suất trên Muse ("too many requests") dù trả lời bình thường trên máy Windows. Sau mỗi lần bị từ chối, SearXNG tạm ngưng engine (theo tài liệu của nó: 1 ngày sau CAPTCHA, 1 giờ sau "too many requests"), nên cả loạt bảy shot chạy trong 17 phút đều thấy hai engine này không trả lời. Không thiết lập nào của SearXNG gỡ được việc đó, và skill không làm gì để vượt CAPTCHA.

Thay cho `google videos`, `search.py` hỏi Google qua SerpApi, dùng chung key và hạn mức với dự phòng `youtube`:

- **Hỏi gì:** kết quả web của Google cho `<truy vấn> site:youtube.com` (`engine=google`). Không dùng `engine=google_videos` của SerpApi: đo ngày 03/12/2026 với hai truy vấn thật, 17 trên 20 link của nó là link chuyển hướng của Google, trong khi cách hỏi web cho 16 trên 19 link YouTube trực tiếp, kèm thời lượng, tên kênh và ngày đăng.
- **Khi nào:** ở các lượt ghi trong `video.google_backup.rounds`, mặc định chỉ lượt hai, và chỉ khi `google videos` chưa cho shot đó kết quả nào. Lượt hai là lúc lượt một không ra gì và Muse đã viết lại truy vấn. Tối đa 2 truy vấn mỗi lượt.
- **Hạn mức:** ước tính khoảng 84 lượt cho một plan 201 shot với mặc định; `rounds: []` (mọi lượt) tốn khoảng 146 lượt với 1 truy vấn và khoảng 292 lượt với 2 truy vấn, vượt gói miễn phí 250 lượt. Các con số giả định 40% shot có lane video phải sang lượt hai.
- **Kết quả** thành ứng viên của engine `serpapi.google`; chỉ lấy link xem video YouTube, bỏ kênh, playlist, Shorts và trang ngoài.
- **Báo cáo:** `search.py` và kết quả shot có mục `google_backup` như `youtube_backup`; `doctor.py full` có `youtube_backup.google`, tốn thêm một lượt tìm thử. Kết quả shot cũng ghi `search.video.unresponsive_reasons`, lý do gần nhất của từng engine không trả lời.

Đã thử trên máy Windows với SerpApi thật và SearXNG tại chỗ, shot 181 của plan thật: lượt một không gọi SerpApi; lượt hai gửi 2 truy vấn, nhận 11 kết quả, giữ 8 ứng viên có thời lượng và tên kênh, cả 8 đều là video Muse chưa từng có cho shot đó; key không có trong kết quả hay file trạng thái. Chưa chạy trên Muse.

Tắt: đặt `video.google_backup.enabled: false` trong `config.local.yml`.

## Ảnh từ Google Images: SerpApi

Ở làn ảnh, trong lượt tìm của nhóm engine `web`, `search.py` gửi thêm 2 truy vấn đầu của lượt tới Google Images qua serpapi.com (`engine=google_images`), cùng lúc với SearXNG. Muse không phải làm gì thêm. Kết quả thành ứng viên của engine `serpapi.images` và đi tiếp đúng các bước của mọi ảnh: bảng thumbnail, xem, tải ảnh gốc, chấm.

Nhóm `web` là lượt một của phần lớn shot, và là lượt hai của shot có nguồn `archive_scan`, `commons` hoặc `document_page` (các shot đó hỏi kho lưu trữ trước).

### Vì sao

Đo ngày 07/12/2026 với bốn `search_hints` của shot `b002_u01_s03` (huy hiệu Dolby cạnh băng CrO2), cùng truy vấn gửi cho SerpApi và Tavily:

| | SerpApi Google Images | Tavily (`include_images`) |
|---|---|---|
| Ảnh mỗi lượt tìm | khoảng 100 | luôn 5 |
| Kèm theo ảnh | trang nguồn, kích thước, ảnh thu nhỏ | tên và mô tả do AI viết; không có kích thước, không có trang nguồn |
| Bốn lượt tìm | 399 ảnh | 20 ảnh, cả 20 đều có trong câu trả lời của SerpApi, 17 ảnh ở vị trí 1–5 |

Hai ảnh băng CrO2 tốt nhất hôm đó nằm ở vị trí 13 và 19 của Google, nên một câu trả lời được giữ sâu hơn 15 kết quả của một engine SearXNG.

### Lọc trước khi thành ứng viên

Theo thứ tự của Google, mỗi truy vấn giữ 30 ảnh (`image.google_images.keep`), sau khi bỏ:

- ảnh nằm trên host của `config/blocklist.yml` (chợ mua bán, mạng xã hội, kho ảnh trả phí): 198 trong 399 ảnh hôm đo, gồm eBay, Etsy, Reddit, Facebook, Instagram;
- ảnh mà Google ghi cạnh ngắn dưới `image.min_short` (400): 50 trong 399.

Lọc trước rồi mới đếm 30, nếu không thì 30 ảnh đầu chỉ còn khoảng một nửa dùng được. `search.py` báo số ảnh bị bỏ ở `google_images.left_out` (`blocklist`, `small`, `beyond_keep`).

### Nhiều key

`serpapi_key.txt` mỗi dòng một key; phần sau dấu `#` là ghi chú. Key được dùng theo thứ tự trong file: mỗi yêu cầu đi bằng key đầu tiên chưa bị gác lại.

| Key trả lời | Skill làm gì |
|---|---|
| Hết lượt tháng | Gác key đó 6 giờ (`cooldown_s`), gửi lại đúng yêu cầu bằng key kế |
| Quá giới hạn giờ | Gác key đó 1 giờ, dùng key kế |
| Key bị từ chối | Gác 6 giờ, dùng key kế |
| Mọi key đều đang bị gác | Không gọi SerpApi cho tới khi key đầu tiên hết hạn gác; làn ảnh chạy tiếp với các engine khác |

- Áp dụng cho cả ba chỗ skill gọi SerpApi: dự phòng `youtube`, dự phòng `google videos`, và Google Images.
- SerpApi không tính lượt tìm lỗi, nên chuyển key không tốn thêm.
- Câu trả lời của lệnh chỉ ghi vị trí của key (`key: "2/3"`), và chỉ khi máy có từ hai key trở lên. `serpapi_block.json` ghi dấu băm ngắn của key, không ghi key.
- `doctor.py full` hỏi tài khoản của từng key (miễn phí) và liệt kê ở `youtube_backup.accounts`: gói, số lượt còn, giới hạn giờ. Key đang bị gác mà tài khoản còn lượt thì được dùng lại ngay.
- Pexels không đổi: gặp giới hạn tần suất thì nghỉ, không đổi key.

Điều khoản: trang điều khoản và trang FAQ của SerpApi (đọc ngày 07/12/2026) không có điều nào cấm dùng nhiều key hay nhiều tài khoản. SerpApi giữ quyền chấm dứt dịch vụ theo đánh giá của họ, và tài khoản mới phải xác minh email và số điện thoại. Dùng nhiều tài khoản miễn phí của cùng một người là rủi ro của chủ tài khoản.

### Câu trả lời đến chậm

Mỗi lượt chờ tối đa 30 giây (`timeout_s`). Phần lớn lượt tìm mất 4,5–24 giây, nhưng có lượt SerpApi mất 41 giây: lượt đó vẫn bị tính tiền mà skill đã thôi chờ. SerpApi giữ câu trả lời một giờ và trả lại ngay, không tính thêm lượt (đã đo). Vì vậy:

- truy vấn chưa kịp có câu trả lời được ghi ở `google_images.late`, và SerpApi không bị cho nghỉ vì chuyện đó;
- lượt tìm ảnh kế tiếp của shot, dù thuộc nhóm engine nào, tự hỏi lại truy vấn đó và báo `picked_up`; chỉ trong 50 phút kể từ lần hỏi đầu (`pickup_s`).

### Truy vấn cho shot nhiều vế

Shot đặt nhiều thứ cạnh nhau ghi từng thứ trong `compare.items`, mỗi thứ có `search_hints` riêng. Với shot như vậy, truy vấn của lượt tìm ảnh là gợi ý đầu của từng vế, lần lượt, rồi tới gợi ý thứ hai của từng vế. Trước đây skill không đọc `compare.items`: shot `b002_u01_s03` có hai gợi ý đầu đều về Dolby, nên băng CrO2 chỉ được hỏi bằng câu ghép tên chủ thể. Thay đổi này áp dụng cho mọi engine của làn ảnh; làn video và shot một vế không đổi.

Mỗi lượt có 3 truy vấn và Google Images nhận 2 truy vấn đầu, nên shot bốn vế chỉ hỏi được ba vế mỗi lượt (hai vế qua Google Images); vế còn lại do Muse nêu trong `--queries` của lượt sau. Trong bản plan 201 shot trên máy Windows có 8 shot từ hai vế trở lên.

### Hạn mức

Mỗi shot tới lượt của nhóm `web` tốn 2 lượt tìm (`queries`); kết quả được lưu 24 giờ nên tìm lại trong thời gian đó không tốn. Hạn mức dùng chung với hai chỗ dự phòng của làn video; với K key miễn phí là 250 × K lượt mỗi tháng.

### Báo cáo

| Ở đâu | Nội dung |
|---|---|
| `search.py`, mục `google_images` | `used`, `searches`, `results` (số ảnh SerpApi trả), `left_out`, `kept` (số ứng viên giữ lại), `key`, `late`, `picked_up`. Khi `used` là `false`: `reason` là `no_key`, `quota`, `bad_key`, `unreachable`, `no_time` hoặc `late` |
| Kết quả của shot, `search.image.google_images` | Từng lượt tìm ảnh đã hỏi Google Images |
| `doctor.py preflight`, `checks.google_images` | `ready`, `ready (2 of 3 keys)`, `no key`, `off`, hoặc đang tạm ngưng và còn bao nhiêu phút |
| `doctor.py full`, mục `youtube_backup.images` | Một lượt tìm ảnh thử thật, tốn 1 lượt mỗi lần chạy: số ảnh, số ảnh không nằm trong danh sách chặn (`usable`), số ảnh có kích thước |

### Đã thử và chưa thử

Đã thử trên máy Windows với SerpApi thật và SearXNG tại chỗ, shot `b002_u01_s03` theo bản JSON mới (bản trong file plan trên máy là bản cũ, chưa có `compare.items`):

- Truy vấn của cả hai lượt là gợi ý đầu của vế Dolby, gợi ý đầu của vế CrO2, rồi gợi ý thứ hai của vế Dolby.
- Lượt hai (nhóm `web`) gửi 2 lượt tìm. Lần chạy đầu: một lượt trả 100 ảnh, giữ 30; lượt kia SerpApi mất 41 giây nên bị bỏ ở giây 30 dù đã bị tính. Hỏi lại vài phút sau thì có ngay và số lượt còn lại không đổi. Đó là lý do có phần "Câu trả lời đến chậm".
- Chạy lại sau khi sửa: 200 ảnh, bỏ 98 vì danh sách chặn và 23 vì nhỏ, giữ 57 ứng viên bên cạnh 54 ứng viên của các engine SearXNG; 24 thumbnail đầu đều tải được.
- Key không có trong câu trả lời của lệnh, file trạng thái, cache hay thư mục kết quả.
- `engine=google_images_light` của SerpApi trả cùng các trường và gần như cùng ảnh (79/99 và 90/94), nhưng không nhanh hơn trong hai lượt thử (8 và 13 giây); skill vẫn dùng `google_images`.

Xoay key với SerpApi thật (08/12/2026, hai key Free Plan trên máy Windows): `accounts` đọc được cả hai tài khoản. Đặt một key giả lên đầu file rồi tìm ảnh một lần: SerpApi từ chối key giả (HTTP 401, "Invalid API key"), key đó bị gác 6 giờ, key kế trả lời (`key: 2/3`, 100 ảnh trong 2,5 giây) và chỉ tài khoản của key đó bị trừ một lượt.

Trên Muse (08/12/2026, commit `86f67cf`, 63/63 bài thử, hai key Free Plan), shot `b002_u01_s03` của plan mới, 3 media:

- `doctor.py full`: Google Images trả 100 ảnh trong 19,7 giây, 76 ảnh dùng được.
- Lượt một (nhóm `archive`) cho 12 ứng viên. Lượt hai (nhóm `web`) cho 95 ứng viên mới: SerpApi gửi 2 lượt tìm bằng key `1/2`, nhận 200 ảnh, bỏ 75 vì danh sách chặn, 21 vì nhỏ và 44 vì vượt mức giữ, giữ 58.
- 105 thumbnail được bày trong 5 lần, 1 thumbnail hỏng: địa chỉ trang của nó có ký tự ngoài Latin-1 và được gửi nguyên trong `Referer` (`UnicodeEncodeError`). Đã sửa: địa chỉ và `Referer` được mã hoá phần trăm trước khi gửi (`common.wire_url`).
- Kết quả đủ 3 ảnh: hai ảnh của `duckduckgo images` (0,90 và 0,883) và một ảnh của `serpapi.images` (0,873). `image_full.py` tải được 3 trong 4 ảnh gốc của `serpapi.images`; ảnh còn lại bị host trả HTTP 503.

Chưa thử: key hết lượt tháng với SerpApi thật (chưa key nào hết) và câu chữ thật của SerpApi khi quá giới hạn giờ (skill tìm chữ "hour" hoặc "throughput").

Tắt: đặt `image.google_images.enabled: false` trong `config.local.yml`.

## Ảnh do AI tạo và thumbnail của video

Trên Muse (08/12/2026, commit `b3edcd7`), shot hero `b001_u01_s03` nhận ảnh đầu là một ảnh do AI tạo, lấy từ thumbnail của một video YouTube, điểm 0,812. Trong nhận xét, Muse có ghi là thấy một dấu sao nhỏ ở góc dưới phải, tức dấu của công cụ tạo ảnh. Skill không hỏi ảnh có phải ảnh AI không, nên không có gì bị trừ và shot dừng sau một lượt tìm.

### Ba thay đổi

| Thay đổi | Chi tiết |
|---|---|
| Chấm ảnh phải trả lời `--ai-imagery yes\|no` | Thiếu, hoặc trả lời khác hai chữ đó, thì `shot.py judge` từ chối (`ai_imagery_unanswered`) và nêu các dấu hiệu cần xem. Lời chấm chỉ nêu mã cứng (`--hard`) thì không cần |
| Theo `ai_allowed` của plan | `false`: ảnh hay video AI bị loại ở mọi `truth_class`. `true`: được giữ và bị trừ 0,20, kể cả shot `representative`. Plan không ghi thì như trước: loại với `evidence` và `representative`, trừ 0,20 với loại khác. Người chấm thấy trường này ở `brief.ai_allowed` |
| Thumbnail của video không vào làn ảnh | Ảnh nằm trên một host của `image.video_thumbnail_hosts` (mặc định `ytimg.com`, `youtube.com`, `youtu.be`), hoặc có trang nguồn nằm trên đó, thì bị bỏ. Số lượng nằm ở `dropped.video_thumbnail` của `search.py` và ở `left_out.video_thumbnail` của Google Images. Danh sách rỗng thì tắt |

Với ảnh nói trên: khai `yes` thì điểm còn 0,612, dưới sàn 0,65, ảnh bị loại và shot tìm tiếp.

Trong plan ngày 04/12/2026 có 232 shot cấm AI và 47 shot cho phép. 9 shot `illustrative` cấm AI trước đây chỉ bị trừ điểm khi gặp ảnh AI, nay bị loại. 2 shot `representative` cho phép AI trước đây bị loại, nay được giữ với mức trừ.

### Giới hạn

- Skill không tự nhận ra ảnh AI: câu trả lời là của người chấm. Một ảnh AI không có dấu và trông như thật vẫn có thể lọt.
- Video chưa bị bắt buộc trả lời `--ai-imagery`; SKILL.md vẫn yêu cầu như trước.
- Thumbnail đôi khi là một ảnh thật không có ở nơi khác; ảnh đó cũng bị bỏ.
- Mới chạy trong bài thử ngoại tuyến, chưa chạy trên Muse.

## Nguồn video stock: Pexels

YouTube có rất ít cảnh B-roll chung. Shot 187 của plan (một chiếc xe chạy xa dần trên đường vắng lúc chạng vạng) xem khung hình 13 video YouTube rồi kết thúc không tìm thấy: toàn cảnh quay từ trong xe, ảnh ghép nhạc, một video dựng bằng trò chơi. Pexels có cảnh quay thật loại đó, khung ngang, kèm link file trực tiếp.

Với shot mà plan cho phép `stock_video` (91 trên 201 shot của plan này), mỗi lượt tìm video gửi thêm các truy vấn của lượt tới tìm kiếm video của Pexels, qua API chính thức. Muse không phải làm gì thêm.

Đặt key trên máy (một lần; key lấy ở trang API của Pexels, tài khoản miễn phí). File có thể có nhiều key, mỗi key một dòng:

```bash
printf '%s\n' 'KEY_CỦA_BẠN' > ~/workspace/shotfinder-state/pexels_key.txt && chmod 600 ~/workspace/shotfinder-state/pexels_key.txt
```

Máy không có file này thì skill chạy như trước. Key đi trong header của yêu cầu, không vào repo, không xuất hiện trong URL, báo cáo, file trạng thái hay cache. Trên máy Muse, proxy của máy ảo đọc được lưu lượng nên thấy key.

- **Chọn key:** key đầu tiên được Pexels chấp nhận. Key bị từ chối (401, 403) thì thử dòng kế tiếp. Khi bị giới hạn tần suất (429), skill **không** chuyển sang key khác: nó thôi hỏi Pexels trong một giờ và shot chạy tiếp với các engine còn lại. Hạn mức miễn phí là 200 yêu cầu mỗi giờ và 20.000 mỗi tháng cho một key; một shot tốn tối đa 2 yêu cầu mỗi lượt tìm.
- **Yêu cầu không được trả lời** (hết giờ chờ, đứt kết nối) được gửi lại một lần nếu bước tìm còn thời gian. Pexels chỉ bị tạm ngưng 5 phút khi không truy vấn nào của lượt được trả lời sau hai lần gửi. Nếu truy vấn bên cạnh được trả lời thì không tạm ngưng: dịch vụ vẫn ở đó.
- **Hỏi gì:** `videos/search` với khung ngang (`orientation: landscape`) và từ Full HD (`size: medium`), 24 kết quả mỗi truy vấn. Bỏ clip dọc, clip dài hơn 180 giây và clip mà file tốt nhất dưới 720p. Kết quả được lưu 24 giờ như các truy vấn khác.
- **Thành ứng viên** của engine `pexels`, đi qua đúng các bộ lọc của mọi engine (blocklist, trùng, ngắn hơn shot, tối đa 8 ứng viên mỗi engine) và được xếp chung thứ tự đọc theo tiêu đề. Pexels không đặt tiêu đề cho clip; skill lấy tên trong địa chỉ trang của clip.
- **Đọc và cắt không qua yt-dlp.** Siêu dữ liệu của clip (thời lượng, kích thước, người quay, link các bản mp4) được ghi sẵn vào cache lúc tìm, nên bước `video_meta.py` không hỏi trang nào. Các bước xem khung hình và cắt clip tải cả file của một bản (bản nhỏ để xem, bản tới 1080p để cắt) rồi cắt trên máy (`smflib/stock.py`). File lớn hơn `video.direct_max_mb` (250 MB) thì lấy bản nhỏ hơn.
- **Chấm như mọi video:** cùng các bước, cùng ngưỡng điểm, cùng quy tắc không dùng lại một đoạn cho hai shot. Clip ngắn (tới 45 giây) được trải từng giây ở bước xem sơ bộ.
- **Cảnh stock là cảnh quay đời nay.** SKILL.md ghi rõ: tối đa là `representative`, không bao giờ là `evidence`, thời kỳ xét theo `era_level` của brief. Nó hợp với B-roll chung; một model máy cụ thể hay một sự kiện có ngày tháng thì không có ở đó.
- **Ghi nguồn:** giấy phép của Pexels không buộc ghi nguồn; hướng dẫn dùng API của họ đề nghị có link tới Pexels và tên người quay khi có thể. Kết quả shot có sẵn `page_url` (trang của clip) và `uploader` (người quay).

Báo cáo:

| Ở đâu | Nội dung |
|---|---|
| `search.py`, mục `stock` | Chỉ có ở shot cho phép `stock_video`. `used`, `searches` (số yêu cầu đã gửi), `retried` (số truy vấn phải gửi lại, chỉ có khi lớn hơn 0), `results`, `kept` (số ứng viên giữ lại). Khi `used` là `false`: `reason` là `no_key`, `rate_limit`, `bad_key`, `unreachable` hoặc `no_time`. `used` là `true` kèm `reason`: một truy vấn hỏng, truy vấn kia được trả lời |
| Kết quả của shot, `search.video.stock` | Từng lượt tìm đã hỏi Pexels |
| `doctor.py preflight`, `checks.stock_pexels` | `ready (N keys)`, `no key`, `off`, hoặc đang tạm ngưng và còn bao nhiêu phút |
| `doctor.py full`, mục `stock_pexels` | Một lượt tìm thử thật và 64 KB đầu của một file clip (file nằm ở máy chủ khác với máy chủ tìm kiếm). Lượt tìm thử không được trả lời thì gửi lại một lần: `first_try` ghi lần đầu hỏng khi lần hai được trả lời; `ok: false` kèm `tries: 2` khi cả hai lần hỏng |

Đã thử trên máy Windows với Pexels thật và SearXNG tại chỗ, shot 187 của plan thật (03/12/2026): lượt một gửi 2 yêu cầu, nhận 48 kết quả, giữ 8 ứng viên `pexels`; `video_meta.py` đọc chín clip không hỏi trang nào; đường tải của skill lấy bản nhỏ của cả chín clip, mỗi clip dưới 1 giây. Hai trong số đó là cảnh flycam một chiếc xe cổ màu đỏ chạy trên đường vắng lúc hoàng hôn, ở một clip xe chạy xa dần về phía mặt trời. Key không có trong kết quả hay file trạng thái. Máy Windows không có ffmpeg, nên ở đó bước trải khung hình và cắt clip từ file stock chỉ chạy với ffmpeg giả trong bài thử.

Trên Muse (03/12/2026, commit `6c2e1c5`, 54/54 bài thử), shot 187 có clip sau 56,6 giây trên hạn 420 giây. Lượt một gửi 2 yêu cầu tới Pexels và giữ 8 ứng viên. Muse xem một clip (`drone-shot-of-vintage-red-car-on-open-road-39546208`, người quay Nuh Köstekli), chọn đoạn 3,0–8,6 giây, chấm 0,843 và cắt clip 1920×1080 dài 5,61 giây bằng ffmpeg thật. Không bước nào lỗi, không có lời gọi YouTube nào. Đối chiếu khung hình của đoạn đó trên máy Windows: một chiếc xe đỏ đời cũ chạy trên đường vắng giữa đồng trống trong nắng thấp; từ giây 5 máy quay vòng ra sau xe và xe chạy về phía mặt trời. Đây là cảnh flycam bay theo xe: máy quay không đứng yên và xe không nhỏ dần trong khung, nên chữ "recedes" trong lời quan sát của Muse là quá lời ở điểm đó.

Cũng lần đó, `doctor.py full` báo `stock_pexels.ok: false` (`unreachable`, `TimeoutError`) và ghi chú rằng tìm kiếm của Pexels không chạy được, ngay trước khi shot lấy được clip từ Pexels. Lần thăm dò chỉ gửi một yêu cầu, và yêu cầu đó hết 12 giây chờ; hai yêu cầu của shot sau đó được trả lời ngay. Nếu yêu cầu hết giờ ấy rơi vào một shot thì Pexels đã bị tạm ngưng 5 phút, tức gần hết shot. Vì thế cả lần thăm dò lẫn bước tìm nay gửi lại một lần (xem "Yêu cầu không được trả lời" ở trên). Chưa rõ vì sao yêu cầu đầu tiên hết giờ; lần chạy `doctor.py full` kế tiếp trên Muse sẽ cho thấy nó có lặp lại không (`first_try`).

Tắt: đặt `video.stock.pexels.enabled: false` trong `config.local.yml`.

## Wikimedia: hỏi bằng tên của skill

Chính sách robot của Wikimedia (wikitech.wikimedia.org/wiki/Robot_policy và chính sách User-Agent của Wikimedia Foundation) yêu cầu một script:

- tự xưng tên kèm cách liên hệ người vận hành, và không dùng User-Agent của trình duyệt;
- giữ tối đa 2 yêu cầu cùng lúc tới máy chủ ảnh;
- khi nhận HTTP 429, chờ đúng thời gian ghi trong `Retry-After`;
- chỉ xin bản gốc hoặc các cỡ ảnh Wikimedia vốn tạo sẵn (20, 40, 60, 120, 250, 330, 500, 960, 1280, 1920, 3840 px), và ưu tiên các cỡ đó hơn bản gốc.

Trước đây skill gửi mọi yêu cầu dưới User-Agent kiểu Chrome. Ở shot 162 trên Muse, cả 29 ảnh của các engine lưu trữ hỏng ở bước thumbnail. Đo từ máy Windows (03 và 04/12/2026):

| Yêu cầu | Dưới tên trình duyệt | Dưới tên của skill |
|---|---|---|
| Thumbnail 330 px ở `thumb.wikimedia.org` (địa chỉ SearXNG trả về) | 429 cả 4 lần, `Retry-After` 10 | 200 |
| Thumbnail ở `upload.wikimedia.org` | 2 trong 6 lần được trả lời | 200 |
| Ảnh gốc 5,3 MB | chưa đo | 200 |
| Trang file trên Commons | chưa đo | 200 |

Nay mọi yêu cầu của skill tới Wikimedia đi qua `scripts/smflib/wikimedia.py`; cấu hình nằm ở mục `wikimedia` của `config/engines.yml`.

- **Tên gửi đi:** `shot_media_finder-bot/<commit đang cài> (https://github.com/ztaywithme/shot_media_finder) python-urllib/<phiên bản>`. Liên hệ là trang công khai của skill, do chủ skill chọn. Tên này chỉ tới các máy chủ của Wikimedia (`wikimedia.hosts`); mọi máy chủ khác nhận header như trước. Yêu cầu tới Wikimedia không mang `Referer` hay cookie. Một chuyển hướng rời khỏi Wikimedia được hỏi lại bằng header thường, nên tên không theo sang máy chủ khác; chuyển hướng dẫn vào Wikimedia được hỏi lại bằng tên.
- **Hai yêu cầu cùng lúc, tính trên cả máy:** hai file khoá trong `<state>/wikimedia/`, dùng chung cho mọi lệnh của mọi shot. Chỗ của một tiến trình đã chết không còn hiệu lực.
- **Khi nhận 429:** khoảng chờ trong `Retry-After` được ghi vào `<state>/wikimedia/pause.json` và mọi lệnh trên máy tuân theo. Khoảng chờ tới 10 giây (`wikimedia.wait_max_s`) thì bước đang chạy chờ rồi hỏi lại một lần. Lâu hơn thì không lệnh nào hỏi Wikimedia cho tới khi hết hạn; ảnh của nó trong bước đó bị loại kèm lý do.
- **Cỡ ảnh:** thumbnail được xin ở 330 px. Địa chỉ mang cỡ lạ (320 px, 800 px) được đổi sang cỡ chuẩn nhỏ hơn gần nhất. Bước thumbnail không tải bản gốc thay cho thumbnail. Ảnh gốc rộng hơn 3840 px được lấy ở 3840 px (`fetched_from: wikimedia 3840px`). Ảnh gốc nhỏ hơn được lấy nguyên bản; chỉ khi bản gốc không tải được (vượt `image.max_bytes`, hoặc định dạng Pillow không đọc được) skill mới thử một cỡ chuẩn.
- **Video trên Commons:** yt-dlp chạy dưới cùng tên đó, không kèm các header nó chép của trình duyệt, và giữ một trong hai chỗ trong lúc chạy.
- **Không có liên hệ** (`wikimedia.contact: ""` trong `config.local.yml`): không yêu cầu nào tới Wikimedia. Engine `wikicommons.images` và `wikicommons.videos` bị bỏ khỏi lượt tìm, kết quả nằm trên máy chủ Wikimedia do engine khác tìm thấy bị loại (`dropped.wikimedia_no_contact`), và `search.py` ghi `wikimedia` trong câu trả lời.
- **doctor:** `checks.wikimedia` là `named` hoặc `no contact: not asked`. `doctor.py full` xin một thumbnail 120 px và ghi kết quả vào `wikimedia.ok`.
- **Bài thử** không bao giờ gọi máy chủ thật của Wikimedia (biến môi trường `SMF_NO_WIKIMEDIA`); chúng dùng một máy chủ giả trên máy.

Đã thử với máy chủ thật từ máy Windows ngày 04/12/2026, qua code của skill: yêu cầu thử của doctor, thumbnail 330 px ở cả hai máy chủ, một địa chỉ 320 px được đổi thành 250 px, bản 3840 px của ảnh gốc 5,3 MB (3840×2562, 3,0 MB), và một lệnh yt-dlp đọc metadata của một video Commons. Mọi yêu cầu được trả lời ngay, không lần nào nhận 429.

Đã chạy trên Muse cùng ngày (commit `48ed991`, 58/58 bài thử qua): `doctor.py full` được Wikimedia trả lời trong 0,5 giây (`wikimedia.ok: true`), qua proxy dùng chung của máy ảo. Bốn shot chỉ có nhánh ảnh:

| Shot | Chủ thể | Engine | Host | Điểm | Thời gian |
|---|---|---|---|---|---|
| 12 | Điện Capitol | `wikicommons.images` | `upload.wikimedia.org` | 0,834 | 45 / 300 giây |
| 77 | Toà án Tối cao | `wikicommons.images` | `upload.wikimedia.org` | 0,925 | 59 / 180 giây |
| 125 | Al Gore | `bing images` | `images.computerhistory.org` | 0,805 | 59 / 180 giây |
| 145 | Máy ghi DAT | `wikicommons.images` | `upload.wikimedia.org` | 0,88 | 35 / 180 giây |

Không thumbnail nào của Wikimedia hỏng. Hai ảnh gốc rộng hơn 3840 px được tải ở 3840 px (`fetched_from: wikimedia 3840px`). Shot 162, chạy lại trong cùng lượt, tìm được video (0,72) nên nhánh ảnh không chạy.

Hai điều lượt chạy đó cho thấy:

- **Thumbnail của Openverse.** Mọi thumbnail hỏng còn lại đều của `api.openverse.org` (8; 4 và 4; 2; 3), và lý do chỉ ghi `OSError` (một lần `RemoteDisconnected`): tên loại lỗi, không có nội dung. Nay lý do ghi cả nội dung lỗi (`RemoteDisconnected: Remote end closed connection without response`), câu trả lời JSON của máy chủ (`HTTP 424: Thumbnail unavailable from provider.`), và thứ đã đến khi nó không phải ảnh đọc được (`the server sent a web page (text/html, 48 bytes)`, `5120 bytes of image/jpeg that Pillow cannot read (…)`). Trong `failed_why` các con số của lý do được thay bằng `#` để một nguyên nhân nằm trên một dòng; ứng viên giữ nguyên văn. Đo từ máy Windows cùng ngày: 2 trong 3 thumbnail của Openverse trả `HTTP 424` với lời "Thumbnail unavailable from provider."; ảnh đứng sau 20 kết quả của nó nằm ở Flickr (17) và Wikimedia (3). Vì sao trên Muse lỗi hiện ra là `OSError` thì chưa rõ; lần chạy tới sẽ ghi.
- **Lượt tìm 2 khi còn ảnh chưa xem.** Ở shot 77, lượt 1 giữ 60 ứng viên và tờ thumbnail đầu xem 24. Sau khi ảnh duy nhất được chọn bị loại, lượt tìm 2 chạy với truy vấn viết lại (56 ứng viên mới), nhưng `image_thumbs.py` đọc ứng viên cũ trước: tờ thứ hai gồm 24 ứng viên còn lại của lượt 1, và ảnh được chọn (0,925) nằm trong đó. Ảnh của lượt 2 không được xem.

Cả hai điểm đã được sửa ở commit sau đó:

- **Thumbnail không đến thì hỏi thẳng nơi lưu ảnh.** Với thumbnail của các máy chủ trong `image.thumb_fallback.hosts` (hiện là `api.openverse.org`), khi thumbnail không đến, `image_thumbs.py` hỏi địa chỉ của chính bức ảnh (`img_src`): ảnh nằm ở Wikimedia thì xin cỡ 330 px dưới tên của skill, ảnh ở nơi khác thì tải file (tối đa 4 MB như mọi thumbnail). Câu trả lời có `own_address`: số thumbnail lấy theo cách này và dịch vụ thumbnail đã trả lời gì. Ứng viên hỏng ở cả hai nơi ghi cả hai lý do. Thumbnail của các máy chủ khác không có lần hỏi thứ hai. Đo từ máy Windows (04/12/2026) với 48 thumbnail của Openverse cho bốn truy vấn: 3 cái không đến (`HTTP 424`), cả 3 là ảnh nằm ở Wikimedia, và cả 3 lấy được ở cỡ 330 px từ chính Wikimedia. Trong một lần chạy thật shot 77 từ máy đó, cả 15 thumbnail của Openverse đều đến nên đường dự phòng không phải dùng.
- **Ảnh của lượt mới nhất được xem trước.** `image_thumbs.py` xếp ảnh chưa xem theo lượt tìm, lượt mới nhất trước. Mọi gợi ý bước tiếp theo của nhánh ảnh (`image_thumbs.py`, `shot.py shortlist`, `image_full.py`, `shot.py judge`) nay liệt kê việc còn làm được theo thứ tự rẻ trước: ảnh đã tải chờ chấm, ảnh dự phòng, ảnh đã tìm thấy mà chưa xem (kèm số lượng, và ghi rõ không cần tìm lại), rồi mới tới lượt tìm mới. Khi không còn lượt tìm nào thì gợi ý không nhắc tới tìm nữa.

Hai thay đổi đó đã chạy trên Muse (04/12/2026, commit `8ad3c63`, 59/59 bài thử qua), năm shot chỉ có nhánh ảnh:

| Shot | Chủ thể | Engine | Host | Điểm | Thời gian | Lượt tìm |
|---|---|---|---|---|---|---|
| 77 | Toà án Tối cao | `wikicommons.images` | `upload.wikimedia.org` | 0,932 | 40 / 180 giây | 1 |
| 8 | Phòng điều trần Quốc hội | `wikicommons.images` | `upload.wikimedia.org` | 0,694 | 46 / 300 giây | 1 |
| 9 | Tiệm đĩa khoảng năm 1980 | `bing images` | `i.pinimg.com` | 0,82 | 75 / 300 giây | 2 |
| 64 | Thượng nghị sĩ Mathias | `google cse images` | `senate.gov` | 0,849 | 62 / 180 giây | 2 |
| 143 | Băng cassette trắng | `flickr` | `live.staticflickr.com` | 0,851 | 40 / 180 giây | 1 |

- **Không thumbnail nào hỏng** trong 10 lần `image_thumbs.py` (`failed: 0` ở mọi lần). 26 thumbnail của Openverse không đến và đều lấy được từ địa chỉ của chính bức ảnh (`own_address`).
- **Vì sao thumbnail của Openverse hỏng trên Muse:** 23 trong 26 cái đến nơi bị cắt dở (`… bytes of image/jpeg that Pillow cannot read (OSError: image file is truncated …)`), 2 cái Openverse trả `HTTP 424`, 1 cái bị đóng kết nối không trả lời. Đó là chữ `OSError` của lượt chạy trước. Từ máy Windows cùng các thumbnail loại này đến đủ; vì sao qua proxy của Muse chúng bị cắt thì chưa rõ, và với đường dự phòng thì không còn ảnh hưởng tới kết quả.
- **Ảnh chưa xem được xem trước khi tìm lại.** Ở shot 77 và 143, sau tờ đầu Muse chạy `image_thumbs.py` lần nữa thay vì tìm lượt mới, và ảnh được chọn nằm trong số ảnh chưa xem. Shot 77 xong trong 40 giây với 1 lượt tìm; lần trước là 59 giây với 2 lượt tìm, cho cùng bức ảnh. Ở shot 9 và 64, Muse tìm lượt 2 khi tờ thumbnail cho sai loại ảnh và không còn ảnh nào chưa xem.
- **Thứ tự lượt mới trước** chưa có dịp thể hiện trên Muse: ở cả hai shot có lượt 2, lúc tìm lượt 2 không còn ảnh nào của lượt 1 chưa xem. Phần này mới được kiểm bằng bài thử.
- **Shot 8** nhận ảnh 0,694 kèm `SOFT_UPSCALED_432`, khi còn 254 giây, 3 ảnh chưa xem và một lượt tìm chưa dùng.

Chưa kiểm chứng:

- **SearXNG.** Yêu cầu tìm kiếm của SearXNG tới API của Commons đi bằng User-Agent của chính SearXNG, không qua phần này.
- **Video Commons trong nhánh video.** Với yt-dlp 2025.10.22 trên máy Windows, video Commons được thử chỉ có một định dạng và không có thời lượng. Nhánh video có dùng được video như vậy hay không thì chưa rõ.

## Shot thật đầu tiên trên Muse sau khi sửa phần YouTube

Shot 65 của một plan 201 shot (`b003_u05_s02`: đầu cassette đầu thập niên 80 đang ghi, băng quay, kim VU chạy; chỉ lane video, 1 media), commit `98b0cb7`, 03/12/2026.

- **YouTube chạy được trong shot thật:** mọi bước đều xong không lỗi. Skill đọc siêu dữ liệu 13 video, xem storyboard của 7 video và tải 3 đoạn của 2 video để xem kỹ.
- **Kết quả là `not_found`, `stopped_by: exhausted`:** hai lượt tìm cho 40 ứng viên, không cái nào được chấm đạt. Shot dùng 247 trên 300 giây.
- **Lượt 1** (YouTube và các máy tìm video) cho 24 ứng viên; phần lớn là video xếp hạng, hướng dẫn sửa chữa, hướng dẫn mua, và 6 kết quả lạc đề từ `bing videos`. Hai video được xem kỹ đều bị loại có lý do: một video dọc mà cảnh liền mạch chỉ dài 2,4 giây, và một video dùng ảnh tĩnh zoom chậm thay cho cảnh quay.
- **Lượt 2** (Vimeo, Dailymotion, Wikimedia, archive.org) cho 16 ứng viên, không cái nào dùng được. Các câu truy vấn đã được viết lại sát ý hơn ở lượt này nhưng không được gửi tới YouTube, vì lượt 2 không có engine YouTube.
- **Dailymotion không đọc được:** yt-dlp báo cần giả lập trình duyệt (`impersonate`) mà máy không có, nên cả ba ứng viên Dailymotion đúng chủ đề đều hỏng ở bước siêu dữ liệu.
- **Một video bị loại oan:** sáu video được nêu trong một lệnh `video_meta.py`; các lần đọc YouTube cách nhau `ytdlp.pace_s` giây, bước này có 40 giây và hết giờ khi đang đọc video thứ sáu. Video đó bị ghi `metadata_failed: timeout` và loại hẳn, dù YouTube chưa hề trả lời gì về nó.

Ba điều đã được sửa từ shot này:

- **Video bị loại oan:** video mà bước đọc không còn đủ giờ thì không được bắt đầu và vẫn ở trạng thái chưa đọc (`skipped`, liệt kê trong `unread`); video bị hết giờ giữa chừng cũng vẫn chưa đọc ở lần đầu, và chỉ bị loại nếu hết giờ lần thứ hai.
- **Lượt 2 hỏi cả YouTube:** `video.rounds` trong `config/engines.yml` nay để lượt 2 hỏi `youtube` và `duckduckgo videos` bên cạnh Vimeo, Wikimedia và archive.org, để các câu truy vấn viết lại tới được YouTube. Hệ quả: khi engine `youtube` im lặng, dự phòng SerpApi có thể được dùng ở cả hai lượt, tức tối đa 4 lượt tìm trả phí cho một shot thay vì 2.
- **Bỏ Dailymotion:** engine `dailymotion` chuyển sang danh sách tắt và `dailymotion.com` ra khỏi `video.allowed_hosts`. Muốn dùng lại thì yt-dlp cần `curl_cffi` để giả lập trình duyệt; chưa thử trên Muse.

Hai thay đổi về tìm kiếm đã chạy trên Muse ở commit `6fd925c`: shot 65 tìm lại ra một clip, từ một ứng viên của lượt 2.

## Sáu lần chạy shot thật sau đó, và shot 25

Cùng plan, mỗi shot 1 media, chỉ lane video, 03/12/2026.

| Shot | Commit | Kết quả |
|---|---|---|
| 65 (`b003_u05_s02`) | `6fd925c` | clip, điểm 0,76, từ lượt 2 |
| 88 (`b004_u04_s03`) | `6fd925c` | clip, điểm 0,598, từ lượt 1 |
| 82 (`b004_u03_s02`) | `6fd925c` | clip, điểm 0,706, từ lượt 2 |
| 43 (`b002_u04_s06`) | `6fd925c` | clip, điểm 0,798, dùng làm bằng chứng |
| 65, tìm lại | `e24754b` | đúng clip cũ: cùng video, cùng đoạn, cùng điểm |
| 25 (`b001_u06_s05`) | `e24754b` | `not_found` |
| 25, tìm lại | `bf391d1` | `not_found` |
| 85 (`b004_u03_s05`) | `804bd42` | clip, điểm 0,727, từ lượt 1; cùng video với shot 82 |
| 85, tìm lại | `67a1994` | clip từ cùng video, đoạn không còn chồng lên shot 82 |
| 87 (`b004_u04_s02`) | `67a1994` | clip, điểm 0,723, lại từ video đó |

**YouTube không cần đăng nhập trong shot thật.** Mục `youtube` của hai lần chạy ở `e24754b` ghi 14 lần hỏi (10 và 4), tất cả `without_login`, không bot check, không lần nào dùng cookie. Đường lùi sang cookie vì thế vẫn chưa chạy thật lần nào.

**Shot 25** đòi một hành động ngắn: ngón tay nhả phím pause trên đầu cassette, kim VU nhảy lên, quay cận. Kết quả `not_found` cho thấy bốn điều, cả bốn đã sửa:

- **Shot dừng khi còn 49 ứng viên chưa đọc và 164 trên 420 giây**, ghi `exhausted`. Lane video trước đây tự coi là xong sau khi đọc `video.deep_read_max` video (6 với một media), dù còn ứng viên và còn giờ. Nay số đó chỉ là lúc nên tìm lượt kế tiếp; sau lượt cuối, còn ứng viên chưa đọc và còn giờ thì `shot.py finish` trả `work_left`. Muse đọc tiếp những video có tiêu đề hợp và loại phần còn lại theo tiêu đề (`shortlist --keep … --reject-rest`). Cái giá: một shot không tìm được gì sẽ chạy gần hết giờ của nó và hỏi YouTube nhiều lần hơn.
- **Video sát yêu cầu nhất bị loại bằng `WRONG_ERA`** (cận cảnh ngón tay trên hàng phím của một đầu cassette đời mới), trong khi plan ghi thời kỳ của shot này là `preferred` và ràng buộc cứng duy nhất là "phím của đầu cassette analog". SKILL.md trước đây định nghĩa `representative` là "đúng loại và đúng thời kỳ" và không nhắc tới mức plan ghi. Nay brief có `era_level` (`required`, `preferred` hoặc `context`, lấy mức chặt hơn trong hai phần của `evidence_contract`), và `WRONG_ERA` chỉ là lỗi cứng khi mức đó là `required` hoặc khi một ràng buộc cứng nêu thời kỳ. Trong plan này, 62 shot ghi `required`, 105 shot ghi `preferred`.
- **Bước phụ đề (`video_subs.py`) không được dùng lần nào** trong các shot trên, vì SKILL.md chỉ gợi ý nó khi chủ thể là thứ người ta nói thành tiếng. Với một hành động ngắn, storyboard cách nhau vài giây nên không thấy được, còn người làm video thường nói ra đúng lúc làm. Thử trên máy Windows với YouTube thật, không đăng nhập: phụ đề của bốn trong năm video hướng dẫn nêu đúng chỗ (một video có câu nhắc việc nhả pause ở giây 1344, ngón tay bấm phím ở giây 1347); lần tải phụ đề thứ năm bị HTTP 429. Nay SKILL.md bảo luôn chạy bước này cho shot đòi một việc đang được làm, và đặt cửa sổ xem kỹ quanh chỗ phụ đề trúng.
- **Brief thiếu `must_show_any`**: plan ghi ba dạng hình được chấp nhận cho shot này, skill chỉ đưa cho Muse một câu `must_show`. 31 shot của plan có mục này. Nay brief có cả hai, và từ mặc định của `video_subs.py` lấy từ chúng.

Lần tìm lại ở `bf391d1` (có cả bốn thay đổi) vẫn `not_found`, và cho thấy:

- **Muse làm theo ba hướng dẫn mới:** `video_subs.py` chạy 4 lần, không còn lý do `WRONG_ERA`, `unread_total` là 0. Sáu lần hỏi YouTube đều không đăng nhập.
- **Phụ đề lấy được trên Muse, nhưng chỉ 2 trong 4 lần** (`16 hits`, `0 hits`, hai lần `unavailable: HTTPError`). Một trong hai video lỗi tái hiện được trên máy Windows: video có nhiều bản lồng tiếng tự động, và yt-dlp liệt kê dưới `en` phụ đề của từng bản lồng tiếng **dịch máy sang tiếng Anh** (`lang=ar&tlang=en`, …) trước phụ đề tiếng Anh gốc. Skill lấy mục đầu tiên; YouTube trả HTTP 429 cho bản dịch, còn bản gốc tải được trong 0,2 giây. Nay `ytdlp.sub_tracks()` chỉ lấy phụ đề tiếng Anh gốc của video (của người đăng trước, tự động sau), bản dịch chỉ khi không có gì khác; bản của người đăng lỗi thì thử bản tự động; ghi chú của bước nêu mã lỗi (`subtitles unavailable: HTTP 429`).
- **Shot kết thúc ở giây 189 trên 420:** Muse đọc 10 video rồi loại 49 video còn lại theo tiêu đề, trong đó có vài tiêu đề đúng loại (bản demo của đầu cassette đời 1979, bản demo ghi âm). Năm trong sáu video đã đọc ở lượt 1 bị loại ngay sau bước siêu dữ liệu, không qua bước xem khung hình (lượt 1 chỉ có một bước `video_coarse`); kết quả không cho biết đó là những video nào, vì lý do loại ghi giống nhau dù có xem khung hình hay không. Nay lý do loại của một video chưa được xem khung hình kết thúc bằng `(by metadata)` (đã đọc siêu dữ liệu) hoặc `(by title)` (chưa đọc), lệnh `judge` trả `frames_seen`, và SKILL.md nói rõ: chỉ loại theo tiêu đề hay siêu dữ liệu khi đó là chủ đề khác hoặc loại video khác (giải thích, sửa chữa, hiệu ứng âm thanh, bản xem thử stock); bản demo, bản test, bài hướng dẫn về đúng loại thiết bị thì xem khung hình trước khi loại, và giờ còn lại là để xem thêm video.
- **`rejected` trong `result.json` chỉ ghi 40 mục đầu**, nên 19 ứng viên cuối không thấy lý do. Nay các video đã được xem hình đứng trước, rồi tới loại theo siêu dữ liệu, rồi theo tiêu đề; `rejected_total`, `rejected_by_metadata` và `rejected_by_title` đếm tất cả.

Chưa kiểm chứng trên Muse: bản sửa chọn phụ đề, và việc Muse có xem khung hình của video đúng loại trước khi loại hay không (đó là lời hướng dẫn; con số `rejected_by_metadata` và `rejected_by_title` của lần chạy sau sẽ cho biết). Cũng chưa biết shot 25 có clip nào đạt hay không: hai video đã được xem khung hình trên máy Windows đều có đồng hồ dạng vạch chứ không phải kim; hai lần chạy, mỗi lần có một bản demo đầu Akai được chấm tới bước cuối và trượt ở `narrative_fidelity` 0,6 (ngưỡng 0,65).

### Một đoạn phim chỉ dùng cho một shot của plan

Shot 82 và shot 85 cùng một unit, cách nhau khoảng 10 giây trên phim, và cùng nhận clip từ một video: giây 87,5–93,2 và giây 92,0–100,5, trùng nhau 1,2 giây. Khi mở shot từ plan, skill trước đây không biết các shot khác đã chọn gì.

Nay `shot.py begin --plan …` đọc kết quả của các shot khác trong plan đã làm trên máy đó (file `result.json` của từng shot trong thư mục trạng thái) và giữ shot đang mở tránh xa chúng:

- **Video:** đoạn chọn không được chồng lên đoạn đã là clip của shot khác trong cùng video nguồn (quá 0,2 giây là chồng). `shot.py judge --stage final` từ chối với `take_used_in_another_shot` và nêu khoảng đã dùng. Cùng video ở đoạn khác vẫn được: cùng một chiếc máy qua vài shot của một unit là liền mạch.
- **Ảnh:** ảnh mà shot khác đã có (cùng địa chỉ, hoặc cùng ảnh theo mã băm) không được bày lên tấm thumbnail nữa và bị `judge` từ chối (`picture_used_in_another_shot`).
- **Báo trước:** `brief.used_by_other_shots` nêu media của các shot cùng unit; `video_meta.py` và `judge --stage coarse` nêu `used_in_other_shots`, các khoảng đã dùng của video đang đọc.
- "Tìm lại shot x" không tính kết quả cũ của chính shot đó. Media dự phòng nằm ngoài số lượng được yêu cầu không tính là đã dùng.
- **Mỗi video nguồn phục vụ tối đa hai shot của plan** (`video.max_shots_per_source` trong `config/engines.yml`; 0 là không giới hạn). Video đã đủ số shot thì bị bỏ khỏi kết quả tìm kiếm của shot kế tiếp (`dropped.source_used_up`), `video_meta.py` loại nó mà không đọc, và `judge` từ chối nó (`source_used_in_other_shots`).

Giới hạn: quy tắc chỉ thấy các shot đã chạy trên cùng máy Muse, và chỉ áp dụng khi shot được mở từ plan (`--plan`), không áp dụng cho shot giao bằng file riêng. Kết quả đã có không tự đổi: muốn shot 85 hết trùng thì phải "Tìm lại shot 85". Thư mục trạng thái nhận ra shot bằng `shot_id`, nên hai plan khác nhau dùng chung `shot_id` trên một máy sẽ lẫn kết quả của nhau; điều này có từ trước và chưa sửa.

Đã chạy trên Muse ở commit `67a1994`:

- "Tìm lại shot 85" cho clip ở giây 95,5–104,0 của cùng video, ngoài đoạn của shot 82; Muse đi thẳng tới video mà brief nêu tên, không xem ứng viên nào khác.
- Shot 87 (unit khác) cũng lấy video đó, giây 40,0–47,0, ngoài cả hai đoạn kia: việc kiểm tra trên cả plan chạy đúng.

Sau hai lần đó, ba shot nằm trong 37 giây phim lấy 21 giây từ một video dài 113 giây của một kênh nhỏ. Không khung hình nào trùng, nhưng người xem thấy cùng một cảnh ba lần và phim dựa nhiều vào một nguồn; mức trần hai shot mỗi video được thêm vì vậy. Mức trần chưa chạy trên Muse. Trên máy Windows, bước tìm kiếm thật của shot 87 (SearXNG tại chỗ) cho 24 ứng viên, trong đó có đúng video ấy; khi thư mục trạng thái có kết quả của shot 82 và 85 thì còn 23 ứng viên, `dropped.source_used_up` là 1 và ứng viên vắng mặt chính là video ấy. Với kết quả đang có, shot 87 phải được "Tìm lại" thì mới đổi sang video khác.

Lần chạy shot 87 cũng cho thấy hướng dẫn "luôn đọc phụ đề cho shot đòi một hành động" chưa được làm theo đều: Muse không chạy `video_subs.py` dù video được chọn có phụ đề tự động. Chưa sửa.

### Loạt bảy shot chỉ có video

Shot 32, 112, 131, 144, 181, 185, 187 chạy liền nhau trên Muse ở commit `6872a4e` (03/12/2026, 17 phút). Trước đó "Tìm lại shot 87" ở cùng commit đã cho thấy mức trần hai shot mỗi video chạy đúng: video TEAC không còn được đưa ra, và clip mới (một video Technics RS-T22, điểm 0,815 thay cho 0,723) có đúng cảnh nạp băng mà shot cần.

- **Bốn shot tìm được clip** (112, 131, 144, 185; điểm 0,725 đến 0,834), ba shot không (32, 181, 187).
- **YouTube:** 42 lần hỏi, tất cả không đăng nhập, không bot check. Tính từ khi có bộ đếm là 77 lần, chưa lần nào cần cookie.
- **Nhãn lý do loại dùng được:** cả loạt chỉ một video bị loại mà chưa xem hình, và đó là video không lấy được khung hình nào. Shot 187 đọc 13 video, quá mức 6 cũ.
- **Shot 144 và 185** lấy đoạn khác của video mà một shot khác đã dùng một lần; hai video đó nay đủ hai shot.
- **Shot 32** (bản tin truyền hình Mỹ 1979–1985 về home taping) là thiếu nguồn thật: cả 40 tiêu đề đều lạc đề hoặc thuộc thứ plan cấm, loại hết trong 27 giây là đúng.
- **Shot 181 và 187 dừng khi còn 91 và 150 giây**, sau khi loại 30 và 27 video theo tiêu đề; ở shot 181 trong số đó có năm bản demo hoặc review deck hai hộc. Sáu video shot 181 đã xem đều ghi cùng một lý do `OFF_INTENT`, không có lời nào về cái đã thấy. Một trong sáu video đó, xem lại trên máy Windows, có cảnh cửa hộc đóng lại với băng bên trong, quay cầm tay trong phòng bừa bộn; từ kết quả không biết được Muse loại vì chất lượng hay vì không thấy cảnh đó.

Hai điều được sửa từ loạt này:

- **`--reject-rest` không còn loại sạch khi còn giờ.** Ứng viên chưa đọc mà tiêu đề nêu đúng chủ thể của shot (trùng ít nhất hai từ với chủ thể và ý tưởng shot, trong đó có một từ của chính chủ thể) được giữ lại, nhiều nhất bằng số video mà giờ còn lại đủ trả: `shortlist` báo chúng ở `held_for_reading`, cái khớp nhất đứng đầu. Số video tính theo thời gian shot đã tiêu cho mỗi video nó đọc (từ 20 đến 60 giây), sau khi để dành `video.read_on.reserve_s` cho bước xem kỹ và cắt clip. Muse đọc chúng, hoặc loại từng cái theo tên kèm lý do. Chạy lại lệnh đó trên ứng viên thật của các shot trên (ngoại tuyến): shot 181 ở giây 200 giữ lại một bản review deck hai hộc, shot 187 ở giây 260 giữ lại bốn video, shot 32 giữ lại năm video mà Muse sẽ phải loại theo tên. Phép so tiêu đề là thô: ở shot 187 hai trong bốn video được giữ là video lạc loại.
- **Lý do loại có lời.** `judge --stage coarse --reject` với một video đã xem hình đòi `--obs` (một dòng về cái khung hình cho thấy), và mỗi mục của `rejected` trong kết quả mang dòng đó ở `observation`.

Ghi nhận, chưa sửa: 17 ứng viên từ archive.org hiện trong ba shot trượt đều lạc đề; `brave.videos` và `google videos` không trả lời ở cả bảy shot; không shot nào chạy bước phụ đề.

### Ngưỡng điểm tổng

Shot 181 và 187 kết thúc không có clip ở `e18751f`: Muse loại ngay ở bước xem sơ bộ những đoạn đủ mọi ràng buộc cứng nhưng lệch ý tưởng shot ở một chi tiết. Commit `6d68c77` thử bảo Muse chấm điểm các đoạn đó thay vì loại. Cả hai shot có clip, nhưng khớp lỏng hơn mong muốn:

- **Shot 181:** cửa hộc thứ hai của một deck hai hộc đóng lại trên khoang trống, điểm 0,754.
- **Shot 187:** một xe mui trần đời cũ, hai linh vật của kênh chiếm khoảng một phần năm chiều rộng khung hình, hình chồng mờ gần hết đoạn; được nhận ở điểm tổng 0,57 khi mới dùng 75 trên 420 giây.

Hướng dẫn đó được rút lại ở `f9edc64` (nội dung trùng `e18751f`). Ba lần tìm lại sau đó vẫn nhận đúng hai clip ấy, kể cả sau khi Muse xoá các ghi chú về skill trong bộ nhớ dài hạn của nó. Hai điều rút ra:

- **Bản `e18751f` chưa bao giờ buộc loại các đoạn như vậy.** SKILL.md chỉ hỏi hình có phục vụ ý tưởng shot không, và ghi rằng thiếu một điều mong muốn thì trừ điểm `eq`. Hai lần chạy đầu loại chúng là do Muse tự đọc chặt; rút một câu hướng dẫn không đưa được cách đọc đó trở lại.
- **Việc nhận clip chỉ xét từng điểm thành phần** (shot `representative`: `narrative_fidelity` từ 0,65 và `factual_integrity` từ 0,70). Mã lỗi mềm chỉ trừ vào điểm tổng, và điểm tổng không chặn gì. Ở shot 187, qua ba lần chấm, một trong hai điểm đó luôn nằm đúng trên ngưỡng.

Nay điểm tổng có ngưỡng riêng: `scoring.min_total` (0,65) trong `config/thresholds.yml`, áp cho mọi `truth_class`, cả clip lẫn ảnh. Media dưới ngưỡng bị loại với lý do `total threshold: score 0.556 < 0.65`, dù từng điểm thành phần đều qua. Đặt 0 để tắt.

- **Với các clip đã có:** ngưỡng loại clip của shot 187 (0,556 đến 0,57) và clip cũ của shot 88 (0,598); các clip khác từ 0,706 trở lên nên không đổi. Clip của shot 181 (0,731 đến 0,754) vẫn qua: nó thiếu một chi tiết của ý tưởng shot chứ không yếu về hình, và plan xếp chi tiết đó là mong muốn. Chi tiết nào là bắt buộc thì cần nằm trong `must_show` hoặc ràng buộc cứng của plan.
- **Hệ quả phụ:** shot `illustrative` không có ngưỡng riêng cho `factual_integrity`, nhưng điểm đó vẫn góp 30% vào điểm tổng; và mức trừ 0,20 cho hình AI ở shot `illustrative` nay kéo các mức điểm thông thường xuống dưới ngưỡng.
- **Giới hạn:** ngưỡng dựa trên điểm Muse tự cho. Nó chặn được trường hợp điểm thành phần đứng đúng ngưỡng; nó không chặn được một người chấm nâng cả bốn điểm.

Đã chạy trên Muse ở commit `a22d1bd` ("Tìm lại shot 187"):

- **Ngưỡng chạy đúng.** Video xe mui trần được chấm lại với các điểm gần như cũ (0,70 / 0,70 / 0,55 / 0,90, mã `WATERMARK`) và bị loại với `total threshold: score 0.58 < 0.65`. Muse không nâng điểm để qua ngưỡng.
- **Shot đi tiếp thay vì đóng:** tìm lượt 2 bằng truy vấn tự viết (dự phòng Google qua SerpApi cho 8 ứng viên), xem khung hình 13 video, loại 5 video theo siêu dữ liệu và 31 theo tiêu đề; 9 lần hỏi YouTube, không đăng nhập. Kết thúc `not_found` / `exhausted` ở giây 331 trên 420.
- **Kết quả đó là thiếu nguồn, không phải lỗi:** các video tìm được hầu hết quay từ trong xe nhìn ra, là ảnh ghép nhạc, hoặc dựng bằng trò chơi (Muse nhận ra một video như vậy và loại bằng `MISLEADING_REPRESENTATION`). Shot này là cảnh B-roll chung và plan cho phép `stock_video`; skill chưa có nguồn video stock nào.
- **Lúc loại theo tiêu đề không có ứng viên nào được giữ lại để đọc** (`held_for_reading: null`) là đúng thiết kế: còn khoảng 100 giây, đủ cho hai video, và Muse đã tự chọn hai.

Dòng `observation` trong `rejected` nay dài tới 400 ký tự. Ở 200 ký tự, câu nói vì sao video trên trượt bị cắt giữa chừng.

### Loạt năm shot mới có Pexels

Năm shot chưa chạy lần nào, chạy liền một lượt trên Muse (03/12/2026, commit `4688d43`), 1 media mỗi shot:

| Shot | Chủ thể | Kết quả | Engine | Điểm | Thời gian |
|---|---|---|---|---|---|
| 23 | Mâm đĩa than | video | `pexels` | 0,893 | 106 / 720 giây |
| 146 | Điện Capitol | video | `pexels` | 0,855 | 256 / 480 giây |
| 162 | Tiệm đĩa có người mua | ảnh | `bing images` | 0,872 | 273 / 480 giây |
| 193 | Thẻ có dải từ | video | `pexels` | 0,818 | 110 / 480 giây |
| 157 | Đĩa LP cùng vỏ bìa | video | `serpapi` (YouTube) | 0,744 | 126 / 480 giây |

Mỗi lượt tìm video gửi 2 yêu cầu tới Pexels và giữ 8 ứng viên; không lần nào phải gửi lại. Mọi lời gọi YouTube đều không đăng nhập, không lần nào bị kiểm tra bot. Ngưỡng điểm tổng loại bốn clip lưu trữ thật vì hình mờ, mã thời gian in sẵn và độ phân giải thấp (0,44; 0,575; 0,568; 0,635); clip 0,635 là cảnh Tower Records năm 1984, và shot đó (162) kết thúc bằng một ảnh từ bài báo, mã `INSUFFICIENT_PROVENANCE`.

Lần chạy này lộ ra ba lỗi, đã sửa:

- **Hai lệnh chạy cùng lúc ghi đè lên nhau.** Ở shot 23, Muse gửi `shot.py judge` (loại một video) cùng lúc với `video_coarse.py` của video khác. Mỗi lệnh đọc cả file trạng thái, sửa rồi ghi lại cả file; bước chạy lâu hơn ghi sau và xoá mất phán quyết: kết quả có 1 video bị loại thay vì 2. Nay mỗi shot có một khoá lệnh (`shots/<shot>/command.lock`, giữ từ lúc lệnh đọc trạng thái tới khi tiến trình kết thúc). `judge`, `shortlist` và `status` chờ bước đang chạy xong rồi mới làm việc trên trạng thái bước đó để lại. Một bước thứ hai vẫn bị từ chối ngay với `step_running` như trước. Khoá của tiến trình đã chết, hoặc cũ hơn 10 phút, không còn hiệu lực.
- **SearXNG tắt giữa lượt.** Giữa shot 193 và shot 157, SearXNG ngừng chạy. Shot 157 được tìm chỉ bằng dự phòng SerpApi và Pexels, và kết quả không ghi điều đó. Nay khi không có gì nghe ở cổng của SearXNG, `search.py` tự khởi động nó (cùng script mà `doctor.py preflight` dùng) rồi hỏi lại các truy vấn của lượt. Câu trả lời của `search.py` và mục `search.<lane>.searxng` của kết quả ghi lượt nào SearXNG không trả lời và việc khởi động ra sao. Tắt: `searxng.autostart: false`. Bài thử không bao giờ chạy script khởi động thật (biến môi trường `SMF_NO_SEARXNG_START`): script đó dừng SearXNG đang chạy trước khi khởi động.
- **Thumbnail hỏng không nói vì sao.** Ở shot 162, cả 29 ảnh của hai engine lưu trữ (`wikicommons.images`, `openverse`) bị loại với `thumbnail_failed`, không kèm lý do. Nay lý do đi kèm (`thumbnail_failed:HTTP 429`), và `image_thumbs.py` trả `failed_why` đếm theo máy chủ và câu trả lời. Mỗi máy chủ nhận tối đa 4 yêu cầu cùng lúc; máy chủ trả 429 với `Retry-After` tới 3 giây được hỏi lại một lần sau khoảng chờ đó, còn không thì không bị hỏi nữa trong bước ấy.

Ảnh của Wikimedia hỏng vì skill gửi User-Agent kiểu trình duyệt, điều chính sách robot của Wikimedia cấm. Việc này đã sửa ở commit sau; xem mục "Wikimedia: hỏi bằng tên của skill". Lý do thumbnail của Openverse hỏng trên Muse chưa rõ (từ máy Windows chúng tải được); lần chạy tới sẽ ghi lý do.

Tên chương trình gửi tới Pexels trong header `User-Agent` nay là một tên chung (`stock-footage-search-script`), không còn chứa tên của skill.

## Chạy bài thử

```powershell
python tests/selftest.py
```

Cần PyYAML, Pillow và numpy. Không cần mạng, SearXNG hay ffmpeg.

## Đã kiểm chứng và chưa kiểm chứng

Đã chạy trên Windows với Python 3.13:

- 65 bài thử trong `tests/selftest.py`, gồm cả hai nhánh chạy từ đầu đến cuối: nhánh ảnh với một máy chủ SearXNG giả, nhánh video với yt-dlp và ffmpeg giả.
- Dự phòng SerpApi với dịch vụ thật: shot 85 của plan thật, SearXNG tắt. Lượt tìm gửi 2 truy vấn, nhận 40 video, giữ 8 ứng viên có đủ thời lượng và tên kênh; yt-dlp đọc được metadata của ứng viên đầu. Key không có trong đầu ra, file trạng thái hay cache. Trên Muse (commit `4fe26fc`), `doctor.py full` gọi được serpapi.com qua proxy của máy ảo: 20 kết quả trong 0,8 giây. Chưa có shot nào trên Muse cần đến dự phòng.
- Lỗi client sập trong yt-dlp mới chỉ được tái hiện bằng yt-dlp giả. Trên máy Windows, yt-dlp 2026.11.23 nhận được trang nhúng bình thường nên không sập; đường đi của lỗi được xác định bằng cách đọc mã nguồn bản đó.
- Trạng thái trên Muse ngày 02/12/2026 (commit `172987d`): YouTube từ chối IP của máy ảo (HTTP 429 và bot check), không đọc được siêu dữ liệu ổn định và không tải được đoạn nào. Mục `routes` của `doctor.py video` chưa chạy được lần nào trên Muse, vì bước đọc siêu dữ liệu đã bị từ chối trước.
- Đọc metadata thật của một video YouTube qua code của skill, và chọn đúng storyboard 320×180, 5 giây mỗi ô.
- Mở shot từ file `vs_sequence_plan.json` thật (201 shot).
- Phần chẩn đoán TLS của `doctor.py` (trực tiếp và qua một proxy CONNECT dựng tạm), và yt-dlp thật đọc metadata bằng kho chứng chỉ của máy.

Đã chạy trên một máy Muse (Linux, Python 3.12):

- `bootstrap.sh` và `update.py apply` chạy hết, các bài thử qua, skill được chép vào `custom-skills`.
- `apply_engines.py` trên instance thật: 67 engine đúng trạng thái (21 bật, 46 tắt). Đó là trước khi tắt `dailymotion`; cấu hình nay là 20 bật, 47 tắt và chưa chạy lại trên instance thật.
- Truy vấn ảnh và video qua SearXNG trả kết quả trong khoảng 3 giây, và chỉ các engine được nêu tên trả lời.
- yt-dlp qua được bước chứng chỉ TLS nhờ dùng kho chứng chỉ của máy. Máy Muse ra mạng qua một proxy ký lại TLS ("Hatch Sandbox Egress CA"); CA của proxy nằm trong file mà biến `SSL_CERT_FILE` trỏ tới.
- Tải một ảnh gốc thật (2,8 MB trong 2,4 giây).
- YouTube từ chối các client mặc định và `android_vr` từ IP của máy Muse (bot check), nhưng trả lời client `web_embedded` không cần đăng nhập: có định dạng tới 1080p và có storyboard.
- Với client `web_embedded`, skill tự chuyển sang nó sau bot check, tải được tấm storyboard (0,8 giây) và một đoạn video 5 giây ở 480p (17,9 giây). `doctor.py full` báo `problems` rỗng, cả hai nhánh `true`.

- Các lệnh ffmpeg thật của bước đọc frame và cắt clip: trích frame, ghép tấm frame, dò chỗ đổi cú máy, cắt H.264 (`youtube.ffmpeg_steps`).
- Một shot thật từ đầu đến cuối (`b003_u03_s03`, đầu ghi Sony Betamax): mọi lệnh trả `ok`, kết quả là một clip video, dùng 165 trong 480 giây.

Lần chạy đầu của shot đó cho clip chỉ 640×360 dù nguồn có 1080p, vì lần tải clip 1080p lỗi và skill lùi về cắt từ đoạn xem kỹ. Sau khi sửa, chạy lại trên Muse cho clip 1920×1080, không còn `fallback`, dùng 107 giây:

- ffmpeg mã hóa lại mỗi đoạn tải bằng một lượt H.264 nhanh, chất lượng cao (`video.section_encode`) thay cho mặc định chậm của nó; bước cắt clip được 120 giây thay vì 75. Trên Muse, một đoạn 5,5 giây mất 31 giây ở 1080p, 21 giây ở 720p, 14 giây ở 360p.
- Clip 1080p lỗi thì thử lại ở 720p trước khi lùi về đoạn xem kỹ, và kết quả ghi lý do ở `fallback_reason`.
- Clip chọn độ phân giải cao nhất trước; đoạn để đọc frame ưu tiên H.264. YouTube không có mọi độ phân giải ở H.264 (video đó có 360p và 720p, còn 480p chỉ có AV1).
- `doctor.py video --url URL` cho biết máy nhận được những định dạng nào và tải thử một đoạn ở từng độ phân giải. Trên Muse, client `web_embedded` nhận định dạng HLS (144p, 360p, 720p, 1080p, đều H.264) và bản 360p tải thẳng.

Một shot thật chỉ cho phép ảnh (`b004_u01_s04`, hộp băng cassette trắng hãng Nhật) cũng chạy trọn trên Muse: hai lượt tìm, tải ảnh gốc, đo chất lượng, chấm, kết quả là một ảnh 1600×1600 cùng một ảnh dự phòng, dùng 96 trong 180 giây. Một ảnh tải về không đọc được; lý do nay được ghi rõ là máy chủ trả về cái gì thay vì một thông báo lỗi nội bộ.

Một plan 5 shot chạy hết ở chế độ cả plan (`shot.py plan`), không lệnh nào lỗi: một shot `skipped`, một clip 1080p (shot hero), một ảnh bằng chứng từ Wikimedia Commons, hai shot không tìm được. Lần chạy đó lộ ba điểm yếu; cả ba đã sửa và đã chạy lại trên Muse với shot `b003_u03_s02`:

- Một số engine trả về kết quả không liên quan gì đến truy vấn (tranh mèo, ảnh hoàng hôn, người nổi tiếng), chiếm chỗ trên tấm thumbnail. Nay câu trả lời của một engine cho một truy vấn bị bỏ cả khi gần như không kết quả nào chứa từ nào của truy vấn; `search.py` và `doctor.py full` báo tỉ lệ này ở `on_topic`. Lần chạy lại chỉ ra thủ phạm: `bing images` trả 79 kết quả mà không cái nào đúng đề (`0/79`) cho ba truy vấn hẹp, trong khi với truy vấn thông thường nó đúng 11/12.
- Truy vấn mặc định ghép nguyên văn tên chủ thể với mô tả thời kỳ, ra những câu như "… early 1980s preferred". Nay chỉ lấy vế đầu của chủ thể và một năm.
- Một shot kết thúc ở giây 95 trong 480 dù còn ứng viên video chưa đọc. Nay `shot.py finish` từ chối khi chưa tìm được gì mà còn việc và còn giờ, nêu việc cần làm; ứng viên rõ ràng không hợp có thể loại theo tiêu đề bằng `shortlist --reject-rest`. Lần chạy lại kết thúc `exhausted` với mọi ứng viên đã được xử lý.

## Shot cần trang tài liệu

Shot mà plan đánh dấu là tài liệu (dự luật, trang bìa báo cáo, quảng cáo in, trang báo) được tìm thêm bằng một nguồn riêng: các trang scan trên archive.org, tìm theo chữ in trên trang. Skill hỏi API tìm toàn văn của archive.org, rồi hỏi tiếp trong từng tài liệu xem trang nào chứa các từ đó, và đưa ảnh của trang đó vào làm ứng viên (engine `archive.org text`). Truy vấn đầu tiên luôn là `doc_quote` của plan.

API này đọc truy vấn theo luật riêng, đo ngày 2026-12-01: nhiều từ viết liền là một cụm chính xác; mỗi từ đặt trong ngoặc kép riêng thì tất cả phải có trong cùng một tài liệu. `Copycode evaluation` không ra gì, còn `"Copycode" "evaluation"` ra 187 tài liệu. Skill tự viết lại truy vấn theo dạng đó và rút ngắn dần cho tới khi có kết quả; `text_search` trong câu trả lời của `search.py` cho biết dạng nào đã trả lời.

Trong một tài liệu, trang được chọn theo từ hiếm: một từ của truy vấn chỉ có ở vài trang thì chỉ ra đúng trang, còn từ có ở hàng trăm trang (số dự luật trong tập điều trần về chính dự luật đó) thì không nói lên gì. Các cách viết khác nhau do OCR của cùng một từ ("S. 1739", "S- 1739") được tính là một.

Đã chạy trên Muse với bốn shot của plan thật (`document_search` của doctor báo `ok`, tức API và ảnh trang đi qua được proxy của máy):

- "Radio Shack Realistic dual-cassette deck advertisement, $199.95 (1984)": tìm được đúng quảng cáo nguyên trang năm 1984 ("Only $199.95 at Radio Shack", Realistic SCT-70), in trong một cuốn lịch học của Memphis State University. Trang này đến từ truy vấn Muse tự viết ở lượt thứ ba, dùng 143 trong 180 giây; shot tài liệu nay được thêm 120 giây.
- "Text of 17 U.S.C. § 1008": tìm được trang U.S. Code in nguyên văn điều khoản, ở ngay lượt đầu.
- "Printed S. 1739, Home Audio Recording Act of 1985": trang in đầu của S. 1739, ở ngay lượt tìm đầu (52 trên 420 giây, điểm 0,91). Hai lần chạy trước đó không tìm được; lý do và cách sửa ở mục dưới.
- "1981 congressional bill on home video recording": trang in đầu của S. 1758, đề ngày 21/10/1981, ở ngay lượt tìm đầu (54 trên 300 giây, điểm 0,942). Lần chạy trước đó không tìm được, cùng lý do.

### Trang in của một dự luật

Bản in dự luật có trên archive.org, in lại trong tập điều trần về chính nó: S. 1739 ở trang scan 11 của tập năm 1986, S. 1758 (đề ngày 21/10/1981) ở trang scan 18 của tập năm 1982. Trước bản sửa, mọi truy vấn của Muse đều tìm ra đúng hai tập này nhưng không lần nào ra đúng trang, vì:

- Số dự luật và tên dự luật ở đầu trang in bằng chữ cỡ lớn, và OCR đọc sai chúng: "S. 1739" thành "e 1 739". Tìm "S. 1739" hay "Home Audio Recording Act" trong tập điều trần chỉ ra các trang lời khai nhắc tới dự luật (hơn 300 trang), không ra trang của chính dự luật.
- Dòng mở đầu in chữ thường, "Be it enacted by the Senate and House of Representatives…", thì OCR đọc đúng, và trong cả tập nó chỉ có ở đúng một trang.

Vì vậy với shot có chủ thể là dự luật hay đạo luật (tên chủ thể chứa "bill", "act", "S. 1739", "H.R. 4808"…), skill nay tự hỏi thêm `"Be it enacted"` bên trong mỗi tập tìm được và đưa các trang chứa cụm đó lên đầu. Tập nào có cụm đó ở quá 12 trang (một tập Congressional Record in nó dưới mọi dự luật) thì bỏ qua, vì ở đó nó không chỉ ra chỗ nào. Quy tắc nằm ở `image.text_search.starts` trong `config/engines.yml`, có thể thêm loại tài liệu khác.

Muse cũng có thể tự tìm bên trong một tập khi thấy đúng tập mà sai trang, không tốn lượt tìm nào:

```bash
bash run search.py --lane image --inside micro_IA41152836_0257 --queries '"Be it enacted"'
bash run search.py --lane image --inside i07 --leaves 9-16
```

Lệnh đầu tìm các trang của tập đó có in các từ đã cho; lệnh sau bày ra một dãy trang theo số trang scan. Tên tập lấy từ mục `volumes` trong câu trả lời của `search.py`, hoặc dùng mã một ứng viên thuộc tập đó.

Chạy trên Muse ở commit `2ea9988`, dùng nguyên các truy vấn mặc định của plan: ở cả hai shot, trang in dự luật là ứng viên đầu tiên của lượt tìm thứ nhất; Muse không cần viết truy vấn riêng, không cần lượt hai, không cần `--inside`, và lượt tìm không báo lỗi nào. Lệnh `--inside` mới chỉ được thử trên máy Windows với archive.org thật, chưa có shot nào trên Muse cần đến nó.

Mặt trái đã thấy: tập nào có "Be it enacted" ở ít trang cũng được đưa trang đó ra, kể cả tập không liên quan. Ở shot dự luật 1981, một tập về ghi âm điện thoại chiếm 5 trong 15 chỗ của tấm thumbnail. Muse phải đọc số dự luật trên trang để chọn; cả hai lần nó chọn đúng.

Câu trích không có nguyên văn trong tài liệu (ví dụ điều khoản được diễn đạt lại) thì phải dựa vào truy vấn Muse tự viết. Ảnh quét từ vi phim của các tập điều trần giữ được ít chi tiết hơn kích thước tệp: trang S. 1739 đo được 611 điểm ảnh ở cạnh ngắn, trang S. 1758 được 879, trong khi tệp rộng hơn 2600; skill ghi nhận bằng mã mềm `SOFT_UPSCALED`, không loại. Sách còn bản quyền chỉ cho mượn trên archive.org bị bỏ qua, vì trang của chúng không tải được.

Giới hạn đã biết:
- Phụ đề YouTube không phải lúc nào cũng lấy được từ máy Muse. Ngày 01/12/2026 YouTube trả 429; ngày 03/12/2026, trong một shot, 2 trong 4 lần lấy được (xem mục shot 25: một nguyên nhân là skill lấy nhầm bản dịch máy, đã sửa). Bước phụ đề báo `unavailable` khi không tải được, nên shot vẫn chạy.
- Chạy nhiều shot liên tiếp trên một máy làm các engine bị giới hạn tần suất và SearXNG tạm ngưng chúng: đến shot thứ năm, 7 trong 13 engine ảnh không trả lời. Các truy vấn của một lượt nay được gửi lần lượt, cách nhau một giây, thay vì cùng lúc.

Chưa chạy:

- Shot có cả hai nhánh mà video không đạt rồi ảnh đạt.
- Shot kết thúc vì hết giờ.
- Các mức thời gian trong `config/thresholds.yml` là ước tính. `doctor.py full` ghi số đo thật vào `measured.json`.
