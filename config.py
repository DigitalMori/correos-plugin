"""Plugin configuration read from the store ``extra_settings`` (SRP: parsing only, no I/O)."""

from dataclasses import dataclass
from urllib.parse import urlsplit
from typing import Any, Mapping

from app.core.security import decrypt_field, is_private_hostname

API_KEY_KEY = "correos_api_key"            # "api_key" in the name: stored encrypted
API_SECRET_KEY = "correos_api_secret"      # "secret" in the name: stored encrypted
ENVIRONMENT_KEY = "correos_environment"    # "sandbox" (default) or "production"
BASE_URL_KEY = "correos_api_base_url"      # optional override of the API host
CLIENT_CODE_KEY = "correos_client_code"
CONTRACT_NUMBER_KEY = "correos_contract_number"
PRODUCT_CODE_KEY = "correos_product_code"
SENDER_NAME_KEY = "correos_sender_name"
SENDER_ADDRESS_KEY = "correos_sender_address"
SENDER_POSTAL_CODE_KEY = "correos_sender_postal_code"
SENDER_CITY_KEY = "correos_sender_city"
SENDER_COUNTRY_KEY = "correos_sender_country"
SENDER_PHONE_KEY = "correos_sender_phone"
SENDER_EMAIL_KEY = "correos_sender_email"

SANDBOX = "sandbox"
PRODUCTION = "production"


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _https_url(value: Any) -> str:
    """The API host override, or "" when it is not an https URL to a public host.

    The client sends the Correos credentials to this address, so a login, a query string or a fragment in the URL and a local or private address
    (the server's own network, cloud metadata) are refused; the default Correos host is used instead.
    """
    url = _text(value).rstrip("/")
    if not url.lower().startswith("https://"):
        return ""
    try:
        parts = urlsplit(url)
        hostname, _port = parts.hostname, parts.port
    except ValueError:
        return ""
    if not hostname or parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        return ""
    return "" if is_private_hostname(hostname) else url


@dataclass(frozen=True)
class CorreosConfig:
    api_key: str = ""
    api_secret: str = ""
    environment: str = SANDBOX
    base_url: str = ""            # optional override; empty uses the host of the environment
    client_code: str = ""         # Correos customer code (codigo de cliente / etiquetador)
    contract_number: str = ""     # Correos contract number (numero de contrato)
    product_code: str = ""        # Correos product (service) labels are bought with
    sender_name: str = ""
    sender_address: str = ""
    sender_postal_code: str = ""
    sender_city: str = ""
    sender_country: str = "ES"
    sender_phone: str = ""
    sender_email: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.api_secret)

    @property
    def has_sender(self) -> bool:
        return bool(self.sender_name and self.sender_address and self.sender_postal_code
                    and self.sender_city and len(self.sender_country) == 2)

    @property
    def can_buy_labels(self) -> bool:
        return bool(self.configured and self.client_code and self.contract_number and self.product_code and self.has_sender)

    @classmethod
    def from_settings(cls, extra: Mapping[str, Any]) -> "CorreosConfig":
        environment = _text(extra.get(ENVIRONMENT_KEY)).lower()
        return cls(
            api_key=(decrypt_field(extra.get(API_KEY_KEY, "")) or "").strip(),
            api_secret=(decrypt_field(extra.get(API_SECRET_KEY, "")) or "").strip(),
            environment=PRODUCTION if environment == PRODUCTION else SANDBOX,
            base_url=_https_url(extra.get(BASE_URL_KEY)),
            client_code=_text(extra.get(CLIENT_CODE_KEY)),
            contract_number=_text(extra.get(CONTRACT_NUMBER_KEY)),
            product_code=_text(extra.get(PRODUCT_CODE_KEY)),
            sender_name=_text(extra.get(SENDER_NAME_KEY)),
            sender_address=_text(extra.get(SENDER_ADDRESS_KEY)),
            sender_postal_code=_text(extra.get(SENDER_POSTAL_CODE_KEY)),
            sender_city=_text(extra.get(SENDER_CITY_KEY)),
            sender_country=_text(extra.get(SENDER_COUNTRY_KEY)).upper() or "ES",
            sender_phone=_text(extra.get(SENDER_PHONE_KEY)),
            sender_email=_text(extra.get(SENDER_EMAIL_KEY)),
        )
