# Changelog

Product versions describe fiscalm releases. The API and the ledger schema have their own
version numbers. Back up before upgrading; see [self-hosting](docs/self-hosting.md).

## 0.7.0 (2026-12-25)

- Ledger schema 54, upgraded automatically at startup from schema 52. Back up first.
- AI-assisted bank matching decides what a line is while the engine verifies exact money:
  settling matching invoices (including lei invoices rounded to whole lei), linking
  merchant-to-supplier names, explaining historical invoices without settling them, and
  recognising refunds, budget taxes and firm cards. Missing documents are named on the
  transaction line with a direct upload action; unpriced documents are read once on demand.
- Card debits for multi-seller online orders and emailed receipts (rides, meals) are
  explained from authenticated merchant emails when every amount agrees to the cent.
- Uploaded receipts are read immediately instead of waiting for the next tick. Receipt
  matching handles phone/watch card numbers, excludes cash and voucher-covered parts,
  retries refused readings safely, and recognises paper copies with letter series.
- Payment mails no longer raise confirmation tasks (`mail-proof` action removed):
  authenticated processor mail that passes every check still settles its invoice on its
  own, while anything less is noted on the invoice until its bank debit arrives.
- Credit text parsing treats `S.R.L.`, `C.I.F.` and `C.U.I.` as words rather than invoice
  series, and secret file cleanup preserves concurrently saved integration credentials.

## 0.6.0 (2026-12-21)

- The ledger stays at schema 52.
- From Toate firmele, choose a company when adding an invoice, a document or a
  partner. Uploads keep their destination if you switch companies or resize the window.
- Settings and search take you to bank accounts, invoice imports and integrations.
  After a bank authorisation, sign in and choose the accounts for the right company.
- Editing the seller keeps your invoice in progress. Before issuing an invoice or
  starting a monthly schedule, check the client, total and dates. Two confirmations
  of the same schedule for the same draft version create one new rule.
- Sarcini can show urgent tasks separately. Payment files explain which statement
  is missing. Marking a payment checks the balance you saw, even after filtering.
- Both themes use the colours of fiscalm.ro. Invoice fields and totals fit narrow screens.

## 0.5.0 (2026-12-12)

- The ledger stays at schema 52.
- Acasă shows amounts to pay and collect before tasks. From Toate firmele, open the
  transactions that need an explanation for each company.
- Administrators see setup first for a new company with no activity or tasks.
  The dashboard distinguishes missing bank balances from a confirmed zero.
- Search, dates and filters sit together. Selected invoices show a total for each
  currency. Closing the selection bar clears invoices hidden by search or paging too.
- Resizing the window keeps the current search, selected invoices and keyboard focus.
- Account setup shows progress through sign-in and recovery and accepts a six-digit
  code pasted with spaces. When adding a company, fiscalm checks for an invalid or
  duplicate CUI before contacting ANAF.

## 0.4.0 (2026-12-12)

- The ledger stays at schema 52.
- Acasă shows tasks above setup. A task opens the selected card, even on a later page.
  Each company has its own monthly accountant’s pack in Sarcini.
- Tranzacții keeps the selected dates across filters and the current page on refresh.
  The options take less room on a phone. A replacement CSV starts with fresh column choices.
- Pregătește plățile opens De plătit. Switching between invoices and receipts clears the filters.
  When a file header cannot be read, the other documents can still upload.
- When a debit fits several items, the choice and confirmation identify the supplier or payee.
- A monthly report links to its statement transactions and the accountant’s pack.
- Search recalls the selected document on the same page. Partner details appear above invoices.
  Invoice lines show product codes in the picker.
- Setări groups account and access controls together. The company editor links to bank accounts
  and invoice history. Integration forms can retry a failed refresh without closing.

## 0.3.0 (2026-12-10)

- Ledger schema 52, upgraded automatically at startup. Back up first.
- Payment orders mailed by the accountant are recognised by their content, not their file name.
  A valid OP from an address not saved in Setări › Contabil waits in Sarcini to be imported or
  refused; it is no longer dropped as a non-invoice.
- An issued invoice that SPV has no copy of can be edited from its sheet instead of reversed.
- Mail intake: documents that plainly are no invoices are no longer filed or asked about; a
  scanned page is read as a picture too.
- Uploads nothing could read are counted, raised as a task and completed by a person.
- A transfer that names its invoice's whole number and exact amount settles it, whatever account
  it went to.
- A purchase debited twice is raised; a card purchase the bank posts as two lines is not.
- A copy of an e-Factura invoice stays out of the accountant's pack; a late receipt is said and
  can be marked as sent.
- An invoice marked paid from the firm's account or card is asked about when the statements show
  no such debit.

## 0.2.0 (2026-12-05)

- Ledger schema 51, upgraded automatically at startup. Back up first.
- Wise Business statements: PDFs (one per balance and month) or the month's ZIP, uploaded in
  the app or with `fiscalm ingest`. Every balance, jars included, becomes an account of the
  firm. A statement is imported only when its balances add up, every page is there and it covers
  one whole month. Card payments reach the matchers; conversions, cashback and the firm's own
  transfers never pay anything.
- A month is complete only with the statement of every account the firm held, at every bank.
  The report and Extrase lunare say which statement is still missing.
- An invoice issued before the firm's start date can be tracked from the transaction sheet
  (Urmărește încasarea), from its PDF too, and its payment linked right away. The same invoice
  is never tracked twice.
- A supplier's invoice and its receipt (same supplier, invoice number and total), whether added
  by hand, mailed or uploaded, in either order, are one expense: the receipt shows as a second
  file of the invoice and the accountant's pack holds the invoice once. Different invoices that
  only share an amount stay apart.

## 0.1.10 (2026-11-30)

- Uploaded till receipts fill their date, amount and shop whenever the reading passes the engine's
  checks; the AI's own confidence no longer holds them back. A receipt that prints no currency is
  RON when its seller has a Romanian tax id. Readings already stored fill on the next run, with no
  new AI request.
- A receipt read with doubt still never marks an e-Factura invoice paid and never moves an
  install-wide upload to a firm.

## 0.1.9 (2026-11-30)

- Ledger schema 49, upgraded automatically at startup. Back up first.
- Receipt photos are read with the subscription CLIs (Claude, Codex) too. Uploads that
  never got an answer are read again after the upgrade.
- An unread upload in Cheltuieli says why: no AI integration, or AI unavailable, with a
  link to Integrări.

## 0.1.8 (2026-11-29)

- Ledger schema 48, upgraded automatically at startup. Back up first.
- A till receipt paid partly with meal or gift vouchers (TICHETE VALORICE, BONURI
  VALORICE, TICHET, VOUCHER) is matched to its card debit by the card part printed on it,
  when card and vouchers add up to the total. The whole total stays the expense in the
  accountant's pack, and the document shows how much the card and the vouchers paid.
- A receipt paid with vouchers never marks an e-Factura invoice paid at the till; it can
  still be linked to it as the invoice's document.

## 0.1.7 (2026-11-26)

- Ledger schema 47, upgraded automatically at startup. Back up first.
- Invoice PDF redesigned: the total due and the due date at the top, seller, client and
  dates in cards, the IBAN and bank in a panel at the end. Issued invoices download in the
  new layout. A typed bank name is limited to 100 characters.
- Receipts and invoices uploaded to Bondrop or Cheltuieli are read with AI: date, amount,
  shop and card fill in when the reading is sure, the upload goes to the firm it names as
  buyer, and it joins the accountant's pack once its date and amount are known.
- A read till receipt finds the one e-Factura invoice of its purchase (same supplier tax
  id, exact total, invoice within a week); one showing card or cash marks it paid.
- A received credit note naming its invoice in one part of a note links it; stored credit
  notes are read again once.
- Invoice form: a VAT change keeps a line's price with VAT, and saving keeps the delivery
  date.
- Older BT PDFs (2019-2020 daily, 2022 monthly) read debits and credits by the account's
  own totals.

## 0.1.6 (2026-11-26)

- Ledger schema 45, upgraded automatically at startup. Back up first.
- A debit with the exact amount of exactly one candidate settles on its own, even when the
  bank text names no supplier; a name match no longer waits for a first confirmation. Only
  real ambiguity goes to a person.
- A stored statement copy ingested again is recorded and matched as a duplicate.
- Settlement reports: real amounts, one report per payout, refund lines flagged, multi-sheet
  XLSX, presets for Romanian couriers and processors, reports by mail from named senders.
  A batch that passes every check settles from the first report.
- Credit notes naming no invoice cancel the one invoice they exactly reverse; a partly
  credited invoice pays its net remaining amount.
- AI proposes transaction explanations and applies only sure labels; a payment mail it reads
  as sure proof settles its invoice, anything less waits in Sarcini for one tap.
- Receipts: no more line-by-line transcription; an uploaded receipt can be named as a card
  payment's bon.
- Bank: single-account and partial statement uploads, account opening and closing dates in
  Setări › Bănci și conturi, reminders that warn when statements are behind.

## 0.1.5 (2026-11-25)

- A BT statement whose final balance falls alone on the next page is read correctly and
  its lines are matched. Statements stored before can be fixed with `fiscalm ingest` on
  the same file.
- Quarterly and older daily BT PDFs are imported.
- `fiscalm ingest` reads plain BT PDFs under any name; one bad file is refused, not the
  whole import.
- A BT month may start on its first banking day or on the day an account was opened.

## 0.1.4 (2026-11-25)

- Older BT PDFs are read, and accounts opened after a statement's month are not required
  for it (`fiscalm company opened`).
- One month of BT PDFs can be imported together, one per account or daily, in
  `fiscalm ingest` and in Încarcă extras; all files are stored or none.
- Every BT PDF, from mail, the CLI or the app, must hold all of the firm's BT accounts.
- Unassigned uploads open from Toate firmele.

## 0.1.3 (2026-11-20)

- Ledger schema 39, upgraded automatically at startup. Back up first.
- One receipt upload link can serve every firm of the install; the buyer on the receipt
  decides the firm.
- Bank statements accepted in the app now go into the accountant's pack.
- BT statements that print `CUI:<n>` without a space are accepted.
- History import never files a label or a date as an invoice number; such PDFs wait in
  review. New `fiscalm history correct` fixes or removes a wrong history PDF row.

## 0.1.1 (2026-11-20)

- Anonymous daily install statistics in Live, on by default. Administrators can turn them
  off in Setări › Sistem or with `FISCALM_TELEMETRY=0`.

## 0.1.0 (2026-11-20)

First public release. User-facing release notes are published with the
[GitHub Release](https://github.com/ELASTO-TECH/fiscalm/releases).

- Ledger schema 38. Later releases upgrade it with recorded, transactional migrations at
  startup; older code refuses a newer ledger.
- Any number of companies, with their bank accounts, accountant and integrations.
- Accounts with password plus TOTP or passkeys, recovery codes, installation-wide roles,
  user-owned API tokens, an HTTP API and an MCP server.
- Received and issued invoices read from ANAF e-Factura; payments and collections matched
  against bank statements.
- Invoicing: sellers, clients, products, managed invoice series, a bank account per invoice,
  drafts, PDF and CIUS-RO XML, storno, recurring invoices
  and submission to SPV (ANAF TEST in Sandbox, production in Live).
- Bank statements: BT PDF, CAMT.053, MT940 and mapped CSV uploads, statements from mail, and
  transactions read through Enable Banking.
- Supplier invoices read from mail over read-only IMAP; expenses show their document source.
- Acasă charts for cash flow, balances and estimated VAT.
- Settlement reports from marketplaces, couriers and Shopify Payments, collecting a whole batch
  of invoices against one bank credit.
- Orders from Shopify, eMAG, WooCommerce and PrestaShop, invoiced from fiscalm.
- History import: e-Factura XML and ZIP, SAGA, PDF and SmartBill unpaid-invoice exports.
- Payment files for BT Go and the accountant's monthly pack as a ZIP to download and send.
- Sandbox and Live modes, a Docker Compose install (web, scheduler and backup services), backups and a daily
  release check.
