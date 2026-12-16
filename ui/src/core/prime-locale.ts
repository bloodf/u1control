// Primitive labels (empty lists, dialog close…) for every page language, provided by ui-foundation 6.0.
import { uiLocale, type UiTexts } from '@orca-plugins/ui-foundation/src';
import type { Locale } from './i18n-core';

/** The labels the UI primitives use for a page language; undefined keeps English. */
export function primeLocale(locale: Locale): Partial<UiTexts> | undefined {
  return locale === 'en' ? undefined : uiLocale(locale);
}
