import { afterEach, describe, expect, it, vi } from 'vitest';
import { ParqetActivitiesView } from './activities-view';
import { fmtCurrency } from '../utils';
import type { Activity, ParqetCardConfig } from '../types';

async function mainAmount(activity: Partial<Activity>): Promise<string | undefined> {
  const view = new ParqetActivitiesView();
  view.hass = {
    states: {},
    connection: {
      sendMessagePromise: vi.fn().mockImplementation((msg: { type: string }) =>
        Promise.resolve(msg.type === 'parqet/get_holdings'
          ? { holdings: [] }
          : {
            activities: [{ currency: 'EUR', datetime: '2026-01-10T00:00:00Z', ...activity }],
            cursor: null,
          })),
    },
  };
  view.portfolio = { entryId: 'entry-1', portfolioId: 'portfolio-1', name: 'Demo' } as ParqetActivitiesView['portfolio'];
  view.config = {} as ParqetCardConfig;
  document.body.append(view);
  await new Promise((resolve) => setTimeout(resolve, 0));
  await view.updateComplete;
  return view.shadowRoot?.querySelector('.amount')?.textContent ?? undefined;
}

describe('activity amount', () => {
  afterEach(() => document.body.replaceChildren());

  it('shows fee plus tax when a fees/taxes entry has no amount', async () => {
    expect(await mainAmount({ type: 'fees_taxes', amount: 0, fee: 1.5, tax: 0.25 }))
      .toBe(fmtCurrency(1.75));
  });

  it('keeps the amount of a fees/taxes entry that has one', async () => {
    expect(await mainAmount({ type: 'fees_taxes', amount: 3, fee: 1.5 })).toBe(fmtCurrency(3));
  });

  it('does not replace a zero amount on other entries', async () => {
    expect(await mainAmount({ type: 'sell', amount: 0, fee: 1.5 })).toBe(fmtCurrency(0));
  });
});
