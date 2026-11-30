import 'package:dapms_driver/core/format.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('định dạng tiền VND từ chuỗi', () {
    expect(formatVnd('450000'), '450.000 đ');
    expect(formatVnd('1250000.00', withUnit: false), '1.250.000');
    expect(formatVnd(null), '—');
  });

  test('định dạng ngày', () {
    expect(formatDate('2026-11-25'), '25/11/2026');
    expect(monthKey(DateTime(2026, 12, 1)), '2026-12');
    expect(monthLabel('2026-01'), 'Tháng 1/2026');
  });
}
