import path from "node:path";
import { expect, test } from "@playwright/test";

test.describe.configure({ mode: "serial" });

const nav = (page: import("@playwright/test").Page) =>
  page.locator('nav[aria-label="Primary navigation"]');

test.describe("Meridian Reconcile — Certified OpenSpec BDD Flows", () => {
  test("processes 11 seed files, surfaces PAT-01/PAT-02, and supports 3-tab drawer with Escape", async ({ page }) => {
    await page.goto("/");

    await expect(
      page.getByRole("heading", { name: /Meridian Reconcile — Operations & Audit Overview/i })
    ).toBeVisible();

    await page.getByRole("button", { name: /Process 11 Seed Files/i }).click();

    // Exact KPI values from data/expected_ground_truth.json
    await expect(page.getByText("61.54%")).toBeVisible();
    await expect(page.getByText(/249\.60/)).toBeVisible();
    await expect(page.getByText(/1,564\.50/)).toBeVisible();
    await expect(page.getByText(/^-.*120\.00$/)).toBeVisible();
    await expect(page.getByText("100.0%")).toBeVisible();

    // Scenario 4 (INV-12): Risk & Pattern Detections
    await nav(page).getByRole("button", { name: /Risk Detections/i }).click();
    await expect(page.getByRole("heading", { name: /Risk & Pattern Detections/i })).toBeVisible();
    await expect(page.getByText("PAT-01")).toBeVisible();
    await expect(page.getByText("COLDEXPRESS + VALENCIA")).toBeVisible();
    await expect(page.getByText("HIGH", { exact: true })).toBeVisible();
    await expect(page.getByText("PAT-02")).toBeVisible();
    await expect(page.getByText("CLI-104 (Atlantic Retail Group)")).toBeVisible();
    await expect(page.getByText("MEDIUM", { exact: true })).toBeVisible();

    // Entra ID 3-tab Flyout Drawer + Escape keyboard UX
    await nav(page).getByRole("button", { name: /Audit Logs/i }).click();
    await expect(page.getByRole("heading", { name: "Audit Logs" })).toBeVisible();
    await page.locator("tbody tr").first().click();

    const drawer = page.getByRole("dialog", { name: "Activity details" });
    await expect(drawer).toBeVisible();
    await drawer.getByRole("button", { name: "Literal Evidence" }).click();
    await expect(drawer.getByText("Extracted Literal Quote")).toBeVisible();
    await drawer.getByRole("button", { name: "Raw JSON" }).click();
    await expect(drawer.getByText("Immutable JSON Contract")).toBeVisible();

    await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden();
  });

  test("Scenario 1 (INV-02): duplicate file upload is blocked by SHA-256 and audited", async ({ page }) => {
    await page.goto("/");
    await nav(page).getByRole("button", { name: /Claims & Ingest/i }).click();

    const duplicatePdf = path.resolve(__dirname, "../../data/claims/CLM-01_southpeak_missing_pallet.pdf");
    await page.locator('input[type="file"]').setInputFiles(duplicatePdf);

    await expect(
      page.getByText(/Blocked duplicate of CLM-01_southpeak_missing_pallet\.pdf/i)
    ).toBeVisible();

    await nav(page).getByRole("button", { name: /Audit Logs/i }).click();
    await page.getByLabel("Filter by status").selectOption("BLOCKED");
    await expect(page.locator("tbody").getByText("DUPLICATE_FILE_DETECTED").first()).toBeVisible();
  });

  test("Scenario 3 (INV-11): HITL Hold requires a note and moves ticket to queue tail", async ({ page }) => {
    await page.goto("/");
    await nav(page).getByRole("button", { name: /HITL Queue/i }).click();

    const cards = page.locator("article");
    await expect(cards).toHaveCount(5);
    await expect(cards.first()).toContainText("CLM-01_southpeak_missing_pallet.pdf");

    // Verify client-side validation blocks empty HOLD note
    await cards.first().getByRole("button", { name: "Hold (Move to Tail)" }).click();
    await expect(cards.first().getByText("A non-empty note is required for HOLD.")).toBeVisible();

    // Submit HOLD with note and verify tail rotation
    await cards.first().getByPlaceholder(/Resolution note/i).fill("Waiting for signed POD from COLDEXPRESS");
    await cards.first().getByRole("button", { name: "Hold (Move to Tail)" }).click();

    await expect(page.getByText("Ticket ON_HOLD")).toBeVisible();
    await expect(cards.last()).toContainText("CLM-01_southpeak_missing_pallet.pdf");
    await expect(cards.last()).toContainText("ON_HOLD");
    await expect(cards.last()).toContainText("Held 1x");
  });

  test("Scenario 2 (INV-10): Backoffice rule mutation flips CLM-03 at 0 LLM tokens", async ({ page }) => {
    await page.goto("/");
    await nav(page).getByRole("button", { name: /Client Rules/i }).click();

    const limitInput = page.getByLabel("CLI-101 auto approval limit");
    await expect(limitInput).toHaveValue("300.00");
    await limitInput.fill("100.00");

    const cli101Row = page.locator("tbody tr", { hasText: "CLI-101" });
    await cli101Row.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText(/Policy rules updated\./i)).toBeVisible();

    await page.getByRole("button", { name: "Re-evaluate Batch (0 LLM Tokens)" }).click();
    await expect(page.getByText(/11 cache hits, 0 LLM calls/i)).toBeVisible();

    await nav(page).getByRole("button", { name: /Claims & Ingest/i }).click();
    const clm03Row = page.locator("tbody tr", { hasText: "DN-900103" });
    await expect(clm03Row).toContainText("HUMAN_REVIEW");
    await expect(clm03Row).toContainText("HITL_EXCEEDS_AUTO_APPROVAL_LIMIT");

    await nav(page).getByRole("button", { name: /Audit Logs/i }).click();
    const ruleUpdatedRow = page.locator("tbody tr", { hasText: "RULE_UPDATED" }).first();
    await expect(ruleUpdatedRow).toBeVisible();
    await ruleUpdatedRow.click();

    const drawer = page.getByRole("dialog", { name: "Activity details" });
    await drawer.getByRole("button", { name: "Raw JSON" }).click();
    await expect(drawer.locator("pre")).toContainText('"auto_approval_limit_eur": "100.00"');
    await page.keyboard.press("Escape");
  });
});
