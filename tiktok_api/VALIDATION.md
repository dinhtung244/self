# Nhật ký xác thực — 09/12/2026 (giờ Việt Nam)

## Ba sản phẩm thành công

Cả ba đọc bằng httpx trực tiếp, sau đó crawler ghi `product.json`, `raw.json`,
HTML và tải file ảnh. Không dùng dữ liệu từ kết quả tìm kiếm làm thông tin sản phẩm.

| URL thật | Giá snapshot | Mô tả | File ảnh hợp lệ | SKU |
| --- | --- | ---: | ---: | ---: |
| https://shop.tiktok.com/vn/pdp/1736500203400889597 | 113.692₫ | 1.251 ký tự | 20 | 15 |
| https://shop.tiktok.com/vn/pdp/1737487989633615526 | 67.392₫ | 1.232 ký tự | 7 | 1 |
| https://shop.tiktok.com/vn/pdp/1730339717680040451 | 128.500₫ | 2.665 ký tự | 11 | 3 |

Đã dùng `sips` trên macOS để giải mã toàn bộ 38 file ảnh và kiểm tra SHA-256 khớp
manifest. Không có lỗi giải mã. JSON giữ rating/review, shop, video khi có.
Wax Care không có giá gốc nên `price_original: null`.

Đợt probe áo S082 đầu tiên ghi nhận giá `102.571₫`; lần chạy CLI sau đó là
`113.692₫`. Giữ nguyên snapshot cuối của CLI cùng raw tương ứng, không suy diễn
nguyên nhân khác giá. Các kết quả khác đều có thời gian UTC trong `captured_at`.

Nguồn tìm URL:

- [L’s Store — bài đăng có link sản phẩm](https://www.fashionshops10.com/VN/Ho-Chi-Minh-City/540848345787987/L%27s-Store).
- [Bách Việt Books — trang giới thiệu có link TikTok](https://bachvietbooks.com.vn/blogs/gioi-thieu-sach/sach-to-mau-nhung-khong-chi-to-mau).
- [Phụ Kiện Ô Tô — bài đăng có link Wax Care](https://www.autoyas.com/VN/Long-Th%C3%A0nh/430582630149537/%C4%90%E1%BB%93-Ch%C6%A1i-Ph%E1%BB%A5-Ki%E1%BB%87n-%C3%94-T%C3%B4-%C4%90%E1%BB%8Bnh-Qu%C3%A1n-%C4%90%E1%BB%93ng-Nai).

## Các ca không thành công

| Đầu vào | Quan sát thật | Xử lý |
| --- | --- | --- |
| `shop.tiktok.com/vn/pdp/vo-bao-ve-tai-nghe-justicase-cho-airpods-1-4-hoa-tiet-meo/1731173056297142595` | HTTP 200, Security Check, không có JSON sản phẩm | Dừng, không retry hoặc thử vượt challenge |
| `shop.tiktok.com/vn/pdp/giay-cau-long-nam-nu-kawasaki-k2b31-c32016-thoang-khi/1732270227433686258` | HTTP 200, Security Check | Dừng |
| `shop.tiktok.com/vn/pdp/1737437068205459163` | Có JSON nhúng, error_code `23002002`, `get product detail not exist` | `PRODUCT_UNAVAILABLE`; không dùng tên từ URL hay bài quảng cáo |
| `shop.tiktok.com/vn/pdp/1737822798001964718` | HTTP 200, Security Check | Dừng |
| `shop.tiktok.com/vn/pdp/1733774092237374720` | HTTP 200, Security Check | Dừng |
| `shop.tiktok.com/vn/pdp/1737659613473113123` | CLI thực tế nhận HTTP 200, Security Check | `CAPTCHA_BLOCKED`, đã lưu `error.json`, HTML và raw null |
| `vt.tiktok.com/ZS9Bk1XTFQv3B-29yKj/` | Redirect về trang chủ, sau đó HTML SlardarWAF | Không có PDP; bổ sung nhận diện WAF để dừng rõ ràng |
| `vt.tiktok.com/ZSHpmH4KFkb3C-64Z2D/` | Probe HEAD redirect về trang chủ | Không coi là link PDP hợp lệ; CLI resolve bằng GET |
| `vt.tiktok.com/ZSbES8nu9/` | GET 301 tới bài đăng ảnh `@nhatchugiulai/photo/7691658127787199764`; HTTP không có JSON PDP | Playwright đọc công khai, vẫn là bài đăng; `SHORT_LINK_UNRESOLVED` |
| `vm.tiktok.com/ZS9JsPd5kQ7Hw-xWu0T/` | GET 302 về trang chủ; browser kết thúc `/explore` | `SHORT_LINK_UNRESOLVED`, không tự gán ID sản phẩm |

Các probe ban đầu giữ tại `research/probe-*.html`. Các lượt CLI giữ lỗi trong
`output/<id hoặc unresolved-hash>/error.json`, có redirect chain, mã HTTP và thời gian.
Không chạy lại các URL đã gặp CAPTCHA/WAF.

Nguồn bổ sung: [sản phẩm mẫu Rainfetch](https://apify.com/rainfetch/tiktok-shop-product-scraper),
[sản phẩm mẫu Kawasaki](https://apify.com/luzivanlt/tiktok-shop-scraper),
[bài đăng thời trang có nhiều link](https://www.beautynailhairsalons.com/VN/Ti%C3%AAn-Y%C3%AAn/121041997757684/Ho%C3%A0i-Thu-shop-%C4%91%E1%BB%93-n%E1%BB%AF),
[Moneyveo có link CeraVe](https://moneyveo.vn/vi/promoactionnews/details/uu-dai-veoshopping-tiktokshop/),
[bài đăng chứa vt đã kiểm tra](https://tikwm.com/video/7691658127787199764.html),
[trang công bố vm đã kiểm tra](https://congdoanaeon.vn/tiktok-2026-1/).

## Kiểm thử hồi quy

`python -m unittest discover -s tests -v`: 8 tests pass.

Bao gồm dữ liệu thật của 3 sản phẩm, mô tả list không bị mất, SKU, giá gốc thiếu là
null, chống chọn nhầm ID, nhận diện challenge HTTP 200, lỗi upstream, các dạng URL,
và redirect vt/vm qua mock transport. Mock chỉ kiểm tra logic, không tính là bằng
chứng crawler lấy được sản phẩm thật qua short link.

Kết luận có giới hạn: POC đã đạt tên, giá, mô tả và ảnh trên ba PDP Việt Nam thật.
Chưa xác nhận luồng thành công từ short link sản phẩm còn hiệu lực; chưa xác nhận
Playwright lấy thành công PDP khi HTTP bị thiếu dữ liệu. CAPTCHA không được vượt qua.
