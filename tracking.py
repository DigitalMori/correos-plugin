"""Delivery status without webhooks: Correos has no push, so staff refresh a shipment on demand (SRP: no HTTP here)."""

import logging
from typing import Any, Callable, Dict, List, Optional

from app.plugins.correos.client import CorreosAPIError
from app.plugins.correos.errors import CorreosShipmentError, CorreosShipmentNotFoundError
from app.plugins.correos.models import CorreosShipmentORM
from app.plugins.correos.service import IOrderStatusChanger, IShipmentGateway, ShipmentService

logger = logging.getLogger(__name__)

_NEGATIVE = ("no entregado", "not delivered", "intento", "attempt", "undeliver")
_POSITIVE = ("entregado", "entregada", "delivered")


def latest_event(events: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The most recent tracking event (by its ``date`` when present, otherwise the last listed)."""
    if not events:
        return None
    dated = [e for e in events if e.get("date")]
    return max(dated, key=lambda e: str(e["date"])) if len(dated) == len(events) else events[-1]


def is_delivered(event: Optional[Dict[str, Any]]) -> bool:
    if not event:
        return False
    text = f"{event.get('description') or ''} {event.get('status') or ''}".lower()
    return any(p in text for p in _POSITIVE) and not any(n in text for n in _NEGATIVE)


class TrackingSync:
    def __init__(
        self,
        gateway: IShipmentGateway,
        service: ShipmentService,
        orders: Optional[IOrderStatusChanger] = None,
        order_status: Optional[Callable[[int], Optional[str]]] = None,
    ):
        self._gateway = gateway
        self._service = service
        self._orders = orders
        self._order_status = order_status

    def refresh(self, order_id: int) -> CorreosShipmentORM:
        """Pull the latest event of the order's shipment; a Delivered one completes a shipped order."""
        shipment = self._service.shipment_of(order_id)
        if shipment is None:
            raise CorreosShipmentNotFoundError("No shipment for this order.")
        if not shipment.tracking_number:
            raise CorreosShipmentError("This shipment has no tracking number yet.")
        try:
            event = latest_event(self._gateway.tracking_events(shipment.tracking_number))
        except CorreosAPIError as exc:
            raise CorreosShipmentError(str(exc)) from exc
        if event is None:
            return shipment
        delivered = is_delivered(event)
        self._service.apply_event(shipment, event, delivered)
        if delivered:
            self._complete(order_id)
        return shipment

    def _complete(self, order_id: int) -> None:
        if self._orders is None or (self._order_status and self._order_status(order_id) != "shipped"):
            return
        try:
            self._orders.update_status(order_id, "completed", None)
        except Exception:
            logger.warning("Order %s could not be completed after delivery.", order_id, exc_info=True)
