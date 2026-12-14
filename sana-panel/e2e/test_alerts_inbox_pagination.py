"""Browser E2E coverage for unified alerts inbox pagination and filtering."""
import json
import os
import unittest
from datetime import datetime, timedelta, timezone

from playwright.sync_api import sync_playwright


BASE_URL = os.environ.get("SANA_E2E_BASE_URL", "http://127.0.0.1:4173").rstrip("/")
PASSWORD = "E2E-Test-Only-Password-123!"


class AlertsInboxPaginationE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def test_unified_inbox_sorts_paginates_and_filters_three_feeds(self):
        context = self.browser.new_context()
        page = context.new_page()
        base_time = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)

        business_items = []
        gps_items = []
        announcement_items = []
        for index in range(6):
            business_items.append({
                "id": f"business-inbox-{index}",
                "title": f"اعلان سازمان {index + 1}",
                "message": "رویداد آزمایشی سازمان",
                "created_at": (base_time - timedelta(minutes=index * 3)).isoformat(),
                "is_read": index % 2 == 1,
            })
            gps_items.append({
                "id": f"gps-inbox-{index}",
                "device_id": 98765,
                "device_imei": "860000000009876",
                "type": "deviceOffline",
                "event_time": (base_time + timedelta(minutes=2) - timedelta(minutes=index * 3)).isoformat(),
                "status": "unread" if index % 2 == 0 else "read",
                "vehicle_plate": "77الف777",
                "attributes": {},
            })
            announcement_items.append({
                "announcement_id": f"announcement-inbox-{index}",
                "title": f"اطلاعیه سایت {index + 1}",
                "body": "اطلاعیه آزمایشی",
                "published_at": (base_time + timedelta(minutes=1) - timedelta(minutes=index * 3)).isoformat(),
                "is_read": index % 2 == 1,
            })

        def fulfill(route, payload, status=200):
            route.fulfill(
                status=status,
                content_type="application/json",
                headers={
                    "Access-Control-Allow-Origin": BASE_URL,
                    "Access-Control-Allow-Credentials": "true",
                    "Access-Control-Allow-Headers": "authorization,content-type",
                    "Access-Control-Allow-Methods": "GET, OPTIONS",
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
                    "Access-Control-Allow-Methods": "GET, OPTIONS",
                    "Vary": "Origin",
                },
            )
            return True

        def feed_handler(items, read_field):
            def handle(route):
                if handle_preflight(route):
                    return
                unread = sum(
                    item[read_field] == ("unread" if read_field == "status" else False)
                    for item in items
                )
                fulfill(route, {
                    "results": items,
                    "counts": {
                        "all_total": len(items),
                        "unread_total": unread,
                    },
                })
            return handle

        page.route(
            "**/api/users/notifications/**",
            feed_handler(business_items, "is_read"),
        )
        page.route(
            "**/api/devices/alerts/**",
            feed_handler(gps_items, "status"),
        )
        page.route(
            "**/api/users/announcements/**",
            feed_handler(announcement_items, "is_read"),
        )

        try:
            page.goto(f"{BASE_URL}/login", wait_until="domcontentloaded")
            page.get_by_placeholder("نام کاربری خود را وارد کنید").fill("e2e-site-admin")
            page.get_by_placeholder("رمز عبور خود را وارد کنید").fill(PASSWORD)
            with page.expect_response(
                lambda response: response.request.method == "POST"
                and response.url.endswith("/auth/login/")
            ) as response_info:
                page.get_by_role("button", name="ورود", exact=True).click()
            self.assertEqual(response_info.value.status, 200)
            page.wait_for_url(f"{BASE_URL}/panel/dashboard", timeout=15000)

            page.goto(f"{BASE_URL}/panel/alerts", wait_until="domcontentloaded")
            page.get_by_role("heading", name="فهرست اعلان‌ها", exact=True).wait_for(
                state="visible", timeout=15000
            )
            articles = page.locator("article")
            page.wait_for_function(
                "() => document.querySelectorAll('article').length === 10",
                timeout=10000,
            )
            first_page_titles = articles.locator("h3").all_text_contents()
            self.assertEqual(len(first_page_titles), 10)
            self.assertEqual(
                first_page_titles[:3],
                ["قطع ارتباط دستگاه", "اطلاعیه سایت ۱", "اعلان سازمان ۱"],
            )

            pagination = page.get_by_role("navigation", name="صفحه‌بندی اعلان‌ها")
            pagination.get_by_role("button", name="بعدی", exact=True).click()
            page.wait_for_function(
                "() => document.querySelectorAll('article').length === 8",
                timeout=10000,
            )
            page_indicator = pagination.locator("span").inner_text()
            normalized_indicator = page_indicator.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
            self.assertEqual(normalized_indicator, "صفحه 2 از 2", page_indicator)
            self.assertEqual(articles.count(), 8)

            page.get_by_role("button", name="اطلاعیه‌ها", exact=False).click()
            page.wait_for_function(
                "() => document.querySelectorAll('article').length === 6",
                timeout=10000,
            )
            announcement_titles = articles.locator("h3").all_text_contents()
            self.assertEqual(len(announcement_titles), 6)
            self.assertTrue(
                all(title.startswith("اطلاعیه سایت") for title in announcement_titles),
                announcement_titles,
            )
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
