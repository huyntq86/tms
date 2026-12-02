import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:geolocator/geolocator.dart';
import 'package:image_picker/image_picker.dart';

/// Vị trí đã lấy được (có cờ GPS giả để server đánh dấu cần xem xét).
class Fix {
  Fix(this.lat, this.lng, this.accuracy, this.mocked);
  final double lat;
  final double lng;
  final double accuracy;
  final bool mocked;

  Map<String, dynamic> toJson() => {'lat': lat, 'lng': lng, 'accuracy_m': accuracy, 'mock_location': mocked};
}

class LocationUnavailable implements Exception {
  LocationUnavailable(this.message);
  final String message;
  @override
  String toString() => message;
}

class Device {
  /// Lấy vị trí hiện tại. Ném LocationUnavailable với thông điệp tiếng Việt nếu bị chặn quyền / tắt GPS.
  static Future<Fix> location() async {
    if (!await Geolocator.isLocationServiceEnabled()) {
      throw LocationUnavailable('Hãy bật GPS (Vị trí) trên điện thoại');
    }
    var perm = await Geolocator.checkPermission();
    if (perm == LocationPermission.denied) perm = await Geolocator.requestPermission();
    if (perm == LocationPermission.denied || perm == LocationPermission.deniedForever) {
      throw LocationUnavailable('Ứng dụng chưa được cấp quyền vị trí (Cài đặt > Ứng dụng > TMS > Quyền)');
    }
    final p = await Geolocator.getCurrentPosition(
      locationSettings: const LocationSettings(accuracy: LocationAccuracy.high, timeLimit: Duration(seconds: 20)),
    );
    return Fix(p.latitude, p.longitude, p.accuracy, p.isMocked);
  }

  /// Vị trí nếu lấy được, không thì null (dùng cho mốc chuyến: không chặn tài xế khi GPS chập chờn).
  static Future<Fix?> tryLocation() async {
    try {
      return await location();
    } catch (_) {
      return null;
    }
  }

  static final _picker = ImagePicker();

  /// Chụp ảnh (nén ~1600px) -> đường dẫn file, null nếu tài xế hủy.
  /// Chọn nhiều ảnh trong thư viện.
  static Future<List<String>> pickImages() async {
    final xs = await _picker.pickMultiImage(imageQuality: 70, maxWidth: 1600);
    return [for (final x in xs) if (File(x.path).existsSync()) x.path];
  }

  /// Chọn tệp hồ sơ (PDF, ảnh) trong máy; tối đa 10 MB (giới hạn máy chủ) mỗi tệp.
  static Future<List<String>> pickFiles() async {
    final r = await FilePicker.platform.pickFiles(
      allowMultiple: true,
      type: FileType.custom,
      allowedExtensions: const ['pdf', 'jpg', 'jpeg', 'png', 'webp'],
    );
    if (r == null) return const [];
    return [
      for (final f in r.files)
        if (f.path != null && File(f.path!).existsSync() && File(f.path!).lengthSync() <= 10 * 1024 * 1024) f.path!
    ];
  }

  static Future<String?> takePhoto({bool gallery = false}) async {
    final x = await _picker.pickImage(
      source: gallery ? ImageSource.gallery : ImageSource.camera,
      imageQuality: 70,
      maxWidth: 1600,
    );
    if (x == null) return null;
    return File(x.path).existsSync() ? x.path : null;
  }
}
