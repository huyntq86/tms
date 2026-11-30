import 'package:flutter/material.dart';

import '../core/session.dart';
import 'history_screen.dart';
import 'payroll_screen.dart';
import 'today_screen.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int _tab = 0;

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    const titles = ['Hôm nay', 'Lịch sử công', 'Tiền công'];
    return Scaffold(
      appBar: AppBar(
        title: Text(titles[_tab]),
        actions: [
          PopupMenuButton<String>(
            icon: const Icon(Icons.account_circle),
            onSelected: (v) async {
              if (v == 'logout') await AppScope.read(context).logout();
            },
            itemBuilder: (_) => [
              PopupMenuItem(enabled: false, child: Text(s.displayName)),
              const PopupMenuItem(value: 'logout', child: Text('Đăng xuất')),
            ],
          ),
        ],
      ),
      body: IndexedStack(
        index: _tab,
        children: const [TodayScreen(), HistoryScreen(), PayrollScreen()],
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (i) => setState(() => _tab = i),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.today), label: 'Hôm nay'),
          NavigationDestination(icon: Icon(Icons.history), label: 'Lịch sử'),
          NavigationDestination(icon: Icon(Icons.payments), label: 'Tiền công'),
        ],
      ),
    );
  }
}
