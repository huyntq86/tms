import 'dart:io';

import 'package:flutter/material.dart';

import '../../core/device.dart';
import '../../core/format.dart';
import '../../core/pending_store.dart';
import '../../core/session.dart';
import '../../widgets/common.dart';

/// Nhãn chứng từ + trạng thái quản lý duyệt của một khoản chi phí.
String expenseDocText(Map<String, dynamic> e) {
  final parts = <String>[
    e['has_invoice'] == false ? 'Ngoài HĐ' : 'HĐ ${e['invoice_no'] ?? ''}'.trim(),
    if (e['mgr_status_label'] != null) e['mgr_status_label'] as String,
  ];
  return parts.join(' · ');
}

/// Phiếu đề nghị giải trừ chi phí: tài xế chọn các khoản (có hóa đơn / ngoài hóa đơn), số tiền đề nghị, số cont,
/// chụp phiếu đã ký. Kế toán đối chiếu hóa đơn, quản lý duyệt khoản ngoài hóa đơn, rồi giải trừ.
class SettlementRequestFormScreen extends StatefulWidget {
  const SettlementRequestFormScreen({super.key, this.tripId, this.tripCode, this.containerNos});
  final int? tripId;
  final String? tripCode;
  final String? containerNos;

  @override
  State<SettlementRequestFormScreen> createState() => _SettlementRequestFormScreenState();
}

class _SettlementRequestFormScreenState extends State<SettlementRequestFormScreen> {
  List<Map<String, dynamic>>? _items;
  final Set<int> _picked = {};
  final _amount = TextEditingController();
  late final _conts = TextEditingController(text: widget.containerNos ?? '');
  final _note = TextEditingController();
  final List<String> _photos = [];
  final String _key = PendingStore.newKey();
  bool _amountTouched = false;
  bool _busy = false;
  Object? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    final api = AppScope.read(context).api;
    try {
      List<Map<String, dynamic>> items;
      if (widget.tripId != null) {
        final r = await api.get('/api/v1/me/trips/${widget.tripId}/expenses');
        final open = ((r['open_expense_ids'] as List?) ?? const []).cast<int>().toSet();
        items = ((r['items'] as List?) ?? const [])
            .cast<Map<String, dynamic>>()
            .where((e) => open.contains(e['id']))
            .toList();
      } else {
        final r = await api.get('/api/v1/expenses', query: {'status': 'SUBMITTED,APPROVED', 'limit': '200'});
        items = ((r['items'] as List?) ?? const [])
            .cast<Map<String, dynamic>>()
            .where((e) => e['request_id'] == null && e['settlement_id'] == null && e['payment_source'] != 'COMPANY')
            .toList();
      }
      if (!mounted) return;
      setState(() {
        _items = items;
        _picked
          ..clear()
          ..addAll(items.map((e) => e['id'] as int));
        if (_conts.text.isEmpty) {
          _conts.text = {for (final e in items) if (e['container_no'] != null) e['container_no'] as String}.join(', ');
        }
        _syncAmount();
      });
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  num get _sum => (_items ?? const [])
      .where((e) => _picked.contains(e['id']))
      .fold<num>(0, (a, e) => a + (num.tryParse('${e['total']}') ?? 0));

  void _syncAmount() {
    if (!_amountTouched) _amount.text = groupThousands(_sum.round().toString());
  }

  Future<void> _submit() async {
    final amount = int.tryParse(_amount.text.replaceAll(RegExp(r'[^0-9]'), ''));
    if (_picked.isEmpty) {
      showError(context, Exception('Chọn ít nhất một khoản chi phí'));
      return;
    }
    if (amount == null || amount <= 0) {
      showError(context, Exception('Nhập số tiền đề nghị giải trừ'));
      return;
    }
    setState(() => _busy = true);
    final body = {
      if (widget.tripId != null) 'trip_id': widget.tripId,
      'expense_ids': _picked.toList(),
      'requested_total': amount,
      if (_conts.text.trim().isNotEmpty) 'container_nos': _conts.text.trim(),
      if (_note.text.trim().isNotEmpty) 'note': _note.text.trim(),
    };
    try {
      final res = await AppScope.read(context).outbox.send(
          'Phiếu giải trừ ${formatVnd(amount.toString())}', '/api/v1/me/settlement-requests', body, _key,
          photos: List.of(_photos));
      if (!mounted) return;
      showOk(context,
          res == null ? 'Mất mạng: đã lưu, sẽ tự gửi khi có mạng' : 'Đã gửi phiếu ${res['code']} cho kế toán đối chiếu');
      Navigator.pop(context, true);
    } catch (e) {
      if (mounted) showError(context, e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final items = _items;
    final theme = Theme.of(context);
    Widget body;
    if (items == null) {
      body = _error != null ? ErrorRetry(error: _error!, onRetry: _load) : const Center(child: CircularProgressIndicator());
    } else if (items.isEmpty) {
      body = const Padding(
        padding: EdgeInsets.all(24),
        child: Text('Không có khoản chi phí nào chờ giải trừ. Kê chi phí (có hóa đơn hoặc ngoài hóa đơn) trước.'),
      );
    } else {
      final diff = (int.tryParse(_amount.text.replaceAll(RegExp(r'[^0-9]'), '')) ?? 0) - _sum;
      final noInv = items.where((e) => _picked.contains(e['id']) && e['has_invoice'] == false).length;
      body = ListView(padding: const EdgeInsets.all(16), children: [
        Text('Các khoản chi phí (${_picked.length}/${items.length})', style: theme.textTheme.titleSmall),
        for (final e in items)
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            value: _picked.contains(e['id']),
            onChanged: (v) => setState(() {
              v == true ? _picked.add(e['id'] as int) : _picked.remove(e['id']);
              _syncAmount();
            }),
            title: Text('${e['category']} · ${formatVnd('${e['total']}')}'),
            subtitle: Text([
              formatDate(e['spent_on'] as String?),
              if (e['container_no'] != null) e['container_no'],
              expenseDocText(e),
              '${(e['photos'] as List?)?.length ?? 0} tệp',
            ].join(' · ')),
          ),
        const Divider(),
        Row(children: [
          const Expanded(child: Text('Tổng các khoản đã chọn')),
          Text(formatVnd(_sum.round().toString()), style: const TextStyle(fontWeight: FontWeight.w700)),
        ]),
        if (noInv > 0)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text('$noInv khoản ngoài hóa đơn: cần quản lý duyệt trước khi kế toán giải trừ.',
                style: theme.textTheme.bodySmall?.copyWith(color: const Color(0xFFA86500))),
          ),
        const SizedBox(height: 12),
        TextField(
          controller: _amount,
          keyboardType: TextInputType.number,
          inputFormatters: [MoneyInputFormatter()],
          onChanged: (_) => setState(() => _amountTouched = true),
          decoration: InputDecoration(
            labelText: 'Số tiền đề nghị giải trừ *',
            suffixText: 'đ',
            helperText: diff == 0 ? null : 'Chênh ${formatVnd(diff.round().toString())} so với tổng các khoản',
          ),
        ),
        const SizedBox(height: 10),
        TextField(
          controller: _conts,
          textCapitalization: TextCapitalization.characters,
          decoration: const InputDecoration(labelText: 'Số container', helperText: 'Nhiều cont cách nhau dấu phẩy'),
        ),
        const SizedBox(height: 10),
        TextField(controller: _note, decoration: const InputDecoration(labelText: 'Ghi chú')),
        const SizedBox(height: 12),
        Text('Ảnh phiếu giải trừ đã ký (nếu có) (${_photos.length})', style: theme.textTheme.titleSmall),
        const SizedBox(height: 6),
        Wrap(spacing: 8, runSpacing: 8, children: [
          for (var i = 0; i < _photos.length; i++)
            InputChip(
              avatar: _photos[i].toLowerCase().endsWith('.pdf')
                  ? const Icon(Icons.picture_as_pdf, size: 18)
                  : CircleAvatar(backgroundImage: FileImage(File(_photos[i]))),
              label: Text('Tệp ${i + 1}'),
              onDeleted: () => setState(() => _photos.removeAt(i)),
            ),
          OutlinedButton.icon(
            onPressed: () async {
              final p = await Device.takePhoto();
              if (p != null) setState(() => _photos.add(p));
            },
            icon: const Icon(Icons.photo_camera),
            label: const Text('Chụp phiếu'),
          ),
          OutlinedButton.icon(
            onPressed: () async {
              final ps = await Device.pickFiles();
              if (ps.isNotEmpty) setState(() => _photos.addAll(ps));
            },
            icon: const Icon(Icons.attach_file),
            label: const Text('Tệp'),
          ),
        ]),
        const SizedBox(height: 20),
        FilledButton.icon(
          onPressed: _busy ? null : _submit,
          icon: const Icon(Icons.send),
          label: Text(_busy ? 'Đang gửi…' : 'Gửi phiếu đề nghị giải trừ'),
        ),
      ]);
    }
    return Scaffold(
      appBar: AppBar(title: Text(widget.tripCode == null ? 'Lập phiếu giải trừ' : 'Giải trừ ${widget.tripCode}')),
      body: body,
    );
  }
}

/// Xem phiếu đề nghị giải trừ: đề nghị / kê khai / hợp lệ, từng khoản và ý kiến kế toán, quản lý.
class SettlementRequestDetailScreen extends StatefulWidget {
  const SettlementRequestDetailScreen({super.key, required this.id});
  final int id;

  @override
  State<SettlementRequestDetailScreen> createState() => _SettlementRequestDetailScreenState();
}

class _SettlementRequestDetailScreenState extends State<SettlementRequestDetailScreen> {
  Map<String, dynamic>? _r;
  Object? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    try {
      final r = await AppScope.read(context).api.get('/api/v1/settlement-requests/${widget.id}');
      if (mounted) setState(() => _r = r);
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  Future<void> _cancel() async {
    try {
      await AppScope.read(context).api.post('/api/v1/settlement-requests/${widget.id}/cancel');
      if (mounted) showOk(context, 'Đã hủy phiếu');
      _load();
    } catch (e) {
      if (mounted) showError(context, e);
    }
  }

  @override
  Widget build(BuildContext context) {
    final r = _r;
    if (r == null) {
      return Scaffold(
        appBar: AppBar(title: const Text('Phiếu giải trừ')),
        body: _error != null ? ErrorRetry(error: _error!, onRetry: _load) : const Center(child: CircularProgressIndicator()),
      );
    }
    final exps = ((r['expenses'] as List?) ?? const []).cast<Map<String, dynamic>>();
    Widget kv(String k, String v, {bool bold = false}) => Padding(
          padding: const EdgeInsets.symmetric(vertical: 3),
          child: Row(children: [
            Expanded(child: Text(k)),
            Text(v, style: TextStyle(fontWeight: bold ? FontWeight.w700 : null)),
          ]),
        );
    return Scaffold(
      appBar: AppBar(title: Text('${r['code']}')),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(padding: const EdgeInsets.all(16), children: [
          Card(
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                Text('${r['status_label']}', style: Theme.of(context).textTheme.titleMedium),
                if (r['trip_code'] != null) kv('Chuyến', '${r['trip_code']}'),
                kv('Số cont', '${r['container_nos'] ?? '—'}'),
                const Divider(),
                kv('Đề nghị giải trừ', formatVnd('${r['requested_total']}'), bold: true),
                kv('Có hóa đơn', formatVnd('${r['invoice_total']}')),
                kv('Ngoài hóa đơn', formatVnd('${r['no_invoice_total']}')),
                kv('Kế toán xác nhận hợp lệ', formatVnd('${r['approved_total']}'), bold: true),
                if (r['settlement_code'] != null) kv('Phiếu giải trừ', '${r['settlement_code']}'),
                if (r['review_note'] != null) ...[const SizedBox(height: 6), Text('Kế toán: ${r['review_note']}')],
                if (r['note'] != null) Text('Ghi chú: ${r['note']}'),
              ]),
            ),
          ),
          const SizedBox(height: 8),
          for (final e in exps)
            Card(
              child: ListTile(
                title: Text('${e['category']} · ${formatVnd('${e['total']}')}'),
                subtitle: Text([
                  formatDate(e['spent_on'] as String?),
                  if (e['container_no'] != null) e['container_no'],
                  expenseDocText(e),
                  '${e['status_label']}',
                  if (e['review_note'] != null) 'KT: ${e['review_note']}',
                  if (e['mgr_note'] != null) 'QL: ${e['mgr_note']}',
                ].join(' · ')),
              ),
            ),
          if (r['status'] == 'SUBMITTED') ...[
            const SizedBox(height: 12),
            OutlinedButton.icon(onPressed: _cancel, icon: const Icon(Icons.undo), label: const Text('Hủy phiếu để lập lại')),
          ],
        ]),
      ),
    );
  }
}
