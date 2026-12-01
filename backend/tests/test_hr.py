"""v0.3: bảo hiểm, thuế TNCN, lương nhân viên, phiếu lương, công việc, kế hoạch, cảnh báo HR."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from tms.common.timeutil import utcnow


@pytest.fixture
def ctx(app, seeded):
    with app.app_context():
        yield


def test_insurance_rates_caps_and_floor(ctx):
    from tms.services import hr_calc

    i = hr_calc.insurance(Decimal(20000000))
    assert i.emp == {"BHXH": 1600000, "BHYT": 300000, "BHTN": 200000}
    assert i.co == {"BHXH": 3400000, "TNLĐ": 100000, "BHYT": 600000, "BHTN": 200000, "KPCĐ": 400000}
    big = hr_calc.insurance(Decimal(60000000))
    assert big.salary == 50600000 and big.salary_bhtn == 60000000  # trần 20 x 2.530.000; BHTN 20 x lương vùng
    low = hr_calc.insurance(Decimal(4000000))
    assert low.salary == 5310000 and low.warnings
    assert hr_calc.insurance(Decimal(10000000), unpaid_days=Decimal(14)).emp_total == 0


def test_pit_brackets_2026(ctx):
    from tms.services import hr_calc

    assert hr_calc.pit_progressive(Decimal(10000000)) == 500000
    assert hr_calc.pit_progressive(Decimal(40000000)) == 500000 + 2000000 + 2000000
    r = hr_calc.pit(income=Decimal(30000000), exempt=0, insurance_deduct=Decimal(3150000), dependants=1,
                    method="PROGRESSIVE")
    assert r.deductions == 21700000 and r.taxable == 5150000 and r.tax == 257500
    f = hr_calc.pit(income=Decimal(5000000), exempt=0, insurance_deduct=0, dependants=0, method="FLAT")
    assert f.tax == 500000


def _period(api):
    today = date.today()
    r = api.post("ketoan", "/api/v1/payroll-periods", json={"year": today.year, "month": today.month})
    if r.status_code == 201:
        return r.get_json()["id"]
    rows = api.get("ketoan", "/api/v1/payroll-periods").get_json()["items"]
    return next(p["id"] for p in rows if p["year"] == today.year and p["month"] == today.month)


def test_employee_payroll_and_payslip(api):
    pid = _period(api)
    # thưởng NV001 – HR tạo, không tự duyệt, kế toán khác (chotky) duyệt
    e = {x["code"]: x for x in api.get("nhansu", "/api/v1/hr/employees").get_json()["items"]}
    assert "TX001" in e  # tài xế có hồ sơ nhân sự tự động
    it = api.post("nhansu", "/api/v1/hr/pay-items", json={"employee_id": e["NV001"]["id"], "period_id": pid,
                                                          "kind": "BONUS", "amount": 1000000, "reason": "KPI"})
    assert it.status_code == 201
    iid = it.get_json()["id"]
    assert api.post("chotky", f"/api/v1/hr/pay-items/{iid}/approve").status_code == 200
    # bảng công NV002: 22 công + 4 giờ làm thêm ngày thường
    r = api.client.put(f"/api/v1/hr/timesheets/{pid}/{e['NV002']['id']}", headers=api.h("nhansu"),
                       json={"work_days": 22, "ot_normal_hours": 4})
    assert r.status_code == 200, r.get_json()
    r = api.post("nhansu", f"/api/v1/hr/payroll/{pid}/calculate")
    assert r.status_code == 200 and r.get_json()["count"] == 2
    slips = {s["employee_code"]: s for s in api.get("nhansu", f"/api/v1/hr/payroll/{pid}").get_json()["items"]}
    s1 = slips["NV001"]
    # 30tr + ăn trưa 730k (không chịu thuế) + thưởng 1tr; BH trên 20tr = 2,1tr; giảm trừ 15,5 + 6,2tr
    assert Decimal(s1["gross"]) == 31730000 and Decimal(s1["employee_insurance"]) == 2100000
    assert Decimal(s1["taxable_income"]) == 7200000 and Decimal(s1["pit"]) == 360000
    assert Decimal(s1["net"]) == 31730000 - 2100000 - 360000
    assert Decimal(s1["employer_insurance"]) == 4700000
    s2 = slips["NV002"]
    hourly = Decimal(12000000) / 26 / 8
    base = (Decimal(12000000) * 22 / 26).quantize(Decimal("0.01"))
    ot = (hourly * 4 * Decimal("1.5")).quantize(Decimal(1))
    assert abs(Decimal(s2["gross"]) - (base + ot + 730000 + 300000)) < 1
    assert Decimal(s2["pit"]) == 0
    # phiếu lương: chính chủ (ketoan gắn NV001) xem được, người khác thì không
    mine = api.get("ketoan", "/api/v1/me/payslips-all").get_json()["items"]
    assert [m["employee_code"] for m in mine if m["kind"] == "EMPLOYEE"] == ["NV001"]
    assert api.get("ketoan", f"/api/v1/hr/payslips/{s1['id']}").status_code == 200
    assert api.get("dieudo", f"/api/v1/hr/payslips/{s1['id']}").status_code == 404
    detail = api.get("nhansu", f"/api/v1/hr/payslips/{s1['id']}").get_json()
    assert {ln["group"] for ln in detail["lines"]} >= {"BASE", "ALLOWANCE", "ITEM", "INSURANCE", "TAX", "EMPLOYER"}
    ins = api.get("nhansu", f"/api/v1/hr/reports/insurance/{pid}").get_json()["items"]
    assert any(r["code"] == "NV001" and Decimal(r["co_total"]) == 4700000 for r in ins)


def test_self_approve_forbidden_and_contract_overlap(api, app):
    pid = _period(api)
    e = {x["code"]: x for x in api.get("nhansu", "/api/v1/hr/employees").get_json()["items"]}
    it = api.post("ketoan", "/api/v1/hr/pay-items", json={"employee_id": e["NV002"]["id"], "period_id": pid,
                                                          "kind": "PENALTY", "amount": 100000, "reason": "đi muộn"})
    assert api.post("ketoan", f"/api/v1/hr/pay-items/{it.get_json()['id']}/approve").status_code == 403
    with app.app_context():
        from sqlalchemy import select

        from tms.common.errors import Conflict
        from tms.extensions import db
        from tms.models import User
        from tms.services import resources

        hr = db.session.scalar(select(User).where(User.username == "nhansu"))
        r = resources.get_resource("employee-contracts")
        with pytest.raises(Conflict):
            resources.create(r, hr, {"employee_id": e["NV001"]["id"], "kind": "FIXED",
                                     "start_date": date.today().isoformat(),
                                     "end_date": (date.today() + timedelta(days=365)).isoformat(),
                                     "base_salary": "35000000"})


def test_tasks_reminders_repeat_and_plan(api, app):
    due = (utcnow() + timedelta(minutes=30)).isoformat()
    r = api.post("nhansu", "/api/v1/tasks", json={"title": "Nộp tờ khai BHXH", "due_at": due, "repeat": "MONTHLY",
                                                  "remind_minutes": 60, "assignee_id": 1})
    assert r.status_code == 201, r.get_json()
    tid = r.get_json()["id"]
    # tài xế không được giao việc cho người khác
    assert api.post("taixe1", "/api/v1/tasks", json={"title": "x", "due_at": due, "assignee_id": 1}).status_code == 403
    with app.app_context():
        from tms.services import alerts_service

        alerts_service.run_all()
    owner = api.get("nhansu", "/api/v1/tasks?scope=created").get_json()["items"]
    assert owner[0]["id"] == tid
    r = api.post("nhansu", f"/api/v1/tasks/{tid}/status", json={"status": "DONE", "note": "đã nộp"})
    assert r.status_code == 200
    nxt = api.get("nhansu", "/api/v1/tasks?scope=created").get_json()["items"]
    assert len(nxt) == 1 and nxt[0]["id"] != tid and nxt[0]["repeat"] == "MONTHLY"
    plan = api.get("nhansu", "/api/v1/plan?days=60").get_json()
    kinds = {i["kind"] for d in plan["days"] for i in d["items"]} | {i["kind"] for i in plan["overdue"]}
    assert "Công việc" in kinds and "Hợp đồng" in kinds  # HĐ NV002 hết hạn 31/12


def test_hr_alerts_contract_and_dedup(api, app):
    with app.app_context():
        from sqlalchemy import select

        from tms.extensions import db
        from tms.models import EmployeeContract, Notification
        from tms.services import plan_service

        c = db.session.scalar(select(EmployeeContract).where(EmployeeContract.number == "HD002"))
        c.end_date = date.today() + timedelta(days=5)
        db.session.commit()
        n1 = plan_service.hr_alerts()
        db.session.commit()
        n2 = plan_service.hr_alerts()
        db.session.commit()
        assert n1 >= 1 and n2 == 0
        assert db.session.scalar(select(Notification).where(Notification.kind == "hr.contract_expiry"))


def test_web_pages_render(client, api):
    import re

    _period(api)
    api.post("nhansu", f"/api/v1/hr/payroll/{_period(api)}/calculate")

    for user in ("nhansu", "ketoan"):
        with client.session_transaction() as sess:
            sess.clear()
        page = client.get("/admin/login").get_data(as_text=True)
        token = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
        client.post("/admin/login", data={"_csrf": token, "username": user, "password": "Demo@123"})
        for url in ("/admin/plan", "/admin/tasks", "/admin/me/payslips", "/admin/hr", "/admin/hr/timesheet",
                    "/admin/hr/payroll", "/admin/hr/insurance", "/admin/hr/pit", "/admin/hr/pay-items",
                    "/admin/r/employees", "/admin/hr/employees/1", "/admin/r/employee-contracts",
                    "/admin/hr/payslips/1", "/admin/hr/payroll?export=xlsx", "/admin/hr/insurance?export=xlsx",
                    "/admin/r/employee-contracts?employee_id=1"):
            r = client.get(url)
            assert r.status_code == 200, (user, url, r.status_code)
