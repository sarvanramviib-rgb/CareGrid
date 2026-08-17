import { useState } from 'react';
import { CheckCircle2, Pause, Play, RefreshCw, SkipForward } from 'lucide-react';
import { simulationApi } from '../services/api';

const formatTime = (value) => value ? new Date(value).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '—';
const eventLabel = (value) => (value || '').replaceAll('_', ' ');

export default function SimulationPage() {
  const [simulation, setSimulation] = useState(null);
  const [selectedPatient, setSelectedPatient] = useState(null);
  const [pendingAction, setPendingAction] = useState('');
  const [error, setError] = useState('');
  const [overrideReason, setOverrideReason] = useState('Clinical reassessment');
  const [showOverride, setShowOverride] = useState(false);

  const invoke = async (action, request) => {
    setPendingAction(action);
    setError('');
    try {
      const state = await request();
      setSimulation(state);
      const stillPresent = state.patients?.find((patient) => patient.patient_id === selectedPatient?.patient_id);
      setSelectedPatient(stillPresent || null);
      if (action === 'review') setShowOverride(false);
    } catch (requestError) {
      setError(requestError.message || 'Unable to connect to the CareGrid backend.');
    } finally {
      setPendingAction('');
    }
  };

  const isRunning = simulation?.status === 'RUNNING';
  const isPaused = simulation?.status === 'PAUSED';
  const isComplete = simulation?.status === 'COMPLETE';
  const metrics = simulation?.summary || {};
  const patients = simulation?.patients || [];
  const patientScores = Object.fromEntries(patients.map((patient) => [patient.patient_id, patient.priority_score]));
  const nearTies = simulation?.near_ties || [];
  const recommendation = simulation?.recommended_patient_id;

  return <>
    <section className="heroPanel simulationHero">
      <div>
        <span className="eyebrow">ICU ARBITRATION SIMULATION</span>
        <h2>Interactive demonstration of CareGrid's explainable ICU prioritization workflow.</h2>
        <p><span className="simulationBadge">SIMULATION MODE</span> Clinical decision support — final allocation remains with the treating clinician.</p>
      </div>
    </section>

    <section className="panel simulationControls" aria-label="Simulation controls">
      <button className="primary" disabled={!!pendingAction} onClick={() => invoke('start', simulationApi.start)}><Play size={16} />{pendingAction === 'start' ? 'Starting…' : 'Start Simulation'}</button>
      <button className="ghost" disabled={!simulation || !isRunning || !!pendingAction} onClick={() => invoke('pause', simulationApi.pause)}><Pause size={15} />{pendingAction === 'pause' ? 'Pausing…' : 'Pause'}</button>
      <button className="ghost" disabled={!simulation || isPaused || isComplete || !!pendingAction} onClick={() => invoke('next', simulationApi.next)}><SkipForward size={15} />{pendingAction === 'next' ? 'Advancing…' : 'Next Event'}</button>
      <button className="ghost" disabled={!!pendingAction} onClick={() => invoke('reset', simulationApi.reset)}><RefreshCw size={15} />{pendingAction === 'reset' ? 'Resetting…' : 'Reset'}</button>
      {isPaused && <span className="simulationPaused">PAUSED — select Pause again to resume</span>}
    </section>

    {error && <div className="notice simulationError" role="alert">{error}</div>}

    <section className="metricGrid simulationMetrics">
      <Metric label="Simulation Status" value={simulation?.status || 'READY'} />
      <Metric label="Current Simulation Time" value={formatTime(simulation?.simulation_time)} />
      <Metric label="Patients Processed" value={metrics.patients_processed ?? 0} />
      <Metric label="Patients in Queue" value={patients.length} />
      <Metric label="Available ICU Beds" value={simulation?.capacity?.available ?? '—'} />
      <Metric label="Occupied ICU Beds" value={simulation?.capacity?.occupied ?? '—'} />
    </section>

    {!simulation ? <div className="empty"><Play size={32} /><h3>Simulation ready</h3><p>Start the scenario to load backend-driven arrivals, capacity changes, and clinician review.</p></div> : <>
      <div className="grid2 simulationGrid">
        <section className="panel">
          <div className="panelHead"><div><h2>Event Timeline</h2><p>Backend audit events for the active scenario.</p></div></div>
          {simulation.events?.length ? [...simulation.events].reverse().map((event, index) => <div className={`simEvent ${index === 0 ? 'hot' : ''}`} key={`${event.timestamp}-${index}`}><time>{formatTime(event.timestamp)}</time><span><b>{eventLabel(event.event_type)}</b><small>{event.description}{event.patient_id ? ` · Patient ${event.patient_id}` : ''}{event.bed_id ? ` · Bed ${event.bed_id}` : ''}</small></span></div>) : <p className="chartNote">No events have been processed yet.</p>}
        </section>
        <section className="panel">
          <div className="panelHead"><div><h2>Bed Availability</h2><p>Capacity is updated only from the simulation backend.</p></div></div>
          <div className="bedSummary"><b>{simulation.capacity.available}</b><span>available</span><b>{simulation.capacity.occupied}</b><span>occupied</span></div>
          {simulation.events?.some((event) => event.event_type === 'BED_RELEASED') && <div className="bedReleased"><CheckCircle2 size={16} /><span><b>ICU BED AVAILABLE</b><small>Queue recalculated after the capacity change.</small></span></div>}
        </section>
      </div>

      <section className="panel full simulationQueue">
        <div className="panelHead"><div><h2>Priority Queue</h2><p>Ranking is returned by the CareGrid arbitration engine.</p></div></div>
        <div className="simulationTable">
          <div className="simulationRow simulationHead"><span>Rank</span><span>Patient</span><span>Severity</span><span>ML Outcome Risk</span><span>Priority Score</span><span>Waiting</span><span>Status</span></div>
          {patients.map((patient) => <button className={`simulationRow ${selectedPatient?.patient_id === patient.patient_id ? 'selected' : ''}`} key={patient.patient_id} onClick={() => setSelectedPatient(patient)}><span>#{patient.rank}</span><span><b>{patient.patient_id}</b></span><span>{patient.severity_score ?? patient.severity}</span><span>{patient.ml_outcome_risk_score ?? '—'}%</span><span><b>{patient.priority_score}</b></span><span>{patient.waiting_minutes} min</span><span>{patient.status || (patient.near_tie ? 'NEAR-TIE' : 'QUEUED')}</span></button>)}
        </div>
        {!patients.length && <p className="chartNote">No patients are in the queue yet. Use Next Event to process an arrival.</p>}
      </section>

      {nearTies.map((tie) => <section className="panel nearTiePanel" key={`${tie.patient_a}-${tie.patient_b}`}><span className="eyebrow">NEAR-TIE DETECTED</span><div className="nearTieDetails"><span>Patient A <b>{tie.patient_a}</b><small>Score {tie.score_a ?? patientScores[tie.patient_a] ?? '—'}</small></span><span>Patient B <b>{tie.patient_b}</b><small>Score {tie.score_b ?? patientScores[tie.patient_b] ?? '—'}</small></span><span>Difference <b>{tie.score_difference}</b></span><span>Tie-break rule <b>{tie.tie_break_rule || tie.tie_break_reason}</b></span><span>Winner <b>{tie.winner}</b><small>{tie.tie_break_reason}</small></span></div></section>)}

      {recommendation && <section className="panel recommendationPanel"><span className="eyebrow">RECOMMENDED ALLOCATION</span><h2>Patient: {recommendation}</h2><p>Bed: {simulation.capacity.available ? 'Next available ICU bed' : 'No ICU bed currently available'}</p>{!showOverride ? <div className="reviewControls"><button className="primary" disabled={!simulation.capacity.available || !!pendingAction} onClick={() => invoke('review', () => simulationApi.review('accept'))}>ACCEPT</button><button className="ghost" disabled={!!pendingAction} onClick={() => setShowOverride(true)}>OVERRIDE</button></div> : <div className="overrideControls"><label>Override reason<select value={overrideReason} onChange={(event) => setOverrideReason(event.target.value)}><option>Clinical reassessment</option><option>Bed suitability</option><option>Additional clinical information</option><option>Other</option></select></label><button className="primary" disabled={!!pendingAction} onClick={() => invoke('review', () => simulationApi.review('override', overrideReason))}>{pendingAction === 'review' ? 'Submitting…' : 'Submit override'}</button></div>}</section>}

      {selectedPatient && <section className="panel decisionTrace"><div className="panelHead"><div><span className="eyebrow">DECISION TRACE</span><h2>{selectedPatient.patient_id}</h2></div><button className="ghost" onClick={() => setSelectedPatient(null)}>Close</button></div><div className="traceGrid"><TraceValue label="Severity" value={selectedPatient.severity_score ?? selectedPatient.severity} /><TraceValue label="ML risk" value={`${selectedPatient.ml_outcome_risk_score ?? '—'}%`} /><TraceValue label="Waiting time" value={`${selectedPatient.waiting_minutes} min`} /><TraceValue label="Priority score" value={selectedPatient.priority_score} /><TraceValue label="Near-tie status" value={selectedPatient.near_tie ? 'Near-tie detected' : 'No near-tie'} /><TraceValue label="Final rank" value={`#${selectedPatient.rank}`} /></div><div className="factorContributions"><b>Factor contributions</b>{Object.entries(selectedPatient.contributions || {}).map(([name, value]) => <span key={name}>{eventLabel(name)} <b>{value}</b></span>)}</div>{selectedPatient.data_provenance && <p className="chartNote">Input provenance: {selectedPatient.data_provenance}</p>}{selectedPatient.tie_break && <p className="chartNote">Tie-break result: {selectedPatient.tie_break}</p>}</section>}
    </>}
    <p className="disclaimer">ML-assisted prototype decision support. Not clinically validated. Final allocation remains with the treating clinician.</p>
  </>;
}

function Metric({ label, value }) { return <div className="panel"><small>{label}</small><b>{value}</b></div>; }
function TraceValue({ label, value }) { return <div><small>{label}</small><b>{value}</b></div>; }
