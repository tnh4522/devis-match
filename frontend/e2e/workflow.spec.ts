import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";

const currentDir = path.dirname(fileURLToPath(import.meta.url));
const screenshotDir = process.env.E2E_SCREENSHOT_DIR || "";
const repoRoot = path.resolve(currentDir, "..", "..");
const venvPython = path.join(
  repoRoot,
  "backend",
  ".venv",
  process.platform === "win32" ? "Scripts" : "bin",
  process.platform === "win32" ? "python.exe" : "python",
);
const pythonBin = fs.existsSync(venvPython) ? venvPython : "python";

function makeXlsxFile(targetPath: string, rows: Array<Array<string | number>>): void {
  const script = [
    "import json, sys",
    "from openpyxl import Workbook",
    "wb = Workbook()",
    "ws = wb.active",
    "for r in json.loads(sys.argv[2]): ws.append(r)",
    "wb.save(sys.argv[1])",
  ].join("\n");
  execFileSync(pythonBin, ["-c", script, targetPath, JSON.stringify(rows)], { stdio: "pipe" });
}

async function maybeShot(
  page: import("@playwright/test").Page,
  relPath: string,
): Promise<void> {
  if (!screenshotDir) return;
  const full = path.resolve(process.cwd(), screenshotDir, relPath);
  fs.mkdirSync(path.dirname(full), { recursive: true });
  await page.screenshot({ path: full, fullPage: true });
}

test.describe("DevisMatch Week 5 end-to-end workflow", () => {
  test("V-17 dual-customer scoping and A4 conflict explanation", async ({ page }) => {
    const v17 = "Bonjour, merci de chiffrer 250 vis réf. V-17.";

    // 1. Atelier Nord -> PACK_REVIEW (300 pcs, 36.00 EUR, +50 pcs)
    await page.goto("/");
    const favHref = await page.locator('link[rel="icon"]').first().getAttribute("href");
    expect(favHref).toBe("/favicon.svg");
    const favResp = await page.request.get("/favicon.svg");
    expect(favResp.status()).toBe(200);
    expect(favResp.headers()["content-type"]).toContain("svg");

    await page.selectOption("#customer-select", "cust_atelier_nord");
    await page.fill("#rfq-raw-text", v17);
    await expect(page.getByLabel("Preview line 1")).toHaveValue(v17);
    await maybeShot(page, "Q14/ui_intake.png");
    await page.getByRole("button", { name: "Analyze Request" }).click();

    await expect(page.getByTestId("detail-route")).toHaveText("PACK_REVIEW");
    await expect(page.getByTestId("detail-sku")).toHaveText("CHC-06-020-A2");
    await expect(page.getByTestId("detail-requested")).toContainText("250");
    await expect(page.getByTestId("detail-proposed")).toContainText("300");
    await expect(page.getByTestId("detail-extra")).toContainText("+50 pcs");
    await expect(page.getByTestId("detail-total")).toHaveText("36.00 EUR");
    await expect(page.getByTestId("buyer-question-fr")).toContainText("300");
    await expect(page.getByTestId("line-detail-card")).not.toContainText("[object Object]");
    await expect(page.getByTestId("line-detail-card")).toContainText("100 pcs/box");
    await maybeShot(page, "Q14/ui_v17_nord_pack_review.png");

    // 2. Atelier Sud -> same text yields DRAFT (250 pcs, 45.00 EUR)
    await page.getByRole("button", { name: "1. New Request" }).click();
    await page.selectOption("#customer-select", "cust_atelier_sud");
    await page.fill("#rfq-raw-text", v17);
    await page.getByRole("button", { name: "Analyze Request" }).click();

    await expect(page.getByTestId("detail-route")).toHaveText("DRAFT");
    await expect(page.getByTestId("detail-sku")).toHaveText("CHC-06-020-A4");
    await expect(page.getByTestId("detail-total")).toHaveText("45.00 EUR");

    // 3. Atelier Nord + explicit A4 -> CONFLICT
    await page.getByRole("button", { name: "1. New Request" }).click();
    await page.selectOption("#customer-select", "cust_atelier_nord");
    await page.fill("#rfq-raw-text", "Devis pour 250 vis réf. V-17 en inox A4, svp.");
    await page.getByRole("button", { name: "Analyze Request" }).click();

    await expect(page.getByTestId("detail-route")).toHaveText("CONFLICT");
    await expect(page.getByTestId("detail-sku")).toHaveText("—");
    await expect(page.getByTestId("detail-total")).toHaveText("—");
    await expect(page.getByTestId("conflict-panel")).toContainText("A4");
    await expect(page.getByTestId("conflict-panel")).toContainText("A2");
    await maybeShot(page, "Q14/ui_v17_nord_conflict.png");
  });

  test("XLSX intake rejects invalid columns/formulas and imports valid sheet", async ({
    page,
  }, testInfo) => {
    const badColsPath = testInfo.outputPath("bad_cols.xlsx");
    const formulaPath = testInfo.outputPath("formula.xlsx");
    const validPath = testInfo.outputPath("valid.xlsx");

    makeXlsxFile(badColsPath, [
      ["wrong_col", "request_fr"],
      [1, "200 vis CHC M6x20 A2"],
    ]);
    makeXlsxFile(formulaPath, [
      ["line_no", "request_fr"],
      [1, '=HYPERLINK("http://evil.example","click")'],
    ]);
    makeXlsxFile(validPath, [
      ["line_no", "request_fr"],
      [10, "Merci de chiffrer 200 vis CHC M6 × 20 en inox A2."],
    ]);

    await page.goto("/");
    await page.getByRole("tab", { name: "Upload XLSX Template" }).click();
    await page.selectOption("#customer-select", "cust_atelier_nord");

    // Wrong columns
    await page.setInputFiles("#rfq-xlsx-input", badColsPath);
    await expect(page.getByTestId("intake-error")).toContainText("line_no");
    await expect(page.getByTestId("intake-error")).toContainText("wrong_col");
    await expect(page.getByRole("button", { name: "Analyze Request" })).toBeDisabled();

    // Formula cell
    await page.setInputFiles("#rfq-xlsx-input", formulaPath);
    await expect(page.getByTestId("intake-error")).toContainText("Row 2");
    await expect(page.getByTestId("intake-error")).toContainText("Formula");

    // Valid workbook preserving line_no = 10
    await page.setInputFiles("#rfq-xlsx-input", validPath);
    await expect(page.getByTestId("xlsx-preview-table")).toContainText("10");
    await page.getByRole("button", { name: "Analyze Request" }).click();
    await expect(page.getByTestId("line-item-10")).toBeVisible();
    await expect(page.getByTestId("detail-route")).toHaveText("DRAFT");
  });

  test("Nord 2-line quote, consent, approval, XLSX download, and ERP idempotency", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByRole("button", { name: "Nord 2-line quote (60 EUR)" }).click();
    await page.fill("#rfq-notes", "INTERNAL_E2E_SECRET");
    await page.getByRole("button", { name: "Analyze Request" }).click();

    await expect(page.getByTestId("rfq-status-banner")).toContainText("Blocked: 1 of 2");
    await page.getByTestId("line-item-1").click();
    await page.fill("#consent-source", "Customer email 14:20");
    await page.fill("#consent-reason", "Agreed to 3 boxes (300 pcs).");
    await page.getByRole("button", { name: "Accept 300 pcs" }).click();

    await expect(page.getByTestId("rfq-status-banner")).toContainText("Ready for quote snapshot");
    await page.getByRole("button", { name: "Go to Quote & Export" }).click();

    await page.getByRole("button", { name: /Create Quote Snapshot/ }).click();
    await expect(page.getByTestId("quote-status-badge")).toHaveText("PENDING_APPROVAL");
    await expect(page.getByTestId("quote-total-boxes")).toHaveText("5");
    await expect(page.getByTestId("quote-total-pieces")).toHaveText("500 pcs");
    await expect(page.getByTestId("quote-total-eur")).toHaveText("60.00 EUR");
    // Export and Approve disabled for sales role.
    await expect(page.getByRole("button", { name: "Download Excel (.xlsx)" })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Approve Quote" })).toBeDisabled();

    // Switch to Approver and approve.
    await page.selectOption("#actor-switcher", "bob.approver");
    await page.getByRole("button", { name: "Approve Quote" }).click();
    await expect(page.getByTestId("quote-status-badge")).toHaveText("APPROVED");

    // Download XLSX and confirm ZIP/XLSX signature (PK).
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Download Excel (.xlsx)" }).click(),
    ]);
    expect(download.suggestedFilename()).toMatch(/\.xlsx$/);
    const dlPath = await download.path();
    expect(dlPath).toBeTruthy();
    const headerBytes = fs.readFileSync(dlPath!).subarray(0, 2).toString("ascii");
    expect(headerBytes).toBe("PK");

    // ERP export: create -> replay -> payload mismatch.
    await page.selectOption("#actor-switcher", "alice.sales");
    const uniqueKey = `e2e-replay-${Date.now()}`;
    await page.fill("#erp-idem-key", uniqueKey);
    await page.fill("#erp-ext-ref", "PO-E2E-1");
    await page.getByRole("button", { name: "Create ERP Draft" }).click();
    await expect(page.getByTestId("quote-success")).toContainText("MOCK-SO-");
    await expect(page.getByTestId("erp-ledger-table")).toContainText("SUCCEEDED");

    // Replay same key + payload
    await page.getByRole("button", { name: "Create ERP Draft" }).click();
    await expect(page.getByTestId("quote-success")).toContainText("Idempotent replay");
    await expect(page.getByTestId("erp-ledger-table").locator("tbody tr")).toHaveCount(1);

    // Same key + modified external reference -> 409 mismatch
    await page.fill("#erp-ext-ref", "PO-E2E-MODIFIED");
    await page.getByRole("button", { name: "Create ERP Draft" }).click();
    await expect(page.getByTestId("quote-error")).toContainText("IDEMPOTENCY_PAYLOAD_MISMATCH");
    await maybeShot(page, "Q15/ui_quote_and_erp_export.png");
  });

  test("ERP lost response after remote write reconciles without duplicating", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: "V-17 (Sud exact draft)" }).click();
    await page.getByRole("button", { name: "Analyze Request" }).click();
    await page.getByRole("button", { name: "Go to Quote & Export" }).click();
    await page.getByRole("button", { name: /Create Quote Snapshot/ }).click();

    await page.selectOption("#actor-switcher", "bob.approver");
    await page.getByRole("button", { name: "Approve Quote" }).click();
    await expect(page.getByTestId("quote-status-badge")).toHaveText("APPROVED");

    const lostKey = `e2e-lost-${Date.now()}`;
    await page.fill("#erp-idem-key", lostKey);
    await page.selectOption("#erp-sim-mode", "lost_response");
    await page.getByRole("button", { name: "Create ERP Draft" }).click();
    await expect(page.getByTestId("quote-error")).toContainText("MOCK_ERP_RESPONSE_LOST");
    await expect(page.getByTestId("erp-ledger-table")).toContainText("UNKNOWN");

    // Reconcile recovers remote draft ID.
    await page.getByRole("button", { name: "Reconcile" }).click();
    await expect(page.getByTestId("quote-success")).toContainText("Reconciled export");
    await expect(page.getByTestId("quote-success")).toContainText("MOCK-SO-");
    await expect(page.getByTestId("erp-ledger-table")).toContainText("SUCCEEDED");
    await expect(page.getByTestId("erp-ledger-table").locator("tbody tr")).toHaveCount(1);
  });

  test("two concurrent browser tabs surface HTTP 409 conflict without silent overwrite", async ({
    browser,
  }) => {
    const context = await browser.newContext();
    const tabA = await context.newPage();
    const tabB = await context.newPage();

    await tabA.goto("/");
    await tabA.selectOption("#customer-select", "cust_atelier_nord");
    await tabA.fill("#rfq-raw-text", "Pouvez-vous chiffrer 250 vis CHC M6 × 20 en inox ?");
    await tabA.getByRole("button", { name: "Analyze Request" }).click();
    await expect(tabA.getByTestId("detail-route")).toHaveText("CLARIFY");
    const rfqUrl = tabA.url();

    // Open same RFQ in Tab B while both see v1.
    await tabB.goto(rfqUrl);
    await expect(tabB.getByTestId("rfq-meta")).toContainText("v1");

    // Tab A saves grade A2 (v1 -> v2).
    await tabA.selectOption("#ov-grade", "A2");
    await tabA.fill("#review-reason", "Tab A confirmed A2.");
    await tabA.getByRole("button", { name: "Save Review & Re-evaluate" }).click();
    await expect(tabA.getByTestId("rfq-meta")).toContainText("v2");

    // Tab B tries to save grade A4 against stale v1 -> HTTP 409 banner.
    await tabB.selectOption("#ov-grade", "A4");
    await tabB.fill("#review-reason", "Tab B stale A4.");
    await tabB.getByRole("button", { name: "Save Review & Re-evaluate" }).click();
    await expect(tabB.getByTestId("version-conflict-banner")).toContainText("HTTP 409");
    await expect(tabB.getByTestId("rfq-meta")).toContainText("v1");

    // Reloading Tab B fetches v2 with Tab A's A2 decision intact.
    await tabB.getByRole("button", { name: "Reload Latest Version" }).click();
    await expect(tabB.getByTestId("rfq-meta")).toContainText("v2");
    await expect(tabB.getByTestId("detail-sku")).toHaveText("CHC-06-020-A2");

    await context.close();
  });
});
