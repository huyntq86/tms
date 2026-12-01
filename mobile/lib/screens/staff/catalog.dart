import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../../core/format.dart';
import '../../core/session.dart';
import '../../widgets/common.dart';
import 'common.dart';

/// Danh mục vận hành & giá (khách hàng, đối tác, địa điểm, romooc, giấy tờ, bảo trì, giá chuyến, phụ phí,
/// hồ sơ lương, phụ cấp, phòng ban, hồ sơ nhân viên, hợp đồng...): giống trang web, theo quyền tài khoản.
class CatalogIndexScreen extends StatelessWidget {
  const CatalogIndexScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Danh mục vận hành & giá')),
      body: ApiList(
        load: (s) async => itemsOf(await s.api.get('/api/v1/res')),
        empty: 'Không có danh mục được phép xem',
        itemBuilder: (ctx, it, _) => ListTile(
          leading: const Icon(Icons.list_alt),
          title: Text(it['label'] as String),
          subtitle: Text(it['can_edit'] == true ? 'Xem và sửa' : 'Chỉ xem'),
          trailing: const Icon(Icons.chevron_right),
          onTap: () => Navigator.push(ctx,
              MaterialPageRoute(builder: (_) => CatalogListScreen(name: it['name'] as String, label: it['label'] as String))),
        ),
      ),
    );
  }
}

/// Giá trị một ô để hiển thị trong danh sách.
String cellText(Map<String, dynamic> f, Map<String, dynamic> row) {
  final name = f['name'] as String;
  final v = row[name];
  if (v == null || v == '') return '—';
  switch (f['kind']) {
    case 'fk':
      return (row['${name.replaceAll(RegExp(r'_id$'), '')}_label'] ?? '#$v').toString();
    case 'choice':
      return (row['${name}_label'] ?? v).toString();
    case 'bool':
      return v == true ? 'Có' : 'Không';
    case 'decimal':
      return formatVnd(v.toString(), withUnit: false);
    case 'date':
      return formatDate(v.toString());
  }
  return v.toString();
}

class CatalogListScreen extends StatefulWidget {
  const CatalogListScreen({super.key, required this.name, required this.label});
  final String name;
  final String label;

  @override
  State<CatalogListScreen> createState() => _CatalogListScreenState();
}

class _CatalogListScreenState extends State<CatalogListScreen> {
  Map<String, dynamic>? _meta;
  List<Map<String, dynamic>> _rows = [];
  int _total = 0;
  Object? _error;
  String _q = '';
  bool _loading = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    final api = AppScope.read(context).api;
    setState(() => _loading = true);
    try {
      _meta ??= await api.get('/api/v1/res/${widget.name}/meta');
      final r = await api.get('/api/v1/res/${widget.name}', query: {'limit': '500', if (_q.isNotEmpty) 'q': _q});
      if (mounted) setState(() {
        _rows = itemsOf(r);
        _total = (r['total'] as int?) ?? _rows.length;
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  List<Map<String, dynamic>> get _fields => ((_meta?['fields'] as List?) ?? const []).cast<Map<String, dynamic>>();

  Future<void> _edit([Map<String, dynamic>? row]) async {
    final changed = await Navigator.push<bool>(
        context, MaterialPageRoute(builder: (_) => CatalogFormScreen(name: widget.name, meta: _meta!, row: row)));
    if (changed == true) {
      _meta = null; // làm mới lựa chọn liên kết
      _load();
    }
  }

  @override
  Widget build(BuildContext context) {
    final meta = _meta;
    final canEdit = meta?['can_edit'] == true;
    final listFields = _fields.where((f) => f['list'] != false).toList();
    Widget body;
    if (meta == null) {
      body = _error != null ? ErrorRetry(error: _error!, onRetry: _load) : const Center(child: CircularProgressIndicator());
    } else {
      body = RefreshIndicator(
        onRefresh: _load,
        child: ListView(children: [
          if (meta['searchable'] == true)
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 12, 12, 0),
              child: TextField(
                decoration: const InputDecoration(
                    prefixIcon: Icon(Icons.search), hintText: 'Tìm', border: OutlineInputBorder(), isDense: true),
                textInputAction: TextInputAction.search,
                onSubmitted: (v) {
                  _q = v.trim();
                  _load();
                },
              ),
            ),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
            child: Text(_loading ? 'Đang tải…' : '$_total dòng', style: Theme.of(context).textTheme.bodySmall),
          ),
          if (_error != null) Padding(padding: const EdgeInsets.all(16), child: Text('$_error')),
          for (final row in _rows)
            Card(
              margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
              child: ListTile(
                title: Text(listFields.isEmpty ? '#${row['id']}' : cellText(listFields.first, row),
                    style: const TextStyle(fontWeight: FontWeight.w600)),
                subtitle: Text([
                  for (final f in listFields.skip(1).take(5))
                    if (row[f['name']] != null && row[f['name']] != '') '${f['label']}: ${cellText(f, row)}'
                ].join('\n')),
                isThreeLine: listFields.length > 2,
                trailing: Icon(canEdit ? Icons.edit_outlined : Icons.chevron_right),
                onTap: () => _edit(row),
              ),
            ),
          const SizedBox(height: 80),
        ]),
      );
    }
    return Scaffold(
      appBar: AppBar(title: Text(widget.label)),
      body: body,
      floatingActionButton: canEdit
          ? FloatingActionButton.extended(onPressed: () => _edit(), icon: const Icon(Icons.add), label: const Text('Thêm'))
          : null,
    );
  }
}

/// Thêm / sửa / xóa một dòng danh mục; ô nhập dựng theo khai báo của máy chủ.
class CatalogFormScreen extends StatefulWidget {
  const CatalogFormScreen({super.key, required this.name, required this.meta, this.row});
  final String name;
  final Map<String, dynamic> meta;
  final Map<String, dynamic>? row;

  @override
  State<CatalogFormScreen> createState() => _CatalogFormScreenState();
}

class _CatalogFormScreenState extends State<CatalogFormScreen> {
  final Map<String, dynamic> _v = {};
  final Map<String, TextEditingController> _ctl = {};
  Map<String, dynamic> _fieldErrors = {};
  bool _busy = false;

  bool get _isNew => widget.row == null;
  bool get _canEdit => widget.meta['can_edit'] == true;
  List<Map<String, dynamic>> get _fields => ((widget.meta['fields'] as List?) ?? const []).cast<Map<String, dynamic>>();

  static const _textKinds = {'str', 'text', 'int', 'float', 'decimal', 'time'};

  @override
  void initState() {
    super.initState();
    for (final f in _fields) {
      final name = f['name'] as String;
      final v = _isNew ? f['default'] : widget.row![name];
      _v[name] = v;
      if (_textKinds.contains(f['kind'])) _ctl[name] = TextEditingController(text: v?.toString() ?? '');
    }
  }

  @override
  void dispose() {
    for (final c in _ctl.values) {
      c.dispose();
    }
    super.dispose();
  }

  Map<String, dynamic> _payload() {
    final out = <String, dynamic>{};
    for (final f in _fields) {
      final name = f['name'] as String;
      if (!_isNew && f['immutable'] == true) continue;
      if (_ctl.containsKey(name)) {
        final t = _ctl[name]!.text.trim();
        out[name] = t.isEmpty ? null : (f['kind'] == 'decimal' ? t.replaceAll(RegExp(r'[ .,](?=\d{3}\b)'), '') : t);
      } else {
        out[name] = _v[name];
      }
    }
    return out;
  }

  Future<void> _save() async {
    final api = AppScope.read(context).api;
    setState(() {
      _busy = true;
      _fieldErrors = {};
    });
    try {
      if (_isNew) {
        await api.post('/api/v1/res/${widget.name}', body: _payload());
      } else {
        await api.patch('/api/v1/res/${widget.name}/${widget.row!['id']}', body: _payload());
      }
      if (mounted) {
        showOk(context, 'Đã lưu');
        Navigator.pop(context, true);
      }
    } on ApiException catch (e) {
      if (mounted) {
        setState(() => _fieldErrors = e.fieldErrors);
        showError(context, e);
      }
    } catch (e) {
      if (mounted) showError(context, e);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _delete() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Xóa dòng này?'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Hủy')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Xóa')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    final api = AppScope.read(context).api;
    if (await runAction(context, () => api.delete('/api/v1/res/${widget.name}/${widget.row!['id']}'), 'Đã xóa') &&
        mounted) {
      Navigator.pop(context, true);
    }
  }

  String? _err(String name) {
    final e = _fieldErrors[name];
    if (e == null) return null;
    return e is List ? e.join(', ') : e.toString();
  }

  Future<void> _pickDate(String name) async {
    final cur = DateTime.tryParse((_v[name] ?? '').toString()) ?? DateTime.now();
    final d = await showDatePicker(
        context: context, initialDate: cur, firstDate: DateTime(1950), lastDate: DateTime(DateTime.now().year + 20));
    if (d != null) {
      setState(() => _v[name] =
          '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}');
    }
  }

  Widget _field(Map<String, dynamic> f) {
    final name = f['name'] as String;
    final label = '${f['label']}${f['required'] == true ? ' *' : ''}';
    final locked = !_canEdit || (!_isNew && f['immutable'] == true);
    final kind = f['kind'] as String;
    switch (kind) {
      case 'bool':
        return SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: Text(label),
          value: _v[name] == true,
          onChanged: locked ? null : (b) => setState(() => _v[name] = b),
        );
      case 'choice':
      case 'fk':
        final opts = kind == 'choice'
            ? ((f['choices'] as Map?) ?? const {}).entries.map((e) => MapEntry<dynamic, String>(e.key, '${e.value}')).toList()
            : ((f['options'] as List?) ?? const [])
                .cast<Map<String, dynamic>>()
                .map((o) => MapEntry<dynamic, String>(o['id'], '${o['label']}'))
                .toList();
        final cur = _v[name];
        final hasCur = opts.any((e) => e.key == cur);
        return DropdownButtonFormField<dynamic>(
          isExpanded: true,
          value: hasCur ? cur : null,
          decoration: InputDecoration(labelText: label, errorText: _err(name)),
          items: [
            if (f['required'] != true) const DropdownMenuItem(value: null, child: Text('—')),
            for (final e in opts) DropdownMenuItem(value: e.key, child: Text(e.value, overflow: TextOverflow.ellipsis)),
          ],
          onChanged: locked ? null : (v) => setState(() => _v[name] = v),
        );
      case 'date':
        final v = _v[name]?.toString();
        return InkWell(
          onTap: locked ? null : () => _pickDate(name),
          child: InputDecorator(
            decoration: InputDecoration(
              labelText: label,
              errorText: _err(name),
              suffixIcon: locked || v == null || v.isEmpty
                  ? const Icon(Icons.calendar_today, size: 18)
                  : IconButton(icon: const Icon(Icons.clear, size: 18), onPressed: () => setState(() => _v[name] = null)),
            ),
            child: Text(v == null || v.isEmpty ? '—' : formatDate(v)),
          ),
        );
      default:
        final numeric = kind == 'int' || kind == 'float' || kind == 'decimal';
        return TextField(
          controller: _ctl[name],
          enabled: !locked,
          maxLines: kind == 'text' ? 4 : 1,
          keyboardType: numeric ? const TextInputType.numberWithOptions(decimal: true) : null,
          textCapitalization: TextCapitalization.none,
          decoration: InputDecoration(labelText: label, hintText: kind == 'time' ? 'HH:MM' : null, errorText: _err(name)),
        );
    }
  }

  @override
  Widget build(BuildContext context) {
    final deletable = !_isNew && _canEdit && widget.meta['deletable'] == true;
    return Scaffold(
      appBar: AppBar(
        title: Text(_isNew ? 'Thêm ${widget.meta['label']}' : (widget.meta['label'] as String)),
        actions: [if (deletable) IconButton(tooltip: 'Xóa', icon: const Icon(Icons.delete_outline), onPressed: _delete)],
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 100),
        children: [
          for (final f in _fields) Padding(padding: const EdgeInsets.only(bottom: 10), child: _field(f)),
        ],
      ),
      bottomNavigationBar: _canEdit
          ? SafeArea(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: FilledButton.icon(
                  onPressed: _busy ? null : _save,
                  icon: const Icon(Icons.save),
                  label: Text(_busy ? 'Đang lưu…' : 'Lưu'),
                ),
              ),
            )
          : null,
    );
  }
}
