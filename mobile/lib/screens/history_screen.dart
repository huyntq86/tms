import 'package:flutter/material.dart';

import '../core/format.dart';
import '../core/session.dart';
import '../models.dart';
import '../widgets/attendance_editor.dart';
import '../widgets/common.dart';

/// M04-05 / M08-06: lịch sử theo tháng, xem lý do trả lại, sửa khi được phép.
class HistoryScreen extends StatefulWidget {
  const HistoryScreen({super.key});

  @override
  State<HistoryScreen> createState() => _HistoryScreenState();
}

class _HistoryScreenState extends State<HistoryScreen> {
  String _month = monthKey(DateTime.now());
  List<Attendance> _items = [];
  Object? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final r = await AppScope.read(context)
          .api
          .get('/api/v1/attendances/history', query: {'month': _month, 'limit': '100'});
      setState(() => _items = (r['items'] as List).map((e) => Attendance.fromJson(e as Map<String, dynamic>)).toList());
    } catch (e) {
      setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(children: [
      MonthPicker(
        month: _month,
        onChanged: (m) {
          setState(() => _month = m);
          _load();
        },
      ),
      Expanded(
        child: _loading
            ? const Center(child: CircularProgressIndicator())
            : _error != null
                ? ErrorRetry(error: _error!, onRetry: _load)
                : RefreshIndicator(
                    onRefresh: _load,
                    child: _items.isEmpty
                        ? ListView(children: const [
                            Padding(padding: EdgeInsets.all(32), child: Text('Không có ngày công trong tháng này', textAlign: TextAlign.center)),
                          ])
                        : ListView.separated(
                            itemCount: _items.length,
                            separatorBuilder: (_, __) => const Divider(height: 1),
                            itemBuilder: (_, i) {
                              final a = _items[i];
                              return ListTile(
                                title: Text(formatDate(a.workDate)),
                                subtitle: Text('${a.actualPlate} · ${a.totalQuantity} cont'
                                    '${a.status == 'RETURNED' && a.returnReason != null ? '\nTrả lại: ${a.returnReason}' : ''}'),
                                isThreeLine: a.status == 'RETURNED' && a.returnReason != null,
                                trailing: Column(
                                  mainAxisAlignment: MainAxisAlignment.center,
                                  crossAxisAlignment: CrossAxisAlignment.end,
                                  children: [
                                    Text(formatVnd(a.totalAmount), style: const TextStyle(fontWeight: FontWeight.w600)),
                                    const SizedBox(height: 4),
                                    StatusChip(a.status),
                                  ],
                                ),
                                onTap: () async {
                                  await Navigator.of(context).push(MaterialPageRoute<void>(
                                    builder: (_) => AttendanceDetailScreen(attendanceId: a.id),
                                  ));
                                  _load();
                                },
                              );
                            },
                          ),
                  ),
      ),
    ]);
  }
}

class AttendanceDetailScreen extends StatefulWidget {
  const AttendanceDetailScreen({super.key, required this.attendanceId});
  final int attendanceId;

  @override
  State<AttendanceDetailScreen> createState() => _AttendanceDetailScreenState();
}

class _AttendanceDetailScreenState extends State<AttendanceDetailScreen> {
  Attendance? _a;
  Object? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    setState(() => _error = null);
    try {
      final r = await AppScope.read(context).api.get('/api/v1/attendances/${widget.attendanceId}');
      setState(() => _a = Attendance.fromJson(r));
    } catch (e) {
      setState(() => _error = e);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(_a == null ? 'Chi tiết công' : 'Công ${formatDate(_a!.workDate)}')),
      body: _error != null
          ? ErrorRetry(error: _error!, onRetry: _load)
          : _a == null
              ? const Center(child: CircularProgressIndicator())
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(padding: const EdgeInsets.all(16), children: [
                    AttendanceEditor(attendance: _a!, onChanged: (a) => setState(() => _a = a)),
                  ]),
                ),
    );
  }
}
