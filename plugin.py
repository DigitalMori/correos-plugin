from typing import Any, Dict, List, Optional

from fastapi import APIRouter

from app.core.i18n import N_
from app.core.plugins import BasePlugin
from app.repositories.settings import SettingsRepository
from app.plugins.correos import config as keys
from app.plugins.correos.client import CorreosClient
from app.plugins.correos.config import CorreosConfig
from app.plugins.correos.models import CorreosShipmentORM
from app.plugins.correos.pickup_points import pickup_points_near
from app.plugins.correos.repository import CorreosShipmentRepository
from app.plugins.correos.router import MANAGE_PERMISSION, router as correos_router

ORDER_PANEL_TEMPLATE = "correos/templates/order_label_overlay.jinja2"


class CorreosPlugin(BasePlugin):
    """Shipping labels, carrier tracking numbers and delivery updates through Correos (Spain)."""

    id = "correos"
    name = "Correos"
    version = "1.0.1"
    description = "Pre-register Correos shipments and print labels from the back office, with tracking and delivery status."
    author = "ZenShop Team"

    def get_models(self) -> List[Any]:
        return [CorreosShipmentORM]

    def get_api_router(self) -> Optional[APIRouter]:
        return correos_router

    def get_backoffice_overlays(self) -> List[Dict[str, str]]:
        return [{"template": ORDER_PANEL_TEMPLATE, "permission": MANAGE_PERMISSION}]

    def get_shipment_tracking(self, order_id: int, session: Any) -> Optional[Dict[str, str]]:
        """Carrier and tracking of the order's shipment, for the "order shipped" email."""
        shipment = CorreosShipmentRepository(session).for_order(order_id)
        if shipment is None or not shipment.tracking_number:
            return None
        return {
            "carrier_name": "CORREOS",
            "tracking_code": shipment.tracking_number,
            "tracking_url": shipment.tracking_url or "",
        }

    def get_pickup_points(self, country: str, postal_code: str, session: Any) -> List[Dict[str, Any]]:
        """Correos offices and CityPaq lockers near the address (none until the credentials are set)."""
        store = SettingsRepository(session).get_settings(1)
        config = CorreosConfig.from_settings(getattr(store, "extra_settings", None) or {})
        if not config.configured:
            return []
        return pickup_points_near(CorreosClient(config), country, postal_code)

    def get_extra_settings_schema(self) -> List[Dict[str, Any]]:
        def text(key: str, label: str, description: str, default: str = "") -> Dict[str, Any]:
            return {"key": key, "label": label, "type": "text", "default": default, "description": description}

        return [
            text(keys.API_KEY_KEY, N_("Correos API user"),
                 N_("Client ID (user) of your Correos Developer API credentials. Stored encrypted.")),
            text(keys.API_SECRET_KEY, N_("Correos API password"),
                 N_("Client secret (password) of the same credentials. Stored encrypted.")),
            text(keys.ENVIRONMENT_KEY, N_("Correos environment"),
                 N_("'sandbox' for testing or 'production' for real shipments. Any other value means sandbox."), keys.SANDBOX),
            text(keys.BASE_URL_KEY, N_("Correos API base URL"),
                 N_("Optional. HTTPS address of the Correos API when it differs from the default of the environment.")),
            text(keys.CLIENT_CODE_KEY, N_("Correos client code"),
                 N_("Your Correos customer code (codigo de cliente) from your contract.")),
            text(keys.CONTRACT_NUMBER_KEY, N_("Correos contract number"),
                 N_("The contract number (numero de contrato) shipments are billed to.")),
            text(keys.PRODUCT_CODE_KEY, N_("Correos product code"),
                 N_("Code of the Correos product (service) labels are bought with, as listed in your contract.")),
            text(keys.SENDER_NAME_KEY, N_("Sender: name"), N_("Name or company printed as the sender on labels.")),
            text(keys.SENDER_ADDRESS_KEY, N_("Sender: street and number"), N_("Street and house number parcels are sent from.")),
            text(keys.SENDER_POSTAL_CODE_KEY, N_("Sender: postal code"), N_("Postal code of the sender address.")),
            text(keys.SENDER_CITY_KEY, N_("Sender: city"), N_("City of the sender address.")),
            text(keys.SENDER_COUNTRY_KEY, N_("Sender: country"),
                 N_("Two-letter ISO country code of the sender address (e.g. ES)."), "ES"),
            text(keys.SENDER_PHONE_KEY, N_("Sender: phone"), N_("Optional. Contact phone of the sender.")),
            text(keys.SENDER_EMAIL_KEY, N_("Sender: email"), N_("Optional. Contact email of the sender.")),
        ]
