import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { toast } from "sonner";
import { beforeEach, expect, it, vi } from "vitest";
import * as api from "@/services/api";
import type { HeatmapResponse, ParameterOptimizeResponse } from "@/types";
import ParameterOptimize from "./ParameterOptimize";

vi.mock("@/services/api", async (importOriginal) => ({
  ...await importOriginal<typeof api>(),
  optimizeParameters: vi.fn(),
  generateHeatmap: vi.fn(),
}));
vi.mock("sonner", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

const optimize = vi.mocked(api.optimizeParameters);
const heatmap = vi.mocked(api.generateHeatmap);
const optimizationWarning = "Optimization fixture has a data gap";
const heatmapWarning = "Heatmap fixture has a data gap";
const props = {
  ticker: "AAPL",
  strategy: "rsi_mean_reversion" as const,
  startDate: "2023-01-03",
  endDate: "2023-12-29",
  initialCapital: 100000,
  onApplyParams: vi.fn(),
};
const params = { rsi_period: 15, oversold: 25, overbought: 70 };
const optimization: ParameterOptimizeResponse = {
  status: "ok",
  data: {
    best_params: params,
    best_score: 2.75,
    all_results: [{
      params,
      score: 2.75,
      sharpe_ratio: 2.75,
      total_return_pct: 10,
      max_drawdown_pct: -5,
      total_trades: 3,
    }],
    optimization_target: "sharpe_ratio",
    walk_forward: false,
    data_quality_warnings: [optimizationWarning],
  },
};
const map: HeatmapResponse = {
  status: "ok",
  data: {
    param1_name: "rsi_period",
    param1_values: [15],
    param2_name: "oversold",
    param2_values: [25],
    heatmap_data: [[3.25]],
    data_quality_warnings: [heatmapWarning],
  },
};

function deferred<T>() {
  let resolve!: (response: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

function run(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

function changeNumber(name: string, value: string) {
  fireEvent.change(screen.getByRole("spinbutton", { name }), { target: { value } });
}

function select(name: string, option: string) {
  fireEvent.keyDown(screen.getByRole("combobox", { name }), { key: "Enter" });
  fireEvent.click(screen.getByRole("option", { name: option }));
  expect(screen.getByRole("combobox", { name })).toHaveTextContent(option);
}

function heatmapSection() {
  return within(screen.getByRole("heading", { name: "Sharpe heatmap" }).closest("section")!);
}

function expectOptimizationCleared() {
  expect(screen.queryByRole("heading", { name: "Best parameters" })).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Top 10 combinations" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Apply" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Export JSON" })).not.toBeInTheDocument();
  expect(screen.queryByText(optimizationWarning)).not.toBeInTheDocument();
}

function expectHeatmapCleared() {
  expect(heatmapSection().queryByRole("table")).not.toBeInTheDocument();
  expect(screen.queryByText(heatmapWarning)).not.toBeInTheDocument();
}

async function showBoth() {
  optimize.mockResolvedValueOnce(optimization);
  heatmap.mockResolvedValueOnce(map);
  render(<ParameterOptimize {...props} />);
  run("Run optimization");
  run("Generate heatmap");
  await screen.findByText(optimizationWarning);
  await screen.findByText(heatmapWarning);
}

beforeEach(() => {
  optimize.mockReset();
  heatmap.mockReset();
  vi.clearAllMocks();
});

it("clears both prior results as soon as a shared axis bound changes", async () => {
  await showBoth();
  changeNumber("RSI period max", "25");
  expectOptimizationCleared();
  expectHeatmapCleared();
});

it.each([
  ["target", () => select("Optimize for", "Total return")],
  ["walk-forward", () => fireEvent.click(screen.getByRole("switch", { name: /Walk-forward validation/ }))],
] as const)("clears Optimize after a %s change and keeps the heatmap", async (_, change) => {
  await showBoth();
  change();
  expect(heatmapSection().getByText("3.25")).toBeInTheDocument();
  expect(heatmapSection().getByText(heatmapWarning)).toBeInTheDocument();
  expectOptimizationCleared();
});

it("clears the heatmap after changing an axis and keeps the Optimize actions", async () => {
  await showBoth();
  select("Columns", "Overbought");
  expect(screen.getByRole("button", { name: "Export JSON" })).toBeEnabled();
  run("Apply");
  expect(props.onApplyParams).toHaveBeenCalledWith(params);
  expect(screen.getByText(optimizationWarning)).toBeInTheDocument();
  expectHeatmapCleared();
});

it("keeps the heatmap for an off-axis maximum but clears it for an off-axis minimum", async () => {
  await showBoth();
  changeNumber("Overbought max", "85");
  expect(heatmapSection().getByText("3.25")).toBeInTheDocument();
  changeNumber("Overbought min", "70");
  expectHeatmapCleared();
  expectOptimizationCleared();
});

it("clears a prior Optimize result during and after a failed rerun with identical inputs", async () => {
  await showBoth();
  const pending = deferred<ParameterOptimizeResponse>();
  optimize.mockReturnValueOnce(pending.promise);
  run("Run optimization");
  expect(screen.getByRole("button", { name: "Optimizing…" })).toBeDisabled();
  expectOptimizationCleared();
  await act(async () => pending.reject(new Error("Optimization unavailable")));
  expect(toast.error).toHaveBeenCalledWith("Optimization unavailable");
  expect(screen.getByRole("button", { name: "Run optimization" })).toBeEnabled();
  expect(heatmapSection().getByText("3.25")).toBeInTheDocument();
  expectOptimizationCleared();
});

it("clears a prior heatmap during and after a failed rerun with identical inputs", async () => {
  await showBoth();
  const pending = deferred<HeatmapResponse>();
  heatmap.mockReturnValueOnce(pending.promise);
  run("Generate heatmap");
  expect(screen.getByRole("button", { name: "Generating…" })).toBeDisabled();
  expectHeatmapCleared();
  await act(async () => pending.reject(new Error("Heatmap unavailable")));
  expect(toast.error).toHaveBeenCalledWith("Heatmap unavailable");
  expect(screen.getByRole("button", { name: "Generate heatmap" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "Apply" })).toBeEnabled();
  expectHeatmapCleared();
});

it("discards a late optimization after its range changes", async () => {
  const pending = deferred<ParameterOptimizeResponse>();
  optimize.mockReturnValueOnce(pending.promise);
  render(<ParameterOptimize {...props} />);
  run("Run optimization");
  changeNumber("Overbought max", "85");
  await act(async () => pending.resolve(optimization));
  expectOptimizationCleared();
});

it("discards a late heatmap even when its original settings are restored", async () => {
  const pending = deferred<HeatmapResponse>();
  heatmap.mockReturnValueOnce(pending.promise);
  render(<ParameterOptimize {...props} />);
  run("Generate heatmap");
  changeNumber("Overbought min", "70");
  changeNumber("Overbought min", "65");
  await act(async () => pending.resolve(map));
  expectHeatmapCleared();
});
