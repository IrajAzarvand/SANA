"""Responsive browser smoke tests for mobile, tablet, and desktop panel layouts."""
import json
import os
import unittest

from playwright.sync_api import sync_playwright


BASE_URL = os.environ.get("SANA_E2E_BASE_URL", "http://127.0.0.1:4173").rstrip("/")
PASSWORD = "E2E-Test-Only-Password-123!"

VIEWPORTS = (
    ("mobile-narrow", 320, 720),
    ("mobile", 390, 844),
    ("tablet", 768, 1024),
    ("tablet-landscape", 1024, 900),
    ("desktop", 1280, 900),
    ("desktop-wide", 1440, 1000),
    ("desktop-large", 1920, 1080),
)

ROUTES = (
    ("/panel/dashboard", "داشبورد"),
    ("/panel/devices", "دستگاه‌ها"),
    ("/panel/vehicles", "خودروها"),
    ("/panel/drivers", "رانندگان"),
    ("/panel/companies", "شرکت‌ها"),
    ("/panel/branches", "شعب"),
    ("/panel/users", "کاربران"),
    ("/panel/subscriptions", "قراردادها"),
    ("/panel/settings", "تنظیمات"),
    ("/panel/reports", "گزارش‌ها"),
    ("/panel/reports/trips", "گزارش سفرها"),
    ("/panel/reports/live-logs", "گزارش زنده"),
    ("/panel/alerts", "هشدارها"),
    ("/panel/announcements", "اطلاعیه‌ها"),
    ("/panel/subscriptions/new", "قرارداد جدید"),
    ("/panel/map", "نقشه"),
)


class ResponsivePanelE2ETests(unittest.TestCase):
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
        page.locator("header").first.wait_for(state="visible", timeout=10000)

    def assert_no_horizontal_page_overflow(self, page, label):
        measurements = page.evaluate(
            """() => {
                const main = document.querySelector("main");
                return {
                    viewport: window.innerWidth,
                    document: document.documentElement.scrollWidth,
                    body: document.body.scrollWidth,
                    mainClient: main?.clientWidth ?? 0,
                    mainScroll: main?.scrollWidth ?? 0,
                };
            }"""
        )
        self.assertLessEqual(
            measurements["document"],
            measurements["viewport"],
            f"{label}: document overflowed horizontally: {measurements}",
        )
        self.assertLessEqual(
            measurements["body"],
            measurements["viewport"],
            f"{label}: body overflowed horizontally: {measurements}",
        )
        self.assertLessEqual(
            measurements["mainScroll"],
            measurements["mainClient"] + 1,
            f"{label}: main content overflowed instead of containing wide content: {measurements}",
        )

    def assert_live_map_workspace(self, page, viewport_name, width):
        workspace = page.get_by_test_id("live-map-workspace")
        workspace.wait_for(state="visible", timeout=10000)
        workspace_box = workspace.bounding_box()
        self.assertIsNotNone(workspace_box, f"{viewport_name}: live map workspace must be rendered.")
        self.assertGreaterEqual(workspace_box["height"], 420, f"{viewport_name}: map workspace is too short: {workspace_box}")
        self.assertGreater(workspace_box["width"], 0)

        panel = page.get_by_test_id("live-device-panel")
        if width < 1024:
            toggle = page.locator('[aria-controls="live-device-list"]')
            toggle.wait_for(state="visible", timeout=5000)
            toggle_box = toggle.bounding_box()
            self.assertIsNotNone(toggle_box)
            if width < 1024:
                page.touchscreen.tap(
                    toggle_box["x"] + toggle_box["width"] / 2,
                    toggle_box["y"] + toggle_box["height"] / 2,
                )
            else:
                toggle.click()
            page.wait_for_timeout(250)

        panel_box = panel.bounding_box()
        self.assertIsNotNone(panel_box, f"{viewport_name}: device list panel must be rendered.")
        self.assertGreater(panel_box["height"], 220, f"{viewport_name}: device list panel is too short: {panel_box}")
        self.assertAlmostEqual(panel_box["y"], workspace_box["y"] + 12, delta=3)
        self.assertAlmostEqual(panel_box["x"] + panel_box["width"], workspace_box["x"] + workspace_box["width"] - 12, delta=3)
        self.assertGreaterEqual(panel_box["x"], workspace_box["x"] - 1, f"{viewport_name}: device panel starts outside workspace: {panel_box}")
        self.assertLessEqual(panel_box["x"] + panel_box["width"], workspace_box["x"] + workspace_box["width"] + 1, f"{viewport_name}: device panel exceeds workspace: {panel_box}")
        self.assertGreaterEqual(panel_box["y"], workspace_box["y"] - 1, f"{viewport_name}: device panel starts above workspace: {panel_box}")
        self.assertLessEqual(panel_box["y"] + panel_box["height"], workspace_box["y"] + workspace_box["height"] + 1, f"{viewport_name}: device panel exceeds workspace: {panel_box}")

        self.assertEqual(
            page.get_by_test_id("live-map-summary").count(),
            0,
            f"{viewport_name}: standalone device-statistics cards must be removed.",
        )
        filters = panel.get_by_test_id("live-map-status-filters")
        self.assertEqual(filters.count(), 1, f"{viewport_name}: status filters must appear once.")
        expected_filters = ("all", "online", "moving", "stopped", "offline", "unknown")
        self.assertEqual(
            filters.locator("button").count(),
            len(expected_filters),
            f"{viewport_name}: each status must have exactly one combined filter/count button.",
        )
        for status in expected_filters:
            filter_button = panel.get_by_test_id(f"live-map-status-filter-{status}")
            self.assertEqual(filter_button.count(), 1, f"{viewport_name}: missing {status} filter.")
            self.assertEqual(
                filter_button.get_by_test_id("live-map-status-count").count(),
                1,
                f"{viewport_name}: {status} filter must show its count inline.",
            )
        scroll_region = panel.get_by_test_id("live-device-scroll-region")
        scroll_metrics = scroll_region.evaluate("element => ({clientHeight: element.clientHeight, scrollHeight: element.scrollHeight, overflowY: getComputedStyle(element).overflowY})")
        self.assertGreater(scroll_metrics["clientHeight"], 40, f"{viewport_name}: no usable device-list height: {scroll_metrics}")
        self.assertEqual(scroll_metrics["overflowY"], "auto")
        self.assertGreater(scroll_metrics["scrollHeight"], scroll_metrics["clientHeight"], f"{viewport_name}: list is not scrollable: {scroll_metrics}")
        first_device_row = scroll_region.get_by_test_id("live-map-device-row").first
        metadata_grid = first_device_row.get_by_test_id("live-map-device-metadata")
        self.assertEqual(metadata_grid.count(), 1, f"{viewport_name}: compact device metadata must render.")
        self.assertEqual(
            metadata_grid.evaluate("element => getComputedStyle(element).gridTemplateColumns.split(' ').length"),
            2,
            f"{viewport_name}: device metadata must use two columns.",
        )
        for label in ("شعبه", "نام راننده", "پلاک خودرو"):
            self.assertEqual(
                metadata_grid.get_by_text(label, exact=True).count(),
                1,
                f"{viewport_name}: missing device metadata field {label}.",
            )
        self.assertEqual(
            metadata_grid.get_by_text("IMEI", exact=True).count(),
            0,
            f"{viewport_name}: IMEI must not be repeated in the card body.",
        )
        self.assertEqual(
            first_device_row.get_by_text("359000000000000", exact=True).count(),
            1,
            f"{viewport_name}: the card title must identify the device by IMEI.",
        )
        self.assertEqual(
            first_device_row.get_by_text("متصل", exact=True).count(),
            1,
            f"{viewport_name}: connection state must appear in the device row header.",
        )
        search_input = panel.get_by_label("جست‌وجوی دستگاه")
        search_box = search_input.bounding_box()
        self.assertIsNotNone(search_box, f"{viewport_name}: device search must be visible.")
        if viewport_name != "desktop":
            hit_test = page.evaluate(
                """({x, y}) => {
                    const hit = document.elementFromPoint(x, y);
                    const panel = document.querySelector("#live-device-list");
                    return Boolean(hit && panel && panel.contains(hit));
                }""",
                {"x": search_box["x"] + search_box["width"] / 2,
                 "y": search_box["y"] + search_box["height"] / 2},
            )
            self.assertTrue(
                hit_test,
                f"{viewport_name}: the map is intercepting touches intended for the device panel.",
            )
            page.touchscreen.tap(
                search_box["x"] + search_box["width"] / 2,
                search_box["y"] + search_box["height"] / 2,
            )
            page.keyboard.type("touch-test")
        else:
            search_input.fill("touch-test")
        self.assertEqual(
            search_input.input_value(),
            "touch-test",
            f"{viewport_name}: device search must accept user input.",
        )
        search_input.fill("")

        all_filter = panel.get_by_test_id("live-map-status-filter-all")
        self.assertEqual(all_filter.get_attribute("aria-pressed"), "true")
        offline_filter = panel.get_by_test_id("live-map-status-filter-offline")
        offline_filter.scroll_into_view_if_needed()
        offline_box = offline_filter.bounding_box()
        self.assertIsNotNone(offline_box)
        if viewport_name != "desktop":
            page.touchscreen.tap(
                offline_box["x"] + offline_box["width"] / 2,
                offline_box["y"] + offline_box["height"] / 2,
            )
        else:
            offline_filter.click()
        self.assertEqual(
            offline_filter.get_attribute("aria-pressed"),
            "true",
            f"{viewport_name}: status buttons must act as filters.",
        )
        branch_groups = scroll_region.get_by_test_id("live-map-branch-group")
        self.assertEqual(
            branch_groups.count(), 1,
            f"{viewport_name}: branches without offline devices must be hidden.",
        )
        self.assertEqual(branch_groups.first.get_attribute("data-branch-id"), "202")
        self.assertEqual(
            scroll_region.get_by_test_id("live-map-device-row").count(), 8,
            f"{viewport_name}: offline filter must show only matching branch devices.",
        )
        all_filter.scroll_into_view_if_needed()
        all_box = all_filter.bounding_box()
        if viewport_name != "desktop":
            page.touchscreen.tap(
                all_box["x"] + all_box["width"] / 2,
                all_box["y"] + all_box["height"] / 2,
            )
        else:
            all_filter.click()
        self.assertEqual(all_filter.get_attribute("aria-pressed"), "true")
        self.assertEqual(
            scroll_region.get_by_test_id("live-map-branch-group").count(), 3,
            f"{viewport_name}: all non-empty company branches must be grouped.",
        )
        first_branch_toggle = scroll_region.get_by_test_id("live-map-branch-toggle").first
        first_branch_id = first_branch_toggle.get_attribute("data-branch-id")
        first_branch_group = scroll_region.locator(
            f'[data-testid="live-map-branch-group"][data-branch-id="{first_branch_id}"]'
        )
        first_branch_device_list = first_branch_group.get_by_test_id("live-map-branch-device-list")
        self.assertEqual(first_branch_toggle.get_attribute("aria-expanded"), "true")
        self.assertTrue(first_branch_device_list.is_visible())
        first_branch_toggle.click()
        self.assertEqual(first_branch_toggle.get_attribute("aria-expanded"), "false")
        self.assertTrue(
            first_branch_device_list.is_hidden(),
            f"{viewport_name}: collapsing a branch must hide its device list.",
        )
        self.assertEqual(
            scroll_region.get_by_test_id("live-map-device-row").count(), 24,
            f"{viewport_name}: collapsing a branch must not remove other branch data.",
        )
        for branch_index in range(1, branch_groups.count()):
            self.assertTrue(
                branch_groups.nth(branch_index).get_by_test_id(
                    "live-map-branch-device-list"
                ).is_visible(),
                f"{viewport_name}: collapsing one branch must leave other branches expanded.",
            )
        first_branch_toggle.click()
        self.assertEqual(first_branch_toggle.get_attribute("aria-expanded"), "true")
        self.assertTrue(first_branch_device_list.is_visible())
        self.assertEqual(
            scroll_region.get_by_test_id("live-map-device-row").count(), 24,
            f"{viewport_name}: expanding a branch must keep all devices available.",
        )
        online_filter = panel.get_by_test_id("live-map-status-filter-online")
        online_filter.scroll_into_view_if_needed()
        online_box = online_filter.bounding_box()
        self.assertIsNotNone(online_box)
        if viewport_name != "desktop":
            page.touchscreen.tap(
                online_box["x"] + online_box["width"] / 2,
                online_box["y"] + online_box["height"] / 2,
            )
        else:
            online_filter.click()
        self.assertEqual(online_filter.get_attribute("aria-pressed"), "true")
        self.assertEqual(
            {branch_groups.nth(index).get_attribute("data-branch-id") for index in range(branch_groups.count())},
            {"101", "303"},
            f"{viewport_name}: online filter must hide branches with no online devices.",
        )
        self.assertEqual(
            scroll_region.get_by_test_id("live-map-device-row").count(), 12,
            f"{viewport_name}: online filter must include moving and stopped devices only.",
        )
        all_filter.scroll_into_view_if_needed()
        all_box = all_filter.bounding_box()
        if viewport_name != "desktop":
            page.touchscreen.tap(
                all_box["x"] + all_box["width"] / 2,
                all_box["y"] + all_box["height"] / 2,
            )
        else:
            all_filter.click()
        self.assertEqual(all_filter.get_attribute("aria-pressed"), "true")
        rows = scroll_region.get_by_test_id("live-map-device-row")
        self.assertEqual(rows.count(), 24, f"{viewport_name}: mocked device rows did not render.")
        last_device = rows.last
        last_device.scroll_into_view_if_needed()
        last_device.click()
        if width < 1024:
            toggle = page.locator('[aria-controls="live-device-list"]')
            toggle.wait_for(state="visible", timeout=5000)
            toggle.click()
        self.assertIn("border-brand-400/50", last_device.get_attribute("class"))
        if width < 640:
            panel.get_by_role("button", name="بستن فهرست دستگاه‌ها").click()
            details = page.get_by_test_id("live-device-details-panel")
            details.wait_for(state="visible", timeout=5000)
            details_box = details.bounding_box()
            self.assertIsNotNone(details_box, f"{viewport_name}: selected device details must be rendered.")
            self.assertAlmostEqual(
                details_box["y"] + details_box["height"],
                workspace_box["y"] + workspace_box["height"] - 12,
                delta=2,
                msg=f"{viewport_name}: device details must sit near the bottom edge of the map: {details_box}",
            )
            self.assertGreater(
                details_box["y"],
                workspace_box["y"] + workspace_box["height"] / 2,
                f"{viewport_name}: device details must not float in the middle of the map: {details_box}",
            )
        self.assertEqual(
            page.get_by_test_id("live-map-top-controls").count(),
            0,
            f"{viewport_name}: live map provider selector must be removed from the map page.",
        )
        self.assertEqual(
            page.get_by_label("انتخاب ارائه‌دهنده نقشه").count(),
            0,
            f"{viewport_name}: map provider selection must remain in settings only.",
        )
        self.assertEqual(
            page.get_by_test_id("live-map-controls").count(),
            0,
            f"{viewport_name}: the old bottom map controls must be removed.",
        )

    def assert_table_action_columns_remain_visible(self, page, label):
        tables = page.locator("main .overflow-x-auto > table")
        for index in range(tables.count()):
            table = tables.nth(index)
            button = table.locator(
                "tbody button[aria-label='نمایش عملیات']"
            ).first
            if button.count() == 0:
                continue

            for scroll_position in ("start", "middle", "end"):
                button.evaluate(
                    """(element, position) => {
                        const wrapper = element.closest(".overflow-x-auto");
                        if (!wrapper) return;
                        const maxScroll = Math.max(
                            0, wrapper.scrollWidth - wrapper.clientWidth
                        );
                        const offsets = {
                            start: 0,
                            middle: -Math.ceil(maxScroll / 2),
                            end: -maxScroll,
                        };
                        wrapper.scrollLeft = offsets[position];
                    }""",
                    scroll_position,
                )
                bounds = button.evaluate(
                    """element => {
                        const rect = element.getBoundingClientRect();
                        const wrapper = element.closest(".overflow-x-auto");
                        const wrapperRect = wrapper.getBoundingClientRect();
                        return {
                            buttonLeft: rect.left,
                            buttonRight: rect.right,
                            wrapperLeft: wrapperRect.left,
                            wrapperRight: wrapperRect.right,
                        };
                    }"""
                )
                self.assertGreaterEqual(
                    bounds["buttonLeft"], bounds["wrapperLeft"] - 1,
                    f"{label}: row action button is clipped on {scroll_position}: {bounds}",
                )
                self.assertLessEqual(
                    bounds["buttonRight"], bounds["wrapperRight"] + 1,
                    f"{label}: row action button is clipped on {scroll_position}: {bounds}",
                )

    def test_live_logs_capture_start_stop_preserves_react_dom(self):
        context = self.browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        browser_errors = []
        page.on("pageerror", lambda error: browser_errors.append(str(error)))
        page.route(
            "**/gps-monitor/logs/**",
            lambda route: route.fulfill(
                status=200,
                headers={"content-type": "text/event-stream; charset=utf-8"},
                body='data: {"kind":"status","source":"network","status":"live","message":"capture ready"}\n\n',
            ),
        )
        try:
            self.login(page)
            page.goto(f"{BASE_URL}/panel/reports/live-logs", wait_until="domcontentloaded")
            workspace = page.locator("main section[data-latin-digits='true']")
            workspace.wait_for(state="visible", timeout=10000)

            page.get_by_role("button", name="ترافیک پورت Traccar").click()
            page.get_by_label("شماره پورت").fill("5027")
            page.get_by_role("button", name="شروع پایش").click()
            page.get_by_role("button", name="توقف پایش").wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(100)
            page.get_by_role("button", name="توقف پایش").click()
            page.get_by_role("button", name="شروع پایش").wait_for(state="visible", timeout=5000)

            self.assertEqual(
                browser_errors,
                [],
                f"Live Logs capture start/stop must not cause React DOM errors: {browser_errors}",
            )
        finally:
            context.close()

    def test_panel_routes_and_navigation_at_mobile_tablet_and_desktop_widths(self):
        for viewport_name, width, height in VIEWPORTS:
            with self.subTest(viewport=viewport_name):
                context = self.browser.new_context(
                    viewport={"width": width, "height": height},
                    # Keep the CSS viewport exactly equal to the requested width.
                    # is_mobile=True can widen Chromium's layout viewport slightly
                    # when device emulation is enabled, making 320px assertions flaky.
                    is_mobile=False,
                    has_touch=viewport_name != "desktop",
                )
                page = context.new_page()
                browser_errors = []
                page.on("pageerror", lambda error: browser_errors.append(str(error)))
                try:
                    self.login(page)
                    self.assert_no_horizontal_page_overflow(page, f"{viewport_name} dashboard")

                    notification_button = page.locator('header button[aria-label^="اعلان‌ها"]')
                    notification_button.wait_for(state="visible", timeout=5000)
                    notification_button.click()
                    notification_panel = page.get_by_role("region", name="مرکز اعلان‌ها")
                    notification_panel.wait_for(state="visible", timeout=5000)
                    notification_box = notification_panel.bounding_box()
                    self.assertIsNotNone(notification_box, f"{viewport_name}: notification panel must be rendered.")
                    self.assertGreaterEqual(
                        notification_box["x"], 0,
                        f"{viewport_name}: notification panel starts outside the viewport: {notification_box}",
                    )
                    self.assertLessEqual(
                        notification_box["x"] + notification_box["width"], width + 1,
                        f"{viewport_name}: notification panel exceeds viewport width: {notification_box}",
                    )
                    self.assertGreaterEqual(
                        notification_box["y"], 0,
                        f"{viewport_name}: notification panel starts above the viewport: {notification_box}",
                    )
                    self.assertLessEqual(
                        notification_box["y"] + notification_box["height"], height + 1,
                        f"{viewport_name}: notification panel exceeds viewport height: {notification_box}",
                    )
                    page.get_by_test_id("notification-backdrop").click(position={"x": 5, "y": 5})

                    if viewport_name in {"mobile", "mobile-narrow", "tablet"}:
                        menu_button = page.get_by_role("button", name="باز کردن منو", exact=True)
                        menu_button.wait_for(state="visible", timeout=5000)
                        menu_button.click()
                        sidebar = page.locator("aside").first
                        page.wait_for_function(
                            """() => {
                                const box = document.querySelector("aside")?.getBoundingClientRect();
                                return Boolean(box && box.left >= 0 && box.right <= window.innerWidth + 1);
                            }""",
                            timeout=5000,
                        )
                        sidebar_box = sidebar.bounding_box()
                        self.assertIsNotNone(sidebar_box, "Mobile/tablet sidebar must be rendered.")
                        self.assertGreaterEqual(
                            sidebar_box["x"], 0,
                            f"{viewport_name}: opened sidebar starts outside the viewport: {sidebar_box}",
                        )
                        self.assertLessEqual(
                            sidebar_box["x"] + sidebar_box["width"],
                            page.evaluate("window.innerWidth") + 1,
                            f"{viewport_name}: opened sidebar exceeds viewport width: {sidebar_box}",
                        )
                        sidebar.locator('button[aria-label="گزارش‌ها"]').click()
                        mobile_reports_link = sidebar.get_by_role("link", name="گزارش مسیرها", exact=True)
                        self.assertTrue(mobile_reports_link.is_visible(), f"{viewport_name}: tapping reports must expand its inline submenu")
                        mobile_reports_link.click()
                        page.wait_for_url(f"{BASE_URL}/panel/reports/trips", timeout=10000)
                        menu_button.click()
                        page.get_by_role("link", name="همه دستگاه‌ها", exact=True).click()
                        page.wait_for_url(f"{BASE_URL}/panel/devices", timeout=10000)
                        self.assert_no_horizontal_page_overflow(page, f"{viewport_name} devices")
                        page.wait_for_function(
                            """() => {
                                const box = document.querySelector("aside")?.getBoundingClientRect();
                                return Boolean(box && box.left >= window.innerWidth - 2);
                            }""",
                            timeout=5000,
                        )
                        closed_box = sidebar.bounding_box()
                        self.assertIsNotNone(closed_box)
                        self.assertGreaterEqual(
                            closed_box["x"], width - 2,
                            f"{viewport_name}: sidebar did not close after navigation: {closed_box}",
                        )
                    else:
                        page.get_by_role("button", name="باز کردن منو", exact=True).wait_for(
                            state="hidden", timeout=5000
                        )
                        sidebar = page.get_by_test_id("panel-sidebar")
                        self.assertTrue(sidebar.is_visible())
                        sidebar_box = sidebar.bounding_box()
                        self.assertIsNotNone(sidebar_box)
                        self.assertAlmostEqual(sidebar_box["width"], 64, delta=1)
                        map_icon = sidebar.locator('a[aria-label="نقشه زنده"]')
                        self.assertTrue(map_icon.is_visible())
                        self.assertFalse(map_icon.get_by_text("نقشه زنده", exact=True).is_visible())

                        # Hovering any desktop navigation item expands the full sidebar.
                        map_icon.hover()
                        page.wait_for_function(
                            """(minimumWidth) => (document.querySelector('[data-testid="panel-sidebar"]')?.getBoundingClientRect().width ?? 0) > minimumWidth""",
                            arg=sidebar_box["width"] * 3,
                            timeout=5000,
                        )
                        expanded_box = sidebar.bounding_box()
                        self.assertIsNotNone(expanded_box)
                        self.assertGreater(
                            expanded_box["width"],
                            sidebar_box["width"] * 3,
                            f"{viewport_name}: hovering a navigation item must expand the sidebar substantially: {expanded_box}",
                        )
                        self.assertTrue(map_icon.get_by_text("نقشه زنده", exact=True).is_visible())
                        self.assertEqual(sidebar.get_by_test_id("sidebar-item-tooltip").count(), 0)

                        # Leaving the complete sidebar collapses it back to icon-only mode.
                        page.mouse.move(10, height / 2)
                        page.wait_for_function(
                            """(maximumWidth) => (document.querySelector('[data-testid="panel-sidebar"]')?.getBoundingClientRect().width ?? Infinity) <= maximumWidth""",
                            arg=sidebar_box["width"] + 1,
                            timeout=5000,
                        )
                        self.assertAlmostEqual(sidebar.bounding_box()["width"], sidebar_box["width"], delta=1)
                        self.assertFalse(map_icon.get_by_text("نقشه زنده", exact=True).is_visible())

                        # Force a short desktop sidebar so the navigation must scroll
                        # independently from the fixed role/account footer.
                        sidebar.evaluate("(element) => { element.style.height = '360px'; }")
                        sidebar_box = sidebar.bounding_box()
                        nav = sidebar.get_by_test_id("sidebar-navigation")
                        nav_metrics = nav.evaluate("element => ({clientHeight: element.clientHeight, scrollHeight: element.scrollHeight, overflowY: getComputedStyle(element).overflowY, overflowX: getComputedStyle(element).overflowX})")
                        self.assertEqual(nav_metrics["overflowY"], "auto", f"{viewport_name}: main navigation must retain vertical scrolling: {nav_metrics}")
                        self.assertEqual(nav_metrics["overflowX"], "hidden", f"{viewport_name}: main navigation must not scroll horizontally: {nav_metrics}")
                        self.assertGreater(nav_metrics["scrollHeight"], nav_metrics["clientHeight"], f"{viewport_name}: short sidebar must make the main menu vertically scrollable: {nav_metrics}")
                        nav.evaluate("(element) => { element.scrollTop = element.scrollHeight; }")
                        self.assertGreater(nav.evaluate("(element) => element.scrollTop"), 0, f"{viewport_name}: menu must scroll vertically")

                        reports_button = sidebar.locator('button[aria-label="گزارش‌ها"]')
                        reports_button.hover()
                        flyout = sidebar.get_by_test_id("sidebar-flyout")
                        flyout.wait_for(state="visible", timeout=3000)
                        reports_link = flyout.get_by_role("link", name="گزارش مسیرها", exact=True)
                        self.assertTrue(reports_link.is_visible(), f"{viewport_name}: hovering reports must open its submenu")
                        reports_box = flyout.bounding_box()
                        self.assertIsNotNone(reports_box)
                        self.assertGreaterEqual(reports_box["x"], 0, f"{viewport_name}: flyout starts outside viewport: {reports_box}")
                        self.assertLessEqual(reports_box["x"] + reports_box["width"], sidebar_box["x"] + 2, f"{viewport_name}: flyout must open to the left of the sidebar: {reports_box}, sidebar={sidebar_box}")
                        self.assertGreaterEqual(reports_box["y"], 0, f"{viewport_name}: flyout starts above viewport: {reports_box}")
                        self.assertLessEqual(reports_box["y"] + reports_box["height"], height, f"{viewport_name}: flyout exceeds viewport height: {reports_box}")
                        reports_link.hover()
                        self.assertTrue(reports_link.is_visible(), f"{viewport_name}: flyout must stay open while pointer enters it")
                        map_icon.hover()
                        self.assertTrue(flyout.is_hidden(), f"{viewport_name}: moving to another primary item must close the flyout")
                        self.assertTrue(map_icon.get_by_text("نقشه زنده", exact=True).is_visible())
                        reports_button.hover()
                        flyout.wait_for(state="visible", timeout=3000)
                        reports_link = flyout.get_by_role("link", name="گزارش مسیرها", exact=True)

                        role_footer = sidebar.locator(":scope > div.border-t").last
                        self.assertTrue(role_footer.is_visible(), f"{viewport_name}: role footer must remain visible")
                        footer_box = role_footer.bounding_box()
                        self.assertIsNotNone(footer_box)
                        self.assertGreaterEqual(footer_box["y"], sidebar_box["y"], f"{viewport_name}: role footer moved outside sidebar: {footer_box}")
                        self.assertLessEqual(footer_box["y"] + footer_box["height"], sidebar_box["y"] + 360 + 1, f"{viewport_name}: role footer must remain pinned to sidebar bottom: {footer_box}")

                        reports_link.click()
                        page.wait_for_url(f"{BASE_URL}/panel/reports/trips", timeout=10000)

                    for route, heading in ROUTES:
                        if route == "/panel/map":
                            mock_positions = [
                                {
                                    "device_id": 1000 + i,
                                    "status": (
                                        ("moving", "stopped")[i % 2]
                                        if i < 8
                                        else "offline"
                                        if i < 16
                                        else ("unknown", "moving")[(i - 16) % 2]
                                    ),
                                    "connection_status": (
                                        "online"
                                        if i < 8 or (i >= 16 and (i - 16) % 2 == 1)
                                        else "offline"
                                        if i < 16
                                        else "unknown"
                                    ),
                                    "branch_id": 101 if i < 8 else 202 if i < 16 else 303,
                                    "branch_name": "شعبه مرکزی" if i < 8 else "شعبه شمال" if i < 16 else "شعبه جنوب",
                                    "vehicle_plate": f"TEST-{i + 1:03d}",
                                    "driver_name": f"راننده {i + 1}",
                                    "imei": f"359000000000{i:03d}",
                                    "phone": "",
                                    "has_position": False,
                                    "latitude": None,
                                    "longitude": None,
                                }
                                for i in range(24)
                            ]
                            page.route(
                                "**/devices/map-positions/*",
                                lambda request_route: request_route.fulfill(
                                    status=200,
                                    content_type="application/json",
                                    body=json.dumps(mock_positions),
                                ),
                            )
                        page.goto(f"{BASE_URL}{route}", wait_until="domcontentloaded")
                        try:
                            page.locator("header").first.wait_for(state="visible", timeout=10000)
                        except Exception as error:
                            body_text = page.locator("body").inner_text(timeout=2000)[:1200]
                            raise AssertionError(
                                f"{viewport_name} {route}: panel header did not render; "
                                f"url={page.url!r}, title={page.title()!r}, "
                                f"page_errors={browser_errors!r}, body={body_text!r}"
                            ) from error
                        page.locator("main").first.wait_for(state="visible", timeout=10000)
                        self.assert_no_horizontal_page_overflow(
                            page, f"{viewport_name} {route}"
                        )
                        self.assert_table_action_columns_remain_visible(
                            page, f"{viewport_name} {route}"
                        )
                        if route == "/panel/map":
                            self.assert_live_map_workspace(page, viewport_name, width)
                        self.assertGreater(
                            page.locator("main").first.bounding_box()["width"],
                            0,
                            f"{viewport_name}: main panel has no visible width on {route}",
                        )
                finally:
                    context.close()


    def test_site_admin_live_map_groups_devices_by_company_and_personal_customer(self):
        context = self.browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        browser_errors = []
        page.on("pageerror", lambda error: browser_errors.append(str(error)))
        positions = [
            {
                "device_id": 1, "imei": "352016703005861",
                "customer_type": "organization", "organization_id": 10,
                "organization_name": "شرکت آلفا", "contract_status": "active", "branch_id": 101,
                "branch_name": "شعبه مرکزی", "connection_status": "online",
                "status": "moving", "has_position": False,
            },
            {
                "device_id": 2, "imei": "352016703005862",
                "customer_type": "organization", "organization_id": 10,
                "organization_name": "شرکت آلفا", "contract_status": "active", "branch_id": None,
                "branch_name": "بدون شعبه", "connection_status": "offline",
                "status": "offline", "has_position": False,
            },
            {
                "device_id": 3, "imei": "352016703005863",
                "customer_type": "organization", "organization_id": 20,
                "organization_name": "شرکت بتا", "contract_status": "active", "branch_id": 202,
                "branch_name": "شعبه مرکزی", "connection_status": "online",
                "status": "stopped", "has_position": False,
            },
            {
                "device_id": 4, "imei": "352016703005864",
                "customer_type": "personal", "contract_status": "active", "owner_user_id": 70,
                "owner_name": "مشتری اول", "owner_username": "personal-one",
                "connection_status": "online", "status": "moving",
                "has_position": False,
            },
            {
                "device_id": 5, "imei": "352016703005865",
                "customer_type": "personal", "contract_status": "active", "owner_user_id": 70,
                "owner_name": "مشتری اول", "owner_username": "personal-one",
                "connection_status": "offline", "status": "offline",
                "has_position": False,
            },
            {
                "device_id": 6, "imei": "352016703005866",
                "customer_type": "personal", "contract_status": "expired", "owner_user_id": 71,
                "owner_name": "مشتری دوم", "owner_username": "personal-two",
                "connection_status": "unknown", "status": "unknown",
                "has_position": False,
            },
            {
                "device_id": 8, "imei": "352016703005868",
                "customer_type": "personal", "contract_status": "suspended", "owner_user_id": 72,
                "owner_name": "مشتری سوم", "owner_username": "personal-three",
                "connection_status": "unknown", "status": "unknown", "has_position": False,
            },
            {
                "device_id": 9, "imei": "352016703005869",
                "customer_type": "personal", "contract_status": "cancelled", "owner_user_id": 73,
                "owner_name": "مشتری چهارم", "owner_username": "personal-four",
                "connection_status": "unknown", "status": "unknown", "has_position": False,
            },
            {
                "device_id": 10, "imei": "352016703005870",
                "customer_type": "personal", "contract_status": "pending", "owner_user_id": 74,
                "owner_name": "مشتری پنجم", "owner_username": "personal-five",
                "connection_status": "unknown", "status": "unknown", "has_position": False,
            },
            {
                "device_id": 7, "imei": "352016703005867",
                "customer_type": "no_contract", "contract_status": None,
                "connection_status": "unknown", "status": "unknown",
                "has_position": False,
            },
        ]
        page.route(
            "**/devices/map-positions/*",
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(positions, ensure_ascii=False),
            ),
        )
        try:
            self.login(page)
            page.goto(f"{BASE_URL}/panel/map", wait_until="domcontentloaded")
            panel = page.get_by_test_id("live-device-panel")
            panel.wait_for(state="visible", timeout=10000)
            groups = panel.get_by_test_id("live-map-customer-group")
            page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=\"live-map-customer-group\"]').length === 8",
                timeout=10000,
            )
            self.assertEqual(groups.count(), 8)
            self.assertEqual(
                panel.locator('[data-customer-type="organization"]').count(), 2
            )
            self.assertEqual(
                panel.locator('[data-customer-type="personal"]').count(), 5
            )
            self.assertEqual(
                panel.locator('[data-customer-type="unassigned"]').count(), 1
            )
            company_branches = panel.get_by_test_id("live-map-company-branch")
            self.assertEqual(company_branches.count(), 3)
            alpha = panel.locator('[data-customer-type="organization"][data-customer-id="10"]')
            beta = panel.locator('[data-customer-type="organization"][data-customer-id="20"]')
            self.assertIn("شرکت آلفا", alpha.inner_text())
            self.assertIn("شرکت بتا", beta.inner_text())
            self.assertIn("شعبه مرکزی", alpha.inner_text())
            self.assertIn("شعبه مرکزی", beta.inner_text())
            personal_one = panel.locator('[data-customer-type="personal"][data-customer-id="70"]')
            self.assertEqual(personal_one.get_by_test_id("live-map-device-row").count(), 2)
            self.assertIn("personal-one", personal_one.inner_text())
            personal_two = panel.locator('[data-customer-type="personal"][data-customer-id="71"]')
            self.assertIn("قراردادهای منقضی", personal_two.inner_text())
            self.assertIn("قراردادهای تعلیق‌شده", panel.locator('[data-customer-id="72"]').inner_text())
            self.assertIn("قراردادهای لغوشده", panel.locator('[data-customer-id="73"]').inner_text())
            self.assertIn("قراردادهای در انتظار شروع", panel.locator('[data-customer-id="74"]').inner_text())
            self.assertEqual(panel.get_by_test_id("live-map-device-row").count(), 10)

            alpha_toggle = alpha.get_by_test_id("live-map-customer-toggle")
            alpha_toggle.click()
            self.assertEqual(alpha_toggle.get_attribute("aria-expanded"), "false")
            self.assertFalse(alpha.get_by_test_id("live-map-company-branch").first.is_visible())
            self.assertTrue(beta.get_by_test_id("live-map-company-branch").first.is_visible())
            self.assertEqual(browser_errors, [])
        finally:
            context.close()

if __name__ == "__main__":
    unittest.main(verbosity=2)
