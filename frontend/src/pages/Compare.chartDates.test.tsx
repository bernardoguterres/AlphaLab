import { fireEvent, render, screen, within } from "@testing-library/react";
import { Component, type PropsWithChildren } from "react";
import { afterEach, expect, it, vi } from "vitest";
import App from "@/App";
import { useBacktestStore } from "@/stores/backtestStore";
import type { EquityCurvePoint } from "@/types";

const { request, plot } = vi.hoisted(() => ({ request: vi.fn(), plot: vi.fn() }));

vi.mock("axios", async (importOriginal) => {
  const actual = await importOriginal<typeof import("axios")>();
  return {
    ...actual,
    default: {
      ...actual.default,
      create: (config: Parameters<typeof actual.default.create>[0]) =>
        actual.default.create({ ...config, adapter: request }),
    },
  };
});

vi.mock("recharts", async (importOriginal) => ({
  ...await importOriginal<typeof import("recharts")>(),
  ResponsiveContainer: ({ children }: React.PropsWithChildren) => children,
  LineChart: ({ data }: { data: Record<string, unknown>[] }) => {
    plot(data);
    return <div data-testid="chart" />;
  },
}));

function point(date: string, value: number): EquityCurvePoint {
  return { date: new Date(date).toUTCString(), value };
}

function result(curve: EquityCurvePoint[], benchmark = curve, periodsPerYear?: number) {
  return {
    ticker: "SPY",
    total_return_pct: 10,
    total_trades: 1,
    equity_curve: curve,
    benchmark: { total_return_pct: 3, equity_curve: benchmark },
    metrics: {
      risk: { sharpe_ratio: 1 },
      drawdown: { max_drawdown_pct: -1 },
      trades: { win_rate: 0.6, profit_factor: 2 },
      assumptions: periodsPerYear === undefined ? undefined : { periods_per_year: periodsPerYear },
    },
  };
}

const originalScrollIntoView = Element.prototype.scrollIntoView;

afterEach(() => {
  Element.prototype.scrollIntoView = originalScrollIntoView;
  request.mockReset();
  plot.mockReset();
  useBacktestStore.setState({ history: [] });
  window.localStorage.removeItem("alphalab_history");
});

class TestErrorBoundary extends Component<PropsWithChildren, { crashed: boolean }> {
  state = { crashed: false };

  static getDerivedStateFromError() {
    return { crashed: true };
  }

  render() {
    return this.state.crashed ? <p>Compare crashed</p> : this.props.children;
  }
}

async function runComparison(data: Record<string, ReturnType<typeof result> | { error: string }>, showChart = true) {
  request.mockImplementation(async (config) => ({
    config,
    status: 200,
    data: config.url === "/compare"
      ? { status: "ok", data }
      : config.url === "/data/available" ? { data: [] } : { status: "ok", version: "test" },
  }));
  Element.prototype.scrollIntoView = vi.fn();
  window.history.replaceState({}, "", "/compare");
  render(<TestErrorBoundary><App /></TestErrorBoundary>);
  fireEvent.keyDown(screen.getByRole("combobox", { name: "Add a strategy" }), { key: "Enter" });
  fireEvent.click(await screen.findByRole("option", { name: /Greenblatt/ }));
  fireEvent.click(screen.getByRole("button", { name: "Run comparison" }));
  if (showChart) await screen.findByTestId("chart");
  expect(request).toHaveBeenCalledWith(expect.objectContaining({
    url: "/compare",
    data: expect.stringContaining('"greenblatt_weekly"'),
  }));
}

function chartRows() {
  return plot.mock.lastCall?.[0] as Array<{ date: string } & Record<string, string | number | undefined>>;
}

it("plots sparse comparison and benchmark observations on their actual dates", async () => {
  const movingAverage = [
    point("2024-01-05", 100_000),
    point("2024-01-08", 101_000),
    point("2024-01-09", 102_000),
  ];
  const relativeStrength = [point("2024-01-05", 100_000), point("2024-01-09", 99_000)];
  const weekly = [point("2024-01-05", 100_000), point("2024-01-12", 105_000)];
  const benchmark = [point("2024-01-05", 100_000), point("2024-01-10", 103_000)];
  await runComparison({
    ma_crossover: result(movingAverage, benchmark),
    rsi_mean_reversion: result(relativeStrength),
    greenblatt_weekly: result(weekly),
  });

  const observations = () => chartRows().map((row) => [
    new Date(row.date).toISOString().slice(0, 10),
    row.ma_crossover ?? null,
    row.rsi_mean_reversion ?? null,
    row.greenblatt_weekly ?? null,
    row.benchmark ?? null,
  ]);
  expect(observations()).toEqual([
    ["2024-01-05", 100_000, 100_000, 100_000, 100_000],
    ["2024-01-08", 101_000, null, null, null],
    ["2024-01-09", 102_000, 99_000, null, null],
    ["2024-01-10", null, null, null, 103_000],
    ["2024-01-12", null, null, 105_000, null],
  ]);
  expect(screen.queryByRole("heading", { name: "Data quality warnings" })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Drawdown" }));
  expect(observations()[2]).toEqual(["2024-01-09", 0, -1, null, null]);
});

it("attributes data quality warnings to the affected completed strategies", async () => {
  const daily = result([point("2022-01-31", 100_000), point("2022-03-01", 101_000)]);
  const weekly = result([point("2022-01-31", 100_000), point("2022-02-07", 100_500)], undefined, 52);
  const warning = "Data gap between 2022-01-31 and 2022-03-01 (29 calendar days between bars)";
  const gapped = { ...daily, data_quality_warnings: [warning] };
  const clean = { ...weekly, data_quality_warnings: [] };
  await runComparison({
    ma_crossover: gapped,
    rsi_mean_reversion: gapped,
    greenblatt_weekly: clean,
  });

  const section = screen.getByRole("heading", { name: "Data quality warnings" }).closest("section")!;
  for (const strategy of ["MA Crossover", "RSI Mean Reversion"]) {
    const row = within(section).getByText(strategy).closest("li")!;
    expect(within(row).getByText(warning)).toBeInTheDocument();
  }
  expect(within(section).queryByText("Greenblatt Weekly")).not.toBeInTheDocument();
});

it("plots, ranks and saves successful strategies when another run fails", async () => {
  const curve = [point("2024-01-05", 100_000), point("2024-01-09", 101_000)];
  await runComparison({
    greenblatt_weekly: { error: "Insufficient data: 6 bars available, need 10" },
    ma_crossover: result(curve),
    rsi_mean_reversion: result(curve),
  });

  expect(screen.getByText("Insufficient data: 6 bars available, need 10", { exact: false })).toBeInTheDocument();
  expect(chartRows().at(-1)).toMatchObject({ ma_crossover: 101_000, rsi_mean_reversion: 101_000 });
  expect(chartRows().at(-1)?.greenblatt_weekly).toBeUndefined();
  expect(screen.getByRole("heading", { name: "Metrics" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Save to history" }));
  expect(useBacktestStore.getState().history.map(({ strategy }) => strategy)).toEqual(["ma_crossover", "rsi_mean_reversion"]);
});

it("shows strategy failures and disables saving when no comparison run succeeds", async () => {
  await runComparison({
    ma_crossover: { error: "Daily history unavailable" },
    rsi_mean_reversion: { error: "Daily simulation failed" },
    greenblatt_weekly: { error: "Weekly history unavailable" },
  }, false);

  expect(await screen.findByText("No strategies completed")).toBeInTheDocument();
  for (const message of ["Daily history unavailable", "Daily simulation failed", "Weekly history unavailable"]) {
    expect(screen.getByText(message, { exact: false })).toBeInTheDocument();
  }
  expect(screen.queryByTestId("chart")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save to history" })).toBeDisabled();
});

it("counts wins against each strategy's own benchmark and names the chart's benchmark source", async () => {
  const curve = [point("2024-01-05", 100_000), point("2024-01-09", 101_000)];
  const weekly = result(curve, curve, 52);
  const daily = result(curve);
  await runComparison({
    greenblatt_weekly: { ...weekly, total_return_pct: 2, benchmark: { ...weekly.benchmark, total_return_pct: -5 } },
    ma_crossover: { ...daily, total_return_pct: 3, benchmark: { ...daily.benchmark, total_return_pct: 10 } },
    rsi_mean_reversion: { ...daily, total_return_pct: 4, benchmark: { ...daily.benchmark, total_return_pct: 10 } },
  });

  const summary = screen.getByRole("row", { name: /Beat buy & hold/ });
  expect(within(summary).getByText("1 of 3")).toBeInTheDocument();
  expect(within(summary).queryByText(/-5/)).not.toBeInTheDocument();
  expect(screen.getByText("Buy & hold (Greenblatt Weekly)")).toBeInTheDocument();
});

it("uses a quarter of weekly returns and the weekly annualization for rolling Sharpe", async () => {
  const returns = Array.from({ length: 63 }, (_, i) => i % 2 ? -0.01 : 0.02);
  const start = Date.UTC(2023, 0, 6);
  let value = 100_000;
  const curve = Array.from({ length: returns.length + 1 }, (_, i) => {
    if (i) value *= 1 + returns[i - 1];
    return point(new Date(start + i * 7 * 86_400_000).toISOString(), value);
  });
  await runComparison({
    greenblatt_weekly: result(curve, curve, 52),
    ma_crossover: result(curve),
  });

  fireEvent.click(screen.getByRole("button", { name: "Rolling Sharpe" }));
  const quarter = returns.slice(-13);
  const mean = quarter.reduce((sum, r) => sum + r, 0) / quarter.length;
  const std = Math.sqrt(quarter.reduce((sum, r) => sum + (r - mean) ** 2, 0) / quarter.length);
  const expected = (mean / std) * Math.sqrt(52);
  const rows = chartRows();
  expect(rows[12].greenblatt_weekly).toBeUndefined();
  expect(rows[13].greenblatt_weekly).toBeTypeOf("number");
  expect(rows[13].ma_crossover).toBeUndefined();
  expect(rows.at(-1)?.greenblatt_weekly).toBeCloseTo(expected, 6);
  expect(rows.at(-1)?.benchmark).toBeCloseTo(expected, 6);
});
