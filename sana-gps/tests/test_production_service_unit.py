from pathlib import Path


def test_production_gps_service_uses_current_release_and_restricted_runtime():
    repository_root = Path(__file__).resolve().parents[2]
    unit = (repository_root / "deploy/systemd/sana-gps.service").read_text()

    assert "User=sana" in unit
    assert "Group=sana" in unit
    assert "WorkingDirectory=/opt/sana/current/sana-gps" in unit
    assert "EnvironmentFile=/etc/sana-gps.env" in unit
    assert "ExecStart=/opt/sana/current/sana-gps/.venv/bin/python -m app.main" in unit
    assert "NoNewPrivileges=true" in unit
    assert "ProtectSystem=strict" in unit
    assert "ProtectHome=true" in unit
    assert "PrivateTmp=true" in unit
    assert "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6" in unit


def test_production_gps_service_does_not_expose_a_tcp_or_udp_listener():
    repository_root = Path(__file__).resolve().parents[2]
    unit = (repository_root / "deploy/systemd/sana-gps.service").read_text()

    assert "ListenStream=" not in unit
    assert "ListenDatagram=" not in unit
    assert "Socket=" not in unit
