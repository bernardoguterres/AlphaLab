import { Blob as NodeBlob } from "node:buffer";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { AxiosError, AxiosHeaders, type AxiosAdapter, type InternalAxiosRequestConfig } from "axios";
import { MemoryRouter } from "react-router-dom";
import { toast } from "sonner";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ExportPanel } from "@/components/backtest/ExportPanel";
import Dashboard from "@/pages/Dashboard";
import { useBacktestStore } from "@/stores/backtestStore";
import { DEFAULT_RISK_SETTINGS, type BacktestHistoryItem } from "@/types";
import { downloadBlob } from "@/utils/download";

const { send } = vi.hoisted(() => ({ send: vi.fn<AxiosAdapter>() }));

// Keep the production adapter and interceptors. Stub only the HTTP transport.
vi.mock("axios", async (importOriginal) => {
  const axios = await importOriginal<typeof import("axios")>();
  return {
    ...axios,
    default: {
      ...axios.default,
      create: (config: Parameters<typeof axios.default.create>[0]) =>
        axios.default.create({ ...config, adapter: send }),
    },
  };
});
vi.mock("@/components/backtest/RunSummary", () => ({ RunSummary: () => null }));
vi.mock("@/utils/download", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/utils/download")>(),
  downloadBlob: vi.fn(),
}));

const strategy = "ma_crossover";
const staleId = "b1234567";
const freshId = "b1234567-0000-4000-8000-000000000002";
const staleMessage = /no longer available for export.*run.*in Backtest/i;
const missingMessage = /no export ID.*run.*in Backtest/i;

function savedRun(ticker: string, backtestId?: string): BacktestHistoryItem {
  return {
    id: backtestId ?? `saved-${ticker}`,
    date: "2024-01-01T00:00:00Z",
    ticker,
    strategy,
    total_return_pct: 1,
    sharpe_ratio: 0.5,
    max_drawdown: -5,
    total_trades: 2,
    result: {
      ...(backtestId && { backtest_id: backtestId }),
      strategy,
    } as BacktestHistoryItem["result"],
  };
}

function panel(run: BacktestHistoryItem) {
  return <ExportPanel run={run} />;
}

function exportButton(ticker: string) {
  return screen.getByRole("button", { name: `Export ${ticker} ${strategy} to AlphaLive` });
}

function httpError(config: InternalAxiosRequestConfig, status: number, message: string) {
  return new AxiosError(`Request failed with status code ${status}`, undefined, config, undefined, {
    config,
    status,
    statusText: "",
    headers: new AxiosHeaders(),
    data: new Blob([JSON.stringify({ status: "error", message })], { type: "application/json" }),
  });
}

function rejectExport(status: number, message: string) {
  send.mockImplementationOnce(async (config) => { throw httpError(config, status, message); });
}

function allowExport() {
  const blob = new Blob(["{}"], { type: "application/json" });
  send.mockImplementationOnce(async (config) => ({
    config,
    status: 200,
    statusText: "OK",
    headers: new AxiosHeaders(),
    data: blob,
  }));
  return blob;
}

beforeEach(() => {
  send.mockReset();
  vi.mocked(downloadBlob).mockClear();
  // jsdom's Blob lacks text(), which the browser adapter uses for JSON errors.
  vi.stubGlobal("Blob", NodeBlob);
  vi.spyOn(toast, "error").mockImplementation(() => "");
});

afterEach(() => {
  cleanup();
  useBacktestStore.setState({ history: [], currentRun: null });
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("marks only the stale Dashboard export unavailable and preserves saved records", async () => {
  const history = [savedRun("SPY", staleId), savedRun("QQQ", freshId), savedRun("DIA")];
  useBacktestStore.setState({ history });
  rejectExport(404, `Backtest ${staleId} not found`);
  render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Dashboard /></MemoryRouter>);

  fireEvent.click(exportButton("SPY"));

  const staleRow = screen.getByRole("row", { name: /SPY/ });
  expect(await within(staleRow).findByText(staleMessage)).toHaveAttribute("role", "status");
  expect(exportButton("SPY")).toBeDisabled();
  expect(exportButton("QQQ")).toBeEnabled();
  expect(exportButton("DIA")).toBeDisabled();
  expect(within(screen.getByRole("row", { name: /DIA/ })).getByText(missingMessage)).toBeVisible();
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith(expect.objectContaining({
    url: "/strategies/export",
    data: JSON.stringify({ backtest_id: staleId }),
    responseType: "blob",
  }));
  expect(downloadBlob).not.toHaveBeenCalled();
  expect(toast.error).not.toHaveBeenCalled();
  expect(useBacktestStore.getState().history).toBe(history);
});

it("explains why a saved Compare result cannot be exported from Backtest", () => {
  render(panel(savedRun("SPY")));

  expect(exportButton("SPY")).toBeDisabled();
  expect(screen.getByText(missingMessage)).toBeVisible();
  expect(screen.queryByText(/fit AlphaLive's schema/i)).not.toBeInTheDocument();
  expect(send).not.toHaveBeenCalled();
});

it("replaces the stale status when a different run is shown in the same Backtest panel", async () => {
  rejectExport(404, `Backtest ${staleId} not found`);
  const view = render(panel(savedRun("SPY", staleId)));
  fireEvent.click(exportButton("SPY"));
  expect(await screen.findByText(staleMessage)).toBeVisible();
  expect(exportButton("SPY")).toBeDisabled();
  expect(screen.queryByText(/fit AlphaLive's schema/i)).not.toBeInTheDocument();

  view.rerender(panel(savedRun("SPY", freshId)));
  expect(screen.queryByText(staleMessage)).not.toBeInTheDocument();
  expect(exportButton("SPY")).toBeEnabled();

  const blob = allowExport();
  fireEvent.click(exportButton("SPY"));
  await waitFor(() => expect(downloadBlob).toHaveBeenCalledWith(blob, expect.stringMatching(/^ma_crossover_SPY_\d{8}\.json$/)));
  expect(send).toHaveBeenLastCalledWith(expect.objectContaining({
    data: JSON.stringify({ backtest_id: freshId }),
  }));
});

it("ignores a late stale response after Backtest switches runs", async () => {
  let rejectStale: () => void;
  send.mockImplementationOnce((config) => new Promise((_, reject) => {
    rejectStale = () => reject(httpError(config, 404, "Backtest not found"));
  }));
  const view = render(panel(savedRun("SPY", staleId)));
  fireEvent.click(exportButton("SPY"));
  expect(exportButton("SPY")).toBeDisabled();

  view.rerender(panel(savedRun("QQQ", freshId)));
  await act(async () => rejectStale());

  expect(exportButton("QQQ")).toBeEnabled();
  expect(screen.queryByText(staleMessage)).not.toBeInTheDocument();
});

it("keeps export retryable after a network error and preserves the server's 422 reason", async () => {
  send.mockRejectedValueOnce(new AxiosError("Network Error", "ERR_NETWORK"));
  const refusal = "This strategy requires weekly bars to export.";
  rejectExport(422, refusal);
  const blob = allowExport();
  render(panel(savedRun("QQQ", freshId)));
  const button = exportButton("QQQ");

  fireEvent.click(button);
  await waitFor(() => expect(toast.error).toHaveBeenLastCalledWith("Export failed", { description: "Network Error" }));
  expect(button).toBeEnabled();

  fireEvent.click(button);
  await waitFor(() => expect(toast.error).toHaveBeenLastCalledWith("Export failed", { description: refusal }));
  expect(button).toBeEnabled();

  fireEvent.click(button);
  await waitFor(() => expect(downloadBlob).toHaveBeenCalledWith(blob, expect.any(String)));
});


it.each([
  ["1d", "volatility_weighted", null, /Volatility-weighted sizing/],
  ["1mo", "equal_weight", null, /Monthly bars/],
  ["1d", "equal_weight", 10, /Drawdown halt/],
] as const)("explains export refusal in Backtest and Overview (%s, %s, %s)", (interval, sizing, threshold, message) => {
  const run = savedRun("SPY", freshId);
  run.research = {
    startDate: "2023-01-01",
    endDate: "2023-12-31",
    interval,
    sizing,
    riskSettings: DEFAULT_RISK_SETTINGS,
    qualityScore: null,
  };
  run.result.drawdown_halt = {
    threshold_pct: threshold,
    halted: false,
    halted_at: null,
    halted_drawdown_pct: null,
  };

  const view = render(panel(run));
  expect(screen.getByText(message)).toBeVisible();
  expect(screen.queryByRole("button", { name: /^Export/ })).not.toBeInTheDocument();

  useBacktestStore.setState({ history: [run] });
  view.rerender(<MemoryRouter><Dashboard /></MemoryRouter>);
  expect(within(screen.getByRole("row", { name: /SPY/ })).getByText(message)).toBeVisible();
  expect(screen.queryByRole("button", { name: /^Export/ })).not.toBeInTheDocument();
  expect(send).not.toHaveBeenCalled();
});
