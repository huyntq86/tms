/// Cấu hình build: flutter run --dart-define=API_BASE_URL=https://tms.example.com
class AppConfig {
  static const apiBaseUrl = String.fromEnvironment(
    'API_BASE_URL',
    defaultValue: 'http://10.0.2.2:8000', // Android emulator -> máy dev
  );
  static const requestTimeout = Duration(seconds: 15);
  static const appVersion = '0.16.0';

  // Firebase (thông báo đẩy): CI lấy từ google-services.json (GitHub Secret) -> --dart-define-from-file.
  // Thiếu cấu hình thì app vẫn chạy, chỉ không nhận thông báo đẩy.
  static const firebaseApiKey = String.fromEnvironment('FIREBASE_API_KEY');
  static const firebaseAppId = String.fromEnvironment('FIREBASE_APP_ID');
  static const firebaseSenderId = String.fromEnvironment('FIREBASE_SENDER_ID');
  static const firebaseProjectId = String.fromEnvironment('FIREBASE_PROJECT_ID');
  static bool get pushConfigured =>
      firebaseApiKey.isNotEmpty && firebaseAppId.isNotEmpty && firebaseSenderId.isNotEmpty && firebaseProjectId.isNotEmpty;
  static const maxNetworkRetries = 3;
}
