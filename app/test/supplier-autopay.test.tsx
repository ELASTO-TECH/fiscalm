// The tick on a supplier in its sheet: "Pune automat în fișierul de plăți" posts rule-supplier-autopay for this firm and
// says what the engine answered; only an administrator can change it, and a partner the firm never received an e-Factura
// invoice from has nothing to tick.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { State } from "@/lib/types";
import { answer, withPartner, at, json, renderApp } from "./helpers";

beforeEach(() => localStorage.clear());
afterEach(() => vi.restoreAllMocks());

async function open(state: State, id: string, name: string) {
  at(`?co=NORD&tab=parteneri&p=${id}`);
  const ON = "Facturile eligibile de la Curierat Expres SRL intră automat în fișierul de plăți.";
  const api = renderApp({ state: () => json(state), onPost: () => json({ ok: true, message: ON, state: withPartner(id, { autopay: true }) }) });
  return { api, d: within(await screen.findByRole("dialog", { name })) };
}

describe("Parteneri: includerea în fișierul de plăți", () => {
  it("ticking a supplier posts its CUI for this firm and repeats the engine's answer", async () => {
    const s = withPartner("NORD.1004", { autopay: false, can_set_autopay: true });
    const cui = s.partners.find((p) => p.id === "NORD.1004")!.cui!;
    const { api, d } = await open(s, "NORD.1004", "Curierat Expres SRL");
    const box = d.getByRole("checkbox", { name: "Pune automat în fișierul de plăți" });
    expect(box).not.toBeChecked();
    await userEvent.click(box);
    expect(await answer(false)).toMatch(/NORD.*Curierat Expres SRL.*deja primite.*Plata se face separat/);
    expect(api.posts()).toEqual([]);
    expect(box).not.toBeChecked();
    await userEvent.click(box);
    await answer();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0]).toEqual({ url: "/web/api/rule-supplier-autopay", method: "POST", body: { co: "NORD", cui, on: "1" } });
    expect(await screen.findByText("Facturile eligibile de la Curierat Expres SRL intră automat în fișierul de plăți.")).toBeInTheDocument();
    await waitFor(() => expect(d.getByRole("checkbox", { name: "Pune automat în fișierul de plăți" })).toBeChecked());
  });

  it("only an administrator can change it", async () => {
    const { d } = await open(withPartner("NORD.1004", { autopay: true, can_set_autopay: false }), "NORD.1004", "Curierat Expres SRL");
    expect(d.queryByRole("checkbox", { name: "Pune automat în fișierul de plăți" })).toBeNull();
    expect(d.getByText("Facturile eligibile intră automat în fișierul de plăți.")).toBeInTheDocument();
  });

  it("a partner with no e-Factura invoice has nothing to tick", async () => {
    const { d } = await open(withPartner("NORD.1004", { autopay: null, can_set_autopay: false }), "NORD.1004", "Curierat Expres SRL");
    expect(d.queryByRole("checkbox", { name: "Pune automat în fișierul de plăți" })).toBeNull();
  });
});

it("excludes documents from the firm’s accountant pack only after confirmation", async () => {
  at("?co=NORD&tab=parteneri&p=NORD.n-hetzner");
  const api = renderApp({ onPost: () => json({ ok: true, message: "ok", state: withPartner("NORD.n-hetzner", { not_mailed: true }) }) });
  const box = within(await screen.findByRole("dialog", { name: "Hetzner" })).getByRole("checkbox", { name: "Exclude documentele din dosarul pentru contabil" });
  await userEvent.click(box);
  expect(await answer(false)).toMatch(/Hetzner.*dosarul pentru contabil al firmei NORD.*nu le-ai trimis/);
  expect(api.posts()).toEqual([]);
  await userEvent.click(box);
  await answer();
  await waitFor(() => expect(api.posts()[0]).toEqual({ url: "/web/api/rule-partner-not-mailed", method: "POST",
    body: { co: "NORD", partner: "NORD.n-hetzner", on: "1" } }));
});

it("disambiguates namesake firms and shares the paused waiting count on partner confirmations", async () => {
  const s = withPartner("NORD.1004", { autopay: false, can_set_autopay: true, not_mailed: false, can_set_not_mailed: true });
  const cui = s.partners.find((p) => p.id === "NORD.1004")!.cui!;
  s.companies = s.companies.map((c) => ({ ...c, name: "Atelier" }));
  s.rules.push({ ...s.rules[0], id: `NORD:supplier_autopay:${cui}`, kind: "supplier_autopay", company: "NORD",
    label: "Curierat Expres SRL", enabled: false, reason: "paused", waiting_queue: 2, waiting_manual: 0, settings: null,
    can_pause: false, can_resume: true, can_edit: false });
  const { api, d } = await open(s, "NORD.1004", "Curierat Expres SRL");
  await userEvent.click(d.getByRole("checkbox", { name: "Pune automat în fișierul de plăți" }));
  expect(await answer(false)).toMatch(/Atelier \(NORD\).*Curierat Expres SRL.*2 facturi pot intra.*doar în Live.*separat/);
  await userEvent.click(d.getByRole("checkbox", { name: "Exclude documentele din dosarul pentru contabil" }));
  expect(await answer(false)).toMatch(/Curierat Expres SRL.*dosarul pentru contabil al firmei Atelier \(NORD\)/);
  expect(api.posts()).toEqual([]);
});
