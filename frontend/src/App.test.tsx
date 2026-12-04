import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from './App';
import { dashboard, race, ready, responseFor } from './test/fixtures';
import type { Envelope } from './types';

let envelope: Envelope;
let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  envelope = ready;
  fetchMock = vi.fn(async (url: string) => new Response(JSON.stringify(responseFor(url, envelope)), { status: 200, headers: { 'Content-Type': 'application/json' } }));
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

describe('race dashboard', () => {
  it('renders real API forecasts, searches the field, and sorts probabilities', async () => {
    render(<App />);
    await screen.findByText('WINNER PICK');
    expect(screen.getAllByText('41.0%').length).toBeGreaterThan(0);
    const table = screen.getByRole('table');
    expect(within(table).getByText('Lando Norris')).toBeInTheDocument();
    await userEvent.type(screen.getByRole('textbox', { name: 'Find a driver or team' }), 'Ferrari');
    expect(within(table).queryByText('Lando Norris')).not.toBeInTheDocument();
    expect(within(table).getByText('Charles Leclerc')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Win chance' }));
    expect(screen.getByRole('button', { name: 'Win chance' }).closest('th')).toHaveAttribute('aria-sort', 'descending');
  });

  it('shows qualifying-pending state without fabricated driver picks', async () => {
    envelope = { status: 'awaiting_qualifying', frozen: false, forecast: null };
    render(<App />);
    await screen.findByRole('heading', { name: 'The grid is still taking shape.' });
    expect(screen.queryByText('WINNER PICK')).not.toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('switches races without keeping the previous race’s forecast', async () => {
    render(<App />);
    await screen.findByText('WINNER PICK');
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Grand Prix' }), `${race.season}/22`);
    await screen.findByRole('heading', { name: 'No pre-race forecast was saved.' });
    expect(screen.queryByText('WINNER PICK')).not.toBeInTheDocument();
  });

  it('keeps saved forecasts separate from model backtests', async () => {
    render(<App />);
    await screen.findByText('WINNER PICK');
    await userEvent.click(screen.getByRole('button', { name: /Race history/ }));
    expect(screen.getByText('Winner correct')).toBeInTheDocument();
    expect(screen.getByText('3 of 3 podium candidates correct')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Model insights/ }));
    expect(screen.getByText('70.0%')).toBeInTheDocument();
    expect(screen.getByText(/Qualifying order picked more winners/)).toBeInTheDocument();
  });

  it('queues a refresh through POST and reports acceptance', async () => {
    render(<App />);
    await screen.findByText('WINNER PICK');
    await userEvent.click(screen.getByRole('button', { name: /Refresh data/ }));
    expect(await screen.findByText(/Update queued/)).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url, options]) => url === '/api/refresh' && options.method === 'POST')).toBe(true);
  });

  it('shows a disconnected state with a reconnect action', async () => {
    fetchMock.mockRejectedValue(new Error('Network unavailable'));
    render(<App />);
    expect(await screen.findByText('Couldn’t connect to the API.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reconnect' })).toBeInTheDocument();
  });

  it('provides driver comparisons using the selected forecast', async () => {
    render(<App />);
    await screen.findByText('WINNER PICK');
    const first = screen.getByRole('combobox', { name: 'First driver' });
    await userEvent.selectOptions(first, 'hamilton');
    expect(first).toHaveValue('hamilton');
    expect(screen.getByRole('combobox', { name: 'Second driver' })).not.toHaveValue('hamilton');
  });

  it('explains an empty history without creating backfilled forecasts', async () => {
    fetchMock.mockImplementation(async (url: string) => new Response(JSON.stringify(url.startsWith('/api/history') ? { items: [] } : responseFor(url)), { status: 200 }));
    render(<App />);
    await screen.findByText('WINNER PICK');
    await userEvent.click(screen.getByRole('button', { name: /Race history/ }));
    expect(screen.getByRole('heading', { name: 'The archive starts with your next forecast' })).toBeInTheDocument();
  });

  it('surfaces stale data and source cooldown', async () => {
    fetchMock.mockImplementation(async (url: string) => new Response(JSON.stringify(url === '/api/status' ? {
      ...dashboard.status, data_stale: true, missing_results: true,
      updater: { ...dashboard.status.updater, last_job: { status: 'rate_limited', cooldown_until: new Date(Date.now() + 3600000).toISOString() } },
    } : responseFor(url)), { status: 200 }));
    render(<App />);
    expect(await screen.findByText('Some completed races are still missing results.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Updates paused' })).toBeDisabled();
  });
});
