import 'package:flutter/material.dart';

import 'core/api_client.dart';
import 'core/session.dart';
import 'screens/home_screen.dart';
import 'screens/login_screen.dart';
import 'screens/staff/staff_home.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  final session = AppSession(ApiClient())..bootstrap();
  runApp(DapmsApp(session: session));
}

class DapmsApp extends StatelessWidget {
  const DapmsApp({super.key, required this.session});
  final AppSession session;

  @override
  Widget build(BuildContext context) {
    const brand = Color(0xFF0F5C4C);
    return AppScope(
      session: session,
      child: MaterialApp(
        title: 'TMS',
        debugShowCheckedModeBanner: false,
        theme: ThemeData(
          colorScheme: ColorScheme.fromSeed(seedColor: brand, primary: brand, secondary: const Color(0xFFD97A17)),
          useMaterial3: true,
          inputDecorationTheme: const InputDecorationTheme(border: OutlineInputBorder()),
        ),
        home: const _Gate(),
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
