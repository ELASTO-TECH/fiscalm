import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import { answer, at, fixture, fixtureIdentity, json, renderApp } from "./helpers";

it.each([[true, true], [false, true], [false, false]])("confirms the sync scope and effects (live=%s, multiple=%s)", async (live, multiple) => {
  const s = fixture();
  s.live = live;
  if (!multiple) s.companies = s.companies.filter(c => c.key === s.co);
  at("?co=NORD&tab=setari");
  const api = renderApp({ state: () => json(s) });
  const sync = await screen.findByRole("button", { name: "Sincronizează acum" });
  await userEvent.click(sync);
  const question = await answer(false);
  expect(question.includes("pentru toate firmele")).toBe(multiple);
  expect(question).toContain(live ? "trimite în SPV" : "nu le trimit la ANAF");
  expect(api.posts()).toEqual([]);
  await userEvent.click(sync);
  await answer();
  await waitFor(() => expect(api.posts().map(p => [p.url, p.body])).toEqual([["/web/api/check", { co: "NORD" }]]));
});

it("shows release notes, the install command and posts the exact off preference", async () => {
  const s = fixture();
  s.system.updates = { enabled: true, command: "git pull && docker compose up -d --build", release: {
    tag_name: "v0.2.0", html_url: "https://github.com/ELASTO-TECH/fiscalm/releases/tag/v0.2.0", published_at: "2026-11-04T10:00:00Z" } };
  at("?co=NORD&tab=setari");
  const api = renderApp({ state: () => json(s) });
  const link = await screen.findByRole("link", { name: "Noutățile versiunii" });
  expect(link).toHaveAttribute("href", s.system.updates.release!.html_url);
  expect(screen.getByText(s.system.updates.command)).toBeInTheDocument();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Copiază comanda" }));
  expect(await navigator.clipboard.readText()).toBe(s.system.updates.command);
  expect(screen.getByRole("img", { name: "Versiune nouă disponibilă" })).toBeInTheDocument();
  const check = screen.getByRole("switch", { name: "Verifică versiunile noi" });
  expect(check).toHaveAccessibleDescription(/GitHub.*Sandbox/);
  await user.click(check);
  expect(api.posts().map((p) => p.body)).toEqual([{ co: "NORD", on: "0" }]);
});

it("shows a member only the version: no release notice, switch, check or log", async () => {
  const s = fixture();
  s.can_manage_companies = false;
  s.system.updates = { enabled: true, command: "git pull", release: {
    tag_name: "v0.2.0", html_url: "https://github.com/ELASTO-TECH/fiscalm/releases/tag/v0.2.0", published_at: "2026-11-04T10:00:00Z" } };
  at("?co=NORD&tab=setari");
  renderApp({ state: () => json(s), principal: fixtureIdentity("member") });
  await screen.findByRole("heading", { name: "Setări" });
  expect(screen.queryByRole("switch", { name: "Verifică versiunile noi" })).toBeNull();
  expect(screen.queryByRole("switch", { name: "Statistici anonime" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Noutățile versiunii" })).toBeNull();
  expect(screen.getByText(`fiscalm ${s.system.version}`)).toBeInTheDocument();
  for (const gone of ["Ultima sincronizare", "Jurnalul sincronizărilor"]) expect(screen.queryByText(gone)).toBeNull();
  expect(screen.queryByRole("button", { name: "Sincronizează acum" })).toBeNull();
});

it("posts the exact telemetry preference", async () => {
  const s = fixture();
  s.system.telemetry = { enabled: true, forced_off: false };
  at("?co=NORD&tab=setari");
  const api = renderApp({ state: () => json(s) });
  const telemetry = await screen.findByRole("switch", { name: "Statistici anonime" });
  expect(telemetry).toHaveAccessibleDescription(/În Live.*ID aleatoriu/);
  await userEvent.click(telemetry);
  expect(api.posts().map((p) => p.body)).toEqual([{ co: "NORD", on: "0" }]);
});

it("disables the telemetry switch when the server forces it off", async () => {
  const s = fixture();
  s.system.telemetry = { enabled: false, forced_off: true };
  at("?co=NORD&tab=setari");
  renderApp({ state: () => json(s) });
  const control = await screen.findByRole("switch", { name: "Statistici anonime" });
  expect(control).toBeDisabled();
  expect(control).not.toBeChecked();
});
