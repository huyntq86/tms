import 'package:google_mlkit_text_recognition/google_mlkit_text_recognition.dart';
import 'package:image_picker/image_picker.dart';

import 'api_client.dart';

/// Kết quả đọc chứng từ: các ô điền sẵn, ô máy chưa chắc, cảnh báo kiểm tra chéo và ảnh đã chụp.
class DocReadResult {
  DocReadResult(this.fields, this.lowConfidence, this.warnings, this.photoPath, this.source);
  final Map<String, dynamic> fields;
  final Set<String> lowConfidence;
  final List<String> warnings;
  final String photoPath;
  final String source;
}

/// Chụp (hoặc chọn) hóa đơn: nhận dạng chữ ngay trên máy rồi gửi máy chủ phân tích để điền form.
/// Máy chủ bật dịch vụ AI thì đọc thẳng ảnh (chính xác hơn); không thì dùng chữ điện thoại nhận dạng.
Future<DocReadResult?> scanDocument(ApiClient api, {String kind = 'invoice', bool camera = true}) async {
  final x = await ImagePicker()
      .pickImage(source: camera ? ImageSource.camera : ImageSource.gallery, imageQuality: 88, maxWidth: 2200);
  if (x == null) return null;
  var text = '';
  final rec = TextRecognizer(script: TextRecognitionScript.latin);
  try {
    final r = await rec.processImage(InputImage.fromFilePath(x.path));
    text = r.blocks.map((b) => b.lines.map((l) => l.text).join('\n')).join('\n');
  } catch (_) {
    // không nhận dạng được trên máy: máy chủ vẫn có thể đọc ảnh
  } finally {
    rec.close();
  }
  final r = await api.multipart('/api/v1/doc-read',
      filePath: x.path, fields: {'kind': kind, 'text': text}, timeout: const Duration(seconds: 90));
  final conf = (r['confidence'] as Map?)?.cast<String, dynamic>() ?? {};
  return DocReadResult(
    (r['fields'] as Map).cast<String, dynamic>(),
    {for (final e in conf.entries) if (e.value == 'low') e.key},
    ((r['warnings'] as List?) ?? const []).map((e) => '$e').toList(),
    x.path,
    '${r['source'] ?? ''}',
  );
}
