import { useId, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { BacktestExportNotFoundError, errorMessage, exportStrategy } from "@/services/api";
import { downloadBlob, isoDate } from "@/utils/download";

interface ExportButtonProps {
  backtestId?: string | null;
  strategy: string;
  ticker: string;
  variant?: "default" | "outline" | "link";
  size?: "default" | "sm";
  label?: string;
}

export function ExportButton(props: ExportButtonProps) {
  // A response for the previous run must not change the newly selected run.
  return <RunExportButton key={props.backtestId} {...props} />;
}

function RunExportButton({ backtestId, strategy, ticker, variant = "outline", size = "sm", label = "Export to AlphaLive" }: ExportButtonProps) {
  const [state, setState] = useState<"ready" | "exporting" | "stale">("ready");
  const statusId = useId();
  const status = !backtestId
    ? "This saved run has no export ID. Run this strategy for the same ticker in Backtest to export."
    : state === "stale"
      ? "This run is no longer available for export. Re-run it in Backtest with the same settings to export."
      : "";

  const handleExport = async () => {
    if (!backtestId) return;
    setState("exporting");
    try {
      const filename = `${strategy}_${ticker}_${isoDate().split("-").join("")}.json`;
      downloadBlob(await exportStrategy(backtestId), filename);
      toast.success(`Saved ${filename}`);
    } catch (error) {
      if (error instanceof BacktestExportNotFoundError) {
        setState("stale");
        return;
      }
      toast.error("Export failed", { description: errorMessage(error, "Unknown error") });
    }
    setState("ready");
  };

  return (
    <span className="inline-block align-top">
      <Button
        variant={variant}
        size={size}
        onClick={handleExport}
        disabled={!backtestId || state !== "ready"}
        aria-label={`Export ${ticker} ${strategy} to AlphaLive`}
        aria-describedby={status ? statusId : undefined}
      >
        {state === "exporting" ? "Exporting…" : label}
      </Button>
      <span id={statusId} role="status" className="block max-w-56 whitespace-normal text-xs text-muted-foreground">
        {status}
      </span>
    </span>
  );
}
