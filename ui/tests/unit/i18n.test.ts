// Nine complete dictionaries (Polish and Russian add "_few" / "_many" plural forms, Czech "_few") with the same placeholders, plural pairs and the number/date/duration formats.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { en, ptBR } from '../../src/core/messages.ts';
import { es } from '../../src/core/messages-es.ts';
import { de } from '../../src/core/messages-de.ts';
import { zhCN } from '../../src/core/messages-zh.ts';
import { pl } from '../../src/core/messages-pl.ts';
import { cs } from '../../src/core/messages-cs.ts';
import { ru } from '../../src/core/messages-ru.ts';
import { fr } from '../../src/core/messages-fr.ts';
import { formats, normalizeLocale, pluralKey, resolveLocale, LOCALES, type Locale } from '../../src/core/i18n-core.ts';

const DICTS: Record<Locale, Record<string, string>> = { en, 'pt-BR': ptBR, es, de, 'zh-CN': zhCN, pl, cs, ru, fr };
const holes = (s: string) => (s.match(/\{\w+\}/g) ?? []).sort();

test('every language has every key, no extra key, no empty text', () => {
  const keys = Object.keys(en).sort();
  // Polish and Russian add "_few" and "_many" next to every "_one" / "_other" pair
  const plural = Object.keys(en).filter(k => k.endsWith('_one')).flatMap(k => [k.replace(/_one$/, '_few'), k.replace(/_one$/, '_many')]);
  for (const l of LOCALES) {
    const extra = l === 'pl' || l === 'ru' ? plural : l === 'cs' ? plural.filter(k => k.endsWith('_few')) : [];
    assert.deepEqual(Object.keys(DICTS[l]).sort(), [...keys, ...extra].sort(), l);
    for (const k of extra) assert.deepEqual(holes(DICTS[l][k]), holes((en as Record<string, string>)[k.replace(/_(few|many)$/, '_other')]), `${l} ${k}`);
    for (const k of keys) assert.ok(DICTS[l][k].trim(), `${l} ${k} empty`);
  }
});

test('every translation keeps the English placeholders', () => {
  for (const l of LOCALES) for (const [k, v] of Object.entries(en)) assert.deepEqual(holes(DICTS[l][k]), holes(v), `${l} ${k}`);
});

test('new languages are really translated (most texts differ from English)', () => {
  for (const l of ['es', 'de', 'zh-CN', 'pl', 'cs', 'ru', 'fr'] as const) {
    const same = Object.keys(en).filter(k => DICTS[l][k] === (en as Record<string, string>)[k] && /[a-z]{4}/.test(DICTS[l][k]));
    assert.ok(same.length < Object.keys(en).length * 0.05, `${l}: ${same.length} same as English: ${same.slice(0, 20).join(', ')}`);
  }
  for (const v of Object.values(zhCN)) assert.ok(!/[一-鿿][,:;!?]/.test(v), 'Chinese punctuation after Chinese text: ' + v);
});

test('plural keys exist in pairs; Chinese uses the "other" form', () => {
  const bases = Object.keys(en).filter(k => k.endsWith('_one')).map(k => k.slice(0, -4));
  assert.ok(bases.length > 0);
  for (const b of bases) assert.ok(`${b}_other` in en, b);
  assert.equal(pluralKey('pt-BR', 'x', 0), 'x_other', 'Portuguese 0 is "one" by CLDR, but "_one" says 1'); assert.equal(pluralKey('pt-BR', 'x', 1), 'x_one');
  assert.equal(pluralKey('en', 'x', 1), 'x_one'); assert.equal(pluralKey('de', 'x', 2), 'x_other');
  assert.equal(pluralKey('es', 'x', 1), 'x_one'); assert.equal(pluralKey('zh-CN', 'x', 1), 'x_other');
});

test('French: fr, fr_FR and fr-CA read French; "_one" only for 1, the language name in every list', () => {
  for (const code of ['fr', 'fr_FR', 'fr-CA', 'FR', 'fr-BE']) assert.equal(normalizeLocale(code), 'fr', code);
  assert.equal(resolveLocale('auto', 'fr_FR', ['en-US']), 'fr'); assert.equal(resolveLocale('auto', null, ['fr-CA', 'en']), 'fr');
  assert.equal(resolveLocale('fr', 'de_DE', []), 'fr'); assert.equal(resolveLocale('auto', 'ja_JP', ['nl-NL']), 'en');
  assert.ok(LOCALES.includes('fr'));
  const dict = fr as Record<string, string>;
  const say = (base: string, n: number) => dict[pluralKey('fr', base, n, dict)].replace('{n}', String(n));
  assert.equal(pluralKey('fr', 'tl.count', 1, dict), 'tl.count_one');
  assert.equal(pluralKey('fr', 'tl.count', 0, dict), 'tl.count_other', 'French 0 is "one" by CLDR, but "_one" says 1');
  assert.equal(pluralKey('fr', 'tl.count', 1_000_000, dict), 'tl.count_other', 'CLDR "many" falls back to "_other"');
  assert.equal(say('tl.count', 1), '1 vidéo'); assert.equal(say('tl.count', 2), '2 vidéos');
  for (const l of LOCALES) assert.equal(DICTS[l]['lang.fr'], 'Français', l);
});

test('French typography fits the page font: U+00A0 before ;:?! and inside « », never U+202F or Ÿ', () => {
  for (const [k, v] of Object.entries(fr)) {
    assert.ok(!/[\u202f\u0178]/.test(v), `fr ${k}: ${v}`);
    assert.ok(!/ [:;?!»]|« /.test(v), `fr ${k}: plain space where U+00A0 belongs: ${v}`);
  }
  assert.ok(Object.values(fr).some(v => v.includes('\u00a0:')), 'no-break spaces present');
  const f = formats('fr', { hm: fr['dur.hm'], m: fr['dur.m'] });
  for (const text of [f.number(1234.5, 1), f.grams(12345), f.dateTime(Date.UTC(2026, 10, 16, 12) / 1000), f.time(0)]) assert.ok(!text.includes('\u202f'), text);
  assert.equal(f.number(1234.5, 1), '1\u00a0234,5');
});

test('Polish plurals: one, few and many by Intl.PluralRules(\'pl\')', () => {
  const dict = pl as Record<string, string>;
  const say = (base: string, n: number) => dict[pluralKey('pl', base, n, dict)].replace('{n}', String(n));
  assert.equal(say('tl.count', 1), '1 nagranie');
  assert.equal(say('tl.count', 2), '2 nagrania');
  assert.equal(say('tl.count', 5), '5 nagrań');
  assert.equal(say('tl.count', 12), '12 nagrań');
  assert.equal(say('tl.count', 22), '22 nagrania');
  assert.equal(say('setup.sendWarn', 22), 'Wyślij do U1 z 22 ostrzeżeniami');
  assert.equal(say('usage.count', 0), '0 niepotwierdzonych zużyć');
  // a dictionary without the extra forms keeps its one/other pair
  assert.equal(pluralKey('pl', 'tl.count', 5), 'tl.count_other');
  assert.equal(pluralKey('de', 'tl.count', 1, de as Record<string, string>), 'tl.count_one');
});

test('Czech plurals: one, few and other by Intl.PluralRules(\'cs\')', () => {
  const dict = cs as Record<string, string>;
  const say = (base: string, n: number) => dict[pluralKey('cs', base, n, dict)].replace('{n}', String(n));
  assert.equal(say('tl.count', 1), '1 video');
  assert.equal(say('tl.count', 3), '3 videa');
  assert.equal(say('tl.count', 5), '5 videí');
  assert.equal(say('files.count', 22), '22 souborů');
  assert.equal(say('setup.layers', 4), '4 vrstvy');
});

test('Russian plurals: one, few and many by Intl.PluralRules(\'ru\')', () => {
  const dict = ru as Record<string, string>;
  const say = (base: string, n: number) => dict[pluralKey('ru', base, n, dict)].replace('{n}', String(n));
  assert.equal(pluralKey('ru', 'tl.count', 1, dict), 'tl.count_one');
  assert.equal(pluralKey('ru', 'tl.count', 21, dict), 'tl.count_other', '21 is "one" in Russian; "_one" says 1');
  for (const n of [2, 4, 22]) assert.equal(pluralKey('ru', 'tl.count', n, dict), 'tl.count_few', String(n));
  for (const n of [0, 5, 11, 12, 25]) assert.equal(pluralKey('ru', 'tl.count', n, dict), 'tl.count_many', String(n));
  assert.equal(say('stock.spools', 1), '1 катушка');
  assert.equal(say('stock.spools', 3), '3 катушки');
  assert.equal(say('stock.spools', 5), '5 катушек');
  assert.equal(say('stock.spools', 22), '22 катушки');
  assert.equal(say('stock.spools', 21), '21 катушка');
  assert.equal(say('files.count', 31), '31 файл');
  assert.equal(say('files.count', 0), '0 файлов');
  assert.equal(say('setup.sendWarn', 11), 'Отправить на U1 с 11 предупреждениями');
});

test('numbers, sizes, durations and dates follow the language', () => {
  const f = (l: Locale) => formats(l, { hm: DICTS[l]['dur.hm'], m: DICTS[l]['dur.m'] });
  assert.equal(f('de').number(1234.5, 1), '1.234,5'); assert.equal(f('en').number(1234.5, 1), '1,234.5');
  assert.equal(f('es').number(0.5, 1), '0,5');
  assert.equal(f('de').grams(1234.4), '1.234 g'); assert.equal(f('zh-CN').grams(null), '? g');
  assert.equal(f('de').bytes(2_500_000), '2,5 MB'); assert.equal(f('en').bytes(2_500_000_000), '2.5 GB');
  assert.equal(f('zh-CN').duration(3900), '1 小时 5 分钟'); assert.equal(f('de').duration(300), '5 min');
  assert.equal(f('es').duration(null), '—');
  const day = Date.UTC(2026, 10, 16, 12) / 1000;
  assert.match(f('de').dateTime(day), /16\.11\.26/); assert.match(f('pl').dateTime(day), /16\.11\.2026/);
  assert.equal(f('pl').number(1234.5, 1), '1234,5'); assert.equal(f('pl').duration(3900), '1 h 5 min');
  const at = Date.UTC(2026, 10, 16, 14, 30) / 1000, local = new Date(at * 1000);
  const h24 = `${local.getHours()}:${String(local.getMinutes()).padStart(2, '0')}`;
  assert.match(formats('en', { hm: '', m: '' }, '24').time(at), new RegExp(`^0?${h24}$`));   // Settings > Language > Clock
  assert.match(formats('de', { hm: '', m: '' }, '12').time(at), /AM|PM|vorm|nachm/i);
  assert.equal(formats('en', { hm: '', m: '' }, 'auto').time(at), formats('en', { hm: '', m: '' }).time(at));
  assert.match(f('cs').number(1234.5, 1), /^1\s234,5$/); assert.match(f('cs').dateTime(day), /16\.\s?11\.\s?26/); assert.match(f('zh-CN').dateTime(day), /2026\/11\/16/);
  assert.match(f('ru').number(1234.5, 1), /^1\s234,5$/); assert.match(f('ru').dateTime(day), /16\.11\.2026/);
});

test('when: a time of day today, a date and time on any other day (U1-061)', () => {
  const f = formats('en', { hm: '', m: '' }, '24');
  const at = (d: number, h: number) => new Date(2026, 11, d, h, 5).getTime() / 1000;
  const now = at(13, 10);
  assert.equal(f.when(at(13, 8), now), f.time(at(13, 8)), 'same day: the time');
  assert.equal(f.when(at(14, 9), now), f.dateTime(at(14, 9)), 'next day: with the date');
  assert.equal(f.when(at(11, 14), now), f.dateTime(at(11, 14)), 'two days ago: with the date');
  assert.notEqual(f.when(at(11, 14), now), f.time(at(11, 14)));
});
