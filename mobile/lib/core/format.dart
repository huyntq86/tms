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
