"""Minimal Correos REST client (Preregistro de envios, tracking and office locator; OAuth2 client credentials).

Not verified against the live API: paths and field names follow the Correos developer documentation as
understood at the time of writing. They are all gathered in this module (and ``payload.py``) so a mismatch is a
one-place fix.
"""

import base64
import binascii
import logging
from typing import Any, Dict, List, Optional

import httpx

from app.plugins.correos.config import PRODUCTION, CorreosConfig

logger = logging.getLogger(__name__)

HOSTS = {
    PRODUCTION: "https://api1.correos.es/digital-services",
    "sandbox": "https://apidesa.correos.es/digital-services",
}
TOKEN_PATH = "/oauth/token"
SHIPMENTS_PATH = "/preregistration/v1/shipments"
TRACKING_PATH = "/tracking/v1/shipments"
OFFICES_PATH = "/locator/v1/offices"
TIMEOUT_SECONDS = 20.0
MAX_LABEL_BYTES = 10 * 1024 * 1024


class CorreosAPIError(Exception):
    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


def decode_label(value: Any) -> bytes:
    """The PDF bytes of a base64 label field (the API sends labels inline, never as a URL to follow)."""
    if not isinstance(value, str) or not value.strip():
        raise CorreosAPIError("Invalid response from Correos.")
    try:
        data = base64.b64decode(value, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise CorreosAPIError("Invalid response from Correos.") from exc
    if not data.startswith(b"%PDF") or len(data) > MAX_LABEL_BYTES:
        raise CorreosAPIError("Invalid response from Correos.")
    return data


class CorreosClient:
    def __init__(self, config: CorreosConfig, transport: Optional[httpx.BaseTransport] = None):
        self._config = config
        self._transport = transport
        self._token: Optional[str] = None

    @property
    def is_configured(self) -> bool:
        return self._config.configured

    @property
    def base_url(self) -> str:
        return self._config.base_url or HOSTS[self._config.environment]

    def _http(self) -> httpx.Client:
        return httpx.Client(timeout=TIMEOUT_SECONDS, transport=self._transport, headers={"Accept": "application/json"})

    @staticmethod
    def _error_message(response: httpx.Response) -> str:
        message = None
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            errors = body.get("errors")
            if isinstance(errors, list) and errors:
                first = errors[0]
                message = (first.get("message") or first.get("description") or first.get("detail")) if isinstance(first, dict) else str(first)
            if not message:
                message = body.get("message") or body.get("error_description") or body.get("description") or body.get("error")
                if isinstance(message, dict):
                    message = message.get("message") or message.get("description")
        return str(message or f"Correos answered {response.status_code}.")[:300]

    def _send(self, http: httpx.Client, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return http.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            logger.warning("Correos request failed: %s", exc.__class__.__name__)
            raise CorreosAPIError("Could not reach Correos.") from exc

    def _access_token(self, http: httpx.Client) -> str:
        if self._token:
            return self._token
        response = self._send(
            http, "POST", f"{self.base_url}{TOKEN_PATH}",
            auth=(self._config.api_key, self._config.api_secret), data={"grant_type": "client_credentials"},
        )
        if response.status_code >= 400:
            raise CorreosAPIError(self._error_message(response), response.status_code)
        try:
            token = response.json().get("access_token")
        except (ValueError, AttributeError):
            token = None
        if not token:
            raise CorreosAPIError("Invalid response from Correos.", response.status_code)
        self._token = str(token)
        return self._token

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        if not self.is_configured:
            raise CorreosAPIError("Correos is not configured.")
        with self._http() as http:
            headers = {"Authorization": f"Bearer {self._access_token(http)}"}
            response = self._send(http, method, f"{self.base_url}{path}", headers=headers, **kwargs)
        if response.status_code >= 400:
            raise CorreosAPIError(self._error_message(response), response.status_code)
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise CorreosAPIError("Invalid response from Correos.", response.status_code) from exc

    def create_shipment(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Pre-register a shipment; the answer carries its code, tracking number and the label."""
        found = self._request("POST", SHIPMENTS_PATH, json=body)
        return found if isinstance(found, dict) else {}

    def fetch_label(self, shipment_code: str) -> bytes:
        found = self._request("GET", f"{SHIPMENTS_PATH}/{_segment(shipment_code)}/label", params={"format": "PDF"})
        return decode_label(found.get("label") if isinstance(found, dict) else None)

    def cancel_shipment(self, shipment_code: str) -> None:
        self._request("DELETE", f"{SHIPMENTS_PATH}/{_segment(shipment_code)}")

    def tracking_events(self, tracking_number: str) -> List[Dict[str, Any]]:
        found = self._request("GET", f"{TRACKING_PATH}/{_segment(tracking_number)}")
        events = found.get("events") if isinstance(found, dict) else None
        return [e for e in events if isinstance(e, dict)] if isinstance(events, list) else []

    def offices(self, country: str, postal_code: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Correos offices and CityPaq lockers nearest to a postal code."""
        found = self._request("GET", OFFICES_PATH, params={"country": country.upper(), "postalCode": postal_code, "limit": limit})
        points = found.get("offices") if isinstance(found, dict) else found
        return [p for p in points if isinstance(p, dict)][:limit] if isinstance(points, list) else []


def _segment(value: str) -> str:
    from urllib.parse import quote
    return quote(str(value), safe="")
