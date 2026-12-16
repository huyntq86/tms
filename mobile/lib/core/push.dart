import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/material.dart';

import '../config.dart';
import 'api_client.dart';

/// Thông báo đẩy qua Firebase Cloud Messaging.
///
/// - Đăng nhập xong: xin quyền thông báo (Android 13+), lấy mã thiết bị, gửi lên máy chủ.
/// - App đang mở: hiện thanh thông báo trong app (có nút Xem).
/// - App chạy nền / đã tắt: Android tự hiện thông báo; bấm vào thì mở đúng chuyến / màn thông báo.
/// - Đăng xuất: xóa mã trên máy chủ để máy này không nhận tin của tài khoản cũ.
class Push {
  Push._();
  static final instance = Push._();

  final navigatorKey = GlobalKey<NavigatorState>();
  final messengerKey = GlobalKey<ScaffoldMessengerState>();

  /// Mở màn hình theo đường dẫn trong thông báo (vd /trips/12); app gán khi khởi động.
  void Function(String? link)? onOpen;

  /// Có thông báo mới khi app đang mở (để làm mới số chưa đọc / danh sách).
  final newMessages = ValueNotifier<int>(0);

  bool _ready = false;
  String? _token;
  ApiClient? _api;
  StreamSubscription<String>? _refreshSub;

  bool get enabled => AppConfig.pushConfigured;

  Future<void>? _initF;

  /// Khởi tạo Firebase một lần (gọi nhiều lần dùng chung một lần khởi tạo).
  Future<void> init() => _initF ??= _init();

  Future<void> _init() async {
    if (!enabled) return;
    try {
      await Firebase.initializeApp(
        options: const FirebaseOptions(
          apiKey: AppConfig.firebaseApiKey,
          appId: AppConfig.firebaseAppId,
          messagingSenderId: AppConfig.firebaseSenderId,
          projectId: AppConfig.firebaseProjectId,
        ),
      );
      FirebaseMessaging.onMessage.listen(_foreground);
      FirebaseMessaging.onMessageOpenedApp.listen((m) => _open(m.data['link'] as String?));
      final initial = await FirebaseMessaging.instance.getInitialMessage();
      _ready = true;
      if (initial != null) {
        // mở app từ thông báo khi app đã tắt: chờ giao diện dựng xong rồi mới chuyển màn
        Future.delayed(const Duration(milliseconds: 800), () => _open(initial.data['link'] as String?));
      }
    } catch (e) {
      debugPrint('Firebase init failed: $e');
    }
  }

  /// Gọi sau khi đăng nhập / mở app đã đăng nhập.
  Future<void> register(ApiClient api) async {
    _api = api;
    if (!enabled) return;
    await init();
    if (!_ready) return;
    try {
      final fm = FirebaseMessaging.instance;
      final perm = await fm.requestPermission(alert: true, badge: true, sound: true);
      if (perm.authorizationStatus == AuthorizationStatus.denied) return;
      final token = await fm.getToken();
      if (token != null) await _send(token);
      _refreshSub ??= fm.onTokenRefresh.listen(_send);
    } catch (e) {
      debugPrint('Push register failed: $e');
    }
  }

  Future<void> _send(String token) async {
    _token = token;
    final api = _api;
    if (api == null) return;
    try {
      await api.post('/api/v1/me/push-token',
          body: {'token': token, 'platform': 'android', 'app_version': AppConfig.appVersion});
    } catch (e) {
      debugPrint('Push token upload failed: $e');
    }
  }

  /// Gọi trước khi đăng xuất (còn phiên đăng nhập để xóa mã trên máy chủ).
  Future<void> unregister(ApiClient api) async {
    final t = _token;
    if (t == null) return;
    try {
      await api.request('DELETE', '/api/v1/me/push-token', query: {'token': t});
    } catch (_) {
      // mất mạng: máy chủ tự xóa mã khi Firebase báo không còn dùng được
    }
    try {
      await FirebaseMessaging.instance.deleteToken();
    } catch (_) {}
    _token = null;
  }

  void _foreground(RemoteMessage m) {
    newMessages.value++;
    final n = m.notification;
    final title = n?.title ?? (m.data['title'] as String?) ?? 'Thông báo mới';
    final body = n?.body ?? '';
    final link = m.data['link'] as String?;
    messengerKey.currentState?.showSnackBar(SnackBar(
      duration: const Duration(seconds: 6),
      content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(title, style: const TextStyle(fontWeight: FontWeight.w700, color: Colors.white)),
        if (body.isNotEmpty) Text(body, maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(color: Colors.white70)),
      ]),
      action: SnackBarAction(label: 'Xem', onPressed: () => _open(link)),
    ));
  }

  void _open(String? link) => onOpen?.call(link);
}
