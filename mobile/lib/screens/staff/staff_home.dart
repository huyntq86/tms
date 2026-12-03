import 'dart:async';

import 'package:flutter/material.dart';

import '../../core/session.dart';
import '../../widgets/common.dart';
import '../v2/notifications_screen.dart';
import 'approvals.dart';
import 'dispatch.dart';
import 'me.dart';
import 'menu.dart';
import 'tasks.dart';

/// Giao diện cho quản trị, điều độ, trưởng ca, quản lý, kế toán, thủ quỹ, nhân sự...: các tab hiện theo quyền.
class StaffHome extends StatefulWidget {
  const StaffHome({super.key});

  @override
  State<StaffHome> createState() => _StaffHomeState();
}

class _Tab {
  const _Tab(this.label, this.icon, this.title, this.page);
  final String label;
  final IconData icon;
  final String title;
  final Widget page;
}

class _StaffHomeState extends State<StaffHome> {
  int _tab = 0;
  int _unread = 0;
  Timer? _poll;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _checkUnread());
    _poll = Timer.periodic(const Duration(minutes: 2), (_) => _checkUnread());
  }

  @override
  void dispose() {
    _poll?.cancel();
    super.dispose();
  }

  Future<void> _checkUnread() async {
    try {
      final r = await AppScope.read(context).api.get('/api/v1/me/notifications', query: {'unread': 'true', 'limit': '1'});
      if (mounted) setState(() => _unread = (r['total'] as int?) ?? 0);
    } catch (_) {}
  }

  List<_Tab> _tabs(AppSession s) => [
        if (s.canAny(['dispatch.manage', 'trip.approve', 'tracking.view']))
          const _Tab('Điều độ', Icons.local_shipping_outlined, 'Bảng điều độ', DispatchTab()),
        if (s.canAny(approvalPerms)) const _Tab('Duyệt', Icons.fact_check_outlined, 'Chờ duyệt', ApprovalsTab()),
        if (s.moduleOn('plan')) const _Tab('Công việc', Icons.task_alt, 'Công việc & kế hoạch', TasksTab()),
        const _Tab('Chức năng', Icons.apps, 'Tất cả chức năng', MenuTab()),
        const _Tab('Tôi', Icons.person_outline, 'Tài khoản', MeTab()),
      ];

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final tabs = _tabs(s);
    if (_tab >= tabs.length) _tab = 0;
    return Scaffold(
      appBar: AppBar(
        titleSpacing: 12,
        title: Row(children: [
          const BrandLogo(size: 32),
          const SizedBox(width: 10),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(tabs[_tab].title, overflow: TextOverflow.ellipsis),
              Text(s.brandName != 'TMS' ? s.brandName : s.companyName,
                  style: Theme.of(context).textTheme.bodySmall, overflow: TextOverflow.ellipsis),
            ]),
          ),
        ]),
        actions: [
          IconButton(
            tooltip: 'Thông báo',
            icon: Badge(isLabelVisible: _unread > 0, label: Text('$_unread'), child: const Icon(Icons.notifications)),
            onPressed: () async {
              await Navigator.push(
                  context,
                  MaterialPageRoute(
                      builder: (_) => NotificationsScreen(tripPage: (id) => StaffTripScreen(tripId: id))));
              _checkUnread();
            },
          ),
        ],
      ),
      body: Column(children: [
        const SystemNoticeBar(),
        Expanded(child: IndexedStack(index: _tab, children: [for (final t in tabs) t.page])),
      ]),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (i) => setState(() => _tab = i),
        destinations: [for (final t in tabs) NavigationDestination(icon: Icon(t.icon), label: t.label)],
      ),
    );
  }
}
