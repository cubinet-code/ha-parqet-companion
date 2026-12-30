import { describe, expect, it } from 'vitest';
import { resolveCurrencySymbol } from './utils';

describe('resolveCurrencySymbol', () => {
  it.each([
    ['EUR', '€'],
    ['USD', '$'],
    ['GBP', '£'],
    ['CHF', 'CHF\u00a0'],
  ])('derives the symbol for %s', (currency, symbol) => {
    expect(resolveCurrencySymbol(undefined, currency)).toBe(symbol);
  });

  it('ignores the € that the card editor used to save by default', () => {
    expect(resolveCurrencySymbol('€', 'USD')).toBe('$');
  });

  it('keeps any other configured symbol', () => {
    expect(resolveCurrencySymbol('US$', 'USD')).toBe('US$');
  });

  it('falls back to € when the currency is unknown', () => {
    expect(resolveCurrencySymbol(undefined, undefined)).toBe('€');
  });
});
