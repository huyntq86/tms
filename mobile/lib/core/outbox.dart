import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'api_client.dart';

/// Hàng đợi gửi sau khi mất mạng (mốc chuyến, sự cố, chi phí...).
/// Mỗi mục giữ nguyên Idempotency-Key và đường dẫn ảnh đã chụp -> gửi lại không bị trùng.
class Outbox {
  Outbox(this.api, [FlutterSecureStorage? s]) : _s = s ?? const FlutterSecureStorage();

  final ApiClient api;
  final FlutterSecureStorage _s;
  static const _k = 'outbox:v1';
  bool _flushing = false;

  Future<List<Map<String, dynamic>>> items() async {
    final raw = await _s.read(key: _k);
    if (raw == null) return [];
    return (jsonDecode(raw) as List).cast<Map<String, dynamic>>();
  }

  Future<void> _save(List<Map<String, dynamic>> list) => _s.write(key: _k, value: jsonEncode(list));

  Future<int> count() async => (await items()).length;

  /// Gửi ngay; nếu mất mạng thì xếp hàng và trả về null (giao diện báo "đã lưu, sẽ gửi khi có mạng").
  /// Lỗi nghiệp vụ (409/422...) ném ra để tài xế sửa.
  Future<Map<String, dynamic>?> send(String label, String path, Map<String, dynamic> body, String key,
      {List<String> photos = const []}) async {
    final item = {'label': label, 'path': path, 'body': body, 'key': key, 'photos': photos, 'at': DateTime.now().toUtc().toIso8601String()};
    try {
      return await _deliver(item);
    } on NetworkException {
      final list = await items();
      list.add(item);
      await _save(list);
      return null;
    }
  }

  Future<Map<String, dynamic>> _deliver(Map<String, dynamic> item) async {
    final body = Map<String, dynamic>.from(item['body'] as Map);
    final photos = (item['photos'] as List).cast<String>();
    if (photos.isNotEmpty) {
      final ids = <int>[...((body['photo_ids'] as List?) ?? const []).cast<int>()];
      for (final p in photos) {
        final up = await api.uploadFile(p);
        ids.add(up['id'] as int);
      }
      body['photo_ids'] = ids;
      // ảnh đã lên server: lưu lại id để lần gửi lại không upload trùng
      item['body'] = body;
      item['photos'] = <String>[];
    }
    // thời điểm thực tế tài xế bấm (server đánh dấu "gửi trễ" nếu quá ngưỡng)
    body.putIfAbsent('client_at', () => item['at']);
    return api.post(item['path'] as String, body: body, idempotencyKey: item['key'] as String);
  }

  /// Gửi lại các mục đang chờ. Trả về danh sách lỗi nghiệp vụ (mục lỗi bị bỏ khỏi hàng đợi).
  Future<List<String>> flush() async {
    if (_flushing) return [];
    _flushing = true;
    final errors = <String>[];
    try {
      final list = await items();
      final remain = <Map<String, dynamic>>[];
      var offline = false;
      for (final it in list) {
        if (offline) {
          remain.add(it);
          continue;
        }
        try {
          await _deliver(it);
        } on NetworkException {
          offline = true;
          remain.add(it);
        } on ApiException catch (e) {
          errors.add('${it['label']}: ${e.fullMessage}');
        }
      }
      await _save(remain);
    } finally {
      _flushing = false;
    }
    return errors;
  }
}
