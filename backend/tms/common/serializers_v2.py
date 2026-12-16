from ..models import (
    Advance,
    AdvStatus,
    Attachment,
    Container,
    DriverShift,
    Expense,
    ExpStatus,
    LedgerEntry,
    LegStatus,
    LegType,
    MgrStatus,
    Notification,
    Order,
    OrderKind,
    OrderStatus,
    PayItem,
    PayrollLine,
    ReqStatus,
    Settlement,
    SettlementRequest,
    ShiftStatus,
    Trip,
    TripEvent,
    TripLeg,
    TripStatus,
)
from .serializers import d, money
from .timeutil import to_local_iso


def _root() -> str:
    from flask import has_request_context, request

    return request.script_root if has_request_context() else ""


def attachment_out(a: Attachment) -> dict:
    return {"id": a.id, "filename": a.filename, "mime": a.mime, "size": a.size, "url": f"{_root()}/api/v1/attachments/{a.id}"}


def container_out(c: Container) -> dict:
    return {"id": c.id, "order_id": c.order_id, "container_no": c.container_no, "seal_no": c.seal_no,
            "size_type": c.size_type, "weight_kg": c.weight_kg, "status": c.status,
            "loc_a": c.loc_a.name if c.loc_a else None, "loc_b": c.loc_b.name if c.loc_b else None,
            "loc_c": c.loc_c.name if c.loc_c else None,
            "loc_a_id": c.loc_a_id, "loc_b_id": c.loc_b_id, "loc_c_id": c.loc_c_id, "note": c.note}


def order_out(o: Order, with_containers: bool = False) -> dict:
    out = {"id": o.id, "kind": o.kind, "kind_label": OrderKind.LABELS.get(o.kind), "ref_no": o.ref_no,
           "customer_id": o.customer_id, "customer": o.customer.name if o.customer else None,
           "shipping_line_id": o.shipping_line_id,
           "shipping_line": o.shipping_line.name if o.shipping_line else None, "vessel": o.vessel,
           "cutoff_si": to_local_iso(o.cutoff_si), "cutoff_cy": to_local_iso(o.cutoff_cy),
           "storage_deadline": d(o.storage_deadline), "empty_return_deadline": d(o.empty_return_deadline),
           "status": o.status, "status_label": OrderStatus.LABELS.get(o.status), "source": o.source,
           "note": o.note, "container_count": len(o.containers)}
    if with_containers:
        out["containers"] = [container_out(c) for c in o.containers]
    return out


def leg_out(lg: TripLeg) -> dict:
    from ..services import settings_service

    return {"photo_required": lg.leg_type in (settings_service.get("trip.photo_required_legs") or []),"id": lg.id, "seq": lg.seq, "leg_type": lg.leg_type, "label": LegType.LABELS.get(lg.leg_type),
            "location_id": lg.location_id, "location": lg.location.name if lg.location else None,
            "address": lg.location.address if lg.location else None,
            "lat": lg.location.lat if lg.location else None, "lng": lg.location.lng if lg.location else None,
            "status": lg.status, "status_label": LegStatus.LABELS.get(lg.status), "driver_id": lg.driver_id,
            "arrived_at": to_local_iso(lg.arrived_at), "done_at": to_local_iso(lg.done_at),
            "wait_minutes": lg.wait_minutes, "note": lg.note,
            "order_label": LegType.ORDER_LABELS.get(lg.leg_type), "order_no": lg.order_no, "order_pin": lg.order_pin,
            "order_expires_at": to_local_iso(lg.order_expires_at), "order_note": lg.order_note,
            "order_files": [attachment_out(a) for a in _leg_files(lg)] if lg.leg_type in LegType.ORDER_LABELS else []}


def _leg_files(lg: TripLeg) -> list[Attachment]:
    from ..services import attachment_service

    return attachment_service.list_for("LEG_ORDER", lg.id) if lg.id else []


def event_out(e: TripEvent, photos: list[Attachment] | None = None) -> dict:
    return {"id": e.id, "type": e.event_type, "leg_id": e.leg_id, "at": to_local_iso(e.at),
            "late_sync": e.late_sync, "lat": e.lat, "lng": e.lng, "mock_location": e.mock_location,
            "note": e.note, "data": e.data, "actor": e.actor.full_name if e.actor else None,
            "photos": [attachment_out(p) for p in photos or []]}


def trip_out(t: Trip, full: bool = False) -> dict:
    o = t.order
    out = {"id": t.id, "code": t.code, "status": t.status, "status_label": TripStatus.LABELS.get(t.status),
           "version": t.version, "order_id": o.id, "order_ref": o.ref_no, "order_kind": o.kind,
           "customer": o.customer.name if o.customer else None,
           "shipping_line": o.shipping_line.name if o.shipping_line else None,
           "cutoff_cy": to_local_iso(o.cutoff_cy),
           "containers": [{"id": c.id, "no": c.container_no, "seal": c.seal_no, "size": c.size_type}
                          for c in t.containers],
           "driver_id": t.driver_id, "driver": t.driver.full_name if t.driver else None,
           "vehicle_id": t.vehicle_id, "plate": t.vehicle.license_plate if t.vehicle else None,
           "trailer_id": t.trailer_id, "trailer": t.trailer.plate if t.trailer else None,
           "partner": t.partner.name if t.partner else None, "planned_start": to_local_iso(t.planned_start),
           "assigned_at": to_local_iso(t.assigned_at), "completed_at": to_local_iso(t.completed_at),
           "dispatch_note": t.dispatch_note, "reject_reason": t.reject_reason,
           "legs": [leg_out(lg) for lg in t.legs],
           "next_leg_id": next((lg.id for lg in t.legs if lg.status in (LegStatus.PENDING, LegStatus.ARRIVED)), None)}
    if full:
        out.update({
            "distance_km": t.distance_km, "pay_override": money(t.pay_override),
            "pay_override_reason": t.pay_override_reason, "revenue": money(t.revenue_amount),
            "partner_cost": money(t.partner_cost), "period_id": t.period_id,
            "pay_lines": [{"id": p.id, "driver_id": p.driver_id, "kind": p.kind, "description": p.description,
                           "quantity": p.quantity, "unit_price": money(p.unit_price), "amount": money(p.amount)}
                          for p in t.pay_lines],
            "pay_total": money(sum((p.amount for p in t.pay_lines), 0)),
        })
    return out


def shift_out(s: DriverShift) -> dict:
    return {"id": s.id, "driver_id": s.driver_id, "driver": s.driver.full_name if s.driver else None,
            "business_date": d(s.business_date), "status": s.status, "status_label": ShiftStatus.LABELS.get(s.status),
            "plate": s.vehicle.license_plate if s.vehicle else None, "trailer": s.trailer.plate if s.trailer else None,
            "vehicle_id": s.vehicle_id, "trailer_id": s.trailer_id,
            "checkin_at": to_local_iso(s.checkin_at), "checkout_at": to_local_iso(s.checkout_at),
            "checkin_in_zone": s.checkin_in_zone,
            "checkin_location": s.checkin_location.name if s.checkin_location else None,
            "odo_start": s.odo_start, "odo_end": s.odo_end, "km": s.km, "hours": s.hours,
            "review_reason": s.review_reason, "note": s.note}


def advance_out(a: Advance) -> dict:
    return {"id": a.id, "code": a.code, "driver_id": a.driver_id, "driver": a.driver.full_name, "purpose": a.purpose,
            "amount": money(a.amount), "trip_id": a.trip_id, "trip_code": a.trip.code if a.trip else None,
            "reason": a.reason, "status": a.status, "status_label": AdvStatus.LABELS.get(a.status),
            "approved_at": to_local_iso(a.approved_at), "decision_note": a.decision_note,
            "paid_at": to_local_iso(a.paid_at), "pay_method": a.pay_method, "created_at": to_local_iso(a.created_at)}


def expense_out(e: Expense, photos: list[Attachment] | None = None) -> dict:
    return {"id": e.id, "driver_id": e.driver_id, "driver": e.driver.full_name if e.driver else None,
            "trip_id": e.trip_id, "trip_code": e.trip.code if e.trip else None,
            "container_no": e.container.container_no if e.container else None,
            "category_id": e.category_id, "category": e.category.name, "spent_on": d(e.spent_on),
            "amount_before_vat": money(e.amount_before_vat), "vat_rate": money(e.vat_rate),
            "vat_amount": money(e.vat_amount), "total": money(e.total), "invoice_no": e.invoice_no,
            "invoice_date": d(e.invoice_date), "supplier_name": e.supplier_name,
            "supplier_tax_code": e.supplier_tax_code, "payment_source": e.payment_source, "status": e.status,
            "status_label": ExpStatus.LABELS.get(e.status), "note": e.note, "review_note": e.review_note,
            "settlement_id": e.settlement_id, "photos": [attachment_out(p) for p in photos or []],
            "has_invoice": e.has_invoice, "doc_label": e.doc_label, "mgr_status": e.mgr_status,
            "mgr_status_label": MgrStatus.LABELS.get(e.mgr_status) if e.mgr_status else None, "mgr_note": e.mgr_note,
            "request_id": e.request_id, "request_code": e.request.code if e.request else None}


def settlement_request_out(r: SettlementRequest, photos: list[Attachment] | None = None,
                           with_expenses: bool = True) -> dict:
    from ..services import attachment_service

    out = {"id": r.id, "code": r.code, "driver_id": r.driver_id, "driver": r.driver.full_name,
           "trip_id": r.trip_id, "trip_code": r.trip.code if r.trip else None, "container_nos": r.container_nos,
           "requested_total": money(r.requested_total), "declared_total": money(r.declared_total),
           "approved_total": money(r.approved_total), "difference": money(r.requested_total - r.declared_total),
           "invoice_total": money(sum((e.total for e in r.expenses if e.has_invoice and e.status != "REJECTED"), 0)),
           "no_invoice_total": money(sum((e.total for e in r.expenses if not e.has_invoice
                                          and e.status != "REJECTED"), 0)),
           "status": r.status, "status_label": ReqStatus.LABELS.get(r.status), "note": r.note,
           "review_note": r.review_note, "created_at": to_local_iso(r.created_at),
           "settlement_code": r.settlement.code if r.settlement else None,
           "photos": [attachment_out(p) for p in photos or []], "expense_count": len(r.expenses)}
    if with_expenses:
        out["expenses"] = [expense_out(e, attachment_service.list_for("EXPENSE", e.id)) for e in r.expenses]
    return out


def settlement_out(s: Settlement) -> dict:
    return {"id": s.id, "code": s.code, "driver_id": s.driver_id, "driver": s.driver.full_name,
            "settle_date": d(s.settle_date), "expense_total": money(s.expense_total),
            "balance_before": money(s.balance_before), "balance_after": money(s.balance_after),
            "resolution": s.resolution, "payroll_period_id": s.payroll_period_id, "note": s.note,
            "expense_ids": [e.id for e in s.expenses]}


def ledger_out(e: LedgerEntry) -> dict:
    return {"id": e.id, "date": d(e.entry_date), "kind": e.kind, "amount": money(e.amount),
            "description": e.description, "ref_type": e.ref_type, "ref_id": e.ref_id}


def pay_item_out(i: PayItem) -> dict:
    return {"id": i.id, "driver_id": i.driver_id, "driver": i.driver.full_name, "period_id": i.period_id,
            "kind": i.kind, "amount": money(i.amount), "reason": i.reason, "status": i.status,
            "taxable": i.taxable, "trip_id": i.trip_id}


def payroll_line_out(ln: PayrollLine) -> dict:
    return {"seq": ln.seq, "group": ln.group, "description": ln.description, "quantity": ln.quantity,
            "amount": money(ln.amount)}


def notification_out(n: Notification) -> dict:
    return {"id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "link": n.link,
            "read": n.read_at is not None, "created_at": to_local_iso(n.created_at)}
