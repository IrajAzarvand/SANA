"""Browser E2E coverage for shared panel component accessibility and keyboard use."""
import os
import unittest

from playwright.sync_api import sync_playwright


BASE_URL = os.environ.get("SANA_E2E_BASE_URL", "http://127.0.0.1:4173").rstrip("/")
PASSWORD = "E2E-Test-Only-Password-123!"


class SharedComponentsAccessibilityE2ETests(unittest.TestCase):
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
        page.wait_for_url(f"{BASE_URL}/panel/dashboard", timeout=15000)

    def test_select_date_picker_action_menu_and_user_combobox_accessibility(self):
        context = self.browser.new_context()
        page = context.new_page()

        try:
            self.login(page)

            # Select: resolve the native control through its visible label's
            # htmlFor association. A global company filter has a similar
            # accessible name, so get_by_label("شرکت") is intentionally avoided.
            page.goto(f"{BASE_URL}/panel/branches", wait_until="domcontentloaded")
            page.get_by_role("heading", name="شعبه‌ها", exact=True).wait_for(
                state="visible", timeout=15000
            )
            page.get_by_role("button", name="افزودن شعبه", exact=True).click()
            organization_label = page.locator("label[for]").filter(has_text="شرکت").last
            organization_label.wait_for(state="visible", timeout=10000)
            organization_select_id = organization_label.get_attribute("for")
            self.assertTrue(organization_select_id, "Company label must reference a control.")
            organization_select = page.locator(
                f'select[id="{organization_select_id}"]'
            )
            organization_select.wait_for(state="visible", timeout=10000)
            self.assertTrue(
                organization_select.evaluate("(element) => element.required"),
                "Required must be applied to the native select element.",
            )
            self.assertTrue(
                organization_select.evaluate(
                    "(element) => element.labels.length === 1 && element.labels[0].htmlFor === element.id"
                ),
                "Select label must reference its native control.",
            )
            page.get_by_role("button", name="انصراف", exact=True).click()

            # ActionMenu: arrow-key opening focuses the first item, Home/End
            # navigate the menu, and Escape restores focus to its trigger.
            menu_trigger = page.get_by_role("button", name="نمایش عملیات").first
            menu_trigger.focus()
            menu_trigger.press("ArrowDown")
            menu = page.get_by_role("menu", name="عملیات")
            menu.wait_for(state="visible", timeout=10000)
            menu_items = menu.get_by_role("menuitem")
            self.assertGreaterEqual(menu_items.count(), 2)
            self.assertTrue(
                menu_items.first.evaluate("(element) => element === document.activeElement"),
                "Opening the menu with ArrowDown must focus its first enabled item.",
            )
            menu_items.first.press("End")
            self.assertTrue(
                menu_items.last.evaluate("(element) => element === document.activeElement"),
                "End must focus the last menu item.",
            )
            menu_items.last.press("ArrowUp")
            self.assertTrue(
                menu_items.nth(menu_items.count() - 2).evaluate(
                    "(element) => element === document.activeElement"
                ),
                "ArrowUp must move focus to the previous menu item.",
            )
            page.keyboard.press("Escape")
            menu.wait_for(state="hidden", timeout=5000)
            self.assertTrue(
                menu_trigger.evaluate("(element) => element === document.activeElement"),
                "Escape must return focus to the menu trigger.",
            )

            # JalaliDatePicker: the visible label resolves to its input, and
            # its calendar trigger exposes a named dialog with named controls.
            page.goto(f"{BASE_URL}/panel/drivers", wait_until="domcontentloaded")
            page.get_by_role("heading", name="رانندگان", exact=True).wait_for(
                state="visible", timeout=15000
            )
            page.get_by_role("button", name="افزودن راننده", exact=True).click()
            date_input = page.get_by_label("تاریخ انقضا", exact=False)
            date_input.wait_for(state="visible", timeout=10000)
            page.get_by_role("button", name="باز کردن تقویم").click()
            calendar = page.get_by_role("dialog", name="تقویم انتخاب تاریخ")
            calendar.wait_for(state="visible", timeout=5000)
            calendar.get_by_role("button", name="ماه بعد", exact=True).click()
            calendar.get_by_role("button", name="بستن", exact=True).click()
            calendar.wait_for(state="hidden", timeout=5000)

            # UserComboBox: a real option can be navigated to and selected
            # using only the keyboard, with the active descendant announced.
            page.goto(f"{BASE_URL}/panel/subscriptions/new", wait_until="domcontentloaded")
            page.get_by_role("button", name="مرحله بعد", exact=True).click()
            username = page.get_by_role("combobox", name="نام کاربری", exact=True)
            username.wait_for(state="visible", timeout=10000)
            # Opening the combobox loads the account-type-scoped user list.
            # Verify the API fixture before asserting the rendered option so
            # backend visibility and frontend filtering failures are distinct.
            with page.expect_response(
                lambda response: response.request.method == "GET"
                and response.url.split("?")[0].endswith("/api/users/")
                and "account_type=organization" in response.url
            ) as users_response_info:
                username.focus()
            users_response = users_response_info.value
            self.assertEqual(users_response.status, 200, users_response.text())
            users_payload = users_response.json()
            users_results = users_payload if isinstance(users_payload, list) else users_payload.get("results", [])
            self.assertTrue(
                any(user.get("username") == "e2e-wizard-main-user" for user in users_results),
                f"Expected wizard manager fixture in /api/users/ response; received usernames: "
                f"{[user.get('username') for user in users_results]}",
            )
            username.fill("e2e-wizard-main-user")
            option = page.locator('[data-user-combobox-option="e2e-wizard-main-user"]')
            option.wait_for(state="visible", timeout=15000)
            username.press("ArrowDown")
            self.assertTrue(username.get_attribute("aria-activedescendant"))
            self.assertEqual(
                option.get_attribute("aria-selected"),
                "false",
                "Keyboard focus must not mark an unselected user as selected before Enter.",
            )
            username.press("Enter")
            self.assertEqual(username.input_value(), "e2e-wizard-main-user")
            self.assertEqual(username.get_attribute("aria-expanded"), "false")
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
