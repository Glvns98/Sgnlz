import type { PlaybookTopicDto } from './types.js';

export const PLAYBOOK_TOPICS: Record<string, PlaybookTopicDto> = {
  structure: {
    title: '🏴‍☠️ Pirate AMTS v6 · Four-Layer Trend Architecture',
    level: 'Core Specification',
    sections: [
      {
        heading: 'Layer 1 — Non-Repainting HTF Anchor & Session VWAP',
        body: 'Uses strictly confirmed higher-timeframe candles (1H EMA(34) close + slope on 5m charts) and daily Session VWAP with automatic volume-zero bypass for synthetic feeds.',
      },
      {
        heading: 'Layer 2 — Adaptive Baseline & Ratcheting ATR Trail',
        body: 'Supports KAMA (default, 0% step overshoot), Ehlers Ultimate Smoother (0 passband lag), and SuperSmoother (minimal chop flips), paired with a monotonic ratcheting ATR trail.',
      },
      {
        heading: 'Layer 3 — Regime & Session Liquidity Gate',
        body: 'Requires Choppiness Index (CHOP) below threshold, Kaufman Efficiency Ratio (ER) above floor, and optional IANA timezone-aware liquidity session windows.',
      },
      {
        heading: 'Layer 4 — Participation & Confirmed Signals',
        body: 'Checks Relative Volume (RVOL >= 1.10, bypassed on volume-less feeds), confirmed candle close only, and a 2-bar signal cooldown. Emits both FLIP (regime reversal) and PB (pullback continuation).',
      },
    ],
  },
  risk: {
    title: '🛡️ Risk Levels & Immutable R-Multiple Lifecycle',
    level: 'Essential',
    sections: [
      {
        heading: 'Reference Risk Levels',
        body: 'Initial reference stop: 1.5× ATR. Reference target: 2.0R. Initial risk distance is immutable on every position so moving a stop to breakeven never corrupts R-multiple calculations.',
      },
      {
        heading: 'Position Management Milestones',
        body: '• +1.0R: Breakeven lock (protective stop moves to entry).\n• +1.5R: Partial profit milestone.\n• +2.0R: Runner mode active (stop locks +1.5R).',
      },
    ],
  },
  signals: {
    title: '📡 Signal Types: FLIP vs PB',
    level: 'Core',
    sections: [
      {
        heading: 'FLIP — Regime Reversal',
        body: 'Fires when confirmed trend direction flips across the active ratcheting ATR trail with all required strategy layers aligned.',
      },
      {
        heading: 'PB — Pullback Continuation',
        body: 'Fires inside an existing trend when price retraces within 0.15× ATR of the baseline without violating the trail, then closes back with the trend and matching candle body direction.',
      },
    ],
  },
  commands: {
    title: '💬 Community Bot Commands',
    level: 'Quick Reference',
    sections: [
      {
        heading: 'Live Commands',
        body: 'Reply on any post with `!follow` / `!unfollow` for lifecycle alerts, `!scan <symbol>`, `!calc <symbol> <equity> [risk%]`, `!status`, or `!help`.',
      },
    ],
  },
};
