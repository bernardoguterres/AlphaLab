import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { InternalAxiosRequestConfig } from "axios";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { DEFAULT_RISK_SETTINGS, type BacktestHistoryItem, type BacktestResult } from "@/types";
import { useBacktestStore } from "@/stores/backtestStore";
import App from "@/App";

const { adapter } = vi.hoisted(() => ({ adapter: vi.fn() }));
vi.mock("axios", async (importOriginal) => {
  const original = await importOriginal<typeof import("axios")>();
  return {
    ...original,
    default: {
      ...original.default,
      create: (config: Parameters<typeof original.default.create>[0]) =>
        original.default.create({ ...config, adapter }),
    },
  };
});

const start = "2023-01-01";
const end = "2023-12-31";
const curve = [{ date: "2023-01-03", value: 100_000 }, { date: "2023-12-29", value: 112_000 }];

function result(strategy: string): BacktestResult {
  return {
    backtest_id: `saved-${strategy}`,
    ticker: "SPY",
    strategy,
    initial_capital: 100_000,
    final_value: 112_000,
    equity_curve: curve,
    total_return_pct: 12,
    total_trades: 0,
    trades: [],
    metrics: {
      returns: { total_return_pct: 12, cagr_pct: 12, mean_daily_return: 0, skewness: 0, kurtosis: 0 },
      risk: { volatility_annual_pct: 8, sharpe_ratio: 1, sortino_ratio: 0, calmar_ratio: 0, var_95_pct: 0, cvar_95_pct: 0 },
      drawdown: { max_drawdown_pct: -4, avg_drawdown_pct: -1, max_drawdown_duration_days: 2, recovery_days: 2 },
      trades: { win_rate: 0, avg_win: 0, avg_loss: 0, profit_factor: 0, expectancy: 0, best_trade: 0, worst_trade: 0 },
      consistency: { profitable_months_pct: 50, longest_win_streak: 0, longest_loss_streak: 0, ulcer_index: 0 },
      vs_benchmark: { beta: 0, alpha_annual_pct: 0, active_return_t_stat: 0, active_return_p_value: 1, active_return_significant: false, tracking_error_pct: 0, information_ratio: 0, up_capture_pct: 0, down_capture_pct: 0 },
    },
    benchmark: { equity_curve: curve, total_return_pct: 12 },
    monte_carlo: null,
  };
}

let responses: Record<string, unknown>;

beforeEach(() => {
  useBacktestStore.setState({ history: [], currentRun: null, isBackendOnline: null, cachedTickers: [] });
  localStorage.clear();
  Element.prototype.scrollIntoView = () => {};
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(
    { x: 0, y: 0, left: 0, top: 0, right: 640, bottom: 320, width: 640, height: 320 } as DOMRect,
  );
  responses = {
    "/health": { status: "ok", version: "offline" },
    "/data/available": { status: "ok", data: [] },
    "/strategies/backtest": { status: "ok", data: result("ma_crossover") },
  };
  adapter.mockReset().mockImplementation(async (config: InternalAxiosRequestConfig) => {
    if (!config.url || !(config.url in responses)) throw new Error(`Unexpected offline request: ${config.url}`);
    return { status: 200, statusText: "OK", data: responses[config.url], config, headers: {} };
  });
});

afterEach(() => {
  cleanup();
  Reflect.deleteProperty(Element.prototype, "scrollIntoView");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const button = (name: string) => screen.getByRole("button", { name });
const edit = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label, { exact: true }), { target: { value } });
const savedRuns = () => JSON.parse(localStorage.getItem("alphalab_history") ?? "[]") as BacktestHistoryItem[];
const requestsTo = (url: string) => adapter.mock.calls
  .map(([config]) => config as InternalAxiosRequestConfig)
  .filter((config) => config.url === url)
  .map((config) => JSON.parse(config.data));

async function mount(path: string) {
  window.history.replaceState({}, "", path);
  render(<App />);
  await screen.findByText("API connected");
}

function setWindow() {
  edit("Ticker", "SPY");
  edit("From", start);
  edit("To", end);
}

function openSavedRun(strategy: string) {
  fireEvent.click(screen.getByRole("link", { name: "Overview" }));
  const row = screen.getByRole("row", { name: new RegExp(strategy) });
  fireEvent.click(within(row).getByRole("button", { name: "Open" }));
}

async function scoreWindow(score: number) {
  responses["/data/fetch"] = { status: "ok", errors: [], data: { SPY: { records: 220, quality_score: score } } };
  fireEvent.click(button("Fetch and score data"));
  await screen.findByText(`${Math.round(score * 100)}% quality`);
}

it("keeps a reopened run's saved score when the same window is fetched again", async () => {
  await mount("/backtest");
  setWindow();
  await scoreWindow(0.96);
  fireEvent.click(button("Run backtest"));
  await screen.findByText("96% quality score for the fetched window.");
  fireEvent.click(button("Save to history"));
  openSavedRun("MA Crossover");
  setWindow();
  await scoreWindow(0.43);

  expect(requestsTo("/data/fetch")).toEqual(Array(2).fill({
    tickers: ["SPY"], start_date: start, end_date: end, interval: "1d",
  }));
  expect(requestsTo("/strategies/backtest")).toHaveLength(1);
  expect(savedRuns()[0].research?.qualityScore).toBe(0.96);
  const qualityCheck = screen.getByText("Data quality", { exact: true }).closest("li");
  expect(qualityCheck).toHaveTextContent("96% quality score for the fetched window.");
  expect(qualityCheck).toHaveTextContent("Pass");
});

it.each([true, false])("saves completed comparison provenance with response intervals present: %s", async (reportsIntervals) => {
  const daily = reportsIntervals ? { interval: "1d" } : {};
  const weekly = reportsIntervals ? { interval: "1wk" } : {};
  responses["/compare"] = {
    status: "ok",
    data: {
      ma_crossover: { ...result("ma_crossover"), ...daily },
      rsi_mean_reversion: { error: "Insufficient synthetic history" },
      greenblatt_weekly: { ...result("greenblatt_weekly"), ...weekly },
    },
  };
  await mount("/compare");
  setWindow();

  await act(async () => {
    fireEvent.keyDown(screen.getByRole("combobox", { name: "Add a strategy" }), { key: "Enter" });
  });
  const weeklyOption = await screen.findByRole("option", { name: "Greenblatt Weekly" });
  await act(async () => { fireEvent.click(weeklyOption); });
  fireEvent.click(screen.getByText("Risk settings", { exact: true }));
  edit("Commission per trade ($)", "7");
  edit("Max position size %", "18");
  fireEvent.click(button("Run comparison"));
  await screen.findByText(/Insufficient synthetic history/);

  const risk = { ...DEFAULT_RISK_SETTINGS, commission_per_trade: 7, max_position_size_pct: 18 };
  expect(requestsTo("/compare")).toEqual([expect.objectContaining({
    ticker: "SPY", start_date: start, end_date: end, risk_settings: risk,
    strategies: ["ma_crossover", "rsi_mean_reversion", "greenblatt_weekly"],
  })]);
  edit("From", "2022-01-01");
  edit("To", "2022-12-31");
  edit("Commission per trade ($)", "33");
  fireEvent.click(button("Save to history"));
  openSavedRun("Greenblatt Weekly");

  expect.soft(screen.queryByText(/\$7\.00 commission per side/)).toBeInTheDocument();
  expect.soft(screen.queryByText("Position sizing is capped at 18% per position.")).toBeInTheDocument();
  const provenance = { startDate: start, endDate: end, sizing: "equal_weight", riskSettings: risk, qualityScore: null };
  expect(savedRuns().map(({ strategy, research }) => ({ strategy, research }))).toEqual([
    { strategy: "ma_crossover", research: { ...provenance, ...daily } },
    { strategy: "greenblatt_weekly", research: { ...provenance, ...weekly } },
  ]);
  expect(requestsTo("/strategies/backtest")).toHaveLength(0);
});

function seedFullHistory(length = 50) {
  const history: BacktestHistoryItem[] = Array.from({ length }, (_, index) => ({
    id: `older-${index}`, date: start, ticker: "SPY", strategy: "rsi_mean_reversion",
    total_return_pct: 12, sharpe_ratio: 1, max_drawdown: -4, total_trades: 0,
    result: result("rsi_mean_reversion"),
  }));
  useBacktestStore.setState({ history });
  localStorage.setItem("alphalab_history", JSON.stringify(history));
  return history;
}

async function rejectHistorySave(save: HTMLElement, history: BacktestHistoryItem[]) {
  const disk = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("Storage is full", "QuotaExceededError");
  });
  fireEvent.click(save);
  await screen.findByText(/could not save/i);
  expect(disk).toHaveBeenCalledTimes(1);
  expect(savedRuns()).toEqual(history);
  expect(useBacktestStore.getState().history).toBe(history);
  expect(save).toBeEnabled();
  disk.mockRestore();
}

it("keeps a completed backtest and prior history when browser storage rejects a save", async () => {
  const history = seedFullHistory();
  await mount("/backtest");
  setWindow();
  fireEvent.click(button("Run backtest"));
  const save = await screen.findByRole("button", { name: "Save to history" });
  const currentRun = useBacktestStore.getState().currentRun;

  await rejectHistorySave(save, history);
  expect(useBacktestStore.getState().currentRun).toBe(currentRun);

  fireEvent.click(save);
  expect(button("Saved to history")).toBeDisabled();
  expect(savedRuns()).toEqual([currentRun, ...history.slice(0, 49)]);
  expect(requestsTo("/strategies/backtest")).toHaveLength(1);
});

it("keeps completed comparison results and prior history when browser storage rejects a save", async () => {
  const history = seedFullHistory();
  const completed = [result("ma_crossover"), result("rsi_mean_reversion")];
  responses["/compare"] = {
    status: "ok", data: Object.fromEntries(completed.map((run) => [run.strategy, run])),
  };
  await mount("/compare");
  setWindow();
  fireEvent.click(button("Run comparison"));
  const summary = await screen.findByRole("heading", { name: "SPY, 2 strategies" });
  const save = button("Save to history");
  const success = "Saved completed comparison runs to the Overview";

  await rejectHistorySave(save, history);
  expect(summary).toBeInTheDocument();
  expect(screen.queryByText(success)).not.toBeInTheDocument();

  fireEvent.click(save);
  await screen.findByText(success);
  const runs = savedRuns();
  expect(runs.slice(0, 2).map((entry) => entry.result)).toEqual(completed);
  expect(runs.slice(2)).toEqual(history.slice(0, 48));
  expect(requestsTo("/compare")).toHaveLength(1);
});

it("lists every saved run, deletes one and can undo it", async () => {
  // Storage fills after about 15 ten-year runs; without a way to delete them
  // nothing could ever be saved again, and only the latest 8 were listed.
  const history = seedFullHistory(12);
  history[10] = { ...history[10], ticker: "MSFT", strategy: "ma_crossover" };
  await mount("/");
  const name = "Delete MSFT MA Crossover";
  expect(screen.queryByRole("button", { name })).toBeNull();
  fireEvent.click(button("Show all 12"));
  fireEvent.click(button(name));

  expect(savedRuns()).toHaveLength(11);
  expect(savedRuns().some((run) => run.id === "older-10")).toBe(false);
  expect(screen.queryByRole("button", { name })).toBeNull();

  fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
  expect(savedRuns()).toEqual(history);
  expect(button(name)).toBeInTheDocument();
});
