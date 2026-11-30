import 'dart:async';

import 'package:flutter/material.dart';

import '../core/session.dart';
import 'history_screen.dart';
import 'payroll_screen.dart';
import 'today_screen.dart';
import 'v2/money_screen.dart';
import 'v2/notifications_screen.dart';
import 'v2/shift_screen.dart';
import 'v2/trips_screen.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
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
      if (mounted) setState(() => _unread = (r['total'] as int?) ?? (r['items'] as List).length);
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    const titles = ['Ca làm việc', 'Lệnh vận chuyển', 'Chấm công', 'Tạm ứng & chi phí', 'Tiền lương'];
    return Scaffold(
      appBar: AppBar(
        title: Text(titles[_tab]),
        actions: [
          IconButton(
            tooltip: 'Thông báo',
            icon: Badge(isLabelVisible: _unread > 0, label: Text('$_unread'), child: const Icon(Icons.notifications)),
            onPressed: () async {
              await Navigator.push(context, MaterialPageRoute(builder: (_) => const NotificationsScreen()));
              _checkUnread();
            },
          ),
          PopupMenuButton<String>(
            icon: const Icon(Icons.account_circle),
            onSelected: (v) async {
              if (v == 'history') {
                Navigator.push(context, MaterialPageRoute(builder: (_) => Scaffold(
                      appBar: AppBar(title: const Text('Lịch sử công')),
                      body: const HistoryScreen(),
                    )));
              }
              if (v == 'logout') await AppScope.read(context).logout();
            },
            itemBuilder: (_) => [
              PopupMenuItem(enabled: false, child: Text(s.displayName)),
              const PopupMenuItem(value: 'history', child: Text('Lịch sử chấm công')),
              const PopupMenuItem(value: 'logout', child: Text('Đăng xuất')),
            ],
          ),
        ],
      ),
      body: IndexedStack(
        index: _tab,
        children: const [ShiftScreen(), TripsScreen(), TodayScreen(), MoneyScreen(), PayrollScreen()],
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (i) => setState(() => _tab = i),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.badge_outlined), label: 'Ca'),
          NavigationDestination(icon: Icon(Icons.local_shipping_outlined), label: 'Chuyến'),
          NavigationDestination(icon: Icon(Icons.today), label: 'Công'),
          NavigationDestination(icon: Icon(Icons.account_balance_wallet_outlined), label: 'Tiền'),
          NavigationDestination(icon: Icon(Icons.payments), label: 'Lương'),
        ],
      ),
    );
  }
}
