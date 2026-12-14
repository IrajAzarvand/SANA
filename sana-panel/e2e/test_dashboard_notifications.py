"""Browser E2E coverage for dashboard notification-center interactions.

Authentication and the panel are real. Only the three notification feeds are
stubbed so the test is deterministic and never depends on live GPS events.
"""
import json
import os
import re
import unittest

from playwright.sync_api import sync_playwright


BASE_URL = os.environ.get("SANA_E2E_BASE_URL", "http://127.0.0.1:4173").rstrip("/")
PASSWORD = "E2E-Test-Only-Password-123!"


class DashboardNotificationsE2ETests(unittest.TestCase):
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
        self.assertEqual(
            response.json().get("user", {}).get("username"), "e2e-site-admin"
        )
        page.wait_for_url(f"{BASE_URL}/panel/dashboard", timeout=15000)
        page.locator("header").first.wait_for(state="visible", timeout=10000)

    def test_notification_center_unread_count_read_and_mark_all(self):
        context = self.browser.new_context()
        page = context.new_page()
        business_items = [{
            "id": "business-e2e-notification-1",
            "title": "اعلان آزمایشی سازمان",
            "message": "این اعلان فقط برای آزمون مرورگر ساخته شده است.",
            "created_at": "2026-12-15T10:00:00Z",
            "is_read": False,
        }]
        gps_items = [{
            "id": "gps-e2e-event-1",
            "device_id": 98765,
            "device_imei": "860000000009876",
            "type": "deviceOffline",
            "event_time": "2026-12-15T09:00:00Z",
            "status": "unread",
            "vehicle_plate": "77الف777",
            "attributes": {},
        }]
        announcement_items = [{
            "announcement_id": 501,
            "title": "اطلاعیه آزمایشی سایت",
            "body": "متن اطلاعیه آزمایشی",
            "published_at": "2026-12-15T08:00:00Z",
            "is_read": False,
        }]
        mutations = []

        def fulfill(route, payload, status=200):
            route.fulfill(
                status=status,
                content_type="application/json",
                headers={
                    "Access-Control-Allow-Origin": BASE_URL,
                    "Access-Control-Allow-Credentials": "true",
                    "Access-Control-Allow-Headers": "authorization,content-type",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Vary": "Origin",
                },
                body=json.dumps(payload, ensure_ascii=False),
            )

        def handle_preflight(route):
            if route.request.method != "OPTIONS":
                return False
            route.fulfill(
                status=204,
                headers={
                    "Access-Control-Allow-Origin": BASE_URL,
                    "Access-Control-Allow-Credentials": "true",
                    "Access-Control-Allow-Headers": "authorization,content-type",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Vary": "Origin",
                },
            )
            return True

        def business_feed(route):
            if handle_preflight(route):
                return
            if route.request.method == "GET":
                unread = sum(not item["is_read"] for item in business_items)
                fulfill(route, {
                    "results": business_items,
                    "counts": {"all_total": len(business_items), "unread_total": unread},
                })
                return
            payload = route.request.post_data_json or {}
            mutations.append(("business", payload))
            if payload.get("mark_all") is True:
                for item in business_items:
                    item["is_read"] = True
            else:
                for item in business_items:
                    if item["id"] == payload.get("event_key"):
                        item["is_read"] = True
            fulfill(route, {"status": "read"})

        def gps_feed(route):
            if handle_preflight(route):
                return
            if route.request.method == "GET":
                unread = sum(item["status"] == "unread" for item in gps_items)
                fulfill(route, {
                    "results": gps_items,
                    "counts": {"all_total": len(gps_items), "unread_total": unread},
                })
                return
            payload = route.request.post_data_json or {}
            mutations.append(("gps", payload))
            for item in gps_items:
                if payload.get("mark_all") is True or (
                    str(item["device_id"]) == str(payload.get("device_id"))
                    and str(item["id"]) == str(payload.get("event_id"))
                ):
                    item["status"] = "read"
            fulfill(route, {"status": "read"})

        def announcements_feed(route):
            if handle_preflight(route):
                return
            if route.request.method == "GET":
                unread = sum(not item["is_read"] for item in announcement_items)
                fulfill(route, {
                    "results": announcement_items,
                    "counts": {"all_total": len(announcement_items), "unread_total": unread},
                })
                return
            payload = route.request.post_data_json or {}
            mutations.append(("announcement", payload))
            if payload.get("mark_all") is True:
                for item in announcement_items:
                    item["is_read"] = True
            else:
                for item in announcement_items:
                    if str(item["announcement_id"]) == str(payload.get("announcement_id")):
                        item["is_read"] = True
            fulfill(route, {"status": "read"})

        page.route("**/api/users/notifications/**", business_feed)
        page.route("**/api/devices/alerts/**", gps_feed)
        page.route("**/api/users/announcements/**", announcements_feed)

        try:
            self.login(page)

            bell = page.get_by_role(
                "button", name=re.compile(r"اعلان‌ها،\s*3 خوانده‌نشده")
            )
            bell.wait_for(state="visible", timeout=15000)
            bell.click()

            panel = page.get_by_role("region", name="مرکز اعلان‌ها")
            panel.wait_for(state="visible", timeout=10000)
            panel.get_by_role(
                "button", name=re.compile("اعلان آزمایشی سازمان")
            ).wait_for(state="visible", timeout=10000)
            panel.get_by_role(
                "button", name=re.compile("قطع ارتباط دستگاه")
            ).wait_for(state="visible", timeout=10000)
            panel.get_by_role(
                "button", name=re.compile("اطلاعیه آزمایشی سایت")
            ).wait_for(state="visible", timeout=10000)

            # Reading one business notification must decrement only one unread
            # item while preserving the other source feeds.
            panel.get_by_role(
                "button", name=re.compile("اعلان آزمایشی سازمان")
            ).click()
            page.get_by_role(
                "button", name=re.compile(r"اعلان‌ها،\s*2 خوانده‌نشده")
            ).wait_for(state="visible", timeout=10000)
            self.assertTrue(
                any(
                    kind == "business"
                    and payload.get("event_key") == "business-e2e-notification-1"
                    for kind, payload in mutations
                ),
                f"Business read action was not sent: {mutations!r}",
            )

            # Mark-all must reach all three independent feeds and clear the
            # aggregate badge only after their successful responses.
            panel.get_by_role("button", name="خواندن همه", exact=True).click()
            page.get_by_role("button", name="اعلان‌ها", exact=True).wait_for(
                state="visible", timeout=10000
            )
            self.assertTrue(
                all(any(kind == expected for kind, _payload in mutations)
                    for expected in ("business", "gps", "announcement")),
                f"Mark-all did not reach every notification feed: {mutations!r}",
            )
            self.assertTrue(all(item["is_read"] for item in business_items))
            self.assertEqual(gps_items[0]["status"], "read")
            self.assertTrue(all(item["is_read"] for item in announcement_items))
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
