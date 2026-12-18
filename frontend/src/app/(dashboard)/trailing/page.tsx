"use client";

import { useQuery } from "@tanstack/react-query";
import { Activity, ShieldCheck, Timer } from "lucide-react";
import { api } from "@/lib/api";
import { Card, CardHeader, PageHeader, StatCard } from "@/components/ui";

export default function TrailingPage() {
  const policy = useQuery({ queryKey: ["trailing-policy"], queryFn: () => api.get("/execution/trailing-policy").then(r => r.data) });
  const mt5 = useQuery({ queryKey: ["mt5-status"], queryFn: () => api.get("/execution/mt5/status").then(r => r.data), refetchInterval: 15000 });
  const p = policy.data;
  return <div className="p-6 max-w-6xl mx-auto space-y-5">
    <PageHeader title="Trailing Monitor" subtitle="Net foyda bo‘yicha server-side stop qoidasi va broker holati" />
    <div className="grid md:grid-cols-3 gap-4">
      <StatCard label="Faollashish" value={p ? `$${p.activation_net_usd.toFixed(2)}` : "—"} sub="Xarajatlardan keyingi foyda" icon={<Timer className="w-4 h-4" />} />
      <StatCard label="Trailing masofa" value={p ? `$${p.distance_usd.toFixed(2)}` : "—"} sub="Pozitsiya foydasidan hisoblanadi" icon={<Activity className="w-4 h-4" />} />
      <StatCard label="MT5" value={mt5.data?.connected ? "Ulangan · read-only" : "Ulanmagan"} sub="SL o‘zgarishi hozir bajarilmaydi" icon={<ShieldCheck className="w-4 h-4" />} />
    </div>
    <Card><div className="p-5 space-y-3">
      <CardHeader title="Trailing holati" />
      <p className="text-sm text-[var(--text-muted)]">{p?.server_side_stop_required ? "Server-side SL talab qilinadi." : ""} Har bir SL yangilanishi broker javobi bilan tasdiqlanishi kerak.</p>
      <div className="rounded-lg p-4 text-sm" style={{ background: "rgba(245,166,35,0.08)", color: "var(--gold)" }}>
        {p?.execution_enabled ? "Trailing engine faol" : "Execution adapter o‘rnatilmagan. Trailing hisoblash qoidasi tayyor, MT5 pozitsiyasiga o‘zgartirish yuborilmaydi."}
      </div>
      <p className="text-xs text-[var(--text-faint)]">Yakuniy P/L MT5 deal history’dan olinishi kerak. Joriy rejim: {mt5.data?.execution_enabled ? "enabled" : "execution disabled"}.</p>
    </div></Card>
  </div>;
}
