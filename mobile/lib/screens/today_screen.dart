import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/format.dart';
import '../core/pending_store.dart';
import '../core/session.dart';
import '../models.dart';
import '../widgets/attendance_editor.dart';
import '../widgets/common.dart';

/// Trang chủ: xe mặc định, trạng thái hôm nay, công tháng (M08-02), vào ca & đổi xe (M08-03).
class TodayScreen extends StatefulWidget {
  const TodayScreen({super.key});

  @override
  State<TodayScreen> createState() => _TodayScreenState();
}

class _TodayScreenState extends State<TodayScreen> {
  Attendance? _today;
  Map<String, dynamic>? _summary;
  Object? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    final api = AppScope.read(context).api;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final res = await Future.wait([
        api.get('/api/v1/attendances/today'),
        api.get('/api/v1/payrolls/me/summary'),
      ]);
      final t = res[0]['attendance'];
      setState(() {
        _today = t == null ? null : Attendance.fromJson(t as Map<String, dynamic>);
        _summary = res[1];
      });
    } catch (e) {
      setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading && _today == null && _summary == null) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null && _summary == null) return ErrorRetry(error: _error!, onRetry: _load);
    final s = AppScope.of(context);
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(padding: const EdgeInsets.all(16), children: [
        _SummaryCard(summary: _summary, plate: s.defaultPlate, name: s.displayName),
        const SizedBox(height: 12),
        if (_today == null)
          _CheckInCard(onDone: _load)
        else
          AttendanceEditor(
            attendance: _today!,
            onChanged: (a) {
              setState(() => _today = a);
              // cập nhật số liệu tháng
              AppScope.read(context).api.get('/api/v1/payrolls/me/summary').then((v) {
                if (mounted) setState(() => _summary = v);
              }).catchError((_) {});
            },
          ),
      ]),
    );
  }
}

class _SummaryCard extends StatelessWidget {
  const _SummaryCard({required this.summary, required this.plate, required this.name});
  final Map<String, dynamic>? summary;
  final String? plate;
  final String name;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final s = summary ?? const {};
    return Card(
      color: theme.colorScheme.primary,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: DefaultTextStyle(
          style: TextStyle(color: theme.colorScheme.onPrimary),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('Xin chào, $name', style: TextStyle(color: theme.colorScheme.onPrimary, fontSize: 18, fontWeight: FontWeight.w600)),
            const SizedBox(height: 4),
            Row(children: [
              Icon(Icons.local_shipping, color: theme.colorScheme.onPrimary, size: 18),
              const SizedBox(width: 6),
              Flexible(child: Text('Xe mặc định: ${plate ?? 'chưa phân bổ'}')),
            ]),
            const Divider(color: Colors.white24, height: 24),
            Row(children: [
              Expanded(child: _metric('Ngày làm', '${s['working_days'] ?? 0}')),
              Expanded(child: _metric('Tạm tính', formatVnd(s['provisional_amount'] as String?, withUnit: false))),
              Expanded(child: _metric('Đã duyệt', formatVnd(s['approved_amount'] as String?, withUnit: false))),
            ]),
            if ((s['returned_count'] ?? 0) > 0)
              Padding(
                padding: const EdgeInsets.only(top: 10),
                child: Text('⚠ Có ${s['returned_count']} ngày công bị trả lại – xem tab Lịch sử',
                    style: const TextStyle(color: Color(0xFFFFD79A))),
              ),
          ]),
        ),
      ),
    );
  }

  Widget _metric(String k, String v) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(k, style: const TextStyle(color: Colors.white70, fontSize: 12)),
        FittedBox(
            fit: BoxFit.scaleDown,
            alignment: Alignment.centerLeft,
            child: Text(v, style: const TextStyle(color: Colors.white, fontSize: 18, fontWeight: FontWeight.w700))),
      ]);
}

class _CheckInCard extends StatefulWidget {
  const _CheckInCard({required this.onDone});
  final Future<void> Function() onDone;

  @override
  State<_CheckInCard> createState() => _CheckInCardState();
}

class _CheckInCardState extends State<_CheckInCard> {
  bool _useOther = false;
  int? _vehicleId;
  final _reason = TextEditingController();
  bool _busy = false;
  String? _error;
  final _pending = PendingStore();

  @override
  void dispose() {
    _reason.dispose();
    super.dispose();
  }

  Future<void> _checkIn() async {
    final s = AppScope.read(context);
    final hasDefault = s.defaultVehicleId != null;
    final otherVehicle = _useOther || !hasDefault;
    if (otherVehicle && _vehicleId == null) {
      setState(() => _error = 'Chọn xe thực tế');
      return;
    }
    if (otherVehicle && hasDefault && _vehicleId != s.defaultVehicleId && _reason.text.trim().isEmpty) {
      setState(() => _error = 'Nhập lý do dùng xe khác xe mặc định');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    const action = 'checkin';
    try {
      final key = await _pending.keyFor(action);
      await s.api.post('/api/v1/attendances/check-in',
          idempotencyKey: key,
          body: {
            if (otherVehicle) 'vehicle_id': _vehicleId,
            if (otherVehicle && _reason.text.trim().isNotEmpty) 'reason': _reason.text.trim(),
          });
      await _pending.done(action);
      await widget.onDone();
    } on ApiException catch (e) {
      if (e.code == 'ALREADY_CHECKED_IN' || e.code == 'IDEMPOTENCY_KEY_REUSED') {
        // Lần gửi trước (bị mất mạng) có thể đã thành công -> tải lại trạng thái hôm nay
        await _pending.done(action);
        await widget.onDone();
        return;
      }
      // Lỗi dữ liệu (422): payload sẽ đổi khi sửa -> dùng key mới cho lần sau
      if (e.status == 422) await _pending.done(action);
      setState(() => _error = e.fullMessage);
    } on NetworkException catch (e) {
      // Giữ nguyên key: bấm lại sẽ không tạo phiên trùng
      setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final hasDefault = s.defaultPlate != null;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Text('Bắt đầu ngày làm việc', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 4),
          const Text('Ngày công được hệ thống xác định theo giờ Việt Nam.'),
          const SizedBox(height: 12),
          if (hasDefault) ...[
            RadioListTile<bool>(
              value: false,
              groupValue: _useOther,
              onChanged: (v) => setState(() => _useOther = v!),
              title: Text('Dùng xe mặc định ${s.defaultPlate}'),
              contentPadding: EdgeInsets.zero,
            ),
            RadioListTile<bool>(
              value: true,
              groupValue: _useOther,
              onChanged: (v) => setState(() => _useOther = v!),
              title: const Text('Dùng xe khác'),
              contentPadding: EdgeInsets.zero,
            ),
          ],
          if (_useOther || !hasDefault) ...[
            const SizedBox(height: 8),
            DropdownButtonFormField<int>(
              value: _vehicleId,
              decoration: const InputDecoration(labelText: 'Xe thực tế'),
              items: [
                for (final v in s.vehicles.where((v) => v.id != s.defaultVehicleId))
                  DropdownMenuItem(value: v.id, child: Text(v.plate)),
              ],
              onChanged: (v) => setState(() => _vehicleId = v),
            ),
            if (hasDefault) ...[
              const SizedBox(height: 12),
              TextField(
                controller: _reason,
                maxLength: 255,
                decoration: const InputDecoration(labelText: 'Lý do đổi xe (bắt buộc)'),
              ),
            ],
          ],
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
            ),
          const SizedBox(height: 8),
          FilledButton.icon(
            onPressed: _busy ? null : _checkIn,
            icon: const Icon(Icons.login),
            label: Text(_busy ? 'Đang gửi…' : (_error != null ? 'Thử lại chấm công' : 'Chấm công hôm nay')),
            style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
          ),
        ]),
      ),
    );
  }
}
