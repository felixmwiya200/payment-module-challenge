import pytest


@pytest.fixture
def sample_fbr_v1() -> dict:
    return {
        "fbr_number": "9999000123",
        "request_id": 100123,
        "bkg_confirmation_id": 200456,
        "cust_inst_id": 42,
        "equip_id": 1001,
        "res_usr_id": 7781,
        "user_cat": "EXTERNAL_ACADEMIC",
        "fbr_stage": "SLOT_ALLOCATED",
        "invoice_info": "REGULAR",
        "user_gstin": "",
        "rate_per_unit": "250.00",
        "usage_units": 4,
        "usage_amount": "1000.00",
        "additional_amount": "0.00",
        "other_amount": "0.00",
        "discount_amount": "0.00",
        "base_amount": "1000.00",
        "gst_type": "INTRASTATE",
        "cgst_rate": "9.00",
        "cgst_amount": "90.00",
        "sgst_rate": "9.00",
        "sgst_amount": "90.00",
        "igst_rate": "18.00",
        "igst_amount": "0.00",
        "gst_amount": "180.00",
        "tds_rate": "0.00",
        "tds_amount": "0.00",
        "total_payable": "1180.00",
    }
