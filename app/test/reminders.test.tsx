import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { lunaName } from "@/lib/format";
import { allWith, answer, at, fixture, fixtureIdentity, json, renderApp, taskState } from "./helpers";

beforeEach(() => { localStorage.clear(); at("?co=NORD&tab=sarcini"); });

it.each([false, true])("copies reminder text locally with LIVE=%s and never posts", async (live) => {
  const s = taskState(); s.live = live;
  const user = userEvent.setup();
  const copy = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
  const api = renderApp({ state: () => json(s) });
  const summaries = await screen.findAllByText("Text pentru reamintire");
  await user.click(summaries[0]);
  const details = summaries[0].closest("details")!;
  await user.click(within(details).getByRole("button", { name: "Copiază textul" }));
  const t = s.reminder_tasks[0];
  expect(copy).toHaveBeenCalledWith(t.subject + "\n\n" + t.body);
  expect(within(details).getByRole("status")).toHaveTextContent("Textul a fost copiat.");
  expect(api.posts()).toEqual([]);
});

it("opens the owning firm from a reminder under ALL and offers no link when the invoice is missing", async () => {
  at("?co=ALL&tab=sarcini");
  const s = taskState();
  s.reminder_tasks = [{ ...s.reminder_tasks[0], warning: "Extrasele sunt în urmă." }, { ...s.reminder_tasks[0], id: "other", warning: null }];
  renderApp({ all: () => json(allWith(s)) });
  const warning = await screen.findByText("NORD. Extrasele sunt în urmă.");
  const reminder = s.reminder_tasks[0].id;
  const invoice = s.issued.find((r) => r.id === reminder || r.local_id === reminder)!;
  expect(within(warning.closest(".task") as HTMLElement).getByRole("link", { name: "Vezi factura" }))
    .toHaveAttribute("href", `?co=NORD&tab=sarcini&iss=${encodeURIComponent(invoice.id)}`);
  const fallback = screen.getByText("NORD. Copiază mesajul și trimite-l clientului prin e-mail.");
  expect(within(fallback.closest(".task") as HTMLElement).queryByRole("link")).toBeNull();
});

it("prepares the company ZIP then confirms exactly the displayed snapshot", async () => {
  at("?co=NORD&tab=rapoarte&month=2026-09");
  const initial = fixture(); initial.live = false;
  const prepared = structuredClone(initial);
  const report = prepared.reports.find(r => r.month === "2026-09")!;
  report.status = "prepared"; report.version = "a".repeat(64); report.prepared_at = "2026-10-03T14:20:00"; report.mark = "m1";
  const api = renderApp({ state: () => json(initial),
    onPost: () => json({ ok: true, message: "", state: prepared }) });
  const opened: string[] = [];
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) { opened.push(this.getAttribute("href")!); });
  await userEvent.click(await screen.findByRole("button", { name: "Descarcă dosarul" }));
  expect(api.posts()[0].body).toEqual({ co: "NORD", month: "2026-09" });
  // One tap prepares and downloads the version the engine froze; the same ZIP stays a link after.
  const zip = "/web/packfile?co=NORD&month=2026-09&v=" + "a".repeat(64);
  await waitFor(() => expect(opened).toEqual([zip]));
  expect(await screen.findByRole("link", { name: "Descarcă dosarul" })).toHaveAttribute("href", zip);
  await userEvent.click(screen.getByRole("button", { name: "Marchează ca trimis" })); // one tap: Anulează marcarea undoes it
  expect(document.querySelector(".ask")).toBeNull();
  await waitFor(() => expect(api.posts()).toHaveLength(2));
  expect(api.posts()[1].url).toContain("pack-sent");
  expect(api.posts()[1].body).toEqual({ co: "NORD", month: "2026-09", version: "a".repeat(64), mark: "m1" });
});

it("undoes a sent mark on the month", async () => {
  at("?co=NORD&tab=rapoarte&month=2026-09");
  const s = fixture(); s.live = false;
  Object.assign(s.reports.find(r => r.month === "2026-09")!, { status: "sent", version: "a".repeat(64), sent_on: "2026-10-04", mark: "m2" });
  const api = renderApp({ state: () => json(s), onPost: () => json({ ok: true, message: "", state: s }) });
  await userEvent.click(await screen.findByRole("button", { name: "Anulează marcarea ca trimis" }));
  await waitFor(() => expect(api.posts()[0].url).toContain("pack-unsent"));
  expect(api.posts()[0].body).toEqual({ co: "NORD", month: "2026-09", version: "a".repeat(64), mark: "m2" });
});

it("raises two debits of one purchase as a task that opens the second one", async () => {
  at("?co=NORD&tab=sarcini");
  const s = fixture();
  s.transactions.double_debits = [{ id: "0f3a9c1d7b2e", rrn: "630700123456", amount: "2473.49", currency: "RON", date: "2026-10-03", who: "AEROLINII EXEMPLU", count: 2, latest: "second" }];
  renderApp({ state: () => json(s) });
  const task = (await screen.findByText("Posibilă debitare dublă")).closest(".task") as HTMLElement;
  expect(task).toHaveTextContent("AEROLINII EXEMPLU: 2 debitări de câte 2.473,49 lei pe 3 oct. Verifică la bancă și contestă dacă e nevoie.");
  expect(within(task).getByRole("link", { name: "Vezi tranzacția" })).toHaveAttribute("href", "?co=NORD&tab=sarcini&tx=second");
});

it("asks about an invoice marked as paid with the firm's card that the statements don't show", async () => {
  at("?co=NORD&tab=sarcini");
  const s = fixture();
  const r = s.invoices.find((x) => x.status === "marked")!;
  Object.assign(r, { unproved: true, paid_method: "card", paid_at: "2026-10-17T10:00:00", total: "175.50", left: "125.50",
    credits: [{ id: "c1", number: "CR-100", amount: "-50.00", date: "2026-10-14" }] });
  renderApp({ state: () => json(s) });
  const task = (await screen.findByText(`Plata către ${r.supplier} nu apare în extras`)).closest(".task") as HTMLElement;
  expect(task).toHaveTextContent(`Factura ${r.number} este marcată ca plătită cu cardul pe 17 oct.`);
  expect(task).toHaveTextContent("125,50 lei");
  expect(task).not.toHaveTextContent("175,50 lei");
  expect(within(task).getByRole("link", { name: "Vezi factura" })).toHaveAttribute("href", `?co=NORD&tab=sarcini&inv=${r.id}`);
});

it("keeps both firms' tasks for the same month and prepares the chosen firm's pack", async () => {
  at("?co=ALL&tab=sarcini");
  const api = renderApp({ onPost: () => json({ ok: true, state: fixture("STUDIO9") }) });
  const buttons = await screen.findAllByRole("button", { name: "Descarcă dosarul" });
  expect(buttons.map((b) => b.closest(".task")?.querySelector("p")?.textContent))
    .toEqual([expect.stringMatching(/^NORD\./), expect.stringMatching(/^STUDIO9\./)]);
  await userEvent.click(buttons[1]);
  expect(api.posts()).toEqual([{ url: "/web/api/pack-prepare", method: "POST", body: { co: "STUDIO9", month: "2026-09" } }]);
});

it("offers a readonly account the prepared ZIP but not the prepare", async () => {
  at("?co=NORD&tab=sarcini");
  const s = fixture();
  const ready = s.reports.find((r) => r.status === "ready")!;
  const prepared = { ...ready, month: "2026-08", status: "prepared" as const, version: "b".repeat(64) };
  s.reports = [...s.reports.filter((r) => r.month !== prepared.month), prepared];
  ready.held = 1; // an upload without date and amount stays out of the pack: said next to it
  ready.late = 2; // receipts of a month already sent ride in this pack: said too
  const api = renderApp({ state: () => json(s), principal: fixtureIdentity("readonly") });
  await screen.findByText(`Dosarul pe ${lunaName(ready.month)}: de pregătit`);
  expect(screen.getByRole("link", { name: "Un document în afara dosarului" })).toHaveAttribute("href", "?co=NORD&tab=cheltuieli&side=bonuri");
  expect(screen.getByRole("link", { name: "2 documente din luni anterioare" })).toHaveAttribute("href", `?co=NORD&tab=rapoarte&month=${ready.month}`);
  expect(screen.getByRole("link", { name: "2 plăți fără document, 1.373,45 lei" })).toHaveAttribute("href", `?co=NORD&tab=tranzactii&month=${ready.month}`); // a task's report has no counts
  expect(screen.queryByRole("button", { name: "Descarcă dosarul" })).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Descarcă dosarul" })).toHaveAttribute("href", "/web/packfile?co=NORD&month=2026-08&v=" + "b".repeat(64));
  expect(api.posts()).toEqual([]);
});

it("prepares a changed month again instead of offering its old ZIP", async () => {
  at("?co=NORD&tab=sarcini");
  const initial = fixture(); initial.live = false;
  const old = initial.reports.find((r) => r.status === "ready")!;
  Object.assign(old, { status: "prepared", version: "a".repeat(64), prepared_at: "2026-10-03T14:20:00", stale: true });
  const again = structuredClone(initial);
  Object.assign(again.reports.find((r) => r.month === old.month)!, { version: "c".repeat(64), prepared_at: "2026-11-11T09:05:00", stale: false });
  const api = renderApp({ state: () => json(initial), onPost: () => json({ ok: true, message: "", state: again }) });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  expect(await screen.findByText(/^Pregătit pe 3 oct, 14:20\. După pregătirea dosarului/)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Descarcă dosarul" })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Am trimis versiunea anterioară" }));
  expect(await answer(false)).toContain("doar documentele din versiunea anterioară");
  expect(api.posts()).toEqual([]);
  await userEvent.click(screen.getByRole("button", { name: "Actualizează și descarcă" }));
  expect(api.posts()[0].url).toContain("pack-prepare");
  expect(api.posts()[0].body).toEqual({ co: "NORD", month: old.month });
  const link = await screen.findByRole("link", { name: "Descarcă dosarul" });
  expect(link).toHaveAttribute("href", `/web/packfile?co=NORD&month=${old.month}&v=${"c".repeat(64)}`);
  expect(screen.getByText(/^Pregătit pe .*09:05\.$/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Actualizează și descarcă" })).not.toBeInTheDocument();
});

it("records the displayed earlier pack only after confirming its month and firm", async () => {
  const s = fixture(), old = s.reports.find((r) => r.status === "ready")!;
  Object.assign(old, { status: "prepared", version: "b".repeat(64), stale: true, mark: "snapshot" });
  const api = renderApp({ state: () => json(s), onPost: () => json({ ok: true, message: "", state: s }) });
  await userEvent.click(await screen.findByRole("button", { name: "Am trimis versiunea anterioară" }));
  expect(await answer()).toContain("septembrie 2026 pentru NORD?");
  await waitFor(() => expect(api.posts()).toEqual([{
    url: "/web/api/pack-sent", method: "POST", body: { co: "NORD", month: old.month, version: old.version, mark: "snapshot" },
  }]));
});

it("tells a readonly account who sends the pack, not to mark it sent", async () => {
  const s = fixture();
  const r = s.reports.find((x) => x.status === "ready")!;
  Object.assign(r, { status: "prepared", version: "b".repeat(64), prepared_at: "2026-10-03T14:20:00", stale: false });
  renderApp({ state: () => json(s), principal: fixtureIdentity("readonly") });
  expect(await screen.findByText("Doar un membru sau un administrator poate marca dosarul ca trimis.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Marchează ca trimis" })).not.toBeInTheDocument();
});
