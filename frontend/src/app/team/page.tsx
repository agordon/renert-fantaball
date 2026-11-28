"use client";
import * as React from "react";
import Link from "next/link";
import { GripVertical, Plus, Sparkles, Trash2 } from "lucide-react";
import { useApp, useLeagueData } from "@/lib/league-context";
import { api } from "@/lib/api";
import { useAction } from "@/lib/use-action";
import type { Player } from "@/lib/types";
import { Avatar, Badge, Button, Card, ErrorBox, InjuryBadge, PageHeader, PosBadge, Select, DataBadge, Spinner } from "@/components/ui";
import { NeedLeague } from "@/components/shell";
import { PlayerProfile } from "@/components/player-modals";
import { cn, fmt } from "@/lib/utils";

 
export default function TeamPage() {
  return <NeedLeague><Inner /></NeedLeague>;
}

function canFill(slot: string, p: Player, slotPositions: Record<string, string[]>) {
  const injured = p.injury !== "HEALTHY";
  if (slot === "BN") return true;
  if (slot === "IR") return injured;
  if (injured) return false;
  if (slot === "UTIL") return true;
  return (slotPositions[slot] ?? []).some((x) => p.positions.split(",").includes(x));
}

/** Why `p` cannot go in `slot` (shown as a tooltip / message). */
function whyNot(slot: string, p: Player) {
  if (slot === "IR") return `${p.name} is healthy, so he can't go on injured reserve`;
  if (p.injury !== "HEALTHY") return `${p.name} is injured and can't start`;
  return `${p.name} (${p.positions.replace(",", "/")}) can't play ${slot}`;
}

/** Pure lineup move: put the player at `from` into `to`, swapping with whoever is there. */
function planMove(grid: (number | null)[], slots: string[], byId: Map<number, Player>, slotPos: Record<string, string[]>, from: number, to: number):
  { grid: (number | null)[] } | { error: string } {
  const mover = byId.get(grid[from]!);
  if (!mover || from === to) return { error: "" };
  if (!canFill(slots[to], mover, slotPos)) return { error: whyNot(slots[to], mover) };
  const next = [...grid];
  const occupant = next[to] ? byId.get(next[to]!) ?? null : null;
  if (occupant) {
    if (canFill(slots[from], occupant, slotPos)) next[from] = occupant.id;
    else {
      const free = next.findIndex((v, i) => v === null && slots[i] === "BN");
      if (free < 0) return { error: `${occupant.name} has nowhere to go: he can't play ${slots[from]} and your bench is full` };
      next[free] = occupant.id; next[from] = null;
    }
  } else next[from] = null;
  next[to] = mover.id;
  return { grid: next };
}

function Inner() {
  const { league, reload } = useApp();
  const [viewTeam, setViewTeam] = React.useState<number | null>(null);
  const { data: info } = useLeagueData<any>("");
  const { data, error, loading, reload: refresh, setData } = useLeagueData<any>(viewTeam ? `/team?team_id=${viewTeam}` : "/team", [viewTeam]);
  const [grid, setGrid] = React.useState<(number | null)[]>([]);
  const [sel, setSel] = React.useState<number | null>(null);        // click-to-move fallback (touch / keyboard)
  const [dragId, setDragId] = React.useState<number | null>(null);  // player being dragged
  const [overIdx, setOverIdx] = React.useState<number | null>(null);
  const [overBin, setOverBin] = React.useState(false);
  const [profile, setProfile] = React.useState<number | null>(null);
  const { busy, error: actErr, run, setError } = useAction();
  const seq = React.useRef(0);                                       // ignore out-of-date server replies

  React.useEffect(() => { setGrid([]); setSel(null); setDragId(null); setOverIdx(null); setError(null); setViewTeam(null); }, [league?.id, setError]);

  const players: Player[] = React.useMemo(() => data?.players ?? [], [data]);
  const byId = React.useMemo(() => new Map(players.map((p) => [p.id, p])), [players]);

  // Slot layout = the league's slots, plus one extra row for every player the roster holds beyond them (over the roster limit),
  // so nobody is ever missing from the lineup that gets saved.
  const slots: string[] = React.useMemo(() => {
    if (!data) return [];
    const base: string[] = data.slots;
    const left = new Map<string, number>();
    base.forEach((sl) => left.set(sl, (left.get(sl) ?? 0) + 1));
    const extra: string[] = [];
    players.forEach((p) => { const sl = p.slot ?? "BN"; const n = left.get(sl) ?? 0; if (n > 0) left.set(sl, n - 1); else extra.push(sl); });
    return [...base, ...extra];
  }, [data, players]);
  const overLimit = data ? slots.length - (data.slots as string[]).length : 0;

  React.useEffect(() => {      // rebuild the slot grid from the server's roster
    if (!data) return;
    const used = new Set<number>();
    setGrid(slots.map((s) => {
      const p = players.find((x) => x.slot === s && !used.has(x.id));
      if (p) used.add(p.id);
      return p ? p.id : null;
    }));
  }, [data, players, slots]);

  if (error) return <ErrorBox message={error} onRetry={refresh} />;
  if (loading && !data) return <Spinner />;
  if (!data) return null;
  const readOnly = data.team.is_me === false;
  const slotPos = data.slot_positions;
  const heldId = dragId ?? sel;                       // the player being moved, by drag or by click
  const held = heldId ? byId.get(heldId) : undefined;
  const fromIdx = heldId ? grid.indexOf(heldId) : -1;
  const canDrop = (i: number) => !!held && i !== fromIdx && canFill(slots[i], held, slotPos);

  const move = (toIdx: number) => {
    if (!held || fromIdx < 0 || readOnly) return;
    const plan = planMove(grid, slots, byId, slotPos, fromIdx, toIdx);
    setSel(null); setDragId(null); setOverIdx(null);
    if ("error" in plan) { if (plan.error) setError(plan.error); return; }
    const before = grid;
    setGrid(plan.grid); setError(null);               // show the move immediately
    const assignment: Record<string, string> = {};
    plan.grid.forEach((id, i) => { if (id) assignment[id] = slots[i]; });
    const mine = ++seq.current;
    run(async () => {
      try {
        const fresh = await api(`/leagues/${league!.id}/lineup`, { method: "PUT", body: { assignment } });
        if (mine === seq.current) setData(fresh);
      } catch (e) { if (mine === seq.current) { setGrid(before); await refresh(); } throw e; }
    });
  };

  const optimize = (keep: boolean) => run(async () => { setData(await api(`/leagues/${league!.id}/lineup/auto`, { method: "POST", body: { keep_on: keep } })); });
  const dropPlayer = (p: Player) => { if (confirm(`Drop ${p.name}? He becomes a free agent.`)) run(async () => { setData(await api(`/leagues/${league!.id}/add-drop`, { method: "POST", body: { drop_id: p.id } })); await reload(); }); };

  const starters = grid.map((id, i) => ({ id, slot: slots[i] })).filter((x) => x.slot !== "BN" && x.slot !== "IR");
  const projStarters = starters.reduce((s, x) => { const p = x.id ? byId.get(x.id) : undefined; return s + (p ? p.proj * p.games_left_week : 0); }, 0);   // grid can briefly hold the previous league's players after a switch
  const endDrag = () => { setDragId(null); setOverIdx(null); setOverBin(false); };

  return (
    <>
      <PageHeader title={data.team.name} sub={<>{data.team.manager} · lineup editor <DataBadge /></>}
        action={<div className="flex flex-wrap items-center gap-2">
          <Select aria-label="View team" value={viewTeam ?? ""} onChange={(e) => { setViewTeam(e.target.value ? Number(e.target.value) : null); setSel(null); }}>
            <option value="">My team</option>{(info?.teams ?? []).filter((t: any) => !t.is_me).map((t: any) => <option key={t.id} value={t.id}>{t.name}</option>)}</Select>
          {!readOnly && <Link href="/players?status=available"><Button><Plus className="h-4 w-4" />Add player</Button></Link>}
          {!readOnly && <Button onClick={() => optimize(false)} disabled={busy}><Sparkles className="h-4 w-4" />Optimize lineup</Button>}
          {!readOnly && <label className="flex items-center gap-1.5 text-xs text-ink2"><input type="checkbox" className="accent-teal" checked={data.auto_lineup} onChange={(e) => optimize(e.target.checked)} />Auto-set daily</label>}
        </div>} />
      {readOnly && <p className="mb-3 text-sm text-amber">Viewing another team (read-only).</p>}
      {!readOnly && overLimit > 0 && <p className="mb-3 rounded-md border border-bad/40 bg-bad/10 p-2.5 text-sm text-bad">Your roster is {overLimit} player{overLimit > 1 ? "s" : ""} over its limit. Drop {overLimit > 1 ? "players" : "a player"} (trash icon, or drag onto the drop bin) - the extra rows are marked &quot;over limit&quot; - and then lineup changes will save.</p>}
      {actErr && <div className="mb-3"><ErrorBox message={actErr} /></div>}
      <div className="grid gap-4 xl:grid-cols-[1fr_340px]">
        <Card pad={false} title={undefined}>
          <div className="flex items-center justify-between border-b border-line px-4 py-2.5 text-xs text-ink3">
            <span>{readOnly ? "Click a player for details" : held ? <>Moving <b className="text-teal">{held.name}</b> - drop on a highlighted slot{sel ? " (or click one)" : ""}</> : "Drag a player onto a slot to move or swap him (or click a player, then a slot)"}</span>
            <span>Starters projected this week: <b className="num text-ink">{projStarters.toFixed(0)}</b> pts</span>
          </div>
          <table className="w-full text-sm">
            <thead className="text-[11px] uppercase tracking-wider text-ink3"><tr className="border-b border-line"><th className="w-16 p-2 text-left">Slot</th><th className="p-2 text-left">Player</th><th className="p-2 text-right">G left</th><th className="p-2 text-right">FP/G</th><th className="p-2 text-right">L5</th><th className="p-2 text-right">Proj</th><th className="w-8" /></tr></thead>
            <tbody>
              {slots.map((slot, i) => {
                const p = grid[i] ? byId.get(grid[i]!) : undefined;
                const target = canDrop(i);
                const blocked = !!held && i !== fromIdx && !target;
                const isBenchStart = slot === "BN" && slots[i - 1] !== "BN";
                const isIr = slot === "IR";
                return (
                  <tr key={i}
                    draggable={!!p && !readOnly}
                    onDragStart={(e) => { if (!p) return; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(p.id)); setDragId(p.id); setSel(null); setError(null); }}
                    onDragEnd={endDrag}
                    onDragOver={(e) => { if (target) { e.preventDefault(); e.dataTransfer.dropEffect = "move"; if (overIdx !== i) setOverIdx(i); } }}
                    onDragLeave={() => { if (overIdx === i) setOverIdx(null); }}
                    onDrop={(e) => { e.preventDefault(); if (target) move(i); else endDrag(); }}
                    onClick={() => { if (readOnly) return; if (target) move(i); else if (p) setSel(sel === p.id ? null : p.id); }}
                    title={blocked && held ? whyNot(slot, held) : undefined}
                    className={cn("border-b border-line/60 transition-colors", p && !readOnly && "cursor-grab active:cursor-grabbing",
                      (isBenchStart || isIr) && "border-t-2 border-t-line",
                      target && "cursor-pointer bg-teal/10 hover:bg-teal/20", overIdx === i && target && "bg-teal/30 outline outline-2 -outline-offset-2 outline-teal",
                      blocked && "opacity-40", heldId && p?.id === heldId && "bg-blue/15 opacity-60", !heldId && p && !readOnly && "hover:bg-panel2/60")}>
                    <td className="p-2"><Badge tone={slot === "BN" || slot === "IR" ? "neutral" : "teal"} className="w-11 justify-center">{slot}</Badge>{i >= data.slots.length && <span className="ml-1 text-[10px] font-semibold uppercase text-bad">over limit</span>}</td>
                    <td className="p-2">{p ? (
                      <div className="flex items-center gap-2">
                        {!readOnly && <GripVertical aria-hidden className="h-4 w-4 shrink-0 text-ink3" />}<Avatar name={p.name} photo={p.photo} size={34} />
                        <div><button className="font-medium hover:text-teal" onClick={(e) => { e.stopPropagation(); setProfile(p.id); }}>{p.name}</button>
                          <div className="flex items-center text-[11px] text-ink3"><PosBadge positions={p.positions} /><span className="mx-1">·</span>{p.team}<InjuryBadge status={p.injury} note={p.injury_note} /></div></div>
                      </div>) : <span className="text-xs text-ink3">{target ? "Drop here" : "Empty"}</span>}</td>
                    <td className="num p-2 text-right text-ink2">{p?.games_left_week ?? ""}</td>
                    <td className="num p-2 text-right">{p ? fmt(p.fpg) : ""}</td>
                    <td className="num p-2 text-right">{p ? fmt(p.last5) : ""}</td>
                    <td className="num p-2 text-right font-semibold text-teal">{p ? p.proj.toFixed(1) : ""}</td>
                    <td className="p-1">{p && !readOnly && <button aria-label={`Drop ${p.name}`} onClick={(e) => { e.stopPropagation(); dropPlayer(p); }} className="rounded p-1 text-ink3 hover:bg-bad/10 hover:text-bad"><Trash2 className="h-3.5 w-3.5" /></button>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!readOnly && (
            <div
              onDragOver={(e) => { if (held) { e.preventDefault(); e.dataTransfer.dropEffect = "move"; setOverBin(true); } }}
              onDragLeave={() => setOverBin(false)}
              onDrop={(e) => { e.preventDefault(); const p = held; endDrag(); if (p) dropPlayer(p); }}
              className={cn("m-3 flex items-center justify-center gap-2 rounded-md border border-dashed py-3 text-xs transition-colors",
                dragId ? "border-bad/60 text-bad" : "border-line text-ink3", overBin && "bg-bad/10")}>
              <Trash2 className="h-3.5 w-3.5" />{dragId ? "Drop here to release this player to free agency" : "Drag a player here to drop him"}
            </div>)}
        </Card>

        {data.gm && (
          <div className="space-y-4">
            <Card title="Roster strengths & weaknesses" action={<Badge tone="blue">Fantasy GM</Badge>}>
              <p className="mb-2 text-xs text-ink2">{data.gm.summary}</p>
              <div className="space-y-1.5">
                {data.gm.strengths.map((s: any) => (
                  <div key={s.position} className="flex items-center gap-2 text-sm">
                    <span className="num w-8 text-ink3">{s.position}</span>
                    <div className="h-1.5 flex-1 overflow-hidden rounded bg-panel2"><div className={cn("h-full", s.label === "strength" ? "bg-good" : s.label === "weakness" ? "bg-bad" : "bg-blue")} style={{ width: `${((s.of - s.league_rank + 1) / s.of) * 100}%` }} /></div>
                    <span className="w-24 text-right text-xs text-ink3">#{s.league_rank} of {s.of} · {s.label}</span>
                  </div>))}
              </div>
              <p className="mt-2 text-[11px] text-ink3">Bench depth: avg projection {data.gm.bench.avg_proj} (#{data.gm.bench.league_rank} of {data.gm.bench.of}).</p>
            </Card>
            <Card title="Recommendations">
              {data.gm.suggestions.length === 0 && <p className="text-sm text-ink3">No changes recommended right now.</p>}
              <ul className="space-y-2">{data.gm.suggestions.map((s: any, i: number) => (
                <li key={i} className="rounded-md border border-line bg-panel2 p-2.5 text-sm"><div className="flex items-center justify-between font-medium">{s.title}<Badge tone="good">+{Math.round(s.impact)}</Badge></div><p className="mt-1 text-xs text-ink3">{s.detail}</p></li>))}</ul>
              <p className="mt-2 text-[11px] text-ink3">{data.gm.method}</p>
            </Card>
            <Card title="Schedule: games left this week">
              <div className="flex flex-wrap gap-1">{data.gm.schedule.map((s: any) => <Badge key={s.athlete_id} tone={s.games_left === 0 ? "bad" : "neutral"}>{s.name.split(" ")[1]} · {s.games_left}</Badge>)}</div>
              <Link href="/players?status=available" className="mt-3 inline-block text-xs text-teal hover:underline">Browse free agents →</Link>
            </Card>
          </div>
        )}
      </div>
      <PlayerProfile id={profile} onClose={() => setProfile(null)} />
    </>
  );
}
