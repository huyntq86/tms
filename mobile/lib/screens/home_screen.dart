import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../core/session.dart';
import '../widgets/common.dart';
import 'history_screen.dart';
import 'payroll_screen.dart';
import 'today_screen.dart';
import 'v2/money_screen.dart';
import 'v2/notifications_screen.dart';
import 'v2/shift_screen.dart';
import 'v2/trip_detail_screen.dart';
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
    // Kiểm tra thông báo mới mỗi 30 giây khi app đang mở (lệnh mới, chặng bị bỏ, chi phí bị loại...)
    _poll = Timer.periodic(const Duration(seconds: 30), (_) => _checkUnread());
  }

  @override
  void dispose() {
    _poll?.cancel();
    super.dispose();
  }

  int? _lastTopId;

  Future<void> _checkUnread() async {
    try {
      final r = await AppScope.read(context).api.get('/api/v1/me/notifications', query: {'unread': 'true', 'limit': '1'});
      if (!mounted) return;
      final items = ((r['items'] as List?) ?? const []).cast<Map<String, dynamic>>();
      setState(() => _unread = (r['total'] as int?) ?? items.length);
      final top = items.isEmpty ? null : items.first;
      final id = top?['id'] as int?;
      if (top != null && _lastTopId != null && id != null && id > _lastTopId!) _announce(top);
      if (id != null && (_lastTopId == null || id > _lastTopId!)) _lastTopId = id;
      _lastTopId ??= 0;
    } catch (_) {}
  }

  /// Thông báo mới (VD lệnh mới từ điều độ): rung + hiện băng thông báo, bấm "Xem" mở lệnh.
  void _announce(Map<String, dynamic> n) {
    HapticFeedback.heavyImpact();
    SystemSound.play(SystemSoundType.alert);
    final m = RegExp(r'/trips/(\d+)').firstMatch((n['link'] as String?) ?? '');
    final messenger = ScaffoldMessenger.of(context);
    messenger.clearMaterialBanners();
    messenger.showMaterialBanner(MaterialBanner(
      leading: const Icon(Icons.notifications_active),
      content: Text('${n['title']}${n['body'] != null ? '\n${n['body']}' : ''}'),
      actions: [
        TextButton(onPressed: messenger.hideCurrentMaterialBanner, child: const Text('Đóng')),
        FilledButton(
          onPressed: () async {
            messenger.hideCurrentMaterialBanner();
            if (m != null) {
              await Navigator.push(
                  context, MaterialPageRoute(builder: (_) => TripDetailScreen(tripId: int.parse(m.group(1)!))));
            } else {
              await Navigator.push(context, MaterialPageRoute(builder: (_) => const NotificationsScreen()));
            }
            _checkUnread();
          },
          child: const Text('Xem'),
        ),
      ],
    ));
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    // Tab theo module công ty đang dùng (console bật / tắt từng module)
    final tabs = <(String, String, IconData, Widget)>[
      if (s.moduleOn('tracking'))
        s.tripMode
            ? ('Lệnh hôm nay', 'Trang chủ', Icons.home_outlined, const ShiftScreen())
            : ('Ca làm việc', 'Ca', Icons.badge_outlined, const ShiftScreen()),
      if (s.moduleOn('dispatch')) ('Lệnh vận chuyển', 'Chuyến', Icons.local_shipping_outlined, const TripsScreen()),
      if (s.moduleOn('attendance')) ('Chấm công', 'Công', Icons.today, const TodayScreen()),
      if (s.moduleOn('finance')) ('Tạm ứng & chi phí', 'Tiền', Icons.account_balance_wallet_outlined, const MoneyScreen()),
      if (s.moduleOn('payroll')) ('Tiền lương', 'Lương', Icons.payments, const PayrollScreen()),
    ];
    if (tabs.isEmpty) {
      return Scaffold(
        appBar: AppBar(title: Text(s.brandName)),
        body: const Center(child: Padding(
          padding: EdgeInsets.all(24),
          child: Text('Công ty chưa bật chức năng nào cho tài xế trên ứng dụng.', textAlign: TextAlign.center),
        )),
      );
    }
    if (_tab >= tabs.length) _tab = 0;
    final titles = [for (final t in tabs) t.$1];
    return Scaffold(
      appBar: AppBar(
        titleSpacing: 12,
        title: Row(children: [
          const BrandLogo(size: 32),
          const SizedBox(width: 10),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(titles[_tab], overflow: TextOverflow.ellipsis),
              Text(s.brandName, style: Theme.of(context).textTheme.bodySmall, overflow: TextOverflow.ellipsis),
            ]),
          ),
        ]),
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
      body: Column(children: [
        const SystemNoticeBar(),
        Expanded(child: IndexedStack(index: _tab, children: [for (final t in tabs) t.$4])),
      ]),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (i) => setState(() => _tab = i),
        destinations: [for (final t in tabs) NavigationDestination(icon: Icon(t.$3), label: t.$2)],
      ),
    );
  }
}
