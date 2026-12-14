"""在 GitHub Actions 里用无头浏览器打开猫眼票房明细页，验证能否拦到 getBoxShow 响应与表格渲染。"""

import json

from playwright.sync_api import sync_playwright

UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
URL = "https://piaofang.maoyan.com/i/imovie/1474442/box?barTheme=582828"


def main():
    caught = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-blink-features=AutomationControlled"])
        ctx = browser.new_context(
            user_agent=UA,
            viewport={"width": 390, "height": 844},
            is_mobile=True,
            has_touch=True,
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
        )
        page = ctx.new_page()

        def on_response(resp):
            if "getBoxShow" in resp.url or "getPremierebox" in resp.url:
                try:
                    body = resp.text()[:1500]
                except Exception as e:  # noqa: BLE001
                    body = "<read err %s>" % e
                caught.append({"status": resp.status, "url": resp.url, "body": body})

        page.on("response", on_response)
        page.goto(URL, wait_until="networkidle", timeout=90000)
        page.wait_for_timeout(6000)

        print("FINAL_URL:", page.url)
        print("TITLE:", page.title())
        print("LOGIN_REDIRECT:", "passport" in page.url)
        print("TABLE_ROWS:", page.locator(".cm-table-row").count())
        print("TABS:", [t.inner_text().strip() for t in page.locator(".cm-switch-tab").all()][:6])

        # 尝试点「分日」
        try:
            for t in page.locator(".cm-switch-tab").all():
                if "分日" in t.inner_text():
                    t.click()
                    page.wait_for_timeout(2500)
                    break
        except Exception as e:  # noqa: BLE001
            print("CLICK_ERR:", e)
        print("TABLE_ROWS_AFTER_CLICK:", page.locator(".cm-table-row").count())

        rows = []
        for r in page.locator(".cm-table-body .cm-table-row").all()[:20]:
            cells = [c.inner_text().strip().replace("\n", " ") for c in r.locator(".cm-table-cell").all()]
            rows.append(cells)
        print("ROWS:", json.dumps(rows, ensure_ascii=False)[:1200])
        print("CAUGHT_COUNT:", len(caught))
        for c in caught:
            print("--- status", c["status"], c["url"][:120])
            print(c["body"][:900])
        browser.close()


if __name__ == "__main__":
    main()
