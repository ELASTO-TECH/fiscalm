// Recurring invoices (docs/openapi.json): their rows in Automatizări with the engine's client,
// total and next invoice, Oprește / Pornește / Șterge, the task of one not issued, and Repetă lunar under a saved draft.
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import type { Recurrence, State } from "@/lib/types";
import { at, deferred, fixture, fixtureIdentity, json, type Call, renderApp, answer } from "./helpers";

beforeEach(() => localStorage.clear());

const page = () => screen.findByText("Automatizări", { selector: ".ttl" });
const main = () => within(screen.getByRole("main"));
const toast = () => document.querySelector(".toast")?.textContent;
const row = (name: string) => main().getByText(name, { selector: "b" }).closest(".row") as HTMLElement;
/** NORD's recurring invoices: the fixture's stopped one, then its running one. */
const recurrences = () => fixture().recurrences;

describe("recurring invoices in Automatizări", () => {
  it("Oprește posts recurrence-pause for the firm, stays on the page and reads the state again", async () => {
    at("?co=NORD&tab=automatizari");
    const api = renderApp({ onPost: () => json({ ok: true, message: "Regula a fost oprită.", id: "rule-maintenance", recurrences: [] }) });
    await page();
    const before = api.gets("NORD").length;
    await userEvent.click(main().getByRole("button", { name: "Oprește emiterea lunară pentru Client Exemplu SRL" }));
    await waitFor(() => expect(toast()).toBe("Regula a fost oprită."));
    expect(api.posts().map((c) => [c.url, c.body])).toEqual([
      ["/web/api/invoicing/recurrence-pause", { co: "NORD", id: "rule-maintenance" }]]);
    await waitFor(() => expect(api.gets("NORD").length).toBe(before + 1)); // the answer has no state: it is read again
    expect(window.location.search).toBe("?co=NORD&tab=automatizari");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Pornește posts recurrence-resume, and the engine's refusal is shown as it says it", async () => {
    at("?co=NORD&tab=automatizari");
    const refusal = "Seria nu mai există. Adaugă din nou seria în Setări › Facturare, apoi pornește regula.";
    const api = renderApp({ onPost: () => json({ ok: false, message: refusal, id: "rule-hosting" }) });
    await page();
    await userEvent.click(main().getByRole("button", { name: "Pornește emiterea lunară pentru Persoană Exemplu" }));
    expect(await answer()).toMatch(/Persoană Exemplu.*NORD/);
    await waitFor(() => expect(toast()).toBe(refusal));
    expect(api.posts().map((c) => [c.url, c.body])).toEqual([
      ["/web/api/invoicing/recurrence-resume", { co: "NORD", id: "rule-hosting" }]]);
  });

  it("Șterge asks first, sends nothing when declined, and gives focus to the page's title after", async () => {
    at("?co=NORD&tab=automatizari");
    const api = renderApp({ onPost: () => json({ ok: true, message: "Regula a fost ștearsă.", id: "rule-hosting", recurrences: [] }) });
    await page();
    const del = main().getByRole("button", { name: "Șterge regula de emitere lunară pentru Persoană Exemplu" });
    await userEvent.click(del);
    expect(await answer(false)).toBe("Ștergi regula de emitere lunară pentru Persoană Exemplu? Facturile emise și ciornele rămân.");
    expect(api.posts()).toEqual([]);
    await userEvent.click(del);
    await answer();
    await waitFor(() => expect(toast()).toBe("Regula a fost ștearsă."));
    expect(api.posts().map((c) => [c.url, c.body])).toEqual([
      ["/web/api/invoicing/recurrence-delete", { co: "NORD", id: "rule-hosting" }]]);
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 }));
  });

  it("words what the engine says of a rule: why it is held, a month made and months missed, a client or total it no longer has", async () => {
    at("?co=NORD&tab=automatizari");
    const [stopped, running] = recurrences();
    const s: State = fixture();
    s.recurrences = [
      { ...stopped, client: null, total: null, reason: "missing_client", can_resume: false },
      { ...running, id: "r2", client: "Client Doi SRL", due_days: 0, reason: "rate_unavailable", last_period: "2026-09",
        last_invoice: { id: "i2", number: "NRD-44", client: "Client Doi SRL", at: "2026-09-01T00:00:00" },
        last_skipped: { recurrence: "r2", company: "NORD", from_period: "2026-07", through_period: "2026-08", count: 2, at: "2026-09-01T00:00:00" } },
      { ...stopped, id: "r3", client: "Client Trei SRL", reason: "missing_series", can_resume: false, last_period: "2026-10",
        last_invoice: { id: "i3", number: "NRD-40", client: "Client Trei SRL", at: "2026-09-01T00:00:00" } }, // October's was refused
      { ...stopped, id: "r4", client: "Client Patru SRL", reason: "invalid_template" },
      { ...stopped, id: "r5", client: "Client Cinci SRL", reason: "unsupported_currency", template: { ...stopped.template, currency: "EUR" } },
    ] satisfies Recurrence[];
    renderApp({ state: () => json(s) });
    await page();
    expect(row("Client șters").textContent).toBe("Client ștersFactură lunară, scadența la 15 zile.Oprită"
      + "Clientul nu mai există. Creează o regulă nouă dintr-o ciornă cu alt client.Șterge"); // the engine won't start it
    expect(row("Client Doi SRL").textContent).toBe("Client Doi SRL302,50 lei pe lună, scadența în ziua emiterii."
      + "Pornită. Următoarea emitere este programată pe 1 nov. 2 luni fără factură, până în august 2026.În septembrie 2026 s-a emis factura NRD-44."
      + "Cursul BNR nu a putut fi citit. Verificarea se reia automat.OpreșteȘterge");
    expect(within(row("Client Doi SRL")).getByRole("link", { name: "NRD-44" })).toHaveAttribute("href", "?co=NORD&tab=vanzari&iss=i2");
    expect(row("Client Doi SRL").querySelector(".ic")).toHaveClass("soon");
    expect(row("Client Trei SRL")).toHaveTextContent(`În octombrie 2026 s-a pregătit o ciornă.Seria ${stopped.series} nu mai există.`);
    expect(row("Client Patru SRL")).toHaveTextContent("Datele facturii nu mai sunt valide. Creează o regulă nouă dintr-o ciornă actualizată.");
    await userEvent.click(within(row("Client Patru SRL")).getByRole("button", { name: /^Pornește/ }));
    expect(await answer(false)).toContain("Dacă problema persistă, regula se oprește din nou.");
    expect(row("Client Cinci SRL")).toHaveTextContent("48,40 EUR pe lună");
    expect(row("Client Cinci SRL")).toHaveTextContent("BNR nu publică un curs pentru această monedă. Pentru o regulă nouă, alege altă monedă.");
  });

  it.each(["member", "readonly"] as const)("one the engine didn't issue is a task saying why, which opens its draft for a %s", async (role) => {
    at("?co=NORD&tab=sarcini");
    const s: State = fixture();
    const why = "Data emiterii nu poate fi înaintea ultimei facturi din serie.";
    s.recurring_refused = [{ id: "d1", client: "Client Exemplu SRL", recurrence: "rule-maintenance", why, at: "2026-10-27T00:00:00" }];
    renderApp({ state: () => json(s), principal: fixtureIdentity(role) });
    expect(await screen.findByText("Factura lunară pentru Client Exemplu SRL nu a fost emisă")).toBeInTheDocument();
    expect(screen.getByText(why)).toBeInTheDocument();
    const link = screen.queryByRole("link", { name: "Vezi ciorna" }); // the sheet opens for members only
    expect(link?.getAttribute("href") ?? null).toBe(role === "member" ? "?co=NORD&tab=vanzari&new=d1" : null);
  });

  it("offers only what the engine accepts, whatever the rule's state says", async () => {
    at("?co=NORD&tab=automatizari");
    const [stopped, running] = recurrences();
    const s: State = fixture();
    s.recurrences = [
      { ...stopped, client: "Client Unu SRL", can_resume: false },
      { ...stopped, id: "r2", client: "Client Doi SRL", can_resume: true, can_delete: false },
      { ...running, id: "r3", client: "Client Trei SRL", can_pause: false, can_resume: false },
    ] satisfies Recurrence[];
    renderApp({ state: () => json(s) });
    await page();
    const names = (n: string) => within(row(n)).queryAllByRole("button").map((b) => b.getAttribute("aria-label"));
    expect(names("Client Unu SRL")).toEqual(["Șterge regula de emitere lunară pentru Client Unu SRL"]);
    expect(names("Client Doi SRL")).toEqual(["Pornește emiterea lunară pentru Client Doi SRL"]);
    expect(names("Client Trei SRL")).toEqual(["Șterge regula de emitere lunară pentru Client Trei SRL"]);
  });

  it("under Toate firmele, a recurring invoice's switch posts for its own firm", async () => {
    at("?co=ALL&tab=automatizari");
    const api = renderApp({ onPost: () => json({ ok: true, message: "Regula a fost pornită.", id: "rule-hosting" }) });
    await page();
    const nord = within(screen.getByRole("region", { name: "NORD" }));
    expect(within(screen.getByRole("region", { name: "STUDIO9" })).queryByText("Persoană Exemplu")).toBeNull();
    expect(within(screen.getByRole("region", { name: "STUDIO9" })).getByRole("link", { name: /^Configurează emiterea lunară/ }))
      .toHaveAttribute("href", "?co=STUDIO9&tab=vanzari#drafts-h");
    const resume = nord.getByRole("button", { name: "Pornește emiterea lunară pentru Persoană Exemplu" });
    await userEvent.click(resume);
    expect(await answer(false)).toContain("NORD");
    expect(api.posts()).toEqual([]);
    await userEvent.click(resume);
    await answer();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].body).toEqual({ co: "NORD", id: "rule-hosting" });
    expect(window.location.search).toBe("?co=ALL&tab=automatizari");
  });
});

describe("Repetă lunar under a saved draft", () => {
  /** The draft's sheet, with Repetă lunar's fields open. */
  async function open() {
    at("?co=NORD&tab=vanzari&new=d1");
    const d = await screen.findByRole("dialog", { name: "Ciornă de factură" });
    const btn = await within(d).findByRole("button", { name: "Repetă lunar" });
    expect(btn).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(btn);
    expect(btn).toHaveAttribute("aria-expanded", "true");
    return within(within(d).getByRole("group", { name: "Repetă lunar" }));
  }
  const created = () => json({ ok: true, message: "Regula a fost creată.", id: "new-rule", recurrences: [] });

  it("starts from the draft's day and due days, and posts recurrence-create with them and the first month", async () => {
    const held = deferred<Response>();
    const api = renderApp({ onPost: () => held.promise });
    const g = await open();
    expect(g.getByLabelText("Ziua din lună")).toHaveValue("27"); // the draft is dated 27 oct
    expect(g.getByLabelText("Scadență, în zile")).toHaveValue("30"); // due 26 nov
    await userEvent.clear(g.getByLabelText("Ziua din lună"));
    await userEvent.type(g.getByLabelText("Ziua din lună"), "31");
    await userEvent.clear(g.getByLabelText("Luna de început"));
    await userEvent.type(g.getByLabelText("Luna de început"), "2026-12");
    await userEvent.click(g.getByRole("button", { name: "Activează emiterea lunară" }));
    const confirm = await screen.findByRole("dialog", { name: "Activezi emiterea lunară?" });
    expect(confirm).toHaveAccessibleDescription(/NORD.*Client Alfa SRL.*NRD.*decembrie 2026.*31.*30 de zile.*2.420,00 lei/);
    await answer();
    await waitFor(() => expect(g.getByLabelText("Ziua din lună")).toBeDisabled());
    await act(async () => held.resolve(created()));
    await waitFor(() => expect(toast()).toBe("Regula a fost creată."));
    expect(api.posts().map((c: Call) => [c.url, c.body])).toEqual([["/web/api/invoicing/recurrence-create",
      { co: "NORD", draft_id: "d1", version: 1, day: 31, due_days: 30, first_period: "2026-12" }]]);
    await waitFor(() => expect(screen.queryByRole("group", { name: "Repetă lunar" })).toBeNull()); // done: the fields close
    expect(screen.getByRole("dialog", { name: "Ciornă de factură" })).toBeInTheDocument(); // the draft stays open
    expect(screen.getByRole("button", { name: "Repetă lunar" })).toHaveFocus();
  });

  it("offers next month explicitly and never starts automatic issue on Enter alone", async () => {
    const api = renderApp({ onPost: created });
    const g = await open();
    expect(g.getByLabelText("Luna de început")).toHaveValue("2026-11");
    await userEvent.type(g.getByLabelText("Scadență, în zile"), "{Enter}");
    await answer(false);
    expect(api.posts()).toEqual([]);
    await userEvent.type(g.getByLabelText("Scadență, în zile"), "{Enter}");
    await answer();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].url).toBe("/web/api/invoicing/recurrence-create");
    expect(api.posts()[0].body).toEqual({ co: "NORD", draft_id: "d1", version: 1, day: 27, due_days: 30, first_period: "2026-11" });
  });

  it("Enter on Renunță closes the fields and sends nothing; Enter on Activează emiterea lunară sends once", async () => {
    const api = renderApp({ onPost: created });
    let g = await open();
    g.getByRole("button", { name: "Renunță" }).focus();
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(screen.queryByRole("group", { name: "Repetă lunar" })).toBeNull());
    expect(api.posts()).toEqual([]);
    await userEvent.click(screen.getByRole("button", { name: "Repetă lunar" }));
    g = within(screen.getByRole("group", { name: "Repetă lunar" }));
    g.getByRole("button", { name: "Activează emiterea lunară" }).focus();
    await userEvent.keyboard("{Enter}");
    await answer();
    await waitFor(() => expect(toast()).toBe("Regula a fost creată."));
    expect(api.posts().map((c: Call) => c.url)).toEqual(["/web/api/invoicing/recurrence-create"]);
  });

  it("waits for whole numbers, sends once, and keeps the fields open when the engine refuses", async () => {
    const held = deferred<Response>();
    const api = renderApp({ onPost: () => held.promise });
    const g = await open();
    const create = g.getByRole("button", { name: "Activează emiterea lunară" });
    await userEvent.clear(g.getByLabelText("Ziua din lună"));
    expect(create).toBeDisabled();
    await userEvent.type(g.getByLabelText("Ziua din lună"), "1,5");
    expect(create).toBeDisabled();
    await userEvent.clear(g.getByLabelText("Ziua din lună"));
    await userEvent.type(g.getByLabelText("Ziua din lună"), "40");
    expect(create).toBeDisabled();
    await userEvent.clear(g.getByLabelText("Ziua din lună"));
    await userEvent.type(g.getByLabelText("Ziua din lună"), "15");
    await userEvent.click(create);
    await answer();
    await waitFor(() => expect(g.getByLabelText("Ziua din lună")).toBeDisabled());
    await userEvent.click(create);
    const refusal = "Pentru emiterea lunară, alege o ciornă fără avans și fără dată de livrare.";
    await act(async () => held.resolve(json({ ok: false, message: refusal, id: null })));
    await waitFor(() => expect(toast()).toBe(refusal));
    expect(api.posts()).toHaveLength(1);
    expect(screen.getByRole("group", { name: "Repetă lunar" })).toBeInTheDocument();
  });

  it("warns before an immediate start, remembers a duplicate on input edits and focuses the firm's rules link", async () => {
    const api = renderApp({
      onPost: () => json({ ok: false, code: "duplicate_recurrence", message: "Există deja o regulă identică." }),
    });
    const g = await open();
    const today = fixture().today;
    const start = g.getByLabelText("Luna de început");
    await userEvent.clear(start);
    await userEvent.type(start, today.slice(0, 7));
    const day = g.getByLabelText("Ziua din lună");
    await userEvent.clear(day);
    await userEvent.type(day, today.slice(8));
    await userEvent.click(g.getByRole("button", { name: "Activează emiterea lunară" }));
    const question = await screen.findByRole("dialog", { name: "Activezi emiterea lunară?" });
    expect(question).toHaveAccessibleDescription(/Factura pentru luna aceasta se poate emite la următoarea verificare automată.*Modificările ulterioare/);
    await answer();
    const rules = await g.findByRole("link", { name: "Vezi regulile de emitere" });
    expect(rules).toHaveAttribute("href", "?co=NORD&tab=automatizari#r-NORD-Facturare");
    expect(rules).toHaveFocus();
    await userEvent.type(day, "{Enter}");
    expect(api.posts()).toHaveLength(1);
    await userEvent.clear(day);
    await userEvent.type(day, "28");
    expect(g.queryByRole("link", { name: "Vezi regulile de emitere" })).toBeNull();
    await userEvent.clear(day);
    await userEvent.type(day, today.slice(8));
    expect(g.getByRole("link", { name: "Vezi regulile de emitere" })).toBeInTheDocument();
    expect(day).toHaveFocus();
    await userEvent.type(day, "{Enter}");
    expect(api.posts()).toHaveLength(1);
  });

  it.each([
    ["2027-02-27", false],
    ["2027-02-28", true],
  ] as const)("on %s, clamps day 31 in a shorter month for the immediate confirm warning (%s)", async (today, immediate) => {
    const s = { ...fixture(), today };
    renderApp({ state: () => json(s) });
    const g = await open();
    const start = g.getByLabelText("Luna de început");
    await userEvent.clear(start);
    await userEvent.type(start, "2027-02");
    const day = g.getByLabelText("Ziua din lună");
    await userEvent.clear(day);
    await userEvent.type(day, "31");
    await userEvent.click(g.getByRole("button", { name: "Activează emiterea lunară" }));
    const question = await screen.findByRole("dialog", { name: "Activezi emiterea lunară?" });
    const pattern = /Factura pentru luna aceasta se poate emite la următoarea verificare automată/;
    if (immediate) expect(question).toHaveAccessibleDescription(pattern);
    else expect(question).not.toHaveAccessibleDescription(pattern);
    await answer(false);
  });

  it("drops a deferred recurrence-create answer after leaving the draft", async () => {
    const held = deferred<Response>();
    renderApp({ onPost: () => held.promise });
    const g = await open();
    await userEvent.click(g.getByRole("button", { name: "Activează emiterea lunară" }));
    await answer();
    await waitFor(() => expect(g.getByLabelText("Ziua din lună")).toBeDisabled());
    await userEvent.click(within(screen.getByRole("dialog", { name: "Ciornă de factură" })).getByRole("button", { name: "Închide" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Ciornă de factură" })).toBeNull());
    await act(async () => held.resolve(json({ ok: false, code: "duplicate_recurrence", message: "Regula există deja." })));
    expect(screen.queryByRole("group", { name: "Repetă lunar" })).toBeNull();
  });

  it("returns to the reload action when another session changed the template", async () => {
    renderApp({ onPost: () => json({ ok: false, code: "stale_draft", message: "Ciorna a fost modificată." }) });
    const g = await open();
    await userEvent.click(g.getByRole("button", { name: "Activează emiterea lunară" }));
    await answer();
    expect(await screen.findByRole("button", { name: "Reîncarcă ciorna" })).toBeVisible();
    expect(screen.getByText("Ciorna a fost modificată.", { selector: "#inv-stale" })).toHaveFocus();
    expect(screen.queryByRole("group", { name: "Repetă lunar" })).toBeNull();
  });

  it("closes the schedule while entering another customer", async () => {
    const api = renderApp();
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Adaugă un client" }));
    expect(screen.queryByRole("group", { name: "Repetă lunar" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Repetă lunar" })).toBeNull();
    expect(api.posts()).toEqual([]);
  });

  it("isn't offered while the draft has unsaved changes", async () => {
    renderApp();
    const d = within(await screen.findByRole("dialog", { name: "Ciornă de factură" }));
    await d.findByRole("button", { name: "Repetă lunar" });
    await userEvent.type(d.getByLabelText("Produs sau serviciu"), " extra");
    expect(d.queryByRole("button", { name: "Repetă lunar" })).toBeNull();
  });
});
