"""Browser E2E coverage for the device trip-report playback workflow.

Authentication and the panel are real. Only device/history API responses and map
tiles are isolated so the test is deterministic and never contacts Traccar or
a production map provider.
"""
from datetime import datetime, timedelta, timezone
import json
import os
import time
import unittest
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright


BASE_URL = os.environ.get("SANA_E2E_BASE_URL", "http://127.0.0.1:4173").rstrip("/")
PASSWORD = "E2E-Test-Only-Password-123!"
DEVICE_ID = 98765
DEVICE_IMEI = "860000000009876"


class DeviceReportPlaybackE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def login(self, page):
        page.goto(f"{BASE_URL}/login", wait_until="domcontentloaded")
        page.get_by_placeholder("نام کاربری خود را وارد کنید").fill("e2e-site-admin")
        page.get_by_placeholder("رمز عبور خود را وارد کنید").fill(PASSWORD)
        with page.expect_response(
            lambda response: response.request.method == "POST"
            and response.url.endswith("/auth/login/")
        ) as response_info:
            page.get_by_role("button", name="ورود", exact=True).click()
        response = response_info.value
        self.assertEqual(response.status, 200, response.text())
        self.assertEqual(response.json().get("user", {}).get("username"), "e2e-site-admin")
        page.wait_for_url(f"{BASE_URL}/panel/dashboard", timeout=15000)
        page.locator("header").first.wait_for(state="visible", timeout=10000)

    def test_trip_report_loads_pages_splits_invalid_gps_and_exports_csv(self):
        context = self.browser.new_context(accept_downloads=True)
        page = context.new_page()
        history_requests = []
        vehicle_model_responses = []
        try:
            page.on(
                "response",
                lambda response: vehicle_model_responses.append(response)
                if response.url.split("?", 1)[0].endswith(".glb") else None,
            )
            self.login(page)

            # Use a real authenticated session and the real report component.
            # Deterministic API fixtures isolate only the Traccar-backed data.
            base_time = datetime.now(ZoneInfo("Asia/Tehran")).replace(
                hour=8, minute=0, second=0, microsecond=0
            ).astimezone(timezone.utc)

            def timestamp(minutes):
                return (base_time + timedelta(minutes=minutes)).isoformat(
                    timespec="seconds"
                ).replace("+00:00", "Z")

            def valid_point(point_id, minute, longitude):
                return {
                    "id": point_id,
                    "device_time": timestamp(minute),
                    "server_received_at": timestamp(minute + 10),
                    "latitude": 35.0,
                    "longitude": longitude,
                    "matched_latitude": None,
                    "matched_longitude": None,
                    "speed": 12,
                    "heading": 90,
                    "altitude": 1200,
                    "accuracy": 5,
                    "gps_valid": True,
                    "motion": True,
                    "ignition": True,
                    "satellites": 9,
                    "attributes": {"test_fixture": True},
                }

            first_segment = [
                valid_point(1, 0, 51.000),
                valid_point(2, 1, 51.001),
            ]
            invalid_marker = {
                "id": 3,
                "device_time": timestamp(2),
                "server_received_at": timestamp(12),
                "latitude": None,
                "longitude": None,
                "gps_valid": False,
                "motion": None,
                "speed": None,
                "ignition": None,
                "attributes": {},
            }
            second_segment = [
                valid_point(4, 3, 51.002),
                valid_point(5, 4, 51.003),
            ]

            def fulfill(route, payload, status=200):
                route.fulfill(
                    status=status,
                    content_type="application/json",
                    headers={
                        "Access-Control-Allow-Origin": BASE_URL,
                        "Access-Control-Allow-Credentials": "true",
                        "Vary": "Origin",
                    },
                    body=json.dumps(payload),
                )

            def mock_report_api(route):
                request_url = route.request.url
                if route.request.method == "OPTIONS":
                    route.fulfill(
                        status=204,
                        headers={
                            "Access-Control-Allow-Origin": BASE_URL,
                            "Access-Control-Allow-Credentials": "true",
                            "Access-Control-Allow-Methods": "GET, OPTIONS",
                            "Access-Control-Allow-Headers": "authorization,content-type",
                            "Vary": "Origin",
                        },
                    )
                    return
                from urllib.parse import urlparse, parse_qs
                parsed = urlparse(request_url)
                query = parse_qs(parsed.query)

                if parsed.path == "/api/devices/":
                    fulfill(route, {
                        "results": [{
                            "id": DEVICE_ID,
                            "imei": DEVICE_IMEI,
                            "sim_number": "09120000000",
                            "vehicle_plate": "77الف777",
                            "customer_name": "SANA E2E",
                        }],
                        "next": None,
                    })
                    return

                if parsed.path == "/api/driver-vehicle-assignments/":
                    fulfill(route, {"results": [], "next": None})
                    return

                if parsed.path == "/api/devices/report-history/":
                    if query.get("metadata") == ["true"]:
                        fulfill(route, {
                            "device": {
                                "id": DEVICE_ID,
                                "imei": DEVICE_IMEI,
                                "vehicle_plate": "77الف777",
                            },
                            "range_start": None,
                            "range_end": None,
                        })
                        return

                    history_requests.append(query)
                    if "cursor_id" not in query:
                        fulfill(route, {
                            "points": first_segment + [invalid_marker],
                            "next_cursor": {
                                "cursor_fix_time": invalid_marker["device_time"],
                                "cursor_id": invalid_marker["id"],
                            },
                        })
                    else:
                        fulfill(route, {
                            "points": second_segment,
                            "next_cursor": None,
                        })
                    return

                route.continue_()

            page.route("**/api/devices/**", mock_report_api)
            page.route("**/api/driver-vehicle-assignments/**", mock_report_api)
            page.route("https://**.tile.openstreetmap.org/**", lambda route: route.abort())

            # Keep the MapLibre browser scenario deterministic and offline.
            # The fixture deliberately includes a fill-extrusion layer like the
            # Liberty style's 3D building layer.
            mock_openfreemap_style = {
                "version": 8,
                "name": "SANA OpenFreeMap E2E",
                "glyphs": "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
                "sources": {
                    "buildings": {
                        "type": "geojson",
                        "data": {
                            "type": "FeatureCollection",
                            "features": [{
                                "type": "Feature",
                                "properties": {"height": 32, "base": 0},
                                "geometry": {
                                    "type": "Polygon",
                                    "coordinates": [[
                                        [51.000, 35.000], [51.001, 35.000],
                                        [51.001, 35.001], [51.000, 35.001],
                                        [51.000, 35.000],
                                    ]],
                                },
                            }],
                        },
                    },
                },
                "layers": [
                    {"id": "background", "type": "background", "paint": {"background-color": "#e5e7eb"}},
                    {
                        "id": "building-3d",
                        "type": "fill-extrusion",
                        "source": "buildings",
                        "paint": {
                            "fill-extrusion-color": "#d6d3d1",
                            "fill-extrusion-height": ["get", "height"],
                            "fill-extrusion-base": ["get", "base"],
                            "fill-extrusion-opacity": 0.9,
                        },
                    },
                    {
                        "id": "building-label-e2e",
                        "type": "symbol",
                        "source": "buildings",
                        "layout": {
                            "text-field": "SANA 3D",
                            "text-font": ["Noto Sans Bold"],
                            "text-size": 12,
                        },
                    },
                ],
            }
            font_requests = []

            def mock_font_request(route):
                font_requests.append(route.request.url)
                route.fulfill(
                    status=503,
                    content_type="application/x-protobuf",
                    headers={"Access-Control-Allow-Origin": "*"},
                    body=b"",
                )

            page.route("https://tiles.openfreemap.org/fonts/**", mock_font_request)
            page.route(
                "https://tiles.openfreemap.org/styles/liberty",
                lambda route: route.fulfill(
                    status=200,
                    content_type="application/json",
                    headers={"Access-Control-Allow-Origin": "*"},
                    body=json.dumps(mock_openfreemap_style),
                ),
            )

            page.goto(f"{BASE_URL}/panel/reports/trips", wait_until="domcontentloaded")
            device_search = page.get_by_role("combobox", name="دستگاه")
            device_search.wait_for(state="visible", timeout=15000)
            device_search.fill(DEVICE_IMEI)
            device_option = page.get_by_role("option").filter(has_text=DEVICE_IMEI)
            device_option.wait_for(state="visible", timeout=10000)
            with page.expect_response(
                lambda response: response.url.endswith("/api/devices/report-history/?device_id=98765&metadata=true")
                or ("/api/devices/report-history/" in response.url and "metadata=true" in response.url)
            ) as metadata_response_info:
                device_option.click()
            metadata_response = metadata_response_info.value
            self.assertEqual(metadata_response.status, 200, metadata_response.text())
            page.wait_for_function(
                """() => {
                    const input = document.querySelector(
                        'input[placeholder="انتخاب تاریخ و ساعت شروع"]'
                    );
                    return Boolean(input && input.value.trim());
                }""",
                timeout=10000,
            )
            # Mount OpenFreeMap before history is available. The map must fit
            # its camera when the first GPS position arrives asynchronously.
            page.get_by_label("انتخاب ارائه‌دهنده نقشه").select_option(label="OpenFreeMap")
            page.locator(".maplibregl-canvas").wait_for(state="visible", timeout=15000)
            page.locator('[data-map-ready="true"]').wait_for(state="visible", timeout=20000)
            page.locator('[data-vehicle-model="realistic-modern-car-glb"]').wait_for(
                state="attached", timeout=20000
            )
            self.assertTrue(
                any(response.status == 200 for response in vehicle_model_responses),
                "The approved GLB must load successfully from the SANA frontend origin",
            )
            self.assertTrue(
                all(response.url.startswith(BASE_URL + "/") for response in vehicle_model_responses),
                "The GLB must be served by SANA itself, not the third-party model CDN",
            )
            self.assertEqual(
                page.locator('[data-map-ready="true"]').get_attribute("data-initial-camera-fitted"),
                "false",
                "An empty map must wait for its first usable GPS position before fitting",
            )

            page.get_by_role("button", name="نمایش گزارش", exact=True).click()
            page.get_by_text("تحلیل تکمیلی مسیر", exact=True).wait_for(
                state="visible", timeout=20000
            )
            page.wait_for_function(
                "() => document.querySelector('[data-map-ready=true]')?.getAttribute('data-initial-camera-fitted') === 'true'",
                timeout=10000,
            )
            page.wait_for_function(
                """() => {
                    const map = document.querySelector('[data-map-ready=true]');
                    return map
                        && Number(map.getAttribute('data-camera-zoom')) >= 10
                        && Number(map.getAttribute('data-vehicle-model-instance-count')) > 0
                        && map.getAttribute('data-vehicle-model-rendered') === 'true'
                        && map.getAttribute('data-vehicle-model') === 'realistic-modern-car-glb';
                }""",
                timeout=15000,
            )

            map_element = page.locator('[data-map-ready="true"]')
            self.assertGreater(
                int(map_element.get_attribute("data-vehicle-model-instance-count")),
                0,
                "The Three.js InstancedMesh must contain at least one actual vehicle instance",
            )
            self.assertEqual(
                map_element.get_attribute("data-vehicle-model-rendered"),
                "true",
                "The Three.js renderer must issue a draw call for the vehicle model",
            )

            # Switching to Leaflet must still preserve the two route segments
            # separated by the invalid GPS fix.
            page.get_by_label("انتخاب ارائه‌دهنده نقشه").select_option(label="OpenStreetMap")
            page.locator(".leaflet-container").wait_for(state="visible", timeout=10000)
            page.wait_for_function(
                "() => document.querySelectorAll('.leaflet-overlay-pane path').length === 2",
                timeout=15000,
            )

            self.assertEqual(len(history_requests), 2, "History must be fetched through both cursor pages")
            self.assertIn("from", history_requests[0])
            self.assertIn("to", history_requests[0])
            self.assertEqual(history_requests[1].get("cursor_id"), ["3"])
            self.assertEqual(
                history_requests[1].get("cursor_fix_time"),
                [invalid_marker["device_time"]],
            )

            # The invalid fix divides the route into two visible polylines;
            # it must not be joined into one continuous line.
            self.assertEqual(page.locator(".leaflet-overlay-pane path").count(), 2)

            # OpenFreeMap gets its own tilted MapLibre camera and extrusion style.
            # Switching back to OpenStreetMap must unmount MapLibre and restore
            # the unchanged Leaflet map implementation.
            page.get_by_label("انتخاب ارائه‌دهنده نقشه").select_option(label="OpenFreeMap")
            page.locator(".maplibregl-canvas").wait_for(state="visible", timeout=15000)
            # Wait for the style document to be parsed and SANA's interactive
            # layers to be installed; canvas creation alone is not map readiness.
            page.locator('[data-map-ready="true"]').wait_for(state="visible", timeout=20000)
            self.assertEqual(
                page.locator('[data-map-ready="true"]').get_attribute("data-building-extrusions"),
                "true",
                "The loaded OpenFreeMap style must include 3D building extrusion layers",
            )
            glyph_deadline = time.monotonic() + 10
            while not font_requests and time.monotonic() < glyph_deadline:
                page.wait_for_timeout(100)
            self.assertTrue(
                font_requests,
                "The fixture must exercise a real MapLibre glyph request before camera interaction",
            )
            self.assertEqual(
                page.get_by_test_id("openfreemap-load-error").count(),
                0,
                "A failed glyph request must not block the OpenFreeMap camera",
            )
            camera_toggle = page.get_by_role("button", name="نمای عمودی", exact=True)
            camera_toggle.wait_for(state="visible", timeout=10000)
            camera_box = page.get_by_test_id("openfreemap-camera-controls").bounding_box()
            map_box = page.locator(".maplibregl-canvas").bounding_box()
            self.assertIsNotNone(camera_box, "OpenFreeMap camera controls must have a visible position")
            self.assertIsNotNone(map_box, "OpenFreeMap canvas must have a visible position")
            self.assertGreater(
                camera_box["y"],
                map_box["y"] + map_box["height"] * 0.25,
                "Camera controls must stay clear of the report header overlay",
            )
            self.assertLess(
                camera_box["y"] + camera_box["height"],
                map_box["y"] + map_box["height"] * 0.75,
                "Camera controls must stay clear of the playback controls",
            )
            camera_toggle.click()
            page.get_by_role("button", name="نمای مایل سه‌بعدی", exact=True).wait_for(
                state="visible", timeout=5000
            )
            page.wait_for_function(
                "() => document.querySelector('[data-map-ready=true]')?.getAttribute('data-camera-pitch') === '0'",
                timeout=5000,
            )
            # Re-enable the 3D tilt, then verify reset returns to a true top-down view.
            page.get_by_role("button", name="نمای مایل سه‌بعدی", exact=True).click()
            page.get_by_role("button", name="نمای عمودی", exact=True).wait_for(
                state="visible", timeout=5000
            )
            page.wait_for_function(
                "() => document.querySelector('[data-map-ready=true]')?.getAttribute('data-camera-pitch') === '55'",
                timeout=5000,
            )
            page.get_by_role("button", name="بازنشانی دوربین", exact=True).click()
            page.get_by_role("button", name="نمای مایل سه‌بعدی", exact=True).wait_for(
                state="visible", timeout=5000
            )
            page.wait_for_function(
                "() => document.querySelector('[data-map-ready=true]')?.getAttribute('data-camera-pitch') === '0'",
                timeout=5000,
            )
            page.get_by_label("انتخاب ارائه‌دهنده نقشه").select_option(label="OpenStreetMap")
            page.locator(".leaflet-container").wait_for(state="visible", timeout=10000)
            page.wait_for_function(
                "() => document.querySelectorAll('.maplibregl-canvas').length === 0",
                timeout=10000,
            )
            page.wait_for_function(
                "() => document.querySelectorAll('.leaflet-overlay-pane path').length === 2",
                timeout=10000,
            )

            distance_card = page.get_by_text("مسافت برآوردی", exact=True).locator("xpath=..")
            distance_text = distance_card.inner_text()
            self.assertIn("۰.۱۸", distance_text, distance_text)

            trip_card = page.get_by_text("شروع‌های حرکت", exact=True).locator("xpath=..")
            self.assertIn("۲", trip_card.inner_text())

            # Playback navigation operates on four valid fixes; the invalid
            # marker remains a route break but never becomes a playback frame.
            page.get_by_text("۱ از ۴", exact=False).wait_for(state="visible", timeout=10000)
            page.get_by_role("button", name="نقطه بعدی").click()
            page.get_by_text("۲ از ۴", exact=False).wait_for(state="visible", timeout=5000)
            page.get_by_role("button", name="انتهای مسیر").click()
            page.get_by_text("۴ از ۴", exact=False).wait_for(state="visible", timeout=5000)

            # CSV contains the four valid playback fixes, not the invalid break
            # marker used only to split geometry and statistics.
            with page.expect_download() as download_info:
                page.get_by_role("button", name="دریافت فایل CSV").click()
            download = download_info.value
            self.assertEqual(download.suggested_filename, f"sana-device-{DEVICE_ID}-report.csv")
            with open(download.path(), "r", encoding="utf-8-sig") as csv_file:
                csv_content = csv_file.read()
            self.assertEqual(len(csv_content.strip().splitlines()), 5)
            self.assertIn(timestamp(0), csv_content)
            self.assertIn(timestamp(4), csv_content)
            self.assertNotIn(timestamp(2), csv_content)
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
