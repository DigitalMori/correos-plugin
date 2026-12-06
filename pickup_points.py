"""Correos offices and CityPaq lockers as the core's neutral pickup points (SRP: mapping only, the client does the I/O)."""

from typing import Any, Dict, List, Optional, Protocol

PROVIDER_ID = "correos"


class IOfficeSource(Protocol):
    def offices(self, country: str, postal_code: str, limit: int = 20) -> List[Dict[str, Any]]: ...


def to_pickup_point(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One locator result; entries without a code, or reported closed, are skipped."""
    code = raw.get("code") or raw.get("id")
    if code in (None, "") or raw.get("active") is False:
        return None
    address = raw.get("address")
    if isinstance(address, dict):
        address = " ".join(f"{address.get('street') or ''} {address.get('number') or ''}".split())
    return {
        "id": str(code),
        "carrier": "Correos",
        "name": str(raw.get("name") or ""),
        "address": str(address or ""),
        "city": str(raw.get("city") or ""),
        "postal_code": str(raw.get("postalCode") or ""),
        "distance_m": raw.get("distance"),
    }


def pickup_points_near(source: IOfficeSource, country: str, postal_code: str) -> List[Dict[str, Any]]:
    return [point for point in map(to_pickup_point, source.offices(country, postal_code)) if point]


def delivery_point(order: Any) -> Optional[Dict[str, str]]:
    """The office or locker the customer chose for ``order`` (a customer-facing order DTO), if any."""
    point = getattr(order, "pickup_point", None)
    if not isinstance(point, dict) or point.get("provider") != PROVIDER_ID or not point.get("id"):
        return None
    return {"code": str(point["id"])}
