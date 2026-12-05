import 'package:flutter/material.dart';

import '../../core/container_scan.dart';
import '../../core/pending_store.dart';
import '../../core/session.dart';
import '../../widgets/common.dart';
import 'dispatch.dart';

/// Lệnh điều độ một bước (native): booking xuất / bill nhập + container + các điểm + giao tài xế.
class DispatchNewScreen extends StatefulWidget {
  const DispatchNewScreen({super.key});

  @override
  State<DispatchNewScreen> createState() => _DispatchNewScreenState();
}

class _ContRow {
  String size = '40HC';
  int qty = 1;
  final no = TextEditingController();
  final weight = TextEditingController();
}

class _DispatchNewScreenState extends State<DispatchNewScreen> {
  Map<String, dynamic>? _opt;
  List<Map<String, dynamic>> _drivers = [];
  bool _tripMode = true;
  Object? _error;
  bool _busy = false;
  final String _key = PendingStore.newKey();

  String _kind = 'EXPORT';
  final _ref = TextEditingController();
  final _vessel = TextEditingController();
  final _note = TextEditingController();
  final _km = TextEditingController();
  int? _customer, _line, _locA, _locB, _locC, _driver, _vehicle, _trailer;
  DateTime? _cutoff, _planned, _returnBy, _storageBy;
  bool _perContainer = true, _force = false;
  final List<_ContRow> _conts = [_ContRow()];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    final api = AppScope.read(context).api;
    try {
      final res = await Future.wait([api.get('/api/v1/dispatch/options'), api.get('/api/v1/availability')]);
      if (!mounted) return;
      setState(() {
        _opt = res[0];
        // máy chủ đã xếp: theo chuyến = tài xế rảnh trước; theo ca = đang trong ca trước
        _drivers = ((res[1]['items'] as List?) ?? const []).cast<Map<String, dynamic>>();
        _tripMode = res[1]['mode'] != 'SHIFT';
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  Map<String, dynamic>? _driverInfo(int? id) {
    for (final d in _drivers) {
      if (d['driver_id'] == id) return d;
    }
    return null;
  }

  List<Map<String, dynamic>> _list(String k) => ((_opt?[k] as List?) ?? const []).cast<Map<String, dynamic>>();

  (String, String, String) get _pointLabels => switch (_kind) {
        'IMPORT' => ('Lấy hàng (cảng)', 'Rút hàng (kho khách)', 'Trả rỗng (depot)'),
        'EXPORT' => ('Lấy rỗng (depot / cảng)', 'Đóng hàng (kho khách)', 'Hạ bãi / cảng'),
        _ => ('Điểm lấy', 'Điểm giao', 'Điểm trả'),
      };

  String _iso(DateTime d) => d.toUtc().toIso8601String();
  String _ymd(DateTime d) =>
      '${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
  String _show(DateTime? d, {bool time = true}) => d == null
      ? '—'
      : '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}/${d.year}'
          '${time ? ' ${d.hour.toString().padLeft(2, '0')}:${d.minute.toString().padLeft(2, '0')}' : ''}';

  Future<DateTime?> _pick({bool time = true, DateTime? initial}) async {
    final now = DateTime.now();
    final d = await showDatePicker(
        context: context, initialDate: initial ?? now, firstDate: DateTime(now.year - 1), lastDate: DateTime(now.year + 2));
    if (d == null || !time || !mounted) return d;
    final t = await showTimePicker(context: context, initialTime: TimeOfDay.fromDateTime(initial ?? now));
    return DateTime(d.year, d.month, d.day, t?.hour ?? 8, t?.minute ?? 0);
  }

  Future<void> _submit() async {
    if (_ref.text.trim().isEmpty || _customer == null) {
      showError(context, Exception('Nhập số booking / bill và chọn khách hàng'));
      return;
    }
    final conts = [
      for (final c in _conts)
        {
          'size_type': c.size,
          'qty': c.no.text.trim().isNotEmpty ? 1 : c.qty,
          if (c.no.text.trim().isNotEmpty) 'container_no': ContainerNo.clean(c.no.text),
          if (int.tryParse(c.weight.text.trim()) != null) 'weight_kg': int.parse(c.weight.text.trim()),
        }
    ];
    for (final c in conts) {
      final no = c['container_no'] as String?;
      if (no != null && !ContainerNo.valid(no)) {
        showError(context, Exception('Số cont $no chưa đúng, kiểm tra lại từng ký tự'));
        return;
      }
    }
    setState(() => _busy = true);
    try {
      final r = await AppScope.read(context).api.post('/api/v1/dispatch/quick', idempotencyKey: _key, body: {
        'kind': _kind,
        'ref_no': _ref.text.trim(),
        'customer_id': _customer,
        'containers': conts,
        if (_line != null) 'shipping_line_id': _line,
        if (_vessel.text.trim().isNotEmpty) 'vessel': _vessel.text.trim(),
        if (_cutoff != null && _kind == 'EXPORT') 'cutoff_cy': _iso(_cutoff!),
        if (_returnBy != null) 'empty_return_deadline': _ymd(_returnBy!),
        if (_storageBy != null) 'storage_deadline': _ymd(_storageBy!),
        if (_locA != null) 'loc_a_id': _locA,
        if (_locB != null) 'loc_b_id': _locB,
        if (_locC != null) 'loc_c_id': _locC,
        if (_planned != null) 'planned_start': _iso(_planned!),
        'per_container': _perContainer,
        if (_driver != null) 'driver_id': _driver,
        if (_vehicle != null) 'vehicle_id': _vehicle,
        if (_trailer != null) 'trailer_id': _trailer,
        'force': _force,
        if (double.tryParse(_km.text.trim()) != null) 'distance_km': double.parse(_km.text.trim()),
        if (_note.text.trim().isNotEmpty) 'note': _note.text.trim(),
      });
      if (!mounted) return;
      final trips = ((r['trips'] as List?) ?? const []).cast<Map<String, dynamic>>();
      final problems = ((r['problems'] as List?) ?? const []).cast<String>();
      final assigned = ((r['assigned'] as List?) ?? const []).length;
      await showDialog<void>(
        context: context,
        builder: (c) => AlertDialog(
          title: const Text('Đã tạo lệnh'),
          content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('${trips.length} chuyến: ${trips.map((t) => t['code']).join(', ')}'),
            if (assigned > 0) Text('Đã giao $assigned chuyến, tài xế nhận thông báo trên app.'),
            for (final p in problems)
              Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text('Chưa giao được $p', style: const TextStyle(color: Color(0xFFB4322A)))),
          ]),
          actions: [
            if (trips.isNotEmpty)
              TextButton(
                onPressed: () {
                  Navigator.pop(c);
                  Navigator.pushReplacement(context,
                      MaterialPageRoute(builder: (_) => StaffTripScreen(tripId: trips.first['id'] as int)));
                },
                child: const Text('Mở chuyến'),
              ),
            FilledButton(
                onPressed: () {
                  Navigator.pop(c);
                  if (Navigator.canPop(context)) Navigator.pop(context, true);
                },
                child: const Text('Xong')),
          ],
        ),
      );
    } catch (e) {
      if (mounted) showError(context, e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Widget _section(String t) => Padding(
        padding: const EdgeInsets.fromLTRB(4, 18, 4, 8),
        child: Text(t, style: Theme.of(context).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
      );

  Widget _select(String label, int? value, List<Map<String, dynamic>> items, ValueChanged<int?> onChanged,
      {bool optional = true, String Function(Map<String, dynamic>)? text}) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: DropdownButtonFormField<int?>(
        value: items.any((x) => x['id'] == value) ? value : null,
        isExpanded: true,
        decoration: InputDecoration(labelText: label),
        items: [
          if (optional) const DropdownMenuItem<int?>(value: null, child: Text('—')),
          for (final x in items)
            DropdownMenuItem<int?>(
                value: x['id'] as int, child: Text(text?.call(x) ?? '${x['label']}', overflow: TextOverflow.ellipsis)),
        ],
        onChanged: onChanged,
      ),
    );
  }

  Widget _dateField(String label, DateTime? value, ValueChanged<DateTime?> set, {bool time = true}) => Padding(
        padding: const EdgeInsets.only(bottom: 10),
        child: InkWell(
          onTap: () async {
            final d = await _pick(time: time, initial: value);
            if (d != null) setState(() => set(d));
          },
          child: InputDecorator(
            decoration: InputDecoration(
              labelText: label,
              suffixIcon: value == null
                  ? const Icon(Icons.event, size: 20)
                  : IconButton(icon: const Icon(Icons.clear, size: 18), onPressed: () => setState(() => set(null))),
            ),
            child: Text(_show(value, time: time)),
          ),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final opt = _opt;
    Widget body;
    if (opt == null) {
      body = _error != null ? ErrorRetry(error: _error!, onRetry: _load) : const Center(child: CircularProgressIndicator());
    } else {
      final (a, b, c) = _pointLabels;
      final locs = _list('locations');
      final sizes = ((opt['sizes'] as List?) ?? const []).cast<String>();
      body = ListView(padding: const EdgeInsets.fromLTRB(16, 4, 16, 120), children: [
        _section('1. Booking / bill'),
        SegmentedButton<String>(
          segments: const [
            ButtonSegment(value: 'EXPORT', label: Text('Xuất')),
            ButtonSegment(value: 'IMPORT', label: Text('Nhập')),
            ButtonSegment(value: 'DOMESTIC', label: Text('Nội địa')),
          ],
          selected: {_kind},
          onSelectionChanged: (v) => setState(() => _kind = v.first),
        ),
        const SizedBox(height: 12),
        TextField(
            controller: _ref,
            textCapitalization: TextCapitalization.characters,
            decoration: InputDecoration(
                labelText: _kind == 'IMPORT' ? 'Số bill / D.O *' : (_kind == 'EXPORT' ? 'Số booking *' : 'Mã việc *'))),
        const SizedBox(height: 10),
        _select('Khách hàng *', _customer, _list('customers'), (v) => setState(() => _customer = v), optional: false),
        _select('Hãng tàu', _line, _list('shipping_lines'), (v) => setState(() => _line = v)),
        TextField(controller: _vessel, decoration: const InputDecoration(labelText: 'Tàu / chuyến')),
        const SizedBox(height: 10),
        if (_kind == 'EXPORT') _dateField('Cắt máng (cut-off CY)', _cutoff, (d) => _cutoff = d),
        _dateField('Hạn lưu cont', _storageBy, (d) => _storageBy = d, time: false),
        _dateField('Hạn trả rỗng', _returnBy, (d) => _returnBy = d, time: false),
        _section('2. Container'),
        for (var i = 0; i < _conts.length; i++) _contCard(i, sizes),
        Row(children: [
          TextButton.icon(
              onPressed: () => setState(() => _conts.add(_ContRow())),
              icon: const Icon(Icons.add),
              label: const Text('Thêm loại cont')),
        ]),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('Ghép tất cả cont vào một chuyến'),
          subtitle: const Text('VD 2 cont 20\' trên một xe'),
          value: !_perContainer,
          onChanged: (v) => setState(() => _perContainer = !v),
        ),
        _section('3. Các điểm'),
        _select(a, _locA, locs, (v) => setState(() => _locA = v)),
        _select(b, _locB, locs, (v) => setState(() => _locB = v)),
        _select(c, _locC, locs, (v) => setState(() => _locC = v)),
        _dateField('Giờ bắt đầu dự kiến', _planned, (d) => _planned = d),
        TextField(
            controller: _km,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            decoration: const InputDecoration(labelText: 'Quãng đường (km)', helperText: 'Để trống = tự ước tính')),
        _section('4. Giao tài xế (có thể để sau)'),
        Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: Text(_tripMode ? '🟢 = tài xế đang rảnh, không có cảnh báo' : '🟢 = tài xế đang trong ca',
              style: Theme.of(context).textTheme.bodySmall),
        ),
        _select('Tài xế', _driver, _drivers.map((d) => {...d, 'id': d['driver_id']}).toList(), (v) {
          setState(() {
            _driver = v;
            final d = _driverInfo(v);
            if (d != null) {
              _vehicle ??= d['vehicle_id'] as int?;
              _trailer ??= d['trailer_id'] as int?;
            }
          });
        },
            text: (d) =>
                '${(_tripMode ? d['free'] == true && ((d['problems'] as List?) ?? const []).isEmpty : d['on_shift'] == true) ? '🟢 ' : ''}'
                '${d['code']} · ${d['name']}'
                '${d['plate'] != null ? ' · ${d['plate']}' : ''}'
                '${((d['active_trips'] as List?) ?? const []).isNotEmpty ? ' · ${(d['active_trips'] as List).length} lệnh' : ''}'),
        if (_driver != null)
          ...((_driverInfo(_driver)?['problems'] as List?) ?? const [])
              .map((p) => Padding(
                    padding: const EdgeInsets.only(bottom: 6),
                    child: Text('⚠ $p', style: const TextStyle(color: Color(0xFFA86500))),
                  )),
        _select(_tripMode ? 'Xe (trống = xe phân bổ / xe chuyến trước)' : 'Xe (trống = xe đang nhận ca)', _vehicle, _list('vehicles'), (v) => setState(() => _vehicle = v),
            text: (x) => '${x['busy'] == true ? '⚠ ' : ''}${x['label']}'),
        _select('Romooc', _trailer, _list('trailers'), (v) => setState(() => _trailer = v),
            text: (x) => '${x['busy'] == true ? '⚠ ' : ''}${x['label']}'),
        if (opt['can_force'] == true)
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(_tripMode ? 'Vẫn giao khi có cảnh báo' : 'Vẫn giao khi tài xế chưa vào ca / có cảnh báo'),
            value: _force,
            onChanged: (v) => setState(() => _force = v),
          ),
        TextField(controller: _note, decoration: const InputDecoration(labelText: 'Ghi chú cho tài xế')),
      ]);
    }
    return Scaffold(
      appBar: AppBar(title: const Text('Lệnh điều độ mới')),
      body: body,
      bottomNavigationBar: opt == null
          ? null
          : SafeArea(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: FilledButton.icon(
                  onPressed: _busy ? null : _submit,
                  icon: const Icon(Icons.send),
                  label: Text(_busy ? 'Đang tạo…' : (_driver == null ? 'Tạo lệnh' : 'Tạo lệnh & giao tài xế')),
                ),
              ),
            ),
    );
  }

  Widget _contCard(int i, List<String> sizes) {
    final c = _conts[i];
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(12, 10, 4, 10),
        child: Column(children: [
          Row(children: [
            Expanded(
              child: DropdownButtonFormField<String>(
                value: c.size,
                isExpanded: true,
                decoration: const InputDecoration(labelText: 'Loại cont'),
                items: [for (final s in sizes) DropdownMenuItem(value: s, child: Text(s))],
                onChanged: (v) => setState(() => c.size = v ?? c.size),
              ),
            ),
            const SizedBox(width: 8),
            IconButton(
                onPressed: c.qty > 1 ? () => setState(() => c.qty--) : null, icon: const Icon(Icons.remove_circle_outline)),
            Text('${c.qty}', style: Theme.of(context).textTheme.titleLarge),
            IconButton(
                onPressed: c.no.text.isEmpty && c.qty < 50 ? () => setState(() => c.qty++) : null,
                icon: const Icon(Icons.add_circle_outline)),
            if (_conts.length > 1)
              IconButton(onPressed: () => setState(() => _conts.removeAt(i)), icon: const Icon(Icons.close)),
          ]),
          const SizedBox(height: 8),
          Row(children: [
            Expanded(
              flex: 3,
              child: TextField(
                controller: c.no,
                textCapitalization: TextCapitalization.characters,
                onChanged: (_) => setState(() => c.qty = 1),
                decoration: InputDecoration(
                  labelText: 'Số cont (nếu có)',
                  suffixIcon: IconButton(
                    tooltip: 'Quét bằng camera',
                    icon: const Icon(Icons.document_scanner_outlined),
                    onPressed: () async {
                      final r = await scanContainerNo(context);
                      if (r != null) setState(() {
                        c.no.text = r.value;
                        c.qty = 1;
                      });
                    },
                  ),
                ),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              flex: 2,
              child: TextField(
                controller: c.weight,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(labelText: 'Hàng (kg)'),
              ),
            ),
            const SizedBox(width: 8),
          ]),
        ]),
      ),
    );
  }
}
