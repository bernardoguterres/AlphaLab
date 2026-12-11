import type { BacktestHistoryItem } from "@/types";
import { ExportButton } from "@/components/export/ExportButton";
import { Notice } from "@/components/ui/notice";
import { Section } from "@/components/ui/section";
import { exportRefusal } from "@/utils/strategies";

interface ExportPanelProps {
  run: BacktestHistoryItem | null;
}

export function ExportPanel({ run }: ExportPanelProps) {
  const refusal = run && exportRefusal(run);

  return (
    <Section title="AlphaLive export">
      {!run ? (
        <p className="text-[13px] text-muted-foreground">Run a backtest to check whether it can be exported.</p>
      ) : refusal ? (
        <Notice tone="loss" title={refusal.title}>
          {refusal.reason}
        </Notice>
      ) : (
        <ExportButton backtestId={run.result.backtest_id} strategy={run.strategy} ticker={run.ticker} variant="default" />
      )}
    </Section>
  );
}
