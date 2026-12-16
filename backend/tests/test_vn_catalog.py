"""Danh mục hãng tàu / cảng / depot Việt Nam: nạp lại nhiều lần không trùng, không đè dữ liệu công ty."""


def test_vn_catalog_seed_idempotent(app, seeded):
    from tms.extensions import db
    from tms.models import Location, ShippingLine
    from tms.services import vn_catalog

    with app.app_context():
        n_sl, n_loc = vn_catalog.seed(db.session.connection())
        db.session.commit()
        # MSK, ONE đã có trong dữ liệu mẫu -> bỏ qua
        assert n_sl == len(vn_catalog.SHIPPING_LINES) - 2 and n_loc == len(vn_catalog.LOCATIONS)
        assert vn_catalog.seed(db.session.connection()) == (0, 0)
        msk = db.session.scalar(db.select(ShippingLine).where(ShippingLine.code == "MSK"))
        assert msk.name == "Maersk"
        tcit = db.session.scalar(db.select(Location).where(Location.code == "P-TCIT"))
        assert tcit.kind == "PORT" and tcit.lat is None and tcit.radius_m == 800
        codes = [c for c, *_ in vn_catalog.LOCATIONS]
        assert len(codes) == len(set(codes))
