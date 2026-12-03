import 'package:flutter/material.dart';

import '../core/session.dart';
import '../screens/staff/web_page.dart';

/// Dải ảnh / tệp chứng từ (hóa đơn, EIR, biên nhận): bấm ảnh để phóng to, tệp PDF mở bằng trình duyệt.
class AttachmentStrip extends StatelessWidget {
  const AttachmentStrip(this.files, {super.key, this.size = 64});
  final List<dynamic> files;
  final double size;

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final items = files.cast<Map<String, dynamic>>();
    if (items.isEmpty) return const SizedBox.shrink();
    return Wrap(spacing: 8, runSpacing: 8, children: [
      for (var i = 0; i < items.length; i++)
        _thumb(context, s, items, i),
    ]);
  }

  Widget _thumb(BuildContext context, AppSession s, List<Map<String, dynamic>> items, int i) {
    final f = items[i];
    final isImage = '${f['mime']}'.startsWith('image/');
    final radius = BorderRadius.circular(8);
    if (!isImage) {
      return InkWell(
        borderRadius: radius,
        onTap: () => openInBrowser(context, '/admin/attachments/${f['id']}'),
        child: Container(
          width: size,
          height: size,
          decoration: BoxDecoration(color: const Color(0xFFF1E6E6), borderRadius: radius),
          alignment: Alignment.center,
          child: const Icon(Icons.picture_as_pdf, color: Color(0xFFB3261E)),
        ),
      );
    }
    return InkWell(
      borderRadius: radius,
      onTap: () => Navigator.push(
          context, MaterialPageRoute(builder: (_) => _Gallery(items: items.where((x) => '${x['mime']}'.startsWith('image/')).toList(), start: f))),
      child: ClipRRect(
        borderRadius: radius,
        child: Image.network(s.api.absoluteUrl('${f['url']}'),
            headers: s.api.authHeaders,
            width: size,
            height: size,
            fit: BoxFit.cover,
            errorBuilder: (_, __, ___) => Container(
                width: size, height: size, color: Colors.black12, child: const Icon(Icons.broken_image_outlined))),
      ),
    );
  }
}

class _Gallery extends StatelessWidget {
  const _Gallery({required this.items, required this.start});
  final List<Map<String, dynamic>> items;
  final Map<String, dynamic> start;

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context);
    final first = items.indexWhere((x) => x['id'] == start['id']);
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(backgroundColor: Colors.black, foregroundColor: Colors.white, title: const Text('Chứng từ')),
      body: PageView(
        controller: PageController(initialPage: first < 0 ? 0 : first),
        children: [
          for (final f in items)
            InteractiveViewer(
              maxScale: 5,
              child: Center(
                child: Image.network(s.api.absoluteUrl('${f['url']}'), headers: s.api.authHeaders, fit: BoxFit.contain),
              ),
            ),
        ],
      ),
    );
  }
}
