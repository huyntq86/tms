import 'package:flutter/material.dart';

import '../../core/format.dart';
import '../../core/session.dart';
import 'common.dart';

/// Công việc của tôi + kế hoạch các mốc sắp tới.
class TasksTab extends StatefulWidget {
  const TasksTab({super.key});

  @override
  State<TasksTab> createState() => _TasksTabState();
}

class _TasksTabState extends State<TasksTab> {
  bool _plan = false;
  final _key = GlobalKey<ApiListState>();

  Future<List<Map<String, dynamic>>> _loadTasks(AppSession s) async =>
      itemsOf(await s.api.get('/api/v1/tasks', query: {'scope': 'mine', 'status': 'active', 'limit': '100'}));

  Future<List<Map<String, dynamic>>> _loadPlan(AppSession s) async {
    final r = await s.api.get('/api/v1/plan', query: {'days': '14'});
    final out = <Map<String, dynamic>>[];
    for (final i in ((r['overdue'] as List?) ?? const []).cast<Map<String, dynamic>>()) {
      out.add({...i, 'overdue': true});
    }
    for (final d in ((r['days'] as List?) ?? const []).cast<Map<String, dynamic>>()) {
      for (final i in ((d['items'] as List?) ?? const []).cast<Map<String, dynamic>>()) {
        out.add(i);
      }
    }
    return out;
  }

  Future<void> _add() async {
    final title = TextEditingController();
    DateTime due = DateTime.now().add(const Duration(days: 1));
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => StatefulBuilder(
        builder: (c, setSt) => AlertDialog(
          title: const Text('Thêm việc cho tôi'),
          content: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(controller: title, autofocus: true, decoration: const InputDecoration(labelText: 'Tên việc')),
            const SizedBox(height: 12),
            OutlinedButton.icon(
              icon: const Icon(Icons.event),
              label: Text('Hạn: ${due.day}/${due.month}/${due.year} ${due.hour.toString().padLeft(2, '0')}:${due.minute.toString().padLeft(2, '0')}'),
              onPressed: () async {
                final d = await showDatePicker(
                    context: c, initialDate: due, firstDate: DateTime.now().subtract(const Duration(days: 1)), lastDate: DateTime(2100));
                if (d == null || !c.mounted) return;
                final t = await showTimePicker(context: c, initialTime: TimeOfDay.fromDateTime(due));
                setSt(() => due = DateTime(d.year, d.month, d.day, t?.hour ?? 9, t?.minute ?? 0));
              },
            ),
          ]),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Hủy')),
            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Lưu')),
          ],
        ),
      ),
    );
    if (ok != true || title.text.trim().isEmpty || !mounted) return;
    final s = AppScope.read(context);
    final done = await runAction(context,
        () => s.api.post('/api/v1/tasks', body: {'title': title.text.trim(), 'due_at': due.toUtc().toIso8601String()}), 'Đã thêm việc');
    if (done) _key.currentState?.reload();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      floatingActionButton: _plan ? null : FloatingActionButton(onPressed: _add, child: const Icon(Icons.add)),
      body: Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 4),
          child: SegmentedButton<bool>(
            segments: const [
              ButtonSegment(value: false, label: Text('Việc của tôi'), icon: Icon(Icons.task_alt)),
              ButtonSegment(value: true, label: Text('Kế hoạch 14 ngày'), icon: Icon(Icons.calendar_month)),
            ],
            selected: {_plan},
            onSelectionChanged: (v) => setState(() => _plan = v.first),
          ),
        ),
        Expanded(
          child: _plan
              ? ApiList(
                  key: const ValueKey('plan'),
                  load: _loadPlan,
                  empty: 'Không có mốc nào trong 14 ngày tới',
                  itemBuilder: (ctx, i, _) => ListTile(
                    leading: Icon(i['overdue'] == true ? Icons.warning_amber : Icons.schedule,
                        color: i['overdue'] == true ? Colors.red : null),
                    title: Text('${i['title']}'),
                    subtitle: Text('${formatDate(i['day'] as String?)} ${i['time'] ?? ''} · ${i['kind']}${i['who'] != null ? ' · ${i['who']}' : ''}'),
                  ),
                )
              : ApiList(
                  key: _key,
                  load: _loadTasks,
                  empty: 'Không có việc đang mở',
                  itemBuilder: (ctx, t, reload) {
                    final due = DateTime.tryParse((t['due_at'] as String?) ?? '');
                    final late = due != null && due.isBefore(DateTime.now());
                    return Card(
                      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
                      child: ListTile(
                        title: Text('${t['title']}'),
                        subtitle: Text('Hạn ${due != null ? '${due.toLocal().day}/${due.toLocal().month} ${due.toLocal().hour.toString().padLeft(2, '0')}:${due.toLocal().minute.toString().padLeft(2, '0')}' : '—'}'
                            '${late ? ' · quá hạn' : ''}${t['description'] != null ? '\n${t['description']}' : ''}'),
                        isThreeLine: t['description'] != null,
                        trailing: IconButton(
                          tooltip: 'Xong',
                          icon: const Icon(Icons.check_circle_outline),
                          onPressed: () async {
                            final note = await askText(ctx, 'Hoàn thành', 'Kết quả (không bắt buộc)', required: false);
                            if (note == null || !ctx.mounted) return;
                            final s = AppScope.read(ctx);
                            if (await runAction(ctx,
                                () => s.api.post('/api/v1/tasks/${t['id']}/status', body: {'status': 'DONE', 'note': note}),
                                'Đã hoàn thành')) {
                              reload();
                            }
                          },
                        ),
                        textColor: late ? Colors.red.shade700 : null,
                      ),
                    );
                  },
                ),
        ),
      ]),
    );
  }
}
