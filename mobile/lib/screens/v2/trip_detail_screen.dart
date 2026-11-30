import 'package:flutter/material.dart';

import '../../core/device.dart';
import '../../core/format.dart';
import '../../core/pending_store.dart';
import '../../core/session.dart';
import '../../widgets/common.dart';
import 'money_screen.dart';
import 'shift_screen.dart' show TripStatusChip;

/// Chi tiết lệnh: nhận / từ chối, báo mốc từng chặng (GPS + ảnh EIR/phiếu), số cont / seal, báo sự cố, kê chi phí.
class TripDetailScreen extends StatefulWidget {
  const TripDetailScreen({super.key, required this.tripId});
  final int tripId;

  @override
  State<TripDetailScreen> createState() => _TripDetailScreenState();
}

class _TripDetailScreenState extends State<TripDetailScreen> {
  Map<String, dynamic>? _t;
  Object? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    try {
      final t = await AppScope.read(context).api.get('/api/v1/trips/${widget.tripId}');
      setState(() {
        _t = t;
        _error = null;
      });
    } catch (e) {
      setState(() => _error = e);
    }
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
    final running = status == 'ACCEPTED' || status == 'IN_PROGRESS';
    return ListView(padding: const EdgeInsets.all(16), children: [
      Card(
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              Expanded(child: Text('${t['order_kind'] == 'EXPORT' ? 'Xuất' : t['order_kind'] == 'IMPORT' ? 'Nhập' : 'Nội địa'} · ${t['order_ref']}', style: theme.textTheme.titleMedium)),
              TripStatusChip(status, t['status_label'] as String?),
            ]),
            const SizedBox(height: 6),
            KeyValue('Khách hàng', (t['customer'] as String?) ?? '—'),
            KeyValue('Hãng tàu', (t['shipping_line'] as String?) ?? '—'),
            if (t['cutoff_cy'] != null) KeyValue('Cắt máng', formatDateTime(t['cutoff_cy'] as String?), bold: true),
            KeyValue('Xe / romooc', '${t['plate'] ?? '—'} ${t['trailer'] ?? ''}'),
            for (final c in (t['containers'] as List).cast<Map<String, dynamic>>())
              KeyValue('Container ${c['size']}', '${c['no'] ?? '(chưa có số)'}  seal ${c['seal'] ?? '—'}'),
            if (t['dispatch_note'] != null) Padding(padding: const EdgeInsets.only(top: 6), child: Text('Điều độ: ${t['dispatch_note']}')),
          ]),
        ),
      ),
      if (status == 'ASSIGNED')
        Row(children: [
          Expanded(child: OutlinedButton(onPressed: _busy ? null : _reject, child: const Text('Từ chối'))),
          const SizedBox(width: 12),
          Expanded(child: FilledButton(onPressed: _busy ? null : _accept, child: const Text('Nhận lệnh'))),
        ]),
      const SizedBox(height: 8),
      Text('Các chặng', style: theme.textTheme.titleMedium),
      for (final lg in legs) _legCard(lg, running && lg['id'] == t['next_leg_id']),
      const SizedBox(height: 8),
      if (running || status == 'COMPLETED')
        Wrap(spacing: 8, children: [
          if (running) OutlinedButton.icon(onPressed: _busy ? null : _incident, icon: const Icon(Icons.report_problem_outlined), label: const Text('Báo sự cố')),
          OutlinedButton.icon(
            onPressed: () => Navigator.push(context, MaterialPageRoute(builder: (_) => ExpenseFormScreen(tripId: t['id'] as int, tripCode: t['code'] as String))),
            icon: const Icon(Icons.receipt_long),
            label: const Text('Kê chi phí chuyến'),
          ),
        ]),
    ]);
  }

  Widget _legCard(Map<String, dynamic> lg, bool isNext) {
    final st = lg['status'] as String;
    final icon = switch (st) {
      'DONE' => const Icon(Icons.check_circle, color: Color(0xFF1F7A46)),
      'ARRIVED' => const Icon(Icons.place, color: Color(0xFF2A5D9F)),
      'SKIPPED' => const Icon(Icons.remove_circle_outline, color: Colors.grey),
      _ => const Icon(Icons.radio_button_unchecked),
    };
    return Card(
      color: isNext ? const Color(0xFFF2F8F6) : null,
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            icon,
            const SizedBox(width: 8),
            Expanded(child: Text('${lg['seq']}. ${lg['label']}', style: const TextStyle(fontWeight: FontWeight.w600))),
            if (lg['wait_minutes'] != null) Text('chờ ${lg['wait_minutes']}\''),
          ]),
          Padding(
            padding: const EdgeInsets.only(left: 32, top: 2),
            child: Text([lg['location'] ?? 'Chưa có địa điểm', if (lg['address'] != null) lg['address']].join(' · ')),
          ),
          if (lg['arrived_at'] != null || lg['done_at'] != null)
            Padding(
              padding: const EdgeInsets.only(left: 32, top: 2),
              child: Text('Đến ${formatDateTime(lg['arrived_at'] as String?)} · Xong ${formatDateTime(lg['done_at'] as String?)}',
                  style: TextStyle(color: Colors.grey.shade700)),
            ),
          if (isNext)
            Padding(
              padding: const EdgeInsets.only(top: 8, left: 32),
              child: Row(children: [
                if (st == 'PENDING')
                  OutlinedButton(onPressed: _busy ? null : () => _milestone(lg, 'ARRIVE'), child: const Text('Đã đến')),
                const SizedBox(width: 8),
                FilledButton(onPressed: _busy ? null : () => _milestone(lg, 'DONE'), child: const Text('Hoàn thành')),
              ]),
            ),
        ]),
      ),
    );
  }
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

  bool get _askCont =>
      widget.action == 'DONE' && const ['PICKUP_EMPTY', 'PICKUP_FULL', 'PICKUP', 'STUFFING'].contains(widget.leg['leg_type']);

  @override
  void initState() {
    super.initState();
    final conts = (widget.trip['containers'] as List).cast<Map<String, dynamic>>();
    if (conts.length == 1) {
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
            TextField(
                controller: _cont,
                textCapitalization: TextCapitalization.characters,
                decoration: const InputDecoration(labelText: 'Số container (VD: MSKU1234565)')),
            const SizedBox(height: 8),
            TextField(controller: _seal, textCapitalization: TextCapitalization.characters, decoration: const InputDecoration(labelText: 'Số seal')),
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

