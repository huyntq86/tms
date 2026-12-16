import 'dart:async';

import 'package:flutter/material.dart';

import '../models.dart';
import 'api_client.dart';
import 'outbox.dart';
import 'push.dart';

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

  /// Giao diện công ty (Hệ thống → Giao diện & thông báo trên web).
  Map<String, dynamic>? branding;
  String? _dismissedNotice;

  List<Option> workTypes = [];
  List<Option> areas = [];
  List<Vehicle> vehicles = [];

  String get displayName => (driver?['full_name'] ?? user?['full_name'] ?? '') as String;
  String? get defaultPlate => (driver?['default_vehicle'] as Map<String, dynamic>?)?['license_plate'] as String?;
  int? get defaultVehicleId => (driver?['default_vehicle'] as Map<String, dynamic>?)?['id'] as int?;

  Future<void> loadBranding() async {
    final b = await api.fetchBranding();
    if (b != null) {
      branding = b;
      notifyListeners();
    }
  }

  static Color? _color(Object? hex) {
    final h = (hex as String?)?.replaceFirst('#', '');
    if (h == null || h.length != 6) return null;
    final v = int.tryParse(h, radix: 16);
    return v == null ? null : Color(0xFF000000 | v);
  }

  Color get brandPrimary => _color(branding?['primary']) ?? const Color(0xFF0F5C4C);
  Color get brandAccent => _color(branding?['accent']) ?? const Color(0xFFD97A17);
  String get brandName => (branding?['name'] as String?)?.trim().isNotEmpty == true ? branding!['name'] as String : 'TMS';
  String get brandSlogan => (branding?['slogan'] as String?) ?? '';
  String get brandInitials => (branding?['initials'] as String?) ?? 'T';
  String? get logoUrl {
    final u = branding?['logo_url'] as String?;
    return u == null ? null : api.absoluteUrl(u);
  }

  /// Thông báo hệ thống cho vai trò hiện tại (tài xế / nhân viên), trừ khi người dùng đã ẩn đúng nội dung đó.
  Map<String, dynamic>? get systemNotice {
    final n = (branding?['notice'] as Map?)?[isDriver ? 'drivers' : 'staff'] as Map?;
    if (n == null || n['text'] == _dismissedNotice) return null;
    return n.cast<String, dynamic>();
  }

  void dismissNotice() {
    _dismissedNotice = systemNotice?['text'] as String?;
    notifyListeners();
  }

  Future<void> bootstrap() async {
    try {
      final ok = await api.restoreSession();
      loadBranding();
      if (ok) {
        await _loadProfile();
        state = SessionState.signedIn;
        unawaited(Push.instance.register(api));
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

  Future<void> login(String username, String password, {required String taxCode}) async {
    await api.selectTenant(taxCode.trim());
    final res = await api.login(username.trim(), password);
    loadBranding();
    user = res['user'] as Map<String, dynamic>?;
    await _loadProfile();
    notice = null;
    state = SessionState.signedIn;
    notifyListeners();
    unawaited(Push.instance.register(api));
  }

  /// Tài xế dùng giao diện tài xế; các vai trò khác dùng giao diện quản lý theo quyền.
  bool get isDriver => user?['role'] == 'DRIVER';

  /// Quyền theo vai trò (máy chủ trả về trong /auth/me), vd 'dispatch.manage'.
  bool can(String perm) =>
      ((user?['permissions'] as List?) ?? const []).contains(perm) && moduleOn(_permModule[perm] ?? '');

  /// Module chức năng công ty đang dùng (console bật / tắt riêng từng công ty).
  /// Công ty giao việc theo chuyến (mặc định) hay theo ca.
  bool get tripMode => (user?['dispatch_mode'] ?? 'TRIP') != 'SHIFT';

  bool moduleOn(String module) => !((user?['modules_off'] as List?) ?? const []).contains(module);

  static const _permModule = {
    'dispatch.manage': 'dispatch',
    'trip.approve': 'dispatch',
    'tracking.view': 'tracking',
    'shift.review': 'tracking',
    'advance.approve': 'finance',
    'cash.manage': 'finance',
    'expense.review': 'finance',
    'payitem.approve': 'finance',
    'expense.mgr_approve': 'finance',
    'settlement.manage': 'finance',
    'expense.view': 'finance',
    'duty.manage': 'dispatch',
    'period.view': 'payroll',
    'period.manage': 'payroll',
    'payroll.view': 'payroll',
    'report.profit': 'reports',
    'hr.view': 'hr',
    'hr.manage': 'hr',
    'hr.payroll': 'hr',
    'task.manage': 'plan',
  };

  bool canAny(List<String> perms) => perms.any(can);

  String get roleLabel => (user?['role_label'] ?? user?['role'] ?? '') as String;

  String get companyName =>
      ((user?['tenant'] as Map<String, dynamic>?)?['name'] as String?) ?? (api.tenantName.isNotEmpty ? api.tenantName : '');

  Future<void> logout() async {
    await Push.instance.unregister(api);
    await api.logout();
    user = null;
    driver = null;
    state = SessionState.signedOut;
    notifyListeners();
  }

  /// Tải lại quyền và module công ty (console có thể vừa bật / tắt module) khi app quay lại màn hình.
  DateTime? _lastRefresh;
  Future<void> refreshAccess() async {
    if (state != SessionState.signedIn) return;
    final now = DateTime.now();
    if (_lastRefresh != null && now.difference(_lastRefresh!) < const Duration(seconds: 30)) return;
    _lastRefresh = now;
    try {
      final me = await api.get('/api/v1/auth/me');
      user = me;
      notifyListeners();
    } catch (_) {
      // mất mạng / phiên hết hạn: giữ nguyên, lần sau thử lại
    }
  }

  Future<void> _loadProfile() async {
    user = await api.get('/api/v1/auth/me');
    if (!isDriver) {
      driver = null;
      return;
    }
    final d = await api.get('/api/v1/drivers/me');
    driver = d['driver'] as Map<String, dynamic>?;
    await loadCatalog();
  }

  Future<void> refreshProfile() async {
    final d = await api.get('/api/v1/drivers/me');
    driver = d['driver'] as Map<String, dynamic>?;
    notifyListeners();
  }

  /// Danh mục cho chấm công / vào ca. Module công ty không dùng thì bỏ qua; lỗi danh mục không chặn đăng nhập.
  Future<void> loadCatalog() async {
    final q = {'active': 'true', 'limit': '500'};
    const empty = <String, dynamic>{'items': []};
    Future<Map<String, dynamic>> safe(Future<Map<String, dynamic>> f) => f.catchError((_) => empty);
    final att = moduleOn('attendance');
    final results = await Future.wait([
      att ? safe(api.get('/api/v1/work-types', query: q)) : Future.value(empty),
      att ? safe(api.get('/api/v1/areas', query: q)) : Future.value(empty),
      safe(api.get('/api/v1/vehicles', query: {'status': 'ACTIVE', 'limit': '200'})),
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
