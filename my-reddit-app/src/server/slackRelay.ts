import { MARKET_CHANNELS, getChannelDef } from '../shared/channels.js';
import type { SignalCardDetail, SignalCardPostData } from '../shared/types.js';
import { actionBadge, formatTfCode, gradeBadge, renderSignalTicket, ticketTargets } from './formatters.js';

const SLACK_EMOJI_MAP: Record<string, string> = {
  green_circle: '🟢',
  red_circle: '🔴',
  white_circle: '⚪',
  yellow_circle: '🟡',
  orange_circle: '🟠',
  large_green_circle: '🟢',
  large_red_circle: '🔴',
  large_yellow_circle: '🟡',
  large_orange_circle: '🟠',
  large_blue_circle: '🔵',
  green_heart: '💚',
  dart: '🎯',
  second_place_medal: '🥈',
  third_place_medal: '🥉',
  first_place_medal: '🥇',
  crown: '👑',
  trophy: '🏆',
  octagonal_sign: '🛑',
  shield: '🛡️',
  triangular_ruler: '📐',
  level_slider: '🎚️',
  warning: '⚠️',
  stopwatch: '⏱️',
  alarm_clock: '⏰',
  hourglass: '⏳',
  hourglass_flowing_sand: '⏳',
  raised_hand: '✋',
  raised_hands: '🙌',
  clap: '👏',
  muscle: '💪',
  thumbsup: '👍',
  thumbsdown: '👎',
  eyes: '👀',
  bulb: '💡',
  round_pushpin: '📍',
  pushpin: '📌',
  chart: '💹',
  chart_with_upwards_trend: '📈',
  chart_with_downwards_trend: '📉',
  moneybag: '💰',
  money_with_wings: '💸',
  dollar: '💵',
  lock: '🔒',
  unlock: '🔓',
  closed_lock_with_key: '🔐',
  key: '🔑',
  id: '🆔',
  label: '🏷️',
  bookmark: '🔖',
  link: '🔗',
  scissors: '✂️',
  gem: '💎',
  sparkles: '✨',
  star: '⭐',
  '100': '💯',
  fire: '🔥',
  ocean: '🌊',
  zap: '⚡',
  rocket: '🚀',
  runner: '🏃',
  checkered_flag: '🏁',
  bell: '🔔',
  no_bell: '🔕',
  straight_ruler: '📏',
  rotating_light: '🚨',
  scales: '⚖️',
  white_check_mark: '✅',
  heavy_check_mark: '✅',
  no_entry_sign: '🚫',
  exclamation: '❗',
  bangbang: '‼️',
  mega: '📣',
  loudspeaker: '📢',
  inbox_tray: '📥',
  memo: '📝',
  clipboard: '📋',
  compass: '🧭',
  globe_with_meridians: '🌐',
  crescent_moon: '🌙',
  boom: '💥',
  ladder: '🪜',
  kangaroo: '🦘',
  package: '📦',
  arrows_counterclockwise: '🔄',
  currency_exchange: '💱',
  basket: '🧺',
  bar_chart: '📊',
  cyclone: '🌀',
  satellite: '🛰️',
  satellite_antenna: '📡',
  mag_right: '🔎',
  abacus: '🧮',
  book: '📖',
  white_small_square: '▫️',
  x: '❌',
};

function decodeSlackEntities(input: string): string {
  return input.replace(/&amp;/g, '&').replace(/&gt;/g, '>').replace(/&lt;/g, '<');
}

function replaceSlackEmojis(input: string): string {
  return input.replace(/:([a-z0-9_+-]+):/gi, (m, code: string) => {
    const mapped = SLACK_EMOJI_MAP[code.toLowerCase()];
    if (mapped) return mapped;
    return /^[a-z][a-z0-9_+-]{1,40}$/i.test(code) ? '' : m;
  });
}

export function slackToMarkdown(input: string): string {
  if (!input) return '';
  let out = decodeSlackEntities(input);
  out = out.replace(/<#[A-Z0-9]+\|([^>]+)>/g, '#$1');
  out = out.replace(/<#[A-Z0-9]+>/g, '');
  out = out.replace(/<(https?:\/\/[^|>]+)\|([^>]+)>/g, '[$2]($1)');
  // Convert Slack *bold* and :shortcodes: outside backtick spans; strip any unmapped :shortcode:
  const parts = out.split(/(`[^`]*`)/g);
  out = parts
    .map((part) => {
      if (part.startsWith('`') && part.endsWith('`')) return part;
      let clean = replaceSlackEmojis(part);
      clean = clean.replace(/(^|[\s(>])\*([^*\n]+)\*(?=[\s.,;:!?)]|$)/g, '$1**$2**');
      clean = clean.replace(/[^\S\r\n]{2,}/g, ' ');
      return clean;
    })
    .join('');
  return out
    .split(/\r?\n/)
    .map((ln) => ln.trimEnd())
    .join('\n')
    .trim();
}

export function slackToPlain(input: string): string {
  if (!input) return '';
  return slackToMarkdown(input)
    .replace(/\*\*/g, '')
    .replace(/(^|\s)_([^_\n]+)_(?=[\s.,;:!?)]|$)/g, '$1$2')
    .replace(/`/g, '')
    .replace(/^>\s*/gm, '')
    .replace(/\s{2,}/g, ' ')
    .trim();
}

export interface SlackRichTextLeaf {
  type?: string;
  text?: string;
  name?: string;
  url?: string;
  color?: string;
  value?: string;
  style?: {
    bold?: boolean;
    italic?: boolean;
    code?: boolean;
    strike?: boolean;
  };
}

export interface SlackRichTextElement {
  type?: string;
  border?: number;
  style?: string;
  elements?: (SlackRichTextLeaf | SlackRichTextElement)[];
}

export interface SlackTableCell {
  type?: string;
  text?: string;
  value?: string | number;
  elements?: SlackRichTextElement[];
}

export interface SlackBlock {
  type?: string;
  text?: { type?: string; text?: string; emoji?: boolean };
  elements?: (
    | { type?: string; text?: string | { text?: string }; action_id?: string; value?: string }
    | SlackRichTextElement
  )[];
  fields?: { type?: string; text?: string }[];
  rows?: SlackTableCell[][];
  column_settings?: { align?: string; is_wrapped?: boolean }[];
}

export interface SlackRawMessage {
  ts: string;
  thread_ts?: string;
  subtype?: string;
  text?: string;
  reply_count?: number;
  blocks?: SlackBlock[];
  attachments?: { color?: string; fallback?: string; blocks?: SlackBlock[] }[];
}

export interface ParsedSignalRef {
  id: string;
  sym: string;
  name: string;
  dir: 'LONG' | 'SHORT';
  e: number;
  sl: number;
  t1: number;
  t2: number;
  t3: number;
  sm: number;
  g: string;
  rc: string;
  dec: number;
  pv: number;
  pu: string;
}

export interface ParsedSlackSignal {
  kind: 'signal';
  ts: string;
  channelId: string;
  channelName: string;
  signalId: string;
  symbol: string;
  name: string;
  direction: 'LONG' | 'SHORT';
  grade: string;
  score: number;
  entry: number;
  sl: number;
  tp1: number;
  tp2: number;
  tp3: number;
  sizeMult: number;
  regimeCode: string;
  decimals: number;
  pipValue: number;
  pipUnit: string;
  title: string;
  body: string;
  publishedEpoch: number;
  card: SignalCardPostData;
  detail: SignalCardDetail;
}

export interface ParsedSlackLifecycle {
  kind: 'lifecycle';
  ts: string;
  parentTs: string;
  channelId: string;
  channelName: string;
  title: string;
  body: string;
  isFinal: boolean;
  rLabel: string;
  kindTag: string;
  publishedEpoch: number;
}

export interface ParsedSlackPulse {
  kind: 'pulse';
  ts: string;
  channelId: string;
  channelName: string;
  isEod: boolean;
  title: string;
  body: string;
  publishedEpoch: number;
}

export type ParsedSlackItem = ParsedSlackSignal | ParsedSlackLifecycle | ParsedSlackPulse;

function extractBlocks(msg: SlackRawMessage): SlackBlock[] {
  if (msg.attachments && msg.attachments.length > 0 && Array.isArray(msg.attachments[0].blocks)) {
    return msg.attachments[0].blocks;
  }
  return Array.isArray(msg.blocks) ? msg.blocks : [];
}

function formatSlackFieldCell(raw: string): { label: string; value: string } | null {
  const decoded = decodeSlackEntities(raw).trim();
  if (!decoded) return null;
  const lines = decoded.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  if (lines.length >= 2) {
    const label = slackToPlain(lines[0]).replace(/:$/, '').trim();
    const value = slackToMarkdown(lines.slice(1).join(' '));
    if (label && value) return { label, value };
  }
  const boldMatch = decoded.match(/^\*([^*]+)\*\s*:?\s*([\s\S]+)$/);
  if (boldMatch) {
    const label = slackToPlain(boldMatch[1]).replace(/:$/, '').trim();
    const value = slackToMarkdown(boldMatch[2].replace(/\s*\r?\n\s*/g, ' '));
    if (label && value) return { label, value };
  }
  const plain = slackToMarkdown(decoded.replace(/\s*\r?\n\s*/g, ' '));
  return plain ? { label: 'Info', value: plain } : null;
}

function richLeafToPlain(leaf: SlackRichTextLeaf): string {
  if (!leaf || typeof leaf !== 'object') return '';
  if (leaf.type === 'emoji' && leaf.name) {
    return SLACK_EMOJI_MAP[leaf.name.toLowerCase()] ?? '';
  }
  if (typeof leaf.text === 'string') {
    const decoded = decodeSlackEntities(leaf.text);
    return leaf.style?.code ? decoded : replaceSlackEmojis(decoded);
  }
  if (typeof leaf.url === 'string') return leaf.url;
  return '';
}

function richLeafToMarkdown(leaf: SlackRichTextLeaf): string {
  if (!leaf || typeof leaf !== 'object') return '';
  if (leaf.type === 'emoji' && leaf.name) {
    return SLACK_EMOJI_MAP[leaf.name.toLowerCase()] ?? '';
  }
  if (leaf.type === 'link' && leaf.url) {
    const label = leaf.text ? replaceSlackEmojis(decodeSlackEntities(leaf.text)) : leaf.url;
    return `[${label}](${leaf.url})`;
  }
  if (leaf.type === 'tag' && typeof leaf.text === 'string') {
    const txt = replaceSlackEmojis(decodeSlackEntities(leaf.text)).trim();
    return txt ? `**${txt}**` : '';
  }
  if (typeof leaf.text === 'string') {
    const decoded = decodeSlackEntities(leaf.text);
    if (!decoded) return '';
    const st = leaf.style;
    if (st?.code) return `\`${decoded}\``;
    const raw = replaceSlackEmojis(decoded);
    const lead = raw.match(/^\s*/)?.[0] ?? '';
    const trail = raw.match(/\s*$/)?.[0] ?? '';
    const core = raw.trim();
    if (!core) return raw;
    let out = core;
    if (st?.bold) out = `**${out}**`;
    if (st?.italic) out = `*${out}*`;
    if (st?.strike) out = `~~${out}~~`;
    return `${lead}${out}${trail}`;
  }
  return '';
}

function richElementsToPlain(elements: (SlackRichTextLeaf | SlackRichTextElement)[] | undefined): string {
  if (!Array.isArray(elements)) return '';
  let out = '';
  for (const el of elements) {
    if (!el || typeof el !== 'object') continue;
    if (
      el.type === 'rich_text_section' ||
      el.type === 'rich_text_quote' ||
      el.type === 'rich_text_preformatted' ||
      el.type === 'rich_text_list'
    ) {
      const nested = richElementsToPlain((el as SlackRichTextElement).elements);
      if (nested) {
        if (out && !out.endsWith('\n')) out += '\n';
        out += nested;
      }
    } else {
      const leaf = el as SlackRichTextLeaf;
      const txt = richLeafToPlain(leaf);
      if (!txt) continue;
      if (leaf.type === 'tag' && out && !/[\s\n]$/.test(out)) {
        out += ' ';
      }
      out += txt;
    }
  }
  return out
    .split(/\r?\n/)
    .map((ln) => ln.replace(/[ \t]{2,}/g, ' ').trim())
    .filter((ln, idx, arr) => ln || (idx > 0 && idx < arr.length - 1))
    .join('\n')
    .trim();
}

function richSectionToMarkdown(elements: (SlackRichTextLeaf | SlackRichTextElement)[] | undefined): string {
  if (!Array.isArray(elements)) return '';
  return elements
    .map((el) => {
      if ('elements' in el && Array.isArray(el.elements)) {
        return richSectionToMarkdown(el.elements);
      }
      return richLeafToMarkdown(el as SlackRichTextLeaf);
    })
    .join('')
    .trim();
}

function tableCellToPlain(cell: SlackTableCell): string {
  if (!cell || typeof cell !== 'object') return '';
  if (cell.type === 'rich_text' && Array.isArray(cell.elements)) {
    return richElementsToPlain(cell.elements);
  }
  if (typeof cell.text === 'string') {
    return replaceSlackEmojis(decodeSlackEntities(cell.text)).replace(/[ \t]{2,}/g, ' ').trim();
  }
  if (cell.value !== undefined && cell.value !== null) return String(cell.value);
  return '';
}

function tableCellToMarkdown(cell: SlackTableCell): string {
  if (!cell || typeof cell !== 'object') return '';
  if (cell.type === 'rich_text' && Array.isArray(cell.elements)) {
    return cell.elements
      .map((el) => richSectionToMarkdown(el.elements))
      .filter(Boolean)
      .join(' ')
      .trim();
  }
  if (typeof cell.text === 'string') {
    return replaceSlackEmojis(decodeSlackEntities(cell.text)).replace(/[ \t]{2,}/g, ' ').trim();
  }
  if (cell.value !== undefined && cell.value !== null) return String(cell.value);
  return '';
}

function extractBlockPlainText(b: SlackBlock | undefined): string {
  if (!b) return '';
  if (b.type === 'rich_text' && Array.isArray(b.elements)) {
    return (b.elements as SlackRichTextElement[])
      .map((el) => richElementsToPlain(el.elements))
      .filter(Boolean)
      .join('\n');
  }
  if (b.type === 'table' && Array.isArray(b.rows)) {
    return b.rows.map((r) => r.map(tableCellToPlain).join(' | ')).join('\n');
  }
  const chunks: string[] = [];
  if (b.text?.text) chunks.push(slackToPlain(b.text.text));
  if (Array.isArray(b.fields)) {
    for (const f of b.fields) {
      if (f.text) chunks.push(slackToPlain(f.text));
    }
  }
  if (Array.isArray(b.elements)) {
    for (const el of b.elements) {
      if ('text' in el && typeof el.text === 'string') chunks.push(slackToPlain(el.text));
    }
  }
  return chunks.filter(Boolean).join('\n');
}

function extractBlockFirstLine(b: SlackBlock | undefined): string {
  const txt = extractBlockPlainText(b);
  return (txt.split(/\r?\n/)[0] ?? '').trim();
}

function stripLegacyAsciiBars(text: string): string {
  return text
    .replace(/`?[▰▱▓░▒█▕▏]{3,}`?/g, '')
    .replace(/[^\S\r\n]{2,}/g, ' ')
    .replace(/^\s*·\s*|\s*·\s*$/gm, '')
    .trim();
}

function blocksToRedditBody(blocks: SlackBlock[], skipHeader = true, _isFinal = false): string {
  const out: string[] = [];
  for (let bi = 0; bi < blocks.length; bi++) {
    const b = blocks[bi];
    if (b.type === 'header') {
      if (!skipHeader && b.text?.text) {
        out.push(`### ${slackToMarkdown(b.text.text)}`, '');
      }
      continue;
    }
    if (b.type === 'divider') {
      continue;
    }
    if (b.type === 'actions') {
      continue;
    }
    if (b.type === 'context' && Array.isArray(b.elements)) {
      const ctx = b.elements
        .map((el) => ('text' in el && typeof el.text === 'string' ? slackToMarkdown(el.text) : ''))
        .filter(Boolean)
        .join(' · ');
      if (ctx) out.push(`*${ctx}*`, '');
      continue;
    }
    if (b.type === 'rich_text' && Array.isArray(b.elements)) {
      const rtElems = b.elements as SlackRichTextElement[];
      for (let ei = 0; ei < rtElems.length; ei++) {
        const el = rtElems[ei];
        if (el.type === 'rich_text_section') {
          const md = stripLegacyAsciiBars(richSectionToMarkdown(el.elements));
          if (!md) continue;
          if (bi === 0 && ei === 0 && !skipHeader) {
            out.push(`### ${md}`);
          } else {
            out.push(md, '');
          }
        } else if (el.type === 'rich_text_quote') {
          const md = richSectionToMarkdown(el.elements);
          const qLines = md.split(/\r?\n/).map((ln) => ln.trim()).filter(Boolean);
          if (qLines.length) {
            out.push(
              '',
              qLines.map((ln, idx) => `> ${ln}${idx < qLines.length - 1 ? '  ' : ''}`).join('\n'),
              ''
            );
          }
        } else if (el.type === 'rich_text_preformatted') {
          const raw = stripLegacyAsciiBars(richElementsToPlain(el.elements));
          const lines = raw.split(/\r?\n/).map((ln) => ln.trim()).filter(Boolean);
          if (lines.length) {
            out.push(
              '',
              lines.map((ln, idx) => `> ${ln}${idx < lines.length - 1 ? '  ' : ''}`).join('\n'),
              ''
            );
          }
        } else if (el.type === 'rich_text_list' && Array.isArray(el.elements)) {
          for (const item of el.elements) {
            const md = richSectionToMarkdown((item as SlackRichTextElement).elements);
            if (md) out.push(`- ${md}`);
          }
          out.push('');
        }
      }
      continue;
    }
    if (b.type === 'table' && Array.isArray(b.rows) && b.rows.length > 1) {
      const qLines = b.rows.slice(1).map((row) => {
        const cells = row.map((c) => tableCellToMarkdown(c)).filter(Boolean);
        if (cells.length >= 2) {
          return `> **${cells[0]}:** ${cells.slice(1).join(' · ')}`;
        }
        return `> ${cells.join(' · ')}`;
      });
      if (qLines.length) {
        out.push(qLines.map((ln, idx) => `${ln}${idx < qLines.length - 1 ? '  ' : ''}`).join('\n'), '');
      }
      continue;
    }
    if (b.type === 'section') {
      if (b.text?.text) {
        const cleaned = stripLegacyAsciiBars(slackToMarkdown(b.text.text));
        if (cleaned) out.push(cleaned, '');
      }
      if (Array.isArray(b.fields) && b.fields.length > 0) {
        const leftLines =
          b.fields.length === 2
            ? decodeSlackEntities(b.fields[0].text ?? '')
                .split(/\r?\n/)
                .map((l) => l.trim())
                .filter(Boolean)
            : [];
        const rightLines =
          b.fields.length === 2
            ? decodeSlackEntities(b.fields[1].text ?? '')
                .split(/\r?\n/)
                .map((l) => l.trim())
                .filter(Boolean)
            : [];
        if (leftLines.length >= 3 && leftLines.length === rightLines.length) {
          const qLines: string[] = [];
          for (let i = 1; i < leftLines.length; i++) {
            const lbl = slackToPlain(leftLines[i]).replace(/:$/, '').trim();
            const val = stripLegacyAsciiBars(slackToMarkdown(rightLines[i]));
            if (lbl && val) {
              qLines.push(`> **${lbl}:** ${val}`);
            } else if (lbl || val) {
              qLines.push(`> ${lbl || val}`);
            }
          }
          if (qLines.length) {
            out.push(qLines.map((ln, idx) => `${ln}${idx < qLines.length - 1 ? '  ' : ''}`).join('\n'), '');
          }
        } else {
          const pairs = b.fields
            .map((f) => formatSlackFieldCell(f.text ?? ''))
            .filter((p): p is { label: string; value: string } => Boolean(p));
          if (pairs.length) {
            const qLines = pairs.map((p) => `> **${p.label}:** ${stripLegacyAsciiBars(p.value)}`);
            out.push(qLines.map((ln, idx) => `${ln}${idx < qLines.length - 1 ? '  ' : ''}`).join('\n'), '');
          }
        }
      }
    }
  }
  return out.join('\n').replace(/\n{3,}/g, '\n\n').trim();
}

function extractCompactRef(blocks: SlackBlock[]): ParsedSignalRef | null {
  for (const b of blocks) {
    if (b.type !== 'actions' || !Array.isArray(b.elements)) continue;
    for (const el of b.elements) {
      if (
        'action_id' in el &&
        (el.action_id === 'signal_track_entry' || el.action_id === 'signal_size_calc') &&
        el.value
      ) {
        try {
          const parsed = JSON.parse(el.value) as ParsedSignalRef;
          if (parsed && parsed.sym && parsed.dir) return parsed;
        } catch {
          // ignore
        }
      }
    }
  }
  return null;
}

function parseFieldPair(raw: string): { label: string; value: string } | null {
  const decoded = decodeSlackEntities(raw);
  const m = decoded.match(/^\*([^*]+)\*\s*([\s\S]+)$/);
  if (m) {
    return { label: slackToPlain(m[1]), value: slackToPlain(m[2].replace(/\s*\r?\n\s*/g, ' ')) };
  }
  const plain = slackToPlain(decoded);
  if (!plain) return null;
  const idx = plain.indexOf(':');
  if (idx > 0 && idx < 28) {
    return { label: plain.slice(0, idx).trim(), value: plain.slice(idx + 1).trim() };
  }
  return { label: 'Info', value: plain };
}

function buildStructuredSignalCard(
  channelName: string,
  ref: ParsedSignalRef,
  score: number,
  publishedEpoch: number,
  blocks: SlackBlock[]
): { card: SignalCardPostData; detail: SignalCardDetail } {
  const ch = getChannelDef(channelName);
  const risk = Math.abs(ref.e - ref.sl);
  const r1 = risk > 0 ? Number((Math.abs(ref.t1 - ref.e) / risk).toFixed(2)) : 1.2;
  const r2 = risk > 0 ? Number((Math.abs(ref.t2 - ref.e) / risk).toFixed(2)) : 2.2;
  const r3 = risk > 0 ? Number((Math.abs(ref.t3 - ref.e) / risk).toFixed(2)) : 3.5;
  const riskPct = ref.e > 0 ? Number(((risk / ref.e) * 100).toFixed(2)) : 0;

  let tf = 'v2 · 15m';
  let edge = '⚠️ Unvalidated Edge';
  let session = '24/7 synthetic';
  let timeUtc = new Date(publishedEpoch * 1000).toISOString().slice(11, 16) + ' UTC';
  const regimeMap: Record<string, string> = {
    STRONG_TREND: '🔥 Strong Trend',
    MODERATE_TREND: '🌊 Moderate Trend',
    BREAKOUT: '🚀 Squeeze Breakout',
    RANGE: '⚖️ Range Reversal',
    HIGH_VOL_SPIKE: '⚡ High-Vol Spike',
    FULL_TREND: '🔥 Full 1H + 4H Trend',
  };
  let regime = regimeMap[ref.rc] ?? '🌊 HTF Structure';
  let regimeSummary = '';
  let trigger = 'Strategy v3 Regime';
  let limitPx = ref.e;
  let validUntil = '';
  let atrMult = '';
  let tp1Bank = 40;
  let tp2Bank = 30;
  let tp3Bank = 30;
  let horizon = '480m';
  let confluence = '';
  let confluenceSummary = '';
  const confluencePassed: string[] = [];
  const confluenceMissed: string[] = [];
  const riskFields: { label: string; value: string }[] = [];
  const mtfRows: { label: string; detail: string; aligned: boolean }[] = [];
  const marketData: { label: string; value: string }[] = [];
  const whySetup: string[] = [];
  const warnings: string[] = [];
  let trackRecordTitle = 'Walk-Forward Track Record';
  let trackRecordSummary = '';

  for (const b of blocks) {
    if (b.type === 'context' && Array.isArray(b.elements)) {
      const ctxPlain = b.elements
        .map((el) => ('text' in el && typeof el.text === 'string' ? slackToPlain(el.text) : ''))
        .filter(Boolean)
        .join(' · ');
      if (/Strategy v3|Strategy v2|Strategy v1|1h|30m|15m|5m/i.test(ctxPlain)) {
        const parts = ctxPlain.split('·').map((p) => p.trim());
        for (const p of parts) {
          if (/Strategy v3\s*\(1h\)/i.test(p)) tf = 'v3 · 1h';
          else if (/Strategy v3\s*\(30m\)/i.test(p)) tf = 'v3 · 30m';
          else if (/Strategy v3/i.test(p)) tf = 'v3 · 1h';
          else if (/Strategy v2/i.test(p)) tf = 'v2 · 15m';
          else if (/Strategy v1/i.test(p)) tf = 'v1 · 5m';
          else if (/Unvalidated/i.test(p)) edge = '⚠️ Unvalidated Edge';
          else if (/Negative/i.test(p)) edge = '🚫 Negative Edge';
          else if (/Proven Edge|\bValidated\b/i.test(p)) edge = '✅ Proven Edge';
          else if (/synthetic|London|NY|session|UTC|24\/7/i.test(p)) session = p;
          else if (/^\d{2}:\d{2}(?:\s*UTC)?$/i.test(p)) timeUtc = p.includes('UTC') ? p : `${p} UTC`;
        }
      }
      continue;
    }

    if (b.type !== 'section') continue;
    const rawText = b.text?.text ?? '';
    const decoded = decodeSlackEntities(rawText);
    const plain = slackToPlain(rawText);

    // Regime quote block
    if (/^\s*>/m.test(decoded) && !regimeSummary) {
      const firstSentence = decoded.match(/\*([^*]+)\*/);
      if (firstSentence) {
        regime = slackToPlain(firstSentence[1]).replace(/\.$/, '').slice(0, 48);
      }
      regimeSummary = plain;
      continue;
    }

    // Trade plan block
    if (/^\*Trade plan\*/i.test(decoded)) {
      const trigM = decoded.match(/_([^_]+)_/);
      if (trigM) trigger = slackToPlain(trigM[1]).slice(0, 72);
      const limM = decoded.match(/\*Limit:\*\s*`([0-9,.\-]+)`/i);
      if (limM) {
        const parsedLim = Number(limM[1].replace(/,/g, ''));
        if (Number.isFinite(parsedLim)) limitPx = parsedLim;
      }
      const valM = decoded.match(/valid until\s+([0-9:]+\s*UTC)/i);
      if (valM) validUntil = valM[1];
      const atrM = decoded.match(/`([0-9.]+×\s*ATR)`/i);
      if (atrM) atrMult = atrM[1];
      const b1 = decoded.match(/TP1:.*?bank\s+(\d+)%/i);
      if (b1) tp1Bank = Number(b1[1]);
      const b2 = decoded.match(/TP2:.*?bank\s+(\d+)%/i);
      if (b2) tp2Bank = Number(b2[1]);
      tp3Bank = Math.max(0, 100 - tp1Bank - tp2Bank);
      continue;
    }

    // Risk & sizing fields
    if (/^\*Risk\s*&\s*sizing\*/i.test(decoded) && Array.isArray(b.fields)) {
      for (const f of b.fields) {
        const pair = parseFieldPair(f.text ?? '');
        if (pair) {
          riskFields.push(pair);
          if (/horizon/i.test(pair.label)) horizon = pair.value.replace(/\s*min/i, 'm');
        }
      }
      continue;
    }

    // Timeframe alignment
    if (/^\*Timeframe alignment\*/i.test(decoded)) {
      const lines = decoded.split(/\r?\n/).slice(1);
      for (const ln of lines) {
        const cleanLn = slackToPlain(ln);
        if (!cleanLn) continue;
        const m = ln.match(/\*([^*]+)\*\s*·\s*(.+)$/);
        const label = m ? slackToPlain(m[1]) : cleanLn.split('·')[0].trim();
        const rawDet = m ? slackToPlain(m[2]) : cleanLn;
        const det = rawDet.replace(/\s*·\s*(?:✅\s*Aligned|⚠️\s*Opposing)\s*$/i, '').trim();
        mtfRows.push({
          label,
          detail: det,
          aligned: /white_check_mark|✅|Aligned/i.test(ln) && !/Opposing|⚠️/i.test(ln),
        });
      }
      continue;
    }

    // Confluence block
    if (/^\*Confluence/i.test(decoded)) {
      const lines = decoded.split(/\r?\n/);
      const hdr = slackToPlain(lines[0] ?? '');
      confluenceSummary = hdr;
      const cm = hdr.match(/(\d+)\s*of\s*(\d+)/i);
      if (cm) confluence = `${cm[1]}/${cm[2]} Passed`;
      for (const ln of lines.slice(1)) {
        const isMiss = /warning|no_entry_sign|x:|Missed|⚠️|❌|white_small_square|▫️/i.test(ln);
        const stripped = slackToPlain(ln)
          .replace(/^[✅⚠️❌🚫•\-▫️\s]+/, '')
          .replace(/^(?:Passed|Missed)\s*:\s*/i, '');
        const items = stripped
          .split('·')
          .map((s) => s.replace(/^[✅⚠️❌🚫•\-▫️\s]+/, '').trim())
          .filter(Boolean);
        if (isMiss) confluenceMissed.push(...items);
        else confluencePassed.push(...items);
      }
      continue;
    }

    // Market data fields
    if (/^\*Market data\*/i.test(decoded) && Array.isArray(b.fields)) {
      for (const f of b.fields) {
        const pair = parseFieldPair(f.text ?? '');
        if (pair) marketData.push(pair);
      }
      continue;
    }

    // Why this setup
    if (/^\*Why this setup\*/i.test(decoded)) {
      const lines = decoded.split(/\r?\n/).slice(1);
      for (const ln of lines) {
        const cleanLn = slackToPlain(ln).replace(/^[•\-*]\s*/, '');
        if (cleanLn) whySetup.push(cleanLn);
      }
      continue;
    }

    // Watch-outs / warnings
    if (/^\*(?:Watch-outs|Warnings|Risk notes)\*/i.test(decoded)) {
      const lines = decoded.split(/\r?\n/).slice(1);
      for (const ln of lines) {
        const cleanLn = slackToPlain(ln).replace(/^[•\-*⚠️]\s*/, '');
        if (cleanLn) warnings.push(cleanLn);
      }
      continue;
    }

    // Track record
    if (/^\*Track record/i.test(decoded)) {
      const lines = decoded.split(/\r?\n/);
      trackRecordTitle = slackToPlain(lines[0] ?? trackRecordTitle);
      trackRecordSummary = lines
        .slice(1)
        .map((l) => slackToPlain(l))
        .filter(Boolean)
        .join(' · ');
      continue;
    }
  }

  const card: SignalCardPostData = {
    kind: 'signal',
    signalId: (ref.id || `${ref.sym}-${publishedEpoch}-${ref.dir}`).slice(0, 64),
    sym: ref.sym.slice(0, 24),
    name: ref.name.slice(0, 48),
    dir: ref.dir,
    grade: ref.g.slice(0, 8),
    score: Math.round(score),
    ch: ch.id,
    chLabel: ch.flairText.slice(0, 32),
    chColor: ch.bgColor,
    entry: ref.e,
    limit: limitPx,
    sl: ref.sl,
    tp1: ref.t1,
    tp2: ref.t2,
    tp3: ref.t3,
    dec: ref.dec,
    r1,
    r2,
    r3,
    tp1Bank,
    tp2Bank,
    tp3Bank,
    atrMult: atrMult.slice(0, 16),
    riskPct,
    sizeMult: ref.sm || 1.0,
    pipValue: ref.pv || 0.01,
    pipUnit: (ref.pu || 'pts').slice(0, 12),
    regime: regime.slice(0, 48),
    trigger: trigger.slice(0, 72),
    edge: edge.slice(0, 24),
    tf: tf.slice(0, 16),
    session: session.slice(0, 24),
    timeUtc: timeUtc.slice(0, 16),
    horizon: horizon.slice(0, 16),
    confluence: confluence.slice(0, 20),
    status: 'ACTIVE',
    rLabel: '',
    closed: false,
  };

  const detail: SignalCardDetail = {
    card,
    regimeSummary: regimeSummary || `${regime} · ${trigger}`,
    validUntil,
    riskFields,
    mtfRows,
    confluenceSummary,
    confluencePassed,
    confluenceMissed,
    marketData,
    whySetup,
    warnings,
    trackRecordTitle,
    trackRecordSummary,
    events: [],
  };

  return { card, detail };
}

/**
 * Signal-Ticket Reddit post body: vertical price-ordered ladder + R:R strip + Trade Track.
 * Full analytical breakdown remains stored in detail for the expanded modal.
 */
export function formatOptionBSignalBody(card: SignalCardPostData, detail: SignalCardDetail): string {
  const risk = Math.abs(card.entry - card.sl);
  const targets =
    risk > 1e-12 && card.tp3 > 0
      ? ticketTargets(card.tp1, card.tp2, card.tp3, card.r1, card.r2, card.r3)
      : [];
  const estimated = !(targets.length === 1 && targets[0].label === 'TARGET');
  return renderSignalTicket({
    dir: card.dir,
    name: card.name,
    sym: card.sym,
    tfCode: formatTfCode(card.tf),
    grade: card.grade,
    score: card.score,
    entry: card.entry,
    sl: card.sl,
    dec: card.dec,
    targets,
    estimated,
    riskPct: card.riskPct > 0 ? card.riskPct : undefined,
    limit: card.limit,
    validUntil: detail.validUntil,
    timeUtc: card.timeUtc,
  }).slice(0, 39000);
}

function parseNumberToken(raw: string | undefined): number {
  if (!raw) return NaN;
  const cleaned = raw.replace(/,/g, '').trim();
  const num = Number(cleaned);
  return Number.isFinite(num) ? num : NaN;
}

const CANONICAL_SYMBOL_NAMES: Record<string, string> = {
  OTC_DJI: 'Wall Street 30',
  OTC_NDX: 'US Tech 100',
  OTC_SPC: 'US 500',
  OTC_AS51: 'Australia 200',
  OTC_HSI: 'Hong Kong 50',
  OTC_N225: 'Japan 225',
  OTC_AEX: 'Netherlands 25',
  OTC_FCHI: 'France 40',
  OTC_FTSE: 'UK 100',
  OTC_GDAXI: 'Germany 40',
  OTC_SSMI: 'Swiss 20',
  OTC_SX5E: 'Euro 50',
  RDBEAR: 'Bear Market Index',
  RDBULL: 'Bull Market Index',
  STPRNG: 'Step Index 100',
  STPRNG2: 'Step Index 200',
  STPRNG3: 'Step Index 300',
  STPRNG4: 'Step Index 400',
  STPRNG5: 'Step Index 500',
  FRXXAUUSD: 'Gold/USD',
  FRXXAGUSD: 'Silver/USD',
  FRXXPDUSD: 'Palladium/USD',
  FRXXPTUSD: 'Platinum/USD',
  WLDXAU: 'Gold Basket',
};

function normalizeSymbolName(symbol: string, rawName: string): string {
  const sym = (symbol || '').trim().toUpperCase();
  if (CANONICAL_SYMBOL_NAMES[sym]) return CANONICAL_SYMBOL_NAMES[sym];
  const hz = sym.match(/^1HZ(\d+)V$/);
  if (hz) return `Volatility ${hz[1]} (1s) Index`;
  const std = sym.match(/^R_(\d+)$/);
  if (std) return `Volatility ${std[1]} Index`;
  const boom = sym.match(/^BOOM(\d+)N?$/);
  if (boom) return `Boom ${boom[1]} Index`;
  const crash = sym.match(/^CRASH(\d+)N?$/);
  if (crash) return `Crash ${crash[1]} Index`;
  const jump = sym.match(/^JD(\d+)$/);
  if (jump) return `Jump ${jump[1]} Index`;
  const range = sym.match(/^RB(\d+)$/);
  if (range) return `Range Break ${range[1]} Index`;
  const basket = sym.match(/^WLD([A-Z]{3})$/);
  if (basket) return `${basket[1]} Basket`;
  const frx = sym.match(/^FRX([A-Z]{3})([A-Z]{3})$/);
  if (frx) return `${frx[1]}/${frx[2]}`;
  const cry = sym.match(/^CRY([A-Z]{2,6})USD$/);
  if (cry) return `${cry[1]}/USD`;

  const symEscaped = sym.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  let cleaned = (rawName || '')
    .replace(/\(\s*(?:\d+\s*[mhdw]|scalp|\d+\s*[mhdw]\s*scalp)[^)]*\)/gi, '')
    .trim();
  if (symEscaped) {
    cleaned = cleaned.replace(new RegExp(`\\(\\s*${symEscaped}\\s*\\)`, 'gi'), '').trim();
  }
  return cleaned.replace(/\s{2,}/g, ' ') || symbol;
}

function normalizeTfToken(raw: string): string {
  const up = raw.trim().toUpperCase();
  const m = up.match(/^M(\d+)$/);
  if (m) return `${m[1]}m`;
  const h = up.match(/^H(\d+)$/);
  if (h) return `${h[1]}h`;
  const d = up.match(/^D(\d+)$/);
  if (d) return `${d[1]}d`;
  return raw.trim().toLowerCase();
}

function parsePythonScalpSignal(
  channelName: string,
  channelId: string,
  msg: SlackRawMessage,
  blocks: SlackBlock[],
  header: string,
  publishedEpoch: number
): ParsedSlackSignal | null {
  const combinedRaw = blocks
    .map((b) =>
      [
        b.text?.text ?? '',
        ...(b.fields ?? []).map((f) => f.text ?? ''),
        ...(b.elements ?? []).map((e) => ('text' in e && typeof e.text === 'string' ? e.text : '')),
        extractBlockPlainText(b),
      ].join('\n')
    )
    .join('\n');
  const dirMatch = header.match(/\b(LONG|SHORT|BUY|SELL)\b/i) || combinedRaw.match(/\b(LONG|SHORT|BUY|SELL)\b/i);
  if (!dirMatch) return null;
  if (/DESIGN PREVIEW/i.test(combinedRaw)) return null;
  const hasLegacyPlan = /SCALP EXECUTION PLAN|TRADE PLAN|PROFIT & PROTECTION LADDER|PROFIT LADDER/i.test(combinedRaw);
  const hasProFields = /\*📍?\s*Entry\*/i.test(combinedRaw) && /\*🛡️?\s*Stop Loss\*/i.test(combinedRaw);
  const hasBoxLadder = /PRICE LADDER/i.test(combinedRaw);
  const hasChronographTable =
    blocks.some((b) => b.type === 'table' && Array.isArray(b.rows)) &&
    /\bENTRY\b/i.test(combinedRaw) &&
    /\bSTOP\b/i.test(combinedRaw);
  const hasQuoteCard =
    blocks.some((b) => b.type === 'rich_text') &&
    /\bENTRY\b/i.test(combinedRaw) &&
    /\b(STOP|SL)\b/i.test(combinedRaw);
  if (!hasLegacyPlan && !hasProFields && !hasBoxLadder && !hasChronographTable && !hasQuoteCard) {
    return null;
  }

  const rawDir = dirMatch[1].toUpperCase();
  const direction: 'LONG' | 'SHORT' = rawDir === 'SHORT' || rawDir === 'SELL' ? 'SHORT' : 'LONG';
  const ch = getChannelDef(channelName);

  const ctxBlock = blocks.find(
    (b) => b.type === 'context' && (b.elements ?? []).some((e) => 'text' in e && typeof e.text === 'string' && /🏷️|🆔|ID:/i.test(e.text))
  );
  const ctxText = (ctxBlock?.elements ?? [])
    .map((e) => ('text' in e && typeof e.text === 'string' ? slackToPlain(e.text) : ''))
    .join(' · ');
  const plainHeader = slackToPlain(header);
  const allParens = [...plainHeader.matchAll(/\(([A-Za-z0-9_.-]+)\)/g)].map((m) => m[1]);
  const headerSym =
    [...allParens].reverse().find((tok) => !/^\d+[smhdw]$/i.test(tok)) ??
    allParens[allParens.length - 1];
  const symMatch = ctxText.match(/🏷️\s*([A-Za-z0-9_.-]+)/)?.[1] ?? headerSym;
  const symbol = symMatch ?? channelName.toUpperCase();

  const headerParts = plainHeader
    .split(/[│·]/)
    .map((p) => p.trim())
    .filter(
      (p) =>
        p &&
        !/^(?:❇️|🔻|🟢|🔴|▲|▼)?\s*(?:BUY|SELL|LONG|SHORT)$/i.test(p) &&
        !/^(?:M\d+|H\d+|D\d+|\d+[mhdw])$/i.test(p)
    );
  const rawCandidateName = headerParts[0] ?? plainHeader;
  const name = normalizeSymbolName(symbol, rawCandidateName) || channelName;

  const allFields = blocks.flatMap((b) => b.fields ?? []);
  const tfFieldText = allFields.find((f) => /Timeframe/i.test(f.text ?? ''))?.text ?? '';
  const combinedPlain = slackToPlain(combinedRaw);
  const tfMatch = `${slackToPlain(tfFieldText)} ${plainHeader} ${ctxText} ${combinedPlain}`.match(
    /\b(M1|M3|M5|M15|M30|H1|H4|D1|1m|3m|5m|15m|30m|1h|4h|1d)\b/i
  );
  const tf = tfMatch ? normalizeTfToken(tfMatch[1]) : '5m';
  const timeMatch = `${ctxText} ${combinedPlain}`.match(/(\d{2}:\d{2}\s*UTC)/i);
  const timeUtc = timeMatch?.[1] ?? `${new Date(publishedEpoch * 1000).toISOString().slice(11, 16)} UTC`;
  const idMatch = ctxText.match(/(?:🆔|ID:)\s*([A-Za-z0-9_-]+)/i);
  const signalId = idMatch?.[1] ?? `${symbol}-${publishedEpoch}-${direction}`;

  const fallbackPlain = slackToPlain(msg.text ?? '');
  const scoreMatch = combinedPlain.match(/(\d+(?:\.\d+)?)\/100/) || fallbackPlain.match(/(\d+(?:\.\d+)?)\/100/);
  const score = scoreMatch ? Math.round(Number(scoreMatch[1])) : 0;
  const rtScoreBlock = blocks.find((b) => b.type === 'rich_text' && /\/100/.test(extractBlockPlainText(b)));
  const gradeSource = slackToPlain(
    allFields.find((f) => /Signal Strength/i.test(f.text ?? ''))?.text ??
      blocks.find((b) => b.type === 'section' && /\/100/.test(b.text?.text ?? ''))?.text?.text ??
      (rtScoreBlock ? extractBlockPlainText(rtScoreBlock) : `${ctxText} ${fallbackPlain}`)
  );
  const gradeMatch =
    gradeSource.match(/(?:^|\s|·|\|)(A\+|A|B\+|B|C\+|C)(?=\s|$|·|\(|\|)/) ||
    fallbackPlain.match(/(?:^|\s|·|\|)(A\+|A|B\+|B|C\+|C)(?=\s|$|·|\(|\|)/);
  const grade = gradeMatch?.[1] ?? '';

  let entry = NaN;
  let sl = NaN;
  let explicitTp = NaN;
  let riskPct = 1.0;
  let sizeMult = 1.0;
  let atrMult = '';
  let decimals = 2;

  const sizeRibbonMatch = combinedPlain.match(/\bSize\s+([\d.]+)[×x]/i);
  if (sizeRibbonMatch) {
    const parsedSize = Number(sizeRibbonMatch[1]);
    if (Number.isFinite(parsedSize) && parsedSize > 0) sizeMult = parsedSize;
  }

  const boxPrices: Record<string, number> = {};
  for (const b of blocks) {
    if (b.type === 'rich_text' && Array.isArray(b.elements)) {
      for (const el of b.elements as SlackRichTextElement[]) {
        if (el.type !== 'rich_text_quote') continue;
        const qText = richElementsToPlain(el.elements);
        for (const ln of qText.split(/\r?\n/)) {
          const m = ln.match(/^\s*(?:(?:💎|🎯|📌|📍|🛑|🛡️|🧲|🧭|↳|◆|•)\s*)?(ENTRY|STOP|SL|TP1|TP2|TP3|TARGET|TP)\b[^\d-]*([-+]?\d[\d,]*(?:\.\d+)?)/iu);
          if (m) {
            const rawKey = m[1].toUpperCase();
            const key = rawKey === 'SL' ? 'STOP' : rawKey === 'TP' ? 'TARGET' : rawKey;
            const val = parseNumberToken(m[2]);
            if (Number.isFinite(val)) {
              boxPrices[key] = val;
              const dp = m[2].split('.')[1]?.length ?? 2;
              decimals = Math.max(decimals, Math.min(6, dp));
            }
            if (key === 'STOP') {
              const pctM = ln.match(/([\d.]+)%/);
              if (pctM) riskPct = Number(pctM[1]) || 1.0;
              const atrM = ln.match(/([\d.]+)[×x]\s*ATR/i);
              if (atrM) atrMult = `${atrM[1]}× ATR`;
            }
          }
        }
      }
    }
  }
  for (const tbl of blocks) {
    if (tbl.type !== 'table' || !Array.isArray(tbl.rows)) continue;
    for (const row of tbl.rows) {
      if (!row.length) continue;
      const lbl = tableCellToPlain(row[0] ?? {});
      const pxStr = tableCellToPlain(row[1] ?? {});
      const rest = row.slice(2).map(tableCellToPlain).join(' ');
      const lm = lbl.match(/(ENTRY|STOP|TP1|TP2|TP3|TARGET)\b/i);
      const pm = pxStr.match(/([-+]?\d[\d,]*(?:\.\d+)?)/);
      if (lm && pm) {
        const key = lm[1].toUpperCase();
        const val = parseNumberToken(pm[1]);
        if (Number.isFinite(val)) {
          boxPrices[key] = val;
          const dp = pm[1].split('.')[1]?.length ?? 2;
          decimals = Math.max(decimals, Math.min(6, dp));
        }
        if (key === 'STOP') {
          const pctM = `${pxStr} ${rest}`.match(/([\d.]+)%/);
          if (pctM) riskPct = Number(pctM[1]) || 1.0;
        }
      }
    }
  }

  const boxBlock = blocks.find((b) => b.type === 'section' && /PRICE LADDER/i.test(b.text?.text ?? ''));
  if (boxBlock?.text?.text) {
    for (const ln of boxBlock.text.text.split(/\r?\n/)) {
      const m = ln.match(/(?:│|\|)\s*(?:[▲▼▸✕]\s*)?(ENTRY|STOP|TP1|TP2|TP3|TARGET)\b[^\d-]*([-+]?\d[\d,]*(?:\.\d+)?)/i);
      if (m) {
        const key = m[1].toUpperCase();
        const val = parseNumberToken(m[2]);
        if (Number.isFinite(val)) {
          boxPrices[key] = val;
          const dp = m[2].split('.')[1]?.length ?? 2;
          decimals = Math.max(decimals, Math.min(6, dp));
        }
        if (key === 'STOP') {
          const pctM = ln.match(/([\d.]+)%/);
          if (pctM) riskPct = Number(pctM[1]) || 1.0;
        }
      }
    }
  }
  if (Number.isFinite(boxPrices.ENTRY)) entry = boxPrices.ENTRY;
  if (Number.isFinite(boxPrices.STOP)) sl = boxPrices.STOP;
  if (Number.isFinite(boxPrices.TARGET)) explicitTp = boxPrices.TARGET;

  for (const f of allFields) {
    const raw = slackToPlain(f.text ?? '');
    if (/Entry/i.test(raw) && !Number.isFinite(entry)) {
      const m = raw.match(/([-+]?\d[\d,]*(?:\.\d+)?)/);
      entry = parseNumberToken(m?.[1]);
      const dp = m?.[1]?.split('.')[1]?.length ?? 2;
      decimals = Math.max(decimals, Math.min(6, dp));
    } else if (/Stop Loss/i.test(raw) && !Number.isFinite(sl)) {
      const m = raw.match(/([-+]?\d[\d,]*(?:\.\d+)?)/);
      sl = parseNumberToken(m?.[1]);
      const dp = m?.[1]?.split('.')[1]?.length ?? 2;
      decimals = Math.max(decimals, Math.min(6, dp));
      const pctM = raw.match(/\(-?([\d.]+)%\)/);
      if (pctM) riskPct = Number(pctM[1]) || 1.0;
    } else if (/Take Profit/i.test(raw) && !Number.isFinite(explicitTp)) {
      const m = raw.match(/([-+]?\d[\d,]*(?:\.\d+)?)/);
      explicitTp = parseNumberToken(m?.[1]);
    } else if (/Risk\b/i.test(raw) && !/Reward/i.test(raw)) {
      const pctM = raw.match(/([\d.]+)%/);
      if (pctM) sizeMult = Number(pctM[1]) || 1.0;
    }
  }
  if (!Number.isFinite(entry) || !Number.isFinite(sl)) return null;

  const riskDist = Math.abs(entry - sl);
  const dirSign = direction === 'LONG' ? 1 : -1;
  const targetsBlock = blocks.find((b) => b.type === 'section' && /Targets \(Est\.\)/i.test(b.text?.text ?? ''));
  const targetsText = targetsBlock?.text?.text ?? '';
  const ladderBlock = blocks.find((b) => b.type === 'section' && /PROFIT & PROTECTION LADDER|PROFIT LADDER/i.test(b.text?.text ?? ''));
  const ladderLines = (ladderBlock?.text?.text ?? '').split(/\r?\n/);

  const hasSingleExplicitTarget =
    Number.isFinite(boxPrices.TARGET) &&
    !Number.isFinite(boxPrices.TP1) &&
    !Number.isFinite(boxPrices.TP2) &&
    !Number.isFinite(boxPrices.TP3);

  const pickTarget = (boxKey: string, tpRegex: RegExp, ladderKw: RegExp, fallbackR: number): number => {
    if (hasSingleExplicitTarget) return boxPrices.TARGET;
    if (Number.isFinite(boxPrices[boxKey])) return boxPrices[boxKey];
    const tMatch = targetsText.match(tpRegex);
    const tParsed = parseNumberToken(tMatch?.[1]);
    if (Number.isFinite(tParsed)) return tParsed;
    const line = ladderLines.find((l) => ladderKw.test(l));
    const m = line?.match(/(?:➜|→)\s*`?([\d,]+(?:\.\d+)?)`?/);
    const parsed = parseNumberToken(m?.[1]);
    if (Number.isFinite(parsed)) return parsed;
    if (fallbackR === 2.0 && Number.isFinite(explicitTp)) return explicitTp;
    return entry + dirSign * riskDist * fallbackR;
  };
  const tp1 = pickTarget('TP1', /TP1\s*`?([\d,]+(?:\.\d+)?)`?/i, /Profit Lock/i, 1.0);
  const tp2 = pickTarget('TP2', /TP2\s*`?([\d,]+(?:\.\d+)?)`?/i, /Dynamic Trail/i, 1.5);
  const tp3 = pickTarget('TP3', /TP3\s*`?([\d,]+(?:\.\d+)?)`?/i, /Runner/i, 2.0);
  const r1 = riskDist > 0 ? Number((Math.abs(tp1 - entry) / riskDist).toFixed(2)) : 1.0;
  const r2 = riskDist > 0 ? Number((Math.abs(tp2 - entry) / riskDist).toFixed(2)) : 1.5;
  const r3 = riskDist > 0 ? Number((Math.abs(tp3 - entry) / riskDist).toFixed(2)) : 2.0;

  const readoutBlock = blocks.find((b) => b.type === 'section' && /SCALP READOUT|WHY THIS TRADE/i.test(b.text?.text ?? ''));
  const readoutLines = (readoutBlock?.text?.text ?? '').split(/\r?\n/).map((l) => slackToPlain(l)).filter(Boolean);
  const checksHdr = readoutLines[0]?.match(/\(([^)]+)\)/)?.[1] ?? '';
  const summaryLine = readoutLines.find((l) => /Strength|val|Squeeze/i.test(l) && !l.startsWith('✅') && !l.startsWith('➖')) ?? '';
  const passedChecks = readoutLines.filter((l) => l.startsWith('✅')).map((l) => l.replace(/^✅\s*/, '').trim());

  const footerCtx = blocks[blocks.length - 1];
  const footerTexts = (footerCtx?.elements ?? []).map((e) => ('text' in e && typeof e.text === 'string' ? slackToPlain(e.text) : ''));
  const trackSummary = footerTexts.find((t) => t.includes('📒'))?.replace(/^📒\s*/, '').replace(/\s*·\s*⚠️\s*Not financial advice.*$/i, '').trim() ?? '';

  const { dot, label: actionLabel } = actionBadge(direction);
  const tfCode = formatTfCode(tf);
  const badge = grade ? gradeBadge(grade) : '';
  const title = `${dot} ${actionLabel} · ${name} (${symbol}) · ${tfCode}${badge ? ` · ${badge}` : ''}`.slice(0, 295);

  const isVice5Msg = /\bVICE-5\b/i.test(combinedPlain);
  const isPassiveLimitMsg = /\bPASSIVE\s+(?:RETEST\s+)?LIMIT\b/i.test(combinedPlain);
  const ttlMatch = combinedPlain.match(/(\d+)-BAR\s+TTL/i);
  const ttlLabel = ttlMatch ? `${ttlMatch[1]}-Bar TTL` : '2-Bar TTL';
  const vice5DiagMatch = combinedPlain.match(/VICE-5\s+(TR\s+[\d.]+[×x]\s*ATR[^\n]*)/i);
  const vice5Summary = vice5DiagMatch ? vice5DiagMatch[1].trim() : '';

  const isEarlyTrendMsg = /\b(CONFIRMED|PROVISIONAL|EARLY_IGNITION|SWEEP_REVERSAL|EXHAUSTION_TURN|PULLBACK_RESUMPTION)\b/i.test(
    combinedPlain
  );

  const card: SignalCardPostData = {
    kind: 'signal',
    signalId: signalId.slice(0, 64),
    sym: symbol.slice(0, 24),
    name: name.slice(0, 48),
    dir: direction,
    grade,
    score,
    ch: ch.id,
    chLabel: ch.flairText.slice(0, 32),
    chColor: ch.bgColor,
    entry,
    limit: entry,
    sl,
    tp1,
    tp2,
    tp3,
    dec: decimals,
    r1,
    r2,
    r3,
    tp1Bank: 0,
    tp2Bank: 0,
    tp3Bank: 0,
    atrMult: atrMult.slice(0, 16),
    riskPct: riskDist > 0 && entry > 0 ? Number(((riskDist / entry) * 100).toFixed(2)) : riskPct,
    sizeMult,
    pipValue: 0.01,
    pipUnit: 'pts',
    regime: isVice5Msg ? `⚡ ${tf} VICE-5` : `⚡ ${tf} Scalp`,
    trigger: isVice5Msg
      ? isPassiveLimitMsg
        ? `VICE-5 Passive Retest (${ttlLabel})`
        : 'VICE-5 Bar-1 Ignition'
      : isEarlyTrendMsg
        ? `Early-Trend (${tf} Scalp)`
        : `${tf} Squeeze Breakout`,
    edge: trackSummary ? trackSummary.slice(0, 24) : `${tf} Live Track`,
    tf,
    session: 'Live Deriv',
    timeUtc: timeUtc.slice(0, 16),
    horizon: isPassiveLimitMsg ? `Passive limit (${ttlLabel.toLowerCase()})` : 'Live until close',
    confluence: checksHdr,
    status: 'ACTIVE',
    rLabel: '',
    closed: false,
  };
  const detail: SignalCardDetail = {
    card,
    regimeSummary: vice5Summary || summaryLine,
    validUntil: '',
    riskFields: [],
    mtfRows: [],
    confluenceSummary: checksHdr,
    confluencePassed: passedChecks,
    confluenceMissed: [],
    marketData: [],
    whySetup: vice5Summary ? [`VICE-5 Bar-1 Telemetry: ${vice5Summary}`] : [],
    warnings: [],
    trackRecordTitle: 'Track Record',
    trackRecordSummary: trackSummary,
    events: [],
  };
  const body = formatOptionBSignalBody(card, detail);
  return {
    kind: 'signal',
    ts: msg.ts,
    channelId,
    channelName,
    signalId: card.signalId,
    symbol,
    name,
    direction,
    grade,
    score,
    entry,
    sl,
    tp1,
    tp2,
    tp3,
    sizeMult,
    regimeCode: `SCALP_${tf.toUpperCase()}`,
    decimals,
    pipValue: 0.01,
    pipUnit: 'pts',
    title,
    body,
    publishedEpoch,
    card,
    detail,
  };
}

export function parseSlackMessage(
  channelName: string,
  channelId: string,
  msg: SlackRawMessage
): ParsedSlackItem | null {
  const blocks = extractBlocks(msg);
  if (!blocks.length) return null;
  const rawHeader = blocks[0]?.type === 'header' ? blocks[0].text?.text ?? '' : '';
  const header = slackToMarkdown(rawHeader);
  const firstLine = extractBlockFirstLine(blocks[0]);
  const effHeader = header || firstLine;
  const publishedEpoch = Math.floor(Number(msg.ts) || Date.now() / 1000);

  // 1. Signal Card (compact JSON ref OR native 15m Scalping Block Kit card)
  const ref = extractCompactRef(blocks);
  if (ref) {
    const normName = normalizeSymbolName(ref.sym, ref.name);
    const normRef: ParsedSignalRef = { ...ref, name: normName };
    const scoreMatch = header.match(/Score\s+(\d+(?:\.\d+)?)\/100/i);
    const score = scoreMatch ? Number(scoreMatch[1]) : 75;
    const { card, detail } = buildStructuredSignalCard(channelName, normRef, score, publishedEpoch, blocks);
    const { dot, label: actionLabel } = actionBadge(normRef.dir);
    const tfCode = formatTfCode(card.tf);
    const gBadge = normRef.g ? gradeBadge(normRef.g) : '';
    const title = `${dot} ${actionLabel} · ${normName} (${normRef.sym}) · ${tfCode}${gBadge ? ` · ${gBadge}` : ''}`.slice(
      0,
      295
    );
    const body = formatOptionBSignalBody(card, detail);
    return {
      kind: 'signal',
      ts: msg.ts,
      channelId,
      channelName,
      signalId: card.signalId,
      symbol: normRef.sym,
      name: normName,
      direction: normRef.dir,
      grade: normRef.g,
      score,
      entry: normRef.e,
      sl: normRef.sl,
      tp1: normRef.t1,
      tp2: normRef.t2,
      tp3: normRef.t3,
      sizeMult: normRef.sm,
      regimeCode: normRef.rc,
      decimals: normRef.dec,
      pipValue: normRef.pv,
      pipUnit: normRef.pu,
      title,
      body,
      publishedEpoch,
      card,
      detail,
    };
  }

  const pythonScalp = parsePythonScalpSignal(channelName, channelId, msg, blocks, header, publishedEpoch);
  if (pythonScalp) {
    return pythonScalp;
  }

  // 2. Trade Lifecycle Update (reply or broadcast on a signal thread)
  const isLifecycleHeader =
    /BREAKEVEN SECURED|PROFIT LOCKED|TRAILING STOP MOVED|STOP TIGHTENED|PARTIAL TAKEN|PASSIVE RETEST FILLED|PASSIVE LIMIT CANCELLED|RISK WARNING|DANGER ZONE|EXIT WARNING|REVERSAL WARNING|MOMENTUM WARNING|TREND WEAKENING|WIN ·|SCRATCH ·|LOSS CAPPED|PARAMETER|TP1 HIT|TP2 HIT|TP3 HIT|STOP LOSS|BREAKEVEN|TRAILING STOP|EARLY EXIT|MANUAL CLOSE|TIME EXPIRY|SESSION EOD FLATTEN/i.test(
      effHeader
    );
  if (isLifecycleHeader || (msg.thread_ts && msg.thread_ts !== msg.ts)) {
    const parentTs = msg.thread_ts || msg.ts;
    const rawCombined = blocks.map(extractBlockPlainText).join(' ');
    const isFinal =
      /Trade complete|WIN ·|SCRATCH ·|LOSS CAPPED|PASSIVE LIMIT CANCELLED|Session EOD flatten|EOD_FLATTEN|stop hit|exited early|Thesis invalidated|capital freed|Emergency exit|Closed|SETTLED|TP3 HIT|STOP LOSS|BREAKEVEN EXIT|TRAILING STOP HIT|EARLY EXIT|MANUAL CLOSE|TIME EXPIRY|Volatility exit|Time expiry|Structure invalidated|Momentum exit|Hard invalidation/i.test(
        effHeader + ' ' + rawCombined
      );
    const body = blocksToRedditBody(blocks, false, isFinal);
    const rMatch = (msg.text || rawCombined || body).match(/([+-]\d+\.\d+R)/);
    const rLabel = rMatch ? rMatch[1] : '';
    const kindMatch = effHeader.match(
      /(PROFIT LOCKED|TRAILING STOP|BREAKEVEN|STOP TIGHTENED|PARTIAL|PASSIVE RETEST FILLED|PASSIVE LIMIT CANCELLED|SESSION EOD FLATTEN|RISK WARNING|DANGER ZONE|EXIT WARNING|REVERSAL WARNING|MOMENTUM WARNING|TREND WEAKENING|WIN|SCRATCH|LOSS CAPPED|TP3|TP2|TP1|STOP LOSS|EARLY EXIT|TIME EXPIRY|MANUAL CLOSE|PARAMETER)/i
    );
    const kindTag = kindMatch ? kindMatch[1].toUpperCase() : 'UPDATE';
    return {
      kind: 'lifecycle',
      ts: msg.ts,
      parentTs,
      channelId,
      channelName,
      title: effHeader || 'Trade Lifecycle Update',
      body: body.slice(0, 9500),
      isFinal,
      rLabel,
      kindTag,
      publishedEpoch,
    };
  }

  // 3. 12-Hour Market Pulse or End-of-Day Desk Recap
  const isEod = /END-OF-DAY|EOD Recap/i.test(header);
  const isPulse = isEod || /MARKET PULSE|12-hour pulse|12-hour summary|12-hour desk|3-hour pulse|3-hour summary/i.test(header);
  if (isPulse) {
    const body = blocksToRedditBody(blocks, true);
    return {
      kind: 'pulse',
      ts: msg.ts,
      channelId,
      channelName,
      isEod,
      title: header.slice(0, 295),
      body: body.slice(0, 39000),
      publishedEpoch,
    };
  }

  return null;
}

export class SlackRelayError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'SlackRelayError';
  }
}

export const FALLBACK_SLACK_CHANNEL_IDS: Record<string, string> = {
  trading: 'C09C9FGM8QY',
  'volatility-indices': 'C0CJWBD99QD',
  'crash-boom': 'C0CJWBE5E2Z',
  'step-indices': 'C0CJWBERH4M',
  'jump-indices': 'C0CK3GTA76V',
  'range-break': 'C0CKW1NCZR6',
  'daily-reset': 'C0CJWBH79RT',
  'forex-majors': 'C0CJWBHVAMT',
  'forex-minors': 'C0CKW1QGPEU',
  'fx-baskets': 'C0CJZM5LS4E',
  metals: 'C0CK5BEUT1S',
  'crypto-signals': 'C0CK3GYBY7K',
  'stock-indices': 'C0CK1ERLNNN',
};

export class SlackRelayClient {
  private readonly token: string;

  constructor(token: string) {
    this.token = token.trim();
  }

  private async api<T>(endpoint: string): Promise<T> {
    if (!this.token) {
      throw new SlackRelayError(
        'Slack relay token is not configured yet. Run `npx devvit settings set slackBotToken`.'
      );
    }
    for (let attempt = 0; attempt < 2; attempt++) {
      const resp = await fetch(`https://slack.com/api/${endpoint}`, {
        method: 'GET',
        headers: {
          Authorization: `Bearer ${this.token}`,
          Accept: 'application/json',
        },
      });
      const data = (await resp.json()) as { ok?: boolean; error?: string } & T;
      if ((resp.status === 429 || data.error === 'ratelimited') && attempt === 0) {
        const ra = Number(resp.headers.get('Retry-After') ?? '1');
        const delayMs = Math.round(Math.min(Math.max(Number.isFinite(ra) ? ra : 1, 0.4), 2.5) * 1000);
        await new Promise((resolve) => setTimeout(resolve, delayMs));
        continue;
      }
      if (!resp.ok || !data.ok) {
        throw new SlackRelayError(`Slack API ${endpoint.split('?')[0]} failed: ${data.error ?? resp.status}`);
      }
      return data;
    }
    throw new SlackRelayError(`Slack API ${endpoint.split('?')[0]} failed: ratelimited`);
  }

  async discoverChannels(): Promise<Record<string, string>> {
    const allowed = new Set(MARKET_CHANNELS.map((c) => c.id));
    const aliases: Record<string, string> = {
      'metals-commodities': 'metals',
    };
    const map: Record<string, string> = {};
    const listChannels = async (types: string): Promise<void> => {
      let cursor = '';
      for (let page = 0; page < 5; page++) {
        const qs = `conversations.list?types=${types}&exclude_archived=true&limit=200${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`;
        const res = await this.api<{
          channels?: { id: string; name: string }[];
          response_metadata?: { next_cursor?: string };
        }>(qs);
        for (const ch of res.channels ?? []) {
          const rawName = ch.name.toLowerCase();
          const canonical = aliases[rawName] ?? rawName;
          if (allowed.has(canonical)) {
            map[canonical] = ch.id;
          }
        }
        cursor = res.response_metadata?.next_cursor ?? '';
        if (!cursor) break;
      }
    };
    try {
      await listChannels('public_channel,private_channel');
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (/missing_scope/i.test(msg)) {
        await listChannels('public_channel');
      } else {
        throw err;
      }
    }
    for (const [chName, fallbackId] of Object.entries(FALLBACK_SLACK_CHANNEL_IDS)) {
      if (allowed.has(chName) && !map[chName]) {
        map[chName] = fallbackId;
      }
    }
    return map;
  }

  async fetchChannelHistory(channelId: string, limit = 12): Promise<SlackRawMessage[]> {
    const res = await this.api<{ messages?: SlackRawMessage[] }>(
      `conversations.history?channel=${encodeURIComponent(channelId)}&limit=${limit}`
    );
    return res.messages ?? [];
  }

  async fetchThreadReplies(channelId: string, parentTs: string, limit = 25): Promise<SlackRawMessage[]> {
    const res = await this.api<{ messages?: SlackRawMessage[] }>(
      `conversations.replies?channel=${encodeURIComponent(channelId)}&ts=${encodeURIComponent(parentTs)}&limit=${limit}`
    );
    return (res.messages ?? []).filter((m) => m.ts !== parentTs);
  }
}

export function computeLocalPositionSize(params: {
  entry: number;
  sl: number;
  tp1: number;
  tp2: number;
  tp3: number;
  equity: number;
  riskPct: number;
  sizeMult?: number;
  pipValue?: number;
  pipUnit?: string;
}) {
  const equity = Math.max(1, params.equity);
  const baseRiskPct = Math.max(0.05, Math.min(25, params.riskPct));
  const sizeMult = Math.max(0.1, Math.min(2, params.sizeMult ?? 1));
  const effectiveRiskPct = baseRiskPct * sizeMult;
  const riskAmount = equity * (effectiveRiskPct / 100);
  const stopDistance = Math.abs(params.entry - params.sl);
  if (stopDistance <= 1e-12) {
    throw new Error('Entry and Stop Loss cannot be identical');
  }
  const units = riskAmount / stopDistance;
  const pipValue = params.pipValue && params.pipValue > 0 ? params.pipValue : 0.01;
  return {
    entry: params.entry,
    sl: params.sl,
    tp1: params.tp1,
    tp2: params.tp2,
    tp3: params.tp3,
    equity,
    base_risk_pct: baseRiskPct,
    size_mult: sizeMult,
    effective_risk_pct: effectiveRiskPct,
    risk_amount: riskAmount,
    stop_distance: stopDistance,
    units,
    stop_pips: stopDistance / pipValue,
    pip_unit: params.pipUnit || 'pts',
    tp1_profit: Math.abs(params.tp1 - params.entry) * units,
    tp2_profit: Math.abs(params.tp2 - params.entry) * units,
    tp3_profit: Math.abs(params.tp3 - params.entry) * units,
  };
}
