import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';
import 'package:webview_flutter/webview_flutter.dart';

import '../../core/session.dart';
import '../../widgets/common.dart';

/// Đường dẫn là file tải về (Excel, file chuyển khoản...): WebView không tải được, mở bằng trình duyệt.
bool isDownloadPath(String url) =>
    RegExp(r'([?&]export=|/export\b|bank-file|\.xlsx\b|\.csv\b|[?&]format=xlsx)').hasMatch(url);

/// Lấy vé đăng nhập một lần cho trang web [path] (dạng /admin/...).
Future<String> webTicketUrl(AppSession s, String path, {bool browser = false}) async {
  final r = await s.api.post('/api/v1/auth/web-ticket', body: {'next': path, 'browser': browser});
  return s.api.absoluteUrl(r['url'] as String);
}

/// Mở trang [path] bằng trình duyệt của máy (đã đăng nhập sẵn): tải file, tải lên tệp.
Future<void> openInBrowser(BuildContext context, String path) async {
  final s = AppScope.read(context);
  try {
    final url = await webTicketUrl(s, path, browser: true);
    final ok = await launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication);
    if (!ok && context.mounted) showError(context, Exception('Không mở được trình duyệt'));
  } catch (e) {
    if (context.mounted) showError(context, e);
  }
}

/// Trang quản trị web mở ngay trong app, đăng nhập sẵn bằng phiên của app (cùng quyền, cùng công ty).
class WebPageScreen extends StatefulWidget {
  const WebPageScreen({super.key, required this.title, required this.path});
  final String title;
  final String path;

  @override
  State<WebPageScreen> createState() => _WebPageScreenState();
}

class _WebPageScreenState extends State<WebPageScreen> {
  WebViewController? _c;
  Object? _error;
  int _progress = 0;
  bool _relogged = false;
  String _current = '';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _open(widget.path));
  }

  /// Đường dẫn /admin/... của trang đang xem (bỏ host và /t/<MST>).
  String _adminPath(String url) {
    final u = Uri.tryParse(url);
    if (u == null) return widget.path;
    final p = u.path;
    final i = p.indexOf('/admin');
    final q = u.hasQuery ? '?${u.query}' : '';
    return i < 0 ? widget.path : '${p.substring(i)}$q';
  }

  Future<void> _open(String path) async {
    final s = AppScope.read(context);
    setState(() => _error = null);
    try {
      final url = await webTicketUrl(s, path);
      final c = _c ??
          (WebViewController()
            ..setJavaScriptMode(JavaScriptMode.unrestricted)
            ..setNavigationDelegate(NavigationDelegate(
              onProgress: (p) {
                if (mounted) setState(() => _progress = p);
              },
              onPageStarted: (u) => _current = u,
              onPageFinished: (u) {
                _current = u;
                // Phiên web hết hạn (vé 60 giây, phiên bị thu hồi): đăng nhập lại một lần bằng phiên app
                if (Uri.tryParse(u)?.path.endsWith('/admin/login') == true && !_relogged) {
                  _relogged = true;
                  _open(widget.path);
                }
              },
              onNavigationRequest: (req) {
                if (isDownloadPath(req.url)) {
                  openInBrowser(context, _adminPath(req.url));
                  return NavigationDecision.prevent;
                }
                final host = Uri.tryParse(req.url)?.host ?? '';
                final own = Uri.tryParse(url)?.host ?? '';
                if (host.isNotEmpty && own.isNotEmpty && host != own && !req.url.contains('/admin')) {
                  launchUrl(Uri.parse(req.url), mode: LaunchMode.externalApplication);
                  return NavigationDecision.prevent;
                }
                return NavigationDecision.navigate;
              },
              onWebResourceError: (e) {
                if (e.isForMainFrame == true && mounted) setState(() => _error = Exception(e.description));
              },
            )));
      _c = c;
      await c.loadRequest(Uri.parse(url));
      if (mounted) setState(() {});
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  @override
  Widget build(BuildContext context) {
    final c = _c;
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) async {
        if (didPop) return;
        if (c != null && await c.canGoBack()) {
          await c.goBack();
        } else if (context.mounted) {
          Navigator.of(context).pop();
        }
      },
      child: Scaffold(
        appBar: AppBar(
          title: Text(widget.title),
          actions: [
            IconButton(tooltip: 'Tải lại', icon: const Icon(Icons.refresh), onPressed: () => c?.reload()),
            PopupMenuButton<String>(
              onSelected: (v) {
                if (v == 'browser') openInBrowser(context, _current.isEmpty ? widget.path : _adminPath(_current));
                if (v == 'home') _open(widget.path);
              },
              itemBuilder: (_) => const [
                PopupMenuItem(value: 'home', child: Text('Về đầu trang chức năng')),
                PopupMenuItem(value: 'browser', child: Text('Mở bằng trình duyệt (tải / gửi tệp)')),
              ],
            ),
          ],
          bottom: _progress > 0 && _progress < 100
              ? PreferredSize(
                  preferredSize: const Size.fromHeight(2), child: LinearProgressIndicator(value: _progress / 100))
              : null,
        ),
        body: _error != null
            ? ErrorRetry(error: _error!, onRetry: () => _open(widget.path))
            : c == null
                ? const Center(child: CircularProgressIndicator())
                : WebViewWidget(controller: c),
      ),
    );
  }
}
