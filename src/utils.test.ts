import { describe, expect, it } from 'vitest';
import { fmtCurrency, fmtPrice, fmtQuantity, resolveCurrencySymbol } from './utils';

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

// Separators depend on the locale of the machine running the tests.
const num = (v: number, digits: number) =>
  v.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });

describe('fmtCurrency', () => {
  it('puts the minus sign before the symbol', () => {
    expect(fmtCurrency(-2429.37, '€')).toBe(`-€${num(2429.37, 2)}`);
    expect(fmtCurrency(-5, 'CHF\u00a0')).toBe(`-CHF\u00a0${num(5, 2)}`);
  });

  it('shows no sign for positive amounts or losses that round to zero', () => {
    expect(fmtCurrency(2429.37, '€')).toBe(`€${num(2429.37, 2)}`);
    expect(fmtCurrency(-0.001, '€')).toBe(`€${num(0, 2)}`);
  });

  it('shows a dash for missing amounts', () => {
    expect(fmtCurrency(null)).toBe('—');
  });
});

describe('fmtQuantity', () => {
  it('rounds to four decimals', () => {
    expect(fmtQuantity(9331.661464324925)).toBe(num(9331.6615, 4));
  });

  it('adds no decimals to whole quantities', () => {
    expect(fmtQuantity(125)).toBe('125');
  });

  it('keeps small crypto quantities readable', () => {
    expect(fmtQuantity(0.00012345)).toBe(num(0.00012345, 8));
  });
});

describe('fmtPrice', () => {
  it.each([
    [74.654, 2],
    [1, 2],
    [0.37, 2],
    [0.0331, 4],
    [0.00001234, 8],
  ])('shows %s with %i decimals', (price, digits) => {
    expect(fmtPrice(price, '€')).toBe(`€${num(price, digits)}`);
  });

  it('keeps the minus sign of small negative prices', () => {
    expect(fmtPrice(-0.004, '€')).toBe(`-€${num(0.004, 3)}`);
  });

  it('rounds small dividends to four decimals', () => {
    expect(fmtPrice(1901.68 / 57500, '€')).toBe(`€${num(0.0331, 4)}`);
  });
});
