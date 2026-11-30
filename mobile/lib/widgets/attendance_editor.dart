import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/format.dart';
import '../core/pending_store.dart';
import '../core/session.dart';
import '../models.dart';
import 'add_line_sheet.dart';
import 'common.dart';

/// Hiển thị / nhập nhiều dòng sản lượng, gửi duyệt và sửa bản bị trả lại (M08-04, M08-05).
class AttendanceEditor extends StatefulWidget {
  const AttendanceEditor({super.key, required this.attendance, required this.onChanged});
  final Attendance attendance;
  final ValueChanged<Attendance> onChanged;

  @override
  State<AttendanceEditor> createState() => _AttendanceEditorState();
}

class _AttendanceEditorState extends State<AttendanceEditor> {
  bool _busy = false;
  final _pending = PendingStore();

  Attendance get a => widget.attendance;

  Future<void> _reload() async {
    final api = AppScope.read(context).api;
    final data = await api.get('/api/v1/attendances/${a.id}');
    widget.onChanged(Attendance.fromJson(data));
  }

  Future<void> _run(Future<void> Function() action, {String? ok}) async {
    setState(() => _busy = true);
    try {
      await action();
      await _reload();
      if (ok != null && mounted) showOk(context, ok);
    } catch (e) {
      if (!mounted) return;
      showError(context, e);
      // Dữ liệu có thể đã đổi ở server (409) -> tải lại để hiển thị đúng trạng thái
      if (e is ApiException && e.status == 409) {
        try {
          await _reload();
        } catch (_) {}
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _addLine() async {
    final added = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      builder: (_) => AddLineSheet(attendanceId: a.id, workDate: a.workDate),
    );
    if (added == true) await _run(() async {});
  }

  Future<void> _editQty(Detail d) async {
    final ctrl = TextEditingController(text: d.quantity.toString());
    final qty = await showDialog<int>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('${d.workTypeName} · ${d.areaName}'),
        content: TextField(
          controller: ctrl,
          autofocus: true,
          keyboardType: TextInputType.number,
          decoration: InputDecoration(labelText: 'Số lượng (${d.unit})'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Hủy')),
          FilledButton(onPressed: () => Navigator.pop(ctx, int.tryParse(ctrl.text.trim())), child: const Text('Lưu')),
        ],
      ),
    );
    if (qty == null) return;
    if (qty <= 0) {
      if (mounted) showError(context, ApiException(422, 'VALIDATION', 'Số lượng phải là số nguyên dương'));
      return;
    }
    final api = AppScope.read(context).api;
    await _run(() => api.patch('/api/v1/details/${d.id}', body: {'quantity': qty}));
  }

  Future<void> _delete(Detail d) async {
    final api = AppScope.read(context).api;
    await _run(() => api.delete('/api/v1/details/${d.id}'), ok: 'Đã xóa dòng');
  }

  Future<void> _submit() async {
    final confirm = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Gửi duyệt?'),
        content: Text('Tổng ${a.totalQuantity} · ${formatVnd(a.totalAmount)}\nSau khi gửi sẽ không sửa được trừ khi bị trả lại.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Hủy')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Gửi duyệt')),
        ],
      ),
    );
    if (confirm != true || !mounted) return;
    final api = AppScope.read(context).api;
    // Key gắn với phiên bản dữ liệu: gửi lại sau lỗi mạng không tạo thao tác trùng
    final action = 'submit:${a.id}:${a.version}';
    await _run(() async {
      final key = await _pending.keyFor(action);
      await api.post('/api/v1/attendances/${a.id}/submit', body: {'version': a.version}, idempotencyKey: key);
      await _pending.done(action);
    }, ok: 'Đã gửi duyệt');
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Card(
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Row(children: [
              Expanded(child: Text('Ngày ${formatDate(a.workDate)}', style: theme.textTheme.titleMedium)),
              StatusChip(a.status),
            ]),
            const SizedBox(height: 6),
            KeyValue('Check-in', formatDateTime(a.checkinAt)),
            KeyValue('Xe', a.actualPlate),
            if (a.vehicleChanged) KeyValue('Đổi từ xe', '${a.defaultPlate} · ${a.vehicleChangeReason ?? ''}'),
          ]),
        ),
      ),
      if (a.status == 'RETURNED' && a.returnReason != null)
        Card(
          color: const Color(0xFFFBE4E2),
          child: ListTile(
            leading: const Icon(Icons.reply, color: Color(0xFFB4322A)),
            title: const Text('Bị trả lại'),
            subtitle: Text(a.returnReason!),
          ),
        ),
      const SizedBox(height: 8),
      Row(children: [
        Text('Sản lượng', style: theme.textTheme.titleMedium),
        const Spacer(),
        if (a.editable)
          TextButton.icon(onPressed: _busy ? null : _addLine, icon: const Icon(Icons.add), label: const Text('Thêm dòng')),
      ]),
      if (a.details.isEmpty)
        const Padding(
          padding: EdgeInsets.symmetric(vertical: 24),
          child: Text('Chưa có dòng sản lượng. Bấm "Thêm dòng" để nhập.', textAlign: TextAlign.center),
        ),
      for (final d in a.details)
        Card(
          child: ListTile(
            title: Text('${d.workTypeName} · ${d.areaName}'),
            subtitle: d.priceMissing
                ? Text('Chưa có đơn giá – liên hệ kế toán', style: TextStyle(color: theme.colorScheme.error))
                : Text('${d.quantity} ${d.unit} × ${formatVnd(d.unitPrice, withUnit: false)}'),
            trailing: Row(mainAxisSize: MainAxisSize.min, children: [
              Text(d.priceMissing ? '—' : formatVnd(d.amount), style: const TextStyle(fontWeight: FontWeight.w600)),
              if (a.editable)
                PopupMenuButton<String>(
                  enabled: !_busy,
                  onSelected: (v) => v == 'edit' ? _editQty(d) : _delete(d),
                  itemBuilder: (_) => const [
                    PopupMenuItem(value: 'edit', child: Text('Sửa số lượng')),
                    PopupMenuItem(value: 'delete', child: Text('Xóa dòng')),
                  ],
                ),
            ]),
          ),
        ),
      const Divider(height: 24),
      KeyValue('Tổng số lượng', '${a.totalQuantity}'),
      KeyValue('Tiền công tạm tính', formatVnd(a.totalAmount), bold: true),
      const SizedBox(height: 4),
      Text('Đơn giá do hệ thống tính theo bảng giá hiệu lực ngày làm việc.',
          style: theme.textTheme.bodySmall),
      const SizedBox(height: 16),
      if (a.editable)
        FilledButton.icon(
          onPressed: _busy || a.details.isEmpty ? null : _submit,
          icon: _busy
              ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
              : const Icon(Icons.send),
          label: Text(a.status == 'RETURNED' ? 'Gửi duyệt lại' : 'Hoàn tất & gửi duyệt'),
          style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
        ),
      if (a.history.isNotEmpty) ...[
        const SizedBox(height: 20),
        Text('Lịch sử', style: theme.textTheme.titleMedium),
        for (final h in a.history)
          ListTile(
            dense: true,
            contentPadding: EdgeInsets.zero,
            leading: StatusChip(h.toStatus),
            title: Text('${h.actor ?? ''} · ${formatDateTime(h.at)}'),
            subtitle: h.reason != null ? Text(h.reason!) : null,
          ),
      ],
    ]);
  }
}
