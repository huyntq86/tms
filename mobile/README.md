# DAPMS Driver – ứng dụng Flutter cho tài xế (M08)

Android/iOS. Chức năng: đăng nhập, trang chủ (xe mặc định, công tháng tạm tính/đã duyệt), check-in và đổi xe
(lý do bắt buộc), nhập nhiều dòng sản lượng (giá tạm tính lấy từ API), gửi duyệt / sửa bản bị trả lại,
lịch sử theo tháng, tiền công cá nhân (tạm tính / đã chốt).

## Khởi tạo lần đầu

Thư mục này chỉ chứa mã nguồn `lib/`, `test/` và `pubspec.yaml`. Sinh phần native Android/iOS bằng:

```bash
cd mobile
flutter create --platforms=android,ios --org vn.dapms --project-name dapms_driver .
flutter pub get
```

`flutter create` không ghi đè `lib/` đã có.

Sau đó:

1. **Android** – thêm quyền mạng cho bản release trong `android/app/src/main/AndroidManifest.xml`
   (trong thẻ `<manifest>`):
   ```xml
   <uses-permission android:name="android.permission.INTERNET"/>
   ```
   `flutter_secure_storage` cần `minSdkVersion 23` trở lên (`android/app/build.gradle`).
2. **iOS** – nếu thử với máy chủ dev chạy `http://` thì thêm ngoại lệ ATS trong `ios/Runner/Info.plist`.
   Staging và production bắt buộc dùng HTTPS.

## Chạy

```bash
# Android emulator truy cập backend trên máy dev qua 10.0.2.2
flutter run --dart-define=API_BASE_URL=http://10.0.2.2:8000
# Staging / production
flutter build apk --release --dart-define=API_BASE_URL=https://tms.example.com
flutter build ipa --release --dart-define=API_BASE_URL=https://tms.example.com
```

Tài khoản demo (sau khi chạy `flask seed-demo` ở backend): `taixe1` / `Demo@123`.

## Thiết kế chính

| Yêu cầu | Cách làm |
| --- | --- |
| Token lưu an toàn (M08-01) | Refresh token nằm trong `flutter_secure_storage` (Keychain/Keystore); access token chỉ ở RAM; không lưu mật khẩu |
| Hết phiên | 401 → tự refresh một lần (single-flight vì refresh token xoay vòng); thất bại → quay về đăng nhập |
| Không tạo công trùng khi mất mạng (M08-07, T11) | Check-in, gửi duyệt, thêm dòng đều gửi `Idempotency-Key`. Key được giữ lại (check-in và gửi duyệt giữ cả khi tắt app) đến khi server trả kết quả, nên bấm "Thử lại" không tạo bản ghi mới |
| Tiền do server tính (BR07) | App chỉ gửi loại công, khu vực, số lượng; đơn giá và thành tiền lấy từ API |
| Ngày công | Server xác định theo giờ Việt Nam; app không gửi ngày |

## Cấu trúc

```
lib/
  config.dart              API_BASE_URL, timeout, số lần retry
  core/api_client.dart     HTTP + xác thực + refresh + retry + lỗi chuẩn
  core/session.dart        trạng thái đăng nhập, danh mục (AppScope)
  core/pending_store.dart  giữ Idempotency-Key của thao tác chưa xong
  core/format.dart         định dạng tiền VND / ngày
  models.dart
  screens/                 login, home (3 tab), today, history, payroll
  widgets/                 attendance_editor, add_line_sheet, common
```

## Kiểm thử

```bash
flutter analyze
flutter test
```
