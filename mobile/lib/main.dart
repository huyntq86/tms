import 'package:flutter/material.dart';

import 'widgets/theme.dart';

import 'core/api_client.dart';
import 'core/push.dart';
import 'core/session.dart';
import 'screens/v2/notifications_screen.dart';
import 'screens/v2/trip_detail_screen.dart';
import 'screens/home_screen.dart';
import 'screens/login_screen.dart';
import 'screens/staff/staff_home.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  final session = AppSession(ApiClient())..bootstrap();
  // Bấm thông báo đẩy: mở đúng chuyến (tài xế) hoặc màn thông báo
  Push.instance.onOpen = (link) {
    final nav = Push.instance.navigatorKey.currentState;
    if (nav == null || session.state != SessionState.signedIn) return;
    final m = RegExp(r'^/trips/(\d+)').firstMatch(link ?? '');
    if (m != null && session.isDriver) {
      nav.push(MaterialPageRoute(builder: (_) => TripDetailScreen(tripId: int.parse(m.group(1)!))));
    } else {
      nav.push(MaterialPageRoute(builder: (_) => const NotificationsScreen()));
    }
  };
  Push.instance.init();
  // quay lại app: tải lại quyền và module công ty (console vừa bật / tắt module thì menu đổi theo)
  WidgetsBinding.instance.addObserver(_ResumeRefresher(session));
  runApp(TmsApp(session: session));
}

class _ResumeRefresher with WidgetsBindingObserver {
  _ResumeRefresher(this.session);
  final AppSession session;

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) session.refreshAccess();
  }
}

class TmsApp extends StatelessWidget {
  const TmsApp({super.key, required this.session});
  final AppSession session;

  @override
  Widget build(BuildContext context) {
    // Màu theo công ty (web: Hệ thống → Giao diện & thông báo); đổi màu thì app đổi theo ngay
    return AppScope(
      session: session,
      child: ListenableBuilder(
        listenable: session,
        builder: (context, _) {
          final brand = session.brandPrimary;
          return MaterialApp(
            title: session.brandName,
            navigatorKey: Push.instance.navigatorKey,
            scaffoldMessengerKey: Push.instance.messengerKey,
            debugShowCheckedModeBanner: false,
            theme: buildTheme(brand, session.brandAccent),
            // Cỡ chữ hệ thống rất lớn làm vỡ bố cục: giới hạn 0,9–1,3 lần (vẫn tôn trọng cài đặt người dùng)
            builder: (context, child) {
              final mq = MediaQuery.of(context);
              return MediaQuery(
                data: mq.copyWith(textScaler: mq.textScaler.clamp(minScaleFactor: 0.9, maxScaleFactor: 1.3)),
                child: child!,
              );
            },
            home: const _Gate(),
          );
        },
      ),
    );
  }
}

class _Gate extends StatelessWidget {
  const _Gate();

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    switch (s.state) {
      case SessionState.loading:
        return const Scaffold(body: Center(child: CircularProgressIndicator()));
      case SessionState.signedOut:
        return const LoginScreen();
      case SessionState.signedIn:
        return s.isDriver ? const HomeScreen() : const StaffHome();
    }
  }
}
