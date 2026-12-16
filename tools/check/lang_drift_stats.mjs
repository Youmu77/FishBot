#!/usr/bin/env node
/**
 * 会话日志语言漂移统计（只读）。
 * 判据与本地插件 dsh-language-drift-cut 的 guard.mjs 同源（2026-12-15 07:42 起）：
 *   英文功能词密度 = funcWords / words（英文词 ≥ 50 才判定），密度 ≥ threshold 即判 drift。
 *   围栏/行内代码/引号内的引用区与标识符不进分母。
 * 与 @max-null/dsh-allostasis 0.6.3 的 dist/drift.js 有一处不同：原版「汉字数 ≥ 英文词数直接算中文」
 * 的豁免已去掉（中英混杂时原版会放行高密度的英文思考）；判据以插件为准。
 *
 * 用法：
 *   node tools/check/lang_drift_stats.mjs                    # ~/.dsh/sessions 下最近修改的会话
 *   node tools/check/lang_drift_stats.mjs --session <path>   # 指定 session.v4.jsonl.zstd
 *   node tools/check/lang_drift_stats.mjs --threshold 0.15 --json --verbose
 */
import fs from 'node:fs';
import zlib from 'node:zlib';
import path from 'node:path';
import os from 'node:os';

const FUNC_WORDS = new Set(('the is are was were and or but to of in that this with for it as be not if on at by from an a ' +
  'we i you they have has will can should would there which when what how so then than also all ' +
  'one two no yes do does did its their our my his her them these those been being more most some ' +
  'any each both into over after before while because however thus therefore instead about only ' +
  'just even still yet first second next last new same other such per here where who whose must ' +
  'may might shall').split(' '));
const QUOTED_PATTERNS = [/```[\s\S]*?```/g, /`[^`\n]*`/g, /「[^」\n]*」/g, /『[^』\n]*』/g, /“[^”\n]*”/g, /"[^"\n]*"/g];
const NATURAL_WORD = /[A-Za-z]+(?:'[a-z]+)?/g;
const DEFAULT_THRESHOLD = 0.15;
const MIN_WORDS = 50;

function stripQuotations(text) { return QUOTED_PATTERNS.reduce((carry, pattern) => carry.replace(pattern, ' '), text); }
function naturalWords(text) {
  return (text.match(NATURAL_WORD) ?? []).filter((w) => {
    if (w.length < 2) return false;
    if (w === w.toUpperCase()) return false;
    if (/[A-Z]/.test(w.slice(1))) return false;
    return true;
  });
}
export function measureThinking(text) {
  const cjk = text.match(/[\u4e00-\u9fff]/g)?.length ?? 0;
  const words = naturalWords(stripQuotations(text));
  const funcWords = words.filter((w) => FUNC_WORDS.has(w.toLowerCase())).length;
  return { chars: text.length, cjk, cjkRatio: text.length ? cjk / text.length : 0, words: words.length, funcWords, funcDensity: words.length ? funcWords / words.length : 0 };
}
export function verdict(metrics, threshold = DEFAULT_THRESHOLD) {
  if (metrics.words < MIN_WORDS) return 'insufficient';
  return metrics.funcDensity >= threshold ? 'drift' : 'chinese';
}

function readZstdJsonl(file) {
  const buf = fs.readFileSync(file);
  const marks = [];
  for (let i = 0; i + 4 <= buf.length; i++) {
    if (buf[i] === 0x28 && buf[i + 1] === 0xb5 && buf[i + 2] === 0x2f && buf[i + 3] === 0xfd) marks.push(i);
  }
  if (!marks.length) throw new Error('不是 zstd 帧文件: ' + file);
  let out = '', fail = 0;
  for (let k = 0; k < marks.length; k++) {
    const s = marks[k], e = k + 1 < marks.length ? marks[k + 1] : buf.length;
    try { out += zlib.zstdDecompressSync(buf.subarray(s, e)).toString('utf8'); } catch { fail++; }
  }
  return { lines: out.split('\n').filter(Boolean), frames: marks.length, fail };
}

function findLatestSession() {
  const root = path.join(os.homedir(), '.dsh', 'sessions');
  const found = [];
  const walk = (d) => {
    let ents; try { ents = fs.readdirSync(d, { withFileTypes: true }); } catch { return; }
    for (const ent of ents) {
      const p = path.join(d, ent.name);
      if (ent.isDirectory()) walk(p);
      else if (ent.name === 'session.v4.jsonl.zstd') found.push({ p, m: fs.statSync(p).mtimeMs });
    }
  };
  walk(root);
  found.sort((a, b) => b.m - a.m);
  return found[0]?.p ?? null;
}

function detectThreshold() {
  const p = path.join(os.homedir(), '.dsh', 'profiles', 'desktop', 'cordis.patch.yml');
  try {
    const ls = fs.readFileSync(p, 'utf8').split('\n');
    let inAllo = false;
    for (const l of ls) {
      if (/^-\s+id:\s*allostasis\b/.test(l)) { inAllo = true; continue; }
      if (inAllo && /^-\s/.test(l)) break;
      if (inAllo) { const m = l.match(/^\s+driftThreshold:\s*([0-9.]+)/); if (m) return { value: Number(m[1]), source: p }; }
    }
  } catch { /* 没有 profile 文件就用默认值 */ }
  return { value: DEFAULT_THRESHOLD, source: 'allostasis 默认' };
}

function eventText(ev) {
  const c = ev?.data?.message?.content ?? ev?.data?.content ?? [];
  if (typeof c === 'string') return c;
  return c.map((x) => (typeof x === 'string' ? x : (x?.text ?? ''))).join('\n');
}

function main() {
  const argv = process.argv.slice(2);
  let session = null, thresholdArg = null, json = false, verbose = false;
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--session') session = argv[++i];
    else if (argv[i] === '--threshold') thresholdArg = Number(argv[++i]);
    else if (argv[i] === '--json') json = true;
    else if (argv[i] === '--verbose') verbose = true;
    else if (!argv[i].startsWith('--') && !session) session = argv[i];
  }
  if (!session) session = findLatestSession();
  if (!session) { console.error('找不到会话日志；用 --session <path> 指定'); process.exit(2); }
  const det = thresholdArg != null ? { value: thresholdArg, source: '--threshold' } : detectThreshold();
  const threshold = det.value;
  const { lines, frames, fail } = readZstdJsonl(session);
  const events = [];
  for (const l of lines) { try { events.push(JSON.parse(l)); } catch { /* 跳过半截行 */ } }
  const steps = [];
  for (const ev of events) {
    if (ev.type !== 'assistant/message') continue;
    const content = ev?.data?.message?.content ?? [];
    const rtext = content.filter((c) => c?.type === 'reasoning').map((c) => c.text ?? '').join('\n');
    if (!rtext) continue;
    const m = measureThinking(rtext);
    steps.push({ seq: ev.seq, turn: ev.data?.turn ?? null, step: ev.data?.step ?? null, text: rtext, metrics: m, verdict: verdict(m, threshold) });
  }
  const counts = { drift: 0, chinese: 0, insufficient: 0 };
  for (const s of steps) counts[s.verdict]++;
  const judgeable = counts.drift + counts.chinese;
  const reminders = [];
  for (let i = 0; i < events.length; i++) {
    const ev = events[i];
    if (ev.type !== 'user/message') continue;
    const t = eventText(ev);
    if (!t.includes('语言漂移提醒')) continue;
    const si = steps.findIndex((s) => s.seq > ev.seq);
    const nxt = si >= 0 ? steps[si] : null;
    reminders.push({ seq: ev.seq, kind: ev.data?.source?.kind ?? null, nextVerdict: nxt?.verdict ?? null, nextSeq: nxt?.seq ?? null, nextTurn: nxt?.turn ?? null, nextStep: nxt?.step ?? null, text: t.slice(0, 120) });
  }
  const nexts = reminders.map((r) => r.nextVerdict);
  const recovered = nexts.filter((v) => v === 'chinese').length;
  const res = {
    session, frames, frameFail: fail, events: events.length,
    threshold, thresholdSource: det.source,
    reasoningSteps: steps.length, judgeable, counts,
    driftRateAmongJudgeable: judgeable ? counts.drift / judgeable : null,
    reminders: reminders.length, remindersAfterChinese: nexts.filter((v) => v === 'chinese').length,
    remindersAfterDrift: nexts.filter((v) => v === 'drift').length,
    remindersAfterInsufficient: nexts.filter((v) => v === 'insufficient').length,
    driftSteps: steps.filter((s) => s.verdict === 'drift').map((s) => ({ turn: s.turn, step: s.step, density: Number(s.metrics.funcDensity.toFixed(3)), words: s.metrics.words, cjk: s.metrics.cjk })),
  };
  if (json) { console.log(JSON.stringify(res, null, 2)); return; }
  console.log('== 会话语言漂移统计（dsh-language-drift-cut 同源判据；只读）==');
  console.log('会话文件:', session);
  console.log(`阈值: ${threshold}（来源: ${det.source}）  帧 ${frames}（解压失败 ${fail}）`);
  console.log(`事件 ${events.length}；带 reasoning 的 assistant 步 ${steps.length}`);
  console.log(`可判定(≥${MIN_WORDS} 英文词) ${judgeable}：drift ${counts.drift} / 中文 ${counts.chinese}；样本不足 ${counts.insufficient}`);
  console.log(`漂移率（drift / 可判定）: ${judgeable ? (counts.drift / judgeable * 100).toFixed(2) : '-'}%`);
  console.log(`漂移提醒 ${reminders.length} 次；提醒后的下一步: 中文 ${res.remindersAfterChinese} / drift ${res.remindersAfterDrift} / 样本不足 ${res.remindersAfterInsufficient}`);
  if (verbose && res.driftSteps.length) {
    console.log('\n漂移步（turn/step, funcDensity, words, cjk）:');
    for (const d of res.driftSteps) console.log(`  turn ${d.turn} step ${d.step}: ${d.density}  words=${d.words} cjk=${d.cjk}`);
  }
}
main();
