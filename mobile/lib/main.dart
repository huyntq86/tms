import 'package:flutter/material.dart';

import 'core/api_client.dart';
import 'core/session.dart';
import 'screens/home_screen.dart';
import 'screens/login_screen.dart';
import 'screens/staff/staff_home.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  final session = AppSession(ApiClient())..bootstrap();
  // quay lại app: tải lại quyền và module công ty (console vừa bật / tắt module thì menu đổi theo)
  WidgetsBinding.instance.addObserver(_ResumeRefresher(session));
  runApp(DapmsApp(session: session));
}

class _ResumeRefresher with WidgetsBindingObserver {
  _ResumeRefresher(this.session);
  final AppSession session;

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) session.refreshProfile();
  }
}

class DapmsApp extends StatelessWidget {
  const DapmsApp({super.key, required this.session});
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
            debugShowCheckedModeBanner: false,
            theme: ThemeData(
              colorScheme: ColorScheme.fromSeed(seedColor: brand, primary: brand, secondary: session.brandAccent),
              useMaterial3: true,
              appBarTheme: const AppBarTheme(centerTitle: false),
              inputDecorationTheme: const InputDecorationTheme(border: OutlineInputBorder()),
              cardTheme: CardThemeData(
                elevation: 0,
                shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(12), side: BorderSide(color: brand.withValues(alpha: .12))),
              ),
            ),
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
