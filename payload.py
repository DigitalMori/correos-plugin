"""The pre-registration body for an order (SRP: pure mapping, no I/O)."""

from typing import Any, Dict, List, Optional

from app.plugins.correos.address import split_address
from app.plugins.correos.config import CorreosConfig
from app.plugins.correos.pickup_points import delivery_point

MIN_WEIGHT_GRAMS = 1


def shipment_payload(order: Any, config: CorreosConfig) -> Dict[str, Any]:
    """Correos pre-registration request for ``order`` (a customer-facing order DTO)."""
    street, number = split_address(getattr(order, "shipping_address", "") or "")
    sender_street, sender_number = split_address(config.sender_address)
    grams = max(int(round(float(getattr(order, "total_weight", 0) or 0) * 1000)), MIN_WEIGHT_GRAMS)
    reference = str(getattr(order, "order_number", "") or "")
    payload: Dict[str, Any] = {
        "labelFormat": "PDF",
        "customerCode": config.client_code,
        "contractNumber": config.contract_number,
        "productCode": config.product_code,
        "reference": reference,
        "sender": {
            "name": config.sender_name,
            "address": {"street": sender_street, "number": sender_number, "postalCode": config.sender_postal_code,
                        "city": config.sender_city, "country": config.sender_country},
            "phone": config.sender_phone,
            "email": config.sender_email,
        },
        "recipient": {
            "name": getattr(order, "shipping_name", None) or "",
            "address": {"street": street, "number": number, "postalCode": getattr(order, "shipping_postal_code", None) or "",
                        "city": getattr(order, "shipping_city", None) or "",
                        "country": (getattr(order, "shipping_country", None) or "").upper()},
            "phone": getattr(order, "shipping_phone", None) or "",
            "email": getattr(order, "shipping_email", None) or "",
        },
        "packages": [{"weightGrams": grams, "reference": reference}],
    }
    point = delivery_point(order)
    if point:
        payload["deliveryPoint"] = point
    return payload


def missing_fields(payload: Dict[str, Any]) -> List[str]:
    recipient = payload.get("recipient") or {}
    address = recipient.get("address") or {}
    checks = (("name", recipient.get("name")), ("address", address.get("street")), ("city", address.get("city")),
              ("postal_code", address.get("postalCode")), ("country", address.get("country")))
    return [name for name, value in checks if not value]
