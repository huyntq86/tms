import 'package:flutter/material.dart';

import '../../core/format.dart';
import '../../core/session.dart';
import '../../widgets/attachments.dart';
import '../../widgets/common.dart';
import 'common.dart';
import 'dispatch.dart';

const _red = Color(0xFFB3261E);
const _green = Color(0xFF1F7A46);
const _amber = Color(0xFFA86500);

Color expenseStatusColor(String? s) => switch (s) {
      'APPROVED' => _green,
      'REJECTED' => _red,
      'SETTLED' => Colors.blueGrey,
      _ => _amber,
    };

/// Thẻ một khoản chi phí: số tiền, hóa đơn, ảnh chứng từ và nút kiểm tra / quản lý duyệt theo quyền.
class ExpenseCard extends StatelessWidget {
  const ExpenseCard(this.e, {super.key, required this.onChanged, this.showDriver = true});
  final Map<String, dynamic> e;
  final VoidCallback onChanged;
  final bool showDriver;

  Future<void> _review(BuildContext context, bool ok) async {
    final s = AppScope.read(context);
    final body = <String, dynamic>{};
    if (ok) {
      if (e['has_invoice'] == true && '${e['invoice_no'] ?? ''}'.trim().isEmpty) {
        final inv = await askText(context, 'Hợp lệ', 'Số hóa đơn');
        if (inv == null) return;
        body['invoice_no'] = inv;
      }
    } else {
      final note = await askText(context, 'Không hợp lệ', 'Lý do');
      if (note == null) return;
      body['note'] = note;
    }
    if (!context.mounted) return;
    if (await runAction(context, () => s.api.post('/api/v1/expenses/${e['id']}/${ok ? 'approve' : 'reject'}', body: body),
        ok ? 'Đã xác nhận hợp lệ' : 'Đã loại khoản chi')) {
      onChanged();
    }
  }

  Future<void> _mgr(BuildContext context, bool ok) async {
    final s = AppScope.read(context);
    final note = await askText(context, ok ? 'Quản lý duyệt' : 'Quản lý không duyệt', ok ? 'Ghi chú' : 'Lý do',
        required: !ok);
    if (note == null || !context.mounted) return;
    if (await runAction(
        context,
        () => s.api.post('/api/v1/expenses/${e['id']}/${ok ? 'mgr-approve' : 'mgr-reject'}', body: {'note': note}),
        ok ? 'Đã duyệt' : 'Đã từ chối')) {
      onChanged();
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final theme = Theme.of(context);
    final status = e['status'] as String?;
    final pending = status == 'SUBMITTED';
    final mgrPending = e['mgr_status'] == 'PENDING';
    final canReview = pending && s.can('expense.review') && !mgrPending;
    final canMgr = pending && mgrPending && s.can('expense.mgr_approve');
    final photos = (e['photos'] as List?) ?? const [];
    return Card(
      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('${e['category']}', style: const TextStyle(fontWeight: FontWeight.w700)),
                Text(
                    [
                      formatDate(e['spent_on'] as String?),
                      if (showDriver && e['driver'] != null) e['driver'],
                      if (e['trip_code'] != null) e['trip_code'],
                      if (e['container_no'] != null) e['container_no'],
                    ].join(' · '),
                    style: theme.textTheme.bodySmall),
              ]),
            ),
            Text(formatVnd('${e['total']}'), style: const TextStyle(fontWeight: FontWeight.w800)),
          ]),
          const SizedBox(height: 6),
          Wrap(spacing: 6, runSpacing: 4, children: [
            Pill('${e['status_label'] ?? status}', color: expenseStatusColor(status)),
            Pill(e['has_invoice'] == true ? 'Có hóa đơn' : 'Ngoài hóa đơn',
                color: e['has_invoice'] == true ? theme.colorScheme.primary : Colors.deepPurple),
            if (e['mgr_status_label'] != null)
              Pill('${e['mgr_status_label']}',
                  color: e['mgr_status'] == 'APPROVED' ? _green : (e['mgr_status'] == 'REJECTED' ? _red : _amber)),
            if (e['request_code'] != null) Pill('${e['request_code']}', color: Colors.blueGrey),
          ]),
          if (e['invoice_no'] != null || e['supplier_name'] != null) ...[
            const SizedBox(height: 6),
            Text(
                'HĐ ${e['invoice_no'] ?? '—'}${e['supplier_name'] != null ? ' · ${e['supplier_name']}' : ''}'
                '${e['supplier_tax_code'] != null ? ' (MST ${e['supplier_tax_code']})' : ''}',
                style: theme.textTheme.bodySmall),
          ],
          if ('${e['note'] ?? ''}'.isNotEmpty) Text('Tài xế ghi: ${e['note']}', style: theme.textTheme.bodySmall),
          if ('${e['mgr_note'] ?? ''}'.isNotEmpty) Text('Quản lý: ${e['mgr_note']}', style: theme.textTheme.bodySmall),
          if ('${e['review_note'] ?? ''}'.isNotEmpty)
            Text('Kế toán: ${e['review_note']}', style: theme.textTheme.bodySmall?.copyWith(color: _red)),
          if (photos.isNotEmpty) ...[const SizedBox(height: 8), AttachmentStrip(photos)],
          if (canReview || canMgr || e['trip_id'] != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Wrap(alignment: WrapAlignment.end, spacing: 6, runSpacing: 4, children: [
                if (e['trip_id'] != null)
                  TextButton(
                    onPressed: () => Navigator.push(
                        context, MaterialPageRoute(builder: (_) => StaffTripScreen(tripId: e['trip_id'] as int))),
                    child: const Text('Xem chuyến'),
                  ),
                if (canMgr) ...[
                  OutlinedButton(onPressed: () => _mgr(context, false), child: const Text('QL không duyệt')),
                  FilledButton(onPressed: () => _mgr(context, true), child: const Text('QL duyệt')),
                ],
                if (canReview) ...[
                  OutlinedButton(onPressed: () => _review(context, false), child: const Text('Không hợp lệ')),
                  FilledButton(onPressed: () => _review(context, true), child: const Text('Hợp lệ')),
                ],
              ]),
            ),
        ]),
      ),
    );
  }
}

/// Danh sách chi phí chuyến tài xế kê, lọc theo trạng thái / loại chứng từ.
class ExpensesScreen extends StatefulWidget {
  const ExpensesScreen({super.key});

  @override
  State<ExpensesScreen> createState() => _ExpensesScreenState();
}

class _ExpensesScreenState extends State<ExpensesScreen> {
  String _filter = 'todo';
  int _gen = 0;

  Map<String, String> _query(AppSession s) => switch (_filter) {
        'todo' => s.can('expense.mgr_approve') && !s.can('expense.review') ? {'mgr': 'PENDING'} : {'status': 'SUBMITTED'},
        'mgr' => {'mgr': 'PENDING', 'status': 'SUBMITTED'},
        'invoice' => {'doc': 'invoice'},
        'no_invoice' => {'doc': 'no_invoice'},
        'approved' => {'status': 'APPROVED'},
        'settled' => {'status': 'SETTLED'},
        'rejected' => {'status': 'REJECTED'},
        _ => {},
      };

  @override
  Widget build(BuildContext context) {
    const filters = [
      ('todo', 'Cần xử lý'),
      ('mgr', 'Chờ quản lý'),
      ('invoice', 'Có hóa đơn'),
      ('no_invoice', 'Ngoài hóa đơn'),
      ('approved', 'Hợp lệ'),
      ('settled', 'Đã giải trừ'),
      ('rejected', 'Bị loại'),
      ('all', 'Tất cả'),
    ];
    return Scaffold(
      appBar: AppBar(title: const Text('Chi phí chuyến')),
      body: Column(children: [
        SizedBox(
          height: 52,
          child: ListView(scrollDirection: Axis.horizontal, padding: const EdgeInsets.symmetric(horizontal: 8), children: [
            for (final (k, l) in filters)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 8),
                child: ChoiceChip(
                    label: Text(l),
                    selected: _filter == k,
                    onSelected: (_) => setState(() {
                          _filter = k;
                          _gen++;
                        })),
              ),
          ]),
        ),
        Expanded(
          child: ApiList(
            key: ValueKey('exp$_gen'),
            empty: 'Không có khoản chi phí nào',
            load: (s) async => itemsOf(await s.api.get('/api/v1/expenses', query: {..._query(s), 'limit': '100'})),
            itemBuilder: (c, e, reload) => ExpenseCard(e, onChanged: reload),
          ),
        ),
      ]),
    );
  }
}
