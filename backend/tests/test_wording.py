from tms.common.wording import parse_money_text


def test_money_text_with_separators():
    cases = {"1.500.000": "1500000", "1,500,000": "1500000", "-250.000": "-250000", "12,5": "12.5",
             "350000": "350000", "1.500.000 đ": "1500000", "1500000.00": "1500000.00"}
    for raw, want in cases.items():
        assert parse_money_text(raw) == want, raw
