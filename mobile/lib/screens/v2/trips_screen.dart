import 'package:flutter/material.dart';

import '../../core/session.dart';
import '../../widgets/common.dart';
import 'shift_screen.dart' show TripTile;

/// Danh sách lệnh của tài xế (đang chạy + đã xong).
class TripsScreen extends StatefulWidget {
  const TripsScreen({super.key});

  @override
  State<TripsScreen> createState() => _TripsScreenState();
}

class _TripsScreenState extends State<TripsScreen> {
  List<Map<String, dynamic>>? _items;
  Object? _error;
  bool _activeOnly = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    try {
      final r = await AppScope.read(context)
          .api
          .get('/api/v1/me/trips', query: {'limit': '50', if (_activeOnly) 'active': 'true'});
      setState(() {
        _items = (r['items'] as List).cast<Map<String, dynamic>>();
        _error = null;
      });
    } catch (e) {
      setState(() => _error = e);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_items == null) {
      return _error != null ? ErrorRetry(error: _error!, onRetry: _load) : const Center(child: CircularProgressIndicator());
    }
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(padding: const EdgeInsets.all(12), children: [
        SwitchListTile(
          value: _activeOnly,
          title: const Text('Chỉ lệnh đang chạy'),
          onChanged: (v) {
            setState(() => _activeOnly = v);
            _load();
          },
        ),
        if (_items!.isEmpty) const Padding(padding: EdgeInsets.all(24), child: Center(child: Text('Chưa có lệnh'))),
        for (final t in _items!) TripTile(trip: t, onChanged: _load),
      ]),
    );
  }
}
