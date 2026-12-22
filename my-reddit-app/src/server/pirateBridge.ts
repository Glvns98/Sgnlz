import { getChannelDef } from '../shared/channels.js';
import type {
  SignalCardDetail,
  SignalCardPostData,
  SignalDto,
  TradeEventDto,
} from '../shared/types.js';
import type { ParsedSlackLifecycle, ParsedSlackSignal } from './slackRelay.js';

export function signalDtoToParsedPost(sig: SignalDto): ParsedSlackSignal {
  const ch = getChannelDef(sig.channel_name);
  const entry = sig.plan.entry;
  const sl = sig.plan.sl;
  const tp1 = sig.plan.tp1;
  const tp2 = sig.plan.tp2;
  const tp3 = sig.plan.tp3;
  const dec = Math.max(2, Math.min(6, sig.decimals ?? 4));
  const risk = Math.max(1e-12, Math.abs(entry - sl));
  const fmt = (n: number) =>
    n.toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec });

  const tsSec = Math.floor(sig.published_epoch);
  const timeUtc = new Date(tsSec * 1000).toISOString().slice(11, 16) + ' UTC';
  const trig = sig.triggers[0] || 'FLIP';
  const dot = sig.direction === 'LONG' ? '🟢' : '🔴';

  const card: SignalCardPostData = {
    kind: 'signal',
    signalId: sig.id,
    sym: sig.symbol,
    name: sig.name,
    dir: sig.direction,
    grade: sig.grade || 'AMTS',
    score: sig.score || 0,
    ch: sig.channel_name,
    chLabel: ch.flairText,
    chColor: ch.bgColor,
    entry,
    limit: sig.plan.entry_limit || entry,
    sl,
    tp1,
    tp2,
    tp3,
    dec,
    r1: sig.plan.tp_r[0] ?? 1.0,
    r2: sig.plan.tp_r[1] ?? 1.5,
    r3: sig.plan.tp_r[2] ?? 2.0,
    tp1Bank: 0,
    tp2Bank: 50,
    tp3Bank: 50,
    atrMult: '1.5x ATR',
    riskPct: 1.0,
    sizeMult: sig.adaptation?.size_mult ?? 1.0,
    pipValue: sig.pip_value || 0.01,
    pipUnit: sig.pip_unit || 'pts',
    regime: sig.adaptation?.code || 'TRENDING',
    trigger: trig,
    edge: sig.edge_status,
    tf: sig.timeframe || '5M',
    session: sig.session || 'Live Deriv',
    timeUtc,
    horizon: 'Live',
    confluence: sig.explain?.mtf_explain || '',
    status: 'ACTIVE',
    rLabel: '',
    closed: false,
  };

  const title = `${dot} ${sig.direction} · ${sig.name} (${sig.symbol}) · ${card.tf} | ${trig}`.slice(0, 295);
  const body = [
    `### ${dot} ${sig.direction} — ${sig.name} (\`${sig.symbol}\`)`,
    `*PIRATE AMTS v6 · SIGNAL CONFIRMED* · **${trig}** · \`${card.tf}\` · **R:R \`1:${(Math.abs(tp3 - entry) / risk).toFixed(1)}\`**`,
    '',
    `> **Trade Plan**  `,
    `> 🎯 **TARGET** · \`${fmt(tp3)}\` · \`+${(Math.abs(tp3 - entry) / risk).toFixed(1)}R\`  `,
    `> 📍 **ENTRY** · \`${fmt(entry)}\` · \`0.0R\`  `,
    `> 🛑 **STOP** · \`${fmt(sl)}\` · \`-1.0R\``,
    '',
    `> **Action:** Execute ${sig.direction} ${trig} @ \`${fmt(entry)}\` · HTF \`${sig.explain?.mtf_explain || 'CONFIRMED'}\` · Regime \`${card.regime}\``,
    '',
    `**Stage:** **Signal ◉** ─ Entry ○ ─ BE ○ ─ Partial ○ ─ Trail ○ ─ Close ○  `,
    `^(Confirmed ${timeUtc} · Reply \`!follow\` for live scaling alerts)`,
  ].join('\n');

  const detail: SignalCardDetail = {
    card,
    regimeSummary: `${card.regime} · ${trig}`,
    validUntil: '',
    riskFields: [
      { label: 'Entry', value: fmt(entry) },
      { label: 'Initial Stop', value: fmt(sl) },
      { label: 'Reference Target', value: fmt(tp3) },
      { label: 'R:R', value: `1:${(Math.abs(tp3 - entry) / risk).toFixed(1)}` },
    ],
    mtfRows: sig.views.map((v) => ({
      label: v.label,
      detail: `${v.bias} · ${v.momentum}`,
      aligned: v.aligned,
    })),
    confluenceSummary: sig.explain?.mtf_explain || '',
    confluencePassed: sig.checks.filter((c) => c.passed).map((c) => c.label),
    confluenceMissed: sig.checks.filter((c) => !c.passed).map((c) => c.label),
    marketData: sig.metrics
      ? [
          { label: 'Timeframe', value: card.tf },
          { label: 'Session', value: card.session },
        ]
      : [],
    whySetup: sig.reasons || [],
    warnings: sig.warnings || [],
    trackRecordTitle: 'Pirate AMTS v6 Execution Model',
    trackRecordSummary: 'Analytical signal — separate from live order execution.',
    events: [],
  };

  return {
    kind: 'signal',
    ts: `bridge-${sig.id}`,
    channelId: 'pirate-bridge',
    channelName: sig.channel_name,
    signalId: sig.id,
    symbol: sig.symbol,
    name: sig.name,
    direction: sig.direction,
    grade: card.grade,
    score: card.score,
    entry,
    sl,
    tp1,
    tp2,
    tp3,
    sizeMult: card.sizeMult,
    regimeCode: card.regime,
    decimals: dec,
    pipValue: card.pipValue,
    pipUnit: card.pipUnit,
    title,
    body,
    publishedEpoch: tsSec,
    card,
    detail,
  };
}

export function tradeEventDtoToLifecycle(ev: TradeEventDto): ParsedSlackLifecycle {
  const rLabel = `${ev.r_total >= 0 ? '+' : ''}${ev.r_total.toFixed(2)}R`;
  const kind = ev.kind.toUpperCase();
  const titleMap: Record<string, string> = {
    STOP_UPDATED: ev.r_total < 0 ? `🛡️ STOP TIGHTENED · ${ev.symbol} (${rLabel})` : `📐 TRAILING STOP MOVED · ${ev.symbol} (${rLabel})`,
    BREAKEVEN: `🛡️ BREAKEVEN SECURED · ${ev.symbol} (${rLabel})`,
    PARTIAL: `💰 PARTIAL TAKEN · ${ev.symbol} (${rLabel})`,
    RUNNER: `⚡ PROFIT LOCKED · RUNNER · ${ev.symbol} (${rLabel})`,
    OPENED: `⚡ PROFIT LOCKED · STACK · ${ev.symbol} (${rLabel})`,
    CLOSED: ev.r_total > 0.01 ? `🏁 WIN · ${ev.symbol} (${rLabel})` : Math.abs(ev.r_total) <= 0.01 ? `⚖️ SCRATCH · ${ev.symbol} (${rLabel})` : `🛑 LOSS CAPPED · ${ev.symbol} (${rLabel})`,
    INVALIDATED: `⊘ SIGNAL INVALIDATED · ${ev.symbol}`,
  };
  const stageMap: Record<string, string> = {
    STOP_UPDATED: 'Signal ● ─ Entry ● ─ BE ● ─ Partial ● ─ **Trail ◉** ─ Close ○',
    BREAKEVEN: 'Signal ● ─ Entry ● ─ **BE ◉** ─ Partial ○ ─ Trail ○ ─ Close ○',
    PARTIAL: 'Signal ● ─ Entry ● ─ BE ● ─ **Partial ◉** ─ Trail ○ ─ Close ○',
    RUNNER: 'Signal ● ─ Entry ● ─ BE ● ─ Partial ● ─ **Trail ◉** ─ Close ○',
    OPENED: 'Signal ● ─ **Entry ◉** ─ BE ○ ─ Partial ○ ─ Trail ○ ─ Close ○',
    CLOSED: 'Signal ● ─ Entry ● ─ BE ● ─ Partial ● ─ Trail ● ─ **Close ◉**',
  };
  const title = titleMap[kind] || `📡 ${kind} · ${ev.symbol} (${rLabel})`;
  const body = [
    `### ${title}`,
    `**${ev.direction} · \`${ev.symbol}\`** · Result **\`${rLabel}\`**`,
    '',
    `> **Action:** ${ev.reason || `${kind} at \`${ev.price.toFixed(Math.max(2, Math.min(6, ev.decimals || 4)))}\``}  `,
    `> **Price:** \`${ev.price.toFixed(Math.max(2, Math.min(6, ev.decimals || 4)))}\` · **Live R:** \`${rLabel}\``,
    ...(stageMap[kind] ? ['', `**Stage:** ${stageMap[kind]}`] : []),
  ].join('\n');

  return {
    kind: 'lifecycle',
    ts: `bridge-ev-${ev.event_id}`,
    parentTs: `bridge-${ev.signal_id}`,
    channelId: 'pirate-bridge',
    channelName: ev.channel_name,
    title,
    kindTag: kind,
    rLabel,
    isFinal: Boolean(ev.final),
    body,
    publishedEpoch: Math.floor(ev.timestamp),
  };
}
