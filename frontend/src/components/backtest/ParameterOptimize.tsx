import { useLayoutEffect, useRef, useState } from "react";
import { toast } from "sonner";
import type { HeatmapResponse, ParameterOptimizeResponse, ParameterOptimizeResult, SimulationSettings, StrategyType, WalkForwardResult } from "@/types";
import { Button } from "@/components/ui/button";
import { Table, Td, Th } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { KeyValue, KeyValueList } from "@/components/ui/key-value";
import { Label } from "@/components/ui/label";
import { Section } from "@/components/ui/section";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Stat, StatGrid } from "@/components/ui/stat";
import { Switch } from "@/components/ui/switch";
import { errorMessage, generateHeatmap, optimizeParameters } from "@/services/api";
import { downloadJson, isoDate } from "@/utils/download";
import { formatNumber, formatPercent, pnlColor } from "@/utils/formatters";
import { STRATEGIES, optimizeRanges, paramLabel } from "@/utils/strategies";

type Target = "sharpe_ratio" | "total_return_pct" | "max_drawdown_pct" | "win_rate";
type Range = { min: number; max: number; step: number };
type OptimizeData = ParameterOptimizeResponse["data"];

const TARGETS: { value: Target; label: string }[] = [
  { value: "sharpe_ratio", label: "Sharpe ratio" },
  { value: "total_return_pct", label: "Total return" },
  { value: "max_drawdown_pct", label: "Max drawdown (smaller is better)" },
  { value: "win_rate", label: "Win rate" },
];

const MAX_OPTIMIZER_COMBINATIONS = 10_000;
const GRID_LIMIT_MESSAGE = "Optimization supports up to 10,000 combinations. Narrow the ranges or use larger steps.";

/** Coverage and gap warnings for the bars a sweep ran on (same text as a single run shows). */
function DataWarnings({ warnings }: { warnings?: string[] }) {
  if (!warnings?.length) return null;
  return (
    <ul className="mb-4 space-y-0.5 text-2xs text-warning" aria-label="Data warnings">
      {warnings.map((w) => (
        <li key={w}>{w}</li>
      ))}
    </ul>
  );
}

/** Convert a finite Number's decimal representation to an integer and a power of ten. */
function decimalParts(value: number) {
  const [mantissa, scientificExponent = "0"] = String(value).split("e");
  const [whole, fraction = ""] = mantissa.split(".");
  return {
    coefficient: BigInt(whole + fraction),
    exponent: Number(scientificExponent) - fraction.length,
  };
}

function gridValues({ min, max, step }: Range): number[] {
  if (![min, max, step].every(Number.isFinite) || min > max || step <= 0) {
    throw new Error("Enter finite bounds with minimum ≤ maximum and a positive step.");
  }
  const parts = [min, max, step].map(decimalParts);
  const exponent = Math.min(...parts.map((part) => part.exponent));
  const [start, stop, increment] = parts.map(
    (part) => part.coefficient * 10n ** BigInt(part.exponent - exponent)
  );
  const count = (stop - start) / increment + 1n;
  if (count > BigInt(MAX_OPTIMIZER_COMBINATIONS)) throw new Error(GRID_LIMIT_MESSAGE);
  // Use decimal arithmetic for the endpoint test and convert each value only once.
  return Array.from({ length: Number(count) }, (_, i) =>
    Number(`${start + BigInt(i) * increment}e${exponent}`)
  );
}

/** The heatmap starts on the first two swept parameters. */
function defaultAxes(ranges: Record<string, Range>): [string, string] {
  const [x, y = x] = Object.keys(ranges);
  return [x, y];
}

/** The first parameter whose step would make the grid loop forever. */
function invalidStep(ranges: Record<string, Range>, keys = Object.keys(ranges)): string | undefined {
  return keys.find((k) => !(ranges[k]?.step > 0));
}

function useSweepResult<T>(inputKey: string, failureMessage: string) {
  const [data, setData] = useState<T | null>(null);
  const [pending, setPending] = useState(false);
  const requestId = useRef(0);

  // Retire requests on every committed input change, even if a later edit restores the inputs.
  useLayoutEffect(() => {
    setData(null);
    setPending(false);
    return () => { requestId.current += 1; };
  }, [inputKey]);

  const run = async (request: () => Promise<{ data: T }>) => {
    const id = ++requestId.current;
    setData(null);
    setPending(true);
    let nextData: T | null = null;
    let failure: string | undefined;
    try {
      nextData = (await request()).data;
    } catch (error) {
      failure = errorMessage(error, failureMessage);
    }
    if (id !== requestId.current) return;
    setData(nextData);
    setPending(false);
    if (failure) toast.error(failure);
  };

  return { data, pending, run };
}

interface ParameterOptimizeProps {
  ticker: string;
  strategy: StrategyType;
  startDate: string;
  endDate: string;
  initialCapital: number;
  simulationSettings?: SimulationSettings;
  onApplyParams: (params: Record<string, number>) => void;
}

export default function ParameterOptimize(props: ParameterOptimizeProps) {
  const { ticker, strategy, startDate, endDate, initialCapital, simulationSettings } = props;
  const context = JSON.stringify([ticker, strategy, startDate, endDate, initialCapital, simulationSettings]);
  return <ParameterSweep key={context} {...props} />;
}

function ParameterSweep({ ticker, strategy, startDate, endDate, initialCapital, simulationSettings, onApplyParams }: ParameterOptimizeProps) {
  const [target, setTarget] = useState<Target>("sharpe_ratio");
  const [walkForward, setWalkForward] = useState(false);
  const [folds, setFolds] = useState(5);
  const [ranges, setRanges] = useState(() => optimizeRanges(strategy));
  const [axes, setAxes] = useState(() => defaultAxes(ranges));

  const keys = Object.keys(ranges);
  const [x, y] = axes;
  // Parameters off the two axes are held at the bottom of their range.
  const fixedParams = Object.fromEntries(keys.filter((k) => k !== x && k !== y).map((k) => [k, ranges[k].min]));
  const { data: result, pending: optimizing, run: runOptimization } = useSweepResult<OptimizeData>(
    JSON.stringify([ranges, target, walkForward, folds]), "Optimization failed"
  );
  const { data: heatmap, pending: mapping, run: runHeatmap } = useSweepResult<HeatmapResponse["data"]>(
    JSON.stringify([axes, ranges[x], ranges[y], fixedParams]), "Heatmap failed"
  );

  const label = (key: string) => paramLabel(strategy, key);
  const updateRange = (key: string, field: keyof Range, value: number) =>
    setRanges((r) => ({ ...r, [key]: { ...r[key], [field]: value } }));

  const handleOptimize = () => {
    const bad = invalidStep(ranges);
    if (bad) {
      toast.error(`${label(bad)}: step must be greater than 0`);
      return;
    }
    return runOptimization(() => {
      const param_grid = Object.fromEntries(keys.map((k) => [k, gridValues(ranges[k])]));
      const combinations = Object.values(param_grid).reduce((total, values) => total * values.length, 1);
      if (combinations > MAX_OPTIMIZER_COMBINATIONS) throw new Error(GRID_LIMIT_MESSAGE);
      return optimizeParameters({
        ticker,
        strategy,
        start_date: startDate,
        end_date: endDate,
        param_grid,
        initial_capital: initialCapital,
        ...simulationSettings,
        optimization_target: target,
        walk_forward: walkForward,
        n_folds: folds,
      });
    });
  };

  const handleHeatmap = () => {
    const bad = invalidStep(ranges, axes);
    if (bad) {
      toast.error(`${label(bad)}: step must be greater than 0`);
      return;
    }
    return runHeatmap(() => generateHeatmap({
      ticker,
      strategy,
      start_date: startDate,
      end_date: endDate,
      param1_name: x,
      param1_min: ranges[x].min,
      param1_max: ranges[x].max,
      param1_step: ranges[x].step,
      param2_name: y,
      param2_min: ranges[y].min,
      param2_max: ranges[y].max,
      param2_step: ranges[y].step,
      fixed_params: fixedParams,
      initial_capital: initialCapital,
      ...simulationSettings,
    }));
  };

  return (
    <div className="space-y-10">
      <p className="text-[13px] text-muted-foreground">
        Grid search over {STRATEGIES[strategy].name} on <span className="num text-foreground">{ticker}</span>, {startDate} to {endDate}. Ticker,
        strategy and window come from the Single run tab.
      </p>

      <div className="grid gap-10 lg:grid-cols-2">
        <div className="space-y-5">
          <div className="grid grid-cols-2 gap-4">
            <Field label="Optimize for" htmlFor="opt-target">
              <Select value={target} onValueChange={(v) => setTarget(v as Target)}>
                <SelectTrigger id="opt-target">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {TARGETS.map((t) => (
                    <SelectItem key={t.value} value={t.value}>
                      {t.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            {walkForward && (
              <Field label="Folds" htmlFor="opt-folds">
                <Input
                  id="opt-folds"
                  type="number"
                  min={2}
                  max={10}
                  className="num"
                  value={folds}
                  onChange={(e) => setFolds(e.target.valueAsNumber || 5)}
                />
              </Field>
            )}
          </div>
          <div className="flex items-start gap-3">
            <Switch id="opt-wf" checked={walkForward} onCheckedChange={setWalkForward} />
            <Label htmlFor="opt-wf" className="text-[13px] font-normal leading-5">
              Walk-forward validation
              <span className="block text-2xs text-muted-foreground">Each fold picks parameters on its training window and is scored on held-out data.</span>
            </Label>
          </div>

          <Table>
            <thead>
              <tr>
                <Th>Parameter</Th>
                <Th>Min</Th>
                <Th>Max</Th>
                <Th>Step</Th>
              </tr>
            </thead>
            <tbody>
              {keys.map((key) => (
                <tr key={key}>
                  <Td className="text-muted-foreground">{label(key)}</Td>
                  {(["min", "max", "step"] as const).map((field) => (
                    <Td key={field} className="pr-2">
                      <Input
                        type="number"
                        step="any"
                        aria-label={`${label(key)} ${field}`}
                        className="num h-8 w-24"
                        value={ranges[key][field]}
                        onChange={(e) => updateRange(key, field, e.target.valueAsNumber)}
                      />
                    </Td>
                  ))}
                </tr>
              ))}
            </tbody>
          </Table>

          <Button onClick={handleOptimize} disabled={optimizing}>
            {optimizing ? "Optimizing…" : "Run optimization"}
          </Button>
        </div>

        {result ? (
          <BestParameters
            result={result}
            keys={keys}
            label={label}
            onApply={() => {
              onApplyParams(result.best_params);
              toast.success("Best parameters applied to the Single run tab");
            }}
            onExport={() => {
              const { optimization_target, walk_forward, best_params, best_score, final_backtest } = result;
              const summary = { ticker, strategy, optimization_target, walk_forward, best_params, best_score, final_backtest };
              downloadJson(summary, `optimized_${strategy}_${ticker}_${isoDate()}.json`);
            }}
          />
        ) : (
          <EmptyState title="No optimization yet" description="The best parameter set and its score will appear here." />
        )}
      </div>

      {result && result.all_results.length > 0 && (
        <Section title={result.walk_forward ? "Walk-forward folds" : "Top 10 combinations"}>
          {result.walk_forward ? (
            <FoldsTable folds={result.all_results as WalkForwardResult[]} keys={keys} label={label} />
          ) : (
            <TopResultsTable rows={(result.all_results as ParameterOptimizeResult[]).slice(0, 10)} keys={keys} label={label} />
          )}
        </Section>
      )}

      {keys.length >= 2 && (
        <Section title="Sharpe heatmap">
          <div className="mb-5 flex flex-wrap items-end gap-4">
            {(["Columns", "Rows"] as const).map((axis, i) => (
              <Field key={axis} label={axis} htmlFor={`axis-${i}`} className="w-48">
                <Select value={axes[i]} onValueChange={(value) => {
                  const other = axes[1 - i];
                  if (value === other) {
                    setAxes([axes[1], axes[0]]);
                  } else {
                    setAxes(i === 0 ? [value, other] : [other, value]);
                  }
                }}>
                  <SelectTrigger id={`axis-${i}`}>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {keys.map((k) => (
                      <SelectItem key={k} value={k}>
                        {label(k)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            ))}
            <Button variant="outline" onClick={handleHeatmap} disabled={mapping}>
              {mapping ? "Generating…" : "Generate heatmap"}
            </Button>
          </div>
          {heatmap ? (
            <>
              <DataWarnings warnings={heatmap.data_quality_warnings} />
              <Heatmap data={heatmap} label={label} />
            </>
          ) : (
            <p className="text-[13px] text-muted-foreground">
              Sharpe ratio across every {label(axes[0])} × {label(axes[1])} pair. Other parameters are held at their minimum.
            </p>
          )}
        </Section>
      )}
    </div>
  );
}

interface BestParametersProps {
  result: OptimizeData;
  /** The swept parameters; best_params also echoes the fixed ones. */
  keys: string[];
  label: (key: string) => string;
  onApply: () => void;
  onExport: () => void;
}

function BestParameters({ result, keys, label, onApply, onExport }: BestParametersProps) {
  const score = result.optimization_target.includes("pct") ? formatPercent(result.best_score) : formatNumber(result.best_score);
  const full = result.walk_forward ? result.final_backtest : null;

  return (
    <Section
      title="Best parameters"
      aside={
        <>
          <Button variant="link" size="sm" onClick={onApply}>
            Apply
          </Button>
          <Button variant="link" size="sm" onClick={onExport}>
            Export JSON
          </Button>
        </>
      }
    >
      <DataWarnings warnings={result.data_quality_warnings} />
      <KeyValueList>
        {keys.map((key) => (
          <KeyValue key={key} label={label(key)} value={result.best_params[key]} />
        ))}
      </KeyValueList>
      <StatGrid className="mt-6">
        <Stat label={`Best ${TARGETS.find((t) => t.value === result.optimization_target)?.label.toLowerCase() ?? "score"}`} value={score} />
        {full && <Stat label="Full-period return" value={formatPercent(full.total_return_pct)} tone={pnlColor(full.total_return_pct)} />}
        {full && <Stat label="Full-period Sharpe" value={formatNumber(full.sharpe_ratio)} />}
        {full && <Stat label="Full-period max drawdown" value={formatPercent(full.max_drawdown_pct)} />}
      </StatGrid>
    </Section>
  );
}

function TopResultsTable({ rows, keys, label }: { rows: ParameterOptimizeResult[]; keys: string[]; label: (k: string) => string }) {
  return (
    <Table>
      <thead>
        <tr>
          <Th>#</Th>
          {keys.map((k) => (
            <Th key={k} align="right">
              {label(k)}
            </Th>
          ))}
          <Th align="right">Score</Th>
          <Th align="right">Return</Th>
          <Th align="right">Sharpe</Th>
          <Th align="right">Trades</Th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i}>
            <Td num className="text-muted-foreground">
              {i + 1}
            </Td>
            {keys.map((k) => (
              <Td key={k} num align="right">
                {r.params[k]}
              </Td>
            ))}
            <Td num align="right">
              {formatNumber(r.score)}
            </Td>
            <Td num align="right" className={pnlColor(r.total_return_pct)}>
              {formatPercent(r.total_return_pct)}
            </Td>
            <Td num align="right">
              {formatNumber(r.sharpe_ratio)}
            </Td>
            <Td num align="right">
              {r.total_trades}
            </Td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
}

function FoldsTable({ folds, keys, label }: { folds: WalkForwardResult[]; keys: string[]; label: (k: string) => string }) {
  return (
    <Table>
      <thead>
        <tr>
          <Th>Fold</Th>
          <Th>Test window</Th>
          {keys.map((k) => (
            <Th key={k} align="right">
              {label(k)}
            </Th>
          ))}
          <Th align="right">Train score</Th>
          <Th align="right">Out-of-sample</Th>
        </tr>
      </thead>
      <tbody>
        {folds.map((f) => (
          <tr key={f.fold}>
            <Td num>{f.fold + 1}</Td>
            <Td num className="text-muted-foreground">
              {f.test_start?.slice(0, 10)} – {f.test_end?.slice(0, 10)}
            </Td>
            {keys.map((k) => (
              <Td key={k} num align="right">
                {f.selected_params[k]}
              </Td>
            ))}
            <Td num align="right">
              {formatNumber(f.train_score)}
            </Td>
            <Td num align="right">
              {f.avg_out_of_sample_score === null ? "-" : formatNumber(f.avg_out_of_sample_score)}
            </Td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
}

/** Green tint grows with Sharpe up to 2; non-positive cells stay untinted. */
function Heatmap({ data, label }: { data: HeatmapResponse["data"]; label: (k: string) => string }) {
  return (
    <Table>
      <thead>
        <tr>
          <Th>
            {label(data.param2_name)} ↓ / {label(data.param1_name)} →
          </Th>
          {data.param1_values.map((v) => (
            <Th key={v} align="right">
              {v}
            </Th>
          ))}
        </tr>
      </thead>
      <tbody>
        {data.heatmap_data.map((row, r) => (
          <tr key={data.param2_values[r]}>
            <Td num className="text-muted-foreground">
              {data.param2_values[r]}
            </Td>
            {row.map((cell, c) => (
              <Td
                key={c}
                num
                align="right"
                style={cell !== null && cell > 0 ? { backgroundColor: `hsl(var(--gain) / ${Math.min(cell / 2, 1) * 0.45})` } : undefined}
              >
                {formatNumber(cell)}
              </Td>
            ))}
          </tr>
        ))}
      </tbody>
    </Table>
  );
}
