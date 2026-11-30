import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/format.dart';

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
      Text(monthLabel(month), style: Theme.of(context).textTheme.titleMedium),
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
      child: Row(children: [
        Expanded(child: Text(label, style: TextStyle(color: Colors.grey.shade700))),
        Text(value, style: TextStyle(fontWeight: bold ? FontWeight.w700 : FontWeight.w500)),
      ]),
    );
  }
}
