import 'package:flutter/material.dart';

/// Giao diện 2.0 – đồng bộ với web: phông Be Vietnam Pro, nền xám nhạt, thẻ trắng viền mảnh, nút bo 10.
class Ui {
  static const bg = Color(0xFFF5F6F8);
  static const ink = Color(0xFF101828);
  static const ink2 = Color(0xFF344054);
  static const muted = Color(0xFF667085);
  static const faint = Color(0xFF98A2B3);
  static const line = Color(0xFFE4E7EC);
  static const field = Color(0xFFD0D5DD);
  static const grayBg = Color(0xFFF2F4F7);
  static const ok = Color(0xFF067647), okBg = Color(0xFFECFDF3);
  static const warn = Color(0xFFB54708), warnBg = Color(0xFFFFFAEB);
  static const err = Color(0xFFB42318), errBg = Color(0xFFFEF3F2);
  static const info = Color(0xFF175CD3), infoBg = Color(0xFFEFF8FF);
}

ThemeData buildTheme(Color brand, Color accent) {
  final scheme = ColorScheme.fromSeed(seedColor: brand, primary: brand, secondary: accent, surface: Colors.white)
      .copyWith(surfaceContainerHighest: Ui.grayBg, outline: Ui.field, outlineVariant: Ui.line);
  final base = ThemeData(useMaterial3: true, colorScheme: scheme, fontFamily: 'BeVietnamPro');
  final r10 = RoundedRectangleBorder(borderRadius: BorderRadius.circular(10));
  return base.copyWith(
    scaffoldBackgroundColor: Ui.bg,
    textTheme: base.textTheme.apply(bodyColor: Ui.ink, displayColor: Ui.ink).copyWith(
          titleLarge: base.textTheme.titleLarge?.copyWith(fontWeight: FontWeight.w700, color: Ui.ink),
          titleMedium: base.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w600, color: Ui.ink),
        ),
    appBarTheme: const AppBarTheme(
      centerTitle: false,
      backgroundColor: Colors.white,
      foregroundColor: Ui.ink,
      surfaceTintColor: Colors.transparent,
      elevation: 0,
      scrolledUnderElevation: 0,
      shape: Border(bottom: BorderSide(color: Ui.line)),
      titleTextStyle: TextStyle(fontFamily: 'BeVietnamPro', fontSize: 18, fontWeight: FontWeight.w700, color: Ui.ink),
    ),
    cardTheme: CardThemeData(
      color: Colors.white,
      surfaceTintColor: Colors.transparent,
      elevation: 0,
      margin: const EdgeInsets.symmetric(vertical: 6),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14), side: const BorderSide(color: Ui.line)),
    ),
    dividerTheme: const DividerThemeData(color: Ui.line, space: 1),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: Colors.white,
      isDense: true,
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: const BorderSide(color: Ui.field)),
      enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: const BorderSide(color: Ui.field)),
      focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: BorderSide(color: brand, width: 1.6)),
      labelStyle: const TextStyle(color: Ui.muted),
      hintStyle: const TextStyle(color: Ui.faint),
    ),
    filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
            minimumSize: const Size(64, 48),
            shape: r10,
            textStyle: const TextStyle(fontFamily: 'BeVietnamPro', fontWeight: FontWeight.w600, fontSize: 15))),
    outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
            minimumSize: const Size(64, 48),
            shape: r10,
            foregroundColor: Ui.ink2,
            side: const BorderSide(color: Ui.field),
            textStyle: const TextStyle(fontFamily: 'BeVietnamPro', fontWeight: FontWeight.w600, fontSize: 15))),
    textButtonTheme: TextButtonThemeData(
        style: TextButton.styleFrom(textStyle: const TextStyle(fontFamily: 'BeVietnamPro', fontWeight: FontWeight.w600))),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: Colors.white,
      surfaceTintColor: Colors.transparent,
      indicatorColor: brand.withValues(alpha: .12),
      labelTextStyle: WidgetStateProperty.all(const TextStyle(fontFamily: 'BeVietnamPro', fontSize: 12, fontWeight: FontWeight.w600)),
    ),
    snackBarTheme: SnackBarThemeData(
      behavior: SnackBarBehavior.floating,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      backgroundColor: Ui.ink,
    ),
    listTileTheme: const ListTileThemeData(iconColor: Ui.muted),
    chipTheme: base.chipTheme.copyWith(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(999)), side: const BorderSide(color: Ui.line)),
  );
}

/// Nhãn trạng thái: chấm màu + chữ, màu theo nghĩa (chờ = vàng, đang chạy = xanh dương, xong = xanh lá, lỗi = đỏ).
class Pill extends StatelessWidget {
  const Pill(this.label, {super.key, this.tone = 'gray'});
  final String label;
  final String tone; // gray / warn / info / ok / err

  static (Color, Color) colors(String tone) => switch (tone) {
        'warn' => (Ui.warnBg, Ui.warn),
        'info' => (Ui.infoBg, Ui.info),
        'ok' => (Ui.okBg, Ui.ok),
        'err' => (Ui.errBg, Ui.err),
        _ => (Ui.grayBg, Ui.ink2),
      };

  static String toneOf(String status) => switch (status) {
        'SUBMITTED' || 'PENDING' || 'ASSIGNED' || 'REVIEWING' || 'NEEDS_REVIEW' || 'REQUESTED' => 'warn',
        'ACCEPTED' || 'IN_PROGRESS' || 'ARRIVED' => 'info',
        'APPROVED' || 'COMPLETED' || 'DONE' || 'PAID' || 'SETTLED' || 'OPEN' || 'LOCKED' => 'ok',
        'RETURNED' || 'REJECTED' => 'err',
        _ => 'gray',
      };

  @override
  Widget build(BuildContext context) {
    final (bg, fg) = colors(tone);
    return Container(
      padding: const EdgeInsets.fromLTRB(8, 3, 10, 3),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(999), border: Border.all(color: fg.withValues(alpha: .2))),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Container(width: 6, height: 6, decoration: BoxDecoration(color: fg, shape: BoxShape.circle)),
        const SizedBox(width: 6),
        Text(label, style: TextStyle(color: fg, fontWeight: FontWeight.w600, fontSize: 12)),
      ]),
    );
  }
}

/// Tiến độ chặng gọn: ●──●──○ + chặng đang / sắp làm.
class LegProgress extends StatelessWidget {
  const LegProgress(this.legs, {super.key});
  final List<Map<String, dynamic>> legs;

  @override
  Widget build(BuildContext context) {
    if (legs.isEmpty) return const SizedBox.shrink();
    Map<String, dynamic>? cur;
    for (final l in legs) {
      if (l['status'] == 'ARRIVED' || l['status'] == 'PENDING') {
        cur = l;
        break;
      }
    }
    Color dotColor(String s) => switch (s) {
          'DONE' => Ui.ok,
          'ARRIVED' => Ui.info,
          'SKIPPED' => Ui.line,
          _ => Colors.white,
        };
    final children = <Widget>[];
    for (var i = 0; i < legs.length; i++) {
      final s = legs[i]['status'] as String;
      if (i > 0) {
        children.add(Expanded(
            child: Container(height: 2, color: (s == 'DONE' || s == 'ARRIVED' || s == 'SKIPPED') ? Ui.ok : Ui.line)));
      }
      children.add(Container(
        width: 12,
        height: 12,
        decoration: BoxDecoration(
          color: dotColor(s),
          shape: BoxShape.circle,
          border: Border.all(color: s == 'PENDING' ? Ui.field : dotColor(s), width: 2),
        ),
      ));
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(children: children),
      const SizedBox(height: 6),
      Text(
        cur == null
            ? 'Đã xong ${legs.length} chặng'
            : '${cur['seq']}/${legs.length} · ${cur['label']}${cur['location'] != null ? ' · ${cur['location']}' : ''}',
        style: const TextStyle(fontSize: 13, color: Ui.ink2),
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
    ]);
  }
}
