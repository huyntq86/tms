import 'package:flutter/material.dart';

import '../../core/session.dart';
import '../../widgets/common.dart';

/// Gọi API rồi báo kết quả; trả true nếu thành công.
Future<bool> runAction(BuildContext context, Future<void> Function() fn, String okMsg) async {
  try {
    await fn();
    if (context.mounted) showOk(context, okMsg);
    return true;
  } catch (e) {
    if (context.mounted) showError(context, e);
    return false;
  }
}

/// Hộp nhập một dòng chữ (lý do, ghi chú). required = bắt buộc nhập.
Future<String?> askText(BuildContext context, String title, String label, {bool required = true}) async {
  final ctl = TextEditingController();
  final ok = await showDialog<bool>(
    context: context,
    builder: (c) => AlertDialog(
      title: Text(title),
      content: TextField(controller: ctl, autofocus: true, decoration: InputDecoration(labelText: label)),
      actions: [
        TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Hủy')),
        FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Đồng ý')),
      ],
    ),
  );
  if (ok != true) return null;
  final v = ctl.text.trim();
  if (required && v.isEmpty) {
    if (context.mounted) showError(context, Exception('Cần nhập $label'));
    return null;
  }
  return v;
}

List<Map<String, dynamic>> itemsOf(Map<String, dynamic> r) => ((r['items'] as List?) ?? const []).cast<Map<String, dynamic>>();

/// Danh sách tải từ API, kéo để làm mới, có trạng thái lỗi / rỗng.
class ApiList extends StatefulWidget {
  const ApiList({super.key, required this.load, required this.itemBuilder, this.empty = 'Không có dữ liệu', this.header});
  final Future<List<Map<String, dynamic>>> Function(AppSession s) load;
  final Widget Function(BuildContext context, Map<String, dynamic> item, VoidCallback reload) itemBuilder;
  final String empty;
  final Widget? header;

  @override
  State<ApiList> createState() => ApiListState();
}

class ApiListState extends State<ApiList> {
  List<Map<String, dynamic>>? _items;
  Object? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => reload());
  }

  Future<void> reload() async {
    try {
      final items = await widget.load(AppScope.read(context));
      if (mounted) setState(() {
        _items = items;
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_items == null) {
      return _error != null ? ErrorRetry(error: _error!, onRetry: reload) : const Center(child: CircularProgressIndicator());
    }
    return RefreshIndicator(
      onRefresh: reload,
      child: ListView(children: [
        if (widget.header != null) widget.header!,
        if (_items!.isEmpty) Padding(padding: const EdgeInsets.all(32), child: Center(child: Text(widget.empty))),
        for (final it in _items!) widget.itemBuilder(context, it, reload),
        const SizedBox(height: 24),
      ]),
    );
  }
}

class Pill extends StatelessWidget {
  const Pill(this.text, {super.key, this.color});
  final String text;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    final c = color ?? Theme.of(context).colorScheme.primary;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(color: c.withValues(alpha: 0.12), borderRadius: BorderRadius.circular(20)),
      child: Text(text, style: TextStyle(color: c, fontSize: 12, fontWeight: FontWeight.w600)),
    );
  }
}
