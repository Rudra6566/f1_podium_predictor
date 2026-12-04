import { useEffect, useState, type ReactNode } from 'react';
import { dateTime, day, percentage } from './api';
import type { Driver, Forecast, HistoryItem, Model, ServerStatus } from './types';

export function Mark() {
  return <svg viewBox="0 0 48 36" aria-hidden="true"><path d="M3 23 20 3h25L28 23H3Zm0 5h23l-7 8H0Z" fill="currentColor" /></svg>;
}

export function Countdown({ start }: { start: string | null }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer); }, []);
  if (!start) return <p className="muted">Start time to be confirmed</p>;
  const remaining = Math.max(0, Math.floor((new Date(start).getTime() - now) / 1000));
  if (!remaining) return <p className="race-started">Race start has passed</p>;
  const values = [Math.floor(remaining / 86400), Math.floor(remaining / 3600) % 24, Math.floor(remaining / 60) % 60, remaining % 60];
  return <div className="countdown" aria-label={`Race starts in ${values[0]} days, ${values[1]} hours, ${values[2]} minutes`}>
    {values.map((value, index) => <div key={index}><strong>{String(value).padStart(2, '0')}</strong><span>{['Days', 'Hours', 'Mins', 'Secs'][index]}</span></div>)}
  </div>;
}

export function Empty({ title, children }: { title: string; children: ReactNode }) {
  return <div className="empty"><span className="empty-symbol" aria-hidden="true">◈</span><h3>{title}</h3><p>{children}</p></div>;
}

export function DriverTable({ drivers }: { drivers: Driver[] }) {
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState<'win_probability' | 'podium_probability'>('podium_probability');
  const filtered = drivers.filter(d => `${d.driver_name} ${d.team_name}`.toLowerCase().includes(query.toLowerCase()))
    .sort((a, b) => b[sort] - a[sort] || a.driver_name.localeCompare(b.driver_name));
  return <section className="panel field-panel">
    <div className="section-head"><div><p className="eyebrow">THE FULL FIELD</p><h2>Every driver. Both outcomes.</h2></div>
      <input className="search" aria-label="Find a driver or team" placeholder="Find a driver or team" value={query} onChange={e => setQuery(e.target.value)} />
    </div>
    <div className="table-scroll"><table className="driver-table"><thead><tr><th>Driver</th><th>Team</th><th className="numeric">Qualifying</th>
      <th className="numeric" aria-sort={sort === 'win_probability' ? 'descending' : 'none'}><button className={sort === 'win_probability' ? 'sort active' : 'sort'} onClick={() => setSort('win_probability')}>Win chance</button></th>
      <th className="numeric" aria-sort={sort === 'podium_probability' ? 'descending' : 'none'}><button className={sort === 'podium_probability' ? 'sort active' : 'sort'} onClick={() => setSort('podium_probability')}>Podium chance</button></th>
    </tr></thead><tbody>{filtered.map(driver => <tr key={driver.driver_ref}>
      <td><span className="driver-name"><i className={`team-line team-${driver.team_ref}`} aria-hidden="true" />{driver.driver_name}</span></td><td className="muted">{driver.team_name}</td>
      <td className="numeric">{driver.qualifying_position ? `P${driver.qualifying_position}` : 'Unknown'}</td>
      <td className="numeric"><Probability value={driver.win_probability} /></td><td className="numeric"><Probability value={driver.podium_probability} accent /></td>
    </tr>)}</tbody></table></div>
    {!filtered.length && <p className="no-matches">No drivers match “{query}”.</p>}
    <p className="table-note">Podium means any top-three finish. These estimates do not predict an exact finishing order.</p>
  </section>;
}

function Probability({ value, accent = false }: { value: number; accent?: boolean }) {
  return <div className={`probability ${accent ? 'accent' : ''}`}><span className="bar" aria-hidden="true"><i style={{ width: `${value * 100}%` }} /></span><span>{percentage(value)}</span></div>;
}

export function Comparison({ drivers }: { drivers: Driver[] }) {
  const [first, setFirst] = useState(drivers[0]?.driver_ref ?? '');
  const [second, setSecond] = useState(drivers[1]?.driver_ref ?? '');
  const a = drivers.find(d => d.driver_ref === first) ?? drivers[0];
  const b = drivers.find(d => d.driver_ref === second && d.driver_ref !== a?.driver_ref) ?? drivers.find(d => d.driver_ref !== a?.driver_ref);
  if (!a || !b) return null;
  return <section className="panel"><div className="section-head"><div><p className="eyebrow">HEAD TO HEAD</p><h2>Compare your contenders</h2></div><span className="subtle-label">Same race. Same model.</span></div>
    <div className="comparison">{[a, b].map((driver, index) => <div className="compare-card" key={index}>
      <label htmlFor={`driver-${index}`}>{index === 0 ? 'First driver' : 'Second driver'}</label>
      <select id={`driver-${index}`} value={driver.driver_ref} onChange={e => index === 0 ? setFirst(e.target.value) : setSecond(e.target.value)}>
        {drivers.map(d => <option key={d.driver_ref} value={d.driver_ref} disabled={index === 1 && d.driver_ref === a.driver_ref}>{d.driver_name}</option>)}
      </select><p className="muted">{driver.team_name} · {driver.qualifying_position ? `Qualified P${driver.qualifying_position}` : 'Qualifying position unknown'}</p>
      <div className="compare-stat"><span>Winning</span><strong>{percentage(driver.win_probability)}</strong></div><Probability value={driver.win_probability} />
      <div className="compare-stat"><span>Podium finish</span><strong>{percentage(driver.podium_probability)}</strong></div><Probability value={driver.podium_probability} accent />
    </div>)}</div>
  </section>;
}

export function Picks({ forecast }: { forecast: Forecast }) {
  const winner = forecast.drivers.find(d => d.driver_ref === forecast.winner);
  const contenders = forecast.podium_candidates.map(ref => forecast.drivers.find(d => d.driver_ref === ref)).filter((d): d is Driver => !!d);
  return <><div className="section-head picks-heading"><div><p className="eyebrow">THE FORECAST</p><h2>Who’s in the frame?</h2></div><span className="subtle-label">Saved {dateTime(forecast.generated_at)}</span></div>
    <div className="picks">{winner && <article className="winner-pick"><p className="eyebrow">WINNER PICK</p><span className="winner-decoration" aria-hidden="true">◈</span><h3>{winner.driver_name}</h3><p>{winner.team_name}</p><div className="pick-number">{percentage(winner.win_probability)}<span>chance of winning</span></div></article>}
      <div className="panel podium-picks"><p className="eyebrow">PODIUM CANDIDATES</p>{contenders.map(driver => <div className="podium-row" key={driver.driver_ref}><div><strong>{driver.driver_name}</strong><span>{driver.team_name}</span></div><div><strong>{percentage(driver.podium_probability)}</strong><span>top-three chance</span></div></div>)}<p className="table-note">Ranked by podium probability, not finishing position.</p></div>
    </div></>;
}

export function HistoryView({ items }: { items: HistoryItem[] }) {
  const finished = items.filter(item => item.winner_correct !== null);
  return <><div className="page-heading"><p className="eyebrow">THE RACE ARCHIVE</p><h1>Predictions, meet reality.</h1><p className="muted">Forecasts saved before the start, compared with published results.</p></div>
    <div className="stats-row"><article className="stat"><span>Saved forecasts</span><strong>{items.length}</strong></article><article className="stat"><span>Races with results</span><strong>{finished.length}</strong></article><article className="stat"><span>Correct winner picks</span><strong>{finished.filter(i => i.winner_correct).length}<small> / {finished.length}</small></strong></article></div>
    <section className="panel"><div className="section-head"><h2>Saved race forecasts</h2><span className="tag">PRE-RACE SNAPSHOTS</span></div>
      {!items.length ? <Empty title="The archive starts with your next forecast">Keep the app running after qualifying and before the race. Once a forecast is saved, you’ll find it here. Historical backtests appear separately under Model insights.</Empty> :
        <div className="history-list">{items.map(item => {
          const f = item.forecast;
          const name = (ref: string) => f.drivers.find(d => d.driver_ref === ref)?.driver_name ?? ref.replaceAll('_', ' ');
          const actual = item.actual_results.find(d => d.finish_order === 1);
          return <article className="history-card" key={`${f.season}-${f.round}-${f.generated_at}`}><div><p className="eyebrow">{f.season} · ROUND {f.round}</p><h3>{f.race_name}</h3><p className="muted">Saved {dateTime(f.generated_at)}</p></div>
            <div><span className="subtle-label">Winner pick</span><strong>{name(f.winner)}</strong><span className="muted">Actual: {actual ? name(actual.driver_ref) : 'Pending'}</span></div>
            <div><span className={`result ${!item.calendar_matches ? 'pending' : item.winner_correct === null ? 'pending' : item.winner_correct ? 'correct' : 'missed'}`}>{!item.calendar_matches ? 'Calendar revised' : item.winner_correct === null ? 'Awaiting results' : item.winner_correct ? 'Winner correct' : 'Winner missed'}</span><p className="muted">{item.podium_hits === null ? 'Podium comparison pending' : `${item.podium_hits} of 3 podium candidates correct`}</p></div>
          </article>;
        })}</div>}
    </section></>;
}

export function ModelView({ model }: { model: Model | null }) {
  if (!model) return <><div className="page-heading"><p className="eyebrow">MODEL INSIGHTS</p><h1>One model. Two outcomes.</h1></div><section className="panel"><Empty title="The model is not ready yet">The updater trains the model after enough race data is available. Check the update status, or run the train command from the project folder.</Empty></section></>;
  const metrics = model.evaluation;
  const baseline = model.qualifying_baseline;
  const labels: Record<string, string> = { qualifying_position: 'Qualifying position', qualifying_missing: 'Qualifying availability', field_size: 'Race field size', driver_age: 'Driver age', driver_form: 'Recent driver form', team_form: 'Recent team form', circuit_ref: 'Circuit', team_ref: 'Constructor' };
  return <><div className="page-heading"><p className="eyebrow">MODEL INSIGHTS</p><h1>Evidence behind the forecast.</h1><p className="muted">Retrospective evaluation on {metrics.races} held-out races. Saved pre-race forecasts are tracked separately.</p></div>
    <div className="stats-row"><article className="stat"><span>Winner accuracy</span><strong>{percentage(metrics.winner_accuracy)}</strong><small>on {metrics.races} holdout races</small></article><article className="stat"><span>Podium hits per race</span><strong>{metrics.podium_hits_per_race.toFixed(2)}<small> / 3</small></strong><small>top three candidates selected</small></article><article className="stat"><span>Training window</span><strong>{model.selection.start_year}<small> onwards</small></strong><small>selected by chronological validation</small></article></div>
    <div className="model-grid"><section className="panel"><div className="section-head"><h2>Against qualifying order</h2><span className="tag">HOLDOUT BACKTEST</span></div>
      <div className="table-scroll"><table className="metrics-table"><thead><tr><th>Metric</th><th>Model</th><th>Qualifying baseline</th></tr></thead><tbody>
        <tr><td>Winner accuracy <small>Higher is better</small></td><td>{percentage(metrics.winner_accuracy)}</td><td>{percentage(baseline.winner_accuracy)}</td></tr>
        <tr><td>Podium hits per race <small>Higher is better</small></td><td>{metrics.podium_hits_per_race.toFixed(2)}</td><td>{baseline.podium_hits_per_race.toFixed(2)}</td></tr>
        <tr><td>Probability error <small>Log loss · lower is better</small></td><td>{metrics.log_loss.toFixed(3)}</td><td>{baseline.log_loss.toFixed(3)}</td></tr>
      </tbody></table></div>
      <p className="model-note">{metrics.winner_accuracy < baseline.winner_accuracy ? 'Qualifying order picked more winners on this holdout.' : 'The model matched or exceeded qualifying order for winner picks on this holdout.'} This is a small retrospective sample, not a guarantee for the next race.</p>
    </section><section className="panel model-method"><p className="eyebrow">HOW IT WORKS</p><h2>One race model.<br />Four possible outcomes.</h2><p>The model estimates P1, P2, P3, and finishing outside the podium for each driver.</p><div className="formula"><span>Win chance</span><strong>P1</strong></div><div className="formula"><span>Podium chance</span><strong>P1 + P2 + P3</strong></div><p className="muted">Winning estimates are per driver and aren’t forced to add to 100% across the field.</p></section></div>
    <section className="panel"><div className="section-head"><h2>What goes into a forecast</h2><span className="subtle-label">Race data through {day(model.data_cutoff)}</span></div><div className="feature-tags">{model.features.map(feature => <span key={feature}>{labels[feature] ?? feature}</span>)}</div><p className="table-note">Recent form uses the previous three completed races. Current-race results are excluded from its inputs. Qualifying order may differ from the final grid after penalties.</p></section>
  </>;
}

export function UpdateDetails({ status }: { status: ServerStatus }) {
  const job = status.updater.last_job;
  const errors = [...(job?.errors ?? []), ...(job?.sync?.errors ?? [])];
  return <details className="update-details"><summary>Data & update details</summary><div className="update-grid"><div><span>Last successful sync</span><strong>{dateTime(status.last_successful_sync)}</strong></div><div><span>Latest available result</span><strong>{status.latest_result?.name ?? 'No results yet'}</strong><small>{day(status.latest_result?.race_date)}</small></div><div><span>Automatic schedule</span><strong>Daily at 06:00 IST</strong><small>Every 30 minutes during race weekends</small></div><div><span>Updater</span><strong>{status.updater.running ? 'Working' : status.updater.queued ? 'Queued' : status.updater.available ? 'Ready' : 'Off'}</strong><small>{job ? `Last job: ${job.status.replaceAll('_', ' ')}` : 'No background jobs yet'}</small></div></div>{errors.length > 0 && <div className="source-errors"><p>Latest update could not complete:</p>{errors.map((error, i) => <p key={i}>{error}</p>)}</div>}</details>;
}
