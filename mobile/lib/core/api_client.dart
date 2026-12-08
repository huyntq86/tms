import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

import '../config.dart';

/// Lỗi nghiệp vụ trả về từ API: {"error": {code, message, field_errors, request_id}}
class ApiException implements Exception {
  ApiException(this.status, this.code, this.message, {this.fieldErrors = const {}, this.body = const {}});

  final int status;
  final String code;
  final String message;
  final Map<String, dynamic> fieldErrors;
  final Map<String, dynamic> body;

  bool get isUnauthorized => status == 401;

  String get fullMessage {
    // lỗi nhập liệu: máy chủ đã ghi rõ trường sai trong message
    if (fieldErrors.isEmpty || code == 'VALIDATION_ERROR') return message;
    final details = fieldErrors.values.expand((v) => v is List ? v : [v]).join('; ');
    return '$message ($details)';
  }

  @override
  String toString() => 'ApiException($status, $code, $message)';
}

/// Mất mạng / timeout sau khi đã thử lại. Có thể gửi lại an toàn với cùng Idempotency-Key.
class NetworkException implements Exception {
  NetworkException(this.cause);
  final Object cause;
  String get message => 'Không kết nối được máy chủ. Kiểm tra mạng rồi bấm "Thử lại".';
}

class ApiClient {
  ApiClient({http.Client? httpClient, FlutterSecureStorage? storage})
      : _http = httpClient ?? http.Client(),
        _storage = storage ?? const FlutterSecureStorage();

  final http.Client _http;
  final FlutterSecureStorage _storage;

  static const _kRefresh = 'refresh_token';
  static const _kTenant = 'tenant_code';
  static const _kTenantName = 'tenant_name';
  String? _accessToken;

  /// Công ty đang dùng (mã số thuế). Rỗng = máy chủ một công ty (bản cũ).
  String tenantCode = '';
  String tenantName = '';

  static const _kServer = 'server_base';

  /// Địa chỉ máy chủ: mặc định lúc build (API_BASE_URL), người dùng đổi được ở màn đăng nhập.
  String serverBase = AppConfig.apiBaseUrl;

  /// Tên máy chủ để hiển thị (bỏ https://).
  String get serverHost => Uri.tryParse(serverBase)?.host ?? serverBase;

  /// Gốc API của công ty: https://host/t/<MST> (hoặc https://host khi không dùng nhiều công ty).
  String get _base => '$serverBase${tenantCode.isEmpty ? '' : '/t/$tenantCode'}';

  Future<void> loadTenant() async {
    tenantCode = await _storage.read(key: _kTenant) ?? '';
    tenantName = await _storage.read(key: _kTenantName) ?? '';
    serverBase = await _storage.read(key: _kServer) ?? AppConfig.apiBaseUrl;
  }

  /// Đổi máy chủ: "tmsdemo.congty.vn", "https://tmsdemo.congty.vn/admin" -> "https://tmsdemo.congty.vn".
  /// Chuỗi rỗng = về máy chủ mặc định. Đổi máy chủ thì quên công ty đã chọn và phiên đăng nhập cũ.
  Future<void> setServer(String raw) async {
    var v = raw.trim();
    if (v.isEmpty) {
      v = AppConfig.apiBaseUrl;
    } else {
      if (!v.contains('://')) v = 'https://$v';
      final u = Uri.tryParse(v);
      if (u == null || u.host.isEmpty || !u.host.contains('.')) {
        throw ApiException(422, 'SERVER_INVALID', 'Địa chỉ máy chủ không hợp lệ (ví dụ: tms.congty.vn)');
      }
      v = '${u.scheme}://${u.host}${u.hasPort ? ':${u.port}' : ''}';
    }
    if (v == serverBase) return;
    serverBase = v;
    tenantCode = '';
    tenantName = '';
    _accessToken = null;
    await _storage.write(key: _kServer, value: v);
    await _storage.delete(key: _kTenant);
    await _storage.delete(key: _kTenantName);
    await _storage.delete(key: _kRefresh);
  }

  /// Tra mã số thuế trên máy chủ -> tên công ty; lưu lại để lần sau không phải nhập.
  Future<void> selectTenant(String rawCode) async {
    final code = rawCode.replaceAll(RegExp(r'[\s.]'), '');
    if (code.isEmpty) {
      throw ApiException(422, 'TENANT_REQUIRED', 'Nhập mã số thuế công ty');
    }
    if (!RegExp(r'^\d{10}(-\d{3})?$').hasMatch(code)) {
      throw ApiException(422, 'TENANT_INVALID', 'Mã số thuế gồm 10 chữ số (chi nhánh: 10 số-3 số)');
    }
    final saved = tenantCode;
    tenantCode = '';
    try {
      final res = await _send('GET', '/api/v1/tenants/$code', auth: false, retryNetwork: false);
      tenantCode = code;
      tenantName = (res['short_name'] ?? res['name'] ?? '') as String;
      await _storage.write(key: _kTenant, value: tenantCode);
      await _storage.write(key: _kTenantName, value: tenantName);
    } on ApiException catch (e) {
      if (e.code == 'TENANT_NOT_FOUND' || e.code == 'TENANT_SUSPENDED') {
        tenantCode = saved;
        rethrow;
      }
      // Máy chủ không trả lời được việc tra MST (bản máy chủ cũ / tên miền riêng): vẫn dùng MST đã nhập,
      // bước đăng nhập sẽ xác nhận công ty có tồn tại hay không.
      tenantCode = code;
      tenantName = '';
      await _storage.write(key: _kTenant, value: tenantCode);
      await _storage.delete(key: _kTenantName);
    } catch (_) {
      tenantCode = saved;
      rethrow;
    }
  }
  Completer<bool>? _refreshing;

  /// Gọi khi refresh thất bại -> app quay về màn hình đăng nhập.
  void Function()? onSessionExpired;

  bool get hasAccessToken => _accessToken != null;

  // ---------------- auth ----------------

  static const _kBranding = 'branding';

  /// Giao diện công ty (công khai): tên, màu, logo, thông báo hệ thống. Lưu lại để màn đăng nhập dùng khi mất mạng.
  Future<Map<String, dynamic>?> fetchBranding() async {
    try {
      final res = await _send('GET', '/api/v1/branding', auth: false, retryNetwork: false);
      await _storage.write(key: _kBranding, value: jsonEncode(res));
      return res;
    } catch (_) {
      final raw = await _storage.read(key: _kBranding);
      if (raw == null) return null;
      try {
        return (jsonDecode(raw) as Map).cast<String, dynamic>();
      } catch (_) {
        return null;
      }
    }
  }

  Future<Map<String, dynamic>> login(String username, String password) async {
    // Gửi kèm MST: máy chủ từ chối nếu tài khoản không thuộc đúng công ty (không đăng nhập chéo công ty)
    final res = await _send('POST', '/api/v1/auth/login',
        body: {'username': username, 'password': password, if (tenantCode.isNotEmpty) 'tax_code': tenantCode},
        auth: false, retryNetwork: false);
    await _saveTokens(res);
    return res;
  }


  /// Khôi phục phiên khi mở app (refresh token lưu trong secure storage - Keychain/Keystore).
  Future<bool> restoreSession() async {
    await loadTenant();
    final rt = await _storage.read(key: _kRefresh);
    if (rt == null) return false;
    return _refresh();
  }

  Future<void> logout() async {
    try {
      if (_accessToken != null) {
        await _send('POST', '/api/v1/auth/logout', retryNetwork: false);
      }
    } catch (_) {
      // Đăng xuất cục bộ vẫn thực hiện kể cả khi mất mạng
    }
    _accessToken = null;
    await _storage.delete(key: _kRefresh);
  }

  Future<void> _saveTokens(Map<String, dynamic> res) async {
    _accessToken = res['access_token'] as String?;
    final rt = res['refresh_token'] as String?;
    if (rt != null) await _storage.write(key: _kRefresh, value: rt);
  }

  /// Single-flight: nhiều request cùng gặp 401 chỉ refresh một lần (refresh token xoay vòng).
  Future<bool> _refresh() async {
    if (_refreshing != null) return _refreshing!.future;
    final completer = Completer<bool>();
    _refreshing = completer;
    try {
      final rt = await _storage.read(key: _kRefresh);
      if (rt == null) {
        completer.complete(false);
      } else {
        final res = await _send('POST', '/api/v1/auth/refresh',
            body: {'refresh_token': rt}, auth: false, retryNetwork: true);
        await _saveTokens(res);
        completer.complete(true);
      }
    } on ApiException {
      _accessToken = null;
      await _storage.delete(key: _kRefresh);
      completer.complete(false);
    } catch (e) {
      // Lỗi mạng: giữ refresh token để thử lại sau
      completer.completeError(e);
    } finally {
      _refreshing = null;
    }
    return completer.future;
  }

  // ---------------- http ----------------

  Future<Map<String, dynamic>> get(String path, {Map<String, String>? query}) =>
      request('GET', path, query: query);

  Future<Map<String, dynamic>> post(String path, {Object? body, String? idempotencyKey}) =>
      request('POST', path, body: body ?? const {}, idempotencyKey: idempotencyKey);

  Future<Map<String, dynamic>> patch(String path, {Object? body}) => request('PATCH', path, body: body);

  Future<Map<String, dynamic>> delete(String path) => request('DELETE', path);

  /// Upload ảnh / PDF (multipart, field "file") -> {"id", "url", ...}. Tự refresh token khi 401.
  Future<Map<String, dynamic>> uploadFile(String filePath) => multipart('/api/v1/attachments', filePath: filePath);

  /// Gửi form multipart (tệp + các trường chữ), tự refresh token khi 401.
  Future<Map<String, dynamic>> multipart(String path,
      {String? filePath, Map<String, String> fields = const {}, Duration timeout = const Duration(seconds: 60)}) async {
    Future<Map<String, dynamic>> send() async {
      final uri = Uri.parse('$_base$path');
      var attempt = 0;
      while (true) {
        attempt++;
        try {
          final req = http.MultipartRequest('POST', uri)
            ..headers['Accept'] = 'application/json'
            ..fields.addAll(fields);
          if (filePath != null) req.files.add(await http.MultipartFile.fromPath('file', filePath));
          if (_accessToken != null) req.headers['Authorization'] = 'Bearer $_accessToken';
          final streamed = await _http.send(req).timeout(timeout);
          return _decode(await http.Response.fromStream(streamed));
        } on SocketException catch (e) {
          if (attempt >= AppConfig.maxNetworkRetries) throw NetworkException(e);
        } on TimeoutException catch (e) {
          if (attempt >= AppConfig.maxNetworkRetries) throw NetworkException(e);
        } on http.ClientException catch (e) {
          if (attempt >= AppConfig.maxNetworkRetries) throw NetworkException(e);
        }
        await Future<void>.delayed(Duration(milliseconds: 800 * attempt));
      }
    }

    try {
      return await send();
    } on ApiException catch (e) {
      if (!e.isUnauthorized) rethrow;
      if (!await _refresh()) {
        onSessionExpired?.call();
        rethrow;
      }
      return send();
    }
  }

  /// URL tuyệt đối + header để hiển thị ảnh có xác thực (Image.network).
  String absoluteUrl(String path) =>
      path.startsWith('/t/') ? '$serverBase$path' : '$_base$path';
  Map<String, String> get authHeaders => {if (_accessToken != null) 'Authorization': 'Bearer $_accessToken'};

  /// Request có xác thực; tự refresh khi access token hết hạn rồi gửi lại một lần.
  Future<Map<String, dynamic>> request(String method, String path,
      {Object? body, Map<String, String>? query, String? idempotencyKey}) async {
    // Chỉ tự retry khi mất mạng nếu request an toàn để gửi lại (GET hoặc có Idempotency-Key)
    final canRetry = method == 'GET' || idempotencyKey != null;
    try {
      return await _send(method, path,
          body: body, query: query, idempotencyKey: idempotencyKey, retryNetwork: canRetry);
    } on ApiException catch (e) {
      if (!e.isUnauthorized || e.code == 'INVALID_CREDENTIALS') rethrow;
      final ok = await _refresh();
      if (!ok) {
        onSessionExpired?.call();
        rethrow;
      }
      return _send(method, path, body: body, query: query, idempotencyKey: idempotencyKey, retryNetwork: canRetry);
    }
  }

  Future<Map<String, dynamic>> _send(String method, String path,
      {Object? body,
      Map<String, String>? query,
      String? idempotencyKey,
      bool auth = true,
      bool retryNetwork = false}) async {
    final uri = Uri.parse('$_base$path').replace(queryParameters: query);
    final headers = <String, String>{
      'Accept': 'application/json',
      if (body != null) 'Content-Type': 'application/json; charset=utf-8',
      if (auth && _accessToken != null) 'Authorization': 'Bearer $_accessToken',
      if (idempotencyKey != null) 'Idempotency-Key': idempotencyKey,
    };
    final encoded = body == null ? null : jsonEncode(body);

    var attempt = 0;
    while (true) {
      attempt++;
      try {
        final req = http.Request(method, uri)..headers.addAll(headers);
        if (encoded != null) req.body = encoded;
        final streamed = await _http.send(req).timeout(AppConfig.requestTimeout);
        final res = await http.Response.fromStream(streamed);
        return _decode(res);
      } on ApiException catch (e) {
        // Yêu cầu cùng key đang xử lý ở server: chờ rồi hỏi lại để nhận kết quả cũ
        if (e.code == 'REQUEST_IN_PROGRESS' && retryNetwork && attempt < AppConfig.maxNetworkRetries) {
          await Future<void>.delayed(Duration(milliseconds: 800 * attempt));
          continue;
        }
        rethrow;
      } on SocketException catch (e) {
        if (!retryNetwork || attempt >= AppConfig.maxNetworkRetries) throw NetworkException(e);
      } on TimeoutException catch (e) {
        if (!retryNetwork || attempt >= AppConfig.maxNetworkRetries) throw NetworkException(e);
      } on http.ClientException catch (e) {
        if (!retryNetwork || attempt >= AppConfig.maxNetworkRetries) throw NetworkException(e);
      }
      await Future<void>.delayed(Duration(milliseconds: 600 * attempt * attempt));
    }
  }

  static String _httpMessage(int status) => switch (status) {
        401 => 'Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại',
        403 => 'Bạn không có quyền dùng chức năng này',
        404 => 'Không tìm thấy dữ liệu (có thể đã bị xóa)',
        413 => 'Tệp quá lớn (tối đa 10 MB)',
        429 => 'Thao tác quá nhanh, vui lòng chờ một chút rồi thử lại',
        502 || 503 || 504 => 'Máy chủ đang cập nhật hoặc bảo trì, vui lòng thử lại sau ít phút',
        _ => 'Máy chủ gặp sự cố, vui lòng thử lại sau',
      };

  Map<String, dynamic> _decode(http.Response res) {
    final text = utf8.decode(res.bodyBytes);
    Map<String, dynamic> data = const {};
    if (text.isNotEmpty) {
      try {
        final parsed = jsonDecode(text);
        if (parsed is Map<String, dynamic>) data = parsed;
      } on FormatException {
        // máy chủ trả trang HTML (đang khởi động lại, bảo trì): báo lỗi dễ hiểu bên dưới
      }
    }
    if (res.statusCode >= 200 && res.statusCode < 300) return data;
    final err = (data['error'] as Map<String, dynamic>?) ?? const {};
    throw ApiException(
      res.statusCode,
      (err['code'] as String?) ?? 'HTTP_${res.statusCode}',
      (err['message'] as String?) ?? _httpMessage(res.statusCode),
      fieldErrors: (err['field_errors'] as Map<String, dynamic>?) ?? const {},
      body: err,
    );
  }
}
