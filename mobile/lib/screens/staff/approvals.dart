import 'package:flutter/material.dart';

import '../../core/format.dart';
import '../../core/session.dart';
import 'common.dart';

/// Các loại việc chờ duyệt, mỗi loại chỉ hiện với người có quyền.
class _Kind {
  const _Kind(this.key, this.label, this.perms);
  final String key;
  final String label;
  final List<String> perms;
}

const _kinds = [
  _Kind('advance', 'Tạm ứng', ['advance.approve']),
  _Kind('advance_pay', 'Chi tạm ứng', ['cash.manage']),
  _Kind('expense', 'Chi phí', ['expense.review']),
  _Kind('payitem', 'Thưởng/phạt', ['payitem.approve']),
  _Kind('leave', 'Nghỉ phép', ['leave.approve']),
  _Kind('shift', 'Ca cần duyệt', ['shift.review']),
];

const approvalPerms = ['advance.approve', 'cash.manage', 'expense.review', 'payitem.approve', 'leave.approve', 'shift.review'];

class ApprovalsTab extends StatefulWidget {
  const ApprovalsTab({super.key});

  @override
  State<ApprovalsTab> createState() => _ApprovalsTabState();
}

class _ApprovalsTabState extends State<ApprovalsTab> {
  String? _kind;

  Future<List<Map<String, dynamic>>> _load(AppSession s) async {
    final api = s.api;
    switch (_kind) {
      case 'advance':
        return itemsOf(await api.get('/api/v1/advances', query: {'status': 'REQUESTED', 'limit': '100'}));
      case 'advance_pay':
        return itemsOf(await api.get('/api/v1/advances', query: {'status': 'APPROVED', 'limit': '100'}));
      case 'expense':
        return itemsOf(await api.get('/api/v1/expenses', query: {'status': 'SUBMITTED', 'limit': '100'}));
      case 'payitem':
        return itemsOf(await api.get('/api/v1/pay-items', query: {'status': 'PENDING', 'limit': '100'}));
      case 'leave':
        return itemsOf(await api.get('/api/v1/leaves', query: {'limit': '100'})).where((x) => x['status'] == 'PENDING').toList();
      case 'shift':
        return itemsOf(await api.get('/api/v1/shifts', query: {'status': 'NEEDS_REVIEW', 'limit': '100'}));
    }
    return [];
  }

  Future<void> _decide(BuildContext ctx, String path, Map<String, dynamic> body, String ok, VoidCallback reload) async {
    final s = AppScope.read(ctx);
    if (await runAction(ctx, () => s.api.post(path, body: body), ok)) reload();
  }

  Widget _buttons(BuildContext ctx, VoidCallback reload,
      {required String approvePath, required String rejectPath, Map<String, dynamic> approveBody = const {},
      bool rejectNeedsReason = false, String approveLabel = 'Duyệt', String rejectLabel = 'Từ chối'}) {
    return Row(mainAxisAlignment: MainAxisAlignment.end, children: [
      TextButton(
        onPressed: () async {
          String? note;
          if (rejectNeedsReason) {
            note = await askText(ctx, rejectLabel, 'Lý do');
            if (note == null) return;
          }
          if (!ctx.mounted) return;
          _decide(ctx, rejectPath, {'note': note, 'reason': note, 'approve': false}, 'Đã từ chối', reload);
        },
        child: Text(rejectLabel, style: const TextStyle(color: Colors.red)),
      ),
      const SizedBox(width: 8),
      FilledButton(onPressed: () => _decide(ctx, approvePath, approveBody, 'Đã xử lý', reload), child: Text(approveLabel)),
    ]);
  }

  Widget _item(BuildContext ctx, Map<String, dynamic> x, VoidCallback reload) {
    final id = x['id'];
    late final String title;
    late final String sub;
    late final Widget actions;
    switch (_kind) {
      case 'advance':
      case 'advance_pay':
        title = '${x['driver']} · ${formatVnd(x['amount'] as String?)}';
        sub = '${x['purpose'] == 'SALARY' ? 'Ứng lương' : 'Chi phí chuyến'}${x['trip_code'] != null ? ' · ${x['trip_code']}' : ''}\n${x['reason'] ?? ''}';
        actions = _kind == 'advance'
            ? _buttons(ctx, reload, approvePath: '/api/v1/advances/$id/approve', rejectPath: '/api/v1/advances/$id/reject',
                rejectNeedsReason: true)
            : Row(mainAxisAlignment: MainAxisAlignment.end, children: [
                FilledButton.icon(
                  icon: const Icon(Icons.payments_outlined),
                  onPressed: () => _decide(ctx, '/api/v1/advances/$id/pay', {'method': 'CASH'}, 'Đã chi tiền mặt', reload),
                  label: const Text('Chi tiền mặt'),
                ),
              ]);
      case 'expense':
        title = '${x['driver'] ?? ''} · ${x['category']} · ${formatVnd(x['total'] as String?)}';
        sub = '${formatDate(x['spent_on'] as String?)}${x['trip_code'] != null ? ' · ${x['trip_code']}' : ''}'
            '${x['invoice_no'] != null ? '\nHĐ ${x['invoice_no']} · ${x['supplier_name'] ?? ''}' : ''}'
            '${((x['photos'] as List?)?.isNotEmpty ?? false) ? '\n${(x['photos'] as List).length} ảnh chứng từ' : ''}';
        actions = _buttons(ctx, reload, approvePath: '/api/v1/expenses/$id/approve', rejectPath: '/api/v1/expenses/$id/reject',
            rejectNeedsReason: true, approveLabel: 'Hợp lệ', rejectLabel: 'Không hợp lệ');
      case 'payitem':
        const kinds = {'BONUS': 'Thưởng', 'PENALTY': 'Phạt', 'ADD': 'Cộng', 'DEDUCT': 'Trừ'};
        title = '${x['driver']} · ${kinds[x['kind']] ?? x['kind']} ${formatVnd(x['amount'] as String?)}';
        sub = '${x['reason'] ?? ''}';
        actions = _buttons(ctx, reload, approvePath: '/api/v1/pay-items/$id/approve', rejectPath: '/api/v1/pay-items/$id/reject');
      case 'leave':
        const types = {'PAID': 'Nghỉ có lương', 'UNPAID': 'Không lương', 'SICK': 'Ốm'};
        title = '${x['driver']} · ${types[x['leave_type']] ?? x['leave_type']}';
        sub = '${formatDate(x['date_from'] as String?)} → ${formatDate(x['date_to'] as String?)}\n${x['reason'] ?? ''}';
        actions = _buttons(ctx, reload, approvePath: '/api/v1/leaves/$id/approve', rejectPath: '/api/v1/leaves/$id/reject');
      case 'shift':
        title = '${x['driver']} · ${formatDate(x['business_date'] as String?)} · ${x['plate'] ?? ''}';
        sub = 'Vào ${formatDateTime(x['checkin_at'] as String?)}${x['checkout_at'] != null ? ' · Ra ${formatDateTime(x['checkout_at'] as String?)}' : ''}'
            '\nLý do: ${x['review_reason'] ?? ''}';
        actions = _buttons(ctx, reload, approvePath: '/api/v1/shifts/$id/review', rejectPath: '/api/v1/shifts/$id/review',
            approveBody: {'approve': true}, rejectNeedsReason: true, approveLabel: 'Công nhận', rejectLabel: 'Không công nhận');
      default:
        title = '';
        sub = '';
        actions = const SizedBox();
    }
    return Card(
      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 12, 12, 8),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(title, style: const TextStyle(fontWeight: FontWeight.w600)),
          if (sub.trim().isNotEmpty) Padding(padding: const EdgeInsets.only(top: 4), child: Text(sub.trim())),
          actions,
        ]),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final kinds = _kinds.where((k) => s.canAny(k.perms)).toList();
    if (kinds.isEmpty) return const Center(child: Text('Không có quyền duyệt'));
    _kind ??= kinds.first.key;
    if (!kinds.any((k) => k.key == _kind)) _kind = kinds.first.key;
    return Column(children: [
      SizedBox(
        height: 52,
        child: ListView(scrollDirection: Axis.horizontal, padding: const EdgeInsets.symmetric(horizontal: 8), children: [
          for (final k in kinds)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 8),
              child: ChoiceChip(label: Text(k.label), selected: _kind == k.key, onSelected: (_) => setState(() => _kind = k.key)),
            ),
        ]),
      ),
      Expanded(child: ApiList(key: ValueKey(_kind), load: _load, empty: 'Không có việc chờ xử lý', itemBuilder: _item)),
    ]);
  }
}
