// Mailed invoices (fiscalm.mail.invoices): filed ones in Cheltuieli › Facturi, the ones in doubt answered from Sarcini.
import { screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import type { State } from "@/lib/types";
import { at, fixture, fixtureIdentity, json, renderApp } from "./helpers";

beforeEach(() => localStorage.clear());

describe("mailed invoices", () => {
  it("lists a mailed invoice in Facturi only, opening its document", async () => {
    const cloud = fixture().documents.find((d) => d.mail)!;
    at("?co=NORD&tab=cheltuieli");
    renderApp();
    expect((await screen.findByText(cloud.vendor)).closest(".row")).toHaveAttribute("href", `?co=NORD&tab=cheltuieli&doc=${cloud.id}`);
    await userEvent.click(screen.getByRole("link", { name: "Bonuri și chitanțe" }));
    expect(screen.queryByText(cloud.vendor)).toBeNull();
  });

  it.each([["NORD", { who: "NORD", total: "0", remember: "1" }], ["none", { who: "none", remember: "1" }]])(
    "answers a question with %s, the total picked and the sender remembered", async (_, body) => {
      const s: State = fixture();
      const q = { ...s.to_check[0], totals: [{ amount: "249.90", currency: "EUR" }, { amount: "209.92", currency: "EUR" }] };
      s.to_check = [q];
      // Opened over Rapoarte, which shows the same question: the sheet's controls are its own.
      at(`?co=NORD&tab=rapoarte&month=2026-10&mail=${q.key}`);
      const api = renderApp({ state: () => json(s) });
      const dialog = within(await screen.findByRole("dialog", { busy: false }));
      if (body.who === "NORD") {
        expect(dialog.getByRole("button", { name: "Adaugă la NORD" })).toBeDisabled(); // the total first
        await userEvent.click(dialog.getByText("249,90 EUR"));
        expect(dialog.getByRole("checkbox", { name: "Salvează regula pentru expeditor" })).toBeChecked(); // on by default
        await userEvent.click(dialog.getByRole("button", { name: "Adaugă la NORD" }));
      } else {
        await userEvent.click(dialog.getByRole("button", { name: "Nu este factură" }));
        const confirm = await screen.findByRole("dialog", { name: /facturile viitoare/ });
        expect(confirm).toHaveTextContent(/receipts@air.example.*toate firmele.*toate căsuțele/);
        expect(within(confirm).getByRole("button", { name: "Renunță" })).toHaveFocus();
        await userEvent.keyboard("{Escape}");
        expect(api.posts()).toEqual([]);
        await userEvent.click(dialog.getByRole("button", { name: "Nu este factură" }));
        await userEvent.click(await screen.findByRole("button", { name: "Ignoră facturile viitoare" }));
      }
      await waitFor(() => expect(api.posts().map((c) => c.body)).toEqual([{ co: "NORD", key: q.key, ...body }]));
    });

  it("keeps the previous rule by default when the invoice names a different firm", async () => {
    const s = fixture();
    const q = { ...s.to_check[0], reason: "other-firm" as const, totals: [{ amount: "12.00", currency: "RON" }, { amount: "9.50", currency: "RON" }] };
    s.to_check = [q];
    at(`?co=NORD&tab=sarcini&mail=${q.key}`);
    const api = renderApp({ state: () => json(s) });
    const sheet = within(await screen.findByRole("dialog", { busy: false }));
    expect(sheet.getByRole("checkbox")).not.toBeChecked();
    await userEvent.click(sheet.getByRole("radio", { name: "9,50 lei" }));
    await userEvent.click(sheet.getByRole("button", { name: "Adaugă la NORD" }));
    expect(api.posts().map((c) => c.body)).toEqual([{ co: "NORD", key: q.key, who: "NORD", total: "1" }]);
  });

  it("can exclude just this document after reviewing the scope of the sender rule", async () => {
    const q = fixture().to_check[0];
    at(`?co=NORD&tab=sarcini&mail=${q.key}`);
    const api = renderApp();
    const dialog = within(await screen.findByRole("dialog", { busy: false }));
    const rule = dialog.getByRole("checkbox", { name: "Salvează regula pentru expeditor" });
    expect(rule).toHaveAccessibleDescription(/aceeași adresă/);
    await userEvent.click(rule);
    expect(rule).toHaveAccessibleDescription(/doar acestui document/);
    await userEvent.click(dialog.getByRole("button", { name: "Nu este factură" }));
    await userEvent.click(await screen.findByRole("button", { name: "Exclude documentul" }));
    await waitFor(() => expect(api.posts().map((c) => c.body)).toEqual([{ co: "NORD", key: q.key, who: "none" }]));
  });

  it("keeps the document but hides the choices in read-only mode", async () => {
    const q = fixture().to_check[0];
    at(`?co=NORD&tab=sarcini&mail=${q.key}`);
    renderApp({ principal: fixtureIdentity("readonly") });
    const dialog = within(await screen.findByRole("dialog", { busy: false }));
    expect(dialog.getByRole("img")).toBeVisible();
    expect(dialog.getByRole("link", { name: /Vezi PDF-ul/ })).toHaveAttribute("href", `/web/mailfile?co=NORD&key=${q.key}`);
    expect(dialog.queryByRole("checkbox")).toBeNull();
    expect(dialog.queryByRole("button", { name: "Nu este factură" })).toBeNull();
  });

  it.each(["outside-scope", "no-firm"] as const)("dismisses %s without a usable sender rule", async (reason) => {
    const s: State = fixture();
    const q = { ...s.to_check[0], reason, rule_address: null, companies: reason === "outside-scope" ? [] : s.to_check[0].companies };
    s.to_check = [q];
    at(`?co=NORD&tab=rapoarte&month=2026-10&mail=${q.key}`);
    const api = renderApp({ state: () => json(s) });
    const dialog = within(await screen.findByRole("dialog", { busy: false }));
    expect(dialog.queryByRole("checkbox", { name: "Salvează regula pentru expeditor" })).toBeNull();
    await userEvent.click(dialog.getByRole("button", { name: "Nu este factură" }));
    await userEvent.click(await screen.findByRole("button", { name: "Exclude documentul" }));
    await waitFor(() => expect(api.posts().map((c) => c.body)).toEqual([{ co: "NORD", key: q.key, who: "none" }]));
  });

  it("imports a payment order from an unsaved sender without a sender rule", async () => {
    const s: State = fixture();
    const q = { ...s.to_check[0], reason: "op-sender" as const, rule_address: null, companies: ["NORD"], totals: [{ amount: "1800.00", currency: "RON" }] };
    s.to_check = [q];
    at(`?co=NORD&tab=sarcini&mail=${q.key}`);
    const api = renderApp({ state: () => json(s) });
    const dialog = within(await screen.findByRole("dialog", { busy: false }));
    expect(dialog.queryByRole("checkbox")).toBeNull();
    await userEvent.click(dialog.getByRole("button", { name: "Importă pentru NORD" }));
    expect(await screen.findByRole("dialog", { name: /NORD.*extras/ })).toBeVisible();
    expect(api.posts()).toEqual([]);
    await userEvent.click(screen.getByRole("button", { name: "Importă ordinul" }));
    await waitFor(() => expect(api.posts().map((c) => c.body)).toEqual([{ co: "NORD", key: q.key, who: "NORD" }]));
  });
});

it("assigns an uploaded photo from its preview without a sender rule", async () => {
  const s = fixture();
  const q = { ...s.to_check[0], reason: "upload-firm" as const, rule_address: null, companies: ["NORD", "STUDIO9"], totals: [], file: "jpg" as const };
  s.to_check = [q];
  at(`?co=NORD&tab=sarcini&mail=${q.key}`);
  const api = renderApp({ state: () => json(s) });
  const dialog = within(await screen.findByRole("dialog", { name: "Alege firma pentru document", busy: false }));
  expect(dialog.queryByRole("checkbox")).toBeNull();
  expect(dialog.queryByRole("button", { name: "Nu este factură" })).toBeNull();
  expect(dialog.getByRole("img")).toHaveAttribute("src", expect.stringContaining("docfile?"));
  await userEvent.click(dialog.getByRole("button", { name: "Adaugă la STUDIO9" }));
  expect(api.posts()).toEqual([{ url: "/web/api/upload-assign", method: "POST", body: { co: "NORD", key: q.key, who: "STUDIO9" } }]);
});
