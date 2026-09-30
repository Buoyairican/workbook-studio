"""Browser smoke test for automatic mode and its manual fallback."""
from __future__ import annotations

from playwright.sync_api import sync_playwright

from test_workbook_webapp import running_app
from workbook_studio.generation import ProviderReply


def test_browser_api_setup_generation_error_and_manual_fallback(tmp_path):
    class MemoryCredentials:
        key = None

        def get(self):
            return self.key

        def set(self, key):
            self.key = key

    class InvalidProvider:
        def __init__(self, key):
            assert key == "test-key-for-local-browser-test"

        def generate(self, prompt, *, model, max_tokens, temperature):
            return ProviderReply("not valid JSON", 5, 2)

    with running_app(
        tmp_path / "books",
        credential_store=MemoryCredentials(),
        provider_factory=InvalidProvider,
    ) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base)
            page.locator("#new-book").click()
            page.locator('input[name="niche"]').fill("number sense")
            page.locator('input[name="title"]').fill("API Browser Book")
            page.locator('input[name="author"]').fill("A. Author")
            page.locator('input[name="audience"]').fill("ages 7-9")
            page.locator('input[name="pages"]').fill("24")
            page.locator('#generation-mode').select_option("api")
            # Choosing automatic mode asks for the key at once.
            page.locator("#key-dialog[open]").wait_for()
            assert page.locator("#ai-provider").input_value() == "anthropic"
            assert "NVIDIA" in page.locator("#ai-provider").inner_text()
            page.locator("#anthropic-key").fill("test-key-for-local-browser-test")
            page.locator('#key-form button[type="submit"]').click()
            page.locator("#key-dialog:not([open])").wait_for(state="attached")
            page.locator('#book-form button[type="submit"]').click()
            page.locator("#start-automatic:enabled").wait_for()
            assert page.locator("#anthropic-key").input_value() == ""
            page.locator("#start-automatic").click()
            page.locator("#api-notice:visible").wait_for(timeout=10000)
            assert "could not produce a valid" in page.locator("#api-notice").inner_text()
            page.locator('[data-stage="blocks"]').click()
            page.locator("#prompt-blocks").wait_for()
            assert page.locator("#answer-blocks").count() == 1
            assert page.locator('[data-generate="blocks"]').is_enabled()
        finally:
            browser.close()
