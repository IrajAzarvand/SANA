"""Browser-level authentication and role-route smoke tests for SANA.

These tests use real Django authentication and a real browser against the
disposable CI database. They never use production accounts or services.
"""
import os
import unittest
from datetime import date, timedelta

from playwright.sync_api import sync_playwright


BASE_URL = os.environ.get("SANA_E2E_BASE_URL", "http://127.0.0.1:4173").rstrip("/")
PASSWORD = "E2E-Test-Only-Password-123!"

ROUTES = (
    ("dashboard", "/panel/dashboard"),
    ("map", "/panel/map"),
    ("devices", "/panel/devices"),
    ("reports", "/panel/reports"),
    ("tripReports", "/panel/reports/trips"),
    ("liveLogs", "/panel/reports/live-logs"),
    ("alerts", "/panel/alerts"),
    ("settings", "/panel/settings"),
    ("vehicles", "/panel/vehicles"),
    ("drivers", "/panel/drivers"),
    ("subscriptions", "/panel/subscriptions"),
    ("subscriptionNew", "/panel/subscriptions/new"),
    ("subscriptionDetail", "/panel/subscriptions/1"),
    ("companies", "/panel/companies"),
    ("users", "/panel/users"),
    ("branches", "/panel/branches"),
)

ALL_ROUTE_KEYS = {route_key for route_key, _ in ROUTES}
ROLE_ACCESS = {
    "site_admin": ALL_ROUTE_KEYS,
    "main_user": {
        "dashboard", "map", "devices", "reports", "tripReports", "alerts",
        "settings", "vehicles", "drivers", "subscriptions",
        "subscriptionDetail", "users", "branches",
    },
    "branch_manager": {
        "dashboard", "map", "devices", "reports", "tripReports", "alerts",
        "settings", "vehicles", "drivers",
    },
    "personal_user": {
        "dashboard", "map", "devices", "reports", "tripReports", "alerts",
        "settings", "vehicles", "subscriptions", "subscriptionDetail",
    },
}
USERS = (
    ("site_admin", "e2e-site-admin", "ادمین کل سایت"),
    ("main_user", "e2e-main-user", "مدیر شرکت"),
    ("branch_manager", "e2e-branch-manager", "مدیر شعبه SANA E2E Branch"),
    ("personal_user", "e2e-personal-user", "مشتری شخصی"),
)


class SANAAuthenticationAndRouteE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def login(self, page, username, password=PASSWORD):
        page.goto(f"{BASE_URL}/login", wait_until="domcontentloaded")
        page.get_by_placeholder("نام کاربری خود را وارد کنید").fill(username)
        page.get_by_placeholder("رمز عبور خود را وارد کنید").fill(password)
        with page.expect_response(
            lambda response: response.request.method == "POST"
            and response.url.endswith("/auth/login/")
        ) as response_info:
            page.get_by_role("button", name="ورود", exact=True).click()
        response = response_info.value
        self.assertEqual(response.status, 200, f"Login failed for {username}")
        payload = response.json()
        self.assertEqual(
            payload.get("user", {}).get("username"),
            username,
            f"Login response returned an unexpected user for {username}",
        )
        page.wait_for_url(f"{BASE_URL}/panel/dashboard", timeout=15000)
        page.locator("header").first.wait_for(state="visible", timeout=10000)
        return page

    def test_real_login_and_all_panel_routes_for_each_role(self):
        for role, username, role_label in USERS:
            with self.subTest(role=role):
                context = self.browser.new_context()
                page = context.new_page()
                try:
                    self.login(page, username)
                    user_menu = page.get_by_role("button", name="منوی کاربر")
                    user_menu.wait_for(state="visible", timeout=10000)
                    displayed_role = "مدیر شعبه" if role == "branch_manager" else role_label
                    user_menu.get_by_text(
                        displayed_role, exact=role != "branch_manager"
                    ).wait_for(
                        state="visible", timeout=10000
                    )

                    allowed_routes = ROLE_ACCESS[role]
                    for route_key, route_path in ROUTES:
                        expected_path = (
                            route_path if route_key in allowed_routes
                            else "/panel/dashboard"
                        )
                        page.goto(f"{BASE_URL}{route_path}", wait_until="domcontentloaded")
                        page.locator("header").first.wait_for(state="visible", timeout=10000)
                        page.wait_for_function(
                            "(expected) => window.location.pathname === expected",
                            arg=expected_path,
                            timeout=10000,
                        )
                        self.assertEqual(
                            page.evaluate("window.location.pathname"),
                            expected_path,
                            f"{role} access policy mismatch for {route_key}",
                        )
                finally:
                    context.close()


    def authenticated_api(self, page, context):
        token = page.evaluate(
            "() => sessionStorage.getItem('sana_access_token') "
            "|| localStorage.getItem('sana_access_token')"
        )
        self.assertTrue(token, "Browser login did not persist an access token")
        return self.playwright.request.new_context(
            base_url="http://127.0.0.1:8000/api/",
            extra_http_headers={"Authorization": f"Bearer {token}"},
        )

    @staticmethod
    def response_items(response):
        payload = response.json()
        if isinstance(payload, list):
            return payload
        return payload.get("results", [])

    def test_map_matching_watcher_heartbeat_uses_canonical_gps_schema(self):
        context = self.browser.new_context()
        page = context.new_page()
        api = None
        session_id = "sana-e2e-map-matching-schema"
        try:
            self.login(page, "e2e-site-admin")
            api = self.authenticated_api(page, context)

            activate_response = api.post(
                "devices/map-matching-activity/",
                data={"session_id": session_id, "active": True},
            )
            self.assertEqual(
                activate_response.status,
                200,
                activate_response.text(),
            )
            self.assertTrue(activate_response.json()["active"])

            deactivate_response = api.post(
                "devices/map-matching-activity/",
                data={"session_id": session_id, "active": False},
            )
            self.assertEqual(
                deactivate_response.status,
                200,
                deactivate_response.text(),
            )
            self.assertFalse(deactivate_response.json()["active"])
        finally:
            if api:
                api.dispose()
            context.close()

    def test_contract_payment_allocation_and_role_permissions(self):
        context = self.browser.new_context()
        page = context.new_page()
        api = None
        try:
            self.login(page, "e2e-site-admin")
            api = self.authenticated_api(page, context)

            subscriptions_response = api.get("subscriptions/")
            self.assertEqual(subscriptions_response.status, 200)
            subscription = next(
                item for item in self.response_items(subscriptions_response)
                if item["contract_number"] == "SANA-E2E-ORG-CONTRACT"
            )

            payment_response = api.post(
                "subscription-payments/",
                data={
                    "subscription": subscription["id"],
                    "amount": 500000,
                    "payment_date": (date.today() - timedelta(days=1)).isoformat(),
                    "description": "E2E installment receipt",
                    "allocation_mode": "automatic",
                },
            )
            self.assertEqual(payment_response.status, 201, payment_response.text())
            payment = payment_response.json()
            self.assertEqual(str(payment["amount"]), "500000")
            self.assertGreater(len(payment["allocations"]), 0)
            self.assertEqual(
                sum(int(item["amount"]) for item in payment["allocations"]),
                500000,
            )
            self.assertEqual(str(payment["unallocated_amount"]), "0")

            # The company manager can read its own contract but cannot record
            # receipts; financial mutations remain centralized to site admins.
            api.dispose()
            api = None
            context.close()
            context = self.browser.new_context()
            page = context.new_page()
            self.login(page, "e2e-main-user")
            api = self.authenticated_api(page, context)
            denied_payment = api.post(
                "subscription-payments/",
                data={
                    "subscription": subscription["id"],
                    "amount": 1000,
                    "payment_date": (date.today() - timedelta(days=1)).isoformat(),
                    "description": "must be rejected",
                },
            )
            self.assertEqual(denied_payment.status, 403)
        finally:
            if api:
                api.dispose()
            context.close()

    def test_contract_device_release_preserves_historical_records(self):
        context = self.browser.new_context()
        page = context.new_page()
        api = None
        try:
            self.login(page, "e2e-site-admin")
            api = self.authenticated_api(page, context)
            subscriptions_response = api.get("subscriptions/")
            self.assertEqual(subscriptions_response.status, 200)
            subscription = next(
                item for item in self.response_items(subscriptions_response)
                if item["contract_number"] == "SANA-E2E-ORG-CONTRACT"
            )
            links_response = api.get(
                "subscription-devices/",
                params={"subscription": subscription["id"]},
            )
            self.assertEqual(links_response.status, 200)
            links = self.response_items(links_response)
            self.assertEqual(len(links), 1)
            link = links[0]

            release_response = api.post(
                f"subscription-devices/{link['id']}/release/"
            )
            self.assertEqual(release_response.status, 204)

            historical_link_response = api.get(
                f"subscription-devices/{link['id']}/"
            )
            self.assertEqual(historical_link_response.status, 200)
            self.assertIsNotNone(historical_link_response.json()["unassigned_at"])

            device_response = api.get(f"devices/{link['device']}/")
            self.assertEqual(device_response.status, 200)
            self.assertEqual(device_response.json()["imei"], "860000000000101")

            # A company manager cannot release a device from a contract.
            api.dispose()
            api = None
            context.close()
            context = self.browser.new_context()
            page = context.new_page()
            self.login(page, "e2e-main-user")
            api = self.authenticated_api(page, context)
            denied_release = api.post(
                f"subscription-devices/{link['id']}/release/"
            )
            self.assertEqual(denied_release.status, 403)
        finally:
            if api:
                api.dispose()
            context.close()


    def test_site_admin_can_allocate_warehouse_device_to_contract(self):
        context = self.browser.new_context()
        page = context.new_page()
        api = None
        try:
            self.login(page, "e2e-site-admin")
            api = self.authenticated_api(page, context)
            subscriptions_response = api.get("subscriptions/")
            self.assertEqual(subscriptions_response.status, 200)
            subscription = next(
                item for item in self.response_items(subscriptions_response)
                if item["contract_number"] == "SANA-E2E-ORG-CONTRACT"
            )
            devices_response = api.get("devices/", params={"page_size": 200})
            self.assertEqual(devices_response.status, 200)
            warehouse_device = next(
                item for item in self.response_items(devices_response)
                if item["imei"] == "860000000000102"
            )

            allocation_response = api.post(
                "subscription-devices/",
                data={
                    "subscription": subscription["id"],
                    "device": warehouse_device["id"],
                    "start_date": subscription["start_date"],
                    "end_date": subscription["end_date"],
                },
            )
            self.assertEqual(allocation_response.status, 201, allocation_response.text())
            allocation = allocation_response.json()
            self.assertEqual(allocation["device"], warehouse_device["id"])
            self.assertIsNone(allocation["unassigned_at"])
        finally:
            if api:
                api.dispose()
            context.close()

    def test_invalid_credentials_are_rejected_without_entering_panel(self):
        context = self.browser.new_context()
        page = context.new_page()
        try:
            page.goto(f"{BASE_URL}/login", wait_until="domcontentloaded")
            page.get_by_placeholder("نام کاربری خود را وارد کنید").fill("e2e-site-admin")
            page.get_by_placeholder("رمز عبور خود را وارد کنید").fill("incorrect-password")
            with page.expect_response(
                lambda response: response.request.method == "POST"
                and response.url.endswith("/auth/login/")
            ) as response_info:
                page.get_by_role("button", name="ورود", exact=True).click()
            self.assertEqual(response_info.value.status, 401)
            page.get_by_text(
                "نام کاربری یا رمز عبور اشتباه است", exact=True
            ).wait_for(state="visible", timeout=10000)
            self.assertEqual(page.evaluate("window.location.pathname"), "/login")
        finally:
            context.close()

    def test_unauthenticated_user_cannot_open_panel_routes(self):
        context = self.browser.new_context()
        page = context.new_page()
        try:
            page.goto(f"{BASE_URL}/panel/companies", wait_until="domcontentloaded")
            page.wait_for_url(f"{BASE_URL}/login", timeout=10000)
            self.assertEqual(page.evaluate("window.location.pathname"), "/login")
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
