class Option {
  Option(this.id, this.code, this.name, {this.unit});
  final int id;
  final String code;
  final String name;
  final String? unit;

  factory Option.fromJson(Map<String, dynamic> j) =>
      Option(j['id'] as int, j['code'] as String, j['name'] as String, unit: j['unit'] as String?);
}

class Vehicle {
  Vehicle(this.id, this.plate);
  final int id;
  final String plate;
  factory Vehicle.fromJson(Map<String, dynamic> j) => Vehicle(j['id'] as int, j['license_plate'] as String);
}

class Detail {
  Detail.fromJson(Map<String, dynamic> j)
      : id = j['id'] as int,
        workTypeId = j['work_type_id'] as int,
        areaId = j['area_id'] as int,
        workTypeName = j['work_type_name'] as String,
        areaName = j['area_name'] as String,
        unit = j['unit'] as String,
        quantity = j['quantity'] as int,
        unitPrice = j['unit_price'] as String?,
        amount = j['amount'] as String?,
        priceMissing = j['price_missing'] as bool? ?? false;

  final int id;
  final int workTypeId;
  final int areaId;
  final String workTypeName;
  final String areaName;
  final String unit;
  final int quantity;
  final String? unitPrice;
  final String? amount;
  final bool priceMissing;
}

class HistoryItem {
  HistoryItem.fromJson(Map<String, dynamic> j)
      : action = j['action'] as String,
        toStatus = j['to_status'] as String,
        reason = j['reason'] as String?,
        actor = j['actor'] as String?,
        at = j['created_at'] as String?;
  final String action;
  final String toStatus;
  final String? reason;
  final String? actor;
  final String? at;
}

class Attendance {
  Attendance.fromJson(Map<String, dynamic> j)
      : id = j['id'] as int,
        workDate = j['work_date'] as String,
        checkinAt = j['checkin_at'] as String?,
        status = j['status'] as String,
        version = j['version'] as int,
        defaultPlate = j['default_plate'] as String?,
        actualPlate = j['actual_plate'] as String,
        vehicleChanged = j['vehicle_changed'] as bool? ?? false,
        vehicleChangeReason = j['vehicle_change_reason'] as String?,
        returnReason = j['return_reason'] as String?,
        totalQuantity = j['total_quantity'] as int? ?? 0,
        totalAmount = j['total_amount'] as String? ?? '0',
        hasMissingPrice = j['has_missing_price'] as bool? ?? false,
        details = ((j['details'] as List?) ?? const [])
            .map((e) => Detail.fromJson(e as Map<String, dynamic>))
            .toList(),
        history = ((j['history'] as List?) ?? const [])
            .map((e) => HistoryItem.fromJson(e as Map<String, dynamic>))
            .toList();

  final int id;
  final String workDate;
  final String? checkinAt;
  final String status;
  final int version;
  final String? defaultPlate;
  final String actualPlate;
  final bool vehicleChanged;
  final String? vehicleChangeReason;
  final String? returnReason;
  final int totalQuantity;
  final String totalAmount;
  final bool hasMissingPrice;
  final List<Detail> details;
  final List<HistoryItem> history;

  bool get editable => status == 'DRAFT' || status == 'RETURNED';
}

class Payroll {
  Payroll.fromJson(Map<String, dynamic> j)
      : id = j['id'] as int,
        periodCode = j['period_code'] as String? ?? '',
        isFinal = j['is_final'] as bool? ?? false,
        workingDays = j['working_days'] as int? ?? 0,
        totalQuantity = j['total_quantity'] as int? ?? 0,
        workAmount = j['work_amount'] as String? ?? '0',
        adjustmentAmount = j['adjustment_amount'] as String? ?? '0',
        totalAmount = j['total_amount'] as String? ?? '0',
        details = ((j['details'] as List?) ?? const []).cast<Map<String, dynamic>>();

  final int id;
  final String periodCode;
  final bool isFinal;
  final int workingDays;
  final int totalQuantity;
  final String workAmount;
  final String adjustmentAmount;
  final String totalAmount;
  final List<Map<String, dynamic>> details;
}
