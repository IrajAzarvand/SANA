from pathlib import Path


def test_deploy_passes_all_gps_provisioning_values_without_replacing_environment():
    repository_root = Path(__file__).resolve().parents[2]
    deploy_script = (repository_root / "scripts" / "deploy_sana.sh").read_text()
    provisioning = deploy_script.split(
        'echo "Provisioning restricted Production GPS credentials..."', 1
    )[1].split('[[ -d "$APP_ROOT/shared/media" ]]', 1)[0]

    for setting in (
        "--setenv=SANA_GPS_VALHALLA_OPERATIONAL_ENABLED=true",
        "--setenv=SANA_GPS_VALHALLA_SHADOW_ENABLED=false",
        "--setenv=SANA_GPS_VALHALLA_API_URL=http://127.0.0.1:8003",
        "--setenv=PYTHONDONTWRITEBYTECODE=1",
    ):
        assert setting in provisioning

    assert "--property=Environment=" not in provisioning
