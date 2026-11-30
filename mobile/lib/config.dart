/// Cấu hình build: flutter run --dart-define=API_BASE_URL=https://tms.example.com
class AppConfig {
  static const apiBaseUrl = String.fromEnvironment(
    'API_BASE_URL',
    defaultValue: 'http://10.0.2.2:8000', // Android emulator -> máy dev
  );
  static const requestTimeout = Duration(seconds: 15);
  static const maxNetworkRetries = 3;
}
