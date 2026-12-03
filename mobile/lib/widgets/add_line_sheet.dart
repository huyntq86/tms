import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/format.dart';
import '../core/pending_store.dart';
import '../core/session.dart';
import 'common.dart';

/// Thêm một dòng sản lượng: chọn loại container / khu vực / số lượng; giá tạm tính lấy từ API.
class AddLineSheet extends StatefulWidget {
  const AddLineSheet({super.key, required this.attendanceId, required this.workDate});
  final int attendanceId;
  final String workDate;

  @override
  State<AddLineSheet> createState() => _AddLineSheetState();
}

class _AddLineSheetState extends State<AddLineSheet> {
  int? _typeId;
  int? _areaId;
  int _qty = 1;
  String? _price;
  String? _priceError;
  bool _busy = false;
  String? _error;
  // Một key cho cả vòng đời sheet: bấm "Lưu" lại sau lỗi mạng không tạo dòng trùng
  final String _idemKey = PendingStore.newKey();

  Future<void> _lookupPrice() async {
    setState(() {
      _price = null;
      _priceError = null;
    });
    if (_typeId == null || _areaId == null) return;
    try {
      final r = await AppScope.read(context).api.get('/api/v1/pricing-rules/lookup', query: {
        'work_type_id': '$_typeId',
        'area_id': '$_areaId',
        'date': widget.workDate,
      });
      if (mounted) setState(() => _price = r['price'] as String?);
    } on ApiException catch (e) {
      if (mounted) setState(() => _priceError = e.code == 'PRICE_NOT_FOUND' ? 'Chưa có đơn giá cho lựa chọn này' : e.message);
    } catch (_) {
      // Không chặn nhập liệu khi chỉ lỗi xem trước giá
    }
  }

  Future<void> _save() async {
    if (_typeId == null || _areaId == null) {
      setState(() => _error = 'Chọn loại container và khu vực');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await AppScope.read(context).api.post(
        '/api/v1/attendances/${widget.attendanceId}/details',
        body: {'work_type_id': _typeId, 'area_id': _areaId, 'quantity': _qty},
        idempotencyKey: _idemKey,
      );
      if (mounted) Navigator.pop(context, true);
    } catch (e) {
      setState(() => _error = errorText(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final amount = _price == null ? null : ((num.tryParse(_price!) ?? 0) * _qty).toString();
    return Padding(
      padding: EdgeInsets.only(
          left: 20, right: 20, top: 20, bottom: MediaQuery.of(context).viewInsets.bottom + 20),
      child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Text('Thêm dòng sản lượng', style: Theme.of(context).textTheme.titleLarge),
        const SizedBox(height: 16),
        DropdownButtonFormField<int>(
          value: _typeId,
          decoration: const InputDecoration(labelText: 'Loại container'),
          items: [for (final o in s.workTypes) DropdownMenuItem(value: o.id, child: Text('${o.name} (${o.unit})'))],
          onChanged: (v) {
            setState(() => _typeId = v);
            _lookupPrice();
          },
        ),
        const SizedBox(height: 12),
        DropdownButtonFormField<int>(
          value: _areaId,
          decoration: const InputDecoration(labelText: 'Khu vực'),
          items: [for (final o in s.areas) DropdownMenuItem(value: o.id, child: Text(o.name))],
          onChanged: (v) {
            setState(() => _areaId = v);
            _lookupPrice();
          },
        ),
        const SizedBox(height: 12),
        Row(children: [
          const Text('Số lượng'),
          const Spacer(),
          IconButton.outlined(onPressed: _qty > 1 ? () => setState(() => _qty--) : null, icon: const Icon(Icons.remove)),
          SizedBox(
              width: 56,
              child: Text('$_qty', textAlign: TextAlign.center, style: Theme.of(context).textTheme.headlineSmall)),
          IconButton.outlined(onPressed: _qty < 1000 ? () => setState(() => _qty++) : null, icon: const Icon(Icons.add)),
        ]),
        const SizedBox(height: 12),
        if (_price != null)
          KeyValue('Tạm tính (${formatVnd(_price, withUnit: false)} × $_qty)', formatVnd(amount), bold: true),
        if (_priceError != null) Text(_priceError!, style: const TextStyle(color: Color(0xFFA86500))),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
          ),
        const SizedBox(height: 16),
        FilledButton(
          onPressed: _busy ? null : _save,
          style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
          child: Text(_busy ? 'Đang lưu…' : (_error != null ? 'Thử lại' : 'Lưu')),
        ),
      ]),
    );
  }
}
