import 'package:flutter/material.dart';
import 'package:google_mlkit_text_recognition/google_mlkit_text_recognition.dart';
import 'package:image_picker/image_picker.dart';

/// Số container chuẩn ISO 6346: 3 chữ chủ sở hữu + U/J/Z + 6 số + 1 số kiểm tra.
class ContainerNo {
  static const _letters = {
    'A': 10, 'B': 12, 'C': 13, 'D': 14, 'E': 15, 'F': 16, 'G': 17, 'H': 18, 'I': 19, 'J': 20, 'K': 21, 'L': 23,
    'M': 24, 'N': 25, 'O': 26, 'P': 27, 'Q': 28, 'R': 29, 'S': 30, 'T': 31, 'U': 32, 'V': 34, 'W': 35, 'X': 36,
    'Y': 37, 'Z': 38,
  };
  static final _shape = RegExp(r'^[A-Z]{3}[UJZ][0-9]{7}$');

  static String clean(String s) => s.toUpperCase().replaceAll(RegExp(r'[^A-Z0-9]'), '');

  static bool valid(String raw) {
    final s = clean(raw);
    if (!_shape.hasMatch(s)) return false;
    var sum = 0;
    for (var i = 0; i < 10; i++) {
      final ch = s[i];
      final v = i < 4 ? _letters[ch]! : int.parse(ch);
      sum += v * (1 << i);
    }
    return (sum % 11) % 10 == int.parse(s[10]);
  }

  // Ký tự OCR hay nhầm: ở phần chữ thì số → chữ, ở phần số thì chữ → số
  static const _toLetter = {'0': 'O', '1': 'I', '2': 'Z', '5': 'S', '8': 'B', '6': 'G', '4': 'A'};
  static const _toDigit = {'O': '0', 'Q': '0', 'D': '0', 'I': '1', 'L': '1', 'Z': '2', 'S': '5', 'B': '8', 'G': '6', 'T': '7', 'A': '4'};

  static String? _fix(String w) {
    if (w.length != 11) return null;
    final b = StringBuffer();
    for (var i = 0; i < 11; i++) {
      final ch = w[i];
      if (i < 4) {
        b.write(RegExp(r'[A-Z]').hasMatch(ch) ? ch : (_toLetter[ch] ?? ch));
      } else {
        b.write(RegExp(r'[0-9]').hasMatch(ch) ? ch : (_toDigit[ch] ?? ch));
      }
    }
    final s = b.toString();
    return _shape.hasMatch(s) ? s : null;
  }

  /// Tìm các số cont trong chữ nhận dạng được (ngang, dọc, tách dòng). Số đúng kiểm tra xếp trước.
  static List<String> candidates(List<String> lines) {
    final texts = <String>{};
    final cleaned = lines.map(clean).where((x) => x.isNotEmpty).toList();
    texts.addAll(cleaned);
    // số cont trên cửa thường tách: "MSKU" / "123456" / "7"; chữ dọc thì mỗi dòng 1 ký tự
    for (var i = 0; i < cleaned.length; i++) {
      var acc = cleaned[i];
      for (var j = i + 1; j < cleaned.length && j < i + 12 && acc.length < 16; j++) {
        acc += cleaned[j];
        texts.add(acc);
      }
    }
    final valid = <String>[], shaped = <String>[];
    for (final t in texts) {
      for (var i = 0; i + 11 <= t.length; i++) {
        final s = _fix(t.substring(i, i + 11));
        if (s == null) continue;
        if (ContainerNo.valid(s)) {
          if (!valid.contains(s)) valid.add(s);
        } else if (!shaped.contains(s)) {
          shaped.add(s);
        }
      }
    }
    return [...valid, ...shaped.take(3)];
  }
}

/// Chụp ảnh và nhận dạng chữ ngay trên máy (không cần mạng).
Future<({List<String> lines, String path})?> _captureText() async {
  final x = await ImagePicker().pickImage(source: ImageSource.camera, imageQuality: 92, maxWidth: 2400);
  if (x == null) return null;
  final rec = TextRecognizer(script: TextRecognitionScript.latin);
  try {
    final r = await rec.processImage(InputImage.fromFilePath(x.path));
    final lines = <String>[
      for (final b in r.blocks)
        for (final l in b.lines) l.text.trim()
    ].where((s) => s.isNotEmpty).toList();
    return (lines: lines, path: x.path);
  } finally {
    rec.close();
  }
}

/// Kết quả quét: số đọc được và đường dẫn ảnh đã chụp (gửi kèm làm bằng chứng).
class ScanResult {
  ScanResult(this.value, this.photoPath);
  final String value;
  final String photoPath;
}

/// Quét số container bằng camera. Trả về số đã chọn (người dùng xác nhận) kèm ảnh.
Future<ScanResult?> scanContainerNo(BuildContext context) => _scan(context, container: true);

/// Quét số seal (chữ / số bất kỳ): người dùng chọn dòng đúng.
Future<ScanResult?> scanSealNo(BuildContext context) => _scan(context, container: false);

Future<ScanResult?> _scan(BuildContext context, {required bool container}) async {
  final got = await _captureText();
  if (got == null || !context.mounted) return null;
  final options = container
      ? ContainerNo.candidates(got.lines)
      : got.lines.map(ContainerNo.clean).where((s) => s.length >= 4 && s.length <= 20).toSet().toList();
  final manual = TextEditingController(text: options.isNotEmpty ? options.first : '');
  final picked = await showModalBottomSheet<String>(
    context: context,
    isScrollControlled: true,
    builder: (ctx) {
      return Padding(
        padding: EdgeInsets.fromLTRB(16, 16, 16, MediaQuery.of(ctx).viewInsets.bottom + 16),
        child: SingleChildScrollView(
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
            Text(container ? 'Số container đọc được' : 'Số seal đọc được', style: Theme.of(ctx).textTheme.titleLarge),
            const SizedBox(height: 4),
            if (options.isEmpty)
              const Text('Không đọc được. Chụp gần hơn, đủ sáng, thẳng góc với số; hoặc nhập tay bên dưới.')
            else
              Text(container ? 'Chọn số đúng (✓ = số cont hợp lệ)' : 'Chọn dòng là số seal'),
            for (final o in options)
              ListTile(
                contentPadding: EdgeInsets.zero,
                leading: Icon(
                  !container || ContainerNo.valid(o) ? Icons.check_circle : Icons.warning_amber,
                  color: !container || ContainerNo.valid(o) ? const Color(0xFF1F7A46) : const Color(0xFFA86500),
                ),
                title: Text(o, style: const TextStyle(fontFamily: 'monospace', fontSize: 20, letterSpacing: 1.5)),
                subtitle: container && !ContainerNo.valid(o) ? const Text('Sai số kiểm tra, kiểm tra lại') : null,
                onTap: () {
                  if (container && !ContainerNo.valid(o)) {
                    manual.text = o; // sai số kiểm tra: đưa xuống ô sửa tay
                  } else {
                    Navigator.pop(ctx, o);
                  }
                },
              ),
            const SizedBox(height: 8),
            TextField(
              controller: manual,
              textCapitalization: TextCapitalization.characters,
              decoration: InputDecoration(labelText: container ? 'Hoặc nhập / sửa tay' : 'Hoặc nhập tay'),
            ),
            const SizedBox(height: 12),
            Row(children: [
              Expanded(child: OutlinedButton(onPressed: () => Navigator.pop(ctx), child: const Text('Hủy'))),
              const SizedBox(width: 12),
              Expanded(
                child: FilledButton(
                  onPressed: () {
                    final v = ContainerNo.clean(manual.text);
                    if (v.isEmpty) return;
                    if (container && !ContainerNo.valid(v)) {
                      ScaffoldMessenger.of(ctx).showSnackBar(
                          SnackBar(content: Text('$v không phải số cont hợp lệ, kiểm tra lại từng ký tự')));
                      return;
                    }
                    Navigator.pop(ctx, v);
                  },
                  child: const Text('Dùng số này'),
                ),
              ),
            ]),
          ]),
        ),
      );
    },
  );
  return picked == null ? null : ScanResult(picked, got.path);
}
