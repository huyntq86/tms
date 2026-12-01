import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/format.dart';
import '../../core/session.dart';
import '../../widgets/common.dart';
import 'common.dart';
import 'web_page.dart';

/// Thông tin tài khoản, công ty, phiếu lương của tôi, đăng xuất.
class MeTab extends StatelessWidget {
  const MeTab({super.key});

  Future<List<Map<String, dynamic>>> _payslips(AppSession s) async {
    try {
      return itemsOf(await s.api.get('/api/v1/me/payslips-all'));
    } catch (_) {
      return [];
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final web = '${s.api.serverBase}${s.api.tenantCode.isEmpty ? '' : '/t/${s.api.tenantCode}'}/admin';
    return ApiList(
      load: _payslips,
      empty: 'Chưa có phiếu lương',
      header: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(s.displayName, style: Theme.of(context).textTheme.titleLarge),
          Text('${s.roleLabel} · ${s.user?['username'] ?? ''}'),
          const SizedBox(height: 12),
          KeyValue('Công ty', s.companyName.isEmpty ? '—' : s.companyName),
          KeyValue('Mã số thuế', s.api.tenantCode.isEmpty ? '—' : s.api.tenantCode),
          KeyValue('Máy chủ', s.api.serverHost),
          const SizedBox(height: 8),
          Card(
            child: ListTile(
              leading: const Icon(Icons.open_in_browser),
              title: const Text('Trang quản trị web'),
              subtitle: Text('Mở bằng trình duyệt, đã đăng nhập sẵn\n$web'),
              isThreeLine: true,
              trailing: IconButton(
                tooltip: 'Chép địa chỉ',
                icon: const Icon(Icons.copy, size: 18),
                onPressed: () {
                  Clipboard.setData(ClipboardData(text: web));
                  showOk(context, 'Đã chép địa chỉ');
                },
              ),
              onTap: () => openInBrowser(context, '/admin'),
            ),
          ),
          Card(
            child: ListTile(
              leading: const Icon(Icons.password),
              title: const Text('Đổi mật khẩu'),
              trailing: const Icon(Icons.chevron_right),
              onTap: () => Navigator.push(context,
                  MaterialPageRoute(builder: (_) => const WebPageScreen(title: 'Đổi mật khẩu', path: '/admin/account/password'))),
            ),
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            onPressed: () => s.logout(),
            icon: const Icon(Icons.logout),
            label: const Text('Đăng xuất'),
          ),
          const SizedBox(height: 16),
          Text('Phiếu lương của tôi', style: Theme.of(context).textTheme.titleMedium),
        ]),
      ),
      itemBuilder: (ctx, p, _) => ListTile(
        leading: const Icon(Icons.receipt_long),
        title: Text('Kỳ ${p['period_code'] ?? p['period_id']}'),
        subtitle: Text('Tổng thu nhập ${formatVnd(p['gross'] as String?)} · ${p['is_final'] == true ? 'đã chốt' : 'tạm tính'}'),
        trailing: Text(formatVnd(p['net'] as String?), style: const TextStyle(fontWeight: FontWeight.w700)),
      ),
    );
  }
}
