export interface Race {
  season: number; round: number; name: string; circuit_ref: string; circuit_name: string;
  country: string | null; race_date: string; start_at: string | null;
  qualifying_at: string | null; qualifying_count: number; result_count: number;
}
export interface Driver {
  driver_ref: string; driver_name: string; team_ref: string; team_name: string;
  qualifying_position: number | null; win_probability: number; podium_probability: number;
  position_probabilities: Record<string, number>;
}
export interface Forecast {
  season: number; round: number; race_name: string; generated_at: string;
  model_version: string; winner: string; podium_candidates: string[]; drivers: Driver[];
  data_as_of?: string | null; data_stale?: boolean; training_data_cutoff?: string;
}
export interface Envelope {
  status: 'ready' | 'awaiting_qualifying' | 'awaiting_update' | 'model_unavailable' | 'no_forecast' | 'schedule_unconfirmed';
  frozen: boolean; forecast: Forecast | null;
}
export interface Metrics {
  races: number; winner_accuracy: number; podium_hits_per_race: number;
  log_loss: number; brier_score: number; calibration_error: number;
}
export interface Model {
  version: string; created_at: string; data_cutoff: string; selection: { start_year: number };
  evaluation: Metrics; qualifying_baseline: Metrics; features: string[];
}
export interface Job {
  status: string; started_at?: string; finished_at?: string; errors?: string[];
  cooldown_until?: string; sync?: { errors?: string[]; warnings?: string[] };
}
export interface ServerStatus {
  data_stale: boolean; missing_results: boolean; server_time: string;
  last_successful_sync: string | null; latest_result: { name: string; race_date: string } | null;
  counts: { races: number; drivers: number; results: number };
  updater: { available: boolean; running: boolean; queued: boolean; last_job: Job | null };
}
export interface HistoryItem {
  forecast: Forecast; calendar_matches: boolean; actual_results: { driver_ref: string; finish_order: number }[];
  winner_correct: boolean | null; podium_hits: number | null;
}
export interface DashboardData {
  status: ServerStatus; next: Race | null; model: Model | null; history: HistoryItem[];
}
