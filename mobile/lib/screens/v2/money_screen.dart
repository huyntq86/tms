import 'dart:io';

import 'package:flutter/material.dart';

import '../../core/device.dart';
import '../../core/doc_scan.dart';
import '../../core/format.dart';
import '../../core/pending_store.dart';
import '../../core/session.dart';
import '../../widgets/common.dart';
import 'settlement_screen.dart';

/// Tiền: dư tạm ứng, đề nghị tạm ứng, kê chi phí (ảnh hóa đơn), sổ công nợ, xin nghỉ.
class MoneyScreen extends StatefulWidget {
  const MoneyScreen({super.key});

  @override
  State<MoneyScreen> createState() => _MoneyScreenState();
}

class _MoneyScreenState extends State<MoneyScreen> {
  Map<String, dynamic>? _ledger;
  List<Map<String, dynamic>> _advances = [];
  List<Map<String, dynamic>> _expenses = [];
  List<Map<String, dynamic>> _requests = [];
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
      final r = await Future.wait([
        api.get('/api/v1/me/ledger', query: {'limit': '30'}),
        api.get('/api/v1/advances', query: {'limit': '20'}),
        api.get('/api/v1/expenses', query: {'limit': '30'}),
        api.get('/api/v1/settlement-requests', query: {'limit': '20'}),
      ]);
      if (!mounted) return;
      setState(() {
        _requests = (r[3]['items'] as List).cast<Map<String, dynamic>>();
        _ledger = r[0];
        _advances = (r[1]['items'] as List).cast<Map<String, dynamic>>();
        _expenses = (r[2]['items'] as List).cast<Map<String, dynamic>>();
      });
    } catch (e) {
      setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _requestAdvance() async {
    final amount = TextEditingController();
    final reason = TextEditingController();
    String purpose = 'TRIP_COST';
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => StatefulBuilder(
        builder: (c, setS) => AlertDialog(
          title: const Text('Đề nghị tạm ứng'),
          content: Column(mainAxisSize: MainAxisSize.min, children: [
            DropdownButtonFormField<String>(
              value: purpose,
              items: const [
                DropdownMenuItem(value: 'TRIP_COST', child: Text('Chi phí chuyến (nâng hạ, cầu đường…)')),
                DropdownMenuItem(value: 'SALARY', child: Text('Ứng lương')),
              ],
              onChanged: (v) => setS(() => purpose = v ?? 'TRIP_COST'),
            ),
            const SizedBox(height: 8),
            TextField(
                controller: amount,
                keyboardType: TextInputType.number,
                inputFormatters: [MoneyInputFormatter()],
                decoration: const InputDecoration(labelText: 'Số tiền', suffixText: 'đ', hintText: 'VD 1.500.000')),
            const SizedBox(height: 8),
            TextField(controller: reason, decoration: const InputDecoration(labelText: 'Lý do')),
          ]),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Hủy')),
            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Gửi')),
          ],
        ),
      ),
    );
    final n = int.tryParse(amount.text.replaceAll(RegExp(r'[^0-9]'), ''));
    if (ok != true || n == null || n <= 0 || !mounted) return;
    try {
      await AppScope.read(context).api.post('/api/v1/advances',
          body: {'amount': n, 'purpose': purpose, 'reason': reason.text.trim()}, idempotencyKey: PendingStore.newKey());
      if (mounted) showOk(context, 'Đã gửi đề nghị tạm ứng');
      await _load();
    } catch (e) {
      if (mounted) showError(context, e);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading && _ledger == null) return const Center(child: CircularProgressIndicator());
    if (_error != null && _ledger == null) return ErrorRetry(error: _error!, onRetry: _load);
    final t = Theme.of(context);
    final bal = num.tryParse((_ledger?['balance'] as String?) ?? '0') ?? 0;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(padding: const EdgeInsets.all(16), children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('Tạm ứng chưa giải trừ', style: TextStyle(color: Colors.grey.shade700)),
              Text(formatVnd(_ledger?['balance'] as String?), style: t.textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.w700)),
              Text(bal > 0 ? 'Bạn đang giữ tiền tạm ứng; kê chi phí kèm hóa đơn để giải trừ.' : bal < 0 ? 'Công ty còn nợ bạn khoản này.' : 'Đã giải trừ hết.'),
              const SizedBox(height: 12),
              Wrap(spacing: 8, runSpacing: 8, children: [
                FilledButton.icon(onPressed: _requestAdvance, icon: const Icon(Icons.request_quote), label: const Text('Xin tạm ứng')),
                OutlinedButton.icon(
                  onPressed: () async {
                    await Navigator.push(context, MaterialPageRoute(builder: (_) => const ExpenseFormScreen()));
                    _load();
                  },
                  icon: const Icon(Icons.receipt_long),
                  label: const Text('Kê chi phí'),
                ),
                OutlinedButton.icon(
                  onPressed: () async {
                    await Navigator.push(
                        context, MaterialPageRoute(builder: (_) => const SettlementRequestFormScreen()));
                    _load();
                  },
                  icon: const Icon(Icons.fact_check_outlined),
                  label: const Text('Lập phiếu giải trừ'),
                ),
                OutlinedButton.icon(
                  onPressed: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const LeaveScreen())),
                  icon: const Icon(Icons.event_busy),
                  label: const Text('Xin nghỉ'),
                ),
              ]),
            ]),
          ),
        ),
        _section('Đề nghị tạm ứng'),
        for (final a in _advances)
          ListTile(
            dense: true,
            title: Text('${a['code']} · ${formatVnd(a['amount'] as String?)}'),
            subtitle: Text('${a['purpose'] == 'SALARY' ? 'Ứng lương' : 'Chi phí chuyến'} · ${formatDateTime(a['created_at'] as String?)}'
                '${a['decision_note'] != null ? '\n${a['decision_note']}' : ''}'),
            trailing: Text((a['status_label'] as String?) ?? ''),
          ),
        if (_advances.isEmpty) const Padding(padding: EdgeInsets.all(8), child: Text('Chưa có')),
        _section('Phiếu đề nghị giải trừ'),
        for (final q in _requests)
          ListTile(
            dense: true,
            title: Text('${q['code']} · ${formatVnd('${q['requested_total']}')}'),
            subtitle: Text([
              if (q['trip_code'] != null) q['trip_code'],
              if (q['container_nos'] != null) q['container_nos'],
              '${q['expense_count']} khoản',
              if (q['status'] == 'SETTLED') 'giải trừ ${formatVnd('${q['approved_total']}')}',
            ].join(' · ')),
            trailing: Text((q['status_label'] as String?) ?? ''),
            onTap: () async {
              await Navigator.push(context,
                  MaterialPageRoute(builder: (_) => SettlementRequestDetailScreen(id: q['id'] as int)));
              _load();
            },
          ),
        if (_requests.isEmpty) const Padding(padding: EdgeInsets.all(8), child: Text('Chưa có')),
        _section('Chi phí đã kê'),
        for (final e in _expenses)
          ListTile(
            dense: true,
            title: Text('${e['category']} · ${formatVnd(e['total'] as String?)}'),
            subtitle: Text('${formatDate(e['spent_on'] as String?)}${e['trip_code'] != null ? ' · ${e['trip_code']}' : ''}'
                ' · ${expenseDocText(e)}${e['request_code'] != null ? ' · ${e['request_code']}' : ''}'
                '${e['review_note'] != null ? '\n${e['review_note']}' : ''}'),
            trailing: Text((e['status_label'] as String?) ?? ''),
          ),
        if (_expenses.isEmpty) const Padding(padding: EdgeInsets.all(8), child: Text('Chưa có')),
        _section('Sổ công nợ'),
        for (final l in ((_ledger?['items'] as List?) ?? const []).cast<Map<String, dynamic>>())
          ListTile(
            dense: true,
            title: Text((l['description'] as String?) ?? ''),
            subtitle: Text(formatDate(l['date'] as String?)),
            trailing: Text(formatVnd(l['amount'] as String?)),
          ),
      ]),
    );
  }

  Widget _section(String s) => Padding(
        padding: const EdgeInsets.only(top: 16, bottom: 4),
        child: Text(s, style: Theme.of(context).textTheme.titleMedium),
      );
}

/// Kê chi phí: loại, số tiền, VAT, hóa đơn, ảnh (bắt buộc ảnh theo cấu hình). Mất mạng -> xếp hàng gửi sau.
class ExpenseFormScreen extends StatefulWidget {
  const ExpenseFormScreen({super.key, this.tripId, this.tripCode, this.containers = const []});
  final int? tripId;
  final String? tripCode;
  final List<Map<String, dynamic>> containers;

  @override
  State<ExpenseFormScreen> createState() => _ExpenseFormScreenState();
}

class _ExpenseFormScreenState extends State<ExpenseFormScreen> {
  List<Map<String, dynamic>> _cats = [];
  int? _cat;
  final _total = TextEditingController();
  final _vat = TextEditingController(text: '0');
  final _inv = TextEditingController();
  final _tax = TextEditingController();
  final _supplier = TextEditingController();
  final _note = TextEditingController();
  String _source = 'ADVANCE';
  bool _hasInvoice = true;
  DateTime? _invDate;
  int? _containerId;
  final List<String> _photos = [];
  bool _busy = false;
  String _key = PendingStore.newKey();
  final List<String> _added = []; // các khoản đã gửi trong lần mở form này
  Set<String> _auto = {}; // ô máy vừa điền sẵn từ hóa đơn
  Set<String> _autoLow = {}; // ô máy chưa chắc chắn
  List<String> _autoWarn = [];
  bool _scanning = false;

  /// Chụp hóa đơn -> tự điền số tiền, số hóa đơn, ngày, nơi chi, MST. Người dùng kiểm tra rồi mới gửi.
  Future<void> _scan({bool camera = true}) async {
    setState(() => _scanning = true);
    try {
      final r = await scanDocument(AppScope.read(context).api, camera: camera);
      if (r == null || !mounted) return;
      final f = r.fields;
      final filled = <String>{};
      void put(String key, TextEditingController c, String? Function(dynamic v) fmt) {
        final v = f[key];
        if (v == null) return;
        final t = fmt(v);
        if (t == null || t.isEmpty) return;
        c.text = t;
        filled.add(key);
      }

      setState(() {
        _hasInvoice = true;
        put('total', _total, (v) => groupThousands('${(v as num).round()}'));
        put('vat_rate', _vat, (v) => '$v');
        put('invoice_no', _inv, (v) => '$v');
        put('supplier_tax_code', _tax, (v) => '$v');
        put('supplier_name', _supplier, (v) => '$v');
        if (_note.text.trim().isEmpty) put('description', _note, (v) => '$v');
        final d = DateTime.tryParse('${f['invoice_date'] ?? ''}');
        if (d != null) {
          _invDate = d;
          filled.add('invoice_date');
        }
        if (!_photos.contains(r.photoPath)) _photos.add(r.photoPath);
        _auto = filled;
        _autoLow = r.lowConfidence.intersection(filled);
        _autoWarn = r.warnings;
      });
      showOk(
          context,
          filled.isEmpty
              ? 'Chưa đọc được thông tin, nhập tay giúp nhé (ảnh đã được đính kèm)'
              : 'Đã điền ${filled.length} ô từ hóa đơn – kiểm tra lại trước khi gửi');
    } catch (e) {
      if (mounted) showError(context, e);
    } finally {
      if (mounted) setState(() => _scanning = false);
    }
  }

  InputDecoration _dec(String key, String label, {String? suffix, String? hint}) => InputDecoration(
        labelText: label,
        suffixText: suffix,
        hintText: hint,
        filled: _auto.contains(key),
        fillColor: _autoLow.contains(key) ? const Color(0xFFFFF0E0) : const Color(0xFFFFFBE6),
        helperText: _autoLow.contains(key) ? 'Máy đọc chưa chắc – kiểm tra lại' : null,
      );

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      try {
        final r = await AppScope.read(context).api.get('/api/v1/expense-categories');
        if (!mounted) return;
        setState(() {
          _cats = (r['items'] as List).cast<Map<String, dynamic>>();
          if (widget.containers.length == 1) _containerId = widget.containers.first['id'] as int?;
        });
      } catch (e) {
        if (mounted) showError(context, e);
      }
    });
  }

  /// Xóa phần riêng của khoản vừa gửi, giữ chuyến / cont / nguồn tiền để kê tiếp khoản khác.
  void _resetForNext() {
    setState(() {
      _cat = null;
      _total.clear();
      _vat.text = '0';
      _inv.clear();
      _tax.clear();
      _supplier.clear();
      _note.clear();
      _invDate = null;
      _photos.clear();
      _auto = {};
      _autoLow = {};
      _autoWarn = [];
      _key = PendingStore.newKey();
    });
  }

  Future<void> _submit({bool more = false}) async {
    final total = int.tryParse(_total.text.replaceAll(RegExp(r'[^0-9]'), ''));
    if (_cat == null || total == null || total <= 0) {
      showError(context, Exception('Chọn loại chi phí và nhập số tiền'));
      return;
    }
    if (_hasInvoice && (_inv.text.trim().isEmpty || _photos.isEmpty)) {
      showError(context, Exception('Chi phí có hóa đơn: nhập số hóa đơn và chụp / đính kèm hóa đơn'));
      return;
    }
    if (!_hasInvoice && _note.text.trim().isEmpty) {
      showError(context, Exception('Chi phí ngoài hóa đơn: ghi rõ nội dung, lý do không có hóa đơn'));
      return;
    }
    setState(() => _busy = true);
    final today = DateTime.now();
    final body = {
      'category_id': _cat,
      'spent_on': '${today.year}-${today.month.toString().padLeft(2, '0')}-${today.day.toString().padLeft(2, '0')}',
      'total': total,
      'vat_rate': num.tryParse(_vat.text) ?? 0,
      'payment_source': _source,
      if (widget.tripId != null) 'trip_id': widget.tripId,
      if (_containerId != null) 'container_id': _containerId,
      'has_invoice': _hasInvoice,
      if (_hasInvoice && _inv.text.trim().isNotEmpty) 'invoice_no': _inv.text.trim(),
      if (_hasInvoice && _invDate != null) 'invoice_date': _ymd(_invDate!),
      if (_hasInvoice && _tax.text.trim().isNotEmpty) 'supplier_tax_code': _tax.text.trim(),
      if (_supplier.text.trim().isNotEmpty) 'supplier_name': _supplier.text.trim(),
      if (_note.text.trim().isNotEmpty) 'note': _note.text.trim(),
    };
    try {
      final res = await AppScope.read(context)
          .outbox
          .send('Chi phí ${formatVnd(total.toString())}', '/api/v1/expenses', body, _key, photos: List.of(_photos));
      if (!mounted) return;
      showOk(
          context,
          res == null
              ? 'Mất mạng: đã lưu, sẽ tự gửi khi có mạng'
              : _hasInvoice
                  ? 'Đã gửi chi phí chờ kế toán đối chiếu hóa đơn'
                  : 'Đã gửi chi phí ngoài hóa đơn chờ quản lý duyệt');
      if (more) {
        final cat = _cats.where((c) => c['id'] == _cat).map((c) => _short('${c['name']}')).firstOrNull ?? 'Chi phí';
        _added.add('$cat · ${formatVnd(total.toString())}${_hasInvoice ? '' : ' (ngoài HĐ)'}');
        _resetForNext();
      } else {
        Navigator.pop(context);
      }
    } catch (e) {
      if (mounted) showError(context, e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  String _ymd(DateTime d) =>
      '${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

  /// Tên ngắn trên nút chọn: bỏ phần trong ngoặc ("Phí nâng cont (Lo-lo nâng)" → "Phí nâng cont").
  String _short(String name) => name.replaceAll(RegExp(r'\s*\(.*\)$'), '');

  Widget _attachThumb(int i) {
    final path = _photos[i];
    final isPdf = path.toLowerCase().endsWith('.pdf');
    return Stack(clipBehavior: Clip.none, children: [
      ClipRRect(
        borderRadius: BorderRadius.circular(8),
        child: isPdf
            ? Container(
                width: 72,
                height: 72,
                color: const Color(0xFFF1E6E6),
                alignment: Alignment.center,
                child: const Icon(Icons.picture_as_pdf, color: Color(0xFFB3261E), size: 36))
            : Image.file(File(path), width: 72, height: 72, fit: BoxFit.cover),
      ),
      Positioned(
        right: -10,
        top: -10,
        child: IconButton(
          visualDensity: VisualDensity.compact,
          icon: const Icon(Icons.cancel, size: 20),
          onPressed: () => setState(() => _photos.removeAt(i)),
        ),
      ),
    ]);
  }

  @override
  Widget build(BuildContext context) {
    final cat = _cats.where((c) => c['id'] == _cat).toList();
    final needInv = cat.isNotEmpty && cat.first['requires_invoice'] == true;
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: Text(widget.tripCode == null ? 'Kê chi phí' : 'Chi phí ${widget.tripCode}')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        if (_added.isNotEmpty)
          Card(
            color: const Color(0xFFE6F4EA),
            margin: const EdgeInsets.only(bottom: 12),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('Đã gửi ${_added.length} khoản:', style: const TextStyle(fontWeight: FontWeight.w700)),
                for (final a in _added) Text('✓ $a'),
                const SizedBox(height: 4),
                const Text('Nhập tiếp khoản khác bên dưới, hoặc bấm "Gửi & xong".'),
              ]),
            ),
          ),
        // chụp hóa đơn để tự điền: nhanh hơn gõ tay, ít sai số tiền
        Card(
          margin: const EdgeInsets.only(bottom: 12),
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Row(children: [
                Expanded(
                  child: FilledButton.icon(
                    onPressed: _scanning ? null : () => _scan(),
                    icon: _scanning
                        ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Icon(Icons.document_scanner_outlined),
                    label: Text(_scanning ? 'Đang đọc hóa đơn…' : 'Chụp hóa đơn – tự điền'),
                  ),
                ),
                const SizedBox(width: 8),
                IconButton.outlined(
                  tooltip: 'Chọn ảnh hóa đơn có sẵn',
                  onPressed: _scanning ? null : () => _scan(camera: false),
                  icon: const Icon(Icons.photo_library_outlined),
                ),
              ]),
              const SizedBox(height: 6),
              Text(
                  _auto.isEmpty
                      ? 'Chụp thẳng, đủ sáng, thấy rõ dòng tổng tiền. Ảnh tự đính kèm làm chứng từ.'
                      : 'Ô nền vàng do máy điền: kiểm tra lại trước khi gửi.',
                  style: theme.textTheme.bodySmall),
              for (final w in _autoWarn)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text('⚠ $w', style: theme.textTheme.bodySmall?.copyWith(color: const Color(0xFFA86500))),
                ),
            ]),
          ),
        ),
        SegmentedButton<bool>(
          segments: const [
            ButtonSegment(value: true, icon: Icon(Icons.receipt), label: Text('Có hóa đơn')),
            ButtonSegment(value: false, icon: Icon(Icons.receipt_long_outlined), label: Text('Ngoài hóa đơn')),
          ],
          selected: {_hasInvoice},
          onSelectionChanged: (v) => setState(() => _hasInvoice = v.first),
        ),
        const SizedBox(height: 6),
        Text(
          _hasInvoice
              ? 'Có hóa đơn để đối chiếu: nhập số hóa đơn và chụp / đính kèm hóa đơn.'
              : 'Không có hóa đơn: ghi rõ nội dung, lý do; đính kèm chứng từ liên quan nếu có. '
                  'Khoản này phải được quản lý duyệt trước khi giải trừ.',
          style: theme.textTheme.bodySmall?.copyWith(color: _hasInvoice ? null : const Color(0xFFA86500)),
        ),
        const SizedBox(height: 12),
        Text('Loại chi phí', style: theme.textTheme.titleSmall),
        const SizedBox(height: 6),
        Wrap(spacing: 6, runSpacing: 6, children: [
          for (final c in _cats)
            ChoiceChip(
              label: Text(_short(c['name'] as String)),
              selected: _cat == c['id'],
              onSelected: (_) => setState(() => _cat = c['id'] as int),
            ),
        ]),
        if (_cats.isEmpty) const Text('Đang tải loại chi phí…'),
        if (widget.containers.length > 1) ...[
          const SizedBox(height: 10),
          DropdownButtonFormField<int?>(
            value: _containerId,
            decoration: const InputDecoration(labelText: 'Chi cho container'),
            items: [
              const DropdownMenuItem<int?>(value: null, child: Text('Chung cả chuyến')),
              for (final c in widget.containers)
                DropdownMenuItem<int?>(value: c['id'] as int, child: Text('${c['size']} · ${c['no'] ?? '(chưa có số)'}')),
            ],
            onChanged: (v) => setState(() => _containerId = v),
          ),
        ],
        const SizedBox(height: 10),
        TextField(
            controller: _total,
            keyboardType: TextInputType.number,
            inputFormatters: [MoneyInputFormatter()],
            decoration: _dec('total', 'Tổng tiền đã trả (gồm VAT)', suffix: 'đ', hint: 'VD 350.000')),
        const SizedBox(height: 10),
        TextField(controller: _vat, keyboardType: TextInputType.number, decoration: _dec('vat_rate', 'Thuế VAT (%): 0, 8 hoặc 10')),
        const SizedBox(height: 10),
        DropdownButtonFormField<String>(
          value: _source,
          decoration: const InputDecoration(labelText: 'Trả bằng tiền'),
          items: const [
            DropdownMenuItem(value: 'ADVANCE', child: Text('Tiền tạm ứng')),
            DropdownMenuItem(value: 'DRIVER_OWN', child: Text('Tiền túi (công ty hoàn lại)')),
          ],
          onChanged: (v) => setState(() => _source = v ?? 'ADVANCE'),
        ),
        const SizedBox(height: 10),
        if (_hasInvoice) ...[
          TextField(controller: _inv, decoration: _dec('invoice_no', 'Số hóa đơn *')),
          const SizedBox(height: 10),
          InkWell(
            onTap: () async {
              final now = DateTime.now();
              final d = await showDatePicker(
                  context: context,
                  initialDate: _invDate ?? now,
                  firstDate: DateTime(now.year - 1),
                  lastDate: now);
              if (d != null) setState(() => _invDate = d);
            },
            child: InputDecorator(
              decoration: _dec('invoice_date', 'Ngày hóa đơn').copyWith(suffixIcon: const Icon(Icons.calendar_today, size: 18)),
              child: Text(_invDate == null ? 'Hôm nay' : formatDate(_ymd(_invDate!))),
            ),
          ),
          const SizedBox(height: 10),
          TextField(controller: _tax, keyboardType: TextInputType.number, decoration: _dec('supplier_tax_code', 'MST người bán')),
          const SizedBox(height: 10),
        ] else if (needInv) ...[
          Text('Loại phí này thường có hóa đơn; không có thì ghi rõ lý do để quản lý xem xét.',
              style: theme.textTheme.bodySmall?.copyWith(color: const Color(0xFFA86500))),
          const SizedBox(height: 10),
        ],
        TextField(controller: _supplier, decoration: _dec('supplier_name', 'Nơi chi (cảng, depot, trạm…)')),
        const SizedBox(height: 10),
        TextField(
          controller: _note,
          maxLines: _hasInvoice ? 1 : 3,
          decoration: InputDecoration(
              labelText: _hasInvoice ? 'Ghi chú' : 'Nội dung, lý do không có hóa đơn *',
              hintText: _hasInvoice ? null : 'VD: phí cắt máng tại bãi, bãi không xuất hóa đơn'),
        ),
        const SizedBox(height: 10),
        Text(
            _hasInvoice
                ? 'Hóa đơn chi phí * (${_photos.length})'
                : 'Chứng từ liên quan – biên nhận, ảnh… nếu có (${_photos.length})',
            style: theme.textTheme.titleSmall),
        const SizedBox(height: 6),
        Wrap(spacing: 8, runSpacing: 8, children: [
          for (var i = 0; i < _photos.length; i++) _attachThumb(i),
        ]),
        const SizedBox(height: 6),
        Wrap(spacing: 8, runSpacing: 4, children: [
          OutlinedButton.icon(
            onPressed: () async {
              final p = await Device.takePhoto();
              if (p != null) setState(() => _photos.add(p));
            },
            icon: const Icon(Icons.photo_camera),
            label: Text(_hasInvoice ? 'Chụp hóa đơn' : 'Chụp chứng từ'),
          ),
          OutlinedButton.icon(
            onPressed: () async {
              final ps = await Device.pickImages();
              if (ps.isNotEmpty) setState(() => _photos.addAll(ps));
            },
            icon: const Icon(Icons.photo_library),
            label: const Text('Chọn ảnh'),
          ),
          OutlinedButton.icon(
            onPressed: () async {
              final ps = await Device.pickFiles();
              if (ps.isNotEmpty) setState(() => _photos.addAll(ps));
            },
            icon: const Icon(Icons.attach_file),
            label: const Text('Tệp PDF / hồ sơ'),
          ),
        ]),
        const SizedBox(height: 16),
        Row(children: [
          Expanded(
            child: OutlinedButton.icon(
              onPressed: _busy ? null : () => _submit(more: true),
              icon: const Icon(Icons.add),
              label: const Text('Gửi & thêm khoản khác', textAlign: TextAlign.center),
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: FilledButton(
                onPressed: _busy ? null : () => _submit(),
                child: Text(_added.isEmpty ? 'Gửi chi phí' : 'Gửi & xong')),
          ),
        ]),
        if (_added.isNotEmpty)
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Xong, không kê thêm')),
      ]),
    );
  }
}

class LeaveScreen extends StatefulWidget {
  const LeaveScreen({super.key});

  @override
  State<LeaveScreen> createState() => _LeaveScreenState();
}

class _LeaveScreenState extends State<LeaveScreen> {
  DateTimeRange? _range;
  String _type = 'PAID';
  final _reason = TextEditingController();
  List<Map<String, dynamic>> _items = [];

  String _iso(DateTime d) => '${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    try {
      final r = await AppScope.read(context).api.get('/api/v1/leaves');
      setState(() => _items = (r['items'] as List).cast<Map<String, dynamic>>());
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Xin nghỉ')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        OutlinedButton.icon(
          onPressed: () async {
            final now = DateTime.now();
            final r = await showDateRangePicker(context: context, firstDate: now.subtract(const Duration(days: 30)), lastDate: now.add(const Duration(days: 120)));
            if (r != null) setState(() => _range = r);
          },
          icon: const Icon(Icons.date_range),
          label: Text(_range == null ? 'Chọn ngày nghỉ' : '${formatDate(_iso(_range!.start))} → ${formatDate(_iso(_range!.end))}'),
        ),
        const SizedBox(height: 10),
        DropdownButtonFormField<String>(
          value: _type,
          items: const [
            DropdownMenuItem(value: 'PAID', child: Text('Nghỉ phép (có lương)')),
            DropdownMenuItem(value: 'UNPAID', child: Text('Nghỉ không lương')),
            DropdownMenuItem(value: 'SICK', child: Text('Nghỉ ốm')),
          ],
          onChanged: (v) => setState(() => _type = v ?? 'PAID'),
        ),
        const SizedBox(height: 10),
        TextField(controller: _reason, decoration: const InputDecoration(labelText: 'Lý do')),
        const SizedBox(height: 12),
        FilledButton(
          onPressed: _range == null
              ? null
              : () async {
                  try {
                    await AppScope.read(context).api.post('/api/v1/leaves', body: {
                      'date_from': _iso(_range!.start),
                      'date_to': _iso(_range!.end),
                      'leave_type': _type,
                      'reason': _reason.text.trim(),
                    });
                    if (!context.mounted) return;
                    showOk(context, 'Đã gửi đơn nghỉ');
                    setState(() => _range = null);
                    _load();
                  } catch (e) {
                    if (context.mounted) showError(context, e);
                  }
                },
          child: const Text('Gửi đơn'),
        ),
        const SizedBox(height: 16),
        for (final x in _items)
          ListTile(
            dense: true,
            title: Text('${formatDate(x['date_from'] as String?)} → ${formatDate(x['date_to'] as String?)}'),
            subtitle: Text((x['reason'] as String?) ?? ''),
            trailing: Text(const {'PENDING': 'Chờ duyệt', 'APPROVED': 'Đã duyệt', 'REJECTED': 'Từ chối'}[x['status']] ?? ''),
          ),
      ]),
    );
  }
}
