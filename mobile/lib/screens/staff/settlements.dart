import 'package:flutter/material.dart';

import '../../core/format.dart';
import '../../core/session.dart';
import '../../widgets/attachments.dart';
import '../../widgets/common.dart';
import 'common.dart';
import 'expenses.dart';
import 'web_page.dart';

Color _reqColor(String? s) => switch (s) {
      'SETTLED' => const Color(0xFF1F7A46),
      'RETURNED' => const Color(0xFFB3261E),
      'CANCELLED' => Colors.grey,
      _ => const Color(0xFFA86500),
    };

/// Phiếu đề nghị giải trừ của tài xế: kế toán đối chiếu, giải trừ hoặc trả lại.
class SettlementRequestsScreen extends StatefulWidget {
  const SettlementRequestsScreen({super.key});

  @override
  State<SettlementRequestsScreen> createState() => _SettlementRequestsScreenState();
}

class _SettlementRequestsScreenState extends State<SettlementRequestsScreen> {
  String _status = 'SUBMITTED';
  int _gen = 0;

  @override
  Widget build(BuildContext context) {
    const filters = [
      ('SUBMITTED', 'Chờ đối chiếu'),
      ('SETTLED', 'Đã giải trừ'),
      ('RETURNED', 'Trả lại'),
      ('', 'Tất cả'),
    ];
    return Scaffold(
      appBar: AppBar(title: const Text('Đề nghị giải trừ')),
      body: Column(children: [
        SizedBox(
          height: 52,
          child: ListView(scrollDirection: Axis.horizontal, padding: const EdgeInsets.symmetric(horizontal: 8), children: [
            for (final (k, l) in filters)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 8),
                child: ChoiceChip(
                    label: Text(l),
                    selected: _status == k,
                    onSelected: (_) => setState(() {
                          _status = k;
                          _gen++;
                        })),
              ),
          ]),
        ),
        Expanded(
          child: ApiList(
            key: ValueKey('req$_gen'),
            empty: 'Không có phiếu nào',
            load: (s) async => itemsOf(await s.api.get('/api/v1/settlement-requests',
                query: {if (_status.isNotEmpty) 'status': _status, 'limit': '100'})),
            itemBuilder: (c, r, reload) => Card(
              margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
              child: ListTile(
                title: Text('${r['code']} · ${r['driver']}', style: const TextStyle(fontWeight: FontWeight.w700)),
                subtitle: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text([
                    formatDateTime(r['created_at'] as String?),
                    if (r['trip_code'] != null) r['trip_code'],
                    '${r['expense_count']} khoản',
                    if ('${r['container_nos'] ?? ''}'.isNotEmpty) r['container_nos'],
                  ].join(' · ')),
                  const SizedBox(height: 4),
                  Pill('${r['status_label']}', color: _reqColor(r['status'] as String?)),
                ]),
                trailing: Text(formatVnd('${r['requested_total']}', withUnit: false),
                    style: const TextStyle(fontWeight: FontWeight.w800)),
                onTap: () async {
                  await Navigator.push(
                      c, MaterialPageRoute(builder: (_) => SettlementRequestScreen(id: r['id'] as int)));
                  reload();
                },
              ),
            ),
          ),
        ),
      ]),
    );
  }
}

class SettlementRequestScreen extends StatefulWidget {
  const SettlementRequestScreen({super.key, required this.id});
  final int id;

  @override
  State<SettlementRequestScreen> createState() => _SettlementRequestScreenState();
}

class _SettlementRequestScreenState extends State<SettlementRequestScreen> {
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
      if (mounted) setState(() {
        _r = r;
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  Future<void> _return() async {
    final note = await askText(context, 'Trả lại phiếu', 'Lý do (thiếu chứng từ, sai số tiền…)');
    if (note == null || !mounted) return;
    final s = AppScope.read(context);
    if (await runAction(context, () => s.api.post('/api/v1/settlement-requests/${widget.id}/return', body: {'note': note}),
        'Đã trả lại phiếu cho tài xế')) {
      _load();
    }
  }

  Future<void> _settle() async {
    var resolution = 'CARRY';
    final note = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => StatefulBuilder(
        builder: (c, set) => AlertDialog(
          title: const Text('Giải trừ phiếu'),
          content: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('Giải trừ ${formatVnd('${_r!['approved_total']}')} (các khoản hợp lệ). Phần chênh lệch xử lý:'),
              for (final (k, l) in const [
                ('CARRY', 'Chuyển kỳ sau (công nợ tài xế)'),
                ('CASH', 'Thu / chi tiền mặt'),
                ('PAYROLL', 'Trừ / cộng vào lương'),
              ])
                RadioListTile<String>(
                  contentPadding: EdgeInsets.zero,
                  dense: true,
                  value: k,
                  groupValue: resolution,
                  title: Text(l),
                  onChanged: (v) => set(() => resolution = v ?? resolution),
                ),
              TextField(controller: note, decoration: const InputDecoration(labelText: 'Ghi chú')),
            ]),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Hủy')),
            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Giải trừ')),
          ],
        ),
      ),
    );
    if (ok != true || !mounted) return;
    final s = AppScope.read(context);
    if (await runAction(
        context,
        () => s.api.post('/api/v1/settlement-requests/${widget.id}/settle',
            body: {'resolution': resolution, if (note.text.trim().isNotEmpty) 'note': note.text.trim()}),
        'Đã giải trừ')) {
      _load();
    }
  }

  @override
  Widget build(BuildContext context) {
    final r = _r;
    final s = AppScope.of(context);
    if (r == null) {
      return Scaffold(
        appBar: AppBar(title: const Text('Phiếu giải trừ')),
        body: _error != null ? ErrorRetry(error: _error!, onRetry: _load) : const Center(child: CircularProgressIndicator()),
      );
    }
    final open = r['status'] == 'SUBMITTED';
    final canSettle = open && s.can('settlement.manage');
    final expenses = ((r['expenses'] as List?) ?? const []).cast<Map<String, dynamic>>();
    final waiting = expenses.where((e) => e['status'] == 'SUBMITTED').length;
    final diff = num.tryParse('${r['difference']}') ?? 0;
    return Scaffold(
      appBar: AppBar(
        title: Text('${r['code']}'),
        actions: [
          IconButton(
            tooltip: 'In phiếu',
            icon: const Icon(Icons.print_outlined),
            onPressed: () => openInBrowser(context, '/admin/settlement-requests/${widget.id}/print'),
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(padding: const EdgeInsets.only(bottom: 100), children: [
          Card(
            margin: const EdgeInsets.all(12),
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                Row(children: [
                  Expanded(child: Text('${r['driver']}', style: Theme.of(context).textTheme.titleMedium)),
                  Pill('${r['status_label']}', color: _reqColor(r['status'] as String?)),
                ]),
                const SizedBox(height: 8),
                KeyValue('Ngày lập', formatDateTime(r['created_at'] as String?)),
                if (r['trip_code'] != null) KeyValue('Chuyến', '${r['trip_code']}'),
                if ('${r['container_nos'] ?? ''}'.isNotEmpty) KeyValue('Số cont', '${r['container_nos']}'),
                KeyValue('Tài xế đề nghị', formatVnd('${r['requested_total']}'), bold: true),
                KeyValue('Tổng chi phí kê', formatVnd('${r['declared_total']}')),
                KeyValue('  · Có hóa đơn', formatVnd('${r['invoice_total']}')),
                KeyValue('  · Ngoài hóa đơn', formatVnd('${r['no_invoice_total']}')),
                if (diff != 0) KeyValue('Chênh lệch đề nghị', formatVnd('${r['difference']}')),
                KeyValue('Hợp lệ (giải trừ)', formatVnd('${r['approved_total']}'), bold: true),
                if (r['settlement_code'] != null) KeyValue('Phiếu giải trừ', '${r['settlement_code']}'),
                if ('${r['note'] ?? ''}'.isNotEmpty) KeyValue('Tài xế ghi', '${r['note']}'),
                if ('${r['review_note'] ?? ''}'.isNotEmpty) KeyValue('Kế toán ghi', '${r['review_note']}'),
                if (((r['photos'] as List?) ?? const []).isNotEmpty) ...[
                  const SizedBox(height: 8),
                  const Text('Phiếu đề nghị đã ký / chứng từ kèm theo:'),
                  const SizedBox(height: 6),
                  AttachmentStrip(r['photos'] as List),
                ],
              ]),
            ),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 4),
            child: Text(
              'Các khoản chi phí (${expenses.length})${open && waiting > 0 ? ' · còn $waiting khoản chưa kiểm tra' : ''}',
              style: Theme.of(context).textTheme.titleMedium,
            ),
          ),
          for (final e in expenses) ExpenseCard(e, onChanged: _load, showDriver: false),
        ]),
      ),
      bottomNavigationBar: canSettle
          ? SafeArea(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Row(children: [
                  Expanded(child: OutlinedButton(onPressed: _return, child: const Text('Trả lại'))),
                  const SizedBox(width: 10),
                  Expanded(
                    flex: 2,
                    child: FilledButton.icon(
                      onPressed: waiting > 0 ? null : _settle,
                      icon: const Icon(Icons.done_all),
                      label: Text(waiting > 0 ? 'Kiểm tra hết các khoản' : 'Giải trừ'),
                    ),
                  ),
                ]),
              ),
            )
          : null,
    );
  }
}
