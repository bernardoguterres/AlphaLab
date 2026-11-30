import type { EquityCurvePoint } from "@/types";
import { parseBarDate } from "@/utils/formatters";

/** Percent below the running peak at each point (0 at a new high). */
export function drawdownSeries(values: number[]): number[] {
  let peak = -Infinity;
  return values.map((v) => {
    peak = Math.max(peak, v);
    return peak > 0 ? ((v - peak) / peak) * 100 : 0;
  });
}

export const CHART_RANGES = [
  { value: "1M", label: "1M" },
  { value: "3M", label: "3M" },
  { value: "1Y", label: "1Y" },
  { value: "YTD", label: "YTD" },
  { value: "All", label: "All" },
] as const;

export type ChartRange = (typeof CHART_RANGES)[number]["value"];

/** Zooms into the tail of an already-fetched curve; there is no range parameter on the API. */
export function sliceByRange(curve: EquityCurvePoint[], range: ChartRange): EquityCurvePoint[] {
  if (range === "All" || curve.length === 0) return curve;
  const cutoff = parseBarDate(curve[curve.length - 1].date);
  if (!cutoff) return curve;

  if (range === "YTD") {
    cutoff.setUTCMonth(0, 1);
  } else {
    const months = { "1M": 1, "3M": 3, "1Y": 12 }[range];
    const day = cutoff.getUTCDate();
    const targetMonth = cutoff.getUTCMonth() - months;
    // Day zero of the following month is the last day of the target month.
    cutoff.setUTCMonth(targetMonth + 1, 0);
    cutoff.setUTCDate(Math.min(day, cutoff.getUTCDate()));
  }

  const sliced = curve.filter((point) => {
    const date = parseBarDate(point.date);
    return date !== null && date >= cutoff;
  });
  return sliced.length >= 2 ? sliced : curve;
}
