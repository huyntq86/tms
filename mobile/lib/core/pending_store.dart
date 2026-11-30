import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:uuid/uuid.dart';

/// Giữ Idempotency-Key của thao tác chưa xác nhận thành công (kể cả khi app bị tắt),
/// để lần gửi lại dùng đúng key cũ -> server không tạo bản ghi trùng (M08-07, T11).
class PendingStore {
  PendingStore([FlutterSecureStorage? storage]) : _s = storage ?? const FlutterSecureStorage();

  final FlutterSecureStorage _s;
  static const _uuid = Uuid();

  Future<String> keyFor(String action) async {
    final k = 'idem:$action';
    final existing = await _s.read(key: k);
    if (existing != null) return existing;
    final fresh = _uuid.v4();
    await _s.write(key: k, value: fresh);
    return fresh;
  }

  Future<void> done(String action) => _s.delete(key: 'idem:$action');

  static String newKey() => _uuid.v4();
}
