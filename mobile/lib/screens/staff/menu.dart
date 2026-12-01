import 'package:flutter/material.dart';

import '../../core/session.dart';
import '../../widgets/common.dart';
import 'catalog.dart';
import 'web_page.dart';

/// Toàn bộ chức năng của trang quản trị web, đúng menu và quyền của tài khoản (máy chủ trả về).
/// Danh mục khai báo dùng màn hình riêng của app; các chức năng khác mở trang web ngay trong app, đăng nhập sẵn.
class MenuTab extends StatefulWidget {
  const MenuTab({super.key});

  @override
  State<MenuTab> createState() => _MenuTabState();
}

const _icons = <String, IconData>{
  'dashboard': Icons.dashboard_outlined,
  'plan': Icons.event_note,
  'tasks': Icons.task_alt,
  'orders': Icons.inventory_2_outlined,
  'trips': Icons.local_shipping_outlined,
  'shifts': Icons.badge_outlined,
  'tracking': Icons.map_outlined,
  'duty': Icons.support_agent,
  'leaves': Icons.beach_access_outlined,
  'advances': Icons.request_quote_outlined,
  'expenses': Icons.receipt_outlined,
  'ledger': Icons.account_balance_outlined,
  'pay_items': Icons.thumbs_up_down_outlined,
  'hr_home': Icons.groups_outlined,
  'hr_employees': Icons.badge,
  'hr_timesheet': Icons.calendar_month,
  'hr_pay_items': Icons.thumbs_up_down,
  'hr_payroll': Icons.payments_outlined,
  'hr_insurance': Icons.health_and_safety_outlined,
  'attendances': Icons.fact_check_outlined,
  'periods': Icons.date_range,
  'reports': Icons.bar_chart,
  'reports2': Icons.insights,
  'res_index': Icons.list_alt,
  'settings': Icons.settings_outlined,
  'drivers': Icons.person_pin_outlined,
  'vehicles': Icons.fire_truck_outlined,
  'catalog': Icons.category_outlined,
  'pricing': Icons.sell_outlined,
  'imports': Icons.upload_file,
  'users': Icons.manage_accounts_outlined,
  'audit': Icons.history,
};

/// Chức năng cần gửi tệp từ máy: mở bằng trình duyệt (WebView không chọn được tệp).
const _browserOnly = {'imports'};

void openMenuItem(BuildContext context, Map<String, dynamic> it) {
  final key = it['key'] as String;
  final label = it['label'] as String;
  final path = it['path'] as String;
  if (key == 'res_index') {
    Navigator.push(context, MaterialPageRoute(builder: (_) => const CatalogIndexScreen()));
  } else if (_browserOnly.contains(key)) {
    openInBrowser(context, path);
  } else {
    Navigator.push(context, MaterialPageRoute(builder: (_) => WebPageScreen(title: label, path: path)));
  }
}

class _MenuTabState extends State<MenuTab> {
  List<Map<String, dynamic>>? _items;
  Object? _error;
  String _q = '';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    try {
      final r = await AppScope.read(context).api.get('/api/v1/me/menu');
      final items = ((r['items'] as List?) ?? const []).cast<Map<String, dynamic>>();
      if (mounted) setState(() {
        _items = items;
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  static const _groups = {
    'a': 'àáạảãâầấậẩẫăằắặẳẵ',
    'e': 'èéẹẻẽêềếệểễ',
    'i': 'ìíịỉĩ',
    'o': 'òóọỏõôồốộổỗơờớợởỡ',
    'u': 'ùúụủũưừứựửữ',
    'y': 'ỳýỵỷỹ',
    'd': 'đ',
  };

  /// Bỏ dấu để tìm "luong" ra "Lương".
  String _plain(String s) {
    var out = s.toLowerCase();
    _groups.forEach((base, marks) {
      for (final ch in marks.split('')) {
        out = out.replaceAll(ch, base);
      }
    });
    return out;
  }

  @override
  Widget build(BuildContext context) {
    final items = _items;
    if (items == null) {
      return _error != null ? ErrorRetry(error: _error!, onRetry: _load) : const Center(child: CircularProgressIndicator());
    }
    final q = _plain(_q.trim());
    final shown = q.isEmpty ? items : items.where((x) => _plain('${x['label']} ${x['section']}').contains(q)).toList();
    final children = <Widget>[
      Padding(
        padding: const EdgeInsets.fromLTRB(12, 12, 12, 4),
        child: TextField(
          decoration: const InputDecoration(
              prefixIcon: Icon(Icons.search), hintText: 'Tìm chức năng', border: OutlineInputBorder(), isDense: true),
          onChanged: (v) => setState(() => _q = v),
        ),
      ),
    ];
    String? section;
    for (final it in shown) {
      if (it['section'] != section) {
        section = it['section'] as String;
        children.add(Padding(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 4),
          child: Text(section.toUpperCase(),
              style: Theme.of(context).textTheme.labelMedium?.copyWith(color: Theme.of(context).colorScheme.primary)),
        ));
      }
      children.add(ListTile(
        leading: Icon(_icons[it['key']] ?? Icons.chevron_right),
        title: Text(it['label'] as String),
        trailing: _browserOnly.contains(it['key']) ? const Icon(Icons.open_in_new, size: 18) : null,
        onTap: () => openMenuItem(context, it),
      ));
    }
    if (shown.isEmpty) {
      children.add(const Padding(padding: EdgeInsets.all(32), child: Center(child: Text('Không có chức năng phù hợp'))));
    }
    children.add(const SizedBox(height: 24));
    return RefreshIndicator(onRefresh: _load, child: ListView(children: children));
  }
}
