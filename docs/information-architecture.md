# Information architecture

What fiscalm is made of, what each thing is called, and how one leads to another. New screens, API resources
and copy follow this document; a change to it comes first, in its own PR. Sections 1 to 4 describe the product model; section 5 lists work still to build.

## 1. Entities

One name per thing, used the same way in the app (Romanian), the API (English) and the code.

| App (RO) | API / code | What it is | Identified by |
|---|---|---|---|
| **Firmă** | `company` | A company whose books this install keeps (SRL, PFA). Financial records belong to exactly one, except mail awaiting placement; installation services, access and mode do not (below). | `key` (ledger) |
| **Partener** (Client, Furnizor) | `partner` | Another company or person the firm trades with. Client and Furnizor are roles, not two entities: one partner can be both. | CUI or VAT id; a name when there is none |
| **Factură primită** | `invoice` (received) | A supplier's invoice: from e-Factura, or a mailed invoice. | e-Factura message id, or document sha |
| **Factură emisă** | `issued` | An invoice the firm issued: drafted and issued in fiscalm, or read back from SPV. | id; series + number once issued |
| **Produs** | `product` | One firm's catalog entry, of kind `produs` or `serviciu`: name, optional code (SKU), unit (buc, oră, lună, kg…), default unit price and currency, VAT rate accepted by the invoicing engine, optional description, and archived flag. | `id`, within one firm |
| **Storno** | `issued` with `reverses` | An issued invoice that reverses (part of) another. Never a separate kind in lists: it shows under the invoice it reverses. | as above |
| **Bon / chitanță** | `document` | A receipt: the photo of a bon fiscal (with its card slip), or a PDF. | sha256 of the file |
| **Plată** | `payment` | An order to pay something (an invoice, a tax, the accountant): a row prepared for the bank file. | `id` (public); `item_id` (ledger) |
| **Fișier de plăți** | `payment_file` | A named batch of payments a person makes for one firm, imported in the bank as one file (in the paying bank's format; BT Go is the first). Its name is proposed as "<firm> plăți <day>" and can be changed while it is open. A firm can have several. **Deschis** until a person says "Am importat în bancă": it still takes payments, and once downloaded it says when it changed and must be downloaded again. **Importat** after that, closed. **Confirmat** when evidence proves every payment in it. An invoice's payment is in at most one file. | `id` |
| **Tranzacție** | `transaction` | One line of an account's movements, from a statement, a partial statement (CSV) or the bank connection: a debit (money out) or a credit (money in). Each one has an **explanation** (section 4) or is **de explicat**. | account + bank reference |
| **Extras** | `statement` | One bank statement of one firm: an account and a month. | firm + account + month |
| **Încasare** | `collection` | Money in for issued invoices: one credit transaction and the one or more issued invoices it covers, with any difference named (the courier's fee, a part still owed). Made by fiscalm (exact rules), from a Decontare, or by the user (section 4). An issued invoice paid in cash or by offsetting is marked, not an Încasare: there is no transaction. | the credit transaction |
| **Comandă** | `order` | An order from a shop (WooCommerce, PrestaShop, Shopify, eMAG or the API): the source of one Factură emisă, with its payment method (card, ramburs, transfer) and its AWB. Not a section and not a list: in lists an order appears only as the invoice it became, first a draft, then the issued invoice. Automatic issue happens only when the shop's rule in Automatizări (Emitere automată) is on and the installation is Live. An order that fails fiscalm's checks never becomes a draft; it raises a Sarcină. A refund after issue is a storno draft on the issued invoice. eMAG order tasks open their own sheet (`ord`). Order numbers, AWBs and buyer details are data from the shop: shown and searched, never used to build a link or choose an action. | firm + channel + the shop's order id |
| **Decontare** | `settlement` | The report a courier or card processor (a partner: FAN Courier, Sameday, Cargus, DPD, GLS, Stripe, Netopia, PayU) sends with a payout: which issued invoices one credit contains and the fee kept back. Evidence for an Încasare, not a second kind of collection. fiscalm settles from it on its own only as a whole: same firm, net equal to the credit to the cent, every line one open invoice of that firm (AGENTS.md non-negotiable 3); a report received by email or matched against a legacy statement without a stored checksum needs a person to confirm the credit. Its column meanings are saved on the partner, never as a separate "payer". | firm + partner + report reference |
| **Raport lunar** / **Dosar pentru contabil** | `report` / `pack` | One firm's month: what came in and went out, what is still missing, and the pack sent to the accountant. | firm + month |
| **Mesaj de repartizat** | `mail` | A mail that may hold a receipt and couldn't be placed on its own. It belongs to no firm until the user places it: every firm's view lists it, and placing it gives it to one. | mail key |
| **Cheltuială** | `expense` | One purchase, with every document that proves it: a received invoice, a bon fiscal or chitanță, or both when they are the same purchase (the invoice's `bon`). Listed once, whichever documents it has; its sheet shows them together with the payment or card transaction. Not stored on its own: fiscalm derives it from the invoice and the receipt. | `<co>:invoice:<id>`, else `<co>:document:<sha>` (variable components URL-escaped); sheet params `inv` / `doc` keep the raw invoice / document ids |
| **Sarcină** | `task` | Something that waits for the user's decision: a payment that fits several invoices, a mail to place, an uploaded receipt nothing could read (opens `doc`, where its date and amount are typed), an issued invoice SPV rejected, a month ready for the accountant, an order a shop sent that fiscalm refused, a ramburs delivered but not paid after the usual days (opens `iss`), a returned parcel, a storno to decide (opens `iss`), a payment file to download, to confirm as imported or with a question about it (opens `pf`), a settlement that settles nothing or has no credit in a statement yet (opens `set`), automatic payments waiting for last month's statement (uploads it; an invoice a person adds never waits). Not stored on its own: fiscalm derives it from the entity it is about (it opens that entity's sheet), and it disappears when that entity no longer needs a decision. It belongs to its entity's firm; a mail to place belongs to none, and an install-wide problem (an integration that fails for every firm) to none either. | kind + the entity's id (firm-qualified) |
| **Regulă** (Automatizare) | `rule` | Something fiscalm does on its own, through the same guarded engine actions a user would trigger, never a new path. A rule may prepare locally (a draft, a payment in a payment file through the same checks); an outward effect (an upload to SPV) only in Live. A rule never pays, never sends mail, never marks anything paid or settled, never resolves an ambiguous match, never confirms a bank import, never regenerates a missing file: those stay decisions, and a refusal becomes a Sarcină. The rules (`rules.py`): upload issued invoices to SPV, prepare the accountant's pack, place receipts from an upload link (Bondrop), add chosen suppliers' invoices to the newest open payment file, or a new one (RON, no issues), and client payment reminders (text to copy). Recurring invoices (`recurrences`) issue an invoice each month through `issue()`; one it refuses stays a draft with a Sarcină saying why. | id |

**Setări** groups the current firm's bank accounts, imports, invoicing and accountant under its name. **Administrare**
covers firms, integrations and users. **Cont și acces** and **Sistem** follow. The URL uses `sec` for each page.

| Page | `sec` | What |
|---|---|---|
| **Mod** | `mod` | Sandbox or Live, for administrators. The switch covers all firms, asks first, names what changes and confirms identity when the session's last confirmation is older than ten minutes. |
| **Cont** | `cont` | The signed-in account's password, authenticator, passkeys (Chei de acces (passkey)), recovery codes and sessions, and a count of the person's API keys linking directly to Chei API. Inside the app frame; before the first firm and during setup it stands alone, with the API keys themselves. |
| **Firme** | `firme` | Firms (added by CUI), names used on documents, the invoice logo (saved separately on selection) and **Bănci și conturi**. Each firm lists its ANAF connection and inboxes. Selecting a connection opens its Integrări sheet. Missing connections link to the matching Integrări section for the firm being edited. **Cont pentru plăți** takes the RON IBAN for payment files. The same choice on a new invoice explains its effect before saving. Only the CLI can replace it. **Adaugă un cont pentru facturi și extrase** never sets a paying account. **Conectează o bancă** shows the selected bank next to the picker. Each bank lists its accounts and their dates, then **Importul tranzacțiilor**. Direct access comes first while connecting a new bank. Existing banks show the principal source (from `bank.connections.bank_sources`) first. Every available source works at once. **Conexiune directă** opens Enable Banking, reconnects or ends direct reads. The bank returns to a public page without company data. Its link opens `?tab=setari#banci`. The administrator chooses the firm that started the connection, or goes straight to its accounts if there is only one firm. **Extrase prin e-mail** links the relevant inboxes or their settings. A protected statement password stays write-only. **Încărcare manuală** opens the statement upload in Tranzacții (`#incarca-extras`), where balances and statements live. |
| **Contabil** | `contabil` | Choose a partner with a CUI or add a supplier after checking the ANAF result. Save the accountant separately, with optional addresses for the monthly pack and incoming payment orders. |
| **Facturare** | `facturare` | The details printed on invoices, including the firm’s bank account, VAT status and logo. The same form opens inside an invoice without discarding unsaved edits. Each firm has its own series, next numbers and issued counts, the default (new invoices start in it), Adaugă o serie, Setează ca implicită, and Șterge seria only while no issued invoice, draft or recurring invoice uses it (else the engine's reason). A series' numbers never go back. |
| **Integrări** | `integrari` | Installation connections, any number of each kind: ANAF, AI service, mail, Google Drive archive, Enable Banking (open banking: the install's application, used by every firm's bank connection), shops (WooCommerce, PrestaShop, Shopify, eMAG). Only shops belong to one firm, named in their `company` field. AI, ANAF and mail setup appears here only, never on a firm's checklist. No firm's bank settings. Secrets are write-only. Each opens its sheet (`int`). The ANAF and mail links in the firm editor open in a new tab so unfinished edits in each form stay in place. An ANAF connection or an inbox serves Toate firmele (later ones too) or the firms chosen in its Firme field, asked on adding and editable later; the choice is hidden with one firm, and each row names its firms. The ANAF section warns about a firm two connections cover (the engine reads it with one) or none covers. |
| **Utilizatori** | `utilizatori` | Accounts and installation-wide roles: Administrator, Membru, Doar citire. Administrators only; each opens its sheet (`usr`). |
| **Linkuri și chei API** | `acces` | Members and readers see **Chei API** and their own keys. Administrators also manage Bondrop receipt links and see who owns each key. Search opens the matching Bondrop or Chei API heading. Revoking a shared link closes it for all firms. |

The Setări overview lists these pages first; a connection that needs a person (ANAF, mail reading) shows on the
Integrări row. It ends with **Sistem**: the version and, for administrators only, the release check ("Verifică versiunile noi"),
the last sync, backups and the sync log, collapsed. "Sincronizează acum" asks for confirmation because
the scheduler runs active automations for all firms, including recurring invoices. The request acknowledges
queuing only. The backup download also covers all firms. Signing out is in Cont.
Create the first series in Setări › Facturare or when saving an invoice for the first time. Both forms suggest the same series and next number. Add more series from settings or the invoice form’s Adaugă o serie… option.

## 2. Relations

How the entities connect. A sheet links to the related entities it shows; not every relation below is shown on
both ends yet (section 5).

```
Partener ─┬─< Factură primită >─── Plată >─── Fișier de plăți
          │          │                 │
          │          ├── Bon            └──── Tranzacție (debit) >── Extras
          │          └── Storno primit
          └─< Factură emisă ─┬── Storno (emis)
                             ├── Comandă (magazin, AWB)
                             ├── Tranzacție (credit = încasare) >── Extras
                             │       └── or Decontare (raport curier / procesator) ── Tranzacție (credit)
                             └── SPV: index, stare, recipisă
Raport lunar ── every Factură, Bon, Extras, Tranzacție of that firm and month, and the Dosar
```

| From | Leads to |
|---|---|
| Factură primită | its Partener; its Plată (and the Fișier de plăți it is in); the Tranzacție that paid it, or the Bon; Storno-uri primite; the Raport of its month |
| Factură emisă | its Partener; its Comandă (shop, order number, AWB), if it came from a shop; the Tranzacție that collected it, the Decontare line that did, or the manual mark; the Storno that reverses it, or the invoice it reverses; its SPV state; each line's Produs, when linked; PDF and XML; the Raport of its month |
| Produs | its firm; the Factură emisă lines that reference it |
| Partener | its invoices (primite, emise), what is owed either way, the bank accounts it was paid from or to, its CUI data from ANAF; for a courier or processor, what it holds for the firm and its Decontări; the associations the user made for it (section 4) |
| Plată | what it pays (Factură, Taxă, contabil); its Fișier de plăți; the Tranzacție that confirmed it |
| Fișier de plăți | its payments, each with what it pays and its proof; its downloads |
| Tranzacție | what it settled (Factură, Plată, Factură emisă), or the candidates when it fits several, or, for a transfer to an account no invoice lists, the invoices of exactly its amount dated up to 45 days before it ("Verifică plata din extras"; a person confirms; a debit without an IBAN, such as a card or direct debit, settles the one invoice of its exact amount on its own); for a credit explained by a Decontare, every invoice it collected and the fee; its Extras |
| Decontare | its credit or nearest candidate when the transaction is still in the firm's list; each line's Factură emisă and AWB; the fee |
| Bon | the Factură primită of the same purchase (if any); the card Tranzacție |
| Raport lunar | every entity of the month, and what is missing |

Rules:
- **One way to name a thing.** A partner is always shown by its name (CUI under it), an invoice by partner + number
  + amount, a transaction by date + counterparty + amount. Never an internal id.
- **Counts open their filtered lists.** This includes "Restante (3)", "2 tranzacții de explicat" and "Urgente (4)".
- **Nothing is a dead end.** Every sheet has at least one way forward (a related entity or an action) and one way
  back (the browser's back, the close button).
- **A firm is always in the URL.** Under "Toate firmele" every row carries its firm's name, and opening it switches
  nothing: the sheet acts for the row's own firm.

## 3. Navigation

### Account access

The shell is public; financial pages require a signed-in account. Sign-in is a passkey (cheie de acces) in a compatible browser over HTTPS,
offered first where it works unless the device last signed in with the password, or a username and password followed by an authenticator (TOTP) code.
**Nu mai am acces** takes the username and a recovery code; the engine then asks a password account for its password
and a new authenticator, and signs it in after the new recovery codes, while a passkey-only account replaces its key
and signs in with the new one. The first
account is set up from a one-time link, with a locally generated QR code or a passkey, and its recovery codes are
acknowledged as saved. A new installation then asks for one thing, the first firm (its CUI; ANAF fills in the rest),
and opens Acasă. It starts in Sandbox without asking; Live is chosen later in Setări › Mod. Installation services (ANAF,
mail and AI) are configured once in Setări › Integrări, including when no connection exists yet.
The firm's bank, earlier invoices and shops wait on the **Configurarea firmei** card on Acasă. A second firm is added in
Setări › Firme.

**Setări › Cont** is available to every role. **Utilizatori** is administrator-only. Roles apply to every firm.
Search, navigation and actions follow the session's capabilities; read-only accounts keep records and document
downloads while actions that change money or records are hidden or disabled. Sensitive actions open **Confirmă
identitatea** for the same account; cancelling never performs the pending action. A session change in another tab
rechecks identity and clears the previous owner's forms.

**Caută** opens a firm's accounts by IBAN keyword and history by import keyword, naming each firm under **Toate firmele**
from three characters. Both pages link back to **Setări**, wherever the shortcut was opened.
Provider names and common terms like SPV also open the relevant **Integrări** section. Both shortcuts check permissions.
After opening a record, **Caută** recalls the query and highlights the same result if still available.
Dismissing search or changing the company, page or filters clears the selection.

An uncertain PDF under **Importă facturi** links to its original. Review whether the selected firm issued or received the
invoice. Switching firms asks for that choice again. A different destination or an exclusion needs confirmation. Excluded
copies stay excluded when uploading the same file for that firm.

### Desktop (1100px and wider): the left column

```
[Firma ˅]                      company switcher; Toate firmele is one of its entries
[Caută            ⌘K]          searches partners, invoices (number, amount), receipts, sections
[+ Adaugă]                     Upload, new invoice, storno, Bondrop links (admins), partner, product or service
Acasă
Sarcini              9         every open task
Bani
  Vânzări                       issued invoices and drafts
  Cheltuieli         Restante (4)   received invoices, bonuri and chitanțe
  Fișiere de plăți
  Tranzacții         4         the count is De explicat (one firm only)
Firma
  Parteneri
  Produse
  Rapoarte
  Automatizări
──────────────
Setări                         a dot when a new release exists; under it, once a check has run,
  Sincronizat 27 oct, 09:10    the last sync
```

The column is navigation only: no amounts. Amounts live on Acasă and on each section.

### Phone: the tab bar

A floating nav over the page, above the safe area: a round **Caută** on the left, a capsule with the daily work as
icons (**Acasă**, **Sarcini**, **Cheltuieli**, **Tranzacții**, each named for screen readers), and a round **+** on the
right. Sarcini and Tranzacții carry their counts as on the desktop column (every open task; De explicat, one firm only),
read in their names. The four destinations are links with `aria-current`; **+** is a button named "Adaugă" that opens the
same menu as "+ Adaugă" in a sheet (`aria-expanded`, focus moves into it, Escape and closing return focus to the button);
it is never the current page. Under Toate firmele, choose a firm in the sheet before starting. Closing it clears that choice.
The page scrolls under the nav and keeps its last row clear of it.

Under Toate firmele, Tranzacții shows no count and opens the last single firm chosen, as the sections below do.

The top bar at the head of every page holds the company switcher, **Mai mult** and the Setări gear. Mai mult
is a link to its own page (`tab=mai-mult`), listing Vânzări, Fișiere de plăți, Parteneri, Produse, Rapoarte and Automatizări, so every
section is at most two taps from the top of any page. It stays current on its page and on the sections it lists; the
gear is current on Setări, and Tranzacții only in the tab bar. Setări is reached only from the gear.

### The sections

| Section | Holds |
|---|---|
| **Acasă** | The date and quick actions sit above De plătit and De încasat. Both totals link to the invoices and show overdue amounts. Up to three tasks follow the pair on phones and sit beside it on wider screens. The next pair shows bank balances and the VAT estimate when available. Choose the current month, 3, 6 or 12 months or the calendar year for cash flow. Below are accounts, invoice aging, VAT, top clients and suppliers, product sales, money held by couriers and processors and the next 30 days of due dates. Under Toate firmele, Pe firme shows the breakdown by company. The company shortcuts open Acasă for that company and keep the selected period. For administrators, **Configurarea firmei** below the tasks links to the unfinished steps for Banca, Facturi anterioare and Magazine in Setări. For a firm with no financial records or tasks, setup and accounting links appear first. Situația financiară expands the full dashboard. The card disappears when complete or hidden. Setări › Firme can show it again. |
| **Sarcini** | Toate shows the paged list. Urgente filters across every page, including under Toate firmele. The urgent count on Acasă goes straight to this filter. ANAF warnings are per firm. A retry in one firm cannot hide a request to reconnect another. Each row names its firm when there are several. Each row opens or acts on the task's entity for the row's own firm. A task chosen on Acasă is highlighted here. If it falls beyond the first page, it appears above the page controls. Client payment reminders appear here with their text to copy. |
| **Vânzări** | A manual collection can be cancelled from the invoice. The unconfirmed amount excludes credit notes and linked payments. Issued invoices and drafts: filters (Toate, De încasat, Restante), search, month, SPV state. Factură nouă and storno start here. For an intra-community supply, fill in a missing client region beside the total. It is required only at issue and saves with the draft. The update fills only a blank region on the selected client. A changed VAT ID, country or conflicting region stops both writes. Modifică factura hides actions on the saved copy. Escape returns to that copy. The editor flags invalid dates and line values at the field. The confirmation shows the revised estimated total, including lines priced with VAT. If the invoice changed elsewhere, unsaved values remain available to copy. A reversal identifies the firm, client and amount. After a partial return it covers all remaining lines, even beyond the first page. The confirmation binds the original version and the remaining count. The read-only reversal draft for a shop return shows its original invoice, lines and total. Preview, issue and delete are the only actions, including when opened on a later day. A missing draft links back to sales. For an unknown submission, search ANAF when connected or verify the exact upload index before saving it. The alternative to mark the invoice as unsent requires an empty index and confirmation. The eMAG review names the firm, shows the customer and invoice total when issued, and links to the original draft or invoice. Both decisions check the return and invoice version shown. An eligible return opens a new reversal draft directly after confirmation. Closing the task is a separate decision and leaves the order and invoice alone. |
| **Cheltuieli** | A manual mark shows the amount awaiting proof after credits and linked debits. For a payment file item marked from the CLI, the amount comes from that item, even if a credit arrived later. Every Cheltuială, in two categories (header button: Încarcă bon sau factură, photos or PDFs from this device; one opens its sheet, several open Bonuri și chitanțe): **Facturi** (e-Factura and mailed invoices) and **Bonuri și chitanțe**. A purchase with both an invoice and a bon is one row in both categories, marked "Factură și bon", with one sheet: the invoice's, with the bon on it. Filters: Toate, De plătit, Restante; for bonuri, Toate and Fără factură. A receipt shows its document and which accountant’s pack will include it. If the supplier is excluded, the receipt shows the exclusion. Members can correct eligible receipts with the original beside the form on desktop or under **Vezi documentul** on a phone. Cancel discards the edits. Search and month. In De plătit and Restante of one firm each invoice the engine lets a person act on has a checkbox. The selection bar shows the count and totals by currency. **Marchează ca plătită** and **Pune în fișier** both list the selected invoices and their balances. A change to a selected amount blocks an open confirmation when the row refreshes. The server checks the balance again when marking an open invoice, including one hidden by search. Closing the bar clears all choices. **Pune în fișier** asks which file: the newest open file (the default), another open file, or **Fișier nou** with the proposed name; with no open file, only the new file's name. If the chosen file disappears, the user must choose again. An invoice's sheet offers the same. An invoice already in a file names it and links to it; one marked can't be chosen; an approved payment without a file can be put in one. The engine decides which invoices are eligible. |
| **Fișiere de plăți** (`tab=plati`) | The firm's payment files only, newest first: name, created date, payments, total and state (Deschis; Deschis, modificat după descărcare; Importat, 1 din 2 confirmate; Confirmat). Alege facturi de plătit opens Cheltuieli for members, including from a populated list. The sheet identifies the missing month of the bank statement, an unset paying account or an unsupported bank format. Administrators can open the statement upload or bank settings for that firm. Sandbox explains the additional mode restriction. A link that names another firm offers to switch to the owner before showing the file or its actions. A file opens its sheet (`pf`): its payments, each with its proof; while open, Descarcă fișierul (Descarcă din nou after a download), Am importat în bancă once the current version is downloaded, removing a payment, Redenumește, and Șterge fișierul when it is empty; a confirmation before removal, deletion or recording the bank import (the download date identifies the version), its download history and a warning when it changed since the last download (downloading again never locks it); the engine's questions about it (a file missing from its folder, an unknown file beside it). Confirmed payments are also in Tranzacții. |
| **Tranzacții** | Every transaction of the firm's accounts, newest first, with what explains it: **De explicat** first, then Toate, Intrări, Ieșiri, and search. Beside the title, **Încarcă extras sau raport**: *Încarcă extrasul* (the account is asked only for a CSV, when the firm has several) or *Încarcă un raport de decontare*. Beside the list (below it on a phone): the accounts, one line each with its balance and last read, a bank connection ending or ended with **Reconectează banca**, and for an administrator the way to Bănci și conturi, where accounts are added; the statements by month; what couriers and processors hold. |
| **Parteneri** | One list of clients and suppliers (filters Toți, Cu sold, Cu restanțe). Header button: Partener nou, a firm added by its CUI as a supplier or a client, ANAF filling in the rest. A partner's sheet shows what is owed each way with Factură nouă and Modifică. Detalii (CUI or VAT id, address, known IBANs, ANAF state) comes next, collapsed when the partner has invoices. Below are any amounts held by the courier or processor, received and issued invoices, settlements and linked records. Administrators confirm before including eligible supplier invoices in payment files automatically or excluding the partner’s documents from the accountant’s pack. Each affects the named firm, including outstanding items. |
| **Rapoarte** | One report per month per firm and the accountant's pack (anchors `#rezolvat` and `#pachet`). A month's received invoices list purchases as Cheltuieli does. Statement rows open their transaction in place. **Vezi dosarul** and the month on Acasă open the pack actions and document list. A missing statement links administrators to **Încarcă extrasul**. When the month has changed, choose between downloading the updated pack and confirming that the previous version already went to the accountant. |
| **Automatizări** | The rules of section 1, grouped Facturare (SPV upload, with the day after issue it sends, chosen only while it is on; each shop's Emitere automată; then each recurring invoice with Oprește / Pornește / Șterge; Configurează emiterea lunară opens Vânzări at #drafts-h with a way to create a draft if there are none. A saved draft's Repetă lunar proposes next month and asks before activating automatic issue, with a check that this draft version is still current. An immediate start is flagged before confirmation. If the same version and monthly schedule were already confirmed, the form links to the firm’s rules. Resuming a rule asks for confirmation too), Plăți (one row per supplier whose invoices go into the payment file) and Documente (the accountant's pack, each Bondrop link), each with its state, what waits on it, fiscalm's reason when it is held, and Oprește / Pornește where allowed (`can_pause`, `can_resume`). Pausing automatic SPV uploads explains that invoices issued while paused will still need a manual upload. Resuming uploads, shop invoicing or payment file inclusion asks about that firm first. Remembered associations are listed here too. Under Toate firmele, the same groups per firm. |
| **Setări** | The overview and the pages of section 1. |

Toate firmele shows Acasă, Sarcini, Vânzări, Cheltuieli, Parteneri and Automatizări for every firm at once. The
other sections need one firm: opened under Toate firmele, they show the last single firm chosen and put it in the URL
(`co=<firm>`), so a link always names the firm it shows.
In Toate firmele, Factură nouă, Partener nou and document uploads ask which firm to use. A shared partner
opens in the chosen firm through Deschide în. Empty sales and purchases offer administrators Importă facturi
for a single firm. In filtered lists, Șterge filtrele returns to all records in that category and firm.
Produse adds either a product or a service to the catalog.

### URL

Everything the screen shows is in the query, so a link, a reload and the back button return to the same place
(`app/src/lib/nav.ts`):

```
?co=<firm|ALL>&tab=<section>&sec=<page>&<sheet>=<id>&side=&f=&month=&per=&from=&to=&for=
tab:   home (default), sarcini, vanzari, cheltuieli, plati, tranzactii, parteneri, produse, rapoarte, automatizari, setari, mai-mult
sec:   setari only: "" (overview), mod, cont, firme, contabil, facturare, integrari, utilizatori, acces (Chei API or Linkuri și chei API)
side:  cheltuieli only: "" (Facturi) or bonuri (Bonuri și chitanțe)
f:     cheltuieli, vanzari, parteneri: "", open, late; tranzactii: "" (De explicat), all, in (Intrări), out (Ieșiri)
month: rapoarte: the open report (YYYY-MM); tranzactii: the month listed
per:   home only: "" (Luna curentă), 3luni, an
from, to: tranzactii only: the days a number on Acasă counts (ISO dates, both included)
sheets: inv (factură primită, or the cheltuială it belongs to), iss (factură emisă), doc (bon), mail, p (partener),
        tx (tranzacție), pf (fișier de plăți), set (decontare: firm-qualified id), ord (eMAG order task: firm-qualified id),
        new (factură nouă: "1" or a draft id), for (with new=1: the partner to invoice),
        int (setari: an integration's id, or "new:<kind>"), usr (setari › utilizatori: an account)
under Toate firmele, a sheet opened from a row or from another sheet carries that row's firm
```

One sheet at a time. Opening a related entity from a sheet pushes a history entry, so back returns to the previous
sheet, then to the list. Closing a sheet returns to the list it was opened from.

### API resources (v1)

The HTTP routes, fields and relation ids are defined in [openapi.json](openapi.json). Settings and integrations are
app-only; not every entity above has a public resource route.

### Firmă › Produse

Each firm keeps its products and services in **Produse**, under **Firma** on desktop and in the firm
menu (Mai mult) on phone, at `tab=produse`; a product opens with `prod=<id>`.
The catalog needs one firm and follows the last-single-firm fallback under Toate firmele.
A product can be archived and restored. Deletion is allowed only while no draft or issued invoice line references it;
a referenced product can only be archived. Archived entries stay on existing lines and in sales history,
but cannot be chosen for a new line.

Choosing a product on a Factură emisă draft fills the line's name, unit, unit price and VAT defaults.
The price prefills only when the product and draft currencies match; otherwise a price must be entered.
The line keeps its own values and may be edited independently. Codes are optional and need not be unique. A line may reference only a product of
that invoice's firm, or have no product. Editing or archiving a product never changes an issued invoice.
Acasă groups issued sales by product, net of storno, with quantity and invoice count for the selected
month or twelve months. Lines without a product appear as **Fără produs**. Revenue stays per currency;
quantities with different units are not added together.

## 4. Money: what moved, and what explains it

fiscalm keeps two lists that meet: **documents** say what is owed (issued and received
invoices, receipts, taxes), **transactions** say what moved in the firm's accounts. Reconciling is making the links
between them. The transaction list and sheets show those explanations.

### Every transaction has an explanation

| Explanation | For | Made by |
|---|---|---|
| **Încasare** | a credit: the issued invoices it covers, the difference named | fiscalm (exact rules), a Decontare, or the user |
| **Plată** | a debit: the payment it confirms, and so the received invoice or tax it pays | fiscalm (the payment's IBAN, amount and reference), the AI integration when sure and the invoices are its exact sum, or the user |
| **Bon** | a debit: the receipt or foreign invoice that proves it | fiscalm (the document's exact amount, or its amount at the statements' own rate, its day and its supplier, by name or as the AI knows it) |
| **Bani returnați** | a purchase whose merchant returned the whole sum, and the credits that returned it | fiscalm, said when the list is read; the user may explain it otherwise |
| **Din istoric** | a payment or a collection of an invoice from before the firm's start, which stays without a payment state | fiscalm (it fits that one invoice of all the firm has, and no other line does), said when the list is read; the user may explain it otherwise |
| **Transfer între conturi** | money between two of the firm's own accounts | fiscalm (both ends seen, one naming the other's account), or the user |
| **Avans de trezorerie** | the owner's money in or out | the user, or an association the user made |
| **Fără document** | a bank fee, interest, a tax paid to the budget, a personal card spend: a label the user picks, kept for the accountant | the user, an association the user made, the bank's own fee and Treasury lines, or the AI integration when sure and no open document fits the amount |

A transaction without one is **de explicat**. Acasă shows the count and opens that list in Tranzacții.
Under Toate firmele, the total has a separate link for each firm with transactions to explain. fiscalm proposes an explanation when it has one and never applies on its own a proposal that could be
wrong (AGENTS.md non-negotiables 2 and 3); the user confirms it or picks something else. With an AI integration, the
lines left to explain get its proposal (Propunere AI: a label, an advance, a partner and the invoices that add up to
the amount), checked by the engine and confirmed on the sheet when the AI isn't sure, or say which document isn't here ("Lipsește factura
AA 7150", "Lipsește bonul, combustibil"): an invoice's number only when the bank's text writes it and the firm doesn't have it.

### The user explains what fiscalm can't

On a transaction's sheet (`tx`): **Plătitor** (**Furnizorul facturii** for a debit) and **Ce acoperă** (one or more of
that partner's open invoices, or a prepared payment). **Adaugă un furnizor** opens the ANAF lookup over a debit
and selects the new supplier without posting an explanation. Changing the partner clears the prior choices.
Changing the documents clears the reason and note for the old difference. The alternative is a label (Fără document, Avans de trezorerie, Transfer între
conturi). A debit can also be a **Bon / chitanță** (upload a photo or review an existing upload and confirm the payment it belongs to) or wait for its invoice
(**Aștept factura**, a note that reserves nothing). The invoice the bank details name at its exact amount is proposed
first, and a line the bank marks as its fee starts on Fără document, Comision bancar; neither is applied alone. The amounts don't have to agree: fiscalm shows the difference and the
user names it (Comision curier sau procesator, Rest de încasat, Comision bancar, Diferență de curs). A part still owed keeps the invoice open for
that part. One transaction still explains one set of documents: a second explanation replaces the first, never adds
to it. Every link the user makes can be undone from the same sheet, and the partner's sheet lists it.

From a link the user makes, fiscalm can offer to remember it: "transfers from this IBAN are Client Exemplu SRL",
"this card is personal" (Card personal). These are associations the user owns and sees on the partner's sheet, the
transaction's sheet and in Automatizări. **Șterge regula** asks which rule to remove (`memory-forget`) and leaves
existing explanations in place. **Anulează asocierea** on a transaction undoes its explanation, keeping the rule. A
Fără document or Avans association explains on its own the lines of that account, card or merchant still to explain,
older ones too, unless a person undid that line's explanation. The
explanations are the `tx-link` and `tx-unlink` actions ([openapi.json](openapi.json)).

### Couriers and processors hold money for the firm

A courier collecting cash on delivery or a processor collecting card payments is a partner that holds the firm's
money until it pays out. fiscalm shows it as **La curieri și procesatori**: per partner, the issued invoices it
collected for the firm (delivered, paid by card) and has not paid out yet. On upload, check the firm, the payout date and either the saved payer or the columns of a new format. The date range comes from the engine. The payout is one credit, minus the
partner's fee. Its Decontare lists the invoices, the gross, the fee and the net. A manual confirmation names the firm, payer, bank credit and the number of invoices. Withdrawing a pending report rechecks other pending reports and can confirm a matching collection. Without a report, the user links the credit to the invoices
on its sheet. The partner's balance goes back to zero once every collected invoice is paid out; what stays is a
parcel delivered but not paid, a refund or a fee to look at.

### Acasă, Tranzacții, Sarcini, Fișiere de plăți

- **Acasă** answers "how is the firm doing": the numbers in section 3 and at most three tasks.
- **Tranzacții** answers "what moved, and is everything explained": the list above, per account or all of them.
- **Sarcini** keeps every other decision in one list; transactions de explicat are counted on Acasă and explained in
  Tranzacții.
- **Fișiere de plăți** keeps the bank files the person made: what each holds, which to download and import, and what each imported file paid; money that already moved is checked in Tranzacții.

### Documents for a person to send

The accountant's pack is one ZIP per firm and month: fiscalm freezes its document set, a person downloads it
(**Descarcă dosarul**) and confirms it was sent (**Marchează ca trimis**). Invoice sheets offer PDF and XML downloads.
Reminder tasks show their subject and text with **Copiază textul**. There is no draft and no send action.

## 5. Planned

Not built yet:

- **Produse**: the catalog, invoice-line links and per-product sales described above.

- **Sarcini**: date groups (Săptămâna aceasta, Fără termen), filters by domain (Plăți, Facturi, Tranzacții,
  Contabil), transactions de explicat in the list, and a history of decided tasks once decisions are recorded as
  events.
- **Relations on both ends**: every relation shown in both entities' sheets, as rows naming the other entity the
  way its own list does.
- **Vânzări**: a filter by origin (Manual or each shop) and a state for ramburs invoices the courier holds; an
  order sheet (`ord`) for every shop, with a way to discard an order fiscalm refused.
- **Tranzacții**: linking a receipt to a card debit by hand.
- **Setări**: a log of what fiscalm did, newest first.
- **Automatizări**: rules written as "Dacă … atunci … dar nu dacă …", where fiscalm fixes the "dar nu" guards
  (an unusual amount) and sends the item to Sarcini instead.
