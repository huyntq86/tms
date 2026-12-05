from datetime import date

from flask import Response, jsonify, request

from ...common.errors import Unprocessable
from ...common.rbac import P, api_auth, current_user
from ...services import report_service
from . import bp


@bp.get("/reports/attendance")
@api_auth(P.REPORT_VIEW)
def attendance_report():
    try:
        date_from = date.fromisoformat(request.args["date_from"])
        date_to = date.fromisoformat(request.args["date_to"])
    except (KeyError, ValueError) as exc:
        raise Unprocessable("Chọn khoảng ngày hợp lệ (từ ngày – đến ngày)") from exc

    def opt_int(name):
        return int(request.args[name]) if request.args.get(name) else None

    report = report_service.attendance_report(
        current_user(), date_from, date_to, group_by=request.args.get("group_by", "day"),
        driver_id=opt_int("driver_id"), area_id=opt_int("area_id"), work_type_id=opt_int("work_type_id"),
        statuses=request.args["status"].split(",") if request.args.get("status") else None,
    )
    if request.args.get("format") == "xlsx":
        return Response(
            report_service.report_to_xlsx(report),
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="bao_cao_cong_{date_from}_{date_to}.xlsx"'},
        )
    return jsonify(report)


@bp.post("/imports/<entity>")
@api_auth(P.IMPORT)
def import_catalog(entity):
    f = request.files.get("file")
    if f is None:
        raise Unprocessable("Thiếu file (multipart field 'file')")
    commit = request.args.get("commit") in ("1", "true")
    return jsonify(report_service.import_catalog(current_user(), entity, f.read(), commit))
