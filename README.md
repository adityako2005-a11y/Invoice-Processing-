# Invoice processing: from PDF to decision

Upload a supplier invoice PDF and get a reasoned outcome: approved, pending review, rejected, or a
processing error. Every check behind the outcome is shown and stored.

Claude reads the document. Ordinary code does all the arithmetic, matching and decisions, so the same
extracted data and history always give the same outcome.

All sample companies and documents are invented.

## How it decides

1. **File checks:** PDF only, not damaged, locked or oversized. A file with several invoices is separated, and
   each one gets its own run.
2. **Extraction:** Claude transcribes the fields. Absent values stay empty; unclear ones are flagged.
3. **Duplicates:** checked before anything else, against every earlier invoice, including near-identical invoice
   numbers. Every duplicate is rejected, never sent for review. The remaining checks still run, so a reviewer sees everything.
4. **Validation:** mandatory fields, dates and arithmetic. Text aimed at an AI, visible or hidden, is never
   followed and sends the invoice to review.
5. **Supplier:** vendor list, tax ID, bank account and vendor status. The supplier's GSTIN is judged as set out under **Supplier GSTIN** below.
6. **PO match:** exact reference. Without one, a match is accepted only if exactly one open PO fits.
   An invoice can name several POs: each line goes to the PO printed beside it, or to the only named PO that
   has the item. If any line or PO is in doubt, nothing is split and a reviewer decides.
7. **PO comparison:** items, unit prices, quantities, tax, extra charges, and the running total billed
   against the PO, within the tolerance set under Settings (2% unless changed). Bundled lines go to review; prices that
   include tax are compared before tax. With several POs, each one is checked on its own lines and its own share
   of the total, so room on one cannot hide an overcharge on another. Also: agreed freight, goods received where
   the PO records it, and unit conversion (a dozen, or a pack size stated on the PO). A line with an HSN code or
   no code is matched on its description.
   A **credit note** is checked against the approved invoice it names, and gives the money, and the quantity of
   returned goods, back to the PO.
8. **Outcome:** any rejecting failure rejects, any other failure goes to review, otherwise approved.

## Supplier GSTIN

A missing GSTIN is judged by whether GST is charged and by the supplier's GST status on record, never by the amount.
The questions are asked in this order, and the first answer decides:

| Case | Result |
|---|---|
| A GSTIN is printed but cannot be read | Review. The reviewer can type it in from the PDF |
| Supplier recorded as overseas | Passes: GST does not apply |
| GSTIN printed | Passes. Supplier identity compares it with the record |
| GSTIN printed, but the supplier is recorded as unregistered or exempt | Review: correct the vendor record |
| GST charged by a supplier recorded as composition | Review: ask for a bill of supply |
| No GSTIN, GST charged | Review: ask for a corrected tax invoice |
| No GSTIN, no GST, supplier recorded as unregistered or exempt | Passes |
| No GSTIN, no GST, any other supplier | Review: confirm the supplier's status |

- A GSTIN problem always goes to a person and never rejects. A reviewer may still approve, with a reason, and the
  record shows which check was overridden.
- A GSTIN can be corrected or typed in only when it is printed. A missing one needs a corrected invoice from the supplier.
- The draft vendor email asks for whatever is missing: a corrected tax invoice, a bill of supply, or confirmation of
  registration. No email is drafted when the fault is in your own vendor record.
- The GST status comes from your records, not from the government. The app does not check that a GSTIN is valid or
  active; that needs the GST portal or a paid lookup service.

## Corrected invoices

A corrected PDF, by email or uploaded by hand, is recognised by its supplier and invoice number when the earlier version was
held or rejected and the new one changes a value that was found wrong. It is labelled **Corrected version**, not a duplicate. A
copy that puts nothing right is a duplicate, and is rejected.

After sending the draft vendor email, press **Mark as sent** to show that the invoice is waiting for the vendor. The reply is then
also recognised by the reference in its subject, and must come from the address you wrote to.

- Every check runs again. If all pass, the correction is approved and the first version becomes **Replaced**, so it can no
  longer be approved. If the fix is not right yet, the correction takes its place in the review queue.
- A person decides if anything else changed, such as the bank account or a quantity nobody asked about, or if it was
  emailed from another address than expected. New dates and recalculated totals are expected. The first version then stays open until that decision.
- A rejected first version stays rejected. An approved invoice is never replaced, and a reply without a PDF is not read.
- The reply must reach the connected mailbox, so send the email from that account. Enter it under **Settings**, **Email**, and
  **Open in Gmail** opens the draft there, if the browser is signed in to it.

`edge_pack/corrected_replies/` has replies to try: a correct one for edge cases 16 and 17, and one for 17 with a changed bank account.

## Settings

- **Approval rules:** the price and amount tolerance (2% unless changed, for every purchase order). Off or unchanged
  at first: an approval limit (switched off until you turn it on and enter an amount) from which a person always decides, and review of every invoice that names no PO.
  The approval limit is compared in the invoice's own currency.
- **Email:** approved senders. **Data:** export and reset.
Anyone who can open the app can change these. There are no user roles.

## Adding invoices

**Invoice Intake** takes both routes: upload a PDF, or let the mailbox bring them in. The files in `samples/` can be uploaded to
try it. **Email activity** in the email card opens a screen that shows what became of every attachment. There, a PDF's name opens the
document, and the status beside it opens that invoice.

Emails that need a person are listed under **Needs you**, below the two cards. Every processed invoice is on the
**Invoices** page, with how it arrived (by mail or uploaded). A click on the row opens it.

## Invoices by email

While the app is running it checks a mailbox every minute, and processes the invoice PDFs it finds. The first check
starts when someone opens the app in a browser (and enters the passcode).

- **Only invoices and credit notes:** a small Claude model looks at the first five pages of each PDF. Only a clear "no"
  is skipped, and skipped files stay listed with the reason and an icon that processes them.
- **Any sender:** email from anyone is processed. An address that fails the mail server's sender check waits for a
  person and costs nothing. To accept only approved senders, turn off **Process email from anyone** under **Settings**.
- **Several invoices in one email:** every attached PDF is processed on its own, including those in a forwarded
  email, and a PDF holding several invoices is separated. Past 50 PDFs in one email, the rest wait for a person.
- **No daily limit:** every PDF that arrives is read, and each read is a paid Claude API call.
- **Read-only:** the mailbox is never changed. The app remembers what it has handled in its database, looks back 30 days,
  and does not read the Spam folder.

To connect it, create a Gmail account only for invoices, turn on 2-Step Verification, create an app password at
https://myaccount.google.com/apppasswords, and add to `.streamlit/secrets.toml`:

```toml
MAIL_ADDRESS = "your-invoices@gmail.com"
MAIL_APP_PASSWORD = "the 16-letter app password"
```

## Daily email to finance

One email a day tells the finance team which invoices were approved since the last one: supplier, invoice number, purchase order,
dates, amount, who approved it and the total. **A person reviews and sends every one.** Press **Email finance** on the
**Invoices** page, or **Review and send** under **Settings**, **Email**. Then enter the finance address, check the draft, and press **Send to finance**. With the reminder switched on, the dashboard
shows when the draft is ready each day (18:00 India time unless changed). It is sent from the connected mailbox.

- **Only what was reviewed is sent.** If the list changed in the meantime, nothing goes and the draft has to be opened again.
- **Only approved invoices, once each.** Each is claimed in the database before sending, so two people cannot send it twice. An
  approval after the email goes in the next one. Who sent it, when and to whom is in each invoice's audit trail.
- **A different address than last time** is pointed out before sending. Anyone who can open the app can send this email, so set
  a passcode (`APP_PASSCODE`) on a public copy.
- **No bank details are included.** Finance is told to pay only the account in its own records. An invoice that a reviewer approved
  despite a failed check says so, and a changed bank account asks for a phone call first.
- **Credit notes** are listed as amounts to deduct.
- **If sending fails,** the invoices stay in the draft. If the connection drops halfway, a person checks the Sent folder first,
  because a second copy could cause a second payment.
- Render's free plan blocks sending (ports 465 and 587), so there it needs a paid plan.

## Purchase orders

Purchase orders live in a spreadsheet, `data/purchase_orders.xlsx`. Under **Manage spreadsheet** on the **Purchase Orders** page you can
upload another (.xlsx or .csv) that replaces it: one row per item on the first sheet, with these columns.

- Required: `po_number`, `vendor_name`, `po_date`, `valid_until`, `product_code`, `description`, `quantity`,
  `unit_price`
- Optional: `vendor_tax_id`, `vendor_bank_account` (new suppliers), `freight_amount` (agreed, before tax),
  `pack_unit` with `pack_size`, `received_quantity`, `currency` (INR), `tax_percent` (18), `tolerance_percent` (accepted, but the tolerance under Settings is the one used), `status` (open),
  `previously_invoiced_amount` (0), `unit` (unit)
- `vendor_status` is required for a supplier not already on the vendor list. The file cannot change the status
  of one that is.
- `vendor_gst_status` (optional): `registered`, `composition`, `unregistered`, `exempt` or `overseas`. Left blank, a
  supplier with a GSTIN on record counts as registered, and one without as not recorded. The file can fill in a GST status
  that was never recorded, but cannot replace one that was.

The uploaded file applies to everyone using that copy of the app. It is kept in PostgreSQL if that is set up; otherwise a
host restart may remove it.

### Edge case pack

`edge_pack/` holds 53 purchase orders, 50 invoices that each test something different, and `test_cases.xlsx`, which lists the
expected result of each. Its purchase orders are what the app starts with, so nothing needs uploading. Process the invoices in
number order with the approval rules in Settings at their defaults: cases 4, 37, 38, 39, 49 and 50 depend on earlier
ones. Cases 1 to 40 test the same things as cases 1 to 40 of the test pack below, and the last ten are new.
`scripts/generate_edge_pack.py` creates it again.

To use the invoices in `samples/` instead, upload `data/purchase_orders.xlsx` on the Purchase Orders page.

### Test pack

`test_pack/` holds `purchase_orders_to_upload.xlsx`, 42 invoices and `test_cases.xlsx`, which lists the expected result of each.
Upload the spreadsheet, keep the approval rules in Settings at their defaults, and process the invoices in number order: cases 4, 37, 38
and 39 depend on earlier ones. `scripts/generate_test_pack.py` creates it again.

## Suppliers

One row for each supplier with a purchase order or an invoice, and a scorecard behind it. The figures are worked out from the saved
runs when the page opens, without a model, and they never change a decision.

- **Approved first time:** the share of its invoices approved without a person.
- **Price difference:** billed unit prices against the purchase orders, weighted by quantity, before tax and discounts. Duplicates,
  credit notes and lines that match no order are left out.
- **Common problems:** the kinds of failed check, as the system found them, even if a reviewer approved the invoice later.

A supplier that is not on the vendor list is shown under the name on its invoice. Quotations and other documents are not counted.

## Review

The queue starts with the invoice due first. The due date is the one printed on the invoice. Without one it is estimated from the
payment terms in Settings (30 days after the invoice date) and marked as such. It orders the work and never changes a decision.

On a pending invoice a reviewer can correct any value that was read: supplier, number, dates, currency, PO (one for each
line, if needed), amounts, taxes, bank account and every line item. They can also give an exchange rate or the invoice a credit
note reduces, then approve or reject it with a reason. Approving runs every check again. The original decision, the corrections and any
accepted exceptions stay on the record. An invoice seen before, even one that was rejected, is rejected with a duplicate flag that
names the earlier run. A reviewer cannot approve a confirmed duplicate, a blocked or
unapproved supplier, a cancelled or unmatched PO, a currency mismatch, or missing mandatory fields.

The page shows the invoice beside the findings, the extracted values and the decision, with every check below. The values
that failed a check are marked on the PDF. A scan has no text to search, so nothing is marked on it.

**Draft vendor email** appears on a held or rejected invoice. The message is filled in from the failed checks, without a
model, and can be edited before it is opened in Gmail or the computer's email app. The app sends nothing and does not
record that a message was written. No draft is offered when writing back could help a fraud: a changed bank account, text
aimed at an AI, or an unidentified or unapproved supplier.

## Limits

- One invoice line belongs to one PO. A quantity on one line cannot be divided between two POs.
- An invoice that names no PO is matched automatically only to a single PO; a reviewer can split it.
- Email is checked only while the app is running. Links in emails are not opened, and zip files are not unpacked.
- If the database is lost, the last 30 days of email are read again.
- Goods received are a figure in the PO spreadsheet, kept up by hand. There are no receipt documents. Where it is
  empty, nothing confirms delivery.
- Exchange rates are typed in by a reviewer. Nothing looks them up.
- Bank accounts are compared only with what is on record. Bank names and branch codes are not checked.
- "Approved" means the checks passed and an authorised person can release it. Nothing is paid, and the app holds no
  payment records.
- Processing time is recorded for new runs only.
- Reviewer names are typed in, not verified: the app has one shared passcode and no user accounts.
- Tolerance and tax rules are illustrative.

## Setup (Windows PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python scripts\generate_data.py
```

## Credentials

Sign in with `ant auth login`, or set `ANTHROPIC_API_KEY`.
ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart

```powershell
$env:ANTHROPIC_API_KEY = "your-key"
```

## Run

```powershell
.venv\Scripts\python -m streamlit run app.py
.venv\Scripts\python -m pytest                          # offline, free
.venv\Scripts\python scripts\evaluate_extraction.py     # real API calls, paid
```

## Where data is stored

| | SQLite (the default) | PostgreSQL (when `DATABASE_URL` is set) |
|---|---|---|
| Decisions, reviews, email records | `runs.db` | tables `runs`, `emails`, `attachments`, `mail_settings` |
| Invoice PDFs | `documents/` | table `files` |
| Uploaded purchase orders | `uploaded_purchase_orders` | table `files` |

Use SQLite on your own computer and PostgreSQL when deployed, because a host may wipe its disk when it restarts. The
tables are created on first use. Existing SQLite data is not copied across.

```toml
DATABASE_URL = "postgresql://user:password@host/database?sslmode=require"
```

Keep `sslmode=require` when the database is reached over the internet. Two copies of the app that use different databases do
not know about each other, so give only one of them the mailbox settings.

To run the storage tests on PostgreSQL as well, set `TEST_DATABASE_URL` to a spare server where databases may be created.

## Deploy (Streamlit Community Cloud)

Push the folder to GitHub, create an app pointing at `app.py`, choose Python 3.12 under advanced
settings, and add these secrets:

```toml
ANTHROPIC_API_KEY = "your-key"
APP_PASSCODE = "choose-a-passcode"
DATABASE_URL = "postgresql://user:password@host/database?sslmode=require"
```

Set a passcode: without one, anyone with the link can spend your API credit.
Everyone using the deployed app shares one history. Without `DATABASE_URL` it may be wiped when the host restarts.

A copy of each processed PDF is kept so reviewers can see the original. **Reset history** under
**Settings** deletes the copies too. The IBM Plex fonts load from Google Fonts; without a connection a system font is used.

## Layout

| Path | What it does |
|---|---|
| `apkit/policy.py` | Tolerance, limits, statuses |
| `apkit/models.py` | Invoice, PO and vendor structures |
| `apkit/intake.py` | File checks |
| `apkit/refdata.py`, `apkit/posheet.py` | Purchase orders: sample or uploaded spreadsheet |
| `apkit/database.py`, `apkit/storage.py` | SQLite or PostgreSQL; run records |
| `apkit/extraction.py` | Claude reads the PDF |
| `apkit/mailbox.py`, `apkit/inbox.py` | Reads the mailbox; decides which attachments to process |
| `apkit/finance.py` | Which approvals finance has been told about, and sending the daily email |
| `interface/finance_email.py` | The text of that email |
| `interface/finance_panel.py` | Reviewing and sending it, and the reminder on the dashboard |
| `interface/watcher.py` | Checks the mailbox in the background |
| `interface/arrivals.py` | The mailbox card, what needs a person, email activity |
| `interface/recent.py` | Tags, names and amounts shared by the listing pages |
| `interface/register.py` | The list on the Invoices page |
| `interface/order_register.py` | The list on the Purchase Orders page. A row opens like an invoice's |
| `interface/scorecard.py`, `interface/supplier_register.py` | Supplier figures; the list on the Suppliers page |
| `interface/queue_register.py` | The list on the Review Queue page |
| `interface/trace.py` | Joins each value read to where it is printed on the PDF |
| `apkit/validation.py` | Completeness, date and arithmetic checks |
| `apkit/matching.py` | Identifies the vendor and the purchase order |
| `apkit/rules.py` | Duplicates, vendor and PO status, supplier GSTIN, comparison with the PO |
| `apkit/settings.py` | Rules and other settings changed in the app |
| `apkit/pipeline.py` | Runs the stages, decides and records the result |
| `apkit/review.py` | Records a reviewer's corrections and decision |
| `app.py`, `app_pages/` | Entry point and the seven pages |
| `interface/` | Screen components: sidebar and header, PDF viewer, tables, charts, background analysis |
| `interface/discrepancies.py`, `interface/marks.py` | Findings as invoice against PO; which printed values to mark in the preview |
| `interface/insight.py` | Dashboard, queue and PO utilisation figures |
| `.streamlit/config.toml`, `style.css` | Design tokens: colours, type, spacing |
| `interface/corrections.py` | The form for correcting what was read |
| `interface/theme.py`, `solid.css`, `dark.css` | The Solid and Dark palettes, chosen under **Settings**, **Appearance** |
| `.claude/skills/interface-design/` | Design guidance used for the interface (by Dammyjay93, MIT licence). The app does not need it to run |
| `data/expected_results.json` | The correct answer for each sample |
