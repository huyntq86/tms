import 'package:flutter/material.dart';

import '../../core/format.dart';
import '../../core/session.dart';
import '../../widgets/common.dart';
import 'trip_detail_screen.dart';

class NotificationsScreen extends StatefulWidget {
  const NotificationsScreen({super.key, this.tripPage});

  /// Màn hình mở khi bấm thông báo về chuyến (mặc định: màn chuyến của tài xế).
  final Widget Function(int tripId)? tripPage;

  @override
  State<NotificationsScreen> createState() => _NotificationsScreenState();
}

class _NotificationsScreenState extends State<NotificationsScreen> {
  List<Map<String, dynamic>>? _items;
  Object? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    final api = AppScope.read(context).api;
    try {
      final r = await api.get('/api/v1/me/notifications', query: {'limit': '50'});
      setState(() => _items = (r['items'] as List).cast<Map<String, dynamic>>());
      await api.post('/api/v1/me/notifications/read');
    } catch (e) {
      setState(() => _error = e);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Thông báo')),
      body: _items == null
          ? (_error != null ? ErrorRetry(error: _error!, onRetry: _load) : const Center(child: CircularProgressIndicator()))
          : RefreshIndicator(
              onRefresh: _load,
              child: ListView(children: [
                if (_items!.isEmpty) const Padding(padding: EdgeInsets.all(24), child: Center(child: Text('Không có thông báo'))),
                for (final n in _items!)
                  ListTile(
                    leading: Icon(n['read'] == true ? Icons.notifications_none : Icons.notifications_active),
                    title: Text(n['title'] as String),
                    subtitle: Text([if (n['body'] != null) n['body'], formatDateTime(n['created_at'] as String?)].join('\n')),
                    onTap: () {
                      final m = RegExp(r'/trips/(\d+)').firstMatch((n['link'] as String?) ?? '');
                      if (m != null) {
                        final id = int.parse(m.group(1)!);
                        Navigator.push(context,
                            MaterialPageRoute(builder: (_) => widget.tripPage?.call(id) ?? TripDetailScreen(tripId: id)));
                      }
                    },
                  ),
              ]),
            ),
    );
  }
}
