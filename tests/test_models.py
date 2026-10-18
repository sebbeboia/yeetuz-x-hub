from backend.models import ApSighting, DeviceKind, DeviceState, DeviceStatus


def test_devicestatus_defaults_and_roundtrip():
    s = DeviceStatus(kind=DeviceKind.FLIPPER, port=None, state=DeviceState.DISCONNECTED, firmware=None)
    assert s.kind is DeviceKind.FLIPPER and s.state is DeviceState.DISCONNECTED
    assert s.to_dict()["kind"] == "FLIPPER"  # enums serialize to .name

def test_apsighting_fields():
    ap = ApSighting(ssid="TestNet-C", bssid="aa:bb:cc:dd:ee:ff", channel=36, rssi=-42, enc="WPA2", clients=3)
    assert ap.channel == 36 and ap.rssi == -42
