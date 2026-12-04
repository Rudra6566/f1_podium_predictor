import type { DashboardData, Envelope, Forecast, Race } from '../types';

const now = Date.now();
const start = new Date(now + 2 * 86400000).toISOString();
export const race: Race = {
  season: new Date().getUTCFullYear(), round: 23, name: 'Abu Dhabi Grand Prix',
  circuit_ref: 'yas_marina', circuit_name: 'Yas Marina Circuit', country: 'United Arab Emirates',
  race_date: start.slice(0, 10), start_at: start,
  qualifying_at: new Date(now - 3 * 3600000).toISOString(), qualifying_count: 4, result_count: 0,
};
export const pastRace: Race = { ...race, round: 22, name: 'Qatar Grand Prix', country: 'Qatar',
  circuit_ref: 'losail', circuit_name: 'Lusail International Circuit',
  race_date: new Date(now - 7 * 86400000).toISOString().slice(0, 10),
  qualifying_at: new Date(now - 8 * 86400000).toISOString(),
  start_at: new Date(now - 7 * 86400000).toISOString() };
export const forecast: Forecast = {
  season: race.season, round: race.round, race_name: race.name,
  generated_at: new Date(now - 3600000).toISOString(), model_version: 'test-model', winner: 'norris',
  podium_candidates: ['norris', 'leclerc', 'max_verstappen'], training_data_cutoff: '2026-11-01',
  drivers: [
    { driver_ref: 'norris', driver_name: 'Lando Norris', team_ref: 'mclaren', team_name: 'McLaren', qualifying_position: 1, win_probability: .41, podium_probability: .73, position_probabilities: { P1: .41, P2: .2, P3: .12, outside_podium: .27 } },
    { driver_ref: 'leclerc', driver_name: 'Charles Leclerc', team_ref: 'ferrari', team_name: 'Ferrari', qualifying_position: 2, win_probability: .25, podium_probability: .67, position_probabilities: { P1: .25, P2: .25, P3: .17, outside_podium: .33 } },
    { driver_ref: 'max_verstappen', driver_name: 'Max Verstappen', team_ref: 'red_bull', team_name: 'Red Bull', qualifying_position: 3, win_probability: .29, podium_probability: .61, position_probabilities: { P1: .29, P2: .18, P3: .14, outside_podium: .39 } },
    { driver_ref: 'hamilton', driver_name: 'Lewis Hamilton', team_ref: 'ferrari', team_name: 'Ferrari', qualifying_position: 4, win_probability: .05, podium_probability: .35, position_probabilities: { P1: .05, P2: .1, P3: .2, outside_podium: .65 } },
  ],
};
export const ready: Envelope = { status: 'ready', frozen: false, forecast };
export const dashboard: DashboardData = {
  next: race,
  status: { data_stale: false, missing_results: false, server_time: new Date(now).toISOString(),
    last_successful_sync: new Date(now - 1800000).toISOString(), latest_result: { name: 'Mexico City Grand Prix', race_date: '2026-11-01' },
    counts: { races: 607, drivers: 163, results: 12811 }, updater: { available: true, queued: false, running: false, last_job: null } },
  model: { version: 'test-model', created_at: new Date(now).toISOString(), data_cutoff: '2026-11-01', selection: { start_year: 1995 }, features: ['qualifying_position', 'driver_form', 'team_form', 'circuit_ref'],
    evaluation: { races: 20, winner_accuracy: .65, podium_hits_per_race: 1.9, log_loss: .322, brier_score: .166, calibration_error: .027 },
    qualifying_baseline: { races: 20, winner_accuracy: .7, podium_hits_per_race: 1.85, log_loss: .688, brier_score: .277, calibration_error: .11 } },
  history: [{ forecast, calendar_matches: true, winner_correct: true, podium_hits: 3,
    actual_results: [{ driver_ref: 'norris', finish_order: 1 }, { driver_ref: 'leclerc', finish_order: 2 }, { driver_ref: 'max_verstappen', finish_order: 3 }] }],
};

export function responseFor(url: string, envelope: Envelope = ready) {
  if (url === '/api/status') return dashboard.status;
  if (url === '/api/races/next') return { race };
  if (url.startsWith('/api/races?')) return { races: [pastRace, race] };
  if (url.endsWith('/22/predictions')) return { status: 'no_forecast', frozen: true, forecast: null };
  if (url.endsWith('/predictions')) return envelope;
  if (url === '/api/model') return { status: 'ready', model: dashboard.model };
  if (url.startsWith('/api/history')) return { items: dashboard.history };
  if (url === '/api/refresh') return { status: 'queued' };
  return {};
}
