import { beforeEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import path from 'node:path';

vi.mock('@devvit/web/server', () => ({
  notifications: {},
  reddit: {},
  redis: {},
  settings: {},
}));

import { MARKET_CHANNELS, getChannelDef } from '../src/shared/channels.js';
import type { PulseItemDto, SignalDto, TradeEventDto } from '../src/shared/types.js';
import { BridgeClient, BridgeClientError } from '../src/server/bridgeClient.js';
import {
  FALLBACK_SLACK_CHANNEL_IDS,
  SlackRelayClient,
  SlackRelayError,
  computeLocalPositionSize,
  parseSlackMessage,
  slackToMarkdown,
} from '../src/server/slackRelay.js';
import { selectFairSignalsForTick, slackSignalToDto } from '../src/server/syncService.js';
import { signalDtoToParsedPost, tradeEventDtoToLifecycle } from '../src/server/pirateBridge.js';
import {
  appendRedditMentions,
  buildLiveFlairText,
  formatChannelDirectoryBody,
  formatLifecycleComment,
  formatLifecycleDm,
  formatPulsePost,
  formatPushAlert,
  formatSignalPostBody,
  formatSignalPostTitle,
  isImportantLifecycleEvent,
  parseAlertUsernames,
} from '../src/server/formatters.js';

// Test pure helpers without importing Devvit runtime globals directly
const GRADE_RANK: Record<string, number> = { ALL: 0, C: 1, 'C+': 2, B: 3, 'B+': 4, A: 5, 'A+': 6 };
function gradeMeetsMin(grade: string, minGrade: string): boolean {
  const floor = GRADE_RANK[minGrade.toUpperCase()] ?? 0;
  return floor === 0 || (GRADE_RANK[grade] ?? 0) >= floor;
}
function parseCommentCommand(rawBody: string): { cmd: string; args: string[] } | null {
  const firstLine = rawBody.trim().split(/\r?\n/)[0]?.trim() ?? '';
  if (!firstLine.startsWith('!')) return null;
  const parts = firstLine.slice(1).trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return null;
  const cmd = parts[0].toLowerCase();
  return [
    'scan',
    'calc',
    'status',
    'open',
    'stats',
    'edges',
    'help',
    'follow',
    'entered',
    'track',
    'notify',
    'unfollow',
    'exited',
  ].includes(cmd)
    ? { cmd, args: parts.slice(1) }
    : null;
}

const sampleSignal: SignalDto = {
  id: 'CRASH500-1700001000-LONG',
  published_epoch: 1700001900,
  symbol: 'CRASH500',
  name: 'Crash 500 Index',
  class_key: 'crash_boom',
  class_label: 'Crash / Boom',
  emoji: '💥',
  channel_name: 'crash-boom',
  decimals: 2,
  pip_value: 0.01,
  pip_unit: 'pts',
  is_forex: false,
  direction: 'LONG',
  score: 88.4,
  grade: 'A',
  triggers: ['Liquidity Sweep', 'IFVG Reclaim'],
  candle_epoch: 1700001000,
  close_epoch: 1700001900,
  bar_seconds: 900,
  timeframe: '15m',
  strategy_mode: 'v2_structure',
  edge_status: 'validated',
  net_of_costs: true,
  valid_until: 1700003700,
  session: '24/7 synthetic',
  plan: {
    entry: 4250.5,
    entry_limit: 4247.2,
    sl: 4238.0,
    tp1: 4265.5,
    tp2: 4278.0,
    tp3: 4294.25,
    risk: 12.5,
    atr: 8.2,
    tp_r: [1.2, 2.2, 3.5],
  },
  adaptation: {
    code: 'FULL_TREND',
    title: 'Full 1H + 4H Institutional Trend',
    badge: '🔥 FULL MTF TREND (v2)',
    sl_mult: 1.0,
    tp_mult: 1.2,
    size_mult: 1.0,
    partial_tp1: 0.4,
    early_be_r: null,
    trail_atr_mult: 1.5,
    horizon_bars: 96,
    summary: '15m structural trigger aligned with 1H & 4H Bullish trend.',
  },
  views: [
    { label: '15m', bias: 'Bullish', momentum: 'accelerating', squeeze: 'OFF', aligned: true },
    { label: '1h', bias: 'Bullish', momentum: 'accelerating, EMA up', squeeze: 'OFF', aligned: true },
    { label: '4h', bias: 'Bullish', momentum: 'accelerating, EMA up', squeeze: 'OFF', aligned: true },
  ],
  checks: [
    { label: 'Liquidity Sweep / Displacement', passed: true },
    { label: 'FVG / IFVG Imbalance', passed: true },
    { label: 'S/R Clean Room (>= 1.0 ATR)', passed: true },
  ],
  reasons: ['Swept 20-bar liquidity extreme and reclaimed with institutional displacement'],
  warnings: ['Spike-prone synthetic — stop-loss can experience gap slippage on spikes'],
  metrics: {
    val: 1.42,
    prev_val: 0.91,
    squeeze_state: 'OFF',
    squeeze_bars: 0,
    compression_pct: 0.35,
    atr_pct: 0.48,
    adx: 24.5,
    rsi: 58.2,
    ema_stack: 'Bullish stack (21>50>200)',
    resistance: [4290.0],
    support: [4230.0],
    range_24h_pos: 0.52,
  },
  edge_dir: {
    n: 12,
    tp1_rate: 0.67,
    win_rate: 0.67,
    avg_r: 0.34,
    shrunk_avg_r: 0.21,
    days: 9.5,
    consistent: true,
    validated: true,
  },
  explain: {
    title: 'Plain-English Breakdown',
    summary: 'Bullish setup',
    mtf_explain: 'All timeframes aligned',
    edge_explain: 'Proven edge',
    checklist: '1. Enter at market',
    warnings_text: '',
  },
};

describe('Cerynaean Hind Reddit App (r/GlvnsOrg)', () => {
  it('defines all 13 Slack-mirrored market channels with valid flair metadata', () => {
    expect(MARKET_CHANNELS).toHaveLength(13);
    expect(getChannelDef('crash-boom').flairText).toContain('#crash-boom');
    expect(getChannelDef('forex-majors').flairText).toContain('#forex-majors');
    expect(getChannelDef('unknown').id).toBe('trading');
    for (const ch of MARKET_CHANNELS) {
      expect(ch.flairText.length).toBeLessThanOrEqual(64);
      expect(ch.bgColor).toMatch(/^#[0-9A-Fa-f]{6}$/);
    }
  });

  it('validates devvit.json targets r/GlvnsOrg, slack.com allowlist, and Option A signal card entrypoints', () => {
    const raw = readFileSync(path.resolve(__dirname, '../devvit.json'), 'utf-8');
    const cfg = JSON.parse(raw);
    expect(cfg.name).toBe('cerynaean-hind');
    expect(cfg.dev.subreddit).toBe('GlvnsOrg');
    expect(cfg.permissions.http.domains).toContain('slack.com');
    expect(cfg.post.entrypoints.signal.height).toBe('regular');
    expect(cfg.post.entrypoints['signal-detail'].entry).toBe('signal-detail.html');
    expect(cfg.post.entrypoints['signal-calc'].entry).toBe('signal-calc.html');
    expect(cfg.scheduler.tasks['sync-signals'].endpoint).toBe('/internal/scheduler/sync-signals');
    expect(cfg.scheduler.tasks['sync-signals'].cron).toBe('*/2 * * * *');
    expect(cfg.settings.global.slackBotToken.isSecret).toBe(true);
    expect(cfg.settings.global.slackBotToken.defaultValue).toBeUndefined();
    expect(cfg.settings.subreddit.redditMinGrade.defaultValue).toBe('ALL');
    expect(cfg.settings.subreddit.alertUsernames.defaultValue).toBe('');
    expect(cfg.settings.subreddit.dmPositionUpdates.defaultValue).toBe(true);
    expect(cfg.settings.subreddit.mentionOnUpdates.defaultValue).toBe(true);
    const menuEndpoints = (cfg.menu?.items ?? []).map((m: { endpoint: string }) => m.endpoint);
    expect(menuEndpoints).toContain('/internal/menu/enable-alerts');
    expect(menuEndpoints).toContain('/internal/menu/disable-alerts');
  });

  it('formats Strategy v2 & v3 table-free mobile-first post title & body concisely within Reddit limits', () => {
    const title = formatSignalPostTitle(sampleSignal);
    const body = formatSignalPostBody(sampleSignal);
    expect(title.length).toBeLessThanOrEqual(300);
    expect(title).toContain('🟢 LONG');
    expect(title).not.toContain('BUY');
    expect(title).toContain('CRASH500');
    expect(title).toContain('M15');
    expect(body).toContain('🟢 LONG — Crash 500 Index');
    expect(body).not.toContain('|---');
    expect(body).not.toContain('| Zone |');
    expect(body).not.toContain('BUY');
    expect(body).not.toContain('◄');
    expect(body).not.toContain('```');
    expect(body).toContain('**📍 ENTRY · `4,250.50`**');
    expect(body).toContain('4,250.50');
    expect(body).toContain('**STOP**');
    expect(body).toContain('4,238.00');
    expect(body).toContain('**TP3**');
    expect(body).toContain('4,294.25');
    expect(body).toContain('+3.5R');
    expect(body.indexOf('**TP3**')).toBeLessThan(body.indexOf('**TP2**'));
    expect(body.indexOf('**TP2**')).toBeLessThan(body.indexOf('**TP1**'));
    expect(body.indexOf('**TP1**')).toBeLessThan(body.indexOf('**📍 ENTRY'));
    expect(body.indexOf('**📍 ENTRY')).toBeLessThan(body.indexOf('**STOP**'));
    expect(body).toContain('R:R `1:3.5`');
    expect(body).toContain('M15');
    expect(body).toContain('88/100');
    expect(body).toContain('**Entry** › BE › Lock › Trail › Exit');
    expect(body).not.toContain('Why This Setup');
    expect(body).not.toContain('Confluence');
    expect(body).not.toContain('Watch-outs');
    expect(body).not.toContain('Track Record');

    const v3Title = formatSignalPostTitle({
      ...sampleSignal,
      symbol: 'frxEURUSD',
      name: 'EUR/USD',
      direction: 'SHORT',
      timeframe: '1h',
      bar_seconds: 3600,
      strategy_mode: 'v3_regime',
      plan: {
        entry: 1.0845,
        entry_limit: 1.0845,
        sl: 1.0865,
        tp1: 1.0825,
        tp2: 1.0815,
        tp3: 1.0805,
        risk: 0.002,
        atr: 0.0014,
        tp_r: [1.0, 1.5, 2.0],
      },
      decimals: 5,
    });
    const v3Body = formatSignalPostBody({
      ...sampleSignal,
      symbol: 'frxEURUSD',
      name: 'EUR/USD',
      direction: 'SHORT',
      timeframe: '1h',
      bar_seconds: 3600,
      strategy_mode: 'v3_regime',
      plan: {
        entry: 1.0845,
        entry_limit: 1.0845,
        sl: 1.0865,
        tp1: 1.0825,
        tp2: 1.0815,
        tp3: 1.0805,
        risk: 0.002,
        atr: 0.0014,
        tp_r: [1.0, 1.5, 2.0],
      },
      decimals: 5,
    });
    expect(v3Title).toContain('🔴 SHORT');
    expect(v3Title).not.toContain('SELL');
    expect(v3Title).toContain('H1');
    expect(v3Body).toContain('H1');
    expect(v3Body).not.toContain('|---');
    expect(v3Body).not.toContain('SELL');
    expect(v3Body.indexOf('**STOP**')).toBeLessThan(v3Body.indexOf('**📍 ENTRY'));
    expect(v3Body.indexOf('**📍 ENTRY')).toBeLessThan(v3Body.indexOf('**TP1**'));
    expect(v3Body.indexOf('**TP1**')).toBeLessThan(v3Body.indexOf('**TP3**'));
  });

  it('formats every lifecycle comment cleanly without tables or ASCII art', () => {
    const baseEv: TradeEventDto = {
      event_id: 'ev1',
      signal_id: sampleSignal.id,
      timestamp: 1700002500,
      channel_name: 'crash-boom',
      symbol: 'CRASH500',
      name: 'Crash 500 Index',
      direction: 'LONG',
      kind: 'TP1',
      r_total: 0.48,
      price: 4265.5,
      final: false,
      old_sl: 4238.0,
      new_sl: 4250.5,
      old_tp: null,
      new_tp: null,
      reason: 'TP1 reached',
      entry: 4250.5,
      active_sl: 4250.5,
      tp1: 4265.5,
      tp2: 4278.0,
      tp3: 4294.25,
      stage: 1,
      bars: 3,
      horizon: 96,
      decimals: 2,
      regime_code: 'FULL_TREND',
      partial_tp1: 0.4,
      partial_tp2: 0.3,
      runner_fraction: 0.3,
    };
    for (const kind of ['TP1', 'TP2', 'TP3', 'PARAM_BE', 'PARAM_TRAIL', 'SL', 'BE', 'INVALIDATED', 'TIME']) {
      const isFinal = !['TP1', 'TP2', 'PARAM_BE', 'PARAM_TRAIL'].includes(kind);
      const md = formatLifecycleComment({ ...baseEv, kind, final: isFinal });
      expect(md).not.toContain('|---');
      expect(md).not.toContain('▕');
      expect(md).not.toContain('▰');
      expect(md).not.toContain('BUY');
      expect(md).not.toContain('SELL');
      expect(md).toContain('4,250.50');
      expect(md).toContain('›');
      expect(md).toContain('**Stage:**');
      expect(md).not.toContain('Do now:');
    }
  });

  it('formats 12-hour Market Pulse and 00:00 UTC EOD Desk Recap posts', () => {
    const eodPulse: PulseItemDto = {
      id: 'eod-2026-11-19',
      kind: 'eod_recap',
      timestamp: 1700000000,
      trading_day: '2026-11-19',
      data: {
        trading_day: '2026-11-19',
        stats: {
          n: 4,
          wins: 3,
          losses: 1,
          breakevens: 0,
          tp1_hits: 3,
          win_rate: 0.75,
          tp1_rate: 0.75,
          total_r: 2.4,
          avg_r: 0.6,
          profit_factor: 3.4,
          profit_factor_inf: false,
          max_drawdown_r: 1.0,
          best_r: 1.5,
          worst_r: -1.0,
          gross_win_r: 3.4,
          gross_loss_r: 1.0,
          current_streak: 2,
          avg_bars: 8,
          by_regime: [{ label: 'FULL_TREND', n: 4, win_rate: 0.75, total_r: 2.4, avg_r: 0.6 }],
          by_grade: [],
          by_class: [],
          top_symbols: [],
        },
        open_trades: [],
        signals_sent: 10,
        signals_filtered: 22,
        pulses_sent: 8,
      },
    };
    const eod = formatPulsePost(eodPulse);
    expect(eod.title).toContain('EOD DESK RECAP · 2026-11-19 UTC');
    expect(eod.body).toContain('+2.40R');

    const dirBody = formatChannelDirectoryBody('GlvnsOrg');
    expect(dirBody).toContain('r/GlvnsOrg');
    expect(dirBody).toContain('#crash-boom');
    expect(dirBody).toContain('#forex-majors');
    expect(dirBody).toContain('!scan <symbol>');
  });

  it('parses comment commands and enforces grade floors accurately', () => {
    expect(parseCommentCommand('!scan CRASH500')).toEqual({ cmd: 'scan', args: ['CRASH500'] });
    expect(parseCommentCommand('!calc R_100 1000 1.5')).toEqual({ cmd: 'calc', args: ['R_100', '1000', '1.5'] });
    expect(parseCommentCommand('!stats')).toEqual({ cmd: 'stats', args: [] });
    expect(parseCommentCommand('!follow')).toEqual({ cmd: 'follow', args: [] });
    expect(parseCommentCommand('!entered')).toEqual({ cmd: 'entered', args: [] });
    expect(parseCommentCommand('!unfollow')).toEqual({ cmd: 'unfollow', args: [] });
    expect(parseCommentCommand('Great trade!')).toBeNull();
    expect(parseCommentCommand('!unknown')).toBeNull();

    expect(gradeMeetsMin('A+', 'A')).toBe(true);
    expect(gradeMeetsMin('B+', 'A')).toBe(false);
    expect(gradeMeetsMin('B', 'B')).toBe(true);
    expect(gradeMeetsMin('C', 'ALL')).toBe(true);
  });

  it('BridgeClient fails cleanly when token is missing and passes Bearer header when configured', async () => {
    const noTok = new BridgeClient({ baseUrl: 'https://example.com', token: '' });
    await expect(noTok.getOverview()).rejects.toThrow(BridgeClientError);

    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ signals: [], events: [], pulses: [], server_epoch: 123 }),
    });
    vi.stubGlobal('fetch', mockFetch);
    const client = new BridgeClient({ baseUrl: 'https://deriv-squeeze-bot-production.up.railway.app', token: 'sec123' });
    const feed = await client.getFeed({ sinceEpoch: 10, minGrade: 'A' });
    expect(feed.server_epoch).toBe(123);
    expect(mockFetch).toHaveBeenCalledWith(
      'https://deriv-squeeze-bot-production.up.railway.app/api/feed?since_epoch=10&min_grade=A',
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer sec123' }),
      })
    );
    vi.unstubAllGlobals();
  });

  it('converts Slack markdown/entities, builds compact Option A Signal Card postData (<2KB), and sizes positions locally', async () => {
    expect(slackToMarkdown(':large_green_circle: *LONG* `CRASH200` &amp; 1H &gt; 4H in <#C123|crash-boom>')).toBe(
      '🟢 **LONG** `CRASH200` & 1H > 4H in #crash-boom'
    );

    const parsedSig = parseSlackMessage('crash-boom', 'C0CJWBE5E2Z', {
      ts: '1795131002.542149',
      attachments: [
        {
          blocks: [
            {
              type: 'header',
              text: { text: ':large_green_circle: LONG · Crash 200 Index  ·  Grade B+ High-Confluence  ·  Score 78/100' },
            },
            {
              type: 'context',
              elements: [
                {
                  type: 'mrkdwn',
                  text: 'Crash/Boom Index · `CRASH200` · Strategy v2 (15m) · :white_check_mark: Proven Edge · 24/7 synthetic · 00:45',
                },
              ],
            },
            {
              type: 'section',
              text: {
                text: '&gt; *:fire: Full 1H + 4H institutional trend (v2).* 15m structural trigger aligned with 1H &amp; 4H bullish flow.',
              },
            },
            {
              type: 'section',
              text: {
                text: '*Trade plan*  ·  _Liquidity Sweep + IFVG Reclaim_\n*Entry:* `5,000.00`  ·  market\n*Limit:* `4,995.50`  ·  pullback (`-4.50` · valid until 01:15 UTC)\n*SL:* `4,980.00`  ·  `-20.00` · `1.8× ATR`\n*TP1:* `5,024.00`  ·  `1.20R` (`+24.00` · bank 40%, SL → BE)\n*TP2:* `5,044.00`  ·  `2.20R` (`+44.00` · bank 30%, SL → TP1)',
              },
            },
            {
              type: 'section',
              text: { text: '*Risk & sizing*' },
              fields: [
                { type: 'mrkdwn', text: '*Risk per unit*\n`20.00` (0.40%)' },
                { type: 'mrkdwn', text: '*Horizon*\n`24h`' },
              ],
            },
            {
              type: 'section',
              text: { text: '*Confluence · 8 of 9 passed*\n:white_check_mark: Liquidity Sweep · IFVG Imbalance' },
            },
            {
              type: 'section',
              text: { text: '*Why this setup*\n• Swept 20-bar liquidity extreme\n• Reclaimed opposing FVG' },
            },
            {
              type: 'actions',
              elements: [
                {
                  action_id: 'signal_track_entry',
                  value: JSON.stringify({
                    id: 'CRASH200-1795130100-LONG',
                    sym: 'CRASH200',
                    name: 'Crash 200 Index',
                    dir: 'LONG',
                    e: 5000,
                    sl: 4980,
                    t1: 5024,
                    t2: 5044,
                    t3: 5070,
                    sm: 1.0,
                    g: 'B+',
                    rc: 'FULL_TREND',
                    dec: 2,
                    pv: 0.01,
                    pu: 'pts',
                  }),
                },
              ],
            },
          ],
        },
      ],
    });
    expect(parsedSig?.kind).toBe('signal');
    if (parsedSig?.kind === 'signal') {
      expect(parsedSig.symbol).toBe('CRASH200');
      expect(parsedSig.grade).toBe('B+');
      expect(parsedSig.score).toBe(78);
      expect(parsedSig.title).toContain('🟢 LONG · Crash 200 Index (CRASH200) · M15');
      expect(parsedSig.title).not.toContain('BUY');
      expect(parsedSig.card.kind).toBe('signal');
      expect(parsedSig.card.trigger).toBe('Liquidity Sweep + IFVG Reclaim');
      expect(parsedSig.card.limit).toBe(4995.5);
      expect(parsedSig.card.atrMult).toBe('1.8× ATR');
      expect(parsedSig.card.confluence).toBe('8/9 Passed');
      expect(parsedSig.card.edge).toBe('✅ Proven Edge');
      expect(parsedSig.card.horizon).toBe('24h');
      expect(parsedSig.detail.whySetup).toHaveLength(2);
      // Must fit comfortably under Devvit's 2 KB postData limit
      expect(JSON.stringify(parsedSig.card).length).toBeLessThan(1800);
    }

    // Regression check: "Unvalidated Edge" must NOT falsely match "Validated" as Proven Edge,
    // MTF details must not duplicate status pills, missed confluence must not repeat "Missed:", and long triggers must not clip
    const unvalSig = parseSlackMessage('jump-indices', 'C0CK3GTA76V', {
      ts: '1795131500.000001',
      attachments: [
        {
          blocks: [
            { type: 'header', text: { text: ':red_circle: SHORT · Jump 100 Index · Grade A · Score 82/100' } },
            {
              type: 'context',
              elements: [
                {
                  type: 'mrkdwn',
                  text: 'Jump Index · `JD100` · Strategy v2 (15m) · :warning: Unvalidated Edge · 24/7 synthetic · 00:45',
                },
              ],
            },
            {
              type: 'section',
              text: { text: '*Trade plan*  ·  _Liquidity Sweep + FVG Displacement + IFVG Reclaim_' },
            },
            {
              type: 'section',
              text: {
                text: '*Timeframe alignment*\n:red_circle: *15m Trigger* · Bearish, accelerating · :warning: *Opposing*\n:large_green_circle: *1H Trend* · Bullish, EMA up · :white_check_mark: Aligned',
              },
            },
            {
              type: 'section',
              text: {
                text: '*Confluence · 8 of 9 passed*\n:white_check_mark: Liquidity Sweep\n:white_small_square: Missed: 15m Momentum Accelerating',
              },
            },
            {
              type: 'actions',
              elements: [
                {
                  action_id: 'signal_track_entry',
                  value: JSON.stringify({
                    id: 'JD100-1795131500-SHORT',
                    sym: 'JD100',
                    name: 'Jump 100 Index',
                    dir: 'SHORT',
                    e: 50000,
                    sl: 50200,
                    t1: 49760,
                    t2: 49560,
                    t3: 49300,
                    sm: 0.85,
                    g: 'A',
                    rc: 'HTF_PULLBACK',
                    dec: 2,
                    pv: 0.01,
                    pu: 'pts',
                  }),
                },
              ],
            },
          ],
        },
      ],
    });
    expect(unvalSig?.kind).toBe('signal');
    if (unvalSig?.kind === 'signal') {
      expect(unvalSig.card.edge).toBe('⚠️ Unvalidated Edge');
      expect(unvalSig.card.trigger).toBe('Liquidity Sweep + FVG Displacement + IFVG Reclaim');
      expect(unvalSig.detail.mtfRows[0].detail).toBe('Bearish, accelerating');
      expect(unvalSig.detail.mtfRows[1].detail).toBe('Bullish, EMA up');
      expect(unvalSig.detail.confluenceMissed).toEqual(['15m Momentum Accelerating']);
      // Verify concise table-free mobile-first Reddit post body
      expect(unvalSig.body).not.toContain('|---');
      expect(unvalSig.body).not.toContain('SELL');
      expect(unvalSig.body).toContain('**📍 ENTRY');
      expect(unvalSig.body).toContain('**STOP**');
      expect(unvalSig.body).toContain('**TP3**');
      expect(unvalSig.body).toContain('1:3.5');
      expect(unvalSig.body).toContain('M15');
      expect(unvalSig.body).not.toContain('### 🪜 Profit & Protection Ladder');
      expect(unvalSig.body).not.toContain('### ⚡ 15m Scalp Readout');
      expect(unvalSig.body).not.toContain('### 🧭 Multi-Timeframe Alignment');
      expect(unvalSig.body).not.toContain('Why This Setup');
      expect(unvalSig.body).not.toContain('Confluence');
      expect(unvalSig.body).not.toContain('Track Record');
      expect(unvalSig.body).not.toContain('Watch-outs');
      expect(unvalSig.body).not.toContain('```');
    }

    // Verify native Python 15m Scalping Slack card + plain-text ladder + lifecycle reply parsing
    const pyScalp = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
      ts: '1795565727.906759',
      blocks: [
        { type: 'header', text: { type: 'plain_text', text: '🟢 LONG  ·  Volatility 100 Index (15m Scalp)' } },
        {
          type: 'context',
          elements: [{ type: 'mrkdwn', text: '🏷️ `R_100`  ·  ⚡ `15m Scalp`  ·  📈 #volatility-indices  ·  ⏰ 02:25 UTC  ·  🆔 `TRD-SCALP1`' }],
        },
        { type: 'section', text: { type: 'mrkdwn', text: '🔥 B+  ⭐⭐⭐⭐☆  ·  *78/100*\n🚀 Expansion Trend  ·  💥 15m Squeeze Breakout' } },
        {
          type: 'section',
          text: { type: 'mrkdwn', text: '*🎯 SCALP EXECUTION PLAN*' },
          fields: [
            { type: 'mrkdwn', text: '*📍 Entry*\n`1,653.50`' },
            { type: 'mrkdwn', text: '*🛡️ Stop Loss*\n`1,622.00` (1.90%)' },
            { type: 'mrkdwn', text: '*⚖️ Risk*\n`1.00%` equity' },
            { type: 'mrkdwn', text: '*⏱️ Monitor*\n`15m` · Live until close' },
          ],
        },
        {
          type: 'section',
          text: {
            type: 'mrkdwn',
            text: '*🪜 PROFIT & PROTECTION LADDER*\n🔐 *Breakeven* (+0.50R) ➜ `1,669.25` · Move stop to entry (+0.05R)\n🔒 *Profit Lock* (+1.00R) ➜ `1,685.00` · Lock +0.45R floor\n📐 *Dynamic Trail* (+1.50R) ➜ `1,700.75` · Trail momentum wave\n🚀 *Runner Mode* (+2.00R) ➜ `1,716.50` · Let trend run free',
          },
        },
        {
          type: 'section',
          text: {
            type: 'mrkdwn',
            text: '*⚡ 15m SCALP READOUT*  (4/6 checks)\n⚪ Squeeze Released  ·  🟢 Lime (Surging Up)  ·  `val` `+7.1658`  ·  Strength `0.84`  ·  💥 Fired\n✅ Squeeze Release / Expansion Active\n✅ Strong 15m Squeeze Momentum',
          },
        },
        {
          type: 'context',
          elements: [{ type: 'mrkdwn', text: '📒 First recorded 15m setup  ·  ⚠️ Not financial advice' }],
        },
      ],
    });
    expect(pyScalp?.kind).toBe('signal');
    if (pyScalp?.kind === 'signal') {
      expect(pyScalp.symbol).toBe('R_100');
      expect(pyScalp.direction).toBe('LONG');
      expect(pyScalp.grade).toBe('B+');
      expect(pyScalp.score).toBe(78);
      expect(pyScalp.entry).toBeCloseTo(1653.5, 2);
      expect(pyScalp.sl).toBeCloseTo(1622.0, 2);
      expect(pyScalp.body).not.toContain('|---');
      expect(pyScalp.body).toContain('**📍 ENTRY');
      expect(pyScalp.body).toContain('M15');
      expect(pyScalp.body).not.toContain('Scalp Readout');
      expect(pyScalp.body).not.toContain('```');
    }

    const pyWin = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
      ts: '1795566637.788739',
      thread_ts: '1795565727.906759',
      blocks: [
        { type: 'section', text: { type: 'mrkdwn', text: '*🎉 WIN · +1.71R*  ·  🟢 LONG `R_100`\n📐 Trailing stop hit' } },
        { type: 'section', text: { type: 'mrkdwn', text: '> 💡 Clean execution: profits banked. 🥂' } },
      ],
    });
    expect(pyWin?.kind).toBe('lifecycle');
    if (pyWin?.kind === 'lifecycle') {
      expect(pyWin.isFinal).toBe(true);
      expect(pyWin.rLabel).toBe('+1.71R');
    }

    const parsedEv = parseSlackMessage('crash-boom', 'C0CJWBE5E2Z', {
      ts: '1795131901.276179',
      thread_ts: '1795131002.542149',
      subtype: 'thread_broadcast',
      attachments: [
        {
          blocks: [
            { type: 'header', text: { text: ':dart: TP1 HIT · Bank 40% and move stop to breakeven' } },
            { type: 'section', text: { text: 'Realized +0.48R so far.' } },
          ],
        },
      ],
    });
    expect(parsedEv?.kind).toBe('lifecycle');
    if (parsedEv?.kind === 'lifecycle') {
      expect(parsedEv.parentTs).toBe('1795131002.542149');
      expect(parsedEv.kindTag).toBe('TP1');
      expect(parsedEv.rLabel).toBe('+0.48R');
      expect(parsedEv.isFinal).toBe(false);
    }

    const parsedPulse = parseSlackMessage('trading', 'C09C9FGM8QY', {
      ts: '1795122006.861489',
      blocks: [
        { type: 'header', text: { text: ':globe_with_meridians: DERIV MARKET PULSE  ·  12-Hour Desk Brief (1/2)' } },
        { type: 'section', text: { text: '*Breadth:* 42 bull / 43 bear' } },
      ],
    });
    expect(parsedPulse?.kind).toBe('pulse');
    if (parsedPulse?.kind === 'pulse') {
      expect(parsedPulse.isEod).toBe(false);
      expect(parsedPulse.title).toContain('🌐 DERIV MARKET PULSE');
    }

    const sized = computeLocalPositionSize({
      entry: 5000,
      sl: 4980,
      tp1: 5024,
      tp2: 5044,
      tp3: 5070,
      equity: 1000,
      riskPct: 1.0,
      sizeMult: 1.0,
    });
    expect(sized.risk_amount).toBeCloseTo(10, 4);
    expect(sized.units).toBeCloseTo(0.5, 4);
    expect(sized.tp1_profit).toBeCloseTo(12, 4);

    const noTok = new SlackRelayClient('');
    await expect(noTok.discoverChannels()).rejects.toThrow(SlackRelayError);
  });

  it('parses broadcasted management and early-warning thread replies as non-final lifecycle updates', () => {
    const cases = [
      {
        header: '*🛡️ BREAKEVEN SECURED*  ·  🟢 LONG `R_100`\n`▰▰▱▱▱▱▱▱▱▱`  *+0.55R*',
        tag: 'BREAKEVEN',
      },
      {
        header: '*⚠️ RISK WARNING · DRAWDOWN*  ·  🟢 LONG `R_100`\n📉 Live PnL *-0.55R*  ·  📏 Buffer to Stop `0.45R`',
        tag: 'RISK WARNING',
      },
      {
        header: '*🚨 DANGER ZONE · NEAR STOP*  ·  🟢 LONG `R_100`\n📉 Live PnL *-0.80R*  ·  📏 Buffer to Stop `0.20R`',
        tag: 'DANGER ZONE',
      },
      {
        header: '*⚠️ REVERSAL WARNING · MOMENTUM SHIFT*  ·  🟢 LONG `R_100`\n📉 Live PnL *+0.10R*  ·  📏 Buffer to Stop `1.10R`',
        tag: 'REVERSAL WARNING',
      },
      {
        header: '*🚨 EXIT WARNING · STRONG REVERSAL*  ·  🟢 LONG `R_100`\n📉 Live PnL *-0.15R*  ·  📏 Buffer to Stop `0.85R`',
        tag: 'EXIT WARNING',
      },
      {
        header: '*⚠️ MOMENTUM WARNING · FADING*  ·  🟢 LONG `R_100`\n📉 Live PnL *+0.20R*  ·  📏 Buffer to Stop `1.20R`',
        tag: 'MOMENTUM WARNING',
      },
    ];

    for (let i = 0; i < cases.length; i++) {
      const c = cases[i];
      const parsed = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
        ts: `179557000${i}.000100`,
        thread_ts: '1795565727.906759',
        subtype: 'thread_broadcast',
        blocks: [
          { type: 'section', text: { type: 'mrkdwn', text: c.header } },
          { type: 'section', text: { type: 'mrkdwn', text: '> 💡 Watch protective stop closely.' } },
        ],
      });
      expect(parsed?.kind).toBe('lifecycle');
      if (parsed?.kind === 'lifecycle') {
        expect(parsed.isFinal).toBe(false);
        expect(parsed.parentTs).toBe('1795565727.906759');
        expect(parsed.kindTag).toBe(c.tag);
      }
    }
  });

  it('formats Reddit mentions (max 3), live post flairs, DM alerts, and push alerts cleanly', () => {
    expect(parseAlertUsernames('u/Gelvinus, /u/trader_one, gelvinus; cerynaean-hind, bad!name, TraderTwo')).toEqual([
      'Gelvinus',
      'trader_one',
      'TraderTwo',
    ]);

    expect(buildLiveFlairText('📈 #volatility-indices', 'RISK WARNING', '-0.55R')).toBe(
      '📈 #volatility-indices · RISK WARNING (-0.55R)'
    );
    expect(buildLiveFlairText('📈 #volatility-indices', 'TRAILING STOP MOVED', '+1.50R').length).toBeLessThanOrEqual(64);

    const mentioned = appendRedditMentions('### ⚠️ RISK WARNING', ['u/Gelvinus', 'gelvinus', 'u2', 'u3', 'u4']);
    expect(mentioned).toContain('u/Gelvinus · u/u2 · u/u3');
    expect(mentioned).not.toContain('u/u4');
    expect(appendRedditMentions('### ⚠️ RISK WARNING', [])).toBe('### ⚠️ RISK WARNING');

    const dm = formatLifecycleDm({
      subredditName: 'GlvnsOrg',
      postId: 't3_abc123',
      commentId: 't1_xyz789',
      title: 'LONG Volatility 100 Index (R_100)',
      kindTag: 'RISK WARNING',
      rLabel: '-0.55R',
      body: '### ⚠️ RISK WARNING\nWatch stop closely.',
    });
    expect(dm.subject.length).toBeLessThanOrEqual(100);
    expect(dm.subject).toContain('[r/GlvnsOrg] RISK WARNING (-0.55R)');
    expect(dm.text).toContain('https://www.reddit.com/r/GlvnsOrg/comments/abc123/_/xyz789/');
    expect(dm.text).toContain('!unfollow');

    const push = formatPushAlert({
      title: 'LONG Volatility 100 Index (R_100)',
      kindTag: 'DANGER ZONE',
      rLabel: '-0.80R',
      body: '### 🚨 DANGER ZONE\n> 💡 **Watch stop**\n`1,622.00`',
    });
    expect(push.title.length).toBeLessThanOrEqual(100);
    expect(push.body.length).toBeLessThanOrEqual(200);
    expect(push.body).not.toContain('###');
    expect(push.body).not.toContain('`');

    expect(isImportantLifecycleEvent('BREAKEVEN SECURED', false)).toBe(true);
    expect(isImportantLifecycleEvent('RISK WARNING', false)).toBe(true);
    expect(isImportantLifecycleEvent('DANGER ZONE', false)).toBe(true);
    expect(isImportantLifecycleEvent('REVERSAL WARNING', false)).toBe(true);
    expect(isImportantLifecycleEvent('EXIT WARNING', false)).toBe(true);
    expect(isImportantLifecycleEvent('UPDATE', true)).toBe(true);
    expect(isImportantLifecycleEvent('UPDATE', false)).toBe(false);
    expect(isImportantLifecycleEvent('HOLD', false)).toBe(false);
    expect(isImportantLifecycleEvent('MOMENTUM WARNING', false)).toBe(false);
  });

  it('preserves (1s) volatility index naming on Slack relay and parses TREND WEAKENING updates', () => {
    const headers = [
      { hdr: '🟢 LONG  ·  Volatility 15 (1s) Index (1HZ15V)  ·  5m Scalp', tf: '5m' },
      { hdr: '🟢 LONG  ·  Volatility 15 (1s) Index (15m Scalp)', tf: '15m' },
    ];
    for (const { hdr, tf } of headers) {
      const parsed = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
        ts: '1795571000.000100',
        blocks: [
          { type: 'header', text: { type: 'plain_text', text: hdr } },
          {
            type: 'context',
            elements: [{ type: 'mrkdwn', text: `🏷️ \`1HZ15V\`  ·  ⚡ \`${tf} Scalp\`  ·  📈 #volatility-indices  ·  ⏰ 12:00 UTC  ·  🆔 \`TRD-1S15\`` }],
          },
          { type: 'section', text: { type: 'mrkdwn', text: '🔥 B+  ⭐⭐⭐⭐☆  ·  *78/100*\n🚀 Expansion Trend' } },
          {
            type: 'section',
            text: { type: 'mrkdwn', text: '*🎯 SCALP EXECUTION PLAN*' },
            fields: [
              { type: 'mrkdwn', text: '*📍 Entry*\n`2,450.00`' },
              { type: 'mrkdwn', text: '*🛡️ Stop Loss*\n`2,430.00` (0.82%)' },
              { type: 'mrkdwn', text: '*⚖️ Risk*\n`1.00%` equity' },
            ],
          },
          {
            type: 'section',
            text: {
              type: 'mrkdwn',
              text: '*🪜 PROFIT & PROTECTION LADDER*\n🔐 *Breakeven* (+0.50R) ➜ `2,460.00`\n🔒 *Profit Lock* (+1.00R) ➜ `2,470.00`',
            },
          },
        ],
      });
      expect(parsed?.kind).toBe('signal');
      if (parsed?.kind === 'signal') {
        expect(parsed.symbol).toBe('1HZ15V');
        expect(parsed.name).toBe('Volatility 15 (1s) Index');
        expect(parsed.card.tf).toBe(tf);
        expect(parsed.body).toContain(`\`M${tf.replace(/\D/g, '')}\``);
        expect(parsed.title).toContain('Volatility 15 (1s) Index (1HZ15V)');
      }
    }

    const otherAssets = [
      { sym: 'stpRNG2', raw: 'Step 200', expected: 'Step Index 200', ch: 'step-indices' },
      { sym: 'BOOM150N', raw: 'Boom 150N', expected: 'Boom 150 Index', ch: 'crash-boom' },
      { sym: 'frxXAUUSD', raw: 'Gold / USD', expected: 'Gold/USD', ch: 'metals' },
      { sym: 'OTC_NDX', raw: 'US Tech 100', expected: 'US Tech 100', ch: 'stock-indices' },
    ];
    for (const item of otherAssets) {
      const parsed = parseSlackMessage(item.ch, 'C0TEST', {
        ts: '1795572000.000100',
        blocks: [
          { type: 'header', text: { type: 'plain_text', text: `🟢 LONG  ·  ${item.raw} (${item.sym})  ·  5m Scalp` } },
          {
            type: 'context',
            elements: [{ type: 'mrkdwn', text: `🏷️ \`${item.sym}\`  ·  ⚡ \`5m Scalp\`  ·  ⏰ 12:00 UTC  ·  🆔 \`TRD-${item.sym}\`` }],
          },
          {
            type: 'section',
            text: { type: 'mrkdwn', text: '*🎯 SCALP EXECUTION PLAN*' },
            fields: [
              { type: 'mrkdwn', text: '*📍 Entry*\n`100.00`' },
              { type: 'mrkdwn', text: '*🛡️ Stop Loss*\n`98.00` (2.00%)' },
            ],
          },
        ],
      });
      expect(parsed?.kind).toBe('signal');
      if (parsed?.kind === 'signal') {
        expect(parsed.name).toBe(item.expected);
        expect(parsed.card.tf).toBe('5m');
      }
    }

    const weakEv = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
      ts: '1795571050.000100',
      thread_ts: '1795571000.000100',
      subtype: 'thread_broadcast',
      blocks: [
        {
          type: 'section',
          text: {
            type: 'mrkdwn',
            text: '*🟡 TREND WEAKENING · MOMENTUM FADING*  ·  🟢 LONG · Volatility 15 (1s) Index (`1HZ15V`)\n📉 Live PnL *+0.65R*  ·  📏 Buffer to Stop `0.60R`',
          },
        },
        { type: 'section', text: { type: 'mrkdwn', text: '> 💡 Histogram shifted from bright to dark.' } },
      ],
    });
    expect(weakEv?.kind).toBe('lifecycle');
    if (weakEv?.kind === 'lifecycle') {
      expect(weakEv.isFinal).toBe(false);
      expect(weakEv.kindTag).toBe('TREND WEAKENING');
    }
  });

  it('round-trips new institutional Python Slack signal, lifecycle, warning, and close blocks cleanly', () => {
    const proSignal = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
      ts: '1795580000.000100',
      blocks: [
        {
          type: 'header',
          text: { type: 'plain_text', text: '🟢 BUY · LONG  ·  Volatility 100 Index (R_100)  ·  M5' },
        },
        {
          type: 'context',
          elements: [
            {
              type: 'mrkdwn',
              text: '🏷️ `R_100`  ·  ⏱️ `M5`  ·  🔥 B+ (`78/100`)  ·  ⏰ 13:15 UTC  ·  🆔 `TRD-PRO1`',
            },
          ],
        },
        { type: 'divider' },
        {
          type: 'section',
          fields: [
            { type: 'mrkdwn', text: '*📍 Entry*\n`1,653.50`' },
            { type: 'mrkdwn', text: '*🛡️ Stop Loss*\n`1,622.00` (-1.90%)' },
            { type: 'mrkdwn', text: '*🎯 Est. Take Profit*\n`1,716.50`' },
            { type: 'mrkdwn', text: '*⚖️ Risk / Reward*\n`1 : 2.0`' },
            { type: 'mrkdwn', text: '*⏱️ Timeframe*\n`M5`' },
            { type: 'mrkdwn', text: '*⚡ Signal Strength*\n🔥 B+ (`78/100`)' },
          ],
        },
        {
          type: 'section',
          text: {
            type: 'mrkdwn',
            text: '*🎯 Targets (Est.)*\nTP1 `1,685.00` (1.0R) · TP2 `1,700.75` (1.5R) · TP3 `1,716.50` (2.0R)\n`🔴 SL 1,622.00 ━━━ 📍 1,653.50 ━━━ 🎯 1,716.50`',
          },
        },
        {
          type: 'context',
          elements: [{ type: 'mrkdwn', text: '📡 Live position health updates post in this thread' }],
        },
      ],
    });
    expect(proSignal?.kind).toBe('signal');
    if (proSignal?.kind === 'signal') {
      expect(proSignal.symbol).toBe('R_100');
      expect(proSignal.name).toBe('Volatility 100 Index');
      expect(proSignal.grade).toBe('B+');
      expect(proSignal.score).toBe(78);
      expect(proSignal.card.tf).toBe('5m');
      expect(proSignal.title).toBe('🟢 LONG · Volatility 100 Index (R_100) · M5 · 🔥 B+');
      expect(proSignal.body).not.toContain('|---');
      expect(proSignal.body).not.toContain('BUY');
      expect(proSignal.body).toContain('**TP3**');
      expect(proSignal.body).toContain('1,716.50');
      expect(proSignal.body).toContain('+2.0R');
      expect(proSignal.body).toContain('1:2.0');
    }

    // Signal-Ticket color-bar attachment with closed PRICE LADDER box (LONG multi-target)
    const ticketLong = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
      ts: '1795580500.000100',
      attachments: [
        {
          color: '#16C784',
          blocks: [
            { type: 'header', text: { type: 'plain_text', text: '🟢 BUY · LONG  ·  Volatility 100 Index (R_100)  ·  M5' } },
            { type: 'context', elements: [{ type: 'mrkdwn', text: '🏷️ `R_100`  ·  ⏱️ `M5`  ·  🏆 A (`86/100`)  ·  ⏰ 15:58 UTC  ·  🆔 `TICKET-1`' }] },
            { type: 'section', text: { type: 'mrkdwn', text: '🟥🟥🟥🟥🟥🟥🟩🟩🟩🟩🟩🟩🟩🟩🟩🟩🟩🟩\n*RISK 1R*  ▸  *REWARD 2.0R*   ·   `▰▰▰▰▰▰▰▰▰▱`' } },
            {
              type: 'section',
              text: {
                type: 'mrkdwn',
                text: [
                  '```',
                  '╭─ PRICE LADDER · EST. TARGETS ──────╮',
                  '│ ▲ TP3      1,716.50         +2.0R │',
                  '│ ▲ TP2      1,700.75         +1.5R │',
                  '│ ▲ TP1      1,685.00         +1.0R │',
                  '├───────────────────────────────────┤',
                  '│ ▸ ENTRY    1,653.50           MKT │',
                  '├───────────────────────────────────┤',
                  '│ ✕ STOP     1,622.00  -1.0R · 1.91%│',
                  '╰───────────────────────────────────╯',
                  '```',
                  '🛑 `━━━━━━┿━━━━━━━━━━━━━━🎯` 🎯',
                ].join('\n'),
              },
            },
            { type: 'context', elements: [{ type: 'mrkdwn', text: '📡 Live updates in this thread  ·  Est. targets · exits managed dynamically  ·  📈 #volatility-indices' }] },
          ],
        },
      ],
    });
    expect(ticketLong?.kind).toBe('signal');
    if (ticketLong?.kind === 'signal') {
      expect(ticketLong.symbol).toBe('R_100');
      expect(ticketLong.grade).toBe('A');
      expect(ticketLong.score).toBe(86);
      expect(ticketLong.entry).toBeCloseTo(1653.5, 2);
      expect(ticketLong.sl).toBeCloseTo(1622.0, 2);
      expect(ticketLong.tp3).toBeCloseTo(1716.5, 2);
      expect(ticketLong.body).toContain('🟢 LONG — Volatility 100 Index');
      expect(ticketLong.body).not.toContain('|---');
      expect(ticketLong.body).not.toContain('BUY');
      expect(ticketLong.body).toContain('**TP3**');
      expect(ticketLong.body).toContain('1,716.50');
      expect(ticketLong.body).toContain('+2.0R');
      expect(ticketLong.body).toContain('Est. targets · exits managed dynamically');
    }

    // Signal-Ticket color-bar attachment with single fixed TARGET (SHORT)
    const ticketShort = parseSlackMessage('forex-majors', 'C0FXTEST', {
      ts: '1795580600.000100',
      attachments: [
        {
          color: '#EA3943',
          blocks: [
            { type: 'header', text: { type: 'plain_text', text: '🔴 SELL · SHORT  ·  EUR/USD (frxEURUSD)  ·  M15' } },
            { type: 'context', elements: [{ type: 'mrkdwn', text: '🏷️ `frxEURUSD`  ·  ⏱️ `M15`  ·  ⏰ 16:00 UTC  ·  🆔 `TICKET-2`' }] },
            {
              type: 'section',
              text: {
                type: 'mrkdwn',
                text: [
                  '```',
                  '╭─ PRICE LADDER ─────────────────────╮',
                  '│ ✕ STOP      1.08650  -1.0R · 0.18% │',
                  '├────────────────────────────────────┤',
                  '│ ▸ ENTRY     1.08450           MKT  │',
                  '├────────────────────────────────────┤',
                  '│ ▼ TARGET    1.08050         +2.0R  │',
                  '╰────────────────────────────────────╯',
                  '```',
                ].join('\n'),
              },
            },
          ],
        },
      ],
    });
    expect(ticketShort?.kind).toBe('signal');
    if (ticketShort?.kind === 'signal') {
      expect(ticketShort.direction).toBe('SHORT');
      expect(ticketShort.decimals).toBe(5);
      expect(ticketShort.body).not.toContain('|---');
      expect(ticketShort.body).not.toContain('SELL');
      expect(ticketShort.body).toContain('**TARGET**');
      expect(ticketShort.body).toContain('1.08050');
      expect(ticketShort.body).toContain('+2.0R');
      expect(ticketShort.body).toContain('Fixed target');
      expect(ticketShort.body).not.toContain('TP3');
    }

    const proWarn = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
      ts: '1795580100.000100',
      thread_ts: '1795580000.000100',
      subtype: 'thread_broadcast',
      blocks: [
        {
          type: 'section',
          text: {
            type: 'mrkdwn',
            text: '*⚠️ RISK WARNING · DRAWDOWN*  ·  🟢 LONG · Volatility 100 Index (`R_100`)\n`▓▓▓▓▓░░░░░`  *-0.55R*  ·  🟠 PRESSURE  ·  Buffer `0.45R`',
          },
        },
        {
          type: 'section',
          fields: [
            { type: 'mrkdwn', text: '*💹 Current*\n`1,636.18` (-0.55R)' },
            { type: 'mrkdwn', text: '*🛡️ Protective SL*\n`1,622.00` (-1.00R)' },
          ],
        },
        { type: 'context', elements: [{ type: 'mrkdwn', text: '🆔 `TRD-PRO1`  ·  Active' }] },
      ],
    });
    expect(proWarn?.kind).toBe('lifecycle');
    if (proWarn?.kind === 'lifecycle') {
      expect(proWarn.isFinal).toBe(false);
      expect(proWarn.kindTag).toBe('RISK WARNING');
      expect(proWarn.body).not.toContain('|---');
      expect(proWarn.body).toContain('> **💹 Current:**');
      expect(proWarn.body).toContain('> **🛡️ Protective SL:**');
    }

    const proClose = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
      ts: '1795580200.000100',
      thread_ts: '1795580000.000100',
      subtype: 'thread_broadcast',
      blocks: [
        {
          type: 'section',
          text: { type: 'mrkdwn', text: '*🏆 WIN · +1.71R*  ·  🟢 LONG · Volatility 100 Index (`R_100`)\n📐 Trailing stop hit' },
        },
        {
          type: 'section',
          fields: [
            { type: 'mrkdwn', text: '*💰 Result*\n*+1.71R*' },
            { type: 'mrkdwn', text: '*📍 Entry ➜ 🏁 Exit*\n`1,653.50` ➜ `1,707.52`' },
          ],
        },
        { type: 'context', elements: [{ type: 'mrkdwn', text: '🏁 Closed  ·  🆔 `TRD-PRO1`' }] },
      ],
    });
    expect(proClose?.kind).toBe('lifecycle');
    if (proClose?.kind === 'lifecycle') {
      expect(proClose.isFinal).toBe(true);
      expect(proClose.rLabel).toBe('+1.71R');
      expect(proClose.body).not.toContain('|---');
      expect(proClose.body).toContain('> **💰 Result:** **+1.71R**');
      expect(proClose.body).toContain('> **📍 Entry ➜ 🏁 Exit:**');
    }
  });

  it('round-trips table-free rich_text_quote Slack Block Kit payloads across all lifecycle archetypes and scrubs shortcodes', () => {
    const chronoLong = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
      ts: '1795600000.000100',
      attachments: [
        {
          color: '#00D68F',
          blocks: [
            { type: 'header', text: { type: 'plain_text', text: 'LONG · Volatility 100 Index (R_100)' } },
            {
              type: 'rich_text',
              elements: [
                {
                  type: 'rich_text_section',
                  elements: [
                    { type: 'tag', text: 'LONG', color: 'green', style: { bold: true } },
                    { type: 'text', text: ' ' },
                    { type: 'tag', text: 'M5', color: 'blue', style: { bold: true } },
                    { type: 'text', text: ' ' },
                    { type: 'tag', text: 'A · 88/100', color: 'yellow', style: { bold: true } },
                    { type: 'text', text: ' ' },
                    { type: 'tag', text: 'R:R 1:2.0', color: 'indigo' },
                    { type: 'text', text: ' ' },
                    { type: 'tag', text: 'Est. Targets', color: 'gray' },
                    { type: 'text', text: '  16:26 UTC', style: { italic: true } },
                  ],
                },
                {
                  type: 'rich_text_quote',
                  elements: [
                    { type: 'tag', text: 'TP3', color: 'green', style: { bold: true } },
                    { type: 'text', text: ' ' },
                    { type: 'text', text: '1,716.50', style: { bold: true, code: true } },
                    { type: 'text', text: '  +2.0R · +3.81% · Runner\n' },
                    { type: 'tag', text: 'TP2', color: 'green' },
                    { type: 'text', text: ' ' },
                    { type: 'text', text: '1,700.75', style: { bold: true, code: true } },
                    { type: 'text', text: '  +1.5R · +2.86% · Trail\n' },
                    { type: 'tag', text: 'TP1', color: 'green' },
                    { type: 'text', text: ' ' },
                    { type: 'text', text: '1,685.00', style: { bold: true, code: true } },
                    { type: 'text', text: '  +1.0R · +1.91% · Lock\n' },
                    { type: 'tag', text: 'ENTRY', color: 'blue', style: { bold: true } },
                    { type: 'text', text: ' ' },
                    { type: 'text', text: '1,653.50', style: { bold: true, code: true } },
                    { type: 'text', text: '  Market\n' },
                    { type: 'tag', text: 'STOP', color: 'red', style: { bold: true } },
                    { type: 'text', text: ' ' },
                    { type: 'text', text: '1,622.00', style: { bold: true, code: true } },
                    { type: 'text', text: '  -1.0R · -1.91%' },
                  ],
                },
              ],
            },
            {
              type: 'context',
              elements: [{ type: 'mrkdwn', text: '*Entry* › BE › Lock › Trail › Exit · Live updates in thread · 📈 #volatility-indices · ID: `CHRONO-1`' }],
            },
          ],
        },
      ],
    });
    expect(chronoLong?.kind).toBe('signal');
    if (chronoLong?.kind === 'signal') {
      expect(chronoLong.symbol).toBe('R_100');
      expect(chronoLong.name).toBe('Volatility 100 Index');
      expect(chronoLong.direction).toBe('LONG');
      expect(chronoLong.grade).toBe('A');
      expect(chronoLong.score).toBe(88);
      expect(chronoLong.signalId).toBe('CHRONO-1');
      expect(chronoLong.entry).toBeCloseTo(1653.5, 2);
      expect(chronoLong.sl).toBeCloseTo(1622.0, 2);
      expect(chronoLong.tp3).toBeCloseTo(1716.5, 2);
      expect(chronoLong.body).toContain('🟢 LONG — Volatility 100 Index');
      expect(chronoLong.body).not.toContain('|---');
      expect(chronoLong.body).not.toContain('BUY');
      expect(chronoLong.body).toContain('**TP3**');
    }

    const chronoShort = parseSlackMessage('forex-majors', 'C0FXTEST', {
      ts: '1795600100.000100',
      attachments: [
        {
          color: '#FF4D6A',
          blocks: [
            { type: 'header', text: { type: 'plain_text', text: 'SHORT · EUR/USD (frxEURUSD)' } },
            {
              type: 'rich_text',
              elements: [
                {
                  type: 'rich_text_section',
                  elements: [
                    { type: 'tag', text: 'SHORT', color: 'red', style: { bold: true } },
                    { type: 'text', text: ' ' },
                    { type: 'tag', text: 'M15', color: 'blue', style: { bold: true } },
                    { type: 'text', text: ' ' },
                    { type: 'tag', text: 'Fixed Target', color: 'gray' },
                  ],
                },
                {
                  type: 'rich_text_quote',
                  elements: [
                    { type: 'tag', text: 'STOP', color: 'red', style: { bold: true } },
                    { type: 'text', text: ' ' },
                    { type: 'text', text: '1.08650', style: { bold: true, code: true } },
                    { type: 'text', text: '  -1.0R · +0.18%\n' },
                    { type: 'tag', text: 'ENTRY', color: 'blue', style: { bold: true } },
                    { type: 'text', text: ' ' },
                    { type: 'text', text: '1.08450', style: { bold: true, code: true } },
                    { type: 'text', text: '  Market\n' },
                    { type: 'tag', text: 'TARGET', color: 'green', style: { bold: true } },
                    { type: 'text', text: ' ' },
                    { type: 'text', text: '1.08050', style: { bold: true, code: true } },
                    { type: 'text', text: '  +2.0R · -0.37%' },
                  ],
                },
              ],
            },
            { type: 'context', elements: [{ type: 'mrkdwn', text: '*Entry* › BE › Lock › Trail › Exit · ID: `CHRONO-2`' }] },
          ],
        },
      ],
    });
    expect(chronoShort?.kind).toBe('signal');
    if (chronoShort?.kind === 'signal') {
      expect(chronoShort.direction).toBe('SHORT');
      expect(chronoShort.decimals).toBe(5);
      expect(chronoShort.body).not.toContain('|---');
      expect(chronoShort.body).not.toContain('SELL');
      expect(chronoShort.body).toContain('**TARGET**');
      expect(chronoShort.body).toContain('1.08050');
      expect(chronoShort.body).toContain('Fixed target');
    }

    const chronoMgmt = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
      ts: '1795600200.000100',
      thread_ts: '1795600000.000100',
      subtype: 'thread_broadcast',
      attachments: [
        {
          color: '#10B981',
          blocks: [
            {
              type: 'rich_text',
              elements: [
                {
                  type: 'rich_text_section',
                  elements: [
                    { type: 'tag', text: '📐 TRAILING STOP MOVED', color: 'green', style: { bold: true } },
                    { type: 'text', text: ' 🟢 LONG · Volatility 100 Index ', style: { bold: true } },
                    { type: 'text', text: 'R_100', style: { code: true } },
                    { type: 'text', text: ' ' },
                    { type: 'tag', text: '+1.22R', color: 'green', style: { bold: true } },
                    { type: 'text', text: ' ' },
                    { type: 'tag', text: 'PROTECTED', color: 'blue' },
                  ],
                },
                {
                  type: 'rich_text_quote',
                  elements: [
                    { type: 'text', text: 'Now ', style: { bold: true } },
                    { type: 'text', text: '1,691.78', style: { bold: true, code: true } },
                    { type: 'text', text: ' (+1.22R) · ' },
                    { type: 'text', text: 'Stop ', style: { bold: true } },
                    { type: 'text', text: '1,653.50 ➜ 1,672.16', style: { code: true } },
                    { type: 'text', text: ' (+0.59R locked)' },
                  ],
                },
              ],
            },
            { type: 'context', elements: [{ type: 'mrkdwn', text: '⏱ 1h 00m elapsed · `CHRONO-1`' }] },
          ],
        },
      ],
    });
    expect(chronoMgmt?.kind).toBe('lifecycle');
    if (chronoMgmt?.kind === 'lifecycle') {
      expect(chronoMgmt.isFinal).toBe(false);
      expect(chronoMgmt.kindTag).toBe('TRAILING STOP');
      expect(chronoMgmt.rLabel).toBe('+1.22R');
      expect(chronoMgmt.body).not.toContain('|---');
      expect(chronoMgmt.body).toContain('1,691.78');
      expect(chronoMgmt.body).toContain('1,653.50 ➜ 1,672.16');
    }

    const chronoWarn = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
      ts: '1795600300.000100',
      thread_ts: '1795600000.000100',
      subtype: 'thread_broadcast',
      attachments: [
        {
          color: '#F97316',
          blocks: [
            {
              type: 'rich_text',
              elements: [
                {
                  type: 'rich_text_section',
                  elements: [
                    { type: 'tag', text: '⚠️ RISK WARNING · DRAWDOWN', color: 'orange', style: { bold: true } },
                    { type: 'text', text: ' 🟢 LONG · Volatility 100 Index ', style: { bold: true } },
                    { type: 'tag', text: '-0.55R', color: 'orange', style: { bold: true } },
                  ],
                },
                {
                  type: 'rich_text_quote',
                  elements: [
                    { type: 'text', text: 'Now ', style: { bold: true } },
                    { type: 'text', text: '1,636.18', style: { bold: true, code: true } },
                    { type: 'text', text: ' (-0.55R) · ' },
                    { type: 'text', text: 'Stop ', style: { bold: true } },
                    { type: 'text', text: '1,622.00', style: { code: true } },
                    { type: 'text', text: ' (-1.00R)' },
                  ],
                },
              ],
            },
          ],
        },
      ],
    });
    expect(chronoWarn?.kind).toBe('lifecycle');
    if (chronoWarn?.kind === 'lifecycle') {
      expect(chronoWarn.isFinal).toBe(false);
      expect(chronoWarn.kindTag).toBe('RISK WARNING');
      expect(chronoWarn.rLabel).toBe('-0.55R');
      expect(chronoWarn.body).not.toContain('|---');
    }

    const chronoWin = parseSlackMessage('volatility-indices', 'C0CJWBD99QD', {
      ts: '1795600400.000100',
      thread_ts: '1795600000.000100',
      subtype: 'thread_broadcast',
      attachments: [
        {
          color: '#F5B700',
          blocks: [
            {
              type: 'rich_text',
              elements: [
                {
                  type: 'rich_text_section',
                  elements: [
                    { type: 'tag', text: '🏆 WIN · +1.71R', color: 'yellow', style: { bold: true } },
                    { type: 'text', text: ' 🟢 LONG · Volatility 100 Index ', style: { bold: true } },
                    { type: 'tag', text: '📐 Trailing stop hit', color: 'gray' },
                  ],
                },
                {
                  type: 'rich_text_quote',
                  elements: [
                    { type: 'text', text: 'Final Result ', style: { bold: true } },
                    { type: 'text', text: '+1.71R', style: { bold: true, code: true } },
                    { type: 'text', text: ' · Peak (MFE) +2.10R' },
                  ],
                },
              ],
            },
            { type: 'context', elements: [{ type: 'mrkdwn', text: '🏁 SETTLED · `CHRONO-1`' }] },
          ],
        },
      ],
    });
    expect(chronoWin?.kind).toBe('lifecycle');
    if (chronoWin?.kind === 'lifecycle') {
      expect(chronoWin.isFinal).toBe(true);
      expect(chronoWin.rLabel).toBe('+1.71R');
      expect(chronoWin.body).not.toContain('|---');
      expect(chronoWin.body).toContain('Final Result');
      expect(chronoWin.body).toContain('+1.71R');
    }

    const jd25LegacyComment = parseSlackMessage('jump-indices', 'C0JUMPTEST', {
      ts: '1795600500.000100',
      thread_ts: '1795600000.000100',
      subtype: 'thread_broadcast',
      blocks: [
        {
          type: 'section',
          text: { type: 'mrkdwn', text: '🛡️ *BREAKEVEN SECURED* · 🟢 *LONG* · Jump 25 Index (`JD25`) ▰▰▰▱▱▱▱▱▱▱ +0.53R' },
        },
        {
          type: 'context',
          elements: [{ type: 'mrkdwn', text: ':bulb: Risk is off the table: stop moved to entry. :raised_hands:' }],
        },
        {
          type: 'section',
          fields: [
            { type: 'mrkdwn', text: '*Position Health*\n:round_pushpin: Entry\n:chart: Now\n🛡️ Stop\n:moneybag: Locked' },
            { type: 'mrkdwn', text: '*Value*\n117,353.87\n117,677.67 (+0.53R)\n116,739.99 ➜ 117,384.56\n+0.05R' },
          ],
        },
        {
          type: 'context',
          elements: [
            {
              type: 'mrkdwn',
              text: '⏱️ 10m · 📈 Peak +0.56R · 🎯 Next: :lock: Profit Lock at 117,967.75 (+1.00R) · :id: `TRD-5625B3D3`',
            },
          ],
        },
      ],
    });
    expect(jd25LegacyComment?.kind).toBe('lifecycle');
    if (jd25LegacyComment?.kind === 'lifecycle') {
      expect(jd25LegacyComment.body).not.toMatch(/:[a-z][a-z0-9_+-]{1,40}:/);
      expect(jd25LegacyComment.body).not.toMatch(/[▰▱▓░▒█▕▏]{3,}/);
      expect(jd25LegacyComment.body).not.toContain('|---');
      expect(jd25LegacyComment.body).toContain('> **📍 Entry:** 117,353.87');
      expect(jd25LegacyComment.body).toContain('> **💹 Now:** 117,677.67 (+0.53R)');
      expect(jd25LegacyComment.body).toContain('> **💰 Locked:** +0.05R');
      expect(jd25LegacyComment.body).toContain('TRD-5625B3D3');
    }

    const jd25LegacyTableComment = parseSlackMessage('jump-indices', 'C0JUMPTEST', {
      ts: '1795600600.000100',
      thread_ts: '1795600000.000100',
      subtype: 'thread_broadcast',
      blocks: [
        {
          type: 'section',
          text: { type: 'mrkdwn', text: '🛡️ BREAKEVEN SECURED · 🟢 LONG · Jump 25 Index (JD25) ▰▰▰▱▱▱▱▱▱▱ +0.53R' },
        },
        {
          type: 'table',
          rows: [
            [{ type: 'raw_text', text: 'Position Health' }, { type: 'raw_text', text: 'Value' }],
            [{ type: 'raw_text', text: ':round_pushpin: Entry' }, { type: 'raw_text', text: '117,353.87' }],
            [{ type: 'raw_text', text: ':chart: Now' }, { type: 'raw_text', text: '117,677.67 (+0.53R)' }],
            [{ type: 'raw_text', text: ':moneybag: Locked' }, { type: 'raw_text', text: '+0.05R' }],
          ],
        },
      ],
    });
    expect(jd25LegacyTableComment?.kind).toBe('lifecycle');
    if (jd25LegacyTableComment?.kind === 'lifecycle') {
      expect(jd25LegacyTableComment.body).not.toMatch(/:[a-z][a-z0-9_+-]{1,40}:/);
      expect(jd25LegacyTableComment.body).not.toMatch(/[▰▱▓░▒█▕▏]{3,}/);
      expect(jd25LegacyTableComment.body).not.toContain('|---');
      expect(jd25LegacyTableComment.body).toContain('> **📍 Entry:** 117,353.87');
      expect(jd25LegacyTableComment.body).toContain('> **💹 Now:** 117,677.67 (+0.53R)');
      expect(jd25LegacyTableComment.body).toContain('> **💰 Locked:** +0.05R');
    }

    const m1ProvParsed = parseSlackMessage('stock-indices', 'C0CK1ERLNNN', {
      ts: '1797265830.000100',
      blocks: [
        { type: 'header', text: { type: 'plain_text', text: 'LONG · US Tech 100 (OTC_NDX)' } },
        {
          type: 'rich_text',
          elements: [
            {
              type: 'rich_text_section',
              elements: [
                { type: 'tag', text: 'LONG', color: 'green' },
                { type: 'tag', text: 'M1', color: 'blue' },
                { type: 'tag', text: 'PROVISIONAL', color: 'orange' },
                { type: 'tag', text: 'B · 68/100', color: 'orange' },
                { type: 'tag', text: 'R:R 1:1.2', color: 'indigo' },
                { type: 'tag', text: 'Fixed Target', color: 'gray' },
                { type: 'text', text: '  16:30 UTC' },
              ],
            },
            {
              type: 'rich_text_quote',
              elements: [
                { type: 'text', text: 'TARGET 21,512.00  +1.2R · +0.056% · Fixed\nENTRY 21,500.00  Market\nSTOP 21,490.00  -1.0R · -0.047%' },
              ],
            },
          ],
        },
        {
          type: 'context',
          elements: [{ type: 'mrkdwn', text: '*Entry* › BE › Lock › Trail › Exit · ID: `TRD-M1PROV`' }],
        },
      ],
    });
    expect(m1ProvParsed?.kind).toBe('signal');
    if (m1ProvParsed?.kind === 'signal') {
      expect(m1ProvParsed.card.tf).toBe('1m');
      expect(m1ProvParsed.card.dir).toBe('LONG');
      expect(m1ProvParsed.card.grade).toBe('B');
      expect(m1ProvParsed.card.score).toBe(68);
      expect(m1ProvParsed.card.entry).toBe(21500);
      expect(m1ProvParsed.card.sl).toBe(21490);
      expect(m1ProvParsed.card.tp1).toBe(21512);
    }
  });

  it('extracts exact symbol on (1s) Volatility Indices & Step Indices and distributes channels round-robin without starvation', async () => {
    const makeM1Msg = (
      chName: string,
      chId: string,
      tsEpoch: number,
      headerText: string,
      fallbackText: string,
      gradeScoreTag: string
    ) =>
      parseSlackMessage(chName, chId, {
        ts: `${tsEpoch}.000100`,
        text: fallbackText,
        attachments: [
          {
            color: '#00D68F',
            blocks: [
              { type: 'header', text: { type: 'plain_text', text: headerText } },
              {
                type: 'rich_text',
                elements: [
                  {
                    type: 'rich_text_section',
                    elements: [
                      { type: 'tag', text: 'LONG', color: 'green' },
                      { type: 'tag', text: 'M1', color: 'blue' },
                      { type: 'tag', text: 'PROVISIONAL', color: 'orange' },
                      { type: 'tag', text: gradeScoreTag, color: 'orange' },
                      { type: 'tag', text: 'Fixed Target', color: 'gray' },
                    ],
                  },
                  {
                    type: 'rich_text_quote',
                    elements: [
                      {
                        type: 'text',
                        text: 'TARGET 2,417.55  +1.4R · Fixed\nENTRY 2,410.55  Market\nSTOP 2,405.55  -1.0R',
                      },
                    ],
                  },
                ],
              },
              {
                type: 'context',
                elements: [{ type: 'mrkdwn', text: `*Entry* › BE · #${chName} · ID: \`TRD-${tsEpoch}\`` }],
              },
            ],
          },
        ],
      });

    const hz100 = makeM1Msg(
      'volatility-indices',
      'C0CJWBD99QD',
      1797280100,
      'LONG · Volatility 100 (1s) Index (1HZ100V)',
      '🟢 LONG · Volatility 100 (1s) Index (1HZ100V) · M1 · 🔥 B+ (75/100)',
      'B+ · 75/100'
    );
    expect(hz100?.kind).toBe('signal');
    if (hz100?.kind === 'signal') {
      expect(hz100.symbol).toBe('1HZ100V');
      expect(hz100.name).toBe('Volatility 100 (1s) Index');
      expect(hz100.grade).toBe('B+');
      expect(hz100.score).toBe(75);
      expect(hz100.card.tf).toBe('1m');
      expect(hz100.title).toContain('1HZ100V');
      expect(hz100.title).not.toContain('(1s) · M1');
    }

    const stp = makeM1Msg(
      'step-indices',
      'C0CJWBERH4M',
      1797280090,
      'LONG · Step Index 500 (stpRNG5)',
      '🟢 LONG · Step Index 500 (stpRNG5) · M1 · 🔥 B+ (74/100)',
      'B+ · 74/100'
    );
    expect(stp?.kind).toBe('signal');
    if (stp?.kind === 'signal') {
      expect(stp.symbol).toBe('stpRNG5');
      expect(stp.name).toBe('Step Index 500');
      expect(stp.grade).toBe('B+');
    }

    // Round-robin fairness: even with 10 newer crash-boom signals, volatility-indices & step-indices are included
    const crashBoomBatch = Array.from({ length: 10 }, (_, idx) =>
      makeM1Msg(
        'crash-boom',
        'C0CJWBE5E2Z',
        1797280500 - idx,
        'LONG · Boom 500 Index (BOOM500)',
        '🟢 LONG · Boom 500 Index (BOOM500) · M1 · 🏆 A (82/100)',
        'A · 82/100'
      )
    );
    const allNewestFirst = [...crashBoomBatch, hz100, stp].filter(
      (s): s is Extract<typeof s, { kind: 'signal' }> => Boolean(s && s.kind === 'signal')
    );
    const chosen = selectFairSignalsForTick(allNewestFirst, 6);
    expect(chosen).toHaveLength(6);
    const chosenChannels = new Set(chosen.map((c) => c.channelName));
    expect(chosenChannels.has('crash-boom')).toBe(true);
    expect(chosenChannels.has('volatility-indices')).toBe(true);
    expect(chosenChannels.has('step-indices')).toBe(true);

    // Channel discovery fills canonical volatility-indices & step-indices fallback IDs
    const mockFetch = vi.fn(async () => ({
      ok: true,
      status: 200,
      headers: new Headers(),
      json: async () => ({ ok: true, channels: [{ id: 'C0CJWBE5E2Z', name: 'crash-boom' }] }),
    }));
    vi.stubGlobal('fetch', mockFetch);
    try {
      const relay = new SlackRelayClient('xoxb-test');
      const map = await relay.discoverChannels();
      expect(map['volatility-indices']).toBe(FALLBACK_SLACK_CHANNEL_IDS['volatility-indices']);
      expect(map['step-indices']).toBe(FALLBACK_SLACK_CHANNEL_IDS['step-indices']);
      expect(map['crash-boom']).toBe('C0CJWBE5E2Z');
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('parses M5 CONFIRMED early_trend_v2 Slack card with Size & ATR multiples into v2_early_trend DTO', () => {
    const m5Msg = parseSlackMessage('stock-indices', 'C0CK1ERLNNN', {
      ts: '1797290000.000200',
      text: '🟢 LONG · US Tech 100 (OTC_NDX) · M5 · Entry 21,500.00 · SL 21,460.00 · TP 21,564.00 (1:1.6) · 🏆 A (84/100)',
      attachments: [
        {
          color: '#00D68F',
          blocks: [
            { type: 'header', text: { type: 'plain_text', text: 'LONG · US Tech 100 (OTC_NDX)' } },
            {
              type: 'rich_text',
              elements: [
                {
                  type: 'rich_text_section',
                  elements: [
                    { type: 'tag', text: 'LONG', color: 'green' },
                    { type: 'tag', text: 'M5', color: 'blue' },
                    { type: 'tag', text: 'CONFIRMED', color: 'indigo' },
                    { type: 'tag', text: 'A · 84/100', color: 'yellow' },
                    { type: 'tag', text: 'R:R 1:1.6', color: 'indigo' },
                    { type: 'tag', text: 'Size 1.15×', color: 'blue' },
                    { type: 'tag', text: 'Fixed Target', color: 'gray' },
                  ],
                },
                {
                  type: 'rich_text_quote',
                  elements: [
                    {
                      type: 'text',
                      text: 'TARGET 21,564.00  +1.6R · +0.30% · Fixed\nENTRY 21,500.00  Market\nSTOP 21,460.00  -1.0R · 1.99× ATR · -0.19%',
                    },
                  ],
                },
              ],
            },
            {
              type: 'context',
              elements: [{ type: 'mrkdwn', text: '*Entry* › BE › Lock › Trail › Exit · #stock-indices · ID: `TRD-M5COH`' }],
            },
          ],
        },
      ],
    });
    expect(m5Msg?.kind).toBe('signal');
    if (m5Msg?.kind === 'signal') {
      expect(m5Msg.card.tf).toBe('5m');
      expect(m5Msg.card.sizeMult).toBeCloseTo(1.15, 2);
      expect(m5Msg.card.atrMult).toBe('1.99× ATR');
      const dto = slackSignalToDto(m5Msg);
      expect(dto.timeframe).toBe('5m');
      expect(dto.bar_seconds).toBe(300);
      expect(dto.strategy_mode).toBe('v2_early_trend');
      expect(dto.triggers[0]).toContain('Early-Trend (5m Scalp)');
    }
  });

  it('parses VICE-5 Bar-1 signal cards and passive retest / EOD flatten lifecycle events cleanly', () => {
    const vice5Sig = parseSlackMessage('metals', 'C0CK5BEUT1S', {
      ts: '1797300000.000100',
      text: '🟢 LONG · Gold/USD (frxXAUUSD) · M5 · PASSIVE LIMIT · Entry 2,650.00 · SL 2,642.00 · Est. TP 2,666.00 (1:2.0) · 🏆 A (86/100)',
      attachments: [
        {
          color: '#00D68F',
          blocks: [
            { type: 'header', text: { type: 'plain_text', text: 'LONG · Gold/USD (frxXAUUSD)' } },
            {
              type: 'rich_text',
              elements: [
                {
                  type: 'rich_text_section',
                  elements: [
                    { type: 'tag', text: 'LONG', color: 'green' },
                    { type: 'tag', text: 'M5', color: 'blue' },
                    { type: 'tag', text: 'VICE-5', color: 'indigo' },
                    { type: 'tag', text: 'PASSIVE LIMIT · 2-BAR TTL', color: 'orange' },
                    { type: 'tag', text: 'A · 86/100', color: 'yellow' },
                    { type: 'tag', text: 'R:R 1:2.0', color: 'indigo' },
                  ],
                },
                {
                  type: 'rich_text_quote',
                  elements: [
                    {
                      type: 'text',
                      text: 'TP3 2,666.00  +2.0R · +0.60% · Runner\nTP2 2,662.00  +1.5R · +0.45% · 50% Partial + BE\nTP1 2,658.00  +1.0R · +0.30% · Ratchet\nENTRY 2,650.00  Passive Limit (2-bar TTL)\nSTOP 2,642.00  -1.0R · 1.75× ATR · -0.30%\nVICE-5  TR 2.35× ATR · ER 0.64 · VCR 0.72 · Cost 3.8% ATR',
                    },
                  ],
                },
              ],
            },
            {
              type: 'context',
              elements: [{ type: 'mrkdwn', text: '*Entry* › BE › Lock › Trail › Exit · 🥇 #metals · ID: `V5-XAU-001`' }],
            },
          ],
        },
      ],
    });
    expect(vice5Sig?.kind).toBe('signal');
    if (vice5Sig?.kind === 'signal') {
      expect(vice5Sig.symbol).toBe('frxXAUUSD');
      expect(vice5Sig.card.regime).toBe('⚡ 5m VICE-5');
      expect(vice5Sig.card.trigger).toBe('VICE-5 Passive Retest (2-Bar TTL)');
      expect(vice5Sig.detail.regimeSummary).toContain('TR 2.35× ATR');
      expect(vice5Sig.card.atrMult).toBe('1.75× ATR');
    }

    const filled = parseSlackMessage('metals', 'C0CK5BEUT1S', {
      ts: '1797300300.000100',
      thread_ts: '1797300000.000100',
      text: '✅ PASSIVE RETEST FILLED · Gold/USD (frxXAUUSD) · Filled at 2,650.00 · Protective SL 2,642.00 active',
      attachments: [
        {
          color: '#00D68F',
          blocks: [
            {
              type: 'rich_text',
              elements: [
                {
                  type: 'rich_text_section',
                  elements: [{ type: 'tag', text: '✅ PASSIVE RETEST FILLED', color: 'green' }],
                },
                {
                  type: 'rich_text_quote',
                  elements: [{ type: 'text', text: 'Filled: 2,650.00 · Protective SL: 2,642.00' }],
                },
              ],
            },
          ],
        },
      ],
    });
    expect(filled?.kind).toBe('lifecycle');
    if (filled?.kind === 'lifecycle') {
      expect(filled.isFinal).toBe(false);
      expect(filled.kindTag).toBe('PASSIVE RETEST FILLED');
    }

    const cancelled = parseSlackMessage('metals', 'C0CK5BEUT1S', {
      ts: '1797300600.000100',
      thread_ts: '1797300000.000100',
      text: '🚫 PASSIVE LIMIT CANCELLED · Gold/USD (frxXAUUSD) · Unfilled after 2-bar TTL',
      attachments: [
        {
          color: '#64748B',
          blocks: [
            {
              type: 'rich_text',
              elements: [
                {
                  type: 'rich_text_section',
                  elements: [{ type: 'tag', text: '🚫 PASSIVE LIMIT CANCELLED', color: 'gray' }],
                },
                {
                  type: 'rich_text_quote',
                  elements: [{ type: 'text', text: 'Cancelled Limit: 2,650.00\nReason: Unfilled after 2-bar TTL · expired cleanly' }],
                },
              ],
            },
          ],
        },
      ],
    });
    expect(cancelled?.kind).toBe('lifecycle');
    if (cancelled?.kind === 'lifecycle') {
      expect(cancelled.isFinal).toBe(true);
      expect(cancelled.kindTag).toBe('PASSIVE LIMIT CANCELLED');
    }

    const eodClose = parseSlackMessage('metals', 'C0CK5BEUT1S', {
      ts: '1797300900.000100',
      thread_ts: '1797300000.000100',
      text: '🏆 WIN · +1.42R · Gold/USD (frxXAUUSD) · 🕒 Session EOD flatten',
      attachments: [
        {
          color: '#F5B700',
          blocks: [
            {
              type: 'rich_text',
              elements: [
                {
                  type: 'rich_text_section',
                  elements: [
                    { type: 'tag', text: '🏆 WIN · +1.42R', color: 'yellow' },
                    { type: 'tag', text: '🕒 Session EOD flatten', color: 'gray' },
                  ],
                },
              ],
            },
          ],
        },
      ],
    });
    expect(eodClose?.kind).toBe('lifecycle');
    if (eodClose?.kind === 'lifecycle') {
      expect(eodClose.isFinal).toBe(true);
      expect(eodClose.rLabel).toBe('+1.42R');
    }
  });
});

describe('Pirate AMTS v6 Backend Bridge Adapters', () => {
  it('converts Pirate AMTS v6 SignalDto (PB) into native Reddit post card & detail', () => {
    const pbSignal: SignalDto = {
      ...sampleSignal,
      id: 'pirate-sig-1',
      symbol: 'frxXAUUSD',
      name: 'Gold/USD',
      channel_name: 'metals',
      timeframe: '5M',
      triggers: ['PB'],
      explain: {
        ...sampleSignal.explain,
        mtf_explain: 'BULLISH',
      },
      plan: {
        entry: 2648.5,
        entry_limit: 2648.5,
        sl: 2644.75,
        tp1: 2652.25,
        tp2: 2654.125,
        tp3: 2656.0,
        risk: 3.75,
        atr: 2.5,
        tp_r: [1.0, 1.5, 2.0],
      },
    };
    const parsed = signalDtoToParsedPost(pbSignal);
    expect(parsed.kind).toBe('signal');
    expect(parsed.channelId).toBe('pirate-bridge');
    expect(parsed.title).toContain('frxXAUUSD');
    expect(parsed.title).toContain('PB');
    expect(parsed.body).toContain('2,648.50');
    expect(parsed.body).toContain('2,644.75');
    expect(parsed.body).toContain('2,656.00');
    expect(parsed.body).toContain('Stage:');
    expect(parsed.card.sym).toBe('frxXAUUSD');
    expect(parsed.card.trigger).toBe('PB');
  });

  it('converts TradeEventDto into concise Reddit lifecycle comment', () => {
    const ev: TradeEventDto = {
      event_id: 'ev-1',
      signal_id: 'pirate-sig-1',
      timestamp: 1700003600,
      channel_name: 'metals',
      symbol: 'frxXAUUSD',
      name: 'Gold/USD',
      direction: 'LONG',
      kind: 'BREAKEVEN',
      r_total: 1.0,
      price: 2652.25,
      final: false,
      old_sl: 2644.75,
      new_sl: 2648.5,
      old_tp: null,
      new_tp: null,
      reason: 'Stop moved to breakeven.',
      entry: 2648.5,
      active_sl: 2648.5,
      tp1: 2652.25,
      tp2: 2654.125,
      tp3: 2656.0,
      stage: 1,
      bars: 5,
      horizon: 96,
      decimals: 2,
      regime_code: 'TRENDING',
      partial_tp1: 0,
      partial_tp2: 50,
      runner_fraction: 50,
    };
    const parsed = tradeEventDtoToLifecycle(ev);
    expect(parsed.kind).toBe('lifecycle');
    expect(parsed.parentTs).toBe('bridge-pirate-sig-1');
    expect(parsed.title).toContain('BREAKEVEN SECURED');
    expect(parsed.rLabel).toBe('+1.00R');
    expect(parsed.isFinal).toBe(false);
  });

  it('parses Obsidian Desk Python AMTS v6 Slack rich_text_quote signal and all 6 lifecycle alerts', () => {
    const parentTs = '1797950000.000100';
    const sigMsg = {
      ts: parentTs,
      text: 'PIRATE AMTS BUY CRASH1000',
      attachments: [
        {
          color: '#10B981',
          blocks: [
            {
              type: 'header',
              text: { type: 'plain_text', text: '🟢 BUY · Crash 1000 Index (CRASH1000) · M5', emoji: true },
            },
            {
              type: 'context',
              elements: [
                {
                  type: 'mrkdwn',
                  text: '*PIRATE AMTS v6 · SIGNAL CONFIRMED · #S-123456*  ·  🏷️ CRASH1000  ·  PB Setup · R:R 1:4.0',
                },
              ],
            },
            {
              type: 'rich_text',
              elements: [
                {
                  type: 'rich_text_quote',
                  elements: [
                    { type: 'text', text: '🎯 TARGET  ', style: { bold: true } },
                    { type: 'text', text: '6,060.00', style: { code: true } },
                    { type: 'text', text: '  +4.0R (+1.00%)\n' },
                    { type: 'text', text: '📍 ENTRY  ', style: { bold: true } },
                    { type: 'text', text: '6,000.00', style: { code: true } },
                    { type: 'text', text: '  0.0R\n' },
                    { type: 'text', text: '🛑 STOP  ', style: { bold: true } },
                    { type: 'text', text: '5,985.00', style: { code: true } },
                    { type: 'text', text: '  -1.0R (-0.25%)' },
                  ],
                },
              ],
            },
          ],
        },
      ],
    };
    const parsedSig = parseSlackMessage('crash-boom', 'C0CJWBE5E2Z', sigMsg);
    expect(parsedSig?.kind).toBe('signal');
    if (parsedSig?.kind === 'signal') {
      expect(parsedSig.symbol).toBe('CRASH1000');
      expect(parsedSig.direction).toBe('LONG');
      expect(parsedSig.entry).toBe(6000);
      expect(parsedSig.sl).toBe(5985);
      expect(parsedSig.tp3).toBe(6060);
    }

    const lifecycleHeaders = [
      { header: '🛡️ STOP TIGHTENED · CRASH1000 BUY', final: false },
      { header: '🛡️ BREAKEVEN SECURED · CRASH1000 BUY', final: false },
      { header: '💰 PARTIAL TAKEN · CRASH1000 BUY', final: false },
      { header: '📐 TRAILING STOP MOVED · CRASH1000 BUY', final: false },
      { header: '⚡ PROFIT LOCKED · STACK #2/2 · CRASH1000 BUY', final: false },
      { header: '🏁 WIN · CRASH1000 BUY · +2.45R', final: true },
    ];
    for (let i = 0; i < lifecycleHeaders.length; i++) {
      const item = lifecycleHeaders[i];
      const reply = parseSlackMessage('crash-boom', 'C0CJWBE5E2Z', {
        ts: `179795000${i + 1}.000100`,
        thread_ts: parentTs,
        text: item.header,
        attachments: [
          {
            color: '#06B6D4',
            blocks: [
              { type: 'header', text: { type: 'plain_text', text: item.header, emoji: true } },
              { type: 'section', text: { type: 'mrkdwn', text: '*▸ Action:* Move SL · +0.42R' } },
            ],
          },
        ],
      });
      expect(reply?.kind).toBe('lifecycle');
      if (reply?.kind === 'lifecycle') {
        expect(reply.parentTs).toBe(parentTs);
        expect(reply.isFinal).toBe(item.final);
        expect(isImportantLifecycleEvent(reply.kindTag, reply.isFinal)).toBe(true);
      }
    }
  });

  it('parses Micro-Ticket v3.1 unique-emoji AMTS v6 Slack signals and lifecycle alerts', () => {
    const parentTs = '1797960000.000100';
    const sigMsg = {
      ts: parentTs,
      text: '❇️ BUY CRASH1000 M5 PB',
      attachments: [
        {
          color: '#00D26A',
          blocks: [
            {
              type: 'header',
              text: { type: 'plain_text', text: '❇️ BUY · Crash 1000 (CRASH1000) · M5', emoji: true },
            },
            {
              type: 'rich_text',
              elements: [
                {
                  type: 'rich_text_quote',
                  elements: [
                    { type: 'text', text: '💎 TARGET  ', style: { bold: true } },
                    { type: 'text', text: '6,060.00', style: { code: true } },
                    { type: 'text', text: '  +4.0R (+1.00%)\n' },
                    { type: 'text', text: '📌 ENTRY  ', style: { bold: true } },
                    { type: 'text', text: '6,000.00', style: { code: true } },
                    { type: 'text', text: '\n' },
                    { type: 'text', text: '🛑 STOP  ', style: { bold: true } },
                    { type: 'text', text: '5,985.00', style: { code: true } },
                    { type: 'text', text: '  -1.0R (-0.25%)' },
                  ],
                },
              ],
            },
            {
              type: 'context',
              elements: [
                { type: 'mrkdwn', text: '🗺️ BE +0.4R · 🏷️ CRASH1000 · <!date^1797960000^{time} UTC|16:00 UTC>' },
              ],
            },
          ],
        },
      ],
    };
    const parsedSig = parseSlackMessage('crash-boom', 'C0CJWBE5E2Z', sigMsg);
    expect(parsedSig?.kind).toBe('signal');
    if (parsedSig?.kind === 'signal') {
      expect(parsedSig.symbol).toBe('CRASH1000');
      expect(parsedSig.direction).toBe('LONG');
      expect(parsedSig.entry).toBe(6000);
      expect(parsedSig.sl).toBe(5985);
      expect(parsedSig.tp3).toBe(6060);
    }

    const lifecycleHeaders = [
      { header: '✂️ STOP TIGHTENED · CRASH1000 BUY', final: false },
      { header: '🔐 BREAKEVEN SECURED · CRASH1000 BUY', final: false },
      { header: '💰 PARTIAL TAKEN · CRASH1000 BUY', final: false },
      { header: '📐 TRAILING STOP MOVED · CRASH1000 BUY', final: false },
      { header: '⚡ PROFIT LOCKED · STACK #2/2 · CRASH1000 BUY', final: false },
      { header: '👑 WIN · CRASH1000 BUY · +2.45R', final: true },
    ];
    for (let i = 0; i < lifecycleHeaders.length; i++) {
      const item = lifecycleHeaders[i];
      const reply = parseSlackMessage('crash-boom', 'C0CJWBE5E2Z', {
        ts: `179796000${i + 1}.000100`,
        thread_ts: parentTs,
        text: item.header,
        attachments: [
          {
            color: '#00C2FF',
            blocks: [
              { type: 'header', text: { type: 'plain_text', text: item.header, emoji: true } },
              { type: 'section', text: { type: 'mrkdwn', text: '🛡️ Move SL · +0.42R' } },
            ],
          },
        ],
      });
      expect(reply?.kind).toBe('lifecycle');
      if (reply?.kind === 'lifecycle') {
        expect(reply.parentTs).toBe(parentTs);
        expect(reply.isFinal).toBe(item.final);
      }
    }
  });
});
