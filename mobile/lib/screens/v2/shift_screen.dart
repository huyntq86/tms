import 'dart:async';

import 'package:flutter/material.dart';

import '../../core/device.dart';
import '../../core/format.dart';
import '../../core/pending_store.dart';
import '../../core/session.dart';
import '../../widgets/common.dart';
import 'trip_detail_screen.dart';

/// Trang chủ v0.2: ca làm việc (vào ca / kết thúc ca có GPS), lệnh đang chạy, số liệu tháng, hàng đợi offline.
class ShiftScreen extends StatefulWidget {
  const ShiftScreen({super.key});

  @override
  State<ShiftScreen> createState() => _ShiftScreenState();
}

class _ShiftScreenState extends State<ShiftScreen> with WidgetsBindingObserver {
  Map<String, dynamic>? _sum;
  Object? _error;
  bool _loading = true;
  bool _busy = false;
  int _queued = 0;
  Timer? _ping;
  int _pingMinutes = 5;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _ping?.cancel();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _load();
  }

  Map<String, dynamic>? get _shift => _sum?['shift'] as Map<String, dynamic>?;

  Future<void> _load() async {
    final s = AppScope.read(context);
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final errs = await s.outbox.flush();
      final res = await Future.wait([s.api.get('/api/v1/me/summary'), s.api.get('/api/v1/me/shift')]);
      _pingMinutes = (res[1]['ping_minutes'] as int?) ?? 5;
      _queued = await s.outbox.count();
      setState(() => _sum = res[0]);
      _schedulePing();
      if (errs.isNotEmpty && mounted) showError(context, Exception(errs.join('\n')));
    } catch (e) {
      _queued = await s.outbox.count();
      setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  /// Gửi vị trí định kỳ khi app đang mở: trong ca, hoặc (giao theo chuyến) khi đang có lệnh đã nhận / đang chạy.
  void _schedulePing() {
    _ping?.cancel();
    final running = ((_sum?['active_trips'] as List?) ?? const [])
        .any((t) => t['status'] == 'ACCEPTED' || t['status'] == 'IN_PROGRESS');
    final tripMode = AppScope.read(context).tripMode;
    if ((_shift == null && !(tripMode && running)) || _pingMinutes <= 0) return;
    _ping = Timer.periodic(Duration(minutes: _pingMinutes), (_) async {
      final fix = await Device.tryLocation();
      if (fix == null || !mounted) return;
      try {
        await AppScope.read(context).api.post('/api/v1/me/locations', body: {
          'points': [
            {...fix.toJson(), 'at': DateTime.now().toUtc().toIso8601String()}
          ]
        });
      } catch (_) {}
    });
  }

  Future<void> _checkIn() async {
    final s = AppScope.read(context);
    final opts = await s.api.get('/api/v1/me/shift/options');
    if (!mounted) return;
    final input = await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      builder: (_) => _CheckInSheet(options: opts),
    );
    if (input == null || !mounted) return;
    setState(() => _busy = true);
    try {
      final fix = await Device.location();
      final body = {...input, ...fix.toJson()};
      final photo = input.remove('photo') as String?;
      body.remove('photo');
      if (photo != null) {
        final up = await s.api.uploadFile(photo);
        body['photo_ids'] = [up['id']];
      }
      final key = await PendingStore().keyFor('shift-checkin');
      await s.api.post('/api/v1/me/shift/check-in', body: body, idempotencyKey: key);
      await PendingStore().done('shift-checkin');
      if (mounted) showOk(context, 'Đã vào ca');
      await _load();
    } on LocationUnavailable catch (e) {
      if (mounted) showError(context, Exception(e.message));
    } catch (e) {
      if (mounted) showError(context, e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _checkOut() async {
    final odoStart = (_shift?['odo_start'] as num?)?.toInt();
    final odo = TextEditingController();
    final note = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Kết thúc ca'),
        content: Column(mainAxisSize: MainAxisSize.min, children: [
          TextField(
              controller: odo,
              keyboardType: TextInputType.number,
              decoration: InputDecoration(
                  labelText: 'Số Km đồng hồ cuối ca *',
                  helperText: odoStart != null ? 'Từ $odoStart trở lên (Km đầu ca)' : null)),
          const SizedBox(height: 8),
          TextField(controller: note, decoration: const InputDecoration(labelText: 'Ghi chú')),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Hủy')),
          FilledButton(
              onPressed: () {
                final v = int.tryParse(odo.text.replaceAll(RegExp(r'[^0-9]'), ''));
                if (v == null) {
                  showError(c, 'Nhập số Km đồng hồ cuối ca trước khi kết thúc ca');
                  return;
                }
                if (odoStart != null && v < odoStart) {
                  showError(c, 'Km cuối ca phải từ $odoStart trở lên (Km đầu ca)');
                  return;
                }
                Navigator.pop(c, true);
              },
              child: const Text('Kết thúc ca')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    setState(() => _busy = true);
    final s = AppScope.read(context);
    try {
      final fix = await Device.tryLocation();
      await s.api.post('/api/v1/me/shift/check-out',
          body: {
            if (fix != null) ...fix.toJson(),
            'odo': int.parse(odo.text.replaceAll(RegExp(r'[^0-9]'), '')),
            if (note.text.trim().isNotEmpty) 'note': note.text.trim(),
          },
          idempotencyKey: PendingStore.newKey());
      _ping?.cancel();
      if (mounted) showOk(context, 'Đã kết thúc ca');
      await _load();
    } catch (e) {
      if (mounted) showError(context, e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading && _sum == null) return const Center(child: CircularProgressIndicator());
    if (_error != null && _sum == null) return ErrorRetry(error: _error!, onRetry: _load);
    final t = Theme.of(context);
    final shift = _shift;
    final trips = ((_sum?['active_trips'] as List?) ?? const []).cast<Map<String, dynamic>>();
    final tripMode = AppScope.of(context).tripMode;
    final Widget shiftCard = Card(
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [
                Icon(shift == null ? Icons.bedtime_outlined : Icons.local_shipping, color: t.colorScheme.primary),
                const SizedBox(width: 8),
                Flexible(child: Text(shift == null ? 'Chưa vào ca' : 'Đang trong ca', style: t.textTheme.titleLarge)),
              ]),
              if (tripMode && shift == null)
                const Padding(
                  padding: EdgeInsets.only(top: 4),
                  child: Text('Công ty giao việc theo chuyến: không bắt buộc vào ca. Nhận lệnh và báo mốc ngay trên từng chuyến.'),
                ),
              const SizedBox(height: 8),
              if (shift != null) ...[
                KeyValue('Vào ca lúc', formatDateTime(shift['checkin_at'] as String?)),
                KeyValue('Xe / romooc', '${shift['plate'] ?? '—'}  ${shift['trailer'] ?? ''}'),
                KeyValue('Điểm vào ca', (shift['checkin_location'] as String?) ?? 'Ngoài điểm quy định'),
                if (shift['review_reason'] != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Text('Cần trưởng ca xem: ${shift['review_reason']}', style: const TextStyle(color: Color(0xFFA86500))),
                  ),
              ],
              const SizedBox(height: 12),
              SizedBox(
                width: double.infinity,
                child: shift == null
                    ? (tripMode
                        ? OutlinedButton.icon(
                            onPressed: _busy ? null : _checkIn,
                            icon: const Icon(Icons.login),
                            label: const Text('Vào ca (không bắt buộc)'))
                        : FilledButton.icon(
                            onPressed: _busy ? null : _checkIn,
                            icon: const Icon(Icons.login),
                            label: const Text('Vào ca')))
                    : OutlinedButton.icon(
                        onPressed: _busy ? null : _checkOut,
                        icon: const Icon(Icons.logout),
                        label: const Text('Kết thúc ca')),
              ),
            ]),
          ),
        );
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(padding: const EdgeInsets.all(16), children: [
        if (_queued > 0)
          Card(
            color: const Color(0xFFFFF1DC),
            child: ListTile(
              leading: const Icon(Icons.cloud_upload_outlined),
              title: Text('$_queued thao tác chờ gửi'),
              subtitle: const Text('Sẽ tự gửi khi có mạng'),
              trailing: TextButton(onPressed: _load, child: const Text('Gửi ngay')),
            ),
          ),
        if (!tripMode) shiftCard,
        const SizedBox(height: 8),
        Text(tripMode ? 'Lệnh của tôi' : 'Lệnh đang chạy', style: t.textTheme.titleMedium),
        if (trips.isEmpty)
          const Padding(padding: EdgeInsets.all(16), child: Text('Chưa có lệnh. Điều độ giao lệnh sẽ báo về đây.')),
        for (final tr in trips) TripTile(trip: tr, onChanged: _load),
        if (tripMode) ...[const SizedBox(height: 8), shiftCard],
        const SizedBox(height: 8),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(children: [
              KeyValue('Chuyến hoàn thành tháng này', '${_sum?['month_trips_done'] ?? 0}'),
              KeyValue('Đã duyệt', '${_sum?['month_trips_approved'] ?? 0}'),
              KeyValue('Tiền chuyến đã duyệt', formatVnd(_sum?['month_trip_pay'] as String?), bold: true),
              KeyValue('Dư tạm ứng chưa giải trừ', formatVnd(_sum?['advance_balance'] as String?)),
            ]),
          ),
        ),
      ]),
    );
  }
}

class TripTile extends StatelessWidget {
  const TripTile({super.key, required this.trip, this.onChanged});
  final Map<String, dynamic> trip;
  final VoidCallback? onChanged;

  @override
  Widget build(BuildContext context) {
    final legs = (trip['legs'] as List).cast<Map<String, dynamic>>();
    final next = legs.where((l) => l['id'] == trip['next_leg_id']).toList();
    final conts = (trip['containers'] as List).map((c) => c['no'] ?? c['size']).join(', ');
    return Card(
      child: ListTile(
        title: Row(children: [
          OrderKindBadge(trip['order_kind'] as String?),
          const SizedBox(width: 6),
          Expanded(child: Text('${trip['code']} · ${trip['order_ref']}', overflow: TextOverflow.ellipsis)),
        ]),
        subtitle: Text([
          '${trip['customer'] ?? ''} · $conts',
          if (next.isNotEmpty) 'Tiếp: ${next.first['label']} – ${next.first['location'] ?? ''}',
        ].join('\n')),
        isThreeLine: next.isNotEmpty,
        trailing: TripStatusChip(trip['status'] as String, trip['status_label'] as String?),
        onTap: () async {
          await Navigator.push(context, MaterialPageRoute(builder: (_) => TripDetailScreen(tripId: trip['id'] as int)));
          onChanged?.call();
        },
      ),
    );
  }
}

/// Nhãn đơn Nhập / Xuất / Nội địa, màu khác nhau để tài xế nhận ra ngay.
class OrderKindBadge extends StatelessWidget {
  const OrderKindBadge(this.kind, {super.key});
  final String? kind;

  @override
  Widget build(BuildContext context) {
    final (label, bg, fg) = switch (kind) {
      'IMPORT' => ('NHẬP', const Color(0xFFE3ECF8), const Color(0xFF2A5D9F)),
      'EXPORT' => ('XUẤT', const Color(0xFFFFF1DC), const Color(0xFFA86500)),
      _ => ('NỘI ĐỊA', const Color(0xFFEDEDED), const Color(0xFF555555)),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(6)),
      child: Text(label, style: TextStyle(color: fg, fontWeight: FontWeight.w800, fontSize: 11, letterSpacing: .5)),
    );
  }
}

class TripStatusChip extends StatelessWidget {
  const TripStatusChip(this.status, this.label, {super.key});
  final String status;
  final String? label;

  @override
  Widget build(BuildContext context) {
    final c = switch (status) {
      'ASSIGNED' => (const Color(0xFFFFF1DC), const Color(0xFFA86500)),
      'ACCEPTED' || 'IN_PROGRESS' => (const Color(0xFFE3ECF8), const Color(0xFF2A5D9F)),
      'COMPLETED' || 'APPROVED' || 'LOCKED' => (const Color(0xFFE0F2E7), const Color(0xFF1F7A46)),
      'CANCELLED' => (const Color(0xFFF1E6E6), const Color(0xFF7A4A4A)),
      _ => (Colors.grey.shade200, Colors.black87),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
      decoration: BoxDecoration(color: c.$1, borderRadius: BorderRadius.circular(20)),
      child: Text(label ?? status, style: TextStyle(color: c.$2, fontWeight: FontWeight.w600, fontSize: 12)),
    );
  }
}

class _CheckInSheet extends StatefulWidget {
  const _CheckInSheet({required this.options});
  final Map<String, dynamic> options;

  @override
  State<_CheckInSheet> createState() => _CheckInSheetState();
}

class _CheckInSheetState extends State<_CheckInSheet> {
  int? _vehicle;
  int? _trailer;
  final _odo = TextEditingController();
  bool _consent = false;
  String? _photo;
  final Map<String, bool> _check = {'Lốp': true, 'Đèn, còi': true, 'Phanh': true, 'Khóa cont / chốt romooc': true};

  @override
  void initState() {
    super.initState();
    _vehicle = widget.options['default_vehicle_id'] as int?;
    _consent = widget.options['consent_given'] == true;
  }

  @override
  Widget build(BuildContext context) {
    final vehicles = (widget.options['vehicles'] as List).cast<Map<String, dynamic>>();
    final trailers = (widget.options['trailers'] as List).cast<Map<String, dynamic>>();
    final firstTime = widget.options['consent_given'] != true;
    return Padding(
      padding: EdgeInsets.fromLTRB(16, 16, 16, MediaQuery.of(context).viewInsets.bottom + 16),
      child: SingleChildScrollView(
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
          Text('Vào ca', style: Theme.of(context).textTheme.titleLarge),
          const SizedBox(height: 12),
          DropdownButtonFormField<int>(
            value: _vehicle,
            decoration: const InputDecoration(labelText: 'Xe đầu kéo'),
            items: [for (final v in vehicles) DropdownMenuItem(value: v['id'] as int, child: Text(v['plate'] as String))],
            onChanged: (v) => setState(() => _vehicle = v),
          ),
          const SizedBox(height: 10),
          DropdownButtonFormField<int?>(
            value: _trailer,
            decoration: const InputDecoration(labelText: 'Romooc (nếu có)'),
            items: [
              const DropdownMenuItem<int?>(value: null, child: Text('— Không —')),
              for (final t in trailers) DropdownMenuItem<int?>(value: t['id'] as int, child: Text(t['plate'] as String)),
            ],
            onChanged: (v) => setState(() => _trailer = v),
          ),
          const SizedBox(height: 10),
          TextField(controller: _odo, keyboardType: TextInputType.number, decoration: const InputDecoration(labelText: 'Số km đồng hồ')),
          const SizedBox(height: 8),
          const Text('Kiểm tra xe đầu ca'),
          for (final k in _check.keys)
            CheckboxListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              value: _check[k],
              title: Text('$k đạt'),
              onChanged: (v) => setState(() => _check[k] = v ?? false),
            ),
          OutlinedButton.icon(
            onPressed: () async {
              final p = await Device.takePhoto();
              if (p != null) setState(() => _photo = p);
            },
            icon: Icon(_photo == null ? Icons.photo_camera : Icons.check_circle),
            label: Text(_photo == null ? 'Chụp ảnh đồng hồ / xe (không bắt buộc)' : 'Đã chụp ảnh'),
          ),
          if (firstTime)
            CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              value: _consent,
              onChanged: (v) => setState(() => _consent = v ?? false),
              title: const Text('Tôi đồng ý cho công ty ghi nhận vị trí trong giờ làm việc (chỉ khi đang trong ca)'),
            ),
          const SizedBox(height: 8),
          FilledButton(
            onPressed: _vehicle == null || !_consent
                ? null
                : () => Navigator.pop(context, {
                      'vehicle_id': _vehicle,
                      'trailer_id': _trailer,
                      if (int.tryParse(_odo.text) != null) 'odo': int.parse(_odo.text),
                      'checklist': _check,
                      'consent': _consent,
                      'photo': _photo,
                    }),
            child: const Text('Vào ca'),
          ),
        ]),
      ),
    );
  }
}
