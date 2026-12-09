import base64
import json
import re
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.plugins.correos.address import split_address
from app.plugins.correos.client import CorreosAPIError, CorreosClient, decode_label
from app.plugins.correos.config import CorreosConfig
from app.plugins.correos.errors import CorreosNotConfiguredError, CorreosShipmentError, CorreosShipmentNotFoundError
from app.plugins.correos.payload import shipment_payload
from app.plugins.correos.pickup_points import pickup_points_near
from app.plugins.correos.service import ShipmentService
from app.plugins.correos.tracking import TrackingSync, is_delivered, latest_event

PDF = b"%PDF-1.4 fake"
B64 = base64.b64encode(PDF).decode()
CONFIG = CorreosConfig(
    api_key="id", api_secret="sec", client_code="C1", contract_number="K9", product_code="S0133",
    sender_name="Tienda", sender_address="Calle Mayor 5", sender_postal_code="28001", sender_city="Madrid", sender_country="ES",
)
CREATED = {"shipmentCode": "SH1", "packages": [{"trackingNumber": "PQ123", "label": B64}]}


def _order(**kw):
    base = dict(id=5, order_number="ZS-5", status="processing", delivery_method="shipping", shipping_name="Ana Perez",
                shipping_address="Calle Sol 12, 3", shipping_city="Sevilla", shipping_postal_code="41001", shipping_country="es",
                shipping_phone="600", shipping_email="a@x.es", total_weight=1.5)
    base.update(kw)
    return SimpleNamespace(**base)


class FakeShipments:
    def __init__(self):
        self.rows = {}
    def for_order(self, oid): return self.rows.get(oid)
    def add(self, s): self.rows[s.order_id] = s; return s
    def delete(self, s): self.rows.pop(s.order_id, None)
    def commit(self): pass


class FakeOrders:
    def __init__(self): self.calls = []
    def update_status(self, oid, status, user=None): self.calls.append((oid, status))


class FakeGateway:
    def __init__(self, created=CREATED, events=None, fail=None):
        self.created, self.events, self.fail = created, events or [], fail
        self.sent, self.cancelled, self.fetched = [], [], []
    def create_shipment(self, body):
        if self.fail: raise CorreosAPIError(self.fail, 400)
        self.sent.append(body); return self.created
    def fetch_label(self, code): self.fetched.append(code); return PDF
    def cancel_shipment(self, code):
        if self.fail: raise CorreosAPIError(self.fail, 409)
        self.cancelled.append(code)
    def tracking_events(self, number):
        if self.fail: raise CorreosAPIError(self.fail, 500)
        return self.events


def _service(gateway=None, orders=None, order=None, config=CONFIG):
    shipments = FakeShipments()
    gateway = gateway or FakeGateway()
    return ShipmentService(gateway, config, shipments, lambda oid: order or _order(), orders=orders), shipments, gateway


def _http_client(handler, config=CONFIG):
    return CorreosClient(config, transport=httpx.MockTransport(handler))


# ---- config -----------------------------------------------------------------------

def test_config_parsing_defaults_and_flags():
    c = CorreosConfig.from_settings({"correos_client_code": " C1 ", "correos_environment": "Production", "correos_sender_country": "es"})
    assert (c.client_code, c.environment, c.sender_country) == ("C1", "production", "ES")
    assert not c.configured and not c.can_buy_labels
    assert CorreosConfig.from_settings({"correos_environment": "weird"}).environment == "sandbox"
    assert CorreosConfig.from_settings({}).sender_country == "ES"


def test_config_requires_everything_to_buy_labels():
    assert CONFIG.configured and CONFIG.can_buy_labels
    assert CorreosConfig(api_key="a", api_secret="b").configured
    assert not CorreosConfig(api_key="a", api_secret="b").can_buy_labels
    assert not CorreosConfig(**{**CONFIG.__dict__, "contract_number": ""}).can_buy_labels
    assert not CorreosConfig(**{**CONFIG.__dict__, "sender_city": ""}).can_buy_labels


def test_base_url_override_must_be_https():
    assert CorreosConfig.from_settings({"correos_api_base_url": "http://x.example"}).base_url == ""
    assert CorreosConfig.from_settings({"correos_api_base_url": "https://x.example/"}).base_url == "https://x.example"


# ---- payload ----------------------------------------------------------------------

@pytest.mark.parametrize("line,expected", [
    ("Calle Sol 12", ("Calle Sol", "12")), ("Via Roma 12/A", ("Via Roma", "12/A")), ("Plaza Mayor", ("Plaza Mayor", "")),
])
def test_split_address(line, expected):
    assert split_address(line) == expected


def test_payload_maps_order_sender_and_weight_in_grams():
    p = shipment_payload(_order(), CONFIG)
    assert p["productCode"] == "S0133" and p["customerCode"] == "C1" and p["contractNumber"] == "K9"
    assert p["packages"] == [{"weightGrams": 1500, "reference": "ZS-5"}]
    address = p["recipient"]["address"]
    assert (address["postalCode"], address["city"], address["country"]) == ("41001", "Sevilla", "ES")
    assert address["street"].startswith("Calle Sol")
    assert p["sender"]["address"]["street"] == "Calle Mayor" and p["sender"]["address"]["number"] == "5"
    assert "deliveryPoint" not in p


def test_payload_has_minimum_weight_and_targets_chosen_point():
    assert shipment_payload(_order(total_weight=0), CONFIG)["packages"][0]["weightGrams"] == 1
    point = {"provider": "correos", "id": "OF123"}
    assert shipment_payload(_order(pickup_point=point), CONFIG)["deliveryPoint"] == {"code": "OF123"}
    assert "deliveryPoint" not in shipment_payload(_order(pickup_point=dict(point, provider="sendcloud")), CONFIG)


# ---- service ----------------------------------------------------------------------

def test_create_label_stores_label_tracking_and_marks_shipped_once():
    orders = FakeOrders()
    service, shipments, gateway = _service(orders=orders)
    first = service.create_label(5)
    again = service.create_label(5)
    assert first is again and len(gateway.sent) == 1
    assert (first.shipment_code, first.tracking_number, first.label_pdf) == ("SH1", "PQ123", PDF)
    assert "PQ123" in first.tracking_url
    assert orders.calls == [(5, "shipped")]
    assert service.label_pdf(5) == PDF


def test_label_is_fetched_when_the_creation_answer_has_none():
    service, _, gateway = _service(FakeGateway(created={"shipmentCode": "SH2", "packages": [{"trackingNumber": "T"}]}))
    assert service.create_label(5).label_pdf == PDF and gateway.fetched == ["SH2"]


def test_create_label_validations():
    service, _, _ = _service(config=CorreosConfig(api_key="a", api_secret="b"))
    with pytest.raises(CorreosNotConfiguredError):
        service.create_label(5)
    service, _, _ = _service(order=_order(delivery_method="store_pickup"))
    with pytest.raises(CorreosShipmentError):
        service.create_label(5)
    service, _, _ = _service(order=_order(shipping_city=""))
    with pytest.raises(CorreosShipmentError, match="city"):
        service.create_label(5)


def test_api_errors_are_reported_without_storing_a_shipment():
    service, shipments, _ = _service(FakeGateway(fail="Invalid postal code"))
    with pytest.raises(CorreosShipmentError, match="Invalid postal code"):
        service.create_label(5)
    assert shipments.rows == {}
    service, shipments, _ = _service(FakeGateway(created={"packages": []}))
    with pytest.raises(CorreosShipmentError):
        service.create_label(5)
    assert shipments.rows == {}


def test_a_status_refusal_does_not_hide_the_label():
    class Refusing(FakeOrders):
        def update_status(self, *a, **k): raise RuntimeError("no")
    service, shipments, _ = _service(orders=Refusing())
    assert service.create_label(5).shipment_code == "SH1" and 5 in shipments.rows


def test_cancel_deletes_the_shipment_and_missing_ones_are_404():
    service, shipments, gateway = _service()
    with pytest.raises(CorreosShipmentNotFoundError):
        service.cancel(5)
    with pytest.raises(CorreosShipmentNotFoundError):
        service.label_pdf(5)
    service.create_label(5)
    service.cancel(5)
    assert gateway.cancelled == ["SH1"] and shipments.rows == {}


def test_a_refused_cancel_keeps_the_shipment():
    service, shipments, gateway = _service()
    service.create_label(5)
    gateway.fail = "Already collected"
    with pytest.raises(CorreosShipmentError, match="Already collected"):
        service.cancel(5)
    assert 5 in shipments.rows


# ---- client -----------------------------------------------------------------------

def _router(routes):
    def handler(request):
        if request.url.path.endswith("/oauth/token"):
            assert request.headers["Authorization"].startswith("Basic ")
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        assert request.headers["Authorization"] == "Bearer tok"
        for (method, suffix), answer in routes.items():
            if request.method == method and request.url.path.endswith(suffix):
                return answer(request) if callable(answer) else answer
        return httpx.Response(404, json={"message": "nope"})
    return handler


def test_client_creates_a_shipment_with_a_bearer_token_and_uses_the_sandbox_host():
    seen = {}
    def create(request):
        seen["url"], seen["body"] = str(request.url), json.loads(request.content)
        return httpx.Response(200, json=CREATED)
    c = _http_client(_router({("POST", "/preregistration/v1/shipments"): create}))
    assert c.create_shipment({"a": 1})["shipmentCode"] == "SH1"
    assert seen["url"].startswith("https://apidesa.correos.es/") and seen["body"] == {"a": 1}


def test_client_uses_production_host_and_override():
    prod = CorreosConfig(**{**CONFIG.__dict__, "environment": "production"})
    assert CorreosClient(prod).base_url.startswith("https://api1.correos.es")
    assert CorreosClient(CorreosConfig(**{**CONFIG.__dict__, "base_url": "https://proxy.example/c"})).base_url == "https://proxy.example/c"


def test_client_fetches_label_cancels_and_reads_tracking():
    c = _http_client(_router({
        ("GET", "/shipments/SH1/label"): httpx.Response(200, json={"label": B64}),
        ("DELETE", "/shipments/SH1"): httpx.Response(204),
        ("GET", "/tracking/v1/shipments/PQ1"): httpx.Response(200, json={"events": [{"description": "Admitido"}, "junk"]}),
    }))
    assert c.fetch_label("SH1") == PDF
    c.cancel_shipment("SH1")
    assert c.tracking_events("PQ1") == [{"description": "Admitido"}]


def test_error_messages_are_extracted_from_the_usual_shapes():
    for body, expected in [
        ({"errors": [{"message": "Bad CP"}]}, "Bad CP"), ({"message": "Denied"}, "Denied"),
        ({"error_description": "Bad credentials"}, "Bad credentials"), ({"error": {"message": "Deep"}}, "Deep"),
    ]:
        c = _http_client(_router({("POST", "/preregistration/v1/shipments"): httpx.Response(400, json=body)}))
        with pytest.raises(CorreosAPIError, match=expected) as err:
            c.create_shipment({})
        assert err.value.status_code == 400
    c = _http_client(_router({("POST", "/preregistration/v1/shipments"): httpx.Response(502, text="<html>")}))
    with pytest.raises(CorreosAPIError, match="502"):
        c.create_shipment({})


def test_token_failure_network_error_and_unconfigured_client():
    c = _http_client(lambda r: httpx.Response(401, json={"error_description": "Invalid client"}))
    with pytest.raises(CorreosAPIError, match="Invalid client"):
        c.create_shipment({})
    def boom(request): raise httpx.ConnectError("down")
    with pytest.raises(CorreosAPIError, match="Could not reach Correos"):
        _http_client(boom).create_shipment({})
    with pytest.raises(CorreosAPIError, match="not configured"):
        CorreosClient(CorreosConfig()).create_shipment({})


def test_token_is_requested_once_per_client():
    hits = []
    def handler(request):
        hits.append(request.url.path)
        if request.url.path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "t"})
        return httpx.Response(200, json={})
    c = _http_client(handler)
    c.cancel_shipment("A"); c.cancel_shipment("B")
    assert sum(p.endswith("/oauth/token") for p in hits) == 1


def test_labels_must_be_inline_pdfs():
    assert decode_label(B64) == PDF
    for bad in (None, "", "!!!", base64.b64encode(b"<html>").decode()):
        with pytest.raises(CorreosAPIError):
            decode_label(bad)


def test_path_segments_are_escaped():
    seen = []
    c = _http_client(lambda r: httpx.Response(200, json={"access_token": "t"}) if r.url.path.endswith("token") else (seen.append(r.url.raw_path.decode()) or httpx.Response(200, json={})))
    c.cancel_shipment("a/../b")
    assert "a%2F..%2Fb" in seen[0]


# ---- tracking ---------------------------------------------------------------------

def test_latest_event_and_delivery_detection():
    events = [{"date": "2026-01-02", "description": "En reparto"}, {"date": "2026-01-03", "description": "Entregado"}]
    assert latest_event(events)["description"] == "Entregado"
    assert latest_event([{"description": "a"}, {"description": "b"}])["description"] == "b"
    assert latest_event([]) is None
    assert is_delivered({"description": "Envío ENTREGADO"}) and is_delivered({"description": "Delivered"})
    assert not is_delivered({"description": "No entregado, ausente"}) and not is_delivered({"description": "En reparto"}) and not is_delivered(None)


def _sync(events, order_status="shipped", fail=None):
    orders = FakeOrders()
    gateway = FakeGateway(events=events)
    service, shipments, _ = _service(gateway, orders)
    service.create_label(5)
    orders.calls.clear()
    gateway.fail = fail
    return TrackingSync(gateway, service, orders=orders, order_status=lambda oid: order_status), shipments, orders


def test_refresh_stores_status_and_delivery_completes_a_shipped_order():
    sync, shipments, orders = _sync([{"code": "H1", "description": "Entregado", "date": "2026-02-01"}])
    shipment = sync.refresh(5)
    assert (shipment.status_code, shipment.status_message, shipment.delivered) == ("H1", "Entregado", 1)
    assert orders.calls == [(5, "completed")]


def test_in_transit_or_non_shipped_orders_are_not_completed():
    sync, shipments, orders = _sync([{"description": "En reparto"}])
    assert sync.refresh(5).status_message == "En reparto" and orders.calls == []
    sync, _, orders = _sync([{"description": "Entregado"}], order_status="cancelled")
    sync.refresh(5)
    assert orders.calls == []


def test_refresh_errors():
    sync, _, _ = _sync([], fail="Boom")
    with pytest.raises(CorreosShipmentError, match="Boom"):
        sync.refresh(5)
    sync, _, _ = _sync([])
    assert sync.refresh(5).status_message == "Pre-registered"
    with pytest.raises(CorreosShipmentNotFoundError):
        TrackingSync(FakeGateway(), _service()[0]).refresh(5)


# ---- pickup points / plugin hooks ------------------------------------------------

def test_offices_are_mapped_to_neutral_points():
    class Source:
        def offices(self, country, postal_code, limit=20):
            return [{"code": "OF1", "name": "Oficina Centro", "address": {"street": "Gran Via", "number": "1"}, "city": "Madrid",
                     "postalCode": "28013", "distance": 300},
                    {"code": "CP2", "name": "CityPaq", "address": "Calle X 2", "city": "Madrid", "postalCode": "28001"},
                    {"code": "X", "active": False}, {"name": "no code"}]
    found = pickup_points_near(Source(), "ES", "28001")
    assert [p["id"] for p in found] == ["OF1", "CP2"]
    assert found[0] == {"id": "OF1", "carrier": "Correos", "name": "Oficina Centro", "address": "Gran Via 1", "city": "Madrid",
                        "postal_code": "28013", "distance_m": 300}
    assert found[1]["address"] == "Calle X 2"


def test_client_asks_the_locator():
    seen = {}
    def locator(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"offices": [{"code": "1"}, "bad"]})
    c = _http_client(_router({("GET", "/locator/v1/offices"): locator}))
    assert c.offices("es", "28001") == [{"code": "1"}]
    assert "country=ES" in seen["url"] and "postalCode=28001" in seen["url"]


def test_plugin_hooks_and_declarations():
    from app.core.plugin_contracts import ShipmentTrackingProvider
    from app.plugins.correos.plugin import CorreosPlugin
    plugin = CorreosPlugin()
    assert plugin.id == "correos" and plugin.version == "1.0.1" and plugin.author == "ZenShop Team"
    assert isinstance(plugin, ShipmentTrackingProvider)
    assert plugin.get_backoffice_overlays()[0]["permission"] == "orders:manage"
    assert plugin.get_models()[0].__tablename__ == "correos_shipments"
    keys = [s["key"] for s in plugin.get_extra_settings_schema()]
    assert all(k.startswith("correos_") for k in keys) and "correos_api_key" in keys and "correos_api_secret" in keys


def test_tracking_hook_reads_the_stored_shipment(monkeypatch):
    from app.plugins.correos import plugin as plugin_module
    from app.plugins.correos.models import CorreosShipmentORM
    row = CorreosShipmentORM(order_id=9, shipment_code="SHX", tracking_number="PQ9", tracking_url="https://t/x")
    rows = {9: row}
    monkeypatch.setattr(plugin_module, "CorreosShipmentRepository", lambda session: SimpleNamespace(for_order=rows.get))
    hook = plugin_module.CorreosPlugin().get_shipment_tracking
    assert hook(9, None) == {"carrier_name": "CORREOS", "tracking_code": "PQ9", "tracking_url": "https://t/x"}
    assert hook(10, None) is None
    row.tracking_number = None
    assert hook(9, None) is None


# ---- i18n -------------------------------------------------------------------------

@pytest.mark.parametrize("code", ["it", "de", "es", "fr"])
def test_every_visible_string_is_translated(code):
    root = Path(__file__).resolve().parent.parent
    found = set(re.findall(r'N_\("((?:[^"\\]|\\.)*)"\)', (root / "plugin.py").read_text(encoding="utf-8")))
    for name in ("service.py", "client.py", "tracking.py"):
        found |= set(re.findall(r'(?:Error|Violation)\(\s*"((?:[^"\\]|\\.)*)"[,)]', (root / name).read_text(encoding="utf-8")))
    found |= set(re.findall(r"_\('((?:[^'\\]|\\.)*)'\)", (root / "templates/order_label_overlay.jinja2").read_text(encoding="utf-8")))
    catalog = json.loads((root / "locales" / f"{code}.json").read_text(encoding="utf-8"))
    assert not sorted(s for s in found if s not in catalog)


@pytest.mark.parametrize("url", [
    "https://127.0.0.1", "https://localhost/x", "https://[::1]/x", "https://169.254.169.254/latest/meta-data",
    "https://10.0.0.5:8443", "https://db.internal", "https://user:pass@x.example", "https://x.example/?a=1",
    "https://x.example:notaport", "https://",
])
def test_base_url_override_refuses_local_private_and_credentialed_addresses(url):
    assert CorreosConfig.from_settings({"correos_api_base_url": url}).base_url == ""


def test_base_url_override_keeps_a_public_host_with_port_and_path():
    assert CorreosConfig.from_settings({"correos_api_base_url": "https://proxy.example:8443/c/"}).base_url == "https://proxy.example:8443/c"
