# shot_media_finder

Skill cho Muse. Nhận JSON của một shot trong visual plan, tìm một đoạn video thật. Không đạt thì tìm một ảnh thật. Vẫn không đạt thì báo không tìm được, kèm lý do.

Muse đọc hình và chấm điểm. Script lo phần còn lại: tìm qua SearXNG, lọc, tải bằng yt-dlp, cắt bằng ffmpeg, đo chất lượng, tính giờ và ghi kết quả. Quy trình Muse phải theo nằm trong [SKILL.md](SKILL.md).

## Cấu trúc

| Thư mục / file | Nội dung |
|---|---|
| `SKILL.md`, `skill.yaml` | Quy trình và metadata theo định dạng của Muse (SKILL.md không có frontmatter) |
| `config/engines.yml` | Địa chỉ SearXNG, danh sách engine bật/tắt, nhóm engine theo lượt, số kết quả mỗi engine |
| `config/blocklist.yml` | Domain, kênh YouTube, từ khóa tiêu đề bị loại |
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
4. Chạy `doctor.py full`: đối chiếu registry của SearXNG, một truy vấn ảnh, một truy vấn video, thử YouTube (metadata, storyboard, tải đoạn 5 giây), đo thời gian thật.

Trong báo cáo, `problems` phải rỗng và `registry.pass` phải là `true`. Mục `youtube` cho biết YouTube có chặn IP của máy không, và chặn ở bước nào.

## Giao một shot

```text
Dùng skill shot_media_finder (đọc ~/workspace/custom-skills/shot_media_finder/SKILL.md) để tìm media cho shot trong file <đường dẫn JSON>. Cuối cùng in nguyên văn JSON kết quả.
```

File đầu vào là một shot như trong `vs_sequence_plan.json`, hoặc dạng bọc:

```json
{ "shot": { "shot_id": "…" }, "unit_context": { "must_avoid": [], "must_preserve": [] }, "exclude_media": [], "time_limit_s": 480 }
```

Nếu đưa cả plan, Muse dùng `shot.py plan --plan <file>` để lấy shot kế tiếp (shot `hero` trước) và làm từng shot một.

Kết quả nằm ở `~/workspace/shotfinder-out/<shot_id>/result.json`, cùng thư mục với `clip.mp4` hoặc file ảnh.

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
| `config.local.yml` | Ghi đè bất kỳ khóa nào của `config/*.yml`, ví dụ giới hạn thời gian hoặc đường dẫn ffmpeg |
| `proxies.txt` | Mỗi dòng một proxy (`socks5://user:pass@host:port`). Chỉ dùng cho yt-dlp khi YouTube chặn |
| `cookies.txt` | Cookie YouTube dạng Netscape. Nên dùng tài khoản phụ |

## Chạy bài thử

```powershell
python tests/selftest.py
```

Cần PyYAML, Pillow và numpy. Không cần mạng, SearXNG hay ffmpeg.

## Đã kiểm chứng và chưa kiểm chứng

Đã chạy trên Windows với Python 3.13:

- 20 bài thử trong `tests/selftest.py`, gồm cả hai nhánh chạy từ đầu đến cuối: nhánh ảnh với một máy chủ SearXNG giả, nhánh video với yt-dlp và ffmpeg giả.
- Đọc metadata thật của một video YouTube qua code của skill, và chọn đúng storyboard 320×180, 5 giây mỗi ô.
- Mở shot từ file `vs_sequence_plan.json` thật (201 shot).

Chưa chạy:

- Chưa có gì chạy trên Linux hay trên máy Muse.
- Các lệnh ffmpeg thật (trích frame, dò chỗ đổi cú máy, cắt) và lệnh tải đoạn thật của yt-dlp.
- `install_searxng.sh`, `searxng_start.sh`, `bootstrap.sh` mới chỉ được kiểm tra cú pháp.
- `apply_engines.py` mới chạy trên một file settings mẫu, chưa chạy trên instance thật.
- Tham số `engines=` của SearXNG được giả định là chọn đúng các engine nêu tên. `doctor.py full` sẽ cho thấy điều này qua số kết quả của từng engine.
- Các mức thời gian trong `config/thresholds.yml` là ước tính. `doctor.py full` ghi số đo thật vào `measured.json`.
