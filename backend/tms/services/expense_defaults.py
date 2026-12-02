"""Bộ loại chi phí chuyến mặc định cho mọi công ty (migration 0004 và dữ liệu mẫu dùng chung)."""

# (mã, tên, bắt buộc hóa đơn, nhóm báo cáo)
DEFAULTS = [
    ("NANG", "Phí nâng cont (Lo-lo nâng)", True, "LIFT_ON"),
    ("HA", "Phí hạ cont (Lo-lo hạ)", True, "LIFT_OFF"),
    ("CAUDUONG", "Phí cầu đường (BOT)", False, "TOLL"),
    ("DAU", "Dầu", False, "FUEL"),
    ("KHAC", "Chi phí khác", False, "OTHER"),
    ("KIEMHOA", "Phí kiểm hóa / soi chiếu", False, "INSPECT"),
    ("CATMANG", "Phí cắt máng", False, "PORT"),
    ("CATKEO", "Phí cắt kéo", False, "PORT"),
    ("LUUKHO", "Phí lưu kho", False, "STORAGE"),
    ("LUUBAI", "Phí lưu bãi", False, "STORAGE"),
    ("LUUCONT", "Phí lưu cont (DEM / DET)", False, "STORAGE"),
    ("CONG", "Phí ra vào cổng / bến bãi", False, "PORT"),
    ("HATANG", "Phí hạ tầng cảng", False, "PORT"),
    ("VESINH", "Phí vệ sinh cont", False, "CONTAINER"),
    ("SUACONT", "Phí sửa chữa cont", False, "CONTAINER"),
    ("BOCXEP", "Phí bốc xếp", False, "HANDLING"),
    ("CANXE", "Phí cân xe", False, "OTHER"),
    ("GUIXE", "Phí gửi xe / đậu xe", False, "PARKING"),
    ("CHIHO", "Chi hộ khách hàng", False, "REBILL"),
]
