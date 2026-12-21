// Bank connections (open banking): the bank card's line and button, leaving for the bank only to an https address,
// and the task before access ends. The engine decides every state.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App, { ShellSkeleton } from "@/components/App";
import { Authentication } from "@/components/Authentication";
import { leave, safePage } from "@/components/BankConnect";
import type { BankStatus, CompaniesConfig, State } from "@/lib/types";
import { at, becomeVisible, fixture, fixtureAll, fixtureIdentity, fixtureIntegrations, json, server, renderApp, answer, choose } from "./helpers";

const BT: BankStatus = { bank: "bt", name: "Banca Transilvania", connect: "ready",
  connection: { state: "ok", valid_until: "2027-01-20", last_read: "2026-10-26", accounts: ["0001"], error: null } };
const ING: BankStatus = { bank: "ing", name: "ING Bank", connect: "ready", connection: null };
const OTP: BankStatus = { bank: "otp", name: "OTP Bank", connect: "not_supported", connection: null };

function config(banks: BankStatus[]): CompaniesConfig {
  const acc = (id: string, last4: string, bank: string, bank_name: string) =>
    ({ id, iban_last4: last4, currency: "RON", bank, bank_name, pays: bank === "bt", retired: null, opened: null, statement_senders: [], last_statement: null });
  return { companies: [{ key: "NORD", name: "NORD", legal_name: "Atelier Nord SRL", cui: "11111110", palette: "amber", has_data: true,
    has_ron_account: true, iban_last4: "0001", banks,
    accounts: [acc("a1", "0001", "bt", "Banca Transilvania"), acc("a2", "0007", "ing", "ING Bank"), acc("a3", "0008", "otp", "OTP Bank")] }],
    palettes: ["amber"], limits: { key_pattern: "^[A-Z0-9]+$", reserved_keys: ["ALL"], name_max: 100 } };
}

async function bankCard(banks: BankStatus[], onPost?: NonNullable<Parameters<typeof server>[0]>["onPost"]) {
  at("?co=NORD&tab=setari&sec=firme");
  const api = renderApp({ companies: () => json(config(banks)), onPost });
  await userEvent.click(await screen.findByRole("button", { name: "Modifică NORD" }));
  return { api, region: within(screen.getByRole("region", { name: "Bănci și conturi" })) };
}

afterEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.restoreAllMocks();
});

it("stops direct reads only after confirmation, posting exactly the firm and bank", async () => {
  const { api, region } = await bankCard([BT]);
  const button = region.getByRole("button", { name: "Deconectează banca" });
  await userEvent.click(button);
  await answer(false);
  expect(api.posts().filter((p) => p.url.endsWith("/bank-disconnect"))).toHaveLength(0);
  await userEvent.click(button);
  await answer();
  await waitFor(() => expect(api.posts().filter((p) => p.url.endsWith("/bank-disconnect"))).toHaveLength(1));
  expect(api.posts().filter((p) => p.url.endsWith("/bank-disconnect"))).toEqual([
    expect.objectContaining({ method: "POST", body: { co: "NORD", bank: "bt" } }),
  ]);
  expect(window.location.search).toBe("?co=NORD&tab=setari&sec=firme");
});

describe("a bank's connection on its card", () => {
  it("says how a connected bank reads, offers to connect another and nothing for one the provider can't reach", async () => {
    const { region } = await bankCard([BT, ING, OTP]);
    const direct = within(region.getAllByRole("listitem").find((li) => li.textContent?.startsWith("Conexiune directă") && li.textContent.includes("Conectată"))!);
    expect(direct.getByText("Tranzacții actualizate pe 26 oct. Accesul expiră pe 20 ian 2027.")).toBeInTheDocument();
    expect(region.getByRole("button", { name: "Reconectează banca" })).toBeInTheDocument(); // a quiet link for a working one
    expect(region.getByRole("button", { name: "Conectează banca" })).toBeInTheDocument();
    const otp = within(region.getByRole("list", { name: "Surse de extrase de la OTP Bank" }));
    expect(otp.queryByRole("button", { name: /banca$/ })).toBeNull();
    expect(otp.getByRole("link", { name: "Încarcă extrasul" })).toBeVisible();
  });

  it("connecting posts the company and bank, then leaves for the provider's page", async () => {
    const to = vi.spyOn(leave, "to").mockImplementation(() => {});
    const { api, region } = await bankCard([ING], () =>
      json({ ok: true, message: "Urmează confirmarea în aplicația băncii.", done: { url: "https://tilisy.enablebanking.com/ais/start?x=1" }, state: null }));
    await userEvent.click(region.getByRole("button", { name: "Conectează banca" }));
    await waitFor(() => expect(to).toHaveBeenCalledWith("https://tilisy.enablebanking.com/ais/start?x=1"));
    expect(window.location.search + window.location.hash).toBe("?co=NORD&tab=setari&sec=firme#conn-NORD");
    expect(api.posts().find((p) => p.url.endsWith("/bank-connect"))).toMatchObject({ url: "/web/api/bank-connect", method: "POST", body: { co: "NORD", bank: "ing" } });
    expect(await screen.findByText("Urmează confirmarea în aplicația băncii.")).toBeInTheDocument();
  });

  it("never follows an address that isn't https, and says the engine's refusal", async () => {
    const to = vi.spyOn(leave, "to").mockImplementation(() => {});
    const { region } = await bankCard([ING], () => json({ ok: true, message: "", done: { url: "javascript:alert(1)" }, state: null }));
    await userEvent.click(region.getByRole("button", { name: "Conectează banca" }));
    await new Promise((r) => setTimeout(r, 50));
    expect(to).not.toHaveBeenCalled();
  });

  it("an expired or failing connection says so and asks for a reconnect", async () => {
    const expired = { ...BT, connection: { ...BT.connection!, state: "expired" as const } };
    const { region } = await bankCard([expired]);
    expect(region.getByText("Accesul a expirat. Conectează din nou banca.")).toHaveClass("late");
    expect(region.getByRole("button", { name: "Reconectează banca" })).toHaveClass("btn");
  });

  it("before open banking is set up, says where to set it up", async () => {
    const { region } = await bankCard([{ ...ING, connect: "not_set_up" }]);
    expect(region.queryByRole("button", { name: /Conectează/ })).toBeNull();
    expect(region.getByRole("link", { name: "Configurează Enable Banking" })).toHaveAttribute("href", expect.stringContaining("int=new%3Aopenbanking"));
  });
});

describe("Sarcini before access ends", () => {
  it("asks for a reconnect of the bank whose access ends within 14 days", async () => {
    const s: State = fixture();
    s.bank_connections = [{ ...BT, connection: { ...BT.connection!, state: "expiring", valid_until: "2026-11-06" } }];
    at("?co=NORD&tab=sarcini");
    renderApp({ state: () => json(s) });
    expect(await screen.findByText("Accesul la Banca Transilvania expiră pe 6 nov")).toBeInTheDocument();
    expect(screen.getByText("Confirmă din nou accesul în aplicația băncii.")).toBeInTheDocument();
  });

  it("an ended access is urgent; a failed read says why, with the last read that worked", async () => {
    const s: State = fixture();
    s.bank_connections = [{ ...BT, connection: { ...BT.connection!, state: "expired" } },
      { ...ING, connection: { state: "error", valid_until: "2027-01-20", last_read: "2026-10-20", accounts: ["0007"],
        error: "Banca permite doar câteva citiri pe zi. Preluarea se reia peste câteva ore." } }];
    at("?co=NORD&tab=sarcini");
    renderApp({ state: () => json(s) });
    expect(await screen.findByText("Accesul la Banca Transilvania a expirat")).toBeInTheDocument();
    expect(screen.getByText("Tranzacțiile de la ING Bank nu au putut fi citite")).toBeInTheDocument();
    expect(screen.getByText("Banca permite doar câteva citiri pe zi. Preluarea se reia peste câteva ore. Ultima actualizare pe 20 oct."))
      .toBeInTheDocument();
  });
});

it("a reconnect from the task goes to the bank like the card's", async () => {
  const to = vi.spyOn(leave, "to").mockImplementation(() => {});
  const s: State = fixture();
  s.bank_connections = [{ ...BT, connection: { ...BT.connection!, state: "expired" } }];
  at("?co=NORD&tab=sarcini");
  const api = renderApp({ state: () => json(s), onPost: () => json({ ok: true, message: "", done: { url: "https://tilisy.enablebanking.com/ais/start" }, state: null }) });
  await userEvent.click(await screen.findByRole("button", { name: "Reconectează banca" }));
  await waitFor(() => expect(to).toHaveBeenCalledWith("https://tilisy.enablebanking.com/ais/start"));
  expect(api.posts()[0].body).toEqual({ co: "NORD", bank: "bt" });
});

it("leaves only for an https page with no name or password hidden before its host", () => {
  expect(safePage("https://tilisy.enablebanking.com/ais/start?x=1")).toBe(true);
  expect(safePage("https://enablebanking.com/x")).toBe(true);
  for (const bad of ["http://tilisy.enablebanking.com/", "https://bank.example@attacker.example/", "https://synthetic-user:dummy-password@tilisy.enablebanking.com/",
    "https://tilisy.enablebanking.com:8443/", "javascript:alert(1)", "https://attacker.example.invalid\\.enablebanking.com/login",
    "https://attacker.example/", "https://evilenablebanking.com/", "https://tilisy.enablebanking.com\t/", "/relative", "", null, 42]) {
    expect(safePage(bad)).toBe(false);
  }
});

it("under Toate firmele, each company's bank task stays, even at the same bank", async () => {
  const all = fixtureAll();
  all.parts[0].bank_connections = [{ ...BT, connection: { ...BT.connection!, state: "expiring", valid_until: "2026-11-06" } }];
  all.parts[1].bank_connections = [{ ...BT, connection: { ...BT.connection!, state: "expired" } }];
  at("?co=ALL&tab=sarcini");
  renderApp({ all: () => json(all) });
  expect(await screen.findByText("Accesul la Banca Transilvania expiră pe 6 nov")).toBeInTheDocument();
  expect(screen.getByText("Accesul la Banca Transilvania a expirat")).toBeInTheDocument();
});


describe("the install's Enable Banking guide", () => {
  it("prepares a public certificate only on request and retains the guide after the reply", async () => {
    at("?co=NORD&tab=setari&sec=integrari&int=new:openbanking");
    const api = renderApp({ onPost: () => json({ ok: true, message: "", state: null,
      done: { certificate: "PUBLIC CERTIFICATE EXAMPLE", return_urls: ["https://fiscalm.example.com/bank/return"] } }) });
    const dialog = within(await screen.findByRole("dialog", { name: "Configurare Enable Banking" }));
    await userEvent.click(dialog.getByRole("button", { name: /^5\./ }));
    await userEvent.click(dialog.getByRole("button", { name: "Completează datele aplicației" }));
    expect(dialog.getByLabelText("ID-ul aplicației")).toBeVisible();
    expect(api.posts()).toHaveLength(0);
    await userEvent.click(dialog.getByRole("button", { name: "Înapoi" }));
    await userEvent.click(dialog.getByRole("button", { name: "Pregătește certificatul" }));
    expect(await dialog.findByDisplayValue("PUBLIC CERTIFICATE EXAMPLE")).toHaveAttribute("readonly");
    expect(dialog.getByDisplayValue("https://fiscalm.example.com/bank/return")).toBeInTheDocument();
    expect(api.posts()[0]).toMatchObject({ url: "/web/api/bank-setup", body: { co: "NORD", operation: "prepare" } });
  });

  it("shows a failed check without claiming configuration is complete and rechecks explicitly", async () => {
    const data = fixtureIntegrations();
    data.items.push({ id: "eb-test", kind: "openbanking", name: "Enable Banking", enabled: true, default: true,
      secrets: {}, updated_at: "2026-10-27", config: { application_id: "app-example", return_url: "https://fiscalm.example.com/bank/return" } });
    at("?co=NORD&tab=setari&sec=integrari&int=eb-test");
    let okay = false;
    const api = renderApp({ integrations: () => json(data), onPost: () => json({ ok: true, message: "", state: null,
      done: { checks: [{ key: "return", ok: okay, message: "Synthetic check" }] } }) });
    const dialog = within(await screen.findByRole("dialog", { name: "Configurare Enable Banking" }));
    await userEvent.click(dialog.getByRole("button", { name: "Continuă" }));
    await userEvent.click(dialog.getByRole("button", { name: "Verifică configurarea" }));
    await dialog.findByText("Synthetic check");
    expect(dialog.queryByRole("link", { name: "Conectează banca" })).not.toBeInTheDocument();
    okay = true;
    await userEvent.click(dialog.getByRole("button", { name: "Verifică configurarea" }));
    const verified = await dialog.findByRole("link", { name: "Conectează banca" });
    expect(verified).toHaveAttribute("href", "?co=NORD&tab=setari&sec=firme#conn-NORD");
    // Another administrator replaced the app. Neither the old check nor its saved ID can be reused.
    data.items.at(-1)!.config.application_id = "app-replaced";
    act(becomeVisible);
    await waitFor(() => expect(verified).not.toBeInTheDocument());
    await userEvent.click(screen.getByText("Datele aplicației"));
    expect(screen.getByLabelText("ID-ul aplicației")).toHaveValue("app-replaced");
    expect(api.posts().map((p) => p.body)).toEqual([{ co: "NORD", operation: "check" }, { co: "NORD", operation: "check" }]);
  });

  it("opens the firm's bank page from Conectează banca on an existing setup without conn-ALL", async () => {
    const data = fixtureIntegrations();
    data.items.push({ id: "eb-test", kind: "openbanking", name: "Enable Banking", enabled: true, default: true,
      secrets: {}, updated_at: "2026-10-27", config: { application_id: "app-example", return_url: "https://fiscalm.example.com/bank/return" } });
    at("?co=ALL&tab=setari&sec=integrari&int=eb-test");
    const api = renderApp({ integrations: () => json(data), companies: () => json(config([BT])),
      onPost: (c) => json({ ok: true, message: "", state: null,
        done: c.url.endsWith("/bank-setup") ? { checks: [{ key: "return", ok: true, message: "OK" }] } : { offers: [] } }) });
    const dialog = within(await screen.findByRole("dialog", { name: "Configurare Enable Banking" }));
    await userEvent.click(dialog.getByRole("button", { name: "Continuă" }));
    await userEvent.click(dialog.getByRole("button", { name: "Verifică configurarea" }));
    const link = await dialog.findByRole("link", { name: "Conectează banca" });
    expect(link).toHaveAttribute("href", "?co=NORD&tab=setari&sec=firme#conn-NORD");
    await userEvent.click(link);
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Configurare Enable Banking" })).toBeNull());
    expect(location.search + location.hash).toBe("?co=NORD&tab=setari&sec=firme#conn-NORD");
    await waitFor(() => expect(screen.getByRole("heading", { name: "Bănci și conturi", level: 1 })).toHaveFocus());
    await waitFor(() => expect(api.posts()).toEqual([
      { url: "/web/api/bank-setup", method: "POST", body: { co: "NORD", operation: "check" } },
      { url: "/web/api/bank-accounts", method: "POST", body: { co: "NORD", operation: "list" } },
    ]));
  });
});


const SOURCES = (mailboxes: string[] | null): BankStatus["sources"] => [{ source: "open_banking", available: false, default: false },
  { source: "mail", available: !!mailboxes?.length, default: !!mailboxes?.length, supported: mailboxes !== null, mailboxes: mailboxes ?? [] },
  { source: "upload", available: true, default: !mailboxes?.length }];
/** Each source row of the bank's list as "title: badges", in order. */
const rows = (region: ReturnType<typeof within>) => region.getAllByRole("listitem").filter((li: HTMLElement) => li.querySelector("h5")).map((li: HTMLElement) =>
  `${li.querySelector("h5")?.textContent}: ${[...li.querySelectorAll("h5 ~ span")].map((b) => b.textContent).join(", ")}`);

it.each([
  ["a statement-only bank", { ...OTP, sources: SOURCES(null) }, ["Încărcare manuală: Principală, Activă", "Conexiune directă: Indisponibilă", "Extrase prin e-mail: Indisponibilă"]],
  ["a bank with no inbox for the firm", { ...ING, sources: SOURCES([]) }, ["Încărcare manuală: Principală, Activă", "Conexiune directă: Neconectată", "Extrase prin e-mail: Neconfigurată"]],
  ["a bank read by the firm's inbox", { ...BT, connection: null, sources: SOURCES(["mail-1"]) }, ["Extrase prin e-mail: Principală, Activă", "Conexiune directă: Neconectată", "Încărcare manuală: Activă"]],
])("shows every source of %s with the engine's state and default", async (_, bank, expected) => {
  const { region } = await bankCard([bank as BankStatus]);
  expect(rows(region)).toEqual(expected);
  expect(region.getByRole("link", { name: "Încarcă extrasul" })).toHaveAttribute("href", "?co=NORD&tab=tranzactii#incarca-extras");
});

it("names the inbox that reads a bank's statements, opening its sheet", async () => {
  const inbox = fixtureIntegrations().items.find((i) => i.kind === "mail")!;
  const { region } = await bankCard([{ ...BT, connection: null, sources: SOURCES([inbox.id]) }]);
  expect(await region.findByRole("link", { name: inbox.name })).toHaveAttribute("href", expect.stringContaining(`int=${inbox.id}`));
  expect(region.queryByRole("link", { name: "Conturi de e-mail" })).toBeNull();
});

it("offers to choose an inbox when none reads the firm's statements", async () => {
  const { region } = await bankCard([{ ...ING, sources: SOURCES([]) }]);
  expect(await region.findByRole("link", { name: "Conturi de e-mail" })).toHaveAttribute("href", "?co=NORD&tab=setari&sec=integrari#k-mail");
});

it("offers a catalogue bank before an IBAN is registered", async () => {
  const data = config([{ ...ING, sources: SOURCES([]) }]);
  data.companies[0].accounts = [];
  data.companies[0].has_ron_account = false;
  at("?co=NORD&tab=setari&sec=firme");
  renderApp({ companies: () => json(data) });
  await userEvent.click(await screen.findByRole("button", { name: "Modifică NORD" }));
  const region = within(screen.getByRole("region", { name: "Bănci și conturi" }));
  expect(region.getByRole("form", { name: "Contul pentru plăți al firmei NORD" })).toBeVisible();
  await choose(screen.getByRole("combobox", { name: "Conectează o bancă" }), "ing");
  expect(rows(region)[0]).toMatch(/^Conexiune directă/);
  expect(screen.getByText("Alege conturile după ce conectezi banca.")).toBeInTheDocument(); // its card waits for the accounts chosen at the bank
  expect(screen.getByRole("button", { name: "Conectează banca" })).toBeInTheDocument();
});

it("requires explicit account and ownership choices, then posts only their opaque IDs", async () => {
  const offer = { id: "opaque-offer", bank: "bt", valid_until: "2027-01-20", accounts: [
    { id: "opaque-account-1", last4: "0001", currency: "RON", existing: true },
    { id: "opaque-account-2", last4: "0003", currency: "EUR", existing: false }] };
  const { api } = await bankCard([BT], (c) => json({ ok: true, message: "", state: null,
    done: c.body?.operation === "list" ? { offers: [offer] } : {} }));
  const form = within(await screen.findByRole("form", { name: "Alege conturile de la Banca Transilvania" }));
  const boxes = form.getAllByRole("checkbox");
  expect(boxes.every((b) => !(b as HTMLInputElement).checked)).toBe(true);
  const button = form.getByRole("button", { name: "Conectează conturile selectate" });
  expect(button).toBeDisabled();
  await userEvent.click(boxes[1]);
  expect(button).toBeDisabled();
  await userEvent.click(boxes[2]);
  await userEvent.click(button);
  await waitFor(() => expect(screen.queryByRole("form", { name: "Alege conturile de la Banca Transilvania" })).not.toBeInTheDocument());
  expect(api.posts().find((p) => p.body?.operation === "confirm")?.body).toEqual({ co: "NORD", operation: "confirm", offer: "opaque-offer", accounts: ["opaque-account-2"] });
});


it.each(["focus", "visibilitychange"])("reads newly authorized accounts when the phone app resumes with %s", async (event) => {
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  let authorized = false;
  const { api } = await bankCard([BT], () => json({ ok: true, message: "", state: null, done: { offers: authorized ? [
    { id: "offer-after-handoff", bank: "bt", valid_until: "2027-01-20", accounts: [{ id: "focus-account", last4: "0001", currency: "RON", existing: true }] }] : [] } }));
  await waitFor(() => expect(api.posts().some((p) => p.body?.operation === "list")).toBe(true));
  authorized = true;
  if (event === "focus") fireEvent.focus(window); else fireEvent(document, new Event("visibilitychange"));
  expect(await screen.findByRole("form", { name: "Alege conturile de la Banca Transilvania" })).toBeInTheDocument();
  expect(api.posts().every((p) => p.body?.operation === "list")).toBe(true);
});


it("does not restore a confirmed offer from an older pending list response", async () => {
  const offer = { id: "opaque-offer", bank: "bt", valid_until: "2027-01-20", accounts: [
    { id: "opaque-account", last4: "0001", currency: "RON", existing: true }] };
  let release!: (r: Response) => void;
  const delayed = new Promise<Response>((done) => { release = done; });
  let reads = 0;
  await bankCard([BT], (c) => c.body?.operation === "list" && ++reads > 1 ? delayed
    : json({ ok: true, message: "", state: null, done: { offers: [offer] } }));
  const form = within(await screen.findByRole("form", { name: "Alege conturile de la Banca Transilvania" }));
  fireEvent.focus(window);
  for (const box of form.getAllByRole("checkbox")) await userEvent.click(box);
  await userEvent.click(form.getByRole("button", { name: "Conectează conturile selectate" }));
  await waitFor(() => expect(screen.queryByRole("form", { name: "Alege conturile de la Banca Transilvania" })).not.toBeInTheDocument());
  await act(async () => { release(json({ ok: true, message: "", state: null, done: { offers: [offer] } })); });
  await waitFor(() => expect(screen.queryByRole("form", { name: "Alege conturile de la Banca Transilvania" })).not.toBeInTheDocument());
});


it.each([["conn", "Bănci și conturi"], ["hist", "Facturi anterioare"]])("the Configurează card's #%s opens only that part of the firm", async (part, title) => {
  at(`?co=NORD&tab=setari&sec=firme#${part}-NORD`);
  const c = config([BT]); c.companies[0].history = { start: null, first_statement: null, issued: 0, received: 0 };
  renderApp({ companies: () => json(c), historyReview: () => json({ rows: [] }) });
  expect(await screen.findByRole("heading", { level: 1, name: title })).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 3, name: title })).toBeInTheDocument();
  expect(screen.queryByLabelText("Nume în aplicație")).toBeNull(); // not the whole firm editor
  expect(screen.queryByRole("heading", { name: part === "conn" ? "Facturi anterioare" : "Bănci și conturi" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Continuă" })).toBeNull();
  act(() => { window.history.pushState(null, "", "?co=NORD&tab=setari&sec=firme"); window.dispatchEvent(new PopStateEvent("popstate")); });
  expect(await screen.findByRole("button", { name: "Modifică NORD" })).toBeInTheDocument(); // Firme without the hash: the whole list
});

it("signs in privately on the bank return link, asks which firm started it, and reads only that firm's offers", async () => {
  localStorage.setItem("fiscalm:co", "STUDIO9");
  at("?tab=setari#banci");
  let signedIn = false;
  const api = server({
    identity: () => json(fixtureIdentity(), signedIn ? 200 : 401),
    companies: () => json(config([BT])),
    onPost: (c) => {
      if (c.url === "/auth/password") return json({ ok: true, ticket: "fixture-ticket" });
      if (c.url === "/auth/totp") { signedIn = true; return json({ ok: true }); }
      return json({ ok: true, message: "", state: null, done: { offers: [] } });
    },
  });
  render(<Authentication bootstrap pending={<ShellSkeleton />}><App /></Authentication>);
  await userEvent.type(await screen.findByLabelText("Nume de utilizator"), "example");
  expect(document.title).toBe("Conectare, fiscalm");
  expect(screen.queryByRole("link", { name: "NORD" })).toBeNull();
  expect(api.posts()).toEqual([]);
  await userEvent.type(screen.getByLabelText("Parolă"), "Synthetic local password 2026");
  await userEvent.click(screen.getByRole("button", { name: "Continuă" }));
  await userEvent.type(await screen.findByLabelText("Cod din aplicația de autentificare"), "654321");
  await userEvent.click(screen.getByRole("button", { name: "Intră în cont" }));
  const picker = await screen.findByRole("navigation", { name: "Alege firma" });
  expect(screen.getByRole("heading", { name: "Bănci și conturi", level: 1 })).toBeVisible();
  await waitFor(() => expect(document.title).toBe("Bănci și conturi, fiscalm"));
  const chooseNord = within(picker).getByRole("link", { name: "NORD" });
  expect(chooseNord).toHaveAttribute("href", "?co=NORD&tab=setari&sec=firme#conn-NORD");
  expect(within(picker).getByRole("link", { name: "STUDIO9" })).toHaveAttribute("href", "?co=STUDIO9&tab=setari&sec=firme#conn-STUDIO9");
  expect(api.posts().filter((p) => p.url.endsWith("/bank-accounts"))).toEqual([]);
  await userEvent.click(chooseNord);
  await waitFor(() => expect(api.posts().filter((p) => p.url.endsWith("/bank-accounts"))).toEqual([
    { url: "/web/api/bank-accounts", method: "POST", body: { co: "NORD", operation: "list" } },
  ]));
  expect(screen.getByRole("heading", { name: "Bănci și conturi", level: 1 })).toHaveFocus();
  expect(location.search + location.hash).toBe("?co=NORD&tab=setari&sec=firme#conn-NORD");
});

it("drops only #banci on Back to Setări, restores focus to its heading, and keeps offers unread on history Back", async () => {
  at("?co=STUDIO9&tab=setari#banci");
  const api = renderApp({ companies: () => json(config([BT])) });
  await screen.findByRole("navigation", { name: "Alege firma" });
  await waitFor(() => expect(document.title).toBe("Bănci și conturi, fiscalm"));
  const back = screen.getByRole("link", { name: "Înapoi la Setări" });
  expect(back).toHaveAttribute("href", "?co=STUDIO9&tab=setari");
  await userEvent.click(back);
  expect(location.search + location.hash).toBe("?co=STUDIO9&tab=setari");
  await waitFor(() => expect(screen.getByRole("heading", { name: "Setări", level: 1 })).toHaveFocus());
  await waitFor(() => expect(document.title).toBe("Setări, fiscalm, STUDIO9"));
  expect(api.posts()).toEqual([]);
  act(() => window.history.back());
  expect(await screen.findByRole("navigation", { name: "Alege firma" })).toBeVisible();
  expect(location.search + location.hash).toBe("?co=STUDIO9&tab=setari#banci");
  await waitFor(() => expect(document.title).toBe("Bănci și conturi, fiscalm"));
  expect(api.posts()).toEqual([]);
});

it("opens the only firm directly on return from the bank without a company in the URL", async () => {
  const s = fixture(); s.companies = s.companies.filter(c => c.key === s.co);
  const all = { ...fixtureAll(), companies: s.companies, parts: [s] };
  at("?tab=setari#banci");
  const api = renderApp({ state: () => json(s), all: () => json(all), companies: () => json(config([BT])) });
  await waitFor(() => expect(api.posts()).toEqual([
    { url: "/web/api/bank-accounts", method: "POST", body: { co: "NORD", operation: "list" } },
  ]));
  expect(location.search + location.hash).toBe("?co=NORD&tab=setari&sec=firme#conn-NORD");
});

it("keeps the bank's return link private to the administrator, even with one firm", async () => {
  const s = fixture(); s.companies = s.companies.filter(c => c.key === s.co); s.can_manage_companies = false;
  const all = { ...fixtureAll(), companies: s.companies, parts: [s], can_manage_companies: false };
  at("?tab=setari#banci");
  const api = renderApp({ principal: fixtureIdentity("member"), state: () => json(s), all: () => json(all), companies: () => json(config([BT])) });
  expect(await screen.findByText(/Doar administratorul care/)).toBeVisible();
  await waitFor(() => expect(document.title).toBe("Bănci și conturi, fiscalm"));
  expect(screen.queryByRole("navigation", { name: "Alege firma" })).toBeNull();
  expect(screen.queryByRole("link", { name: "NORD" })).toBeNull();
  expect(api.posts()).toEqual([]);
  await userEvent.click(screen.getByRole("link", { name: "Înapoi la Setări" }));
  expect(location.search + location.hash).toBe("?co=NORD&tab=setari");
  await waitFor(() => expect(screen.getByRole("heading", { name: "Setări", level: 1 })).toHaveFocus());
});

it("keeps the bank page under the integration sheet and returns to the same bank", async () => {
  at("?co=NORD&tab=setari&sec=firme#conn-NORD");
  renderApp({ companies: () => json(config([{ ...ING, connect: "not_set_up" }])) });
  const setup = await screen.findByRole("link", { name: "Configurează Enable Banking" });
  expect(setup).toHaveAttribute("href", "?co=NORD&tab=setari&sec=firme&int=new%3Aopenbanking#conn-NORD");
  await userEvent.click(setup);
  await screen.findByRole("dialog", { name: "Configurare Enable Banking" });
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(setup).toHaveFocus());
  expect(location.hash).toBe("#conn-NORD");
});

it("a member cannot open the firm editor or read private offers through a bank anchor", async () => {
  const s = fixture(); s.can_manage_companies = false;
  at("?co=NORD&tab=setari&sec=firme#conn-NORD");
  const api = renderApp({ state: () => json(s), companies: () => json(config([BT])) });
  await screen.findByText("Atelier Nord SRL, CUI 11111110");
  expect(screen.queryByRole("region", { name: "Bănci și conturi" })).not.toBeInTheDocument();
  expect(api.posts()).toEqual([]);
});
