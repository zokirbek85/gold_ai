"use client";

import { useQuery } from "@tanstack/react-query";
import { Activity, Database, Radio, Wifi } from "lucide-react";
import { api } from "@/lib/api";
import { Card, CardHeader, PageHeader, StatCard } from "@/components/ui";

function State({ ok, text }: { ok: boolean; text: string }) {
  return <span className="text-xs font-semibold" style={{ color: ok ? "var(--green)" : "var(--gold)" }}>{ok ? "● READY" : "● BLOCKED"} · {text}</span>;
}

export default function SystemHealthPage() {
  const mt5 = useQuery({ queryKey: ["health-mt5"], queryFn: () => api.get("/execution/mt5/status").then(r => r.data), refetchInterval: 15000 });
  const exec = useQuery({ queryKey: ["health-execution"], queryFn: () => api.get("/execution/status").then(r => r.data), refetchInterval: 15000 });
  const paper = useQuery({ queryKey: ["health-paper"], queryFn: () => api.get("/paper/stats").then(r => r.data), refetchInterval: 30000 });
  const scalp = useQuery({ queryKey: ["health-scalping"], queryFn: () => api.get("/execution/scalping-status").then(r => r.data), refetchInterval: 10000 });
  const demo = useQuery({ queryKey: ["health-demo-execution"], queryFn: () => api.get("/execution/demo-status").then(r => r.data), refetchInterval: 10000 });
  return <div className="p-6 max-w-6xl mx-auto space-y-5">
    <PageHeader title="System Health" subtitle="Market, backend va execution readiness" />
    <div className="grid md:grid-cols-3 gap-4">
      <StatCard label="Trading mode" value={exec.data?.mode ?? "—"} sub="LIVE har doim o‘chiq" icon={<Activity className="w-4 h-4" />} />
      <StatCard label="Paper balance" value={paper.data?.account?.balance != null ? `$${Number(paper.data.account.balance).toFixed(2)}` : "—"} sub={`${paper.data?.trades ?? 0} yopilgan paper savdo`} icon={<Database className="w-4 h-4" />} />
      <StatCard label="MT5 terminal" value={mt5.data?.connected ? "Connected" : "Disconnected"} sub={mt5.data?.broker ?? mt5.data?.reason ?? "Broker yo‘q"} icon={<Wifi className="w-4 h-4" />} />
      <StatCard label="M1/M5 scheduler" value={scalp.data?.status ?? "Starting"} sub={`Market update: ${scalp.data?.last_market_update ?? "—"}`} icon={<Activity className="w-4 h-4" />} />
      <StatCard label="Scalp last signal" value={scalp.data?.last_signal?.direction ?? "—"} sub={scalp.data?.last_signal?.bar_time ?? "No new signal"} icon={<Radio className="w-4 h-4" />} />
      <StatCard label="Open / floating P&L" value={`${scalp.data?.open_positions ?? 0} / $${Number(scalp.data?.floating_pnl_usd ?? 0).toFixed(2)}`} sub={`Trailing active: ${scalp.data?.trailing_active ? "Yes" : "No"}`} icon={<Database className="w-4 h-4" />} />
      <StatCard label="Realized paper P&L" value={`$${Number(scalp.data?.realized_pnl_usd ?? 0).toFixed(2)}`} sub={`Last execution: ${scalp.data?.last_execution?.status ?? "—"}`} icon={<Activity className="w-4 h-4" />} />
      <StatCard label="Exness DEMO" value={demo.data?.connected ? "Connected" : demo.data?.arming?.reason ?? "Disconnected"} sub={`${demo.data?.account?.server ?? "No verified demo"} · LIVE OFF`} icon={<Wifi className="w-4 h-4" />} />
    </div>
    <Card><div className="p-5 space-y-4">
      <CardHeader icon={<Radio className="w-4 h-4" />} title="Readiness checks" />
      <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-3"><span className="text-sm">Backend API</span><State ok={!exec.isError} text={exec.isError ? "API javob bermadi" : "Connected"} /></div>
      <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-3"><span className="text-sm">MT5 read-only data</span><State ok={!!mt5.data?.connected} text={mt5.data?.reason ?? "Quote va symbol spec mavjud"} /></div>
      <div className="flex justify-between gap-4"><span className="text-sm">Order execution</span><State ok={false} text={exec.data?.reason ?? "Adapter tekshirilmagan; order yuborilmaydi"} /></div>
      <div className="flex justify-between gap-4 border-t border-[var(--border)] pt-3"><span className="text-sm">M1/M5 paper cycle</span><State ok={scalp.data?.status === "running"} text={scalp.data?.last_error ?? scalp.data?.status ?? "Waiting for scheduler"} /></div>
      <div className="text-xs text-[var(--muted)]">Daily/weekly limits 1% / 3% · last signal {scalp.data?.last_signal?.bar_time ?? "—"} · last run {scalp.data?.last_run ?? "—"}</div>
      <div className="flex justify-between gap-4 border-t border-[var(--border)] pt-3"><span className="text-sm">Demo broker orders</span><State ok={!!exec.data?.order_execution_available} text={`${demo.data?.last_broker_order?.status ?? demo.data?.last_execution?.status ?? "No broker order"} · ${demo.data?.last_error ?? "No execution error"}`} /></div>
      <div className="text-xs text-[var(--muted)]">Trailing server protection: {demo.data?.trailing?.managed?.filter((p: any) => p.protected).length ?? 0} acknowledged / {demo.data?.trailing?.managed?.length ?? 0} monitored</div>
    </div></Card>
  </div>;
}
