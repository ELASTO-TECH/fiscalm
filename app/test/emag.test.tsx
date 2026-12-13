import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import { fixtureDetailData } from "@/lib/fixtures";
import { allWith, answer, at, deferred, detailResult, fixture, json, renderApp, summaryResult } from "./helpers";

it.each([false, true])("loads an order without root history and preserves its draft link and actions, issued=%s", async (issued) => {
  localStorage.clear();
  const full = fixture(), draft = "draft-synthetic", task = { id: "emag-task", external_id: "123", reason: "return_review", review: "seen", order_id: "order-synthetic", draft_id: draft };
  full.emag_tasks = [task]; full.issued = issued ? [{ ...full.issued[0], local_id: draft, can_storno: true }] : [];
  const expected = detailResult(full, { kind: "order", id: "NORD:emag-task" });
  const actual = fixtureDetailData(full, "order", "NORD:emag-task");
  expect(actual.state.emag_tasks).toEqual(expected.state.emag_tasks);
  expect(actual.state.issued).toEqual(expected.state.issued);
  at("?co=NORD&tab=sarcini&ord=NORD%3Aemag-task");
  const api = renderApp({ state: () => json(summaryResult(full)), detail: () => json(expected),
    onPost: () => json({ ok: true, done: issued ? { id: "refund-1" } : null }) });
  const dialog = await screen.findByRole("dialog", { name: "Comandă eMAG" });
  const d = within(dialog);
  expect(d.getByRole("link", { name: issued ? /^Vezi factura / : "Vezi ciorna" })).toHaveAttribute("href",
    `?co=NORD&tab=sarcini&${issued ? `iss=${full.issued[0].id}` : `new=${draft}`}`);
  if (!issued) expect(d.queryByRole("button", { name: /stornare/ })).toBeNull();
  const action = d.getByRole("button", { name: issued ? "Pregătește ciorna de stornare" : "Închide sarcina" });
  await userEvent.click(action);
  expect(await answer(false)).toContain(issued ? full.issued[0].number : task.external_id);
  expect(api.posts()).toEqual([]);
  await userEvent.click(action);
  await answer();
  await waitFor(() => expect(location.search).toBe(issued ? "?co=NORD&tab=vanzari&new=refund-1" : "?co=NORD&tab=sarcini"));
  expect(api.posts().map((c) => [c.url.split("/").pop(), c.body])).toEqual([
    [issued ? "emag-refund" : "emag-resolve", { co: "NORD", id: task.id, review: task.review }],
  ]);
});

it("keeps the original firm from All and does not reopen a draft after leaving the order", async () => {
  const full = fixture(), late = deferred<Response>();
  full.emag_tasks = [{ id: "return", external_id: "42", reason: "return_review", review: "first", order_id: "o", draft_id: "d" }];
  full.issued = [{ ...full.issued[0], local_id: "d", can_storno: true }];
  at("?co=ALL&tab=sarcini&ord=NORD%3Areturn");
  const api = renderApp({ all: () => json(allWith(full)), detail: () => json(detailResult(full, { kind: "order", id: "NORD:return" })),
    onPost: () => late.promise });
  const d = within(await screen.findByRole("dialog", { name: "Comandă eMAG" }));
  await userEvent.click(d.getByRole("button", { name: "Pregătește ciorna de stornare" }));
  expect(await answer()).toContain("NORD");
  expect(api.posts().map(c => c.body)).toEqual([{ co: "NORD", id: "return", review: "first" }]);
  await userEvent.click(d.getByRole("button", { name: "Închide" }));
  await act(async () => late.resolve(json({ ok: true, done: { id: "refund" } })));
  expect(location.search).toBe("?co=ALL&tab=sarcini");
});

it("opens an eMAG return task in its own company sheet and sends nothing", async () => {
  localStorage.clear();
  at("?co=NORD&tab=sarcini");
  const s = fixture();
  s.emag_tasks = [{ id: "emag-task", external_id: "123", reason: "return_review", review: "seen", order_id: null, draft_id: null }];
  const api = renderApp({ state: () => json(s) });
  const link = await screen.findByRole("link", { name: "Vezi comanda" });
  expect(link.getAttribute("href")).toContain("co=NORD");
  expect(link.getAttribute("href")).toContain("ord=NORD%3Aemag-task");
  await userEvent.click(link);
  const sheet = await screen.findByRole("dialog", { name: "Comandă eMAG" });
  expect(within(sheet).getByText("Verifică returul și, dacă e cazul, stornează factura inițială.")).toBeInTheDocument();
  await userEvent.click(within(sheet).getByRole("button", { name: "Închide" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(api.posts()).toEqual([]);
});

it("never suggests a second invoice for an already imported order", async () => {
  const { emagReason } = await import("@/components/Sheets");
  for (const reason of ["order_review", "missing_vat", "shipping_tax", "api_unavailable", "awb_retry", "channel_changed", "unknown"]) {
    expect(emagReason(reason, true)).not.toMatch(/manual/);
  }
  expect(emagReason("awb_retry", true)).toBe("AWB-ul nu a putut fi preluat. Verifică livrarea din eMAG și factura existentă.");
});
