import { useEffect, useRef, useState } from 'react';
import { dateTime, day, request } from './api';
import { Comparison, Countdown, DriverTable, Empty, HistoryView, Mark, ModelView, Picks, UpdateDetails } from './components';
import type { DashboardData, Envelope, HistoryItem, Model, Race, ServerStatus } from './types';

const raceKey = (race: Race) => `${race.season}/${race.round}`;
const states: Record<Envelope['status'], [string, string]> = {
  ready: ['Forecast ready', ''],
  awaiting_qualifying: ['The grid is still taking shape.', 'Your forecast appears after main qualifying results are published. Keep the app running so the updater can save it before lights out.'],
  awaiting_update: ['Qualifying is in. The forecast is next.', 'The next update will generate a forecast. You can also use Refresh data to queue an update now.'],
  model_unavailable: ['The model is warming up.', 'A trained model is needed before this race can be forecast. Check the update details for the latest job status.'],
  no_forecast: ['No pre-race forecast was saved.', 'This race has already started. Forecasts are only saved while the app is running before the race; past predictions are never invented.'],
  schedule_unconfirmed: ['Waiting for confirmed session times.', 'A confirmed race start and main qualifying time are needed to open the prediction window.'],
};

export default function App() {
  const [view, setView] = useState<'forecast' | 'history' | 'model'>('forecast');
  const [data, setData] = useState<DashboardData | null>(null);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [season, setSeason] = useState(new Date().getUTCFullYear());
  const [selected, setSelected] = useState('');
  const [calendar, setCalendar] = useState<Race[]>([]);
  const [calendarError, setCalendarError] = useState('');
  const [prediction, setPrediction] = useState<{ key: string; value: Envelope } | null>(null);
  const [predictionError, setPredictionError] = useState('');
  const [forecastLoading, setForecastLoading] = useState(false);
  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState('');
  const initialized = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      let busy = false;
      try {
        const [status, upcoming, model, history] = await Promise.all([
          request<ServerStatus>('/api/status', controller.signal),
          request<{ race: Race | null }>('/api/races/next', controller.signal),
          request<{ model: Model | null }>('/api/model', controller.signal),
          request<{ items: HistoryItem[] }>('/api/history?limit=50', controller.signal),
        ]);
        if (controller.signal.aborted) return;
        setData({ status, next: upcoming.race, model: model.model, history: history.items });
        setError('');
        busy = status.updater.running || status.updater.queued;
        if (!initialized.current) {
          initialized.current = true;
          if (upcoming.race) { setSeason(upcoming.race.season); setSelected(raceKey(upcoming.race)); }
        }
      } catch (caught) {
        if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : 'Connection failed.');
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(load, busy ? 5000 : 30000);
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [revision]);

  useEffect(() => {
    const controller = new AbortController();
    request<{ races: Race[] }>(`/api/races?season=${season}`, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setCalendar(result.races);
      setCalendarError('');
      const defaultRace = result.races.find(r => r.start_at && new Date(r.start_at).getTime() > Date.now()) ?? result.races.at(-1);
      setSelected(current => result.races.some(r => raceKey(r) === current) ? current : defaultRace ? raceKey(defaultRace) : '');
    }).catch(caught => { if (!controller.signal.aborted) setCalendarError(caught instanceof Error ? caught.message : 'Calendar unavailable.'); });
    return () => controller.abort();
  }, [season, revision, data?.status.last_successful_sync, data?.status.updater.last_job?.finished_at]);

  const race = calendar.find(r => r.season === season && raceKey(r) === selected) ??
    (data?.next && raceKey(data.next) === selected ? data.next : null);
  const key = race ? raceKey(race) : '';
  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    setForecastLoading(true);
    setPredictionError('');
    request<Envelope>(`/api/races/${key}/predictions`, controller.signal).then(value => {
      if (!controller.signal.aborted) setPrediction({ key, value });
    }).catch(caught => { if (!controller.signal.aborted) setPredictionError(caught instanceof Error ? caught.message : 'Forecast unavailable.'); })
      .finally(() => { if (!controller.signal.aborted) setForecastLoading(false); });
    return () => controller.abort();
  }, [key, revision, data?.status.updater.last_job?.finished_at]);

  async function refresh() {
    setSending(true); setNotice('');
    try {
      const result = await request<{ status: string }>('/api/refresh', undefined, 'POST');
      setNotice(result.status === 'queued' ? 'Update queued. The dashboard will refresh when it finishes.' : 'An update is already queued or running.');
      setRevision(value => value + 1);
    } catch (caught) { setNotice(caught instanceof Error ? caught.message : 'Could not queue the update.'); }
    finally { setSending(false); }
  }

  const envelope = prediction?.key === key ? prediction.value : null;
  const forecast = envelope?.forecast;
  const busy = sending || !!data?.status.updater.running || !!data?.status.updater.queued;
  const cooldown = data?.status.updater.last_job?.cooldown_until;
  const paused = !!cooldown && new Date(cooldown).getTime() > Date.now();
  const currentYear = data ? new Date(data.status.server_time).getUTCFullYear() : new Date().getUTCFullYear();
  const years = Array.from({ length: Math.max(1, currentYear + 2 - 1995) }, (_, i) => currentYear + 1 - i);
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone.replaceAll('_', ' ');

  return <div className="app-shell"><a className="skip-link" href="#main">Skip to content</a>
    <aside className="sidebar"><a className="brand" href="/" aria-label="Gridline home"><Mark /><span>GRIDLINE<small>RACE FORECASTS</small></span></a>
      <p className="nav-label">RACE INTELLIGENCE</p><nav aria-label="Main navigation">{([['forecast', 'Race forecast', '◈'], ['history', 'Race history', '▤'], ['model', 'Model insights', '◷']] as const).map(([id, title, icon]) => <button key={id} aria-current={view === id ? 'page' : undefined} className={view === id ? 'nav-item selected' : 'nav-item'} onClick={() => setView(id)}><span aria-hidden="true">{icon}</span>{title}</button>)}</nav>
      <div className="sidebar-bottom"><div className="local-label"><span className={`status-dot ${data?.status.data_stale ? 'amber' : data ? 'green' : ''}`} />{!data ? 'Connecting to your data' : data.status.data_stale ? 'Data needs an update' : 'Data up to date'}</div><p>One model.<br />Every possibility.</p><small>Local race analytics</small></div>
    </aside>
    <div className="workspace"><header className="topbar"><span className="breadcrumb">DASHBOARD <i /> {view === 'forecast' ? 'RACE FORECAST' : view === 'history' ? 'RACE HISTORY' : 'MODEL INSIGHTS'}</span><div className="topbar-actions"><span className="season-label">{season} SEASON</span><button className="refresh-button" onClick={() => void refresh()} disabled={busy || paused || !data?.status.updater.available} title={!data?.status.updater.available ? 'Automatic updates are off' : paused ? `Updates paused until ${dateTime(cooldown)}` : 'Check sources for new race data'}><span aria-hidden="true" className={busy ? 'refresh-icon spinning' : 'refresh-icon'}>⟳</span>{busy ? 'Updating…' : paused ? 'Updates paused' : 'Refresh data'}</button></div></header>
      <main id="main">
        {error && <div className="banner error" role="alert"><div><strong>Couldn’t connect to the API.</strong><p>{data ? 'Showing the last data loaded. ' : 'Start the local server and try again. '}{error}</p></div><button onClick={() => setRevision(v => v + 1)}>Reconnect</button></div>}
        {notice && <div className="banner notice" role="status"><p>{notice}</p><button aria-label="Dismiss update message" onClick={() => setNotice('')}>×</button></div>}
        {!data && !error && <div className="loading-state" role="status"><div className="loading-mark"><Mark /></div><h1>Reading the race.</h1><p>Connecting to your local prediction engine…</p></div>}
        {data && <>
          {data.status.data_stale && <div className="banner stale"><span className="status-dot amber" /><div><strong>{data.status.missing_results ? 'Some completed races are still missing results.' : 'Your data needs an update.'}</strong><p>Forecasts may use older information. {paused ? `Source updates resume after ${dateTime(cooldown)}.` : data.status.updater.available ? 'The updater will keep checking for new data.' : 'Automatic updates are off in this server.'}</p></div></div>}
          {view === 'history' ? <HistoryView items={data.history} /> : view === 'model' ? <ModelView model={data.model} /> : <>
            <div className="forecast-toolbar"><div><p className="eyebrow">BEFORE THE LIGHTS GO OUT</p><h1>The race, through the numbers.</h1></div><div className="race-controls"><label>Season<select aria-label="Season" value={season} onChange={e => { setSeason(Number(e.target.value)); setSelected(''); }}>{years.map(year => <option value={year} key={year}>{year}</option>)}</select></label><label>Grand Prix<select aria-label="Grand Prix" value={selected} onChange={e => setSelected(e.target.value)} disabled={!calendar.some(r => r.season === season)}>{!calendar.some(r => r.season === season) && <option value="">No races available</option>}{calendar.filter(r => r.season === season).map(r => <option value={raceKey(r)} key={raceKey(r)}>R{r.round} · {r.name}</option>)}</select></label></div></div>
            {calendarError && <div className="banner error" role="alert">Calendar unavailable: {calendarError}</div>}
            {race ? <>
              <section className="race-hero"><div className="race-identity"><p className="eyebrow"><span className="round-label">ROUND {String(race.round).padStart(2, '0')}</span> {race.country ?? 'FORMULA 1'} · {race.season}</p><h2>{race.name.replace(' Grand Prix', '')}<span>Grand Prix</span></h2><p className="circuit-name">{race.circuit_name}</p><div className="race-date"><span className="calendar-glyph" aria-hidden="true">▦</span><span>{race.start_at ? dateTime(race.start_at) : day(race.race_date)}<small>{race.start_at ? zone : 'Race start time unconfirmed'}</small></span></div></div><div className="race-countdown"><span className="tag">{envelope?.frozen ? 'RACE START PASSED' : 'LIGHTS OUT IN'}</span><Countdown start={race.start_at} /><div className="quali-time"><span>Main qualifying</span><strong>{dateTime(race.qualifying_at)}</strong></div></div><div className="hero-stripes" aria-hidden="true"><i /><i /><i /><i /><i /></div></section>
              {predictionError && <div className="banner error" role="alert">Couldn’t load this forecast: {predictionError}</div>}
              {forecast ? <>{forecast.data_stale && <div className="banner stale"><p>This saved forecast was generated using data marked as stale.</p></div>}<div className="forecast-state"><span className={`tag ${envelope?.frozen ? '' : 'ready-tag'}`}>{envelope?.frozen ? 'FROZEN PRE-RACE FORECAST' : 'PRE-RACE FORECAST'}</span><span className="subtle-label">Training data through {day(forecast.training_data_cutoff)}</span></div><Picks forecast={forecast} /><DriverTable drivers={forecast.drivers} /><Comparison key={key} drivers={forecast.drivers} /></> :
                <section className="panel forecast-empty">{forecastLoading && !envelope ? <Empty title="Loading this race’s forecast">Checking the latest saved prediction.</Empty> : <><div className="window-label"><span className="status-dot amber" />{envelope?.status === 'no_forecast' ? 'ARCHIVED RACE' : 'FORECAST WINDOW'}</div><Empty title={states[envelope?.status ?? 'awaiting_update'][0]}>{states[envelope?.status ?? 'awaiting_update'][1]}</Empty><div className="forecast-steps"><div><span>Main qualifying</span><strong>{dateTime(race.qualifying_at)}</strong></div><div><span>Data published</span><strong>Checked by the updater</strong></div><div><span>Forecast saved</span><strong>Before the race starts</strong></div></div></>}</section>}
            </> : <section className="panel"><Empty title="Between race weekends">{calendar.length ? 'Select a Grand Prix to explore its forecast.' : 'No calendar is available for this season yet. Choose another season or let the updater check the schedule.'}</Empty></section>}
            <div className="insight-strip"><div><span className="eyebrow">FROM THE HOLDOUT</span><strong>{data.model ? `${(data.model.evaluation.winner_accuracy * 100).toFixed(0)}%` : '—'}<small>winner accuracy</small></strong></div><div><span className="eyebrow">PODIUM SELECTION</span><strong>{data.model ? data.model.evaluation.podium_hits_per_race.toFixed(2) : '—'}<small>correct candidates per race</small></strong></div><div><span className="eyebrow">THE DATA BEHIND IT</span><strong>{data.status.counts.results.toLocaleString()}<small>driver race results</small></strong></div><button className="text-button" onClick={() => setView('model')}>Explore model results</button></div>
          </>}
          <UpdateDetails status={data.status} />
        </>}
      </main><footer><span>GRIDLINE <i /> F1 PODIUM PREDICTOR</span><p>Probability is a perspective. The race still has to be run.</p><a href="/docs" target="_blank" rel="noreferrer">API documentation</a></footer>
    </div>
  </div>;
}
