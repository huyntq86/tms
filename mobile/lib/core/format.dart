import 'package:flutter/services.dart';
import 'package:intl/intl.dart';

final _vnd = NumberFormat.decimalPattern('vi_VN');

/// Tiền từ API là chuỗi số (vd "450000" hoặc "450000.00") để tránh sai số float.
String formatVnd(String? value, {bool withUnit = true}) {
  if (value == null || value.isEmpty) return '—';
  final n = num.tryParse(value);
  if (n == null) return value;
  final s = _vnd.format(n);
  return withUnit ? '$s đ' : s;
}

/// Ô nhập tiền: tự thêm dấu chấm phân cách hàng nghìn khi gõ (1500000 -> 1.500.000), giữ con trỏ đúng chỗ.
class MoneyInputFormatter extends TextInputFormatter {
  @override
  TextEditingValue formatEditUpdate(TextEditingValue oldValue, TextEditingValue newValue) {
    final digits = newValue.text.replaceAll(RegExp(r'[^0-9]'), '').replaceFirst(RegExp(r'^0+(?=\d)'), '');
    if (digits.isEmpty) return const TextEditingValue(text: '');
    final text = groupThousands(digits);
    // số chữ số đứng trước con trỏ giữ nguyên sau khi thêm dấu chấm
    final cursor = newValue.selection.end < 0 ? newValue.text.length : newValue.selection.end;
    final before = newValue.text.substring(0, cursor.clamp(0, newValue.text.length)).replaceAll(RegExp(r'[^0-9]'), '').length;
    var i = 0, seen = 0;
    while (i < text.length && seen < before) {
      if (RegExp(r'\d').hasMatch(text[i])) seen++;
      i++;
    }
    return TextEditingValue(text: text, selection: TextSelection.collapsed(offset: i));
  }
}

/// "1500000" -> "1.500.000"
String groupThousands(String digits) => digits.replaceAllMapped(RegExp(r'\B(?=(\d{3})+(?!\d))'), (_) => '.');

/// "1.500.000" -> 1500000 (null nếu trống)
int? parseMoney(String text) => int.tryParse(text.replaceAll(RegExp(r'[^0-9]'), ''));

/// "2026-11-25" -> "25/11/2026"
String formatDate(String? iso) {
  if (iso == null || iso.length < 10) return '—';
  return '${iso.substring(8, 10)}/${iso.substring(5, 7)}/${iso.substring(0, 4)}';
}

/// ISO có offset +07:00 -> "08:15 25/11"
String formatDateTime(String? iso) {
  if (iso == null || iso.length < 16) return '—';
  return '${iso.substring(11, 16)} ${iso.substring(8, 10)}/${iso.substring(5, 7)}';
}

String monthKey(DateTime d) => '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}';

String monthLabel(String key) => 'Tháng ${int.parse(key.substring(5, 7))}/${key.substring(0, 4)}';

const statusLabels = {
  'DRAFT': 'Nháp',
  'SUBMITTED': 'Chờ duyệt',
  'RETURNED': 'Bị trả lại',
  'APPROVED': 'Đã duyệt',
  'LOCKED': 'Đã chốt',
};
