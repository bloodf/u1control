// Locale resolution, kept free of Vue so the unit tests can import it directly.
export const LOCALES = ['en', 'pt-BR', 'es', 'de', 'zh-CN', 'pl', 'cs', 'ru', 'fr'] as const;
export type Locale = (typeof LOCALES)[number];
export type LangPref = 'auto' | Locale;

// Language subtag -> the page language that serves it. Every Chinese (zh_CN, zh_TW, zh-Hant…) reads zh-CN:
// OrcaSlicer's Traditional Chinese users get Simplified text rather than English.
const BY_LANGUAGE: Record<string, Locale> = { en: 'en', pt: 'pt-BR', es: 'es', de: 'de', zh: 'zh-CN', pl: 'pl', cs: 'cs', ru: 'ru', fr: 'fr' };

export const isLocale = (value: unknown): value is Locale => (LOCALES as readonly unknown[]).includes(value);

/** OrcaSlicer's or the browser's code ("pt_BR", "de", "zh_CN", "pl_PL", "cs_CZ", "ru_RU", "fr_FR", "es-MX") → a page language; anything else → null (caller falls back). */
export function normalizeLocale(value: unknown): Locale | null {
  if (typeof value !== 'string' || !value.trim()) return null;
  return BY_LANGUAGE[value.trim().replace(/_/g, '-').toLowerCase().split('-')[0]] ?? null;
}

/** Explicit choice first, then the host's language, then the browser's, then English. */
export function resolveLocale(pref: LangPref, host: unknown, browser: readonly string[]): Locale {
  if (isLocale(pref)) return pref;
  return normalizeLocale(host) ?? browser.map(normalizeLocale).find((l): l is Locale => !!l) ?? 'en';
}

export function interpolate(text: string, params?: Record<string, unknown>): string {
  if (!params) return text;
  return text.replace(/\{(\w+)\}/g, (_, k: string) => (k in params ? String(params[k]) : `{${k}}`));
}

/** "<base>_one" for the language's singular, "<base>_other" otherwise (Chinese has no singular form). A language with
 *  more forms has them in its dictionary (Polish and Russian "_few", "_many"; Czech "_few"), picked by the same Intl rule when `dict` holds them. */
export function pluralKey(locale: Locale, base: string, n: number, dict?: Record<string, string>): string {
  // "_one" texts are written for exactly one ("1 arquivo"); Portuguese and French also put 0 in "one", which read "1 arquivo" for no files.
  const rule = new Intl.PluralRules(locale).select(n);
  const form = rule === 'one' && n !== 1 ? 'other' : rule;
  if (dict && `${base}_${form}` in dict) return `${base}_${form}`;
  return form === 'one' ? `${base}_one` : `${base}_other`;
}

export type ClockPref = 'auto' | '24' | '12';
export const isClock = (value: unknown): value is ClockPref => value === 'auto' || value === '24' || value === '12';

/** Number, date and size formats of one language. Units are SI symbols; hours and minutes are words where the language writes them (texts).
 *  `clock`: times of day on a 24-hour or 12-hour clock; 'auto' keeps the language's usual one. */
export function formats(locale: Locale, texts: { hm: string; m: string }, clock: ClockPref = 'auto') {
  const hour12 = clock === 'auto' ? {} : { hour12: clock === '12' };
  // French groups digits with U+202F, which the page font (Manrope) lacks: the no-break space it has instead.
  const nb = (text: string) => text.replace(/\u202f/g, '\u00a0');
  const nf = (x: number, max: number, min = 0) => nb(new Intl.NumberFormat(locale, { maximumFractionDigits: max, minimumFractionDigits: min }).format(x));
  return {
    number: (v: number, digits = 0) => nf(v, digits, digits),
    grams: (v: number | null | undefined) => (v == null ? '? g' : `${nf(Math.round(v), 0)} g`),
    bytes: (b: number | null | undefined) => (b == null ? '' : b >= 999.95e6 ? `${nf(b / 1e9, 1)} GB` : b >= 999.5e3 ? `${nf(b / 1e6, 1)} MB` : `${nf(b / 1e3, 0)} kB`),
    duration(s: number | null | undefined): string {
      if (s == null || !isFinite(s)) return '—';
      s = Math.max(0, s);
      const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
      return interpolate(h ? texts.hm : texts.m, { h, m });
    },
    dateTime: (unix: number) => nb(new Intl.DateTimeFormat(locale, { dateStyle: 'short', timeStyle: 'short', ...hour12 }).format(new Date(unix * 1000))),
    time: (unix: number) => nb(new Intl.DateTimeFormat(locale, { timeStyle: 'short', ...hour12 }).format(new Date(unix * 1000))),
    /** The time of day when `unix` is on today's local date, else the date and time. */
    when(unix: number, now = Date.now() / 1000): string {
      return new Date(unix * 1000).toDateString() === new Date(now * 1000).toDateString() ? this.time(unix) : this.dateTime(unix);
    },
  };
}
