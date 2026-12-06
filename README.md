# Tin Nhanh Chính Thống

Ứng dụng tổng hợp tin tức **trong nước và quốc tế** chỉ từ các nguồn chính thống, cập nhật **theo thời gian thực**.

## Chạy ứng dụng

Cần Python 3.8 trở lên. **Không cần cài thêm thư viện nào.**

- **Cách 1:** bấm đúp vào `start.bat`
- **Cách 2:** mở PowerShell trong thư mục này rồi chạy:

```powershell
python server.py
```

Trình duyệt sẽ tự mở `http://127.0.0.1:8686`. Bấm `Ctrl+C` trong cửa sổ dòng lệnh để dừng.

Một số tùy chọn:

| Lệnh | Tác dụng |
|---|---|
| `python server.py --port 9000` | Đổi cổng |
| `python server.py --host 0.0.0.0` | Cho phép điện thoại trong cùng mạng Wi-Fi mở `http://<IP máy tính>:8686` |
| `python server.py --no-browser` | Không tự mở trình duyệt |

## Đưa lên mạng để mở bằng điện thoại (không cần bật máy tính)

Ứng dụng chạy miễn phí trên **[Render](https://render.com)**:
- gói Free, không cần thẻ ngân hàng;
- máy chủ đặt tại Singapore;
- mã nguồn lấy từ một kho **GitHub** công khai.

Sau khi xong, anh/chị có đường link dạng `https://tin-nhanh.onrender.com` để gửi qua Zalo hay Messenger rồi mở bằng điện thoại.

1. Bấm đúp `dua-len-mang.bat` (hoặc chạy `python deploy_render.py`).
2. Cửa sổ đăng nhập **GitHub** hiện ra. Đăng nhập, hoặc bấm *Sign up* để tạo tài khoản nếu chưa có. Sau đó gõ `c` để xác nhận. Công cụ sẽ tự tạo kho `tin-nhanh` và đưa mã lên.
3. Lần đầu, công cụ mở trang Render. Làm tiếp như sau:
   - đăng nhập Render bằng GitHub;
   - kiểm tra gói là **Free**, rồi bấm **Deploy Blueprint**;
   - đợi 3–5 phút; đường link hiện ở trang dịch vụ `tin-nhanh`.

Trên điện thoại, chọn **Thêm vào màn hình chính** để dùng như một ứng dụng có biểu tượng riêng. Trên Android, mở menu ⋮; trên iPhone, dùng nút Chia sẻ.

Lưu ý:
- **Gói Free của Render cho máy chủ ngủ sau 15 phút không có ai truy cập.** Lần mở sau phải chờ khoảng 1 phút, và trong lúc ngủ thì máy chủ không quét tin. Vì vậy `render.yaml` đặt sẵn `KEEP_AWAKE=1`: máy chủ tự gọi chính nó mỗi 10 phút để luôn thức và quét tin liên tục.
  - Chạy cả tháng hết khoảng 744 giờ, vẫn trong hạn mức miễn phí 750 giờ/tháng.
  - Hạn mức này dùng chung cho cả tài khoản, nên khi đã giữ thức thì đừng chạy thêm dịch vụ Free khác.
  - Muốn tắt, đổi `KEEP_AWAKE` thành `0` trong mục *Environment* của dịch vụ trên Render.
- **Cập nhật:** sửa mã hoặc `sources.json` xong, chạy lại `dua-len-mang.bat`. Render tự cập nhật sau vài phút, đường link giữ nguyên.
- **Đọc bài khi chạy trên Render:** máy chủ đặt ở Singapore. Nếu tòa soạn nào chặn truy cập từ nước ngoài thì bài của tòa soạn đó hiện nút *Đọc tại …* thay cho nội dung đầy đủ.
- **Đăng nhập:** công cụ không in ra và không tự lưu mật khẩu hay token. Việc đăng nhập do Git Credential Manager của Windows đảm nhận, như khi dùng lệnh `git` bình thường.
- **Dịch vụ khác:** `Dockerfile` cũng dùng được cho Koyeb hay máy chủ VPS riêng. Máy chủ tự đọc cổng từ biến môi trường `PORT`.

## Tính năng

- **Tin nóng**: tự động gom các bài nói về cùng một sự kiện từ nhiều tòa soạn. Sự kiện có từ 2 nguồn độc lập trở lên mới được đưa vào mục này. Sự kiện có từ 3 nguồn trở lên trong vòng 4 giờ được gắn nhãn **NÓNG**, hiện trên dải đỏ đầu trang và có thể phát thông báo kèm âm báo.
- **Cập nhật nhanh**: mỗi nguồn được quét 45–90 giây một lần (có ETag/Last-Modified và gzip để nhẹ băng thông). Tin mới được **đẩy ngay** tới trình duyệt qua Server-Sent Events, không cần tải lại trang.
- **Mới nhất / Trong nước / Quốc tế**: dòng thời gian theo giờ đăng. Tin tiếng Anh có nút *Dịch sang tiếng Việt*.
- **Đọc bài ngay trong ứng dụng**: bấm vào tin là bài hiện ra ngay trong tab đang xem, không mở tab mới và không chuyển sang trang khác.
  - Máy chủ tải bài từ đúng tên miền chính thức của tòa soạn và chỉ giữ chữ, ảnh, chú thích ảnh. Nội dung để nguyên văn, có ghi nguồn và liên kết tới bài gốc.
  - Nút **Quay lại** của điện thoại hay trình duyệt (hoặc phím `Esc`) đưa về đúng chỗ đang xem trong danh sách.
  - Có nút đổi cỡ chữ, chia sẻ, dịch (với tin tiếng Anh), mở bài gốc, và danh sách các báo khác cùng đưa tin.
  - Vẫn muốn mở bài gốc ở tab mới thì giữ `Ctrl` khi bấm (hoặc bấm chuột giữa).
  - BBC, Sky News, France 24 và The New York Times không cho tải bài tự động. Với các nguồn này, ứng dụng hiện tiêu đề, tóm tắt, nút *Đọc tại …* và bài cùng sự kiện từ các báo khác.
- **Bộ lọc**: theo ngôn ngữ, theo từng nguồn, hoặc *chỉ tin đã xác thực chéo*. Tìm kiếm không cần gõ dấu (phím tắt `/`).
- **Nguồn & kiểm duyệt**: xem quy trình kiểm duyệt và tình trạng từng nguồn trực tiếp (hoạt động/lỗi, số tin, độ trễ phát hiện, số bài bị loại).
- Giao diện sáng/tối, dùng tốt trên điện thoại, đánh dấu tin đã đọc, lưu tin vào `data/cache.json` để mở lại có tin ngay.
- Trên điện thoại: nút chia sẻ bài báo qua Zalo/Messenger, cài lên màn hình chính như ứng dụng, và tự kết nối lại khi mở máy sau lúc khóa màn hình hoặc mất mạng.

## Quy trình kiểm duyệt

1. **Danh sách trắng**: chỉ lấy từ nguồn trong `sources.json`: 14 cơ quan báo chí được cấp phép tại Việt Nam (VnExpress, Tuổi Trẻ, Thanh Niên, Dân Trí, VietnamPlus/TTXVN, Nhân Dân, Báo Điện tử Chính phủ, VTV, VietNamNet, VTC News, Tiền Phong, Công an Nhân dân, SGGP, VnEconomy) và 15 cơ quan báo chí, hãng tin quốc tế (BBC, The Guardian, Al Jazeera, NYT, NPR, CBS, CNBC, DW, France 24, Euronews, Sky News, CNA, The Straits Times, ABC Australia, UN News). Không lấy từ mạng xã hội hay trang không rõ nguồn.
2. **Xác minh tên miền**: mỗi bài phải trỏ về đúng tên miền chính thức của tòa soạn, nếu không sẽ bị loại.
3. **Kiểm tra dữ liệu**: bắt buộc có tiêu đề, liên kết hợp lệ và giờ đăng. Bỏ tin cũ hơn 72 giờ. Giờ đăng ở tương lai được thay bằng giờ phát hiện.
4. **Làm sạch nội dung**: bỏ toàn bộ HTML/script, chỉ hiển thị văn bản thuần. Khi đọc bài, máy chủ chỉ tải trang thuộc tên miền của nguồn (kể cả khi trang chuyển hướng) và chỉ trả về chữ cùng địa chỉ ảnh, không chạy mã của trang.
5. **Xác thực chéo**: đối chiếu tiêu đề giữa các tòa soạn để biết bao nhiêu nguồn độc lập cùng đưa một tin.

> Ứng dụng không tự viết hay biên tập tin. Độ tin cậy dựa trên trách nhiệm pháp lý của tòa soạn và việc đối chiếu chéo. Nội dung thuộc bản quyền của tòa soạn gốc. Khi đọc trong ứng dụng, bài được tải trực tiếp từ trang của tòa soạn và trình bày lại nguyên văn, luôn ghi nguồn và có liên kết tới bài gốc. Nên dùng cho mục đích cá nhân; nếu định chia sẻ ứng dụng rộng rãi cho công chúng, hãy xem điều khoản sử dụng của từng tòa soạn.

## Thêm hoặc bớt nguồn

Sửa `sources.json` rồi khởi động lại. Mỗi nguồn cần có `id`, `name`, `region` (`vn`/`intl`), `lang`, `domains` (tên miền chính thức) và danh sách `feeds` (địa chỉ RSS + `section`: `latest`, `domestic` hoặc `world`). Đặt `"enabled": false` để tạm tắt một nguồn. Chỉ nên thêm cơ quan báo chí được cấp phép.

## Cấu trúc thư mục

```
server.py        Máy chủ: quét RSS, kiểm duyệt, gom nhóm sự kiện, đọc bài, API + SSE
sources.json     Danh sách trắng nguồn tin
public/          Giao diện web (index.html, app.js, style.css)
data/cache.json  Bộ nhớ đệm tin (tự tạo)
start.bat        Chạy nhanh trên Windows
Dockerfile       Chạy trên máy chủ đám mây
render.yaml      Cấu hình Render (gói Free, Singapore, giữ máy chủ luôn thức)
deploy_render.py, dua-len-mang.bat   Đưa ứng dụng lên GitHub + Render
```
