import { MARKET_CHANNELS, getChannelDef } from '../shared/channels.js';
import type {
  BridgeOverviewDto,
  CalcResultDto,
  ChannelViewDto,
  OpenTradeDto,
  PulseItemDto,
  ScanResultDto,
  SignalDto,
  SummaryRowDto,
  TradeEventDto,
} from '../shared/types.js';

function fmtPx(value: number, decimals: number): string {
  return value.toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

function fmtUtc(epoch: number): string {
  const d = new Date(epoch * 1000);
  const hh = String(d.getUTCHours()).padStart(2, '0');
  const mm = String(d.getUTCMinutes()).padStart(2, '0');
  return `${hh}:${mm} UTC`;
}

function fmtPf(pf: number | null, inf: boolean): string {
  if (inf) return '∞';
  if (pf === null || pf === undefined) return '—';
  return pf.toFixed(2);
}

function biasDot(bias: string): string {
  if (bias === 'Bullish') return '🟢';
  if (bias === 'Bearish') return '🔴';
  return '⚪';
}

export function formatTfCode(rawTf?: string, barSeconds?: number): string {
  const clean = (rawTf || '')
    .replace(/^v\d+\s*·\s*/i, '')
    .trim()
    .toUpperCase();
  if (/^(M\d+|H\d+|D\d+)$/.test(clean)) return clean;
  const mMatch = clean.match(/^(\d+)M$/);
  if (mMatch) return `M${mMatch[1]}`;
  const hMatch = clean.match(/^(\d+)H$/);
  if (hMatch) return `H${hMatch[1]}`;
  const dMatch = clean.match(/^(\d+)D$/);
  if (dMatch) return `D${dMatch[1]}`;
  if (barSeconds && Number.isFinite(barSeconds)) {
    if (barSeconds >= 86400) return `D${Math.max(1, Math.round(barSeconds / 86400))}`;
    if (barSeconds >= 3600) return `H${Math.max(1, Math.round(barSeconds / 3600))}`;
    if (barSeconds >= 60) return `M${Math.max(1, Math.round(barSeconds / 60))}`;
  }
  return 'M15';
}

export function actionBadge(direction: 'LONG' | 'SHORT'): { dot: string; label: string } {
  return direction === 'LONG' ? { dot: '🟢', label: 'LONG' } : { dot: '🔴', label: 'SHORT' };
}

export function gradeBadge(grade: string): string {
  const map: Record<string, string> = {
    'A+': '💎 A+',
    A: '🏆 A',
    'B+': '🔥 B+',
    B: '⚡ B',
    'C+': '✨ C+',
    C: '🎯 C',
  };
  const clean = (grade || '').trim().toUpperCase();
  if (!clean) return '';
  return map[clean] ?? `🎯 ${clean}`;
}

function movePctStr(price: number, entry: number): string {
  if (!Number.isFinite(entry) || entry <= 0) return '—';
  const pct = ((price - entry) / entry) * 100;
  return `${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%`;
}

export function stageTrail(stageIdx: number): string {
  const stages = ['Entry', 'BE', 'Lock', 'Trail', 'Exit'];
  const idx = Math.max(0, Math.min(stages.length - 1, stageIdx));
  return stages.map((s, i) => (i === idx ? `**${s}**` : s)).join(' › ');
}

export interface TicketTarget {
  label: string;
  price: number;
  r: number;
}

export interface TicketParams {
  dir: 'LONG' | 'SHORT';
  name: string;
  sym: string;
  tfCode: string;
  grade: string;
  score: number;
  entry: number;
  sl: number;
  dec: number;
  targets: TicketTarget[];
  estimated: boolean;
  riskPct?: number;
  limit?: number;
  validUntil?: string;
  timeUtc?: string;
  extraLines?: string[];
}

/**
 * Editorial mobile-first Reddit Signal Card: zero tables, zero ASCII, tight rhythm.
 */
export function renderSignalTicket(p: TicketParams): string {
  const { dot, label } = actionBadge(p.dir);
  const gBadge = p.grade ? gradeBadge(p.grade) : '';
  const hasScore = Number.isFinite(p.score) && p.score > 0;

  const risk = Math.abs(p.entry - p.sl);
  const targets = p.targets.filter((t) => Number.isFinite(t.price) && t.price > 0 && risk > 1e-12);
  const top = targets.length ? targets.reduce((a, b) => (b.r > a.r ? b : a)) : null;

  const metaBits = [`\`${p.tfCode}\``];
  if (gBadge || hasScore) {
    metaBits.push([gBadge ? `**${gBadge}**` : '', hasScore ? `\`${Math.round(p.score)}/100\`` : ''].filter(Boolean).join(' '));
  }
  if (top) {
    metaBits.push(`**R:R \`1:${top.r.toFixed(1)}\`**`);
  }
  if (p.timeUtc) metaBits.push(p.timeUtc);

  const rows: { label: string; price: number; rStr: string; move: string; kind: 'entry' | 'stop' | 'target' }[] = [
    { label: 'ENTRY', price: p.entry, rStr: '0.0R', move: 'Market', kind: 'entry' as const },
    { label: 'STOP', price: p.sl, rStr: '-1.0R', move: movePctStr(p.sl, p.entry), kind: 'stop' as const },
    ...targets.map((t) => ({
      label: t.label,
      price: t.price,
      rStr: `+${t.r.toFixed(1)}R`,
      move: movePctStr(t.price, p.entry),
      kind: 'target' as const,
    })),
  ].sort((a, b) => b.price - a.price);

  const quoteHdr = targets.length
    ? p.estimated
      ? '**Targets (Est.)**'
      : '**Fixed Target**'
    : '**Trade Plan**';
  const hasLimit = p.limit !== undefined && Math.abs(p.limit - p.entry) > 1e-9;

  const quoteLines: string[] = [`> ${quoteHdr}`];
  for (const r of rows) {
    const px = fmtPx(r.price, p.dec);
    if (r.kind === 'entry') {
      quoteLines.push(`> **📍 ENTRY · \`${px}\`** · Market`);
      if (hasLimit && p.limit !== undefined) {
        quoteLines.push(
          `> 📥 **Limit** · \`${fmtPx(p.limit, p.dec)}\`${p.validUntil ? ` · until ${p.validUntil}` : ''}`
        );
      }
    } else if (r.kind === 'stop') {
      quoteLines.push(`> 🛑 **STOP** · \`${px}\` · \`${r.rStr}\` (${r.move})`);
    } else {
      quoteLines.push(`> 🎯 **${r.label}** · \`${px}\` · \`${r.rStr}\` (${r.move})`);
    }
  }
  const formattedQuote = quoteLines.map((ln, i) => (i < quoteLines.length - 1 ? `${ln}  ` : ln)).join('\n');

  const lines: string[] = [
    `### ${dot} ${label} — ${p.name} (\`${p.sym}\`)`,
    metaBits.join(' · '),
    '',
    formattedQuote,
  ];
  if (p.extraLines?.length) lines.push('', ...p.extraLines);

  const estNote = targets.length
    ? p.estimated
      ? 'Est. targets · exits managed dynamically'
      : 'Fixed target'
    : 'Dynamic exits';

  lines.push(
    '',
    `**Stage:** ${stageTrail(0)}  `,
    `^(${estNote} · Live updates follow in this thread · Comment !follow for alerts or !calc ${p.sym} 1000 1 for sizing)`
  );
  return lines.join('\n');
}

/** Collapses identical TP1/TP2/TP3 prices (single explicit target) so no extra targets are invented. */
export function ticketTargets(tp1: number, tp2: number, tp3: number, r1: number, r2: number, r3: number): TicketTarget[] {
  const same = (a: number, b: number): boolean => Math.abs(a - b) < 1e-9;
  if (same(tp1, tp2) && same(tp2, tp3)) return [{ label: 'TARGET', price: tp3, r: r3 }];
  return [
    { label: 'TP1', price: tp1, r: r1 },
    { label: 'TP2', price: tp2, r: r2 },
    { label: 'TP3', price: tp3, r: r3 },
  ];
}

export function formatOpenTradePost(t: OpenTradeDto): { title: string; body: string } {
  const { dot, label } = actionBadge(t.direction);
  const tfCode = formatTfCode('', t.bar_seconds);
  const gBadge = t.grade ? gradeBadge(t.grade) : '';
  const stageTxt =
    t.stage >= 2
      ? `💚 Protected · TP2 (+${t.banked.toFixed(2)}R)`
      : t.stage === 1
        ? `💚 Protected · TP1 (+${t.banked.toFixed(2)}R)`
        : t.be_locked
          ? '🛡️ Risk-Free · Breakeven'
          : '🟢 Active';
  const title = `${dot} ${label} · ${t.name} (${t.symbol}) · ${tfCode}${gBadge ? ` · ${gBadge}` : ''}`.slice(0, 295);
  const body = renderSignalTicket({
    dir: t.direction,
    name: t.name,
    sym: t.symbol,
    tfCode,
    grade: t.grade || '',
    score: 0,
    entry: t.entry,
    sl: t.sl,
    dec: t.decimals,
    riskPct: t.entry > 0 && t.risk > 0 ? (t.risk / t.entry) * 100 : undefined,
    targets: t.risk > 0 ? ticketTargets(t.tp1, t.tp2, t.tp3, t.r1, t.r2, t.r3) : [],
    estimated: true,
    extraLines: [
      `> **Status:** ${stageTxt} · Bar \`${t.bars}/${t.horizon}\` · Active SL \`${fmtPx(t.active_sl, t.decimals)}\``,
    ],
  });
  return { title, body };
}

export function formatSignalPostTitle(sig: SignalDto): string {
  const { dot, label } = actionBadge(sig.direction);
  const tfCode = formatTfCode(sig.timeframe, sig.bar_seconds);
  const gBadge = sig.grade ? gradeBadge(sig.grade) : '';
  return `${dot} ${label} · ${sig.name} (${sig.symbol}) · ${tfCode}${gBadge ? ` · ${gBadge}` : ''}`.slice(0, 295);
}

export function formatSignalPostBody(sig: SignalDto): string {
  const { plan, decimals: dec } = sig;
  const [r1, r2, r3] = plan.tp_r;
  const hasRisk = plan.risk > 0 && plan.tp3 > 0;
  return renderSignalTicket({
    dir: sig.direction,
    name: sig.name,
    sym: sig.symbol,
    tfCode: formatTfCode(sig.timeframe, sig.bar_seconds),
    grade: sig.grade,
    score: sig.score,
    entry: plan.entry,
    sl: plan.sl,
    dec,
    riskPct: plan.entry > 0 && plan.risk > 0 ? (plan.risk / plan.entry) * 100 : undefined,
    targets: hasRisk ? ticketTargets(plan.tp1, plan.tp2, plan.tp3, r1, r2, r3) : [],
    estimated: true,
    limit: plan.entry_limit,
    validUntil: fmtUtc(sig.valid_until),
  });
}

export function formatLifecycleComment(ev: TradeEventDto): string {
  const dec = ev.decimals;
  const { dot, label } = actionBadge(ev.direction);
  const oldS = fmtPx(ev.old_sl ?? ev.active_sl, dec);
  const newS = fmtPx(ev.new_sl ?? ev.active_sl, dec);
  const entryPx = fmtPx(ev.entry, dec);
  const curPx = fmtPx(ev.price, dec);
  const rTxt = `${ev.r_total >= 0 ? '+' : ''}${ev.r_total.toFixed(2)}R`;

  let headline = `🔄 UPDATE · ${rTxt}`;
  let health = ev.r_total >= 0.25 ? '🟢 Healthy' : ev.r_total <= -0.5 ? '🟠 Pressure' : '🟡 Watch';
  let stopDisplay = `\`${newS}\``;
  let stopMoved = false;

  if (ev.kind === 'PARAM_BE') {
    headline = '🛡️ BREAKEVEN SECURED';
    health = '🛡️ Risk-Free';
    stopDisplay = `\`${oldS}\` ➜ **\`${newS}\`**`;
    stopMoved = true;
  } else if (ev.kind === 'PARAM_TRAIL') {
    headline = '📐 TRAILING STOP MOVED';
    health = '💚 Protected';
    stopDisplay = `\`${oldS}\` ➜ **\`${newS}\`**`;
    stopMoved = true;
  } else if (ev.kind === 'PARAM_TP') {
    headline = '🎚️ TARGET UPDATED';
    health = '🟢 Healthy';
  } else if (ev.kind === 'TP1') {
    headline = `🎯 TP1 HIT · ${rTxt}`;
    health = '🛡️ Risk-Free';
    stopDisplay = `\`${oldS}\` ➜ **\`${entryPx}\`**`;
    stopMoved = true;
  } else if (ev.kind === 'TP2') {
    headline = `🥈 TP2 HIT · ${rTxt}`;
    health = '💚 Protected';
    stopDisplay = `\`${oldS}\` ➜ **\`${newS}\`**`;
    stopMoved = true;
  } else if (ev.kind === 'TP3') {
    headline = `🏆 TP3 HIT · ${rTxt}`;
    health = '🏁 Closed';
  } else if (ev.kind === 'BE') {
    headline = `⚖️ BREAKEVEN EXIT · ${rTxt}`;
    health = '🏁 Closed';
  } else if (ev.kind === 'TRAIL_SL') {
    headline = `📐 TRAILING STOP EXIT · ${rTxt}`;
    health = '🏁 Closed';
  } else if (ev.kind === 'SL') {
    headline = `🛑 STOP EXIT · ${rTxt}`;
    health = '🏁 Closed';
  } else if (ev.kind === 'INVALIDATED') {
    headline = `⚠️ STRUCTURE EXIT · ${rTxt}`;
    health = '🏁 Closed';
  } else if (ev.kind === 'TIME') {
    headline = `⏱️ TIME EXPIRY · ${rTxt}`;
    health = '🏁 Closed';
  }

  const reachedBe = ev.stage >= 1 || ['PARAM_BE', 'PARAM_TRAIL', 'TP1', 'TP2', 'TP3', 'BE', 'TRAIL_SL'].includes(ev.kind);
  const reachedLock = ev.stage >= 1 || ['PARAM_TRAIL', 'TP1', 'TP2', 'TP3', 'TRAIL_SL'].includes(ev.kind);
  const reachedTrail = ev.stage >= 2 || ['PARAM_TRAIL', 'TP2', 'TP3', 'TRAIL_SL'].includes(ev.kind);
  const stageIdx = ev.final ? 4 : reachedTrail ? 3 : reachedLock ? 2 : reachedBe ? 1 : 0;

  if (ev.final) {
    return [
      `### ${headline} — ${dot} ${label} · ${ev.name} (\`${ev.symbol}\`)`,
      `${health} · Bar \`${ev.bars}/${ev.horizon}\``,
      '',
      `> **Result:** **\`${rTxt}\`** · ${headline}  `,
      `> **Path:** \`${entryPx}\` ➜ **\`${curPx}\`**  `,
      `> **Final Stop:** ${stopDisplay} · **Mode:** \`${ev.regime_code || 'LIVE'}\``,
      '',
      `**Stage:** ${stageTrail(4)}  `,
      `^(Trade settled)`,
    ].join('\n');
  }

  return [
    `### ${headline} — ${dot} ${label} · ${ev.name} (\`${ev.symbol}\`)`,
    `**\`${rTxt}\`** · ${health} · Bar \`${ev.bars}/${ev.horizon}\``,
    '',
    `> **Price:** \`${curPx}\` (\`${rTxt}\`) · Entry \`${entryPx}\`  `,
    `> **${stopMoved ? 'Stop:' : 'Active Stop:'}** ${stopDisplay} · **Health:** ${health}  `,
    `> **Progress:** Bar \`${ev.bars}/${ev.horizon}\` · **Mode:** \`${ev.regime_code || 'LIVE'}\``,
    '',
    `**Stage:** ${stageTrail(stageIdx)}  `,
    `^(Live position update)`,
  ].join('\n');
}

export function formatPulsePost(pulse: PulseItemDto): { title: string; body: string } {
  if (pulse.kind === 'eod_recap') {
    const d = pulse.data as {
      trading_day?: string;
      stats?: BridgeOverviewDto['stats'];
      open_trades?: OpenTradeDto[];
      signals_sent?: number;
      signals_filtered?: number;
      pulses_sent?: number;
    };
    const day = d.trading_day ?? pulse.trading_day;
    const st = d.stats;
    const open = d.open_trades ?? [];
    const netTxt = st ? `${st.total_r >= 0 ? '+' : ''}${st.total_r.toFixed(2)}R` : '+0.00R';
    const wr = st?.n ? Math.round(st.win_rate * 100) : 0;
    const title = `🌙 EOD DESK RECAP · ${day} UTC · ${netTxt} · ${st?.n ?? 0} Closed`;

    const lines: string[] = [
      `### 🌙 ${day} UTC — Desk Summary`,
      `Net **\`${netTxt}\`** · \`${st?.n ?? 0}\` Closed (${st?.wins ?? 0}W / ${st?.losses ?? 0}L / ${st?.breakevens ?? 0}BE)`,
      '',
      `> **Win / TP1 Rate:** \`${st?.n ? `${wr}%` : '—'}\` / \`${st?.n ? `${Math.round(st.tp1_rate * 100)}%` : '—'}\`  `,
      `> **Profit Factor:** \`${st?.n ? fmtPf(st.profit_factor, st.profit_factor_inf) : '—'}\` · **Max DD:** \`-${(st?.max_drawdown_r ?? 0).toFixed(2)}R\`  `,
      `> **Open Carried:** \`${open.length}\``,
    ];
    if (open.length) {
      lines.push('', '**Open Positions**');
      for (const t of open.slice(0, 10)) {
        const { dot, label } = actionBadge(t.direction);
        lines.push(
          `- ${dot} **${label}** \`${t.symbol}\` · Entry \`${fmtPx(t.entry, t.decimals)}\` · SL \`${fmtPx(t.active_sl, t.decimals)}\` · Stage ${t.stage}`
        );
      }
    }
    return { title: title.slice(0, 295), body: lines.join('\n') };
  }

  const d = pulse.data as unknown as ChannelViewDto;
  const slot = pulse.pulse_slot ?? d.pulse_slot ?? [1, 2];
  const day = pulse.trading_day || d.trading_day;
  const b = d.breadth ?? { total: 0, bull_1h: 0, bear_1h: 0, sqz_fired: 0, sqz_on: 0 };
  const open = d.open_trades ?? [];
  const rows: SummaryRowDto[] = d.summaries ?? [];
  const p12 = d.perf['12h'] ?? d.perf['3h'];

  const title = `🌐 MARKET PULSE (${slot[0]}/${slot[1]}) · ${day} UTC · ${b.total} Instruments`;
  const lines: string[] = [
    `### 🌐 ${day} UTC — Market Pulse`,
    `🟢 **${b.bull_1h} Bull** · 🔴 **${b.bear_1h} Bear** · Open \`${open.length}\``,
    '',
    `> **12h Window:** \`${p12.n}\` (\`${p12.total_r >= 0 ? '+' : ''}${p12.total_r.toFixed(2)}R\`)  `,
    `> **Today UTC:** \`${d.perf.today.n}\` (\`${d.perf.today.total_r >= 0 ? '+' : ''}${d.perf.today.total_r.toFixed(2)}R\`)`,
  ];

  if (open.length) {
    lines.push('', `**Active Positions (${open.length})**`);
    for (const t of open.slice(0, 10)) {
      const { dot, label } = actionBadge(t.direction);
      lines.push(
        `- ${dot} **${label}** \`${t.symbol}\` · Entry \`${fmtPx(t.entry, t.decimals)}\` · SL \`${fmtPx(t.active_sl, t.decimals)}\` · Bar ${t.bars}/${t.horizon}`
      );
    }
  }

  const byChannel = new Map<string, SummaryRowDto[]>();
  for (const row of rows) {
    const arr = byChannel.get(row.channel_name) ?? [];
    arr.push(row);
    byChannel.set(row.channel_name, arr);
  }
  for (const ch of MARKET_CHANNELS) {
    const items = byChannel.get(ch.id);
    if (!items || !items.length) continue;
    lines.push('', `**${ch.flairText}** (${items.length})`);
    for (const s of items.slice(0, 12)) {
      const dots = `${biasDot(s.bias_5m)}${biasDot(s.bias_15m)}${biasDot(s.bias_1h)}`;
      lines.push(
        `- \`${s.symbol}\` · \`${s.price_formatted}\` (\`${s.change_1h_pct >= 0 ? '+' : ''}${s.change_1h_pct.toFixed(2)}%\`) · ${dots} · ${s.active_trade_status || s.progress_label}`
      );
    }
  }

  return { title: title.slice(0, 295), body: lines.join('\n').slice(0, 39000) };
}

export function formatChannelDirectoryBody(subredditName: string): string {
  const lines: string[] = [
    `Welcome to **r/${subredditName} — Cerynaean Hind Trading Radar**!`,
    '',
    '### 📡 Dedicated Market Channels',
  ];

  for (const ch of MARKET_CHANNELS) {
    const q = encodeURIComponent(`flair:"${ch.flairText}"`);
    const url = `https://www.reddit.com/r/${subredditName}/search/?q=${q}&restrict_sr=1&sort=new`;
    lines.push(`- **${ch.flairText}** — ${ch.description} · [Open ${ch.label}](${url})`);
  }

  lines.push(
    '',
    '### 🤖 Interactive Comment Commands',
    '- `!scan <symbol>` — Live technical read & blockers (e.g. `!scan EURUSD`)',
    '- `!calc <symbol> <equity> [risk%]` — Exact position sizing & TP projections (e.g. `!calc EURUSD 1000 1`)',
    '- `!status` — Live stream health & engine status',
    '- `!open` — Active tracked trades',
    '- `!stats` — Live track record (24h / 7d / All-Time)',
    '- `!edges` — Validated net-of-cost walk-forward pairs',
    '- `!help` — Show all commands',
    '',
    '*Automated decision-support & risk management radar. Not financial advice.*'
  );
  return lines.join('\n');
}

export function formatScanComment(scan: ScanResultDto): string {
  const stratName =
    scan.strategy_mode === 'v3_regime'
      ? 'Strategy v3'
      : scan.strategy_mode === 'v2_structure'
        ? 'Strategy v2'
        : 'Strategy v1';
  const blockersTxt = scan.blockers.length
    ? '**Why no signal fired on the last closed bar:**\n' + scan.blockers.map((b) => `- ${b}`).join('\n')
    : `**✅ Every ${stratName} gate passes** on the last closed bar!`;
  return [
    `### 🔎 Live ${stratName} Read · ${scan.name} (\`${scan.symbol}\`)`,
    `*${scan.class_label} · #${scan.channel_name} · Last closed ${scan.timeframe} bar ${fmtUtc(scan.epoch + scan.bar_seconds)}*`,
    '',
    `> **Close:** \`${scan.price_formatted}\` · **Bias:** **${scan.direction_hint}** · **Squeeze:** \`${scan.squeeze}\`  `,
    `> **ATR14:** \`${fmtPx(scan.atr, scan.decimals)}\` · **ADX / RSI:** \`${scan.adx ?? '—'}\` / \`${scan.rsi ?? '—'}\` · ${scan.ema_stack}`,
    '',
    '**Timeframe Alignment:**',
    ...scan.views.map(
      (v) => `- **${v.label.toUpperCase()}**: ${v.bias}, ${v.momentum} (Sqz \`${v.squeeze}\`) ${v.aligned ? '✅' : '⚠️'}`
    ),
    '',
    blockersTxt,
  ].join('\n');
}

export function formatCalcComment(calc: CalcResultDto): string {
  const r = calc.result;
  const dec = calc.decimals;
  return [
    `### 🧮 Position Sizing · ${calc.direction} ${calc.name} (\`${calc.symbol}\`)`,
    `*${calc.regime_label || 'Live Plan'} · Equity \`$${r.equity.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}\` · Base \`${r.base_risk_pct.toFixed(2)}%\` × \`${r.size_mult.toFixed(2)}\` = \`${r.effective_risk_pct.toFixed(2)}%\`*`,
    '',
    `> **Dollar Risk (1R):** \`$${r.risk_amount.toFixed(2)}\` · **Size:** \`${r.units.toFixed(4)}\` units  `,
    `> **Entry:** \`${fmtPx(r.entry, dec)}\` · **Stop:** \`${fmtPx(r.sl, dec)}\` (${r.stop_pips.toFixed(1)} ${r.pip_unit}, \`${fmtPx(r.stop_distance, dec)}\`)  `,
    `> **TP1 / TP2 / TP3:** \`+$${r.tp1_profit.toFixed(2)}\` / \`+$${r.tp2_profit.toFixed(2)}\` / \`+$${r.tp3_profit.toFixed(2)}\``,
  ].join('\n');
}

export function formatOverviewComment(ov: BridgeOverviewDto, mode: 'status' | 'open' | 'stats' | 'edges'): string {
  if (mode === 'status') {
    const s = ov.status;
    return [
      '### 🛰️ Cerynaean Hind — Live System Status',
      `- **Stream:** ${s.connected ? '🟢 Live' : '🟠 Reconnecting'} (\`${s.phase}\`)`,
      `- **Strategy Engine:** \`${ov.settings.strategy_mode}\` · Edge Mode \`${ov.settings.edge_mode}\` · Min Grade \`${ov.settings.min_grade}\``,
      `- **Symbols Scanned:** \`${s.symbols_loaded} / ${s.symbols_total}\` · **Validated Net-of-Cost Pairs:** \`${s.validated_pairs}\``,
      `- **Open Trades:** \`${ov.open_trades.length}\` · **Today UTC:** \`${ov.daily.signals_sent}\` sent / \`${ov.daily.signals_filtered}\` filtered`,
    ].join('\n');
  }

  if (mode === 'open') {
    if (!ov.open_trades.length) return '🎯 **No active tracked trades right now.** Use `!scan <symbol>` to inspect live setups.';
    return [
      `### 🎯 Active Tracked Trades (${ov.open_trades.length})`,
      ...ov.open_trades.slice(0, 15).map(
        (t) =>
          `- ${t.direction === 'LONG' ? '🟢 **LONG**' : '🔴 **SHORT**'} **${t.name}** (\`${t.symbol}\`) · Grade \`${t.grade || '-'}\` · Entry \`${fmtPx(t.entry, t.decimals)}\` · SL \`${fmtPx(t.active_sl, t.decimals)}\` · Stage ${t.stage} · Bar ${t.bars}/${t.horizon}`
      ),
    ].join('\n');
  }

  if (mode === 'edges') {
    if (!ov.validated_edges.length) return '🧪 **No validated net-of-cost walk-forward pairs currently active.** Check back after the next 6h calibration.';
    return [
      `### 🧪 Validated Net-of-Cost Walk-Forward Edges (${ov.validated_edges.length})`,
      ...ov.validated_edges.slice(0, 20).map(
        (r) =>
          `- ${r.direction === 'LONG' ? '🟢' : '🔴'} \`${r.symbol}\` **${r.direction}** · Grade **${r.grade}** · \`${r.n}\` trades · TP1 \`${Math.round(r.tp1 * 100)}%\` · Avg \`${r.avg_r >= 0 ? '+' : ''}${r.avg_r.toFixed(2)}R\``
      ),
    ].join('\n');
  }

  const st = ov.stats;
  return [
    '### 📒 Live Track Record & Attribution',
    `- **Today UTC:** \`${ov.perf.today.n}\` trades · Win \`${Math.round(ov.perf.today.win_rate * 100)}%\` · Net \`${ov.perf.today.total_r >= 0 ? '+' : ''}${ov.perf.today.total_r.toFixed(2)}R\``,
    `- **7 Days:** \`${ov.perf['7d'].n}\` trades · Win \`${Math.round(ov.perf['7d'].win_rate * 100)}%\` · Net \`${ov.perf['7d'].total_r >= 0 ? '+' : ''}${ov.perf['7d'].total_r.toFixed(2)}R\``,
    `- **All-Time:** \`${st.n}\` trades (${st.wins}W / ${st.losses}L / ${st.breakevens}BE) · PF \`${fmtPf(st.profit_factor, st.profit_factor_inf)}\` · Max DD \`-${st.max_drawdown_r.toFixed(2)}R\` · Total \`${st.total_r >= 0 ? '+' : ''}${st.total_r.toFixed(2)}R\``,
  ].join('\n');
}

export function formatHelpComment(): string {
  return [
    '### 🤖 Cerynaean Hind — Reddit Commands (`r/GlvnsOrg`)',
    '- `!follow` (or `!entered`) — Subscribe to a signal post for instant reply + DM alerts on every management move & warning until close',
    '- `!unfollow` (or `!exited`) — Unsubscribe from alerts on that signal post',
    '- `!scan <symbol>` — Live Strategy v3 30m/1H read & blockers (e.g. `!scan EURUSD`)',
    '- `!calc <symbol> <equity> [risk%]` — Exact position size & TP1/TP2/TP3 `$` projections (e.g. `!calc EURUSD 1000 1`)',
    '- `!status` — Stream health, Strategy v3 status, symbols scanned',
    '- `!open` — Currently active tracked trades & stages',
    '- `!stats` — Live track record (Today UTC / 7d / All-Time, Profit Factor, Drawdown)',
    '- `!edges` — Validated net-of-cost walk-forward pairs',
    '',
    '*Tip: Open the subreddit menu (`🔔 Enable Live Trade Push Alerts`) to opt in to live push notifications for all entered positions.*',
  ].join('\n');
}

export function parseAlertUsernames(raw: unknown): string[] {
  if (typeof raw !== 'string' || !raw.trim()) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const token of raw.split(/[\s,;]+/)) {
    const cleaned = token.trim().replace(/^\/?u\//i, '');
    if (!cleaned) continue;
    if (!/^[A-Za-z0-9_-]{3,24}$/.test(cleaned)) continue;
    const lower = cleaned.toLowerCase();
    if (lower === 'cerynaean-hind') continue;
    if (seen.has(lower)) continue;
    seen.add(lower);
    out.push(cleaned);
  }
  return out;
}

export function buildLiveFlairText(baseFlair: string, kindTag: string, rLabel: string): string {
  const tag = (kindTag || 'UPDATE').trim();
  const r = (rLabel || '').trim();
  const suffix = r ? `${tag} (${r})` : tag;
  return `${baseFlair} · ${suffix}`.slice(0, 64);
}

export function appendRedditMentions(body: string, usernames: string[]): string {
  const unique: string[] = [];
  const seen = new Set<string>();
  for (const raw of usernames) {
    const clean = raw.trim().replace(/^\/?u\//i, '');
    if (!clean) continue;
    const lower = clean.toLowerCase();
    if (lower === 'cerynaean-hind' || seen.has(lower)) continue;
    seen.add(lower);
    unique.push(clean);
    if (unique.length >= 3) break;
  }
  if (!unique.length) return body;
  const pings = unique.map((u) => `u/${u}`).join(' · ');
  return `${body}\n\n---\n🔔 *Alert:* ${pings}`;
}

export function formatLifecycleDm(params: {
  subredditName: string;
  postId: string;
  commentId?: string;
  title: string;
  kindTag: string;
  rLabel: string;
  body: string;
}): { subject: string; text: string } {
  const postShort = params.postId.replace(/^t3_/, '');
  const commentShort = params.commentId ? params.commentId.replace(/^t1_/, '') : '';
  const url = commentShort
    ? `https://www.reddit.com/r/${params.subredditName}/comments/${postShort}/_/${commentShort}/`
    : `https://www.reddit.com/r/${params.subredditName}/comments/${postShort}/`;

  const rPart = params.rLabel ? ` (${params.rLabel})` : '';
  const subject = `[r/${params.subredditName}] ${params.kindTag}${rPart} — ${params.title}`.slice(0, 100);
  const text = [
    `**${params.kindTag}${rPart}** · **${params.title}**`,
    '',
    `🔗 [Open live thread](${url})`,
    '',
    params.body.slice(0, 8000),
    '',
    '*Reply `!unfollow` on the post to mute alerts for this position.*',
  ].join('\n');
  return { subject, text };
}

const IMPORTANT_LIFECYCLE_TAGS = new Set([
  'BREAKEVEN',
  'BREAKEVEN SECURED',
  'PROFIT LOCKED',
  'TRAILING STOP',
  'TRAILING STOP MOVED',
  'STOP TIGHTENED',
  'PARTIAL',
  'PARTIAL TAKEN',
  'RISK WARNING',
  'DANGER ZONE',
  'REVERSAL WARNING',
  'EXIT WARNING',
  'TP1',
  'TP2',
  'TP3',
  'STOP LOSS',
  'EARLY EXIT',
  'TIME EXPIRY',
  'MANUAL CLOSE',
  'WIN',
  'SCRATCH',
  'LOSS CAPPED',
]);

export function isImportantLifecycleEvent(kindTag: string, isFinal: boolean): boolean {
  if (isFinal) return true;
  return IMPORTANT_LIFECYCLE_TAGS.has((kindTag || '').trim().toUpperCase());
}

export function formatPushAlert(params: {
  title: string;
  kindTag: string;
  rLabel: string;
  body: string;
}): { title: string; body: string } {
  const rPart = params.rLabel ? ` (${params.rLabel})` : '';
  const title = `${params.kindTag}${rPart} · ${params.title}`.slice(0, 100);
  const plainBody = params.body
    .replace(/^#{1,6}\s*/gm, '')
    .replace(/^\|[\s|:-]+\|$/gm, '')
    .replace(/^\|\s*(?:Level|Zone|Parameter|Position Health|Final Summary|Telemetry|Settlement|Desk Summary|Desk Pulse)\s*\|.*$/gim, '')
    .replace(/[╭╮╰╯│├┤─━┿◉○▲▼▸✕🟥🟩▰▱▓░▒█◈◆╋▕▏◄►▶╱└]/g, ' ')
    .replace(/\|/g, ' ')
    .replace(/[*_`>]/g, '')
    .replace(/\r?\n+/g, ' · ')
    .replace(/(?:\s*·\s*){2,}/g, ' · ')
    .replace(/\s{2,}/g, ' ')
    .replace(/^\s*·\s*|\s*·\s*$/g, '')
    .trim()
    .slice(0, 200);
  return {
    title,
    body: plainBody || title,
  };
}
