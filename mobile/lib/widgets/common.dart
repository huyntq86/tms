import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/format.dart';
import '../core/session.dart';

String errorText(Object e) {
  if (e is ApiException) return e.fullMessage;
  if (e is NetworkException) return e.message;
  final t = e.toString().replaceFirst('Exception: ', '');
  return t.isEmpty ? 'Đã có lỗi xảy ra' : t;
}

void showError(BuildContext context, Object e) {
  ScaffoldMessenger.of(context).showSnackBar(SnackBar(
    content: Text(errorText(e)),
    backgroundColor: Theme.of(context).colorScheme.error,
  ));
}

void showOk(BuildContext context, String msg) {
  ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
}

class StatusChip extends StatelessWidget {
  const StatusChip(this.status, {super.key});
  final String status;

  @override
  Widget build(BuildContext context) {
    final colors = {
      'DRAFT': (Colors.grey.shade200, Colors.grey.shade800),
      'SUBMITTED': (const Color(0xFFFFF1DC), const Color(0xFFA86500)),
      'RETURNED': (const Color(0xFFFBE4E2), const Color(0xFFB4322A)),
      'APPROVED': (const Color(0xFFE0F2E7), const Color(0xFF1F7A46)),
      'LOCKED': (const Color(0xFFDDE6F3), const Color(0xFF2A5D9F)),
    };
    final c = colors[status] ?? (Colors.grey.shade200, Colors.black87);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
      decoration: BoxDecoration(color: c.$1, borderRadius: BorderRadius.circular(20)),
      child: Text(statusLabels[status] ?? status,
          style: TextStyle(color: c.$2, fontWeight: FontWeight.w600, fontSize: 12)),
    );
  }
}

class ErrorRetry extends StatelessWidget {
  const ErrorRetry({super.key, required this.error, required this.onRetry});
  final Object error;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          const Icon(Icons.cloud_off, size: 48),
          const SizedBox(height: 12),
          Text(errorText(error), textAlign: TextAlign.center),
          const SizedBox(height: 12),
          OutlinedButton.icon(onPressed: onRetry, icon: const Icon(Icons.refresh), label: const Text('Thử lại')),
        ]),
      ),
    );
  }
}

class MonthPicker extends StatelessWidget {
  const MonthPicker({super.key, required this.month, required this.onChanged});
  final String month; // YYYY-MM
  final ValueChanged<String> onChanged;

  String _shift(int delta) {
    final y = int.parse(month.substring(0, 4));
    final m = int.parse(month.substring(5, 7)) + delta;
    return monthKey(DateTime(y, m));
  }

  @override
  Widget build(BuildContext context) {
    final isCurrent = month == monthKey(DateTime.now());
    return Row(mainAxisAlignment: MainAxisAlignment.center, children: [
      IconButton(onPressed: () => onChanged(_shift(-1)), icon: const Icon(Icons.chevron_left)),
      Flexible(child: Text(monthLabel(month), style: Theme.of(context).textTheme.titleMedium)),
      IconButton(onPressed: isCurrent ? null : () => onChanged(_shift(1)), icon: const Icon(Icons.chevron_right)),
    ]);
  }
}

class KeyValue extends StatelessWidget {
  const KeyValue(this.label, this.value, {super.key, this.bold = false});
  final String label;
  final String value;
  final bool bold;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      // Giá trị dài (số cont + seal, tên khách...) tự xuống dòng, không tràn màn hình
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Flexible(flex: 2, fit: FlexFit.tight, child: Text(label, style: TextStyle(color: Colors.grey.shade700))),
        const SizedBox(width: 12),
        Flexible(
          flex: 3,
          child: Text(value,
              textAlign: TextAlign.end, style: TextStyle(fontWeight: bold ? FontWeight.w700 : FontWeight.w500)),
        ),
      ]),
    );
  }
}

/// Logo công ty (tải lên ở web: Hệ thống → Giao diện & thông báo); chưa có logo thì hiện chữ viết tắt.
class BrandLogo extends StatelessWidget {
  const BrandLogo({super.key, this.size = 36, this.fallbackAsset = false});
  final double size;
  final bool fallbackAsset;

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final radius = BorderRadius.circular(size * .26);
    Widget initials() => Container(
          width: size,
          height: size,
          alignment: Alignment.center,
          decoration: BoxDecoration(color: s.brandAccent, borderRadius: radius),
          child: Text(s.brandInitials,
              style: TextStyle(color: Colors.white, fontWeight: FontWeight.w800, fontSize: size * .38)),
        );
    final url = s.logoUrl;
    if (url == null) {
      return fallbackAsset && s.branding == null
          ? ClipRRect(borderRadius: radius, child: Image.asset('assets/icon/icon.png', width: size, height: size))
          : initials();
    }
    return ClipRRect(
      borderRadius: radius,
      child: Container(
        color: Colors.white,
        width: size,
        height: size,
        child: Image.network(url, fit: BoxFit.contain, errorBuilder: (_, __, ___) => initials()),
      ),
    );
  }
}

/// Thanh thông báo hệ thống (bảo trì, nhắc chốt công...) do quản trị bật trên web; người dùng ẩn được.
class SystemNoticeBar extends StatelessWidget {
  const SystemNoticeBar({super.key});

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final n = s.systemNotice;
    if (n == null) return const SizedBox.shrink();
    final (bg, fg, ic) = switch (n['level']) {
      'danger' => (const Color(0xFFFBECEB), const Color(0xFFB4322A), Icons.error_outline),
      'warning' => (const Color(0xFFFFF6E6), const Color(0xFF7A4D00), Icons.warning_amber),
      'success' => (const Color(0xFFE8F5ED), const Color(0xFF1F7A46), Icons.check_circle_outline),
      _ => (const Color(0xFFEAF1FA), const Color(0xFF2A5D9F), Icons.info_outline),
    };
    return Material(
      color: bg,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 8, 4, 8),
        child: Row(children: [
          Icon(ic, color: fg, size: 20),
          const SizedBox(width: 10),
          Expanded(child: Text('${n['text']}', style: TextStyle(color: fg, fontWeight: FontWeight.w500))),
          IconButton(
              tooltip: 'Ẩn',
              visualDensity: VisualDensity.compact,
              icon: Icon(Icons.close, size: 18, color: fg),
              onPressed: s.dismissNotice),
        ]),
      ),
    );
  }
}
