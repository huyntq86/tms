import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/session.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _mst = TextEditingController();
  final _user = TextEditingController();
  final _pass = TextEditingController();
  bool _busy = false;
  bool _obscure = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    // Điền sẵn mã số thuế công ty đã dùng lần trước
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final api = AppScope.read(context).api;
      await api.loadTenant();
      if (mounted) setState(() => _mst.text = _mst.text.isEmpty ? api.tenantCode : _mst.text);
    });
  }

  Future<void> _changeServer() async {
    final api = AppScope.read(context).api;
    final ctl = TextEditingController(text: api.serverHost);
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Địa chỉ máy chủ'),
        content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('Tên miền công ty dùng để vào trang quản trị, ví dụ tms.congty.vn. Để trống = máy chủ mặc định.'),
          const SizedBox(height: 12),
          TextField(
            controller: ctl,
            autofocus: true,
            keyboardType: TextInputType.url,
            autocorrect: false,
            decoration: const InputDecoration(labelText: 'Máy chủ', prefixIcon: Icon(Icons.dns_outlined)),
          ),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Hủy')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Lưu')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await api.setServer(ctl.text);
      setState(() {
        _error = null;
        _mst.text = api.tenantCode;
      });
    } on ApiException catch (e) {
      setState(() => _error = e.message);
    }
  }

  @override
  void dispose() {
    _mst.dispose();
    _user.dispose();
    _pass.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_mst.text.trim().isEmpty || _user.text.trim().isEmpty || _pass.text.isEmpty) {
      setState(() => _error = 'Nhập mã số thuế công ty, tên đăng nhập và mật khẩu');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await AppScope.read(context).login(_user.text, _pass.text, taxCode: _mst.text);
      // Không giữ mật khẩu trong bộ nhớ sau khi đăng nhập
      _pass.clear();
    } on ApiException catch (e) {
      setState(() => _error = e.message);
    } on NetworkException catch (e) {
      setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final theme = Theme.of(context);
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 420),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Center(
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(20),
                      child: Image.asset('assets/icon/icon.png', width: 88, height: 88),
                    ),
                  ),
                  const SizedBox(height: 12),
                  Text('TMS', textAlign: TextAlign.center, style: theme.textTheme.headlineSmall),
                  Text('Điều độ · tài xế · tiền · nhân sự',
                      textAlign: TextAlign.center, style: theme.textTheme.bodyMedium),
                  const SizedBox(height: 28),
                  if (s.notice != null && _error == null)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 12),
                      child: Text(s.notice!, style: TextStyle(color: theme.colorScheme.tertiary)),
                    ),
                  TextField(
                    controller: _mst,
                    decoration: const InputDecoration(
                        labelText: 'Mã số thuế công ty',
                        helperText: 'Bắt buộc – tài khoản chỉ đăng nhập được vào đúng công ty của mình',
                        prefixIcon: Icon(Icons.business)),
                    keyboardType: TextInputType.number,
                    textInputAction: TextInputAction.next,
                    autocorrect: false,
                  ),
                  if (s.api.tenantName.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(top: 6, left: 4),
                      child: Text(s.api.tenantName, style: theme.textTheme.bodySmall),
                    ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _user,
                    decoration: const InputDecoration(labelText: 'Tên đăng nhập', prefixIcon: Icon(Icons.person)),
                    textInputAction: TextInputAction.next,
                    autocorrect: false,
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _pass,
                    obscureText: _obscure,
                    decoration: InputDecoration(
                      labelText: 'Mật khẩu',
                      prefixIcon: const Icon(Icons.lock),
                      suffixIcon: IconButton(
                        icon: Icon(_obscure ? Icons.visibility : Icons.visibility_off),
                        onPressed: () => setState(() => _obscure = !_obscure),
                      ),
                    ),
                    onSubmitted: (_) => _submit(),
                  ),
                  Align(
                    alignment: Alignment.centerLeft,
                    child: TextButton.icon(
                      onPressed: _busy ? null : _changeServer,
                      icon: const Icon(Icons.dns_outlined, size: 18),
                      label: Text('Máy chủ: ${s.api.serverHost} · Đổi'),
                    ),
                  ),
                  if (_error != null)
                    Padding(
                      padding: const EdgeInsets.only(top: 12),
                      child: Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
                    ),
                  const SizedBox(height: 20),
                  FilledButton(
                    onPressed: _busy ? null : _submit,
                    style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
                    child: _busy
                        ? const SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Text('Đăng nhập'),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
