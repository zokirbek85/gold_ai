"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ShieldAlert, ShieldCheck } from "lucide-react";
import { api } from "@/lib/api";
import { Card, CardHeader, PageHeader, StatCard } from "@/components/ui";

export default function RiskManagementPage() {
  const qc = useQueryClient();
  const policy = useQuery({ queryKey: ["risk-policy"], queryFn: () => api.get("/risk/policy").then(r => r.data) });
  const status = useQuery({ queryKey: ["execution-status"], queryFn: () => api.get("/execution/status").then(r => r.data), refetchInterval: 10000 });
  const stop = useQuery({ queryKey: ["emergency-stop"], queryFn: () => api.get("/execution/emergency-stop").then(r => r.data), refetchInterval: 10000 });
  const mutation = useMutation({
    mutationFn: (enabled: boolean) => api.post("/execution/emergency-stop", { enabled }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["emergency-stop"] }),
  });
  const p = policy.data?.policy;
  const halted = stop.data?.enabled;
  return <div className="p-6 max-w-6xl mx-auto space-y-5">
    <PageHeader title="Risk Management" subtitle="Orderdan oldingi deterministic risk limitlari" />
    <div className="grid md:grid-cols-4 gap-4">
      <StatCard label="Savdo riski" value={p ? `${p.risk_per_trade_pct}%` : "—"} sub="Equity’dan maksimal" />
      <StatCard label="Kunlik zarar" value={p ? `${p.daily_loss_pct}%` : "—"} sub="Yangi savdolar bloklanadi" />
      <StatCard label="Haftalik zarar" value={p ? `${p.weekly_loss_pct}%` : "—"} sub="Equity’dan maksimal" />
      <StatCard label="Pozitsiya / kun" value={p ? `${p.max_positions} / ${p.max_trades_per_day}` : "—"} sub="3 zarar ketma-ket: stop" />
    </div>
    <Card><div className="p-5 space-y-4">
      <CardHeader icon={<ShieldAlert className="w-4 h-4" />} title="Emergency Stop" />
      <p className="text-sm text-[var(--text-muted)]">Holat: <b style={{ color: halted ? "var(--red)" : "var(--green)" }}>{halted ? "ACTIVE" : "OFF"}</b>. Bu boshqaruv yangi execution’ni bloklaydi. Hozir MT5 order adapteri bo‘lmagani uchun brokerdagi pozitsiyalarni yopmaydi.</p>
      <button disabled={mutation.isPending} onClick={() => mutation.mutate(!halted)} className="btn btn-ghost text-sm" style={{ borderColor: halted ? "var(--green)" : "var(--red)", color: halted ? "var(--green)" : "var(--red)" }}>
        {halted ? "Emergency Stop’ni o‘chirish" : "EMERGENCY STOP yoqish"}
      </button>
      {mutation.isError && <p className="text-xs text-[var(--red)]">Yangilash rad etildi. Admin huquqi talab qilinadi.</p>}
      <div className="flex items-center gap-2 text-xs text-[var(--text-muted)]"><ShieldCheck className="w-4 h-4" />Trading mode: {status.data?.mode ?? "—"} · LIVE trading: disabled · Orders: unavailable</div>
    </div></Card>
  </div>;
}
