import 'package:flutter/material.dart';

import '../../core/format.dart';
import '../../core/session.dart';
import '../../widgets/common.dart';
import 'common.dart';
import 'web_page.dart';

const _tripFilters = [
  ('PLANNED', 'Chờ giao'),
  ('ASSIGNED', 'Đã giao'),
  ('ACCEPTED', 'Đã nhận'),
  ('IN_PROGRESS', 'Đang chạy'),
  ('COMPLETED', 'Chờ duyệt'),
  ('APPROVED', 'Đã duyệt'),
];

Color tripColor(String? st) => switch (st) {
      'PLANNED' => const Color(0xFF8A6D00),
      'ASSIGNED' || 'ACCEPTED' => const Color(0xFF2A5D9F),
      'IN_PROGRESS' => const Color(0xFF0F5C4C),
      'COMPLETED' => const Color(0xFFB45F06),
      'CANCELLED' => const Color(0xFFB4322A),
      _ => const Color(0xFF555555),
    };

/// Bảng điều độ: lọc theo trạng thái, mở chuyến để giao / duyệt / rút / hủy.
class DispatchTab extends StatefulWidget {
  const DispatchTab({super.key});

  @override
  State<DispatchTab> createState() => _DispatchTabState();
}

class _DispatchTabState extends State<DispatchTab> {
  String _status = 'PLANNED';
  int _gen = 0;

  Future<List<Map<String, dynamic>>> _load(AppSession s) async =>
      itemsOf(await s.api.get('/api/v1/trips', query: {'status': _status, 'limit': '100'}));

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    return Stack(children: [
      _list(),
      if (s.can('dispatch.manage'))
        Positioned(
          right: 16,
          bottom: 16,
          child: FloatingActionButton.extended(
            heroTag: 'new-dispatch',
            icon: const Icon(Icons.add_road),
            label: const Text('Lệnh mới'),
            onPressed: () async {
              await Navigator.push(
                  context,
                  MaterialPageRoute(
                      builder: (_) => const WebPageScreen(title: 'Lệnh điều độ mới', path: '/admin/dispatch/new')));
              setState(() => _gen++); // tải lại danh sách
            },
          ),
        ),
    ]);
  }

  Widget _list() {
    return Column(children: [
      SizedBox(
        height: 52,
        child: ListView(scrollDirection: Axis.horizontal, padding: const EdgeInsets.symmetric(horizontal: 8), children: [
          for (final f in _tripFilters)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 8),
              child: ChoiceChip(
                label: Text(f.$2),
                selected: _status == f.$1,
                onSelected: (_) => setState(() => _status = f.$1),
              ),
            ),
        ]),
      ),
      Expanded(
        child: ApiList(
          key: ValueKey('$_status-$_gen'),
          load: _load,
          empty: 'Không có chuyến',
          itemBuilder: (ctx, t, reload) => Card(
            margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
            child: ListTile(
              title: Text('${t['code']} · ${t['order_ref'] ?? ''}'),
              subtitle: Text([
                t['customer'] ?? '',
                if ((t['containers'] as List?)?.isNotEmpty ?? false)
                  (t['containers'] as List).map((c) => c['no'] ?? c['size'] ?? '').join(', '),
                if (t['driver'] != null) 'Tài xế: ${t['driver']} ${t['plate'] ?? ''}',
                if (t['planned_start'] != null) 'Dự kiến: ${formatDateTime(t['planned_start'] as String?)}',
              ].where((x) => x.toString().isNotEmpty).join('\n')),
              trailing: Pill((t['status_label'] ?? t['status']) as String, color: tripColor(t['status'] as String?)),
              isThreeLine: true,
              onTap: () async {
                await Navigator.push(ctx, MaterialPageRoute(builder: (_) => StaffTripScreen(tripId: t['id'] as int)));
                reload();
              },
            ),
          ),
        ),
      ),
    ]);
  }
}

class StaffTripScreen extends StatefulWidget {
  const StaffTripScreen({super.key, required this.tripId});
  final int tripId;

  @override
  State<StaffTripScreen> createState() => _StaffTripScreenState();
}

class _StaffTripScreenState extends State<StaffTripScreen> {
  Map<String, dynamic>? _t;
  Object? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    try {
      final t = await AppScope.read(context).api.get('/api/v1/trips/${widget.tripId}');
      if (mounted) setState(() => _t = t);
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  Future<void> _post(String action, Map<String, dynamic> body, String ok) async {
    final s = AppScope.read(context);
    final done = await runAction(context, () => s.api.post('/api/v1/trips/${widget.tripId}/$action', body: body), ok);
    if (done) _load();
  }

  Future<void> _assign() async {
    final s = AppScope.read(context);
    List<Map<String, dynamic>> drivers;
    try {
      drivers = itemsOf(await s.api.get('/api/v1/availability'));
    } catch (e) {
      if (mounted) showError(context, e);
      return;
    }
    if (!mounted) return;
    final canForce = s.can('trip.approve');
    var force = false;
    final picked = await showModalBottomSheet<Map<String, dynamic>>(
      context: context,
      isScrollControlled: true,
      builder: (c) => StatefulBuilder(
        builder: (c, setSt) => SafeArea(
          child: SizedBox(
            height: MediaQuery.of(c).size.height * 0.75,
            child: Column(children: [
              const ListTile(title: Text('Chọn tài xế', style: TextStyle(fontWeight: FontWeight.w700))),
              if (canForce)
                CheckboxListTile(
                  value: force,
                  onChanged: (v) => setSt(() => force = v ?? false),
                  title: const Text('Giao bắt buộc (bỏ qua cảnh báo)'),
                ),
              Expanded(
                child: ListView(children: [
                  for (final d in drivers)
                    ListTile(
                      leading: Icon(d['on_shift'] == true ? Icons.circle : Icons.circle_outlined,
                          color: d['on_shift'] == true ? Colors.green : Colors.grey, size: 14),
                      title: Text('${d['code']} · ${d['name']}'),
                      subtitle: Text([
                        d['on_shift'] == true ? 'Trong ca · ${d['plate'] ?? ''}' : 'Chưa vào ca',
                        if ((d['active_trips'] as List?)?.isNotEmpty ?? false) '${(d['active_trips'] as List).length} lệnh',
                        ...((d['problems'] as List?) ?? const []).map((p) => '⚠ $p'),
                      ].join(' · ')),
                      onTap: () => Navigator.pop(c, d),
                    ),
                ]),
              ),
            ]),
          ),
        ),
      ),
    );
    if (picked == null) return;
    await _post('assign', {
      'driver_id': picked['driver_id'],
      if (picked['vehicle_id'] != null) 'vehicle_id': picked['vehicle_id'],
      if (picked['trailer_id'] != null) 'trailer_id': picked['trailer_id'],
      'version': _t?['version'],
      if (force) 'force': true,
    }, 'Đã giao cho ${picked['name']}');
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final t = _t;
    if (t == null) {
      return Scaffold(
        appBar: AppBar(title: const Text('Chuyến')),
        body: _error != null ? ErrorRetry(error: _error!, onRetry: _load) : const Center(child: CircularProgressIndicator()),
      );
    }
    final st = t['status'] as String?;
    final legs = ((t['legs'] as List?) ?? const []).cast<Map<String, dynamic>>();
    final events = ((t['events'] as List?) ?? const []).cast<Map<String, dynamic>>();
    final dispatch = s.can('dispatch.manage');
    final approve = s.can('trip.approve');
    return Scaffold(
      appBar: AppBar(title: Text('${t['code']}')),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(padding: const EdgeInsets.all(16), children: [
          Row(children: [
            Expanded(child: Text('${t['order_ref'] ?? ''} · ${t['customer'] ?? ''}', style: Theme.of(context).textTheme.titleMedium)),
            Pill((t['status_label'] ?? st ?? '') as String, color: tripColor(st)),
          ]),
          const SizedBox(height: 8),
          KeyValue('Container', ((t['containers'] as List?) ?? const []).map((c) => '${c['no'] ?? '(chưa có số)'} ${c['size'] ?? ''}').join(', ')),
          KeyValue('Tài xế', '${t['driver'] ?? '—'} ${t['plate'] ?? ''}'),
          if (t['planned_start'] != null) KeyValue('Dự kiến chạy', formatDateTime(t['planned_start'] as String?)),
          if (t['cutoff_cy'] != null) KeyValue('Cắt máng', formatDateTime(t['cutoff_cy'] as String?)),
          if (t['pay_total'] != null) KeyValue('Tiền chuyến', formatVnd(t['pay_total'] as String?), bold: true),
          if (t['reject_reason'] != null) KeyValue('Tài xế từ chối', '${t['reject_reason']}'),
          const SizedBox(height: 12),
          Wrap(spacing: 8, runSpacing: 8, children: [
            if (dispatch && (st == 'PLANNED' || st == 'ASSIGNED'))
              FilledButton.icon(onPressed: _assign, icon: const Icon(Icons.person_add_alt), label: const Text('Giao tài xế')),
            if (dispatch && (st == 'ASSIGNED' || st == 'ACCEPTED'))
              OutlinedButton(
                onPressed: () async {
                  final r = await askText(context, 'Rút lệnh', 'Lý do');
                  if (r != null) _post('unassign', {'reason': r}, 'Đã rút lệnh');
                },
                child: const Text('Rút lệnh'),
              ),
            if (approve && st == 'COMPLETED')
              FilledButton.icon(
                onPressed: () => _post('approve', {'version': t['version']}, 'Đã duyệt chuyến'),
                icon: const Icon(Icons.check),
                label: const Text('Duyệt chuyến'),
              ),
            if (dispatch && st != null && !['COMPLETED', 'APPROVED', 'LOCKED', 'CANCELLED'].contains(st))
              TextButton(
                onPressed: () async {
                  final r = await askText(context, 'Hủy chuyến', 'Lý do');
                  if (r != null) _post('cancel', {'reason': r}, 'Đã hủy chuyến');
                },
                child: const Text('Hủy chuyến', style: TextStyle(color: Colors.red)),
              ),
          ]),
          const Divider(height: 28),
          Text('Chặng', style: Theme.of(context).textTheme.titleMedium),
          for (final lg in legs)
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              leading: Icon(
                  lg['status'] == 'DONE'
                      ? Icons.check_circle
                      : lg['status'] == 'ARRIVED'
                          ? Icons.place
                          : lg['status'] == 'SKIPPED'
                              ? Icons.block
                              : Icons.radio_button_unchecked,
                  color: lg['status'] == 'DONE' ? Colors.green : null),
              title: Text('${lg['seq']}. ${lg['label'] ?? lg['leg_type']} – ${lg['location'] ?? ''}'),
              subtitle: Text([
                lg['status_label'] ?? '',
                if (lg['arrived_at'] != null) 'đến ${formatDateTime(lg['arrived_at'] as String?)}',
                if (lg['done_at'] != null) 'xong ${formatDateTime(lg['done_at'] as String?)}',
              ].join(' · ')),
            ),
          const Divider(height: 28),
          Text('Nhật ký', style: Theme.of(context).textTheme.titleMedium),
          for (final e in events.reversed)
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              title: Text('${e['type']}${e['note'] != null ? ' – ${e['note']}' : ''}'),
              subtitle: Text([
                formatDateTime(e['at'] as String?),
                e['actor'] ?? '',
                if ((e['data'] as Map?)?['off_site_m'] != null)
                  '⚠ cách địa điểm ${(((e['data'] as Map)['off_site_m'] as num) / 1000).toStringAsFixed(1)} km',
              ].where((x) => x.toString().isNotEmpty).join(' · ')),
            ),
        ]),
      ),
    );
  }
}
