import 'package:flutter/widgets.dart';

import '../models.dart';
import 'api_client.dart';
import 'outbox.dart';

enum SessionState { loading, signedOut, signedIn }

/// Trạng thái đăng nhập + danh mục dùng chung. Truy cập qua AppScope.of(context).
class AppSession extends ChangeNotifier {
  AppSession(this.api) : outbox = Outbox(api) {
    api.onSessionExpired = _expire;
  }

  final ApiClient api;
  final Outbox outbox;
  SessionState state = SessionState.loading;
  Map<String, dynamic>? user;
  Map<String, dynamic>? driver;
  String? notice;

  List<Option> workTypes = [];
  List<Option> areas = [];
  List<Vehicle> vehicles = [];

  String get displayName => (driver?['full_name'] ?? user?['full_name'] ?? '') as String;
  String? get defaultPlate => (driver?['default_vehicle'] as Map<String, dynamic>?)?['license_plate'] as String?;
  int? get defaultVehicleId => (driver?['default_vehicle'] as Map<String, dynamic>?)?['id'] as int?;

  Future<void> bootstrap() async {
    try {
      final ok = await api.restoreSession();
      if (ok) {
        await _loadProfile();
        state = SessionState.signedIn;
      } else {
        state = SessionState.signedOut;
      }
    } catch (_) {
      // Mất mạng khi mở app: về màn đăng nhập, refresh token vẫn được giữ
      state = SessionState.signedOut;
      notice = 'Không kết nối được máy chủ';
    }
    notifyListeners();
  }

  Future<void> login(String username, String password, {String? taxCode}) async {
    if (taxCode != null) await api.selectTenant(taxCode.trim());
    final res = await api.login(username.trim(), password);
    user = res['user'] as Map<String, dynamic>?;
    if (user?['role'] != 'DRIVER') {
      await api.logout();
      throw ApiException(403, 'NOT_DRIVER',
          'Tài khoản này không phải tài xế. App TMS chỉ dành cho tài xế; quản trị, điều độ, kế toán vui lòng dùng trang web ${api.serverBase}/admin');
    }
    await _loadProfile();
    notice = null;
    state = SessionState.signedIn;
    notifyListeners();
  }

  Future<void> logout() async {
    await api.logout();
    user = null;
    driver = null;
    state = SessionState.signedOut;
    notifyListeners();
  }

  Future<void> _loadProfile() async {
    user = await api.get('/api/v1/auth/me');
    final d = await api.get('/api/v1/drivers/me');
    driver = d['driver'] as Map<String, dynamic>?;
    await loadCatalog();
  }

  Future<void> refreshProfile() async {
    final d = await api.get('/api/v1/drivers/me');
    driver = d['driver'] as Map<String, dynamic>?;
    notifyListeners();
  }

  Future<void> loadCatalog() async {
    final q = {'active': 'true', 'limit': '500'};
    final results = await Future.wait([
      api.get('/api/v1/work-types', query: q),
      api.get('/api/v1/areas', query: q),
      api.get('/api/v1/vehicles', query: {'status': 'ACTIVE', 'limit': '200'}),
    ]);
    List<Map<String, dynamic>> items(Map<String, dynamic> r) => (r['items'] as List).cast<Map<String, dynamic>>();
    workTypes = items(results[0]).map(Option.fromJson).toList();
    areas = items(results[1]).map(Option.fromJson).toList();
    vehicles = items(results[2]).map(Vehicle.fromJson).toList();
  }

  void _expire() {
    if (state != SessionState.signedIn) return;
    user = null;
    driver = null;
    notice = 'Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại';
    state = SessionState.signedOut;
    notifyListeners();
  }
}

class AppScope extends InheritedNotifier<AppSession> {
  const AppScope({super.key, required AppSession session, required super.child}) : super(notifier: session);

  static AppSession of(BuildContext context) {
    final scope = context.dependOnInheritedWidgetOfExactType<AppScope>();
    assert(scope != null, 'AppScope không tồn tại trong cây widget');
    return scope!.notifier!;
  }

  /// Lấy session không đăng ký rebuild (dùng trong callback).
  static AppSession read(BuildContext context) =>
      (context.getElementForInheritedWidgetOfExactType<AppScope>()!.widget as AppScope).notifier!;
}
