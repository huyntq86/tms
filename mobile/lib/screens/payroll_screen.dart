import 'package:flutter/material.dart';

import '../core/format.dart';
import '../core/session.dart';
import '../models.dart';
import '../widgets/common.dart';

/// M08-06: tiền công cá nhân theo tháng; phân biệt tạm tính và đã chốt.
class PayrollScreen extends StatefulWidget {
  const PayrollScreen({super.key});

  @override
  State<PayrollScreen> createState() => _PayrollScreenState();
}

class _PayrollScreenState extends State<PayrollScreen> {
  String _month = monthKey(DateTime.now());
  Map<String, dynamic>? _summary;
  Payroll? _payroll;
  List<Map<String, dynamic>> _lines = [];
  List<String> _warnings = [];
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
      final s = await api.get('/api/v1/payrolls/me/summary', query: {'month': _month});
      Payroll? p;
      var lines = <Map<String, dynamic>>[];
      var warnings = <String>[];
      final pj = s['payroll'] as Map<String, dynamic>?;
      if (pj != null) {
        p = Payroll.fromJson(await api.get('/api/v1/payrolls/${pj['id']}'));
        final l = await api.get('/api/v1/payrolls/${pj['id']}/lines');
        lines = (l['items'] as List).cast<Map<String, dynamic>>();
        warnings = ((l['warnings'] as List?) ?? const []).map((e) => '$e').toList();
      }
      setState(() {
        _lines = lines;
        _warnings = warnings;
        _summary = s;
        _payroll = p;
      });
    } catch (e) {
      setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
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
                    child: ListView(padding: const EdgeInsets.all(16), children: [
                      Card(
                        child: Padding(
                          padding: const EdgeInsets.all(16),
                          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                            Row(children: [
                              Text('Công trong tháng', style: theme.textTheme.titleMedium),
                              const Spacer(),
                              Chip(
                                label: Text(_summary?['final'] == true ? 'Đã chốt' : 'Tạm tính'),
                                backgroundColor: _summary?['final'] == true ? const Color(0xFFDDE6F3) : const Color(0xFFFFF1DC),
                              ),
                            ]),
                            KeyValue('Số ngày làm', '${_summary?['working_days'] ?? 0}'),
                            KeyValue('Tổng sản lượng', '${_summary?['total_quantity'] ?? 0}'),
                            KeyValue('Đã duyệt', formatVnd(_summary?['approved_amount'] as String?)),
                            KeyValue('Tạm tính (gồm chưa duyệt)', formatVnd(_summary?['provisional_amount'] as String?)),
                            if ((_summary?['pending_count'] ?? 0) > 0)
                              Text('${_summary!['pending_count']} ngày công chưa được duyệt',
                                  style: const TextStyle(color: Color(0xFFA86500))),
                          ]),
                        ),
                      ),
                      const SizedBox(height: 8),
                      if (_payroll == null)
                        const Padding(
                          padding: EdgeInsets.all(24),
                          child: Text('Kế toán chưa tổng hợp bảng tiền công tháng này.', textAlign: TextAlign.center),
                        )
                      else ...[
                        Card(
                          color: theme.colorScheme.primaryContainer,
                          child: Padding(
                            padding: const EdgeInsets.all(16),
                            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                              Text(_payroll!.isFinal ? 'Bảng tiền công đã chốt' : 'Bảng tiền công (đang đối soát)',
                                  style: theme.textTheme.titleMedium),
                              const SizedBox(height: 6),
                              if (_lines.isEmpty) ...[
                                KeyValue('Tiền công', formatVnd(_payroll!.workAmount)),
                                if (_payroll!.adjustmentAmount != '0')
                                  KeyValue('Điều chỉnh', formatVnd(_payroll!.adjustmentAmount)),
                                KeyValue('Tổng', formatVnd(_payroll!.totalAmount), bold: true),
                                const SizedBox(height: 4),
                                Text('Tiền công theo sản lượng; chưa gồm lương cơ bản, phụ cấp, thuế, bảo hiểm.',
                                    style: theme.textTheme.bodySmall),
                              ] else ...[
                                for (final ln in _lines)
                                  KeyValue((ln['description'] as String?) ?? '', formatVnd(ln['amount'] as String?)),
                                const Divider(),
                                KeyValue('Thực lĩnh', formatVnd(_payroll!.totalAmount), bold: true),
                                for (final w in _warnings) Text(w, style: const TextStyle(color: Color(0xFFA86500))),
                              ],
                            ]),
                          ),
                        ),
                        const SizedBox(height: 8),
                        Text('Chi tiết', style: theme.textTheme.titleMedium),
                        for (final d in _payroll!.details)
                          ListTile(
                            dense: true,
                            contentPadding: EdgeInsets.zero,
                            title: Text('${formatDate(d['work_date'] as String?)} · ${d['work_type_name']} · ${d['area_name']}'),
                            subtitle: Text('${d['quantity']} ${d['unit']} × ${formatVnd(d['unit_price'] as String?, withUnit: false)} · ${d['plate']}'),
                            trailing: Text(formatVnd(d['amount'] as String?)),
                          ),
                      ],
                    ]),
                  ),
      ),
    ]);
  }
}
