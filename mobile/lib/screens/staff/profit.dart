import 'package:flutter/material.dart';

import '../../core/format.dart';
import '../../core/session.dart';
import '../../widgets/common.dart';
import 'dispatch.dart';
import 'web_page.dart';

/// Doanh thu – chi phí – lãi lỗ từng chuyến và theo ngày (native).
class ProfitScreen extends StatefulWidget {
  const ProfitScreen({super.key});

  @override
  State<ProfitScreen> createState() => _ProfitScreenState();
}

class _ProfitScreenState extends State<ProfitScreen> {
  late DateTimeRange _range;
  Map<String, dynamic>? _data;
  Object? _error;
  bool _loading = false;

  @override
  void initState() {
    super.initState();
    final now = DateTime.now();
    final today = DateTime(now.year, now.month, now.day);
    _range = DateTimeRange(start: today, end: today);
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  String _ymd(DateTime d) => '${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
  String _dm(DateTime d) => '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}';

  Future<void> _load() async {
    setState(() => _loading = true);
    try {
      final r = await AppScope.read(context)
          .api
          .get('/api/v1/reports/profit', query: {'date_from': _ymd(_range.start), 'date_to': _ymd(_range.end)});
      if (mounted) setState(() {
        _data = r;
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _quick(int days) {
    final now = DateTime.now();
    final today = DateTime(now.year, now.month, now.day);
    setState(() => _range = DateTimeRange(start: today.subtract(Duration(days: days)), end: today));
    _load();
  }

  num _n(Object? v) => num.tryParse('${v ?? 0}') ?? 0;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final d = _data;
    final total = (d?['total'] as Map?)?.cast<String, dynamic>() ?? const {};
    final rows = ((d?['rows'] as List?) ?? const []).cast<Map<String, dynamic>>();
    final days = ((d?['by_day'] as List?) ?? const []).cast<Map<String, dynamic>>();
    final profit = _n(total['profit']);
    Widget stat(String k, String v, {Color? color, String? sub}) => Expanded(
          child: Card(
            margin: const EdgeInsets.all(4),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(k.toUpperCase(), style: theme.textTheme.labelSmall?.copyWith(color: Colors.grey.shade700)),
                const SizedBox(height: 4),
                FittedBox(
                  fit: BoxFit.scaleDown,
                  alignment: Alignment.centerLeft,
                  child: Text(v, style: theme.textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w700, color: color)),
                ),
                if (sub != null) Text(sub, style: theme.textTheme.bodySmall),
              ]),
            ),
          ),
        );
    return Scaffold(
      appBar: AppBar(
        title: const Text('Lãi lỗ chuyến'),
        actions: [
          IconButton(
            tooltip: 'Tải Excel',
            icon: const Icon(Icons.download),
            onPressed: () => openInBrowser(
                context, '/admin/profit?date_from=${_ymd(_range.start)}&date_to=${_ymd(_range.end)}&export=xlsx'),
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(padding: const EdgeInsets.all(12), children: [
          Wrap(spacing: 8, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
            ActionChip(
              avatar: const Icon(Icons.date_range, size: 18),
              label: Text(_range.start == _range.end
                  ? _dm(_range.start)
                  : '${_dm(_range.start)} – ${_dm(_range.end)}'),
              onPressed: () async {
                final now = DateTime.now();
                final r = await showDateRangePicker(
                    context: context,
                    firstDate: DateTime(now.year - 2),
                    lastDate: DateTime(now.year, now.month, now.day),
                    initialDateRange: _range);
                if (r != null) {
                  setState(() => _range = r);
                  _load();
                }
              },
            ),
            ActionChip(label: const Text('Hôm nay'), onPressed: () => _quick(0)),
            ActionChip(label: const Text('7 ngày'), onPressed: () => _quick(6)),
            ActionChip(label: const Text('30 ngày'), onPressed: () => _quick(29)),
          ]),
          const SizedBox(height: 8),
          if (_loading && d == null) const Padding(padding: EdgeInsets.all(32), child: Center(child: CircularProgressIndicator())),
          if (_error != null) ErrorRetry(error: _error!, onRetry: _load),
          if (d != null) ...[
            Row(children: [
              stat('Số chuyến', '${_n(total['trips']).toInt()}',
                  sub: _n(total['no_price']) > 0 ? '${_n(total['no_price']).toInt()} chưa có giá bán' : null),
              stat('Doanh thu', formatVnd('${total['revenue'] ?? 0}', withUnit: false)),
            ]),
            Row(children: [
              stat('Chi phí', formatVnd('${total['cost'] ?? 0}', withUnit: false)),
              stat('Lãi / lỗ', formatVnd('${total['profit'] ?? 0}', withUnit: false),
                  color: profit < 0 ? const Color(0xFFB3261E) : const Color(0xFF1F7A46)),
            ]),
            if (days.length > 1) ...[
              Padding(
                  padding: const EdgeInsets.fromLTRB(4, 12, 4, 4),
                  child: Text('Theo ngày', style: theme.textTheme.titleMedium)),
              Card(
                child: Column(children: [
                  for (final x in days)
                    ListTile(
                      dense: true,
                      title: Text(formatDate(x['day'] as String?)),
                      subtitle: Text('${_n(x['trips']).toInt()} chuyến · DT ${formatVnd('${x['revenue']}', withUnit: false)}'),
                      trailing: Text(formatVnd('${x['profit']}', withUnit: false),
                          style: TextStyle(
                              fontWeight: FontWeight.w700,
                              color: _n(x['profit']) < 0 ? const Color(0xFFB3261E) : null)),
                    ),
                ]),
              ),
            ],
            Padding(
                padding: const EdgeInsets.fromLTRB(4, 12, 4, 4),
                child: Text('Từng chuyến (${rows.length})', style: theme.textTheme.titleMedium)),
            if (rows.isEmpty)
              const Padding(padding: EdgeInsets.all(24), child: Center(child: Text('Không có chuyến trong khoảng ngày này'))),
            for (final r in rows) _tripCard(r, theme),
            const Padding(
              padding: EdgeInsets.all(8),
              child: Text('* Doanh thu tạm tính theo bảng giá (chuyến chưa duyệt). Chi phí gồm tiền chuyến tài xế, '
                  'thuê xe ngoài và chi phí tài xế kê; chi hộ khách không tính.',
                  style: TextStyle(fontSize: 12, color: Colors.grey)),
            ),
          ],
        ]),
      ),
    );
  }

  Widget _tripCard(Map<String, dynamic> r, ThemeData theme) {
    final p = r['profit'];
    final neg = _n(p) < 0;
    return Card(
      margin: const EdgeInsets.symmetric(vertical: 4),
      child: InkWell(
        onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => StaffTripScreen(tripId: r['id'] as int))),
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Row(children: [
              Expanded(
                child: Text('${r['trip']} · ${r['kind'] == 'IMPORT' ? 'Nhập' : r['kind'] == 'EXPORT' ? 'Xuất' : 'NĐ'} ${r['order']}',
                    style: const TextStyle(fontWeight: FontWeight.w700), overflow: TextOverflow.ellipsis),
              ),
              Text(p == null ? '—' : formatVnd('$p', withUnit: false),
                  style: TextStyle(
                      fontWeight: FontWeight.w800, color: neg ? const Color(0xFFB3261E) : const Color(0xFF1F7A46))),
            ]),
            Text('${r['customer']} · ${formatDate(r['day'] as String?)} · ${r['status_label']}',
                style: theme.textTheme.bodySmall),
            if ((r['driver'] ?? r['containers']) != null)
              Text('${r['driver'] ?? '—'}${r['vehicle'] != null ? ' · ${r['vehicle']}' : ''} · ${r['containers'] ?? ''}',
                  style: theme.textTheme.bodySmall),
            const Divider(height: 16),
            KeyValue('Doanh thu', r['revenue'] == null
                ? 'chưa có giá bán'
                : '${formatVnd('${r['revenue']}', withUnit: false)}${r['revenue_estimated'] == true ? ' *' : ''}'),
            KeyValue('Tiền chuyến tài xế', formatVnd('${r['driver_pay']}', withUnit: false)),
            if (_n(r['partner_cost']) > 0) KeyValue('Thuê xe ngoài', formatVnd('${r['partner_cost']}', withUnit: false)),
            KeyValue(
                'Chi phí kê',
                '${formatVnd('${r['expenses']}', withUnit: false)}'
                    '${_n(r['expenses_pending']) > 0 ? ' (+${formatVnd('${r['expenses_pending']}', withUnit: false)} chờ duyệt)' : ''}'),
            if (r['km'] != null) KeyValue('Quãng đường', '${r['km']} km'),
            if (r['margin_pct'] != null) KeyValue('Tỷ suất', '${r['margin_pct']}%'),
          ]),
        ),
      ),
    );
  }
}
