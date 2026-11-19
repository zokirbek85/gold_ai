"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Area, AreaChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { Activity, Eye, Gauge, LineChart as LineIcon, ListChecks, Target } from "lucide-react";
import { api } from "@/lib/api";
import { Card, CardHeader, EmptyState, PageHeader, SignalBadge, StatCard } from "@/components/ui";
import { Callout, Tabs, fmt } from "@/components/guide/Basics";

// ── types (backend/services/signal_outcomes.py) ─────────────────────────────
interface Summary {
  trades: number; win_rate?: number; expectancy_r?: number; ci95_r?: [number, number] | null;
  total_r?: number; profit_factor?: number | null; avg_win_r?: number | null; avg_loss_r?: number | null;
  max_drawdown_r?: number; max_consecutive_losses?: number; avg_mfe_r?: number | null;
  tp1_hit_rate?: number | null; reliable?: boolean;
}
interface Perf {
  signals: number; outcomes: Record<string, number>; fill_rate: number; overall: Summary;
  by_timeframe: Record<string, Summary>; by_side: Record<string, Summary>; by_session: Record<string, Summary>;
  by_month: Record<string, Summary>; by_resolution: Record<string, Summary>;
  confidence_calibration: { bucket: string; trades: number; win_rate?: number; expectancy_r?: number }[];
  equity_curve: { time: string; cum_r: number; r: number; id: number; timeframe: string; side: string }[];
  notes: string[]; decisions?: number; last_decision?: string | null;
}
interface Sig {
  id: number; timeframe: string; signal_type: string; entry: number | null; stop_loss: number | null;
  take_profit: number | null; confidence: number | null; created_at: string; status: string | null;
  outcome: string | null; outcome_r: number | null; mfe_r: number | null; exit_price: number | null;
  exit_time: string | null; resolution_tf: string | null;
}

const TF: Record<string, string> = { "1": "M1", "5": "M5", "15": "M15", "30": "M30", "60": "H1", "240": "H4", "1440": "D1" };
const SESSION: Record<string, string> = {
  asia: "Osiyo (00–07 UTC)", london: "London (07–12)", london_ny_overlap: "London+NY (12–16)",
  new_york: "Nyu-York (16–21)", rollover: "Rollover (21–24)",
};
const OUTCOME: Record<string, [string, string]> = {
  TP: ["TP ishladi", "var(--green)"], SL: ["SL ishladi", "var(--red)"], SL_GAP: ["SL (gap)", "var(--red)"],
  SL_AMBIGUOUS: ["SL (bir shamda ikkalasi)", "var(--red)"], TIME: ["Vaqt bo‘yicha", "var(--text-muted)"],
  EXPIRED: ["Kirilmadi — muddat", "var(--text-faint)"], ENTRY_ZONE_MISSED: ["Kirilmadi — zona", "var(--text-faint)"],
  OPENED_BEYOND_LEVELS: ["Kirilmadi — SL/TP dan o‘tdi", "var(--text-faint)"], NO_DATA: ["Ma’lumot yo‘q", "var(--text-faint)"],
  INVALID: ["Noto‘g‘ri darajalar", "var(--text-faint)"], PENDING: ["Kutilmoqda", "var(--blue)"],
};

const utc = (s?: string | null) => (s ? new Date(s.endsWith("Z") || s.includes("+") ? s : s + "Z") : null);
const when = (s?: string | null) => {
  const d = utc(s);
  return d ? d.toLocaleString("uz-UZ", { day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";
};
const signed = (v: number | null | undefined, d = 2, suffix = "") =>
  v === null || v === undefined ? "—" : `${v > 0 ? "+" : ""}${fmt(v, d)}${suffix}`;
const tone = (v: number | null | undefined) =>
  v === null || v === undefined || v === 0 ? "var(--text)" : v > 0 ? "var(--green)" : "var(--red)";

type Range = "all" | "90" | "30";

const STATUS: Record<string, [string, string]> = {
  paper: ["Paper (avtomatik tasdiqlangan)", "var(--green)"],
  shadow: ["Shadow (kuzatuv)", "var(--text-muted)"],
  demoted: ["Chiqarilgan", "var(--red)"],
};
const SYM_DIGITS = (sym: string) => (sym.endsWith("JPY") ? 3 : sym === "XAUUSD" ? 2 : 5);

interface Stream {
  id: number; strategy: string; symbol: string; timeframe: string; status: string; status_since: string | null;
  status_reason: string | null; signals: number; open: number; forward: Summary; history?: Summary; threshold_r: number; progress: string;
  lab: { control_p90_r: number | null; test_expectancy_r: number | null; passed: string | null }; last_bar: string | null;
}
interface Streams {
  criteria: Record<string, string | number>;
  streams: Stream[];
  paper_portfolio: { trades: number; return_pct: number; risk_pct_per_trade: number };
  recent: { id: number; strategy: string; symbol: string; side: string; mode: string | null; bar_close: string;
            entry: number; stop_loss: number; take_profit: number; status: string; outcome: string | null; r: number | null }[];
}
interface Downtime { periods: { start: string; end: string; minutes: number; market_minutes: number; missed_h4_decisions: number }[];
  total_market_minutes: number; total_missed_h4_decisions: number }
interface Research { status?: string; note?: string; created_at?: string; error?: string | null;
  summary?: { pairs: Record<string, { test_trades: number; test_expectancy_r: number | null; passed: boolean; failed: string[] }> } }

function SystemCard({ v2 }: { v2?: Perf }) {
  const dt = useQuery<Downtime>({ queryKey: ["downtime"], queryFn: () => api.get("/system/downtime", { params: { days: 30 } }).then(r => r.data), refetchInterval: 300_000 });
  const rs = useQuery<Research>({ queryKey: ["research"], queryFn: () => api.get("/research/latest").then(r => r.data), refetchInterval: 600_000 });
  const st = useQuery<Streams>({ queryKey: ["streams"], queryFn: () => api.get("/shadow/streams").then(r => r.data), refetchInterval: 300_000 });
  const lastAge = v2?.last_decision ? (Date.now() - (utc(v2.last_decision)?.getTime() ?? 0)) / 3_600_000 : null;
  const counts = (st.data?.streams ?? []).reduce<Record<string, number>>((a, x) => ({ ...a, [x.status]: (a[x.status] ?? 0) + 1 }), {});
  const passed = Object.entries(rs.data?.summary?.pairs ?? {}).filter(([, v]) => v.passed).map(([k]) => k);
  return (
    <Card>
      <div className="p-4 space-y-3">
        <CardHeader icon={<Activity className="w-4 h-4" />} title="Avtomatik tizim: kuzatish → sinash → qaror → o‘rganish" />
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3 text-sm">
          <div className="rounded-lg p-3" style={{ background: "var(--surface-2)" }}>
            <p className="text-xs" style={{ color: "var(--text-faint)" }}>1. Kuzatish (champion, H4)</p>
            <p className="font-mono">{v2?.decisions ?? "—"} ta qaror</p>
            <p className="text-xs" style={{ color: lastAge !== null && lastAge > 5 ? "var(--red)" : "var(--text-muted)" }}>
              Oxirgisi: {when(v2?.last_decision)}{lastAge !== null && lastAge > 5 ? " — kechikkan!" : ""}</p>
          </div>
          <div className="rounded-lg p-3" style={{ background: "var(--surface-2)" }}>
            <p className="text-xs" style={{ color: "var(--text-faint)" }}>2. Sinash (forward oqimlar)</p>
            <p className="font-mono">{st.data?.streams.length ?? "—"} oqim · {st.data?.streams.reduce((a, x) => a + x.signals, 0) ?? 0} signal</p>
            <p className="text-xs" style={{ color: "var(--text-muted)" }}>Har soat, uyqudan keyin o‘tkazib yuborilgan shamlar ham</p>
          </div>
          <div className="rounded-lg p-3" style={{ background: "var(--surface-2)" }}>
            <p className="text-xs" style={{ color: "var(--text-faint)" }}>3. Qaror (avtomatik)</p>
            <p className="font-mono"><span style={{ color: "var(--green)" }}>{counts.paper ?? 0} paper</span> · {counts.shadow ?? 0} shadow · <span style={{ color: "var(--red)" }}>{counts.demoted ?? 0} chiqarilgan</span></p>
            <p className="text-xs" style={{ color: "var(--text-muted)" }}>Paper portfel: {signed(st.data?.paper_portfolio.return_pct, 2, "%")} ({st.data?.paper_portfolio.trades ?? 0} savdo)</p>
          </div>
          <div className="rounded-lg p-3" style={{ background: "var(--surface-2)" }}>
            <p className="text-xs" style={{ color: "var(--text-faint)" }}>4. O‘rganish (haftalik laboratoriya)</p>
            <p className="font-mono">{rs.data?.created_at ? when(rs.data.created_at) : "hali ishlamagan"}</p>
            <p className="text-xs" style={{ color: "var(--text-muted)" }}>{rs.data?.status === "failed" ? `Xato: ${rs.data.error}` : rs.data?.summary ? `Mezondan o‘tgan: ${passed.length ? passed.join(", ") : "yo‘q"}` : "Yakshanba 02:00 UTC"}</p>
          </div>
        </div>
        {(dt.data?.periods.length ?? 0) > 0 && (
          <Callout tone={dt.data!.total_market_minutes > 120 ? "warn" : "info"} title={`So‘nggi 30 kunda tizim ${dt.data!.periods.length} marta ishlamagan`}>
            Bozor ochiq paytda jami {Math.round(dt.data!.total_market_minutes / 60)} soat · o‘tkazib yuborilgan champion H4 qarorlari: {dt.data!.total_missed_h4_decisions}.
            Forward oqimlar bu shamlarni keyin qayta hisoblaydi; champion qarorlari tiklanmaydi.
            <span className="block text-xs mt-1" style={{ color: "var(--text-muted)" }}>
              {dt.data!.periods.slice(0, 5).map(x => `${when(x.start)} → ${when(x.end)} (${Math.round(x.minutes / 60)} soat)`).join(" · ")}
            </span>
          </Callout>
        )}
      </div>
    </Card>
  );
}

function StreamsCard() {
  const q = useQuery<Streams>({ queryKey: ["streams"], queryFn: () => api.get("/shadow/streams").then(r => r.data), refetchInterval: 300_000 });
  const d = q.data;
  return (
    <Card>
      <div className="p-4 space-y-3">
        <CardHeader icon={<Eye className="w-4 h-4" />} title="Strategiya oqimlari (strategiya × instrument)" />
        <p className="text-xs" style={{ color: "var(--text-muted)" }}>
          Har bir oqim backtest qoidalari bilan forward (kelajakdagi) ma’lumotda o‘lchanadi. Oqim <b>avtomatik paper’ga o‘tadi</b>, agar:
          ≥{d?.criteria.min_trades ?? 30} forward savdo, 95% oraliq pastki chegarasi &gt; 0 va natija laboratoriyadagi tasodifiy nazoratdan yaxshi bo‘lsa.
          Paper’dan keyin natija yomonlashsa — avtomatik chiqariladi. Real pulga o‘tish hech qachon avtomatik emas.
        </p>
        {!d ? <p className="text-sm" style={{ color: "var(--text-faint)" }}>Yuklanmoqda…</p> : (
          <div className="overflow-x-auto">
            <table className="data-table w-full text-sm">
              <thead><tr>
                <th className="text-left">Instrument</th><th className="text-left">Strategiya</th><th className="text-left">Holat</th>
                <th className="text-right">Real vaqt</th><th className="text-right">O‘rtacha R</th><th className="text-right">95% oraliq</th>
                <th className="text-right">Chegara</th><th className="text-right">Tarix (2020→)</th><th className="text-right">Lab test</th><th className="text-right">Ochiq</th>
              </tr></thead>
              <tbody>
                {d.streams.map(x => (
                  <tr key={x.id} title={x.status_reason ?? ""}>
                    <td className="text-xs font-mono">{x.symbol}</td>
                    <td className="text-xs">{x.strategy} <span style={{ color: "var(--text-faint)" }}>{x.timeframe === "240" ? "H4" : "H1"}</span></td>
                    <td className="text-xs whitespace-nowrap" style={{ color: STATUS[x.status]?.[1] }}>{STATUS[x.status]?.[0] ?? x.status}</td>
                    <td className="text-right font-mono text-xs">{x.progress}</td>
                    <td className="text-right font-mono text-xs" style={{ color: tone(x.forward.expectancy_r) }}>{signed(x.forward.expectancy_r, 2, "R")}</td>
                    <td className="text-right font-mono text-xs">{x.forward.ci95_r ? `${fmt(x.forward.ci95_r[0], 2)}…${fmt(x.forward.ci95_r[1], 2)}` : "—"}</td>
                    <td className="text-right font-mono text-xs">&gt;{fmt(x.threshold_r, 2)}R</td>
                    <td className="text-right font-mono text-xs" style={{ color: tone(x.history?.expectancy_r) }}>{x.history?.trades ? `${signed(x.history.expectancy_r, 2, "R")} · ${x.history.trades}` : "—"}</td>
                    <td className="text-right font-mono text-xs" style={{ color: tone(x.lab.test_expectancy_r) }}>{signed(x.lab.test_expectancy_r, 2, "R")}</td>
                    <td className="text-right font-mono text-xs">{x.open}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {!!d?.recent.length && (
          <details>
            <summary className="text-xs cursor-pointer" style={{ color: "var(--text-muted)" }}>So‘nggi forward signallar ({d.recent.length})</summary>
            <div className="overflow-x-auto mt-2">
              <table className="data-table w-full text-sm">
                <thead><tr><th className="text-left">Sham yopilishi</th><th className="text-left">Oqim</th><th className="text-left">Yo‘nalish</th>
                  <th className="text-right">Kirish</th><th className="text-right">SL</th><th className="text-right">TP</th><th className="text-left">Natija</th><th className="text-right">R</th></tr></thead>
                <tbody>
                  {d.recent.map(t => {
                    const oc = t.status === "open" ? ["Ochiq", "var(--blue)"] : (OUTCOME[t.outcome ?? ""] ?? [t.outcome ?? "—", "var(--text-muted)"]);
                    const dg = SYM_DIGITS(t.symbol);
                    return (
                      <tr key={t.id}>
                        <td className="text-xs whitespace-nowrap">{when(t.bar_close)}</td>
                        <td className="text-xs">{t.symbol} · {t.strategy}{t.mode === "paper" ? " 📗" : ""}</td>
                        <td><SignalBadge type={t.side} /></td>
                        <td className="text-right font-mono text-xs">{fmt(t.entry, dg)}</td>
                        <td className="text-right font-mono text-xs" style={{ color: "var(--red)" }}>{fmt(t.stop_loss, dg)}</td>
                        <td className="text-right font-mono text-xs" style={{ color: "var(--green)" }}>{fmt(t.take_profit, dg)}</td>
                        <td className="text-xs" style={{ color: oc[1] }}>{oc[0]}</td>
                        <td className="text-right font-mono text-xs" style={{ color: tone(t.r) }}>{signed(t.r, 2, "R")}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </details>
        )}
      </div>
    </Card>
  );
}

function GroupTable({ title, data, label }: { title: string; data: Record<string, Summary>; label: (k: string) => string }) {
  const rows = Object.entries(data ?? {});
  return (
    <Card>
      <div className="p-4">
        <CardHeader icon={<ListChecks className="w-4 h-4" />} title={title} />
        {rows.length === 0 ? <p className="text-sm" style={{ color: "var(--text-faint)" }}>Ma’lumot yo‘q</p> : (
          <div className="overflow-x-auto">
            <table className="data-table w-full text-sm">
              <thead><tr>
                <th className="text-left">Guruh</th><th className="text-right">Savdo</th><th className="text-right">Win</th>
                <th className="text-right">O‘rtacha R</th><th className="text-right">Jami R</th><th className="text-right">PF</th>
              </tr></thead>
              <tbody>
                {rows.map(([k, s]) => (
                  <tr key={k}>
                    <td className="text-xs">{label(k)}</td>
                    <td className="text-right font-mono text-xs">{s.trades}</td>
                    <td className="text-right font-mono text-xs">{s.win_rate !== undefined ? `${fmt(s.win_rate, 0)}%` : "—"}</td>
                    <td className="text-right font-mono text-xs" style={{ color: tone(s.expectancy_r) }}>{signed(s.expectancy_r, 2, "R")}</td>
                    <td className="text-right font-mono text-xs" style={{ color: tone(s.total_r) }}>{signed(s.total_r, 1, "R")}</td>
                    <td className="text-right font-mono text-xs">{s.profit_factor ? fmt(s.profit_factor, 2) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Card>
  );
}

interface StreamPerf {
  strategy: string; symbol: string; status: string | null; forward_since: string | null; signals: number;
  outcomes: Record<string, number>; overall: Summary; history: Summary; forward: Summary;
  by_period: Record<string, Summary>; by_side: Record<string, Summary>; by_session: Record<string, Summary>;
  by_year: Record<string, Summary>; by_d1_trend: Record<string, Summary>;
  equity_curve: { time: string; cum_r: number; r: number; id: number; side: string; period: string }[];
  notes: string[];
  trades: { id: number; side: string; bar_close: string; entry: number; stop_loss: number; take_profit: number;
            status: string; outcome: string | null; r: number | null; mfe_r: number | null; mode: string | null; period: string }[];
}

const PERIOD: Record<string, [string, string]> = {
  train: ["Tarix · train (2020–23)", "var(--text-muted)"],
  test: ["Tarix · test (2024→)", "var(--blue)"],
  forward: ["Real vaqt (forward)", "var(--gold)"],
};

function StreamDetail() {
  const list = useQuery<Streams>({ queryKey: ["streams"], queryFn: () => api.get("/shadow/streams").then(r => r.data), refetchInterval: 300_000 });
  const [key, setKey] = useState("trend_pullback|XAUUSD");
  const [strategy, symbol] = key.split("|");
  const q = useQuery<StreamPerf>({
    queryKey: ["stream-perf", key],
    queryFn: () => api.get("/shadow/stream-performance", { params: { strategy, symbol } }).then(r => r.data),
    refetchInterval: 300_000,
  });
  const d = q.data;
  const h = d?.history, f = d?.forward;
  const curve = [{ i: 0, cum_r: 0, label: "Boshlanish", r: null as number | null, period: "train" },
    ...(d?.equity_curve ?? []).map((c, k) => ({ i: k + 1, cum_r: c.cum_r, r: c.r, period: c.period,
      label: `${when(c.time)} · ${c.side} · ${PERIOD[c.period]?.[0] ?? c.period}` }))];
  const firstOf = (per: string) => curve.find(c => c.period === per)?.i;
  const dg = SYM_DIGITS(symbol);
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <label className="text-sm" style={{ color: "var(--text-muted)" }}>Oqim:</label>
        <select value={key} onChange={e => setKey(e.target.value)}
                className="rounded-md px-3 py-1.5 text-sm" style={{ background: "var(--surface-2)", color: "var(--text)", border: "1px solid var(--border-2)" }}>
          {(list.data?.streams ?? [{ strategy: "trend_pullback", symbol: "XAUUSD", timeframe: "240", status: "shadow" } as Stream]).map(x => (
            <option key={`${x.strategy}|${x.symbol}`} value={`${x.strategy}|${x.symbol}`}>
              {x.symbol} · {x.strategy} ({x.timeframe === "240" ? "H4" : "H1"}){x.status === "paper" ? " — PAPER" : ""}
            </option>
          ))}
        </select>
        {d?.status && <span className="text-xs" style={{ color: STATUS[d.status]?.[1] }}>{STATUS[d.status]?.[0]}</span>}
      </div>

      <Callout tone="info" title="Tarix va real vaqt">
        <b>Tarix</b> — strategiya 2020 yildan beri saqlangan shamlarda backtest qoidalari bilan qayta o‘ynatildi: tizim o‘tmishdan o‘rganishi va siz uni ko‘rishingiz uchun.
        Strategiyalar shu ma’lumotda ishlab chiqilgani uchun tarix natijasi <b>avtomatik qarorda hisobga olinmaydi</b>.
        <b> Real vaqt (forward)</b> — kuzatuv boshlangandan keyingi yangi shamlar ({when(d?.forward_since)} dan); paper’ga o‘tish faqat shu bo‘yicha.
      </Callout>

      {q.isLoading ? <p className="text-sm" style={{ color: "var(--text-faint)" }}>Yuklanmoqda…</p> : !d?.signals ? (
        <EmptyState title="Bu oqim uchun hali natija yo‘q" description="Tarix qayta o‘ynatilishi tizim ishga tushgandan bir necha daqiqa keyin tugaydi." />
      ) : (
        <>
          <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
            <StatCard label="Tarix: savdolar" value={h?.trades ?? 0} sub={h?.win_rate !== undefined ? `Win ${fmt(h.win_rate, 0)}%` : undefined} />
            <StatCard label="Tarix: o‘rtacha" value={signed(h?.expectancy_r, 2, "R")}
                      color={h?.expectancy_r === undefined ? undefined : h.expectancy_r > 0 ? "text-[var(--green)]" : "text-[var(--red)]"}
                      sub={h?.ci95_r ? `95%: ${fmt(h.ci95_r[0], 2)} … ${fmt(h.ci95_r[1], 2)}R` : undefined} />
            <StatCard label="Tarix: jami" value={signed(h?.total_r, 1, "R")} sub={h?.profit_factor ? `PF ${fmt(h.profit_factor, 2)}` : undefined} />
            <StatCard label="Tarix: maks. pasayish" value={h?.max_drawdown_r !== undefined ? `${fmt(h.max_drawdown_r, 1)}R` : "—"}
                      sub={h?.max_consecutive_losses !== undefined ? `Ketma-ket zarar: ${h.max_consecutive_losses}` : undefined} />
            <StatCard label="Real vaqt: savdolar" value={`${f?.trades ?? 0}/30`} sub="Paper’ga o‘tish uchun" />
            <StatCard label="Real vaqt: o‘rtacha" value={signed(f?.expectancy_r, 2, "R")}
                      color={f?.expectancy_r === undefined ? undefined : f.expectancy_r > 0 ? "text-[var(--green)]" : "text-[var(--red)]"}
                      sub={f?.ci95_r ? `95%: ${fmt(f.ci95_r[0], 2)} … ${fmt(f.ci95_r[1], 2)}R` : "Hali kam"} />
          </div>

          <Card>
            <div className="p-4">
              <CardHeader icon={<LineIcon className="w-4 h-4" />} title="Jamlangan natija (R): tarix → real vaqt" />
              {curve.length < 3 ? <EmptyState title="Grafik uchun kamida 2 ta savdo kerak" /> : (
                <div className="h-72" role="img" aria-label="Jamlangan R grafigi">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={curve} margin={{ top: 16, right: 16, bottom: 0, left: 8 }}>
                      <defs>
                        <linearGradient id="scumr" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="0%" stopColor="var(--gold)" stopOpacity={0.25} />
                          <stop offset="100%" stopColor="var(--gold)" stopOpacity={0} />
                        </linearGradient>
                      </defs>
                      <CartesianGrid stroke="var(--border)" strokeDasharray="2 4" vertical={false} />
                      <XAxis dataKey="i" tick={{ fill: "var(--text-faint)", fontSize: 11 }} axisLine={false} tickLine={false} />
                      <YAxis tick={{ fill: "var(--text-faint)", fontSize: 11 }} axisLine={false} tickLine={false} tickFormatter={(v: number) => `${v}R`} width={48} />
                      <ReferenceLine y={0} stroke="var(--text-faint)" strokeDasharray="4 4" />
                      {firstOf("test") !== undefined && <ReferenceLine x={firstOf("test")} stroke="var(--blue)" strokeDasharray="3 3"
                        label={{ value: "test →", fill: "var(--blue)", fontSize: 10, position: "insideTopLeft" }} />}
                      {firstOf("forward") !== undefined && <ReferenceLine x={firstOf("forward")} stroke="var(--gold)"
                        label={{ value: "real vaqt →", fill: "var(--gold)", fontSize: 10, position: "insideTopLeft" }} />}
                      <Tooltip cursor={{ stroke: "var(--border-2)" }}
                               contentStyle={{ background: "var(--surface-2)", border: "1px solid var(--border-2)", borderRadius: 8, fontSize: 12 }}
                               labelStyle={{ color: "var(--text-muted)" }} itemStyle={{ color: "var(--text)" }}
                               labelFormatter={(i: number) => curve[i]?.label ?? ""}
                               formatter={(v: number, _n: string, pl: { payload?: { r: number | null } }) =>
                                 [`${signed(v, 2, "R")}${pl?.payload?.r != null ? ` (bu savdo ${signed(pl.payload.r, 2, "R")})` : ""}`, "Jami"]} />
                      <Area type="monotone" dataKey="cum_r" stroke="var(--gold)" strokeWidth={2} fill="url(#scumr)" dot={false} isAnimationActive={false} />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              )}
            </div>
          </Card>

          <div className="grid lg:grid-cols-2 gap-5">
            <GroupTable title="Davr bo‘yicha (tarix train / test / real vaqt)" data={d.by_period} label={k => PERIOD[k]?.[0] ?? k} />
            <GroupTable title="Yil bo‘yicha" data={d.by_year} label={k => k} />
            <GroupTable title="D1 trend bo‘yicha (signal paytida)" data={d.by_d1_trend} label={k => k} />
            <GroupTable title="Yo‘nalish bo‘yicha" data={d.by_side} label={k => k} />
            <GroupTable title="Sessiya bo‘yicha (UTC)" data={d.by_session} label={k => SESSION[k] ?? k} />
          </div>

          <Card>
            <div className="p-4">
              <CardHeader icon={<Target className="w-4 h-4" />} title={`Savdolar (oxirgi ${d.trades.length})`} />
              <div className="overflow-x-auto max-h-[480px]">
                <table className="data-table w-full text-sm">
                  <thead><tr>
                    <th className="text-left">Sham yopilishi</th><th className="text-left">Manba</th><th className="text-left">Yo‘nalish</th>
                    <th className="text-right">Kirish</th><th className="text-right">SL</th><th className="text-right">TP</th>
                    <th className="text-left">Natija</th><th className="text-right">R</th><th className="text-right">MFE</th>
                  </tr></thead>
                  <tbody>
                    {d.trades.map(t => {
                      const oc = t.status === "open" ? ["Ochiq", "var(--blue)"] : (OUTCOME[t.outcome ?? ""] ?? [t.outcome ?? "—", "var(--text-muted)"]);
                      return (
                        <tr key={t.id}>
                          <td className="text-xs whitespace-nowrap">{when(t.bar_close)}</td>
                          <td className="text-xs whitespace-nowrap" style={{ color: PERIOD[t.period]?.[1] }}>{t.mode === "paper" ? "📗 Paper" : PERIOD[t.period]?.[0] ?? t.period}</td>
                          <td><SignalBadge type={t.side} /></td>
                          <td className="text-right font-mono text-xs">{fmt(t.entry, dg)}</td>
                          <td className="text-right font-mono text-xs" style={{ color: "var(--red)" }}>{fmt(t.stop_loss, dg)}</td>
                          <td className="text-right font-mono text-xs" style={{ color: "var(--green)" }}>{fmt(t.take_profit, dg)}</td>
                          <td className="text-xs whitespace-nowrap" style={{ color: oc[1] }}>{oc[0]}</td>
                          <td className="text-right font-mono text-xs" style={{ color: tone(t.r) }}>{signed(t.r, 2, "R")}</td>
                          <td className="text-right font-mono text-xs">{t.mfe_r != null ? `${fmt(t.mfe_r, 2)}R` : "—"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          </Card>
        </>
      )}
    </div>
  );
}

export default function PerformancePage() {
  const [range, setRange] = useState<Range>("all");
  const [engine, setEngine] = useState<"v2" | "legacy">("v2");   // v2 = strategy streams view
  const days = range === "all" ? undefined : Number(range);
  const perf = useQuery<Perf>({
    queryKey: ["signal-perf", range],
    queryFn: () => api.get("/signals/performance", { params: { symbol: "XAUUSD", engine: "legacy", ...(days && { days }) } }).then(r => r.data),
    enabled: engine === "legacy",
    refetchInterval: 120_000,
  });
  const v2 = useQuery<Perf>({
    queryKey: ["signal-perf-v2-status"],
    queryFn: () => api.get("/signals/performance", { params: { symbol: "XAUUSD", engine: "v2" } }).then(r => r.data),
    refetchInterval: 120_000,
  });
  const sigs = useQuery<Sig[]>({
    queryKey: ["signal-list-outcomes"],
    queryFn: () => api.get("/signals", { params: { symbol: "XAUUSD", limit: 200, engine: "legacy" } }).then(r => r.data),
    enabled: engine === "legacy",
    refetchInterval: 120_000,
  });

  const p = perf.data;
  const o = p?.overall;
  const trades = (sigs.data ?? []).filter(s => s.signal_type === "BUY" || s.signal_type === "SELL");
  const curve = [{ i: 0, cum_r: 0, label: "Boshlanish", r: null as number | null },
    ...(p?.equity_curve ?? []).map((c, k) => ({ i: k + 1, cum_r: c.cum_r, label: `${when(c.time)} · ${TF[c.timeframe] ?? c.timeframe} ${c.side}`, r: c.r }))];

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-5">
      <PageHeader title="Signal natijalari"
                  subtitle="Har bir signal keyin nima bo‘lgani: TP, SL yoki kirilmadi — spread va slippage hisobga olingan holda. Tarixdan o‘rganadi, real vaqtda davom etadi." />

      <SystemCard v2={v2.data} />
      <StreamsCard />

      <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
        <h2 className="text-lg font-semibold">Natijalar</h2>
        <Tabs value={engine} onChange={setEngine} options={[
          { value: "v2", label: "Strategiyalar (tarix + real vaqt)" }, { value: "legacy", label: "Eski engine (iyun–okt)" },
        ]} />
      </div>
      {engine === "v2" ? <StreamDetail /> : (<>
      <Callout tone="warn" title="Bu eski engine natijalari">
        Iyun–oktabrdagi eski (legacy) engine signallari. U endi ishlatilmaydi — bu yerda faqat tarix sifatida.
      </Callout>
      <div className="flex justify-end">
        <Tabs value={range} onChange={setRange} options={[
          { value: "all", label: "Hammasi" }, { value: "90", label: "90 kun" }, { value: "30", label: "30 kun" },
        ]} />
      </div>

      <Callout tone="info" title="Qanday hisoblanadi?">
        Signal saqlangandan keyingi birinchi shamdan boshlab narx yo‘li M5 (yo‘q bo‘lsa H1) shamlarda yuriladi — paper trading va backtest bilan bir xil qoidalar.
        Bir shamda SL ham, TP ham tegsa — SL deb olinadi (ehtiyotkor baho). <b>R</b> — riskka nisbatan natija: −1R = to‘liq SL, +2R = riskning ikki baravari foyda.
      </Callout>

      {p?.notes?.map(n => <Callout key={n} tone="warn">{n}</Callout>)}

      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
        <StatCard label="Bajarilgan signallar" value={o?.trades ?? null}
                  sub={p ? `${p.signals} signaldan · kirish ${fmt(p.fill_rate, 0)}%` : undefined} />
        <StatCard label="Yutgan" value={o?.win_rate !== undefined ? `${fmt(o.win_rate, 1)}%` : "—"}
                  sub={o?.tp1_hit_rate != null ? `TP1 ga yetgan: ${fmt(o.tp1_hit_rate, 0)}%` : "Win rate"} />
        <StatCard label="O‘rtacha natija" value={o?.expectancy_r !== undefined ? signed(o.expectancy_r, 2, "R") : "—"}
                  color={o?.expectancy_r === undefined ? undefined : o.expectancy_r > 0 ? "text-[var(--green)]" : "text-[var(--red)]"}
                  sub={o?.ci95_r ? `95% oraliq: ${fmt(o.ci95_r[0], 2)} … ${fmt(o.ci95_r[1], 2)}R` : "1 savdoga"} />
        <StatCard label="Jami" value={o?.total_r !== undefined ? signed(o.total_r, 1, "R") : "—"}
                  sub={o?.profit_factor ? `Profit factor ${fmt(o.profit_factor, 2)}` : undefined} />
        <StatCard label="Maks. pasayish" value={o?.max_drawdown_r !== undefined ? `${fmt(o.max_drawdown_r, 1)}R` : "—"}
                  sub={o?.max_consecutive_losses !== undefined ? `Ketma-ket zarar: ${o.max_consecutive_losses}` : undefined} />
        <StatCard label="O‘rtacha MFE" value={o?.avg_mfe_r != null ? `${fmt(o.avg_mfe_r, 2)}R` : "—"}
                  sub="Savdo davomida eng yaxshi nuqta" />
      </div>

      <Card>
        <div className="p-4">
          <CardHeader icon={<LineIcon className="w-4 h-4" />} title="Jamlangan natija (R)" />
          {curve.length < 3 ? (
            <EmptyState title="Grafik uchun kamida 2 ta bajarilgan signal kerak" description="Signallar natijasi har 30 daqiqada avtomatik aniqlanadi." />
          ) : (
            <div className="h-64" role="img" aria-label="Jamlangan R grafigi">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={curve} margin={{ top: 8, right: 16, bottom: 0, left: 8 }}>
                  <defs>
                    <linearGradient id="cumr" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="var(--gold)" stopOpacity={0.25} />
                      <stop offset="100%" stopColor="var(--gold)" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid stroke="var(--border)" strokeDasharray="2 4" vertical={false} />
                  <XAxis dataKey="i" tick={{ fill: "var(--text-faint)", fontSize: 11 }} axisLine={false} tickLine={false} />
                  <YAxis tick={{ fill: "var(--text-faint)", fontSize: 11 }} axisLine={false} tickLine={false}
                         tickFormatter={(v: number) => `${v}R`} width={48} />
                  <ReferenceLine y={0} stroke="var(--text-faint)" strokeDasharray="4 4" />
                  <Tooltip cursor={{ stroke: "var(--border-2)" }}
                           contentStyle={{ background: "var(--surface-2)", border: "1px solid var(--border-2)", borderRadius: 8, fontSize: 12 }}
                           labelStyle={{ color: "var(--text-muted)" }} itemStyle={{ color: "var(--text)" }}
                           labelFormatter={(i: number) => curve[i]?.label ?? ""}
                           formatter={(v: number, _n: string, pl: { payload?: { r: number | null } }) =>
                             [`${signed(v, 2, "R")}${pl?.payload?.r != null ? ` (bu savdo ${signed(pl.payload.r, 2, "R")})` : ""}`, "Jami"]} />
                  <Area type="monotone" dataKey="cum_r" stroke="var(--gold)" strokeWidth={2} fill="url(#cumr)"
                        dot={{ r: 3, fill: "var(--gold)", stroke: "var(--surface)", strokeWidth: 2 }} isAnimationActive={false} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </Card>

      <Card>
        <div className="p-4">
          <CardHeader icon={<Gauge className="w-4 h-4" />} title="Confidence (ishonch) haqiqatga mosmi?" />
          <p className="text-xs mb-3" style={{ color: "var(--text-muted)" }}>
            To‘g‘ri kalibrlangan tizimda ishonch oshgani sari win rate ham oshishi kerak. Agar yuqori ishonchli signallar yomonroq bo‘lsa — confidence raqamiga tayanmang.
          </p>
          {!p?.confidence_calibration?.length ? <p className="text-sm" style={{ color: "var(--text-faint)" }}>Ma’lumot yo‘q</p> : (
            <div className="space-y-2">
              {p.confidence_calibration.map(c => (
                <div key={c.bucket} className="grid grid-cols-[90px_1fr_120px] items-center gap-3 text-xs">
                  <span className="font-mono" style={{ color: "var(--text-muted)" }}>{c.bucket}%</span>
                  <div className="h-2 rounded-full" style={{ background: "var(--surface-2)" }}>
                    <div className="h-2 rounded-full" style={{ width: `${c.win_rate ?? 0}%`, background: (c.expectancy_r ?? 0) > 0 ? "var(--green)" : "var(--red)" }} />
                  </div>
                  <span className="font-mono text-right">{fmt(c.win_rate ?? 0, 0)}% · {signed(c.expectancy_r, 2, "R")} · n={c.trades}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </Card>

      <div className="grid lg:grid-cols-2 gap-5">
        <GroupTable title="Timeframe bo‘yicha" data={p?.by_timeframe ?? {}} label={k => TF[k] ?? k} />
        <GroupTable title="Yo‘nalish bo‘yicha" data={p?.by_side ?? {}} label={k => k} />
        <GroupTable title="Sessiya bo‘yicha (signal vaqti, UTC)" data={p?.by_session ?? {}} label={k => SESSION[k] ?? k} />
        <GroupTable title="Oy bo‘yicha" data={p?.by_month ?? {}} label={k => k} />
      </div>


      <Card>
        <div className="p-4">
          <CardHeader icon={<Target className="w-4 h-4" />} title="Signallar va natijalari"
                      action={p ? <span className="text-xs" style={{ color: "var(--text-faint)" }}>
                        {Object.entries(p.outcomes).map(([k, v]) => `${OUTCOME[k]?.[0] ?? k}: ${v}`).join(" · ")}
                      </span> : undefined} />
          {sigs.isLoading ? <p className="text-sm" style={{ color: "var(--text-faint)" }}>Yuklanmoqda…</p> : trades.length === 0 ? (
            <EmptyState title="BUY/SELL signal yo‘q" description="Signal chiqqanda va natijasi aniqlanganda shu yerda ko‘rinadi." />
          ) : (
            <div className="overflow-x-auto">
              <table className="data-table w-full text-sm">
                <thead><tr>
                  <th className="text-left">Vaqt</th><th className="text-left">TF</th><th className="text-left">Yo‘nalish</th>
                  <th className="text-right">Ishonch</th><th className="text-right">Kirish</th><th className="text-right">SL</th>
                  <th className="text-right">TP</th><th className="text-left">Natija</th><th className="text-right">R</th><th className="text-right">MFE</th>
                </tr></thead>
                <tbody>
                  {trades.map(s => {
                    const oc = OUTCOME[s.outcome ?? "PENDING"] ?? [s.outcome ?? "—", "var(--text-muted)"];
                    return (
                      <tr key={s.id}>
                        <td className="whitespace-nowrap text-xs">{when(s.created_at)}</td>
                        <td className="text-xs font-mono">{TF[s.timeframe] ?? s.timeframe}</td>
                        <td><SignalBadge type={s.signal_type} /></td>
                        <td className="text-right font-mono text-xs">{s.confidence != null ? `${fmt(s.confidence, 0)}%` : "—"}</td>
                        <td className="text-right font-mono text-xs">{fmt(s.entry)}</td>
                        <td className="text-right font-mono text-xs" style={{ color: "var(--red)" }}>{fmt(s.stop_loss)}</td>
                        <td className="text-right font-mono text-xs" style={{ color: "var(--green)" }}>{fmt(s.take_profit)}</td>
                        <td className="text-xs whitespace-nowrap" style={{ color: oc[1] }}>
                          {oc[0]}{s.resolution_tf === "60" && Number(s.timeframe) < 60 ? " ·H1" : ""}
                        </td>
                        <td className="text-right font-mono text-xs" style={{ color: tone(s.outcome_r) }}>{signed(s.outcome_r, 2, "R")}</td>
                        <td className="text-right font-mono text-xs">{s.mfe_r != null ? `${fmt(s.mfe_r, 2)}R` : "—"}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </Card>
      </>)}
    </div>
  );
}
