"""Buying labels and keeping shipments in step with Correos (orders are reached only through ports)."""

import logging
from typing import Any, Callable, Dict, List, Optional, Protocol

from app.plugins.correos.client import CorreosAPIError, decode_label
from app.plugins.correos.config import CorreosConfig
from app.plugins.correos.errors import CorreosNotConfiguredError, CorreosShipmentError, CorreosShipmentNotFoundError
from app.plugins.correos.models import CorreosShipmentORM
from app.plugins.correos.payload import missing_fields, shipment_payload
from app.plugins.correos.repository import CorreosShipmentRepository

logger = logging.getLogger(__name__)

TRACKING_URL = "https://www.correos.es/es/es/herramientas/localizador/envios/detalle?tracking-number={}"

__all__ = ["IOrderStatusChanger", "IShipmentGateway", "ShipmentService", "shipment_payload"]


class IOrderStatusChanger(Protocol):
    def update_status(self, order_id: int, new_status: str, current_user: Optional[Any] = None) -> Any: ...


class IShipmentGateway(Protocol):
    """What the services need from the carrier (the HTTP client satisfies it; tests pass fakes)."""

    def create_shipment(self, body: Dict[str, Any]) -> Dict[str, Any]: ...
    def fetch_label(self, shipment_code: str) -> bytes: ...
    def cancel_shipment(self, shipment_code: str) -> None: ...
    def tracking_events(self, tracking_number: str) -> List[Dict[str, Any]]: ...


def _first_package(data: Dict[str, Any]) -> Dict[str, Any]:
    packages = data.get("packages")
    return packages[0] if isinstance(packages, list) and packages and isinstance(packages[0], dict) else {}


class ShipmentService:
    def __init__(
        self,
        gateway: IShipmentGateway,
        config: CorreosConfig,
        shipments: CorreosShipmentRepository,
        order_reader: Callable[[int], Any],
        orders: Optional[IOrderStatusChanger] = None,
    ):
        self._gateway = gateway
        self._config = config
        self._shipments = shipments
        self._order_reader = order_reader
        self._orders = orders

    def shipment_of(self, order_id: int) -> Optional[CorreosShipmentORM]:
        return self._shipments.for_order(order_id)

    def create_label(self, order_id: int, current_user: Optional[Any] = None, mark_shipped: bool = True) -> CorreosShipmentORM:
        """Idempotent: an order that already has a shipment gets that shipment back."""
        if not self._config.can_buy_labels:
            raise CorreosNotConfiguredError("Set the Correos credentials, client code, contract, product and sender address in the plugin settings.")
        existing = self._shipments.for_order(order_id)
        if existing is not None:
            return existing
        order = self._order_reader(order_id)
        if getattr(order, "delivery_method", "shipping") != "shipping":
            raise CorreosShipmentError("Only orders shipped by courier can get a label.")
        payload = shipment_payload(order, self._config)
        missing = missing_fields(payload)
        if missing:
            raise CorreosShipmentError("The order is missing: " + ", ".join(missing) + ".")
        try:
            data = self._gateway.create_shipment(payload)
            code = data.get("shipmentCode") or data.get("code")
            if not code:
                raise CorreosShipmentError("Invalid response from Correos.")
            package = _first_package(data)
            label = package.get("label") or data.get("label")
            pdf = decode_label(label) if label else self._gateway.fetch_label(str(code))
        except CorreosAPIError as exc:
            raise CorreosShipmentError(str(exc)) from exc
        tracking = package.get("trackingNumber") or data.get("trackingNumber")
        shipment = self._shipments.add(CorreosShipmentORM(
            order_id=order_id, shipment_code=str(code), label_pdf=pdf,
            tracking_number=str(tracking) if tracking else None,
            tracking_url=TRACKING_URL.format(tracking) if tracking else None,
            status_message="Pre-registered", delivered=0,
        ))
        self._shipments.commit()
        if mark_shipped and self._orders is not None:
            self._mark_shipped(order, current_user)
        return shipment

    def _mark_shipped(self, order: Any, current_user: Optional[Any]) -> None:
        if getattr(order, "status", None) in ("pending", "processing"):
            try:
                self._orders.update_status(order.id, "shipped", current_user)
            except Exception:  # the label is bought and stored: a status refusal must not hide it
                logger.warning("Order %s could not be marked as shipped after its label was created.", order.id, exc_info=True)

    def label_pdf(self, order_id: int) -> bytes:
        shipment = self._shipments.for_order(order_id)
        if shipment is None or not shipment.label_pdf:
            raise CorreosShipmentNotFoundError("No label for this order.")
        return bytes(shipment.label_pdf)

    def cancel(self, order_id: int) -> None:
        shipment = self._shipments.for_order(order_id)
        if shipment is None:
            raise CorreosShipmentNotFoundError("No shipment for this order.")
        try:
            self._gateway.cancel_shipment(shipment.shipment_code)
        except CorreosAPIError as exc:
            raise CorreosShipmentError(str(exc)) from exc
        self._shipments.delete(shipment)
        self._shipments.commit()

    def apply_event(self, shipment: CorreosShipmentORM, event: Dict[str, Any], delivered: bool) -> CorreosShipmentORM:
        shipment.status_code = str(event.get("code") or "")[:40] or shipment.status_code
        shipment.status_message = str(event.get("description") or shipment.status_message or "")[:200] or None
        shipment.delivered = 1 if delivered else 0
        self._shipments.commit()
        return shipment
