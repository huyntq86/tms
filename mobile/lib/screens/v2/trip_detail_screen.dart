import 'package:flutter/material.dart';

import '../../core/container_scan.dart';
import '../../core/device.dart';
import '../../core/format.dart';
import '../../core/pending_store.dart';
import '../../core/session.dart';
import 'package:flutter/services.dart';

import '../../widgets/attachments.dart';
import '../../widgets/common.dart';
import '../../widgets/theme.dart';
import 'money_screen.dart';
import 'settlement_screen.dart';
import 'shift_screen.dart' show OrderKindBadge, TripStatusChip;

/// Chi tiết lệnh: nhận / từ chối, báo mốc từng chặng (GPS + ảnh EIR/phiếu), số cont / seal, báo sự cố, kê chi phí.
class TripDetailScreen extends StatefulWidget {
  const TripDetailScreen({super.key, required this.tripId});
  final int tripId;

  @override
  State<TripDetailScreen> createState() => _TripDetailScreenState();
}

class _TripDetailScreenState extends State<TripDetailScreen> {
  Map<String, dynamic>? _t;
  Map<String, dynamic>? _exp;
  List<Map<String, dynamic>> _msgs = [];
  final _msgCtl = TextEditingController();
  Object? _error;
  bool _busy = false;

  @override
  void dispose() {
    _msgCtl.dispose();
    super.dispose();
  }

  Future<void> _loadMessages() async {
    try {
      final r = await AppScope.read(context).api.get('/api/v1/trips/${widget.tripId}/messages');
      if (mounted) setState(() => _msgs = (r['items'] as List).cast<Map<String, dynamic>>());
    } catch (_) {
      // máy chủ bản cũ chưa có tin nhắn chuyến: bỏ qua
    }
  }

  /// Trao đổi với điều độ ngay trong chuyến (điều độ nhận thông báo, lưu vào nhật ký chuyến).
  Future<void> _sendMessage() async {
    final text = _msgCtl.text.trim();
    if (text.isEmpty || _busy) return;
    setState(() => _busy = true);
    try {
      await AppScope.read(context).api.post('/api/v1/trips/${widget.tripId}/messages', body: {'text': text});
      _msgCtl.clear();
      await _loadMessages();
    } catch (e) {
      if (mounted) showError(context, e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    try {
      final api = AppScope.read(context).api;
      final t = await api.get('/api/v1/trips/${widget.tripId}');
      if (!mounted) return;
      setState(() {
        _t = t;
        _error = null;
      });
      _loadMessages();
      if (t['status'] != 'ASSIGNED') {
        final e = await api.get('/api/v1/me/trips/${widget.tripId}/expenses');
        if (mounted) setState(() => _exp = e);
      }
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  List<Map<String, dynamic>> get _containers => (_t!['containers'] as List).cast<Map<String, dynamic>>();

  /// Quét / sửa số cont và seal của một container trong chuyến (gửi kèm ảnh vừa chụp).
  Future<void> _fixContainer(Map<String, dynamic> c) async {
    final input = await showModalBottomSheet<Map<String, dynamic>>(
        context: context, isScrollControlled: true, builder: (_) => _ContainerSheet(container: c));
    if (input == null || !mounted) return;
    final s = AppScope.read(context);
    await _run(() async {
      final photos = (input.remove('photos') as List<String>);
      final res = await s.outbox.send('Số cont ${input['container_no'] ?? input['seal_no']}',
          '/api/v1/me/trips/${widget.tripId}/containers/${c['id']}', input, PendingStore.newKey(), photos: photos);
      if (mounted) showOk(context, res == null ? 'Mất mạng: đã lưu, sẽ tự gửi khi có mạng' : 'Đã cập nhật số cont');
    });
  }

  Future<void> _newRequest() async {
    final nos = _containers.map((c) => c['no']).whereType<String>().join(', ');
    await Navigator.push(
        context,
        MaterialPageRoute(
            builder: (_) => SettlementRequestFormScreen(
                tripId: _t!['id'] as int, tripCode: _t!['code'] as String, containerNos: nos.isEmpty ? null : nos)));
    _load();
  }

  Future<void> _addExpense() async {
    await Navigator.push(
        context,
        MaterialPageRoute(
            builder: (_) => ExpenseFormScreen(
                tripId: _t!['id'] as int, tripCode: _t!['code'] as String, containers: _containers)));
    _load();
  }

  Future<void> _run(Future<void> Function() fn) async {
    setState(() => _busy = true);
    try {
      await fn();
      await _load();
    } catch (e) {
      if (mounted) showError(context, e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _accept() => _run(() async {
        await AppScope.read(context).api.post('/api/v1/trips/${widget.tripId}/accept');
      });

  Future<void> _reject() async {
    final reason = await _ask('Lý do từ chối lệnh', 'VD: xe hỏng, hết giờ lái...');
    if (reason == null) return;
    await _run(() async {
      await AppScope.read(context).api.post('/api/v1/trips/${widget.tripId}/reject', body: {'reason': reason});
    });
    if (mounted) Navigator.pop(context);
  }

  Future<String?> _ask(String title, String hint) async {
    final c = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: TextField(controller: c, autofocus: true, decoration: InputDecoration(hintText: hint)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Hủy')),
          FilledButton(
              onPressed: () => Navigator.pop(ctx, c.text.trim().isEmpty ? null : c.text.trim()),
              child: const Text('Gửi')),
        ],
      ),
    );
  }

  Future<void> _milestone(Map<String, dynamic> leg, String action) async {
    final needPhoto = action == 'DONE' && leg['photo_required'] == true;
    final input = await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      builder: (_) => _MilestoneSheet(leg: leg, action: action, trip: _t!, photoHint: needPhoto),
    );
    if (input == null || !mounted) return;
    final s = AppScope.read(context);
    await _run(() async {
      final fix = await Device.tryLocation();
      final photos = (input.remove('photos') as List<String>);
      final body = {'leg_id': leg['id'], 'action': action, ...input, if (fix != null) ...fix.toJson()};
      final res = await s.outbox.send('${_t!['code']} ${leg['label']}', '/api/v1/me/trips/${widget.tripId}/milestone',
          body, PendingStore.newKey(), photos: photos);
      if (!mounted) return;
      if (res == null) {
        showOk(context, 'Mất mạng: đã lưu mốc, sẽ tự gửi khi có mạng');
      } else {
        showOk(context, action == 'ARRIVE' ? 'Đã báo đến nơi' : 'Đã báo hoàn thành chặng');
      }
    });
  }

  Future<void> _incident() async {
    final input = await showModalBottomSheet<Map<String, dynamic>>(
        context: context, isScrollControlled: true, builder: (_) => const _IncidentSheet());
    if (input == null || !mounted) return;
    final s = AppScope.read(context);
    await _run(() async {
      final fix = await Device.tryLocation();
      final photos = (input.remove('photos') as List<String>);
      final body = {...input, if (fix != null) 'lat': fix.lat, if (fix != null) 'lng': fix.lng};
      final res = await s.outbox.send('Sự cố ${_t!['code']}', '/api/v1/me/trips/${widget.tripId}/incident', body,
          PendingStore.newKey(), photos: photos);
      if (mounted) showOk(context, res == null ? 'Đã lưu, sẽ gửi khi có mạng' : 'Đã báo sự cố cho điều độ');
    });
  }

  @override
  Widget build(BuildContext context) {
    final t = _t;
    return Scaffold(
      appBar: AppBar(title: Text(t == null ? 'Lệnh vận chuyển' : t['code'] as String)),
      body: t == null
          ? (_error != null ? ErrorRetry(error: _error!, onRetry: _load) : const Center(child: CircularProgressIndicator()))
          : RefreshIndicator(onRefresh: _load, child: _body(t)),
    );
  }

  Widget _body(Map<String, dynamic> t) {
    final theme = Theme.of(context);
    final legs = (t['legs'] as List).cast<Map<String, dynamic>>();
    final status = t['status'] as String;
    // chuyến đã chuyển cho tài xế khác: tài xế cũ chỉ xem lại, không thao tác
    final mine = t['handed_over'] != true;
    final running = mine && (status == 'ACCEPTED' || status == 'IN_PROGRESS');
    return ListView(padding: const EdgeInsets.all(16), children: [
      if (!mine)
        Card(
          color: const Color(0xFFFFF1E5),
          child: const Padding(
            padding: EdgeInsets.all(12),
            child: Text('Chuyến này đã chuyển cho tài xế khác. Bạn chỉ xem lại được, không báo mốc / sự cố được nữa. '
                'Chi phí bạn đã chi cho phần đường mình chạy vẫn kê được bên dưới.'),
          ),
        ),
      Card(
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              OrderKindBadge(t['order_kind'] as String?),
              const SizedBox(width: 8),
              Expanded(child: Text('${t['order_ref']}', style: theme.textTheme.titleMedium)),
              TripStatusChip(status, t['status_label'] as String?),
            ]),
            const SizedBox(height: 6),
            KeyValue('Khách hàng', (t['customer'] as String?) ?? '—'),
            KeyValue('Hãng tàu', (t['shipping_line'] as String?) ?? '—'),
            if (t['cutoff_cy'] != null) KeyValue('Cắt máng', formatDateTime(t['cutoff_cy'] as String?), bold: true),
            KeyValue('Xe / romooc', '${t['plate'] ?? '—'} ${t['trailer'] ?? ''}'),
            for (final c in (t['containers'] as List).cast<Map<String, dynamic>>())
              Row(children: [
                Expanded(child: KeyValue('Container ${c['size']}', '${c['no'] ?? '(chưa có số)'}  seal ${c['seal'] ?? '—'}')),
                if (mine && (status == 'ACCEPTED' || status == 'IN_PROGRESS' || status == 'COMPLETED'))
                  TextButton.icon(
                    onPressed: _busy ? null : () => _fixContainer(c),
                    icon: const Icon(Icons.document_scanner_outlined, size: 18),
                    label: Text(c['no'] == null ? 'Quét số' : 'Sửa'),
                  ),
              ]),
            if (t['dispatch_note'] != null) Padding(padding: const EdgeInsets.only(top: 6), child: Text('Điều độ: ${t['dispatch_note']}')),
          ]),
        ),
      ),
      if (mine && status == 'ASSIGNED')
        Row(children: [
          Expanded(child: OutlinedButton(onPressed: _busy ? null : _reject, child: const Text('Từ chối'))),
          const SizedBox(width: 12),
          Expanded(child: FilledButton(onPressed: _busy ? null : _accept, child: const Text('Nhận lệnh'))),
        ]),
      const SizedBox(height: 8),
      Padding(
        padding: const EdgeInsets.fromLTRB(4, 4, 4, 2),
        child: Row(children: [
          Expanded(child: Text('Các chặng', style: theme.textTheme.titleMedium)),
          Text('${legs.where((l) => l['status'] == 'DONE').length}/${legs.length} xong', style: const TextStyle(color: Ui.muted)),
        ]),
      ),
      Card(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(12, 14, 12, 4),
          child: Column(children: [
            for (var i = 0; i < legs.length; i++)
              _legCard(legs[i], running && legs[i]['id'] == t['next_leg_id'], last: i == legs.length - 1),
          ]),
        ),
      ),
      const SizedBox(height: 8),
      _chatSection(theme, mine),
      const SizedBox(height: 8),
      if (running)
        OutlinedButton.icon(
            onPressed: _busy ? null : _incident,
            icon: const Icon(Icons.report_problem_outlined),
            label: const Text('Báo sự cố')),
      if (running || status == 'COMPLETED' || !mine) ...[
        const SizedBox(height: 12),
        _expenseSection(theme),
      ],
    ]);
  }

  Widget _expenseSection(ThemeData theme) {
    final e = _exp;
    final items = ((e?['items'] as List?) ?? const []).cast<Map<String, dynamic>>();
    final groups = ((e?['by_category'] as List?) ?? const []).cast<Map<String, dynamic>>();
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            const Icon(Icons.receipt_long),
            const SizedBox(width: 8),
            Expanded(child: Text('Chi phí chuyến', style: theme.textTheme.titleMedium)),
            Flexible(
                child: Text(formatVnd((e?['total'] ?? '0').toString()),
                    textAlign: TextAlign.end, style: const TextStyle(fontWeight: FontWeight.w700))),
          ]),
          if (groups.isNotEmpty) ...[
            const Divider(),
            for (final g in groups)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 2),
                child: Row(children: [
                  Expanded(child: Text('${g['category']}${(g['count'] as int) > 1 ? ' ×${g['count']}' : ''}')),
                  Text(formatVnd(g['total'].toString())),
                ]),
              ),
          ],
          if (items.isNotEmpty) ...[
            const Divider(),
            for (final x in items)
              ListTile(
                dense: true,
                contentPadding: EdgeInsets.zero,
                leading: Icon(
                  (x['photos'] as List).isEmpty ? Icons.description_outlined : Icons.photo_library_outlined,
                  size: 20,
                ),
                title: Text('${x['category']}${x['container_no'] != null ? ' · ${x['container_no']}' : ''}'),
                subtitle: Text([
                  '${x['status_label'] ?? x['status']}',
                  expenseDocText(x),
                  '${(x['photos'] as List).length} tệp',
                  if (x['request_code'] != null) '${x['request_code']}',
                  if (x['review_note'] != null) 'KT: ${x['review_note']}',
                ].join(' · ')),
                trailing: Text(formatVnd(x['total'].toString()),
                    style: TextStyle(
                        decoration: x['status'] == 'REJECTED' ? TextDecoration.lineThrough : null,
                        color: x['status'] == 'REJECTED' ? Colors.grey : null)),
              ),
          ],
          if (items.isEmpty)
            const Padding(
                padding: EdgeInsets.symmetric(vertical: 8),
                child: Text('Chưa kê khoản nào. Lo-lo, kiểm hóa, cắt máng, lưu kho bãi... kê ngay khi trả tiền.')),
          if (e != null && (e['invoice_total'] != null)) ...[
            const Divider(),
            KeyValue('Có hóa đơn', formatVnd('${e['invoice_total']}')),
            KeyValue('Ngoài hóa đơn', formatVnd('${e['no_invoice_total']}')),
          ],
          for (final q in ((e?['requests'] as List?) ?? const []).cast<Map<String, dynamic>>())
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              leading: const Icon(Icons.fact_check_outlined, size: 20),
              title: Text('${q['code']} · đề nghị ${formatVnd('${q['requested_total']}')}'),
              subtitle: Text('${q['status_label']}'
                  '${q['status'] == 'SETTLED' ? ' · giải trừ ${formatVnd('${q['approved_total']}')}' : ''}'),
              onTap: () async {
                await Navigator.push(context,
                    MaterialPageRoute(builder: (_) => SettlementRequestDetailScreen(id: q['id'] as int)));
                _load();
              },
            ),
          const SizedBox(height: 4),
          Row(children: [
            Expanded(
              child: FilledButton.icon(
                  onPressed: _busy ? null : _addExpense, icon: const Icon(Icons.add), label: const Text('Thêm chi phí')),
            ),
            if (((e?['open_expense_ids'] as List?) ?? const []).isNotEmpty) ...[
              const SizedBox(width: 8),
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: _busy ? null : _newRequest,
                  icon: const Icon(Icons.fact_check_outlined),
                  label: Text('Lập phiếu giải trừ (${(e!['open_expense_ids'] as List).length})'),
                ),
              ),
            ],
          ]),
        ]),
      ),
    );
  }

  Widget _chatSection(ThemeData theme, bool mine) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            const Icon(Icons.chat_bubble_outline, size: 20, color: Ui.info),
            const SizedBox(width: 8),
            Expanded(child: Text('Trao đổi với điều độ', style: theme.textTheme.titleMedium)),
          ]),
          const SizedBox(height: 10),
          if (_msgs.isEmpty)
            const Text('Chưa có tin nhắn. Hỏi điều độ về lệnh, cổng, giờ hạ… tại đây.', style: TextStyle(color: Ui.muted)),
          for (final m in _msgs)
            Align(
              alignment: m['mine'] == true ? Alignment.centerRight : Alignment.centerLeft,
              child: Container(
                constraints: const BoxConstraints(maxWidth: 300),
                margin: const EdgeInsets.only(bottom: 8),
                padding: const EdgeInsets.fromLTRB(12, 8, 12, 9),
                decoration: BoxDecoration(
                  color: m['mine'] == true ? theme.colorScheme.primary.withValues(alpha: .1) : Ui.grayBg,
                  borderRadius: BorderRadius.only(
                    topLeft: Radius.circular(m['mine'] == true ? 14 : 4),
                    topRight: Radius.circular(m['mine'] == true ? 4 : 14),
                    bottomLeft: const Radius.circular(14),
                    bottomRight: const Radius.circular(14),
                  ),
                ),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('${m['mine'] == true ? 'Bạn' : (m['by'] ?? 'Điều độ')} · ${formatDateTime(m['at'] as String?)}',
                      style: const TextStyle(fontSize: 11.5, color: Ui.muted)),
                  const SizedBox(height: 2),
                  Text('${m['text']}', style: const TextStyle(fontSize: 14.5)),
                ]),
              ),
            ),
          if (mine) ...[
            const SizedBox(height: 4),
            Row(children: [
              Expanded(
                child: TextField(
                  controller: _msgCtl,
                  maxLength: 500,
                  minLines: 1,
                  maxLines: 3,
                  textInputAction: TextInputAction.send,
                  onSubmitted: (_) => _sendMessage(),
                  decoration: const InputDecoration(hintText: 'Nhắn điều độ…', counterText: ''),
                ),
              ),
              const SizedBox(width: 8),
              IconButton.filled(onPressed: _busy ? null : _sendMessage, icon: const Icon(Icons.send_rounded)),
            ]),
          ],
        ]),
      ),
    );
  }

  Widget _legCard(Map<String, dynamic> lg, bool isNext, {bool last = false}) {
    final st = lg['status'] as String;
    final (Color dotBg, Color dotFg, Widget dotChild) = switch (st) {
      'DONE' => (Ui.ok, Colors.white, const Icon(Icons.check, size: 16, color: Colors.white)),
      'ARRIVED' => (Ui.info, Colors.white, Text('${lg['seq']}', style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w700))),
      'SKIPPED' => (Ui.grayBg, Ui.faint, const Icon(Icons.remove, size: 16, color: Ui.faint)),
      _ => (Colors.white, Ui.muted, Text('${lg['seq']}', style: const TextStyle(color: Ui.muted, fontWeight: FontWeight.w700))),
    };
    // Đường nối giữa các chặng vẽ bằng Stack (không dùng IntrinsicHeight để tránh lỗi đo với ảnh / nút)
    return Stack(children: [
      if (!last) Positioned(left: 13, top: 30, bottom: 0, width: 2, child: ColoredBox(color: st == 'DONE' ? Ui.ok : Ui.line)),
      Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Container(
          width: 28,
          height: 28,
          alignment: Alignment.center,
          decoration: BoxDecoration(
              color: dotBg, shape: BoxShape.circle, border: Border.all(color: st == 'PENDING' ? Ui.field : dotBg, width: 2)),
          child: dotChild,
        ),
        const SizedBox(width: 12),
        Expanded(
          child: Container(
            margin: const EdgeInsets.only(bottom: 14),
            padding: isNext ? const EdgeInsets.all(10) : EdgeInsets.zero,
            decoration: isNext ? BoxDecoration(color: Ui.warnBg, borderRadius: BorderRadius.circular(10)) : null,
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(child: Text('${lg['label']}', style: TextStyle(fontWeight: FontWeight.w600, color: dotFg == Ui.faint ? Ui.faint : Ui.ink))),
            if (lg['wait_minutes'] != null) Text('chờ ${lg['wait_minutes']}\'', style: const TextStyle(color: Ui.muted)),
          ]),
          Padding(
            padding: const EdgeInsets.only(top: 2),
            child: Text([lg['location'] ?? 'Chưa có địa điểm', if (lg['address'] != null) lg['address']].join(' · '),
                style: const TextStyle(color: Ui.muted)),
          ),
          if (lg['order_label'] != null) _orderBoxFor(context, lg),
          if (lg['arrived_at'] != null || lg['done_at'] != null)
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text('Đến ${formatDateTime(lg['arrived_at'] as String?)} · Xong ${formatDateTime(lg['done_at'] as String?)}',
                  style: TextStyle(color: Colors.grey.shade700)),
            ),
          if (isNext)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: Row(children: [
                if (st == 'PENDING') ...[
                  Expanded(
                      child: OutlinedButton(
                          onPressed: _busy ? null : () => _milestone(lg, 'ARRIVE'), child: const Text('Đã đến'))),
                  const SizedBox(width: 8),
                ],
                Expanded(
                    child: FilledButton(
                        onPressed: _busy ? null : () => _milestone(lg, 'DONE'), child: const Text('Hoàn thành'))),
              ]),
            ),
            ]),
          ),
        ),
      ]),
    ]);
  }
}

/// Lệnh hãng tàu / cảng của chặng (số lệnh, mã PIN, hạn, file) để đưa cổng cảng / depot.
Widget _orderBoxFor(BuildContext context, Map<String, dynamic> lg) {
  final no = lg['order_no'] as String?;
  final pin = lg['order_pin'] as String?;
  final files = (lg['order_files'] as List?) ?? const [];
  final done = lg['status'] == 'DONE' || lg['status'] == 'SKIPPED';
  if (no == null && files.isEmpty && done) return const SizedBox.shrink();
  Widget copyable(String label, String v) => InkWell(
        onTap: () {
          Clipboard.setData(ClipboardData(text: v));
          showOk(context, 'Đã chép $label');
        },
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 2),
          child: Text.rich(TextSpan(children: [
            TextSpan(text: '$label: '),
            TextSpan(text: v, style: const TextStyle(fontWeight: FontWeight.w700, fontFamily: 'monospace')),
            const TextSpan(text: '  ⧉', style: TextStyle(color: Colors.grey)),
          ])),
        ),
      );
  return Container(
    margin: const EdgeInsets.only(top: 6),
    padding: const EdgeInsets.all(10),
    decoration: BoxDecoration(
      color: no == null ? const Color(0xFFFFF4E0) : const Color(0xFFF1F6FC),
      borderRadius: BorderRadius.circular(8),
    ),
    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text('${lg['order_label']}', style: const TextStyle(fontWeight: FontWeight.w600)),
      if (no == null)
        const Text('Chưa có lệnh – điều độ sẽ gửi, có lệnh app sẽ báo', style: TextStyle(color: Color(0xFF8A5A00)))
      else ...[
        copyable('Số lệnh', no),
        if (pin != null) copyable('Mã PIN', pin),
        if (lg['order_expires_at'] != null) Text('Hạn lệnh: ${formatDateTime(lg['order_expires_at'] as String?)}'),
      ],
      if (lg['order_note'] != null) Text('${lg['order_note']}', style: TextStyle(color: Colors.grey.shade800)),
      if (files.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 6), child: AttachmentStrip(files, size: 56)),
    ]),
  );
}

class _MilestoneSheet extends StatefulWidget {
  const _MilestoneSheet({required this.leg, required this.action, required this.trip, required this.photoHint});
  final Map<String, dynamic> leg;
  final String action;
  final Map<String, dynamic> trip;
  final bool photoHint;

  @override
  State<_MilestoneSheet> createState() => _MilestoneSheetState();
}

class _MilestoneSheetState extends State<_MilestoneSheet> {
  final _cont = TextEditingController();
  final _seal = TextEditingController();
  final _note = TextEditingController();
  final List<String> _photos = [];
  int? _containerId;

  List<Map<String, dynamic>> get _conts => (widget.trip['containers'] as List).cast<Map<String, dynamic>>();

  Future<void> _scan(bool container) async {
    final r = container ? await scanContainerNo(context) : await scanSealNo(context);
    if (r == null) return;
    setState(() {
      (container ? _cont : _seal).text = r.value;
      _photos.add(r.photoPath); // ảnh quét làm bằng chứng
    });
  }

  bool get _askCont =>
      widget.action == 'DONE' && const ['PICKUP_EMPTY', 'PICKUP_FULL', 'PICKUP', 'STUFFING'].contains(widget.leg['leg_type']);

  @override
  void initState() {
    super.initState();
    final conts = (widget.trip['containers'] as List).cast<Map<String, dynamic>>();
    if (conts.length == 1) {
      _containerId = conts.first['id'] as int?;
      _cont.text = (conts.first['no'] as String?) ?? '';
      _seal.text = (conts.first['seal'] as String?) ?? '';
    }
  }

  @override
  Widget build(BuildContext context) {
    final done = widget.action == 'DONE';
    return Padding(
      padding: EdgeInsets.fromLTRB(16, 16, 16, MediaQuery.of(context).viewInsets.bottom + 16),
      child: SingleChildScrollView(
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
          Text('${done ? 'Hoàn thành' : 'Đến nơi'}: ${widget.leg['label']}', style: Theme.of(context).textTheme.titleLarge),
          Text((widget.leg['location'] as String?) ?? ''),
          const SizedBox(height: 12),
          if (_askCont) ...[
            if (_conts.length > 1)
              DropdownButtonFormField<int>(
                value: _containerId,
                decoration: const InputDecoration(labelText: 'Container'),
                items: [
                  for (final c in _conts)
                    DropdownMenuItem(value: c['id'] as int, child: Text('${c['size']} · ${c['no'] ?? '(chưa có số)'}')),
                ],
                onChanged: (v) => setState(() {
                  _containerId = v;
                  final c = _conts.firstWhere((x) => x['id'] == v);
                  _cont.text = (c['no'] as String?) ?? '';
                  _seal.text = (c['seal'] as String?) ?? '';
                }),
              ),
            TextField(
                controller: _cont,
                textCapitalization: TextCapitalization.characters,
                decoration: InputDecoration(
                  labelText: 'Số container (VD: MSKU1234565)',
                  suffixIcon: IconButton(
                      tooltip: 'Quét bằng camera', icon: const Icon(Icons.document_scanner_outlined), onPressed: () => _scan(true)),
                )),
            const SizedBox(height: 8),
            TextField(
                controller: _seal,
                textCapitalization: TextCapitalization.characters,
                decoration: InputDecoration(
                  labelText: 'Số seal',
                  suffixIcon: IconButton(
                      tooltip: 'Quét bằng camera', icon: const Icon(Icons.document_scanner_outlined), onPressed: () => _scan(false)),
                )),
            const SizedBox(height: 8),
          ],
          if (done) ...[
            Wrap(spacing: 8, children: [
              for (final p in _photos) Chip(label: Text('Ảnh ${_photos.indexOf(p) + 1}'), onDeleted: () => setState(() => _photos.remove(p))),
            ]),
            OutlinedButton.icon(
              onPressed: () async {
                final p = await Device.takePhoto();
                if (p != null) setState(() => _photos.add(p));
              },
              icon: const Icon(Icons.photo_camera),
              label: Text(widget.photoHint ? 'Chụp EIR / phiếu giao nhận' : 'Chụp ảnh (EIR, phiếu, hiện trường)'),
            ),
          ],
          const SizedBox(height: 8),
          TextField(controller: _note, decoration: const InputDecoration(labelText: 'Ghi chú')),
          const SizedBox(height: 12),
          FilledButton(
            onPressed: () => Navigator.pop(context, {
              if (_askCont && _cont.text.trim().isNotEmpty) 'container_no': _cont.text.trim().toUpperCase(),
              if (_askCont && _containerId != null && (_cont.text.trim().isNotEmpty || _seal.text.trim().isNotEmpty))
                'container_id': _containerId,
              if (_askCont && _seal.text.trim().isNotEmpty) 'seal_no': _seal.text.trim().toUpperCase(),
              if (_note.text.trim().isNotEmpty) 'note': _note.text.trim(),
              'photos': List<String>.from(_photos),
            }),
            child: const Text('Gửi'),
          ),
        ]),
      ),
    );
  }
}

class _IncidentSheet extends StatefulWidget {
  const _IncidentSheet();

  @override
  State<_IncidentSheet> createState() => _IncidentSheetState();
}

class _IncidentSheetState extends State<_IncidentSheet> {
  static const kinds = {
    'BREAKDOWN': 'Hỏng xe',
    'ACCIDENT': 'Tai nạn / va chạm',
    'WAITING': 'Chờ lâu ở cảng / kho',
    'CONTAINER_DAMAGE': 'Cont hư / sai số',
    'POLICE': 'Bị kiểm tra / phạt',
    'OTHER': 'Khác',
  };
  String _kind = 'WAITING';
  final _note = TextEditingController();
  final List<String> _photos = [];

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: EdgeInsets.fromLTRB(16, 16, 16, MediaQuery.of(context).viewInsets.bottom + 16),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
        Text('Báo sự cố', style: Theme.of(context).textTheme.titleLarge),
        const SizedBox(height: 12),
        DropdownButtonFormField<String>(
          value: _kind,
          items: [for (final e in kinds.entries) DropdownMenuItem(value: e.key, child: Text(e.value))],
          onChanged: (v) => setState(() => _kind = v ?? 'OTHER'),
        ),
        const SizedBox(height: 8),
        TextField(controller: _note, maxLines: 3, decoration: const InputDecoration(labelText: 'Mô tả')),
        const SizedBox(height: 8),
        OutlinedButton.icon(
          onPressed: () async {
            final p = await Device.takePhoto();
            if (p != null) setState(() => _photos.add(p));
          },
          icon: const Icon(Icons.photo_camera),
          label: Text('Chụp ảnh (${_photos.length})'),
        ),
        const SizedBox(height: 12),
        FilledButton(
          onPressed: () {
            if (_note.text.trim().isEmpty) return;
            Navigator.pop(context, {'kind': _kind, 'note': _note.text.trim(), 'photos': List<String>.from(_photos)});
          },
          child: const Text('Gửi cho điều độ'),
        ),
      ]),
    );
  }
}



/// Quét / sửa số container và seal của một container trong chuyến.
class _ContainerSheet extends StatefulWidget {
  const _ContainerSheet({required this.container});
  final Map<String, dynamic> container;

  @override
  State<_ContainerSheet> createState() => _ContainerSheetState();
}

class _ContainerSheetState extends State<_ContainerSheet> {
  late final _cont = TextEditingController(text: (widget.container['no'] as String?) ?? '');
  late final _seal = TextEditingController(text: (widget.container['seal'] as String?) ?? '');
  final _note = TextEditingController();
  final List<String> _photos = [];

  Future<void> _scan(bool container) async {
    final r = container ? await scanContainerNo(context) : await scanSealNo(context);
    if (r == null) return;
    setState(() {
      (container ? _cont : _seal).text = r.value;
      _photos.add(r.photoPath);
    });
  }

  @override
  Widget build(BuildContext context) {
    final no = ContainerNo.clean(_cont.text);
    final validNo = no.isEmpty || ContainerNo.valid(no);
    return Padding(
      padding: EdgeInsets.fromLTRB(16, 16, 16, MediaQuery.of(context).viewInsets.bottom + 16),
      child: SingleChildScrollView(
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
          Text('Container ${widget.container['size']}', style: Theme.of(context).textTheme.titleLarge),
          const SizedBox(height: 12),
          FilledButton.icon(
            onPressed: () => _scan(true),
            icon: const Icon(Icons.document_scanner_outlined),
            label: const Text('Quét số cont bằng camera'),
          ),
          const SizedBox(height: 8),
          TextField(
            controller: _cont,
            textCapitalization: TextCapitalization.characters,
            onChanged: (_) => setState(() {}),
            decoration: InputDecoration(
              labelText: 'Số container',
              errorText: validNo ? null : 'Số cont chưa đúng (4 chữ + 7 số, số cuối là số kiểm tra)',
            ),
          ),
          const SizedBox(height: 8),
          TextField(
            controller: _seal,
            textCapitalization: TextCapitalization.characters,
            decoration: InputDecoration(
              labelText: 'Số seal',
              suffixIcon: IconButton(
                  tooltip: 'Quét seal', icon: const Icon(Icons.document_scanner_outlined), onPressed: () => _scan(false)),
            ),
          ),
          const SizedBox(height: 8),
          Wrap(spacing: 8, children: [
            for (var i = 0; i < _photos.length; i++)
              Chip(label: Text('Ảnh ${i + 1}'), onDeleted: () => setState(() => _photos.removeAt(i))),
          ]),
          OutlinedButton.icon(
            onPressed: () async {
              final p = await Device.takePhoto();
              if (p != null) setState(() => _photos.add(p));
            },
            icon: const Icon(Icons.photo_camera),
            label: const Text('Chụp thêm ảnh cửa cont / seal'),
          ),
          TextField(controller: _note, decoration: const InputDecoration(labelText: 'Ghi chú')),
          const SizedBox(height: 12),
          FilledButton(
            onPressed: !validNo || (no.isEmpty && _seal.text.trim().isEmpty)
                ? null
                : () => Navigator.pop(context, {
                      if (no.isNotEmpty) 'container_no': no,
                      if (_seal.text.trim().isNotEmpty) 'seal_no': _seal.text.trim().toUpperCase(),
                      if (_note.text.trim().isNotEmpty) 'note': _note.text.trim(),
                      'photos': List<String>.from(_photos),
                    }),
            child: const Text('Lưu số cont'),
          ),
        ]),
      ),
    );
  }
}
