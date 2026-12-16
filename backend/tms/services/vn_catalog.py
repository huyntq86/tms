"""Danh mục mẫu: hãng tàu container và cảng / depot / ICD đang hoạt động tại Việt Nam (cập nhật 12/2026).

Nạp tự động bằng migration 0013 và nạp lại được ở Danh mục (nút "Nạp danh mục Việt Nam"): chỉ THÊM mã / tên chưa có,
không sửa / xóa dữ liệu công ty đã nhập. Tọa độ để trống: bấm "Tìm tọa độ" (tra theo tên + địa chỉ trên bản đồ
OpenStreetMap) hoặc nhập tay rồi chỉnh bán kính cho đúng cổng bãi.

Địa chỉ ghi theo tên đơn vị hành chính quen dùng (trước sắp xếp 2025) để tài xế dễ nhận biết.

Nguồn: danh sách depot / inland hub của Maersk Việt Nam, Saigon Newport (Tân Cảng), Gemadept (ICD Phước Long),
ONE Việt Nam (Terminals & Facilities), Hiệp hội Cảng biển Việt Nam.
"""

from __future__ import annotations

# (mã, tên) – mã theo tên viết tắt / SCAC quen dùng trên booking, bill
SHIPPING_LINES: list[tuple[str, str]] = [
    # Hãng quốc tế
    ("MSC", "MSC – Mediterranean Shipping Company"),
    ("MSK", "Maersk"),
    ("CMA", "CMA CGM"),
    ("APL", "APL (CMA CGM)"),
    ("ANL", "ANL (CMA CGM)"),
    ("CNC", "CNC Line (CMA CGM)"),
    ("COSCO", "COSCO Shipping Lines"),
    ("OOCL", "OOCL"),
    ("HLC", "Hapag-Lloyd"),
    ("ONE", "Ocean Network Express (ONE)"),
    ("EMC", "Evergreen Line"),
    ("HMM", "HMM (Hyundai Merchant Marine)"),
    ("YML", "Yang Ming"),
    ("ZIM", "ZIM"),
    ("GSL", "Gold Star Line"),
    ("PIL", "PIL – Pacific International Lines"),
    ("WHL", "Wan Hai Lines"),
    ("RCL", "RCL – Regional Container Lines"),
    ("IAL", "Interasia Lines"),
    ("TSL", "T.S. Lines"),
    ("SITC", "SITC Container Lines"),
    ("KMTC", "KMTC – Korea Marine Transport"),
    ("SKR", "Sinokor Merchant Marine"),
    ("HAL", "Heung-A Line"),
    ("NSL", "Namsung Shipping"),
    ("CKL", "CK Line (Chun Kyung)"),
    ("PCL", "Pan Continental Shipping"),
    ("SML", "SM Line"),
    ("CUL", "China United Lines"),
    ("SLS", "Sea Lead Shipping"),
    ("SMD", "Samudera Shipping"),
    ("ESL", "Emirates Shipping Line"),
    # Hãng Việt Nam
    ("HAH", "Hải An (Vận tải & Xếp dỡ Hải An)"),
    ("GMD", "Gemadept"),
    ("TCS", "Tân Cảng Shipping"),
    ("VOSCO", "VOSCO – Vận tải biển Việt Nam"),
    ("VSICO", "VSICO"),
    ("VIETSUN", "Vietsun"),
    ("VINAFCO", "Vinafco"),
]

P, D = "PORT", "DEPOT"

# (mã, tên, loại, địa chỉ)
LOCATIONS: list[tuple[str, str, str, str]] = [
    # ---------------- Miền Nam: cảng
    ("P-CATLAI", "Cảng Tân Cảng – Cát Lái", P, "1295B Nguyễn Thị Định, P. Cát Lái, TP. Thủ Đức, TP.HCM"),
    ("P-TCHP", "Cảng Tân Cảng – Hiệp Phước (TCHP)", P, "KCN Hiệp Phước, xã Hiệp Phước, H. Nhà Bè, TP.HCM"),
    ("P-SPCT", "Cảng SPCT – Saigon Premier Container Terminal", P, "KCN Hiệp Phước, H. Nhà Bè, TP.HCM"),
    ("P-VICT", "Cảng VICT", P, "P. Tân Thuận Đông, Quận 7, TP.HCM"),
    ("P-SPITC", "Cảng SPITC (Phú Hữu)", P, "990 Nguyễn Duy Trinh, P. Phú Hữu, TP. Thủ Đức, TP.HCM"),
    ("P-TCIT", "Cảng TCIT – Tân Cảng Cái Mép International", P, "Cái Mép, P. Tân Phước, TX. Phú Mỹ (cụm cảng Cái Mép – Thị Vải)"),
    ("P-TCCT", "Cảng TCCT – Tân Cảng Cái Mép", P, "Cái Mép, P. Tân Phước, TX. Phú Mỹ (cụm cảng Cái Mép – Thị Vải)"),
    ("P-TCTT", "Cảng TCTT – Tân Cảng Cái Mép Thị Vải", P, "Cái Mép, P. Tân Phước, TX. Phú Mỹ (cụm cảng Cái Mép – Thị Vải)"),
    ("P-CMIT", "Cảng CMIT – Cai Mep International Terminal", P, "Cái Mép, P. Tân Phước, TX. Phú Mỹ (cụm cảng Cái Mép – Thị Vải)"),
    ("P-SSIT", "Cảng SSIT – SP-SSA International Terminal", P, "Cái Mép, P. Tân Phước, TX. Phú Mỹ (cụm cảng Cái Mép – Thị Vải)"),
    ("P-GML", "Cảng Gemalink", P, "Cái Mép, P. Tân Phước, TX. Phú Mỹ (cụm cảng Cái Mép – Thị Vải)"),
    ("P-SPPSA", "Cảng SP-PSA International Port", P, "Cái Mép, P. Tân Phước, TX. Phú Mỹ (cụm cảng Cái Mép – Thị Vải)"),
    ("P-BINHDUONG", "Cảng Bình Dương (ICD Bình Dương)", P, "Thôn Ngãi Thắng, xã Bình Thắng, Dĩ An, Bình Dương"),
    ("P-DONGNAI", "Cảng Đồng Nai (Long Bình Tân)", P, "1B-D3, KP Bình Dương, P. Long Bình Tân, Biên Hòa, Đồng Nai"),
    ("P-CANTHO", "Cảng Cần Thơ (Cái Cui)", P, "02 KV Phú Thắng, P. Tân Phú, Q. Cái Răng, Cần Thơ"),
    # ---------------- Miền Nam: depot / ICD
    ("D-PHUOCLONG1", "ICD Phước Long 1 (Gemadept)", D, "Km 7 Xa lộ Hà Nội, P. Phước Long A, TP. Thủ Đức, TP.HCM"),
    ("D-PHUOCLONG3", "ICD Phước Long 3 – Depot 622", D, "Km 7, P. Trường Thọ, TP. Thủ Đức, TP.HCM"),
    ("D-622B", "Depot 622B (Gemadept)", D, "Xa lộ Hà Nội, TP. Thủ Đức, TP.HCM"),
    ("D-BINHDUONG2", "Depot Bình Dương 2 (Gemadept)", D, "Dĩ An, Bình Dương"),
    ("D-TRANSIMEX", "ICD Transimex", D, "Ấp Bình Thọ, P. Trường Thọ, TP. Thủ Đức, TP.HCM"),
    ("D-TANAMEXCO", "ICD Tanamexco (ICD Tây Nam)", D, "Ấp Bình Thọ, P. Trường Thọ, TP. Thủ Đức, TP.HCM"),
    ("D-PHUCLONG", "ICD Phúc Long", D, "Ấp Bình Thọ, P. Trường Thọ, TP. Thủ Đức, TP.HCM"),
    ("D-SOTRANS", "ICD Sotrans", D, "TP. Thủ Đức, TP.HCM"),
    ("D-MYTHUY", "Depot Tân Cảng – Mỹ Thủy", D, "Đường K1, KCN Cát Lái, P. Cát Lái, TP. Thủ Đức, TP.HCM"),
    ("D-MYTHUY2", "Depot Tân Cảng – Mỹ Thủy 2", D, "P. Cát Lái, TP. Thủ Đức, TP.HCM"),
    ("D-SUOITIEN", "Depot Tân Cảng – Suối Tiên", D, "2 Hoàng Hữu Nam, P. Long Thạnh Mỹ, TP. Thủ Đức, TP.HCM"),
    ("D-TANVAN", "Depot Tân Cảng – Tân Vạn", D, "Khu vực Tân Vạn, Dĩ An, Bình Dương"),
    ("D-LONGBINH", "ICD Tân Cảng – Long Bình", D, "Số 10 Phan Đăng Lưu, KP 7, P. Long Bình, Biên Hòa, Đồng Nai"),
    ("D-NHONTRACH", "ICD Tân Cảng – Nhơn Trạch", D, "H. Nhơn Trạch, Đồng Nai"),
    ("D-SONGTHAN", "ICD Sóng Thần (Genuine Partner)", D, "7/20 đường ĐT743, Bình Đáng, Bình Hòa, Thuận An, Bình Dương"),
    ("D-SOLOG", "Depot Solog (Sóng Thần)", D, "Ngã tư 550, KCN Sóng Thần, Bình Dương"),
    ("D-RUBYCT", "Depot Ruby Chân Thật", D, "Số 9 đường 13, P. Linh Trung, TP. Thủ Đức, TP.HCM"),
    ("D-ECSBH", "Depot ECS Biên Hòa", D, "Đường 9, KCN Biên Hòa 1, Đồng Nai"),
    ("D-MOCBAI", "ICD Tân Cảng – Mộc Bài", D, "Khu kinh tế cửa khẩu Mộc Bài, Tây Ninh"),
    # ---------------- Miền Trung
    ("P-TIENSA", "Cảng Tiên Sa (Đà Nẵng)", P, "1 Yết Kiêu, P. Thọ Quang, Q. Sơn Trà, Đà Nẵng"),
    ("P-QUYNHON", "Cảng Quy Nhơn", P, "2 Phan Chu Trinh, Quy Nhơn, Bình Định"),
    ("D-GP-DANANG", "Depot Genuine Partner Đà Nẵng", D, "98 Yết Kiêu, P. Thọ Quang, Q. Sơn Trà, Đà Nẵng"),
    ("D-VICON-DN", "Depot Viconship Đà Nẵng", D, "Q. Sơn Trà, Đà Nẵng"),
    ("D-TC-DANANG", "Depot Tân Cảng Đà Nẵng", D, "Đà Nẵng"),
    # ---------------- Miền Bắc: cảng
    ("P-HICT", "Cảng TC-HICT (Lạch Huyện)", P, "Lạch Huyện, H. Cát Hải, Hải Phòng"),
    ("P-HHIT", "Cảng Lạch Huyện bến 3-4 (Cảng Hải Phòng)", P, "Lạch Huyện, H. Cát Hải, Hải Phòng"),
    ("P-TANVU", "Cảng Tân Vũ (Cảng Hải Phòng)", P, "KKT Đình Vũ – Cát Hải, P. Đông Hải 2, Q. Hải An, Hải Phòng"),
    ("P-DINHVU", "Cảng Đình Vũ", P, "KKT Đình Vũ – Cát Hải, P. Đông Hải 2, Q. Hải An, Hải Phòng"),
    ("P-NAMDINHVU", "Cảng Nam Đình Vũ", P, "KKT Đình Vũ – Cát Hải, Q. Hải An, Hải Phòng"),
    ("P-VIPGREEN", "Cảng VIP Greenport", P, "KKT Đình Vũ – Cát Hải, P. Đông Hải 2, Q. Hải An, Hải Phòng"),
    ("P-GREENPORT", "Cảng Green Port (Viconship)", P, "Q. Ngô Quyền, Hải Phòng"),
    ("P-HAIAN", "Cảng Hải An", P, "Đường Đình Vũ, P. Đông Hải 2, Q. Hải An, Hải Phòng"),
    ("P-TC128", "Cảng Tân Cảng 128", P, "Q. Hải An, Hải Phòng"),
    ("P-TC189", "Cảng Tân Cảng 189", P, "Q. Hải An, Hải Phòng"),
    ("P-CHUAVE", "Cảng Chùa Vẽ (Cảng Hải Phòng)", P, "P. Đông Hải 1, Q. Hải An, Hải Phòng"),
    ("P-CAILAN", "Cảng container Cái Lân (CICT)", P, "P. Bãi Cháy, TP. Hạ Long, Quảng Ninh"),
    # ---------------- Miền Bắc: depot / ICD
    ("D-TC-HP", "ICD Tân Cảng Hải Phòng", D, "KKT Đình Vũ – Cát Hải, Q. Hải An, Hải Phòng"),
    ("D-SITC-HP", "Depot SITC Đình Vũ", D, "KKT Đình Vũ – Cát Hải, P. Đông Hải 2, Q. Hải An, Hải Phòng"),
    ("D-MOTACHI", "Depot Motachi", D, "Km 9 Đình Vũ – Cát Bà, P. Đông Hải 2, Q. Hải An, Hải Phòng"),
    ("D-MATRAN", "Depot Matran", D, "KKT Đình Vũ – Cát Hải, P. Đông Hải 2, Q. Hải An, Hải Phòng"),
    ("D-CTPD", "Depot Chân Thật Phương Đông", D, "KKT Đình Vũ – Cát Hải, P. Đông Hải 2, Q. Hải An, Hải Phòng"),
    ("D-GFORTUNE", "Depot G-Fortune", D, "KKT Đình Vũ – Cát Hải, P. Đông Hải 2, Q. Hải An, Hải Phòng"),
    ("D-DVQB", "ICD Đình Vũ – Quảng Bình", D, "KCN Đình Vũ, Q. Hải An, Hải Phòng"),
    ("D-QUEVO", "ICD Tân Cảng – Quế Võ", D, "Quốc lộ 18, P. Châu Phong, TX. Quế Võ, Bắc Ninh"),
    ("D-TIENSON", "ICD Tiên Sơn", D, "KCN Tiên Sơn, TX. Từ Sơn, Bắc Ninh"),
    ("D-GIALAM", "ICD Gia Lâm (Gia Thụy)", D, "41 Quốc lộ 5, P. Gia Thụy, Q. Long Biên, Hà Nội"),
]


def seed(conn) -> tuple[int, int]:
    """Thêm hãng tàu / địa điểm chưa có (so theo mã và theo tên, không phân biệt hoa thường). Trả về (số hãng, số điểm)."""
    from sqlalchemy import text

    now = "now()"
    have_sl = {r[0].upper() for r in conn.execute(text("SELECT code FROM shipping_lines"))}
    have_sl_names = {r[0].lower() for r in conn.execute(text("SELECT name FROM shipping_lines"))}
    n_sl = 0
    for code, name in SHIPPING_LINES:
        if code.upper() in have_sl or name.lower() in have_sl_names:
            continue
        conn.execute(text(f"INSERT INTO shipping_lines (code, name, active, created_at, updated_at) "
                          f"VALUES (:c, :n, true, {now}, {now})"), {"c": code, "n": name})
        n_sl += 1
    have_loc = {r[0].upper() for r in conn.execute(text("SELECT code FROM locations"))}
    have_loc_names = {r[0].lower() for r in conn.execute(text("SELECT name FROM locations"))}
    n_loc = 0
    for code, name, kind, addr in LOCATIONS:
        if code.upper() in have_loc or name.lower() in have_loc_names:
            continue
        conn.execute(text(f"INSERT INTO locations (code, name, kind, address, radius_m, allow_checkin, active, "
                          f"created_at, updated_at) VALUES (:c, :n, :k, :a, :r, false, true, {now}, {now})"),
                     {"c": code, "n": name, "k": kind, "a": addr, "r": 800 if kind == P else 400})
        n_loc += 1
    return n_sl, n_loc
