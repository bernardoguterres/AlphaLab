import axios from "axios";
import type {
  BacktestRequest,
  BacktestResult,
  BatchBacktestRequest,
  BatchBacktestResponse,
  CachedTicker,
  CompareRequest,
  CompareResponse,
  FetchDataResponse,
  ParameterOptimizeRequest,
  ParameterOptimizeResponse,
  HeatmapRequest,
  HeatmapResponse,
} from "@/types";

const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL ?? "http://127.0.0.1:5050/api",
  timeout: 120000,
  headers: { "Content-Type": "application/json" },
});

// Flask's error responses (validation failures, missing credentials, etc.)
// return 4xx/5xx with a real {"status":"error","message":"..."} body, but
// axios rejects on non-2xx before any call site's own `data.status ===
// "error"` check can run - err.message ends up as a generic "Request
// failed with status code 400" and the backend's actual reason is
// discarded, even though it's sitting right there on err.response.data.
// Every toast.error(err.message) across the app inherited this.
api.interceptors.response.use(
  (response) => response,
  (error) => {
    const backendMessage = error?.response?.data?.message;
    if (backendMessage) {
      error.message = backendMessage;
    }
    return Promise.reject(error);
  }
);

/** The message to show for a failed call; the interceptor above has already
 * swapped in the backend's own reason when it sent one. */
export function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

export async function checkHealth(): Promise<{ status: string; version: string }> {
  const { data } = await api.get("/health");
  return data;
}

export async function fetchData(
  tickers: string[],
  start_date: string,
  end_date: string,
  interval: string = "1d",
  forceRefresh = false
): Promise<FetchDataResponse> {
  const { data } = await api.post("/data/fetch", {
    tickers, start_date, end_date, interval,
    ...(forceRefresh ? { force_refresh: true } : {}),
  });
  return data;
}

export async function getAvailableData(): Promise<CachedTicker[]> {
  const { data } = await api.get("/data/available");
  return data.data ?? data;
}

export async function runBacktest(request: BacktestRequest): Promise<BacktestResult> {
  const { data } = await api.post("/strategies/backtest", request);
  if (data.status === "error") throw new Error(data.message);
  return data.data ?? data;
}

export async function compareStrategies(request: CompareRequest): Promise<CompareResponse> {
  const { data } = await api.post("/compare", request);
  if (data.status === "error") throw new Error(data.message);
  return data;
}

export class BacktestExportNotFoundError extends Error {
  constructor() {
    super("Backtest export not found");
    this.name = "BacktestExportNotFoundError";
  }
}

export async function exportStrategy(backtest_id: string): Promise<Blob> {
  try {
    const response = await api.post(
      "/strategies/export",
      { backtest_id },
      { responseType: "blob" }
    );
    return response.data;
  } catch (error) {
    if (axios.isAxiosError(error) && error.response?.status === 404) {
      throw new BacktestExportNotFoundError();
    }
    // responseType: "blob" means axios can't auto-parse a JSON error body -
    // error.message ends up as a generic "Request failed with status code
    // 422" instead of the backend's actual message. Read the blob as text
    // and re-throw with the real message.
    if (axios.isAxiosError(error) && error.response?.data instanceof Blob) {
      const text = await error.response.data.text();
      const message = (() => {
        try {
          return JSON.parse(text).message as string | undefined;
        } catch {
          return undefined;
        }
      })();
      if (message) throw new Error(message);
    }
    throw error;
  }
}

export async function runBatchBacktest(request: BatchBacktestRequest): Promise<BatchBacktestResponse> {
  const { data } = await api.post("/strategies/batch-backtest", request, {
    timeout: 300000, // 5 minutes for batch operations
  });
  if (data.status === "error") throw new Error(data.message);
  return data;
}

export async function optimizeParameters(request: ParameterOptimizeRequest): Promise<ParameterOptimizeResponse> {
  const { data } = await api.post("/strategies/optimize", request, {
    timeout: 300000, // 5 minutes for optimization
  });
  if (data.status === "error") throw new Error(data.message);
  return data;
}

export async function generateHeatmap(request: HeatmapRequest): Promise<HeatmapResponse> {
  const { data } = await api.post("/strategies/optimize/heatmap", request, {
    timeout: 300000, // 5 minutes for heatmap generation
  });
  if (data.status === "error") throw new Error(data.message);
  return data;
}
