"""Browser-level authentication and role-route smoke tests for SANA.

These tests use real Django authentication and a real browser against the
disposable CI database. They never use production accounts or services.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
import time
import unittest
from datetime import date, timedelta

from playwright.async_api import async_playwright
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
    ("announcements", "/panel/announcements"),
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

    def login(self, page, username, password=PASSWORD, remember=False, expected_path="/panel/dashboard"):
        page.goto(f"{BASE_URL}/login", wait_until="domcontentloaded")
        page.get_by_placeholder("نام کاربری خود را وارد کنید").fill(username)
        page.get_by_placeholder("رمز عبور خود را وارد کنید").fill(password)
        if remember:
            page.get_by_label("مرا به خاطر بسپار").check()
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
        page.wait_for_url(f"{BASE_URL}{expected_path}", timeout=15000)
        page.locator("header").first.wait_for(state="visible", timeout=10000)
        return page

    def test_login_uses_the_users_configured_default_landing_page(self):
        context = self.browser.new_context()
        page = context.new_page()

        def configure_map_landing_page(route):
            response = route.fetch()
            payload = response.json()
            payload["user"]["default_landing_page"] = "map"
            route.fulfill(status=response.status, json=payload)

        def configure_map_profile(route):
            response = route.fetch()
            payload = response.json()
            payload["default_landing_page"] = "map"
            route.fulfill(status=response.status, json=payload)

        page.route("**/auth/login/", configure_map_landing_page)
        page.route("**/users/me/", configure_map_profile)
        try:
            self.login(page, "e2e-site-admin", expected_path="/panel/map")
            self.assertEqual(
                page.evaluate("window.location.pathname"),
                "/panel/map",
            )
            page.locator("header").first.wait_for(state="visible", timeout=10000)
            page.goto(f"{BASE_URL}/panel", wait_until="domcontentloaded")
            page.wait_for_url(f"{BASE_URL}/panel/map", timeout=10000)
        finally:
            context.close()

    def test_theme_toggle_persists_after_reload(self):
        context = self.browser.new_context()
        page = context.new_page()
        page_errors = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        try:
            self.login(page, "e2e-site-admin")
            page.goto(f"{BASE_URL}/panel/map", wait_until="domcontentloaded")
            panel = page.get_by_test_id("live-device-panel")
            panel.wait_for(state="visible", timeout=10000)
            toggle = page.get_by_test_id("theme-toggle")
            toggle.wait_for(state="visible", timeout=10000)
            self.assertEqual(page.locator("html").get_attribute("data-theme"), "dark")
            self.assertEqual(
                panel.evaluate("(element) => getComputedStyle(element).backgroundColor"),
                "rgb(17, 26, 46)",
            )
            icon_surface = page.locator(".theme-icon-surface").first
            self.assertNotEqual(
                icon_surface.evaluate("(element) => getComputedStyle(element).backgroundColor"),
                "rgba(0, 0, 0, 0)",
            )
            with page.expect_response(
                lambda response: response.request.method == "PATCH"
                and response.url.endswith("/users/me/")
            ) as update_info:
                toggle.click()
            update_response = update_info.value
            self.assertEqual(update_response.status, 200)
            self.assertEqual(update_response.json().get("theme"), "light")
            page.wait_for_function(
                "() => document.documentElement.dataset.theme === 'light'",
                timeout=5000,
            )
            self.assertEqual(
                panel.evaluate("(element) => getComputedStyle(element).backgroundColor"),
                "rgb(255, 255, 255)",
            )
            self.assertEqual(
                icon_surface.evaluate("(element) => getComputedStyle(element).backgroundColor"),
                "rgba(0, 0, 0, 0)",
            )
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function(
                "() => document.documentElement.dataset.theme === 'light'",
                timeout=10000,
            )
            panel = page.get_by_test_id("live-device-panel")
            panel.wait_for(state="visible", timeout=10000)
            self.assertEqual(
                panel.evaluate("(element) => getComputedStyle(element).backgroundColor"),
                "rgb(255, 255, 255)",
            )
            icon_surface = page.locator(".theme-icon-surface").first
            self.assertEqual(
                icon_surface.evaluate("(element) => getComputedStyle(element).backgroundColor"),
                "rgba(0, 0, 0, 0)",
            )
            self.assertEqual(
                page.get_by_test_id("theme-toggle").get_attribute("aria-label"),
                "فعال‌کردن تم تیره",
            )

            # This scenario verifies presentation, not API list behavior. Supply
            # deterministic list responses so the icon tiles render independently
            # of pagination, database fixtures, or unrelated backend filtering.
            page.route(
                "**/api/branches/**",
                lambda route: route.fulfill(json=[{
                    "id": 91001,
                    "organization": 91001,
                    "organization_name": "SANA Theme Test Organization",
                    "name": "SANA Theme Test Branch",
                    "code": "SANA-THEME-BRANCH",
                    "status": "active",
                    "vehicles_count": 0,
                    "devices_count": 0,
                    "drivers_count": 0,
                }]) if route.request.method == "GET" else route.continue_(),
            )
            page.route(
                "**/api/organizations/**",
                lambda route: route.fulfill(json=[{
                    "id": 91001,
                    "name": "SANA Theme Test Organization",
                    "code": "SANA-THEME-ORG",
                    "phone": "",
                    "status": "active",
                    "branches_count": 1,
                    "vehicles_count": 0,
                    "devices_count": 0,
                    "drivers_count": 0,
                }]) if route.request.method == "GET" else route.continue_(),
            )

            for route in ("/panel/branches", "/panel/companies"):
                page.goto(f"{BASE_URL}{route}", wait_until="domcontentloaded")
                page.wait_for_function(
                    "() => document.documentElement.dataset.theme === 'light'",
                    timeout=10000,
                )
                # Mobile and desktop variants may both exist; inspect the
                # currently visible real list-row tile.
                icon_tile = page.locator(".theme-icon-surface:visible").first
                icon_tile.wait_for(state="visible", timeout=10000)
                self.assertEqual(
                    icon_tile.evaluate(
                        "(element) => getComputedStyle(element).backgroundColor"
                    ),
                    "rgba(0, 0, 0, 0)",
                    f"Icon tile background did not adapt to light theme on {route}",
                )

            page.goto(f"{BASE_URL}/panel/users", wait_until="domcontentloaded")
            company_count_badge = page.locator(".users-company-count-badge > span:visible").first
            company_count_badge.wait_for(state="visible", timeout=10000)
            self.assertEqual(
                company_count_badge.evaluate(
                    "(element) => getComputedStyle(element).backgroundColor"
                ),
                "rgba(0, 0, 0, 0)",
                "Company user-count badge background did not adapt to light theme",
            )

            # Keep the customer-type badge deterministic and verify both responsive layouts.
            def mock_contract_list(route):
                request_path = route.request.url.split("?", 1)[0].rstrip("/")
                if route.request.method == "GET" and request_path.endswith("/api/subscriptions"):
                    route.fulfill(json=[{
                        "id": 91002,
                        "contract_number": "SANA-THEME-CONTRACT",
                        "customer_name": "SANA Theme Test Organization",
                        "customer_type": "organization",
                        "status": "active",
                        "start_date": "2026-01-01",
                        "end_date": "2027-01-01",
                        "days_until_expiry": 4,
                        "active_device_count": 0,
                        "paid_payment_amount": 0,
                        "future_payment_amount": 0,
                    }])
                else:
                    route.continue_()

            page.route("**/api/subscriptions/**", mock_contract_list)
            page.goto(f"{BASE_URL}/panel/subscriptions", wait_until="domcontentloaded")
            customer_type_badge = page.locator(
                ".subscriptions-customer-type-badge > span:visible"
            ).first
            customer_type_badge.wait_for(state="visible", timeout=10000)
            self.assertEqual(
                customer_type_badge.evaluate(
                    "(element) => getComputedStyle(element).backgroundColor"
                ),
                "rgba(0, 0, 0, 0)",
                "Organization customer-type badge background did not adapt to light theme",
            )

            page.set_viewport_size({"width": 390, "height": 844})
            customer_type_badge.wait_for(state="visible", timeout=10000)
            self.assertEqual(
                customer_type_badge.evaluate(
                    "(element) => getComputedStyle(element).backgroundColor"
                ),
                "rgba(0, 0, 0, 0)",
                "Mobile organization customer-type badge background did not adapt to light theme",
            )

            # The first seeded subscription is the organization contract created by seed_e2e_users.py.
            page.goto(f"{BASE_URL}/panel/subscriptions/1", wait_until="domcontentloaded")
            detail_customer_badges = page.locator(
                ".subscriptions-customer-type-badge > span:visible"
            )
            detail_customer_badges.first.wait_for(state="visible", timeout=15000)
            self.assertEqual(
                detail_customer_badges.count(),
                2,
                "Contract details should show both organization badges",
            )
            for badge_index in range(detail_customer_badges.count()):
                self.assertEqual(
                    detail_customer_badges.nth(badge_index).evaluate(
                        "(element) => getComputedStyle(element).backgroundColor"
                    ),
                    "rgba(0, 0, 0, 0)",
                    "Organization badge background did not adapt to light theme on contract details",
                )

            self.assertEqual(page_errors, [])
        finally:
            context.close()


    def test_double_submit_sends_only_one_login_request(self):
        context = self.browser.new_context()
        page = context.new_page()
        requests = []
        page.on("request", lambda request: requests.append(request.url) if request.method == "POST" and request.url.endswith("/auth/login/") else None)

        def delay_login(route):
            time.sleep(0.6)
            route.continue_()

        page.route("**/auth/login/", delay_login)
        try:
            page.goto(f"{BASE_URL}/login", wait_until="domcontentloaded")
            page.get_by_placeholder("نام کاربری خود را وارد کنید").fill("e2e-site-admin")
            page.get_by_placeholder("رمز عبور خود را وارد کنید").fill(PASSWORD)
            submit_disabled = page.evaluate("""() => {
                const form = document.querySelector("form");
                const submit = () => form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
                submit();
                const disabledImmediately = form.querySelector('button[type="submit"]').matches(":disabled");
                submit();
                return disabledImmediately;
            }""")
            self.assertTrue(submit_disabled, "The submit control must disable synchronously on the first submit")
            page.wait_for_url(f"{BASE_URL}/panel/dashboard", timeout=15000)
            page.wait_for_timeout(250)
            self.assertEqual(len(requests), 1, f"Expected one login request after a double submit, got {requests!r}")
        finally:
            context.close()

    def test_real_login_and_all_panel_routes_for_each_role(self):
        for role, username, role_label in USERS:
            with self.subTest(role=role):
                context = self.browser.new_context()
                page = context.new_page()
                try:
                    self.login(page, username)
                    page.get_by_text(
                        "آخرین هشدارها و اعلان‌ها", exact=True
                    ).wait_for(state="visible", timeout=15000)
                    vehicle_navigation = page.locator('a[href="/panel/vehicles"]')
                    self.assertGreaterEqual(
                        vehicle_navigation.count(),
                        1,
                        f"Vehicles navigation must be available to {role}",
                    )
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
                        if role == "site_admin" and route_key == "devices":
                            self.exercise_device_archive_restore(page)
                        if route_key == "tripReports":
                            provider_selector = page.get_by_label("انتخاب ارائه‌دهنده نقشه")
                            provider_selector.wait_for(state="visible", timeout=10000)
                            provider_options = provider_selector.locator("option").all_text_contents()
                            expected_providers = (
                                ["OpenStreetMap", "نشان", "OpenFreeMap"]
                                if role == "site_admin" else ["OpenStreetMap"]
                            )
                            self.assertEqual(
                                provider_options,
                                expected_providers,
                                f"Unexpected playback map providers for {role}",
                            )
                        if route_key == "settings":
                            self.exercise_profile_save(page)
                            settings_nav = page.locator("nav").filter(has_text="پروفایل من")
                            system_settings_button = settings_nav.get_by_role(
                                "button", name="تنظیمات سامانه", exact=True
                            )
                            self.assertEqual(
                                system_settings_button.count(),
                                1 if role == "site_admin" else 0,
                                f"System settings visibility mismatch for {role}",
                            )
                            if role == "site_admin":
                                self.exercise_system_settings(page)
                                self.exercise_traccar_capture_toggle(page)
                            if role in {"branch_manager", "personal_user"}:
                                self.exercise_notification_preferences(page)
                        if role == "site_admin" and route_key == "users":
                            self.exercise_site_admin_branch_manager_edit(page, context)
                        if role == "site_admin" and route_key == "subscriptionNew":
                            self.exercise_subscription_wizard(page)

                    if role == "main_user":
                        self.exercise_company_manager_forms(page, context)
                finally:
                    context.close()


    def exercise_device_archive_restore(self, page):
        imei = "860000000000102"
        active_row = page.locator("tr").filter(has_text=imei).last
        active_row.wait_for(state="visible", timeout=10000)

        def accept_archive_dialog(dialog):
            if dialog.type == "prompt":
                dialog.accept(imei)
            else:
                dialog.accept()

        page.on("dialog", accept_archive_dialog)
        try:
            active_row.get_by_role("button", name="نمایش عملیات").click()
            action_menu = page.get_by_role("menu", name="عملیات")
            action_menu.wait_for(state="visible", timeout=5000)
            self.assertIn("بایگانی دستگاه", action_menu.inner_text())
            archive_action = action_menu.get_by_role("menuitem", name="بایگانی دستگاه", exact=True)
            archive_action.click()
            active_row.wait_for(state="detached", timeout=10000)
        finally:
            page.remove_listener("dialog", accept_archive_dialog)

        archive_filter = page.locator('select:has(option[value="archived"])')
        archive_filter.select_option("archived")
        archived_row = page.locator("tr").filter(has_text=imei).last
        archived_row.wait_for(state="visible", timeout=10000)
        archived_row.get_by_role("button", name="نمایش عملیات").click()
        action_menu = page.get_by_role("menu", name="عملیات")
        action_menu.wait_for(state="visible", timeout=5000)
        self.assertIn("بازگردانی از بایگانی", action_menu.inner_text())
        restore_action = action_menu.get_by_role("menuitem", name="بازگردانی از بایگانی", exact=True)
        page.once("dialog", lambda dialog: dialog.accept())
        restore_action.click()
        archived_row.wait_for(state="detached", timeout=10000)

        archive_filter.select_option("active")
        page.locator("tr").filter(has_text=imei).last.wait_for(
            state="visible", timeout=10000
        )

    def exercise_profile_save(self, page):
        """Verify profile-save locking and recovery for every account role."""
        page_errors = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        save_button = page.get_by_test_id("profile-save-button")
        save_button.wait_for(state="visible", timeout=10000)
        page.wait_for_function(
            """() => {
                const button = document.querySelector('[data-testid="profile-save-button"]');
                return Boolean(button && !button.disabled);
            }""",
            timeout=10000,
        )
        patch_requests = []

        def fail_first_profile_save(route):
            if route.request.method != "PATCH":
                route.continue_()
                return
            patch_requests.append(route.request.url)
            if len(patch_requests) == 1:
                route.abort("failed")
            else:
                route.continue_()

        page.route("**/api/users/me/", fail_first_profile_save)
        try:
            pending_state = page.evaluate("""() => {
                const button = document.querySelector('[data-testid="profile-save-button"]');
                if (!button) return null;
                button.click();
                const pending = document.querySelector('[data-testid="profile-save-button"]');
                const state = pending ? {
                    disabled: pending.disabled,
                    text: pending.textContent.trim(),
                    busy: pending.getAttribute("aria-busy"),
                } : null;
                pending?.click();
                return state;
            }""")
            self.assertIsNotNone(pending_state, "Profile save must expose its pending state synchronously")
            self.assertTrue(pending_state["disabled"], "Profile save must disable immediately")
            self.assertEqual(pending_state["busy"], "true")
            self.assertTrue(pending_state["text"].startswith("در حال"))

            page.get_by_text(
                "ذخیره اطلاعات پروفایل انجام نشد. دوباره تلاش کنید.",
                exact=True,
            ).wait_for(state="visible", timeout=10000)
            page.wait_for_function(
                """() => {
                    const button = document.querySelector('[data-testid="profile-save-button"]');
                    return Boolean(button && !button.disabled && !button.hasAttribute("aria-busy"));
                }""",
                timeout=10000,
            )
            self.assertFalse(save_button.is_disabled(), "Profile save must re-enable after a failed request")

            pending_state = page.evaluate("""() => {
                const button = document.querySelector('[data-testid="profile-save-button"]');
                if (!button) return null;
                button.click();
                const pending = document.querySelector('[data-testid="profile-save-button"]');
                return pending ? {
                    disabled: pending.disabled,
                    text: pending.textContent.trim(),
                    busy: pending.getAttribute("aria-busy"),
                } : null;
            }""")
            self.assertIsNotNone(pending_state, "Profile retry must expose its pending state")
            self.assertTrue(pending_state["disabled"])
            self.assertEqual(pending_state["busy"], "true")
            self.assertTrue(pending_state["text"].startswith("در حال"))

            page.get_by_text(
                "اطلاعات پروفایل با موفقیت ذخیره شد.",
                exact=True,
            ).wait_for(state="visible", timeout=10000)
            page.wait_for_function(
                """() => {
                    const button = document.querySelector('[data-testid="profile-save-button"]');
                    return Boolean(button && !button.disabled && !button.hasAttribute("aria-busy"));
                }""",
                timeout=10000,
            )
            self.assertFalse(save_button.is_disabled(), "Profile save must re-enable after success")
            self.assertEqual(len(patch_requests), 2, "Expected one failed save and one successful retry")
            self.assertEqual(page_errors, [], f"Unexpected browser runtime errors: {page_errors!r}")
        finally:
            page.unroute("**/api/users/me/", fail_first_profile_save)

    def exercise_notification_preferences(self, page):
        """Verify notification-preference save locking for personal-facing roles."""
        settings_nav = page.locator("nav").filter(has_text="پروفایل من")
        settings_nav.get_by_role("button", name="اعلان‌ها", exact=True).click()
        save_button = page.get_by_test_id("notification-preferences-save-button")
        save_button.wait_for(state="visible", timeout=10000)
        page.wait_for_function(
            """() => {
                const button = document.querySelector('[data-testid="notification-preferences-save-button"]');
                return Boolean(button && !button.disabled);
            }""",
            timeout=10000,
        )
        update_requests = []

        def fail_first_preferences_update(route):
            if route.request.method != "PUT":
                route.continue_()
                return
            update_requests.append(route.request.url)
            if len(update_requests) == 1:
                route.abort("failed")
            else:
                route.continue_()

        page.route("**/api/devices/alert-preferences/", fail_first_preferences_update)
        try:
            pending_state = page.evaluate("""() => {
                const button = document.querySelector('[data-testid="notification-preferences-save-button"]');
                if (!button) return null;
                button.click();
                const pending = document.querySelector('[data-testid="notification-preferences-save-button"]');
                const state = pending ? {
                    disabled: pending.disabled,
                    text: pending.textContent.trim(),
                    busy: pending.getAttribute("aria-busy"),
                } : null;
                pending?.click();
                return state;
            }""")
            self.assertIsNotNone(pending_state, "Notification save must expose its pending state")
            self.assertTrue(pending_state["disabled"])
            self.assertEqual(pending_state["busy"], "true")
            self.assertTrue(pending_state["text"].startswith("در حال"))

            page.get_by_text(
                "ذخیره تنظیمات اعلان‌ها انجام نشد. دوباره تلاش کنید.",
                exact=True,
            ).wait_for(state="visible", timeout=10000)
            page.wait_for_function(
                """() => {
                    const button = document.querySelector('[data-testid="notification-preferences-save-button"]');
                    return Boolean(button && !button.disabled && !button.hasAttribute("aria-busy"));
                }""",
                timeout=10000,
            )
            self.assertFalse(save_button.is_disabled(), "Notification save must re-enable after failure")

            pending_state = page.evaluate("""() => {
                const button = document.querySelector('[data-testid="notification-preferences-save-button"]');
                if (!button) return null;
                button.click();
                const pending = document.querySelector('[data-testid="notification-preferences-save-button"]');
                return pending ? {
                    disabled: pending.disabled,
                    text: pending.textContent.trim(),
                    busy: pending.getAttribute("aria-busy"),
                } : null;
            }""")
            self.assertIsNotNone(pending_state, "Notification retry must expose its pending state")
            self.assertTrue(pending_state["disabled"])
            self.assertEqual(pending_state["busy"], "true")
            self.assertTrue(pending_state["text"].startswith("در حال"))

            page.get_by_text(
                "تنظیمات اعلان‌ها با موفقیت ذخیره شد.",
                exact=True,
            ).wait_for(state="visible", timeout=10000)
            page.wait_for_function(
                """() => {
                    const button = document.querySelector('[data-testid="notification-preferences-save-button"]');
                    return Boolean(button && !button.disabled && !button.hasAttribute("aria-busy"));
                }""",
                timeout=10000,
            )
            self.assertFalse(save_button.is_disabled(), "Notification save must re-enable after success")
            self.assertEqual(len(update_requests), 2, "Expected one failed notification save and one retry")
        finally:
            page.unroute("**/api/devices/alert-preferences/", fail_first_preferences_update)

    def exercise_system_settings(self, page):
        page_errors = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.get_by_role("button", name="تنظیمات سامانه", exact=True).click()
        interval = page.get_by_label("فاصله زمانی (ثانیه)")
        interval.wait_for(state="visible", timeout=10000)
        interval.fill("15")

        save_button = page.get_by_test_id("system-settings-save")
        patch_requests = []

        request_failures = []

        def fail_first_save_then_continue(route):
            if route.request.method != "PATCH":
                route.continue_()
                return
            patch_requests.append(route.request.url)
            # Keep the first PATCH pending so the disabled/loading state can
            # be asserted before simulating a genuine transport failure.
            time.sleep(0.8)
            if len(patch_requests) == 1:
                route.abort("failed")
            else:
                route.continue_()

        page.on(
            "requestfailed",
            lambda request: request_failures.append(request.url)
            if "site-settings" in request.url
            else None,
        )
        page.route("**/api/site-settings/**", fail_first_save_then_continue)

        with page.expect_event(
            "requestfailed",
            predicate=lambda request: request.method == "PATCH"
            and "/api/site-settings/" in request.url,
        ) as failed_save_request:
            save_button.click()
        self.assertIn(
            "/api/site-settings/",
            failed_save_request.value.url,
            f"Expected the first settings PATCH to fail at the transport layer; failures: {request_failures!r}",
        )
        failure_alert = page.locator('[role="alert"]').filter(
            has_text="ذخیره تنظیمات انجام نشد؛ ارتباط با سرور را بررسی کنید."
        )
        failure_alert.wait_for(state="visible", timeout=10000)
        self.assertIn("ذخیره تنظیمات انجام نشد؛ ارتباط با سرور را بررسی کنید.", failure_alert.inner_text())
        page.wait_for_function(
            """() => {
                const button = document.querySelector('[data-testid="system-settings-save"]');
                return Boolean(button && !button.disabled && button.textContent.trim() === "ذخیره تنظیمات");
            }""",
            timeout=10000,
        )
        self.assertFalse(save_button.is_disabled(), "Save button must re-enable after a failed request")
        self.assertEqual(save_button.inner_text(), "ذخیره تنظیمات")

        save_button.click()
        page.wait_for_function(
            """() => {
                const button = document.querySelector('[data-testid="system-settings-save"]');
                return Boolean(button && button.matches(":disabled") && button.textContent.trim() === "در حال ذخیره…");
            }""",
            timeout=10000,
        )
        self.assertTrue(save_button.is_disabled(), "Retry must disable the save button while the request is pending")
        self.assertEqual(save_button.inner_text(), "در حال ذخیره…")
        success_status = page.locator('[role="status"]').filter(
            has_text="تنظیمات با موفقیت ذخیره شد."
        )
        success_status.wait_for(state="visible", timeout=10000)
        page.wait_for_function(
            """() => {
                const button = document.querySelector('[data-testid="system-settings-save"]');
                return Boolean(button && !button.disabled && button.textContent.trim() === "ذخیره تنظیمات");
            }""",
            timeout=10000,
        )
        self.assertFalse(save_button.is_disabled(), "Save button must re-enable after success")
        self.assertEqual(save_button.inner_text(), "ذخیره تنظیمات")
        self.assertEqual(len(patch_requests), 2, "Expected one failed save and exactly one successful retry")
        page.unroute("**/api/site-settings/**", fail_first_save_then_continue)
        self.assertEqual(page_errors, [], f"Unexpected browser runtime errors: {page_errors!r}")

        page.reload(wait_until="domcontentloaded")
        page.get_by_role("button", name="تنظیمات سامانه", exact=True).click()
        interval = page.get_by_label("فاصله زمانی (ثانیه)")
        interval.wait_for(state="visible", timeout=10000)
        page.wait_for_function(
            """() => {
                const input = document.getElementById("map-refresh-interval");
                return Boolean(input && !input.disabled && input.value === "15");
            }""",
            timeout=10000,
        )
        self.assertEqual(interval.input_value(), "15")

    def exercise_traccar_capture_toggle(self, page):
        """A live capture stream must not leave its start/stop toggle disabled."""
        page_errors = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.evaluate(
            """() => {
                const originalFetch = window.fetch.bind(window);
                window.__captureToggleCalls = 0;
                window.fetch = (input, init = {}) => {
                    const url = typeof input === "string" ? input : input.url;
                    if (
                        url.endsWith("/api/gps-monitor/ports/")
                        && init.method === "POST"
                    ) {
                        const payload = JSON.parse(init.body || "{}");
                        if (payload.action === "capture-toggle") {
                            window.__captureToggleCalls += 1;
                            const line = window.__captureToggleCalls === 1
                                ? "شروع شد"
                                : "متوقف شد";
                            return Promise.resolve(new Response(
                                "data: " + JSON.stringify({ line }) + "\\n\\n",
                                { status: 200, headers: { "Content-Type": "text/event-stream" } },
                            ));
                        }
                    }
                    if (url.endsWith("/api/gps-monitor/ports/capture/1256/")) {
                        return Promise.resolve(new Response(new ReadableStream({
                            start(controller) {
                                const abort = () => controller.error(
                                    new DOMException("Aborted", "AbortError")
                                );
                                if (init.signal?.aborted) abort();
                                else init.signal?.addEventListener("abort", abort, { once: true });
                            },
                        }), { status: 200, headers: { "Content-Type": "text/event-stream" } }));
                    }
                    return originalFetch(input, init);
                };
            }"""
        )

        start_button = page.get_by_role(
            "button", name="دریافت دیتای تست پورت ۱۲۵۶ (ثابت)", exact=True
        )
        start_button.wait_for(state="visible", timeout=10000)
        start_button.click()
        page.wait_for_function(
            """() => {
                const button = Array.from(document.querySelectorAll("button")).find(
                    (item) => item.textContent.includes("توقف رصد زنده پورت ۱۲۵۶")
                );
                return Boolean(button && !button.disabled);
            }""",
            timeout=10000,
        )
        stop_button = page.get_by_role(
            "button", name="توقف رصد زنده پورت ۱۲۵۶", exact=True
        )
        self.assertTrue(
            stop_button.is_enabled(),
            "The live capture toggle must remain enabled while its stream is active",
        )
        stop_button.click()
        page.wait_for_function(
            """() => {
                const button = Array.from(document.querySelectorAll("button")).find(
                    (item) => item.textContent.includes("دریافت دیتای تست پورت ۱۲۵۶")
                );
                return Boolean(button && !button.disabled);
            }""",
            timeout=10000,
        )
        self.assertEqual(
            page.evaluate("window.__captureToggleCalls"),
            2,
            "Expected one start request and one stop request",
        )
        self.assertEqual(page_errors, [], f"Unexpected browser runtime errors: {page_errors!r}")

    def exercise_subscription_wizard(self, page):
        # The wizard starts on customer-type step; organization selection is
        # rendered only after advancing to the customer-information step.
        page.get_by_role("button", name="مرحله بعد", exact=True).click()
        page.wait_for_function(
            """() => Array.from(document.querySelectorAll("select")).some(
                (select) => Array.from(select.options).some(
                    (option) => option.textContent.includes("SANA E2E Wizard Organization")
                )
            )""",
            timeout=10000,
        )
        organization_select = page.locator("select").nth(0)
        organization_select.select_option(
            label="SANA E2E Wizard Organization — SANA-E2E-WIZARD-ORG"
        )

        # Verify the backend lookup independently before exercising the visible
        # combobox. This distinguishes an API/tenant-filter regression from a
        # browser rendering or interaction problem.
        access_token = page.evaluate(
            "() => sessionStorage.getItem('sana_access_token') "
            "|| localStorage.getItem('sana_access_token')"
        )
        self.assertTrue(access_token, "Site-admin access token is missing")
        users_response = page.request.get(
            "http://127.0.0.1:8000/api/users/?account_type=organization",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        self.assertEqual(users_response.status, 200, users_response.text())
        users_payload = users_response.json()
        users = users_payload if isinstance(users_payload, list) else users_payload.get("results", [])
        self.assertTrue(
            any(user.get("username") == "e2e-wizard-main-user" for user in users),
            f"Expected wizard manager missing from organization user API: {users_payload}",
        )

        user_input = page.get_by_placeholder("تایپ کنید یا انتخاب کنید...")
        # Open the list explicitly and wait for its asynchronous data load before
        # typing. This separates focus/open races from filtering and selection.
        user_input.click()
        user_listbox = page.locator('[role="listbox"][aria-label="پیشنهادهای کاربران"]')
        user_listbox.wait_for(state="visible", timeout=5000)
        loading_message = user_listbox.get_by_text("در حال بارگذاری...", exact=True)
        if loading_message.count():
            loading_message.wait_for(state="hidden", timeout=10000)
        user_input.fill("e2e-wizard-main-user")
        user_option = user_listbox.locator(
            '[data-user-combobox-option="e2e-wizard-main-user"]'
        )
        try:
            user_option.wait_for(state="visible", timeout=10000)
        except Exception as exc:
            self.fail(
                "Wizard user option did not render after the users API preflight "
                f"succeeded. Listbox text: {user_listbox.inner_text()!r}. "
                f"Input value: {user_input.input_value()!r}. Error: {exc}"
            )
        user_option.click()

        page.get_by_role("button", name="مرحله بعد", exact=True).click()
        contract_step_heading = page.get_by_role("heading", name="اطلاعات قرارداد", exact=True)
        try:
            contract_step_heading.wait_for(state="visible", timeout=10000)
        except Exception as exc:
            visible_headings = page.locator("h1, h2, h3, h4").all_inner_texts()
            visible_errors = page.locator(".text-danger").all_inner_texts()
            self.fail(
                "Wizard did not advance from customer information to contract details. "
                f"Visible headings: {visible_headings!r}. "
                f"Visible validation errors: {visible_errors!r}. Error: {exc}"
            )
        contract_input = page.locator('input[placeholder="در حال بارگذاری..."]')
        page.wait_for_function(
            """() => {
                const input = document.querySelector('input[placeholder="در حال بارگذاری..."]');
                return Boolean(input && input.value.trim());
            }""",
            timeout=15000,
        )
        contract_number = contract_input.input_value()

        jalali_dates = page.evaluate(
            """() => {
                const format = (offsetDays) => {
                    const target = new Date(Date.now() + offsetDays * 86400000);
                    const parts = new Intl.DateTimeFormat(
                        "en-US-u-ca-persian-nu-latn",
                        {
                            timeZone: "Asia/Tehran",
                            year: "numeric",
                            month: "2-digit",
                            day: "2-digit",
                        }
                    ).formatToParts(target);
                    const values = Object.fromEntries(
                        parts.map(({ type, value }) => [type, value])
                    );
                    return values.year + "/" +
                        String(values.month).padStart(2, "0") + "/" +
                        String(values.day).padStart(2, "0");
                };
                return { start: format(-1), end: format(30) };
            }"""
        )
        date_inputs = page.locator('input[placeholder="1405/06/26"]')
        date_inputs.nth(0).fill(jalali_dates["start"])
        date_inputs.nth(1).fill(jalali_dates["end"])
        page.get_by_placeholder("مثلاً 100,000,000").fill("1000000")
        page.get_by_role("button", name="مرحله بعد", exact=True).click()

        warehouse_device = page.locator("button").filter(
            has_text="860000000000103"
        ).last
        warehouse_device.wait_for(state="visible", timeout=10000)
        warehouse_device.click()
        page.get_by_role("button", name="مرحله بعد", exact=True).click()
        page.get_by_role("button", name="مرحله بعد", exact=True).click()

        with page.expect_response(
            lambda response: response.request.method == "POST"
            and response.url.endswith("/api/subscriptions/")
        ) as create_response_info:
            page.get_by_role("button", name="ثبت قرارداد", exact=True).click()
        create_response = create_response_info.value
        request_payload = create_response.request.post_data_json
        self.assertNotIn(
            "password", request_payload,
            "The wizard must not send a blank password when an existing user is selected",
        )
        self.assertEqual(
            create_response.status,
            201,
            "Subscription wizard API rejected the submitted contract: "
            f"{create_response.text()}. Visible UI errors: "
            f"{page.locator('.text-danger').all_inner_texts()!r}",
        )
        page.wait_for_function(
            """() => /^\\/panel\\/subscriptions\\/\\d+$/.test(window.location.pathname)""",
            timeout=20000,
        )
        self.assertTrue(contract_number)
        # The panel intentionally renders contract numbers with Persian digits.
        displayed_contract_number = contract_number.translate(
            str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
        )
        page.get_by_role(
            "heading", name=displayed_contract_number, exact=True
        ).wait_for(state="visible", timeout=10000)
        # The IMEI is intentionally shown in both the device table and the
        # device summary. Assert the table cell explicitly to avoid a
        # page-wide text locator matching both representations.
        page.get_by_role(
            "cell", name="860000000000103", exact=True
        ).wait_for(state="visible", timeout=10000)

    def select_branch_in_dialog(self, page, dialog, select_index, branch_name):
        page.wait_for_function(
            """({ selectIndex, branchName }) => {
                const dialog = document.querySelector('[role="dialog"]');
                const select = dialog?.querySelectorAll("select")[selectIndex];
                return Boolean(
                    select && Array.from(select.options).some(
                        (option) => option.textContent.trim() === branchName
                    )
                );
            }""",
            arg={"selectIndex": select_index, "branchName": branch_name},
            timeout=10000,
        )
        dialog.locator("select").nth(select_index).select_option(label=branch_name)

    def exercise_site_admin_branch_manager_edit(self, page, context):
        username = "e2e-branch-manager"
        api = self.authenticated_api(page, context)
        try:
            users_response = api.get("users/?page_size=1000")
            self.assertEqual(users_response.status, 200, users_response.text())
            manager = next(
                item for item in self.response_items(users_response)
                if item.get("username") == username
            )
            detail_response = api.get(f"users/{manager['id']}/")
            self.assertEqual(detail_response.status, 200, detail_response.text())
            manager_detail = detail_response.json()
            branches_response = api.get("branches/?page_size=1000")
            self.assertEqual(branches_response.status, 200, branches_response.text())
            manager_branch = next(
                item for item in self.response_items(branches_response)
                if item.get("id") == manager_detail["branch"]
            )
            expected_organization_id = (
                manager_detail["organization"] or manager_branch["organization"]
            )

            # Reload after the API preflight so the UI list is guaranteed to
            # reflect the same persisted records used by the assertions below.
            page.reload(wait_until="domcontentloaded")
            search = page.get_by_placeholder("جستجوی نام، ایمیل یا نام شرکت...")
            search.wait_for(state="visible", timeout=15000)
            search.fill(username)
            row = page.locator(f'[data-user-id="{manager["id"]}"]:visible')
            row.wait_for(state="visible", timeout=15000)
            row.get_by_role("button", name="نمایش عملیات").click()
            page.get_by_role("menuitem", name="ویرایش", exact=True).click()
            dialog = page.get_by_role("dialog")
            inputs = dialog.locator("input")
            self.assertEqual(inputs.nth(0).input_value(), manager_detail["username"])
            self.assertEqual(inputs.nth(1).input_value(), manager_detail["first_name"])
            self.assertEqual(inputs.nth(2).input_value(), manager_detail["last_name"])
            self.assertEqual(inputs.nth(3).input_value(), manager_detail["email"] or "")
            self.assertEqual(inputs.nth(4).input_value(), manager_detail["mobile"] or "")
            self.assertEqual(inputs.nth(5).input_value(), manager_detail["national_id"] or "")
            self.assertEqual(inputs.nth(6).input_value(), manager_detail["address"] or "")
            selects = dialog.locator("select")
            self.assertEqual(selects.nth(0).input_value(), "branch_manager")
            self.assertEqual(selects.nth(1).input_value(), str(expected_organization_id))
            self.assertEqual(selects.nth(2).input_value(), str(manager_detail["branch"]))

            inputs.nth(5).fill("0099911122")
            inputs.nth(6).fill("نشانی ویرایش‌شده توسط ادمین")
            with page.expect_response(
                lambda response: response.request.method == "PATCH"
                and response.url.endswith(f"/api/users/{manager['id']}/")
            ) as update_info:
                dialog.get_by_role("button", name="ذخیره", exact=True).click()
            update_response = update_info.value
            self.assertEqual(update_response.status, 200, update_response.text())
            dialog.wait_for(state="hidden", timeout=10000)
            saved = api.get(f"users/{manager['id']}/")
            self.assertEqual(saved.status, 200, saved.text())
            self.assertEqual(saved.json()["national_id"], "0099911122")
            self.assertEqual(saved.json()["address"], "نشانی ویرایش‌شده توسط ادمین")
        finally:
            api.dispose()

    def exercise_company_manager_forms(self, page, context):
        branch_name = "SANA E2E UI Branch"
        branch_code = "SANA-E2E-UI-BRANCH"
        vehicle_plate = "77الف707"
        api = self.authenticated_api(page, context)
        try:
            page.goto(f"{BASE_URL}/panel/branches", wait_until="domcontentloaded")
            page.get_by_role("button", name="افزودن شعبه", exact=True).click()
            dialog = page.get_by_role("dialog")
            dialog.locator("input").nth(0).fill(branch_name)
            dialog.locator("input").nth(1).fill(branch_code)

            branch_create_requests = []

            def fail_first_branch_create(route):
                if route.request.method != "POST":
                    route.continue_()
                    return
                branch_create_requests.append(route.request.url)
                if len(branch_create_requests) == 1:
                    route.abort("failed")
                else:
                    route.continue_()

            accept_browser_dialog = lambda browser_dialog: browser_dialog.accept()
            page.on("dialog", accept_browser_dialog)
            page.route("**/api/branches/", fail_first_branch_create)
            save_button = dialog.locator('button[type="submit"]')
            self.assertTrue(save_button.is_enabled(), "Branch submit must be enabled before the first attempt")
            pending_state = page.evaluate("""() => {
                const button = document.querySelector('[role="dialog"] button[type="submit"]');
                if (!button) return null;
                button.click();
                const pending = document.querySelector('[role="dialog"] button[type="submit"]');
                const state = pending ? {
                    disabled: pending.disabled,
                    text: pending.textContent.trim(),
                    busy: pending.getAttribute("aria-busy"),
                } : null;
                pending?.click();
                return state;
            }""")
            self.assertIsNotNone(pending_state, "Branch form submit must expose its pending state")
            self.assertTrue(pending_state["disabled"])
            self.assertEqual(pending_state["busy"], "true")
            self.assertTrue(pending_state["text"].startswith("در حال"))
            page.wait_for_function(
                """() => {
                    const button = document.querySelector('[role="dialog"] button[type="submit"]');
                    return Boolean(button && !button.disabled && button.textContent.trim() === "ذخیره");
                }""",
                timeout=10000,
            )
            self.assertFalse(save_button.is_disabled(), "External form submit button must recover after failure")
            self.assertEqual(save_button.inner_text(), "ذخیره")

            pending_state = page.evaluate("""() => {
                const button = document.querySelector('[role="dialog"] button[type="submit"]');
                if (!button) return null;
                button.click();
                const pending = document.querySelector('[role="dialog"] button[type="submit"]');
                return pending ? {
                    disabled: pending.disabled,
                    text: pending.textContent.trim(),
                    busy: pending.getAttribute("aria-busy"),
                } : null;
            }""")
            self.assertIsNotNone(pending_state, "Branch retry must expose its pending state")
            self.assertTrue(pending_state["disabled"])
            self.assertEqual(pending_state["busy"], "true")
            self.assertTrue(pending_state["text"].startswith("در حال"))
            dialog.wait_for(state="hidden", timeout=10000)
            page.unroute("**/api/branches/", fail_first_branch_create)
            page.remove_listener("dialog", accept_browser_dialog)
            self.assertEqual(
                len(branch_create_requests),
                2,
                "A double click must not duplicate the failed branch request",
            )
            branches_response = api.get("branches/?page_size=1000")
            self.assertEqual(branches_response.status, 200, branches_response.text())
            self.assertTrue(
                any(item.get("name") == branch_name for item in self.response_items(branches_response)),
                self.response_items(branches_response),
            )

            second_branch_name = "SANA E2E UI Replacement Branch"
            page.goto(f"{BASE_URL}/panel/branches", wait_until="domcontentloaded")
            page.get_by_role("button", name="افزودن شعبه", exact=True).click()
            second_branch_dialog = page.get_by_role("dialog")
            second_branch_dialog.locator("input").nth(0).fill(second_branch_name)
            second_branch_dialog.locator("input").nth(1).fill("SANA-E2E-UI-BRANCH-2")
            second_branch_dialog.get_by_role("button", name="ذخیره", exact=True).click()
            second_branch_dialog.wait_for(state="hidden", timeout=10000)

            page.goto(f"{BASE_URL}/panel/vehicles", wait_until="domcontentloaded")
            page.get_by_role("button", name="افزودن خودرو", exact=True).click()
            dialog = page.get_by_role("dialog")
            dialog.get_by_placeholder("مثلاً ۱۲ب۳۴۵۶۷").fill(vehicle_plate)
            self.select_branch_in_dialog(page, dialog, 0, branch_name)
            dialog.get_by_role("button", name="ذخیره", exact=True).click()
            dialog.wait_for(state="hidden", timeout=10000)
            vehicles_response = api.get("vehicles/?page_size=1000")
            self.assertEqual(vehicles_response.status, 200, vehicles_response.text())
            self.assertTrue(
                any(item.get("plate") == vehicle_plate for item in self.response_items(vehicles_response)),
                self.response_items(vehicles_response),
            )

            page.goto(f"{BASE_URL}/panel/drivers", wait_until="domcontentloaded")
            page.get_by_role("button", name="افزودن راننده", exact=True).click()
            dialog = page.get_by_role("dialog")
            driver_inputs = dialog.locator("input")
            driver_inputs.nth(0).fill("راننده")
            driver_inputs.nth(1).fill("آزمون")
            driver_inputs.nth(3).fill("09123456780")
            driver_inputs.nth(4).fill("E2E-UI-DRIVER-01")
            self.select_branch_in_dialog(page, dialog, 1, branch_name)
            dialog.get_by_role("button", name="ذخیره", exact=True).click()
            dialog.wait_for(state="hidden", timeout=10000)
            drivers_response = api.get("drivers/?page_size=1000")
            self.assertEqual(drivers_response.status, 200, drivers_response.text())
            self.assertTrue(
                any(
                    item.get("first_name") == "راننده"
                    and item.get("last_name") == "آزمون"
                    for item in self.response_items(drivers_response)
                ),
                self.response_items(drivers_response),
            )

            page.goto(f"{BASE_URL}/panel/users", wait_until="domcontentloaded")
            page.get_by_role("button", name="افزودن کاربر", exact=True).click()
            dialog = page.get_by_role("dialog")
            user_inputs = dialog.locator("input")
            user_inputs.nth(0).fill("e2e-ui-branch-manager")
            user_inputs.nth(1).fill(PASSWORD)
            user_inputs.nth(2).fill("مدیر")
            user_inputs.nth(3).fill("آزمون")
            user_inputs.nth(5).fill("09123456781")
            user_inputs.nth(6).fill("0012345678")
            user_inputs.nth(7).fill("نشانی اولیه مدیر شعبه")
            self.select_branch_in_dialog(page, dialog, 0, branch_name)
            dialog.get_by_role("button", name="ذخیره", exact=True).click()
            dialog.wait_for(state="hidden", timeout=10000)
            users_response = api.get("users/?page_size=1000")
            self.assertEqual(users_response.status, 200, users_response.text())
            manager = next(
                item for item in self.response_items(users_response)
                if item.get("username") == "e2e-ui-branch-manager"
            )
            self.assertEqual(manager["national_id"], "0012345678")
            self.assertEqual(manager["address"], "نشانی اولیه مدیر شعبه")

            # The create flow refetches in place; reload as an independent
            # persistence check before opening the newly created user's row.
            page.reload(wait_until="domcontentloaded")
            search = page.get_by_placeholder("جستجوی نام، ایمیل یا نام شرکت...")
            search.wait_for(state="visible", timeout=15000)
            search.fill("e2e-ui-branch-manager")
            manager_row = page.locator(f'[data-user-id="{manager["id"]}"]:visible')
            manager_row.wait_for(state="visible", timeout=15000)
            manager_row.get_by_role("button", name="نمایش عملیات").click()
            page.get_by_role("menuitem", name="ویرایش", exact=True).click()
            edit_dialog = page.get_by_role("dialog")
            edit_inputs = edit_dialog.locator("input")
            self.assertEqual(edit_inputs.nth(0).input_value(), "e2e-ui-branch-manager")
            self.assertEqual(edit_inputs.nth(1).input_value(), "مدیر")
            self.assertEqual(edit_inputs.nth(2).input_value(), "آزمون")
            self.assertEqual(edit_inputs.nth(5).input_value(), "0012345678")
            self.assertEqual(edit_inputs.nth(6).input_value(), "نشانی اولیه مدیر شعبه")
            self.assertEqual(
                edit_dialog.locator("select").nth(0).input_value(),
                str(manager["branch"]),
            )
            self.select_branch_in_dialog(
                page, edit_dialog, 0, second_branch_name
            )
            edit_inputs.nth(1).fill("مدیر ویرایش‌شده")
            edit_inputs.nth(5).fill("0098765432")
            edit_inputs.nth(6).fill("نشانی جدید مدیر شعبه")
            with page.expect_response(
                lambda response: response.request.method == "PATCH"
                and response.url.endswith(f"/api/users/{manager['id']}/")
            ) as update_info:
                edit_dialog.get_by_role("button", name="ذخیره", exact=True).click()
            update_response = update_info.value
            self.assertEqual(update_response.status, 200, update_response.text())
            edit_dialog.wait_for(state="hidden", timeout=10000)
            saved = api.get(f"users/{manager['id']}/")
            self.assertEqual(saved.status, 200, saved.text())
            self.assertEqual(saved.json()["first_name"], "مدیر ویرایش‌شده")
            self.assertEqual(saved.json()["national_id"], "0098765432")
            self.assertEqual(saved.json()["address"], "نشانی جدید مدیر شعبه")
            self.assertEqual(saved.json()["branch_name"], second_branch_name)
        finally:
            api.dispose()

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

            # Use the seeded installment's actual due date instead of the
            # runner's system date. CI runs in UTC while Django uses the
            # project's local timezone, so date.today() can be one day behind
            # the fixture and leave the automatic allocation legitimately empty.
            detail_response = api.get(f"subscriptions/{subscription['id']}/")
            self.assertEqual(detail_response.status, 200, detail_response.text())
            active_plan = detail_response.json().get("installment_plan")
            self.assertIsNotNone(active_plan, "E2E organization contract must have an active installment plan")
            due_installments = [
                item for item in active_plan.get("installments", [])
                if item.get("status") == "active"
            ]
            self.assertTrue(due_installments, "E2E organization contract must have an active installment")
            payment_date = min(item["due_date"] for item in due_installments)

            payment_response = api.post(
                "subscription-payments/",
                data={
                    "subscription": subscription["id"],
                    "amount": 500000,
                    "payment_date": payment_date,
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

            # Exercise the actual payment form and its credit allocation mode.
            page.goto(
                f"{BASE_URL}/panel/subscriptions/{subscription['id']}",
                wait_until="domcontentloaded",
            )
            page.get_by_role("button", name="ثبت دریافتی", exact=True).click()
            payment_dialog = page.get_by_role("dialog")
            payment_dialog.get_by_placeholder("مثلاً 50000000").fill("1000")
            payment_dialog.locator("select").nth(0).select_option("credit")
            payment_dialog.get_by_placeholder(
                "مثلاً پرداخت برای ۲ دستگاه"
            ).fill("E2E UI payment")
            payment_dialog.get_by_role(
                "button", name="افزودن", exact=True
            ).click()
            payment_dialog.wait_for(state="hidden", timeout=10000)
            payment_detail_response = api.get(
                f"subscriptions/{subscription['id']}/"
            )
            self.assertEqual(
                payment_detail_response.status,
                200,
                payment_detail_response.text(),
            )
            payment_detail = payment_detail_response.json()
            self.assertTrue(
                any(
                    item.get("description") == "E2E UI payment"
                    for item in payment_detail.get("payments", [])
                ),
                payment_detail,
            )

            page.get_by_role(
                "button", name="ثبت دریافتی", exact=True
            ).wait_for(state="visible", timeout=10000)
            page.get_by_role(
                "button", name="بازتنظیم اقساط", exact=True
            ).wait_for(state="visible", timeout=10000)
            page.get_by_role(
                "button", name="تخصیص اعتبار", exact=True
            ).wait_for(state="visible", timeout=10000)

            # The company manager can read its own contract but cannot record
            # receipts; financial mutations remain centralized to site admins.
            api.dispose()
            api = None
            context.close()
            context = self.browser.new_context()
            page = context.new_page()
            self.login(page, "e2e-main-user")
            api = self.authenticated_api(page, context)

            # A company manager can inspect the complete finance history of
            # their own contract, while all finance mutation controls remain
            # exclusive to site administrators.
            manager_detail_response = api.get(
                f"subscriptions/{subscription['id']}/"
            )
            self.assertEqual(
                manager_detail_response.status,
                200,
                manager_detail_response.text(),
            )
            manager_detail = manager_detail_response.json()
            self.assertTrue(manager_detail.get("payments"))
            self.assertEqual(
                {
                    item.get("description")
                    for item in manager_detail["payments"]
                },
                {"E2E installment receipt", "E2E UI payment"},
            )
            self.assertIsNotNone(manager_detail.get("installment_plan"))
            self.assertTrue(manager_detail.get("installment_plan_history"))

            with page.expect_response(
                lambda response: response.request.method == "GET"
                and response.url.endswith(
                    f"/api/subscriptions/{subscription['id']}/"
                )
            ) as manager_detail_page_response:
                page.goto(
                    f"{BASE_URL}/panel/subscriptions/{subscription['id']}",
                    wait_until="domcontentloaded",
                )
            browser_detail_response = manager_detail_page_response.value
            self.assertEqual(
                browser_detail_response.status,
                200,
                browser_detail_response.text(),
            )
            browser_detail = browser_detail_response.json()
            self.assertEqual(
                {
                    item.get("description")
                    for item in browser_detail.get("payments", [])
                },
                {"E2E installment receipt", "E2E UI payment"},
            )
            page.get_by_role(
                "heading", name="برنامه اقساط قرارداد", exact=True
            ).wait_for(state="visible", timeout=15000)
            page.get_by_role(
                "heading", name="پرداخت‌های قرارداد", exact=True
            ).wait_for(state="visible", timeout=10000)
            page.get_by_role(
                "heading", name="تاریخچه قرارداد", exact=True
            ).wait_for(state="visible", timeout=10000)
            page.get_by_text("دریافتی ثبت‌شده", exact=False).wait_for(
                state="visible", timeout=10000
            )
            payment_section = page.locator("section").filter(
                has=page.get_by_role(
                    "heading", name="پرداخت‌های قرارداد", exact=True
                )
            )
            payment_section_text = payment_section.inner_text()
            # The panel applies Persian digit localization to rendered text.
            for receipt_description in (
                "E2E installment receipt",
                "E2E UI payment",
            ):
                self.assertIn(
                    receipt_description.replace("2", "۲"),
                    payment_section_text,
                )
            for mutation_label in (
                "ثبت دریافتی",
                "تخصیص اعتبار",
                "بازتنظیم اقساط",
            ):
                self.assertEqual(
                    page.get_by_role(
                        "button", name=mutation_label, exact=True
                    ).count(),
                    0,
                    f"Company manager must not see the {mutation_label} action",
                )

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

            # Exercise the canonical watcher table in the same authenticated
            # session so the E2E login throttle remains representative.
            heartbeat_response = api.post(
                "devices/map-matching-activity/",
                data={
                    "session_id": "sana-e2e-map-matching-schema",
                    "active": True,
                },
            )
            self.assertEqual(
                heartbeat_response.status,
                200,
                heartbeat_response.text(),
            )
            self.assertTrue(heartbeat_response.json()["active"])
            stop_heartbeat_response = api.post(
                "devices/map-matching-activity/",
                data={
                    "session_id": "sana-e2e-map-matching-schema",
                    "active": False,
                },
            )
            self.assertEqual(
                stop_heartbeat_response.status,
                200,
                stop_heartbeat_response.text(),
            )
            self.assertFalse(stop_heartbeat_response.json()["active"])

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

    def test_branch_manager_vehicle_page_is_read_only(self):
        context = self.browser.new_context()
        page = context.new_page()
        try:
            self.login(page, "e2e-branch-manager")
            page.goto(f"{BASE_URL}/panel/vehicles", wait_until="domcontentloaded")
            page.get_by_role("heading", name="خودروها").wait_for(state="visible", timeout=10000)
            self.assertEqual(page.get_by_role("button", name="افزودن خودرو").count(), 0)
            self.assertEqual(page.get_by_text("سوابق رانندگان", exact=True).count(), 0)
            self.assertEqual(page.get_by_text("بایگانی", exact=True).count(), 0)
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


    def test_session_recovers_when_access_token_is_missing(self):
        for remember in (False, True):
            with self.subTest(remember=remember):
                context = self.browser.new_context()
                page = context.new_page()
                try:
                    self.login(page, "e2e-site-admin", remember=remember)
                    storage_name = "local" if remember else "session"
                    tokens = page.evaluate(
                        """(storageName) => {
                            const storage = storageName === "local" ? localStorage : sessionStorage;
                            const other = storageName === "local" ? sessionStorage : localStorage;
                            return {
                                access: storage.getItem("sana_access_token"),
                                refresh: storage.getItem("sana_refresh_token"),
                                otherAccess: other.getItem("sana_access_token"),
                                otherRefresh: other.getItem("sana_refresh_token"),
                            };
                        }""",
                        storage_name,
                    )
                    self.assertTrue(tokens["access"])
                    self.assertTrue(tokens["refresh"])
                    self.assertIsNone(tokens["otherAccess"])
                    self.assertIsNone(tokens["otherRefresh"])
                    page.evaluate(
                        """(storageName) => {
                            const storage = storageName === "local" ? localStorage : sessionStorage;
                            storage.removeItem("sana_access_token");
                        }""",
                        storage_name,
                    )
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_url(f"{BASE_URL}/panel/dashboard", timeout=15000)
                    page.locator("header").first.wait_for(state="visible", timeout=15000)
                    restored_access = page.evaluate(
                        """(storageName) => {
                            const storage = storageName === "local" ? localStorage : sessionStorage;
                            return storage.getItem("sana_access_token");
                        }""",
                        storage_name,
                    )
                    self.assertTrue(restored_access)
                    page.get_by_role("button", name="منوی کاربر").wait_for(
                        state="visible", timeout=10000
                    )
                finally:
                    context.close()

    def test_browser_logout_clears_credentials_and_revokes_server_session(self):
        context = self.browser.new_context()
        page = context.new_page()
        try:
            self.login(page, "e2e-site-admin")
            access_token = page.evaluate(
                """() => sessionStorage.getItem("sana_access_token")"""
            )
            self.assertTrue(access_token)
            page.get_by_role("button", name="منوی کاربر").click()
            page.get_by_role("button", name="خروج", exact=True).click()
            # Logout performs a full-page navigation after clearing local
            # credentials. Wait for the destination document to finish loading,
            # not merely for the URL to change, before evaluating its context.
            page.wait_for_url(
                f"{BASE_URL}/login",
                wait_until="load",
                timeout=15000,
            )
            page.get_by_placeholder("نام کاربری خود را وارد کنید").wait_for(
                state="visible", timeout=10000
            )
            remaining_credentials = page.evaluate(
                """() => [sessionStorage, localStorage].some((storage) =>
                    storage.getItem("sana_access_token")
                    || storage.getItem("sana_refresh_token")
                    || storage.getItem("sana_user")
                )"""
            )
            self.assertFalse(remaining_credentials)
            verification = page.request.post(
                "http://127.0.0.1:8000/api/auth/verify/",
                data={"token": access_token},
            )
            self.assertEqual(verification.status, 401)
        finally:
            context.close()


    def test_unknown_role_is_rejected_without_dashboard_redirect_loop(self):
        context = self.browser.new_context()
        page = context.new_page()
        page_errors = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        try:
            self.login(page, "e2e-site-admin")

            def unknown_role_response(route):
                response = route.fetch()
                payload = response.json()
                payload["role"] = "unknown_legacy_role"
                route.fulfill(response=response, json=payload)

            page.route("**/api/users/me/", unknown_role_response)
            page.reload(wait_until="domcontentloaded")
            page.wait_for_url(f"{BASE_URL}/login", timeout=15000)
            page.get_by_placeholder("نام کاربری خود را وارد کنید").wait_for(
                state="visible", timeout=10000
            )
            self.assertEqual(page.evaluate("window.location.pathname"), "/login")
            self.assertEqual(page_errors, [])
        finally:
            context.close()

    def test_parallel_api_requests_share_one_refresh_rotation(self):
        context = self.browser.new_context()
        page = context.new_page()
        refresh_requests = []
        context.on(
            "request",
            lambda request: refresh_requests.append(request)
            if request.method == "POST" and request.url.endswith("/auth/refresh/")
            else None,
        )
        try:
            self.login(page, "e2e-site-admin")
            original_refresh = page.evaluate(
                "() => sessionStorage.getItem('sana_refresh_token')"
            )
            self.assertTrue(original_refresh)
            page.evaluate(
                "() => sessionStorage.setItem('sana_access_token', 'expired-access-token')"
            )

            page.reload(wait_until="domcontentloaded")
            page.get_by_text(
                "آخرین هشدارها و اعلان‌ها", exact=True
            ).wait_for(state="visible", timeout=20000)
            page.wait_for_function(
                "() => Boolean(sessionStorage.getItem('sana_access_token')) "
                "&& sessionStorage.getItem('sana_access_token') !== 'expired-access-token'",
                timeout=10000,
            )
            page.wait_for_timeout(500)
            self.assertEqual(
                len(refresh_requests),
                1,
                f"Expected one shared refresh request, got {len(refresh_requests)}",
            )
            rotated_refresh = page.evaluate(
                "() => sessionStorage.getItem('sana_refresh_token')"
            )
            self.assertTrue(rotated_refresh)
            self.assertNotEqual(rotated_refresh, original_refresh)
        finally:
            context.close()



    def test_two_browser_tabs_share_remembered_session_refresh(self):
        # localStorage is shared by tabs for remember-me sessions. Exercise
        # both the Web Locks path and the compatibility fallback.
        for web_locks_enabled in (True, False):
            with self.subTest(web_locks_enabled=web_locks_enabled):
                context = self.browser.new_context()
                if not web_locks_enabled:
                    context.add_init_script(
                        """Object.defineProperty(navigator, "locks", {
                            configurable: true,
                            value: undefined,
                        });"""
                    )
                first_tab = context.new_page()
                second_tab = None
                refresh_requests = []
                page_errors = []
                context.on(
                    "request",
                    lambda request: refresh_requests.append(request)
                    if request.method == "POST"
                    and request.url.endswith("/auth/refresh/")
                    else None,
                )
                try:
                    self.login(
                        first_tab,
                        "e2e-site-admin",
                        remember=True,
                    )
                    second_tab = context.new_page()
                    second_tab.goto(
                        f"{BASE_URL}/panel/dashboard",
                        wait_until="domcontentloaded",
                    )
                    second_tab.locator("header").first.wait_for(
                        state="visible",
                        timeout=15000,
                    )
                    second_tab.on(
                        "pageerror",
                        lambda error: page_errors.append(str(error)),
                    )
                    first_tab.on(
                        "pageerror",
                        lambda error: page_errors.append(str(error)),
                    )

                    original_refresh = first_tab.evaluate(
                        "() => localStorage.getItem('sana_refresh_token')"
                    )
                    self.assertTrue(original_refresh)
                    self.assertEqual(
                        second_tab.evaluate(
                            "() => localStorage.getItem('sana_refresh_token')"
                        ),
                        original_refresh,
                        "Remember-me refresh token must be shared between tabs",
                    )

                    first_tab.evaluate(
                        "() => localStorage.setItem("
                        "'sana_access_token', 'expired-cross-tab-access-token')"
                    )
                    # Schedule both document initializations without waiting
                    # for either navigation to finish, creating overlapping
                    # /users/me requests that both encounter the stale token.
                    first_tab.evaluate("() => window.location.reload()")
                    second_tab.evaluate("() => window.location.reload()")

                    for page in (first_tab, second_tab):
                        page.wait_for_url(
                            f"{BASE_URL}/panel/dashboard",
                            timeout=20000,
                        )
                        page.get_by_text(
                            "آخرین هشدارها و اعلان‌ها",
                            exact=True,
                        ).wait_for(state="visible", timeout=20000)

                    first_tab.wait_for_timeout(300)
                    second_tab.wait_for_timeout(300)
                    current_access = first_tab.evaluate(
                        "() => localStorage.getItem('sana_access_token')"
                    )
                    current_refresh = first_tab.evaluate(
                        "() => localStorage.getItem('sana_refresh_token')"
                    )
                    self.assertTrue(current_access)
                    self.assertNotEqual(
                        current_access,
                        "expired-cross-tab-access-token",
                    )
                    self.assertTrue(current_refresh)
                    self.assertNotEqual(current_refresh, original_refresh)
                    self.assertEqual(
                        second_tab.evaluate(
                            "() => localStorage.getItem('sana_refresh_token')"
                        ),
                        current_refresh,
                        "Both tabs must retain the same rotated refresh token",
                    )
                    self.assertEqual(
                        page_errors,
                        [],
                        f"Unexpected browser runtime errors: {page_errors!r}",
                    )
                    self.assertGreaterEqual(
                        len(refresh_requests),
                        1,
                        "At least one refresh request must be made",
                    )
                    if web_locks_enabled:
                        self.assertEqual(
                            len(refresh_requests),
                            1,
                            "Web Locks must serialize cross-tab refresh rotation",
                        )
                    else:
                        self.assertLessEqual(
                            len(refresh_requests),
                            2,
                            "The no-Web-Locks fallback must not create refresh loops",
                        )
                finally:
                    context.close()


    def test_delayed_refresh_response_does_not_log_out_second_tab(self):
        async def run_scenario():
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True)
                context = await browser.new_context()
                await context.add_init_script(
                    """Object.defineProperty(navigator, "locks", {
                        configurable: true,
                        value: undefined,
                    });"""
                )
                first_tab = await context.new_page()
                second_tab = None
                refresh_statuses = []
                page_errors = []
                try:
                    await first_tab.goto(
                        f"{BASE_URL}/login",
                        wait_until="domcontentloaded",
                    )
                    await first_tab.get_by_placeholder(
                        "نام کاربری خود را وارد کنید"
                    ).fill("e2e-site-admin")
                    await first_tab.get_by_placeholder(
                        "رمز عبور خود را وارد کنید"
                    ).fill(PASSWORD)
                    await first_tab.get_by_label("مرا به خاطر بسپار").check()
                    async with first_tab.expect_response(
                        lambda response: response.request.method == "POST"
                        and response.url.endswith("/auth/login/")
                    ) as login_info:
                        await first_tab.get_by_role(
                            "button", name="ورود", exact=True
                        ).click()
                    login_response = await login_info.value
                    self.assertEqual(login_response.status, 200)
                    await first_tab.wait_for_url(
                        f"{BASE_URL}/panel/dashboard",
                        timeout=15000,
                    )
                    await first_tab.locator("header").first.wait_for(
                        state="visible",
                        timeout=10000,
                    )

                    second_tab = await context.new_page()
                    second_tab.on(
                        "pageerror",
                        lambda error: page_errors.append(str(error)),
                    )
                    first_tab.on(
                        "pageerror",
                        lambda error: page_errors.append(str(error)),
                    )
                    await second_tab.goto(
                        f"{BASE_URL}/panel/dashboard",
                        wait_until="domcontentloaded",
                    )
                    await second_tab.locator("header").first.wait_for(
                        state="visible",
                        timeout=15000,
                    )

                    original_refresh = await first_tab.evaluate(
                        "() => localStorage.getItem('sana_refresh_token')"
                    )
                    self.assertTrue(original_refresh)
                    await first_tab.evaluate(
                        "() => localStorage.setItem("
                        "'sana_access_token', 'expired-delayed-access-token')"
                    )

                    async def delay_successful_refresh(route):
                        response = await route.fetch()
                        refresh_statuses.append(response.status)
                        # The server has already rotated the token, but the
                        # first tab does not receive the new pair yet.
                        if response.status == 200:
                            await asyncio.sleep(1.2)
                        await route.fulfill(response=response)

                    await context.route(
                        "**/auth/refresh/",
                        delay_successful_refresh,
                    )
                    await asyncio.gather(
                        first_tab.reload(wait_until="domcontentloaded"),
                        second_tab.reload(wait_until="domcontentloaded"),
                    )

                    # The fallback currently polls for only 500 ms. A second
                    # tab must not clear shared credentials while the first
                    # tab's successful rotation response is still in flight.
                    await asyncio.sleep(0.75)
                    self.assertEqual(
                        second_tab.url,
                        f"{BASE_URL}/panel/dashboard",
                        "Second tab was redirected before the delayed refresh "
                        "response reached the first tab",
                    )

                    await first_tab.get_by_text(
                        "آخرین هشدارها و اعلان‌ها",
                        exact=True,
                    ).wait_for(state="visible", timeout=20000)
                    await second_tab.get_by_text(
                        "آخرین هشدارها و اعلان‌ها",
                        exact=True,
                    ).wait_for(state="visible", timeout=20000)
                    await asyncio.sleep(0.2)

                    self.assertIn(200, refresh_statuses)
                    self.assertIn(401, refresh_statuses)
                    current_access = await first_tab.evaluate(
                        "() => localStorage.getItem('sana_access_token')"
                    )
                    current_refresh = await first_tab.evaluate(
                        "() => localStorage.getItem('sana_refresh_token')"
                    )
                    self.assertTrue(current_access)
                    self.assertTrue(current_refresh)
                    self.assertNotEqual(current_refresh, original_refresh)
                    self.assertEqual(
                        await second_tab.evaluate(
                            "() => localStorage.getItem('sana_refresh_token')"
                        ),
                        current_refresh,
                    )
                    self.assertEqual(page_errors, [])
                finally:
                    await context.close()
                    await browser.close()

        # Playwright's sync test harness may already own an event loop in this
        # thread. Run this isolated async scenario on a dedicated worker loop.
        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(lambda: asyncio.run(run_scenario())).result()


    def test_stale_lazy_loaded_chunk_recovers_after_one_reload(self):
        context = self.browser.new_context()
        page = context.new_page()
        aborted_chunks = []

        def abort_first_lazy_chunk(route):
            if "Vehicles-" in route.request.url and not aborted_chunks:
                aborted_chunks.append(route.request.url)
                route.abort()
                return
            route.continue_()

        try:
            self.login(page, "e2e-site-admin")
            page.route("**/assets/*.js", abort_first_lazy_chunk)
            page.locator('a[href="/panel/vehicles"]:visible').first.click()
            page.wait_for_url(f"{BASE_URL}/panel/vehicles", timeout=10000)
            page.get_by_role("heading", name="خودروها").wait_for(
                state="visible",
                timeout=20000,
            )
            self.assertEqual(
                len(aborted_chunks),
                1,
                "The test must simulate exactly one failed lazy-loaded chunk request",
            )
            self.assertEqual(
                page.get_by_text("خطایی رخ داد", exact=True).count(),
                0,
                "A stale chunk should recover instead of leaving the error screen visible",
            )
        finally:
            context.close()


    def test_openfreemap_live_map_manual_pan_resumes_after_last_drag(self):
        context = self.browser.new_context()
        page = context.new_page()
        page_errors = []
        model_asset_requests = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on(
            "request",
            lambda request: model_asset_requests.append(request.url)
            if request.url.endswith(".glb") else None,
        )
        try:
            self.login(page, "e2e-site-admin")
            page.route(
                "**/api/site-settings/",
                lambda route: route.fulfill(json={
                    "map_provider": "openfreemap-leaflet",
                    "map_refresh_interval_seconds": 300,
                }),
            )
            page.route(
                "**/api/devices/map-positions/**",
                lambda route: route.fulfill(json=[{
                    "device_id": 98765,
                    "imei": "E2E-LIVE-MAP-VEHICLE",
                    "vehicle_plate": "77الف777",
                    "latitude": 35.0,
                    "longitude": 51.0,
                    "has_position": True,
                    "position_is_current": True,
                    "status": "moving",
                    "connection_status": "online",
                    "heading": 90,
                    "speed": 32.0,
                    "attributes": {},
                }]),
            )
            page.route(
                "https://tiles.openfreemap.org/styles/liberty",
                lambda route: route.fulfill(
                    status=200,
                    content_type="application/json",
                    headers={"Access-Control-Allow-Origin": "*"},
                    json={
                        "version": 8,
                        "name": "SANA live-map drag test",
                        "sources": {},
                        "layers": [{
                            "id": "background",
                            "type": "background",
                            "paint": {"background-color": "#e5e7eb"},
                        }],
                    },
                ),
            )
            page.goto(f"{BASE_URL}/panel/map", wait_until="domcontentloaded")
            canvas = page.locator(".maplibregl-canvas")
            canvas.wait_for(state="visible", timeout=20000)
            map_root = page.locator('[data-map-ready="true"]')
            map_root.wait_for(state="visible", timeout=20000)
            page.wait_for_function(
                "() => document.querySelector('[data-map-ready=true]')?.getAttribute('data-vehicle-model') === 'realistic-modern-car-glb'",
                timeout=10000,
            )
            self.assertEqual(
                map_root.get_attribute("data-vehicle-model"),
                "realistic-modern-car-glb",
                "The live OpenFreeMap vehicle marker must load the self-hosted GLB model",
            )
            self.assertEqual(len(model_asset_requests), 1)
            self.assertTrue(
                model_asset_requests[0].startswith(f"{BASE_URL}/assets/"),
                "The 3D vehicle model must be served from SANA's own frontend origin",
            )
            page.get_by_test_id("live-map-device-row").click()
            page.wait_for_function(
                "() => document.querySelector('[data-map-ready=true]')?.getAttribute('data-vehicle-model-count') === '1'",
                timeout=5000,
            )
            page.wait_for_timeout(400)
            canvas_bounds = canvas.bounding_box()
            self.assertIsNotNone(canvas_bounds)
            page.mouse.click(
                canvas_bounds["x"] + canvas_bounds["width"] / 2,
                canvas_bounds["y"] + canvas_bounds["height"] / 2,
            )
            popup = page.locator(".maplibregl-popup-content")
            popup.wait_for(state="visible", timeout=5000)
            popup_text = popup.inner_text().translate(
                str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
            )
            self.assertIn("E2E-LIVE-MAP-VEHICLE", popup_text)

            def drag_map():
                bounds = canvas.bounding_box()
                self.assertIsNotNone(bounds)
                start_x = bounds["x"] + bounds["width"] * 0.52
                start_y = bounds["y"] + bounds["height"] * 0.55
                map_container = page.locator('[data-map-ready="true"]')
                moves_before = int(map_container.get_attribute("data-manual-drag-moves") or 0)
                page.mouse.move(start_x, start_y)
                page.mouse.down()
                page.mouse.move(start_x + 20, start_y + 8, steps=2)
                page.wait_for_timeout(100)
                # Keep the mouse button held while several further pointer
                # movements arrive; stopping the MapLibre gesture on dragstart
                # would prevent these drag events from being emitted.
                page.mouse.move(start_x + 110, start_y + 45, steps=8)
                page.wait_for_timeout(100)
                moves_after = int(map_container.get_attribute("data-manual-drag-moves") or 0)
                self.assertGreaterEqual(
                    moves_after - moves_before,
                    4,
                    "The map must continue emitting drag events while the mouse is held",
                )
                page.mouse.up()

            drag_map()
            page.wait_for_function(
                "() => document.querySelector('[data-map-ready=true]')?.getAttribute('data-follow-suspended') === 'true'",
                timeout=3000,
            )
            # A second manual pan restarts the full ten-second idle window.
            page.wait_for_timeout(2000)
            drag_map()
            page.wait_for_function(
                "() => document.querySelector('[data-map-ready=true]')?.getAttribute('data-follow-suspended') === 'true'",
                timeout=3000,
            )
            page.wait_for_timeout(8000)
            self.assertEqual(
                page.locator('[data-map-ready="true"]').get_attribute("data-follow-suspended"),
                "true",
                "The follow timer must restart after the most recent drag ends",
            )
            page.wait_for_function(
                "() => document.querySelector('[data-map-ready=true]')?.getAttribute('data-follow-suspended') === 'false'",
                timeout=4000,
            )
            # Live GPS follow must not clamp a user's manual zoom back to 14.
            page.mouse.wheel(0, 1100)
            page.wait_for_function(
                "() => Number(document.querySelector('[data-map-ready=true]')?.getAttribute('data-camera-zoom')) < 14",
                timeout=4000,
            )
            zoomed_out = float(page.locator('[data-map-ready="true"]').get_attribute("data-camera-zoom"))
            self.assertLess(zoomed_out, 14)
            page.mouse.wheel(0, -1800)
            page.wait_for_function(
                "() => Number(document.querySelector('[data-map-ready=true]')?.getAttribute('data-camera-zoom')) > 14",
                timeout=4000,
            )
            self.assertEqual(page_errors, [])
        finally:
            context.close()


    def test_openfreemap_live_map_continuous_touch_pan(self):
        # Exercise the same MapLibre gesture path on a touch-only mobile
        # viewport, rather than relying on desktop mouse emulation.
        context = self.browser.new_context(
            viewport={"width": 390, "height": 844},
            screen={"width": 390, "height": 844},
            device_scale_factor=2,
            is_mobile=True,
            has_touch=True,
        )
        page = context.new_page()
        page_errors = []
        model_asset_requests = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on(
            "request",
            lambda request: model_asset_requests.append(request.url)
            if request.url.endswith(".glb") else None,
        )
        try:
            self.login(page, "e2e-site-admin")
            page.route(
                "**/api/site-settings/",
                lambda route: route.fulfill(json={
                    "map_provider": "openfreemap-leaflet",
                    "map_refresh_interval_seconds": 300,
                }),
            )
            page.route(
                "**/api/devices/map-positions/*",
                lambda route: route.fulfill(json=[{
                    "device_id": 98766,
                    "imei": "E2E-MOBILE-LIVE-MAP-VEHICLE",
                    "vehicle_plate": "88ب888",
                    "latitude": 35.0,
                    "longitude": 51.0,
                    "has_position": True,
                    "position_is_current": True,
                    "status": "moving",
                    "connection_status": "online",
                    "heading": 90,
                    "speed": 32.0,
                    "attributes": {},
                }]),
            )
            page.route(
                "https://tiles.openfreemap.org/styles/liberty",
                lambda route: route.fulfill(
                    status=200,
                    content_type="application/json",
                    headers={"Access-Control-Allow-Origin": "*"},
                    json={
                        "version": 8,
                        "name": "SANA mobile touch drag test",
                        "sources": {},
                        "layers": [{
                            "id": "background",
                            "type": "background",
                            "paint": {"background-color": "#e5e7eb"},
                        }],
                    },
                ),
            )
            page.goto(f"{BASE_URL}/panel/map", wait_until="domcontentloaded")
            canvas = page.locator(".maplibregl-canvas")
            canvas.wait_for(state="visible", timeout=20000)
            map_root = page.locator('[data-map-ready="true"]')
            map_root.wait_for(state="visible", timeout=20000)
            page.wait_for_function(
                "() => document.querySelector('[data-map-ready=true]')?.getAttribute('data-vehicle-model') === 'realistic-modern-car-glb'",
                timeout=10000,
            )
            self.assertEqual(
                map_root.get_attribute("data-vehicle-model"),
                "realistic-modern-car-glb",
                "The mobile live map must load the same self-hosted GLB vehicle model",
            )
            self.assertEqual(len(model_asset_requests), 1)
            self.assertTrue(
                model_asset_requests[0].startswith(f"{BASE_URL}/assets/"),
                "The mobile 3D vehicle model must be served from SANA's own frontend origin",
            )
            page.wait_for_function(
                "() => document.querySelector('[data-map-ready=true]')?.getAttribute('data-vehicle-model-count') === '1'",
                timeout=5000,
            )
            # On narrow mobile layouts the device list can be outside the
            # viewport; selecting a vehicle is not required to test the
            # map's manual touch-pan gesture or follow-suspension handler.
            canvas.scroll_into_view_if_needed()
            page.wait_for_timeout(300)

            bounds = canvas.bounding_box()
            self.assertIsNotNone(bounds)
            start_x = bounds["x"] + bounds["width"] * 0.52
            start_y = bounds["y"] + bounds["height"] * 0.55
            map_container = page.locator('[data-map-ready="true"]')
            moves_before = int(map_container.get_attribute("data-manual-drag-moves") or 0)
            cdp = context.new_cdp_session(page)
            cdp.send("Input.dispatchTouchEvent", {
                "type": "touchStart",
                "touchPoints": [{"x": start_x, "y": start_y, "id": 1}],
            })
            try:
                # Keep one finger down while moving through multiple touch
                # updates, matching a real continuous pan on phones/tablets.
                for step in range(1, 9):
                    cdp.send("Input.dispatchTouchEvent", {
                        "type": "touchMove",
                        "touchPoints": [{
                            "x": start_x + step * 14,
                            "y": start_y + step * 6,
                            "id": 1,
                        }],
                    })
                    page.wait_for_timeout(35)
                page.wait_for_function(
                    "() => Number(document.querySelector('[data-map-ready=true]')"
                    "?.getAttribute('data-manual-drag-moves') || 0) >= "
                    + str(moves_before + 4),
                    timeout=3000,
                )
                moves_after = int(map_container.get_attribute("data-manual-drag-moves") or 0)
                self.assertGreaterEqual(
                    moves_after - moves_before,
                    4,
                    "The map must continue emitting drag events during a held touch gesture",
                )
                self.assertEqual(
                    map_container.get_attribute("data-follow-suspended"),
                    "true",
                    "A touch pan must suspend automatic camera follow",
                )
            finally:
                cdp.send("Input.dispatchTouchEvent", {
                    "type": "touchEnd",
                    "touchPoints": [],
                })
                cdp.detach()
            # A two-finger pinch must zoom freely while live follow is active.
            zoom_cdp = context.new_cdp_session(page)
            center_x = bounds["x"] + bounds["width"] / 2
            center_y = bounds["y"] + bounds["height"] / 2
            zoom_cdp.send("Input.dispatchTouchEvent", {
                "type": "touchStart",
                "touchPoints": [
                    {"x": center_x - 60, "y": center_y, "id": 1},
                    {"x": center_x + 60, "y": center_y, "id": 2},
                ],
            })
            try:
                for step in range(1, 7):
                    spread = 60 - step * 7
                    zoom_cdp.send("Input.dispatchTouchEvent", {
                        "type": "touchMove",
                        "touchPoints": [
                            {"x": center_x - spread, "y": center_y, "id": 1},
                            {"x": center_x + spread, "y": center_y, "id": 2},
                        ],
                    })
                    page.wait_for_timeout(35)
            finally:
                zoom_cdp.send("Input.dispatchTouchEvent", {
                    "type": "touchEnd",
                    "touchPoints": [],
                })
                zoom_cdp.detach()
            page.wait_for_function(
                "() => Number(document.querySelector('[data-map-ready=true]')?.getAttribute('data-camera-zoom')) < 14",
                timeout=4000,
            )
            mobile_zoomed_out = float(map_container.get_attribute("data-camera-zoom"))

            zoom_in_cdp = context.new_cdp_session(page)
            zoom_in_cdp.send("Input.dispatchTouchEvent", {
                "type": "touchStart",
                "touchPoints": [
                    {"x": center_x - 18, "y": center_y, "id": 1},
                    {"x": center_x + 18, "y": center_y, "id": 2},
                ],
            })
            try:
                for step in range(1, 7):
                    spread = 18 + step * 7
                    zoom_in_cdp.send("Input.dispatchTouchEvent", {
                        "type": "touchMove",
                        "touchPoints": [
                            {"x": center_x - spread, "y": center_y, "id": 1},
                            {"x": center_x + spread, "y": center_y, "id": 2},
                        ],
                    })
                    page.wait_for_timeout(35)
            finally:
                zoom_in_cdp.send("Input.dispatchTouchEvent", {
                    "type": "touchEnd",
                    "touchPoints": [],
                })
                zoom_in_cdp.detach()
            page.wait_for_function(
                "() => Number(document.querySelector('[data-map-ready=true]')?.getAttribute('data-camera-zoom')) > "
                + str(mobile_zoomed_out),
                timeout=4000,
            )
            self.assertEqual(page_errors, [])
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
