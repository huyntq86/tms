from tms.services import doc_reader as dr

INVOICE_TEXT = """CÔNG TY CỔ PHẦN CẢNG CÁT LÁI
HÓA ĐƠN GIÁ TRỊ GIA TĂNG
Ngày 05 tháng 12 năm 2026
Ký hiệu: 1C26TCL   Số: 0001234
Đơn vị bán hàng: CÔNG TY CỔ PHẦN CẢNG CÁT LÁI
Mã số thuế: 0301234567
Đơn vị mua hàng: CÔNG TY TNHH LEWUTECH
Mã số thuế: 0315566166
Phí nâng container 40HC  1  550.000
Thuế suất GTGT: 8%
Tổng tiền thanh toán: 594.000
"""

XML = b"""<?xml version="1.0" encoding="UTF-8"?><HDon><DLHDon><TTChung><KHHDon>1C26TAA</KHHDon><SHDon>789</SHDon>
<NLap>2026-12-01</NLap></TTChung><NDHDon><NBan><Ten>Cong ty Cang ABC</Ten><MST>0309999999</MST></NBan>
<NMua><MST>0315566166</MST></NMua><TToan><THTTLTSuat><LTSuat><TSuat>10%</TSuat></LTSuat></THTTLTSuat>
<TgTTTBSo>1100000</TgTTTBSo></TToan></NDHDon></DLHDon></HDon>"""


def test_invoice_text(app):
    with app.test_request_context():
        app.config["TENANT_CODE"] = "0315566166"
        r = dr.read("invoice", text=INVOICE_TEXT)
    f = r["fields"]
    assert f["supplier_tax_code"] == "0301234567"  # bỏ qua MST của chính công ty (người mua)
    assert f["invoice_no"] == "1234" and f["invoice_date"] == "2026-12-05"
    assert f["total"] == 594000 and f["vat_rate"] == 8
    assert "CẢNG CÁT LÁI" in f["supplier_name"]


def test_invoice_text_without_accents(app):
    with app.test_request_context():
        r = dr.read("invoice", text="Tong tien thanh toan: 1.250.000\nNgay 3 thang 12 nam 2026\nMST: 0301234567")
    assert r["fields"]["total"] == 1250000 and r["fields"]["invoice_date"] == "2026-12-03"


def test_invoice_xml_and_qr(app):
    with app.test_request_context():
        r = dr.read("invoice", data=XML, filename="hd.xml")
        assert r["source"] == "xml"
        f = r["fields"]
        assert f["invoice_no"] == "789" and f["total"] == 1100000 and f["vat_rate"] == 10
        assert f["supplier_tax_code"] == "0309999999"
        q = dr.read("invoice", qr="0309999999|1C26TAA|789|2026-12-01|1100000")
        assert q["source"] == "qr" and q["fields"]["total"] == 1100000 and q["fields"]["invoice_no"] == "789"


def test_booking_text(app):
    text = """BOOKING CONFIRMATION
Booking No: HLCUSGN2612345
Vessel: MAERSK HANOI
Voyage: 612N
CY Cut-off: 10/12/2026 17:00
Equipment: 2 x 40HC, 1 x 20GP
Shipper: CONG TY MAY BINH DUONG
Container: MSKU1234565"""
    with app.test_request_context():
        r = dr.read("booking", text=text)
    f = r["fields"]
    assert f["ref_no"] == "HLCUSGN2612345" and f["kind"] == "EXPORT"
    assert f["cutoff"] == "2026-12-10T17:00"
    assert {"size_type": "40HC", "qty": 2} in f["containers"] and {"size_type": "20DC", "qty": 1} in f["containers"]


def test_api_doc_read(api):
    r = api.client.post("/api/v1/doc-read", data={"kind": "invoice", "text": INVOICE_TEXT},
                        headers=api.h("taixe1"))
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["fields"]["total"] == 594000
    r = api.client.post("/api/v1/doc-read", data={"kind": "invoice", "text": "xin chao"},
                        headers=api.h("taixe1"))
    assert r.status_code == 422


def test_ai_image(app, monkeypatch):
    import io
    import json

    sent = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=0):
        sent["body"] = json.loads(req.data)
        sent["key"] = req.headers.get("X-api-key")
        reply = {"content": [{"type": "text", "text": '```json\n{"invoice_no": "55", "total": "350000", '
                              '"supplier_tax_code": "0301234567", "vat_rate": 8, "confidence": {"total": "high"}}\n```'}]}
        return Resp(json.dumps(reply).encode())

    monkeypatch.setattr(dr.urllib.request, "urlopen", fake_urlopen)
    from tms.extensions import db
    from tms.services import settings_service

    with app.test_request_context():
        app.config["DOC_AI_API_KEY"] = "k-test"
        settings_service.set_value("doc.ai_enabled", False, None)
        db.session.commit()
        assert not dr.ai_enabled()  # có khóa nhưng công ty chưa bật
        settings_service.set_value("doc.ai_enabled", True, None)
        db.session.commit()
        try:
            r = dr.read("invoice", data=b"\xff\xd8fakejpeg", filename="hd.jpg", mime="image/jpeg")
        finally:
            app.config["DOC_AI_API_KEY"] = ""
    assert r["source"] == "ai" and r["fields"]["total"] == 350000 and r["fields"]["vat_rate"] == 8
    assert sent["key"] == "k-test" and sent["body"]["messages"][0]["content"][0]["type"] == "image"
