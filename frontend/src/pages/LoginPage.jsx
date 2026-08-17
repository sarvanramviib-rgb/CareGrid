import { useState } from 'react';
import { Activity, HeartPulse, ShieldCheck, Stethoscope, UserRound, Users } from 'lucide-react';
import { useAuth } from '../context/AuthContext';

const roles = [
  ['DOCTOR', 'Doctor', 'Review patients, priority scores and clinical decision support.', Stethoscope],
  ['NURSE', 'Nurse', 'Monitor ICU patients, tasks and operational status.', HeartPulse],
  ['PATIENT', 'Patient', 'View your care status and assigned information.', UserRound],
  ['ATTENDER', 'Attender', 'Manage bed allocation, patient movement and workflows.', Users],
  ['SUPER_ADMIN', 'Super Admin', 'Manage policies, users, beds and audit activity.', ShieldCheck],
];

export default function LoginPage() {
  const { login } = useAuth();
  const [selected, setSelected] = useState('DOCTOR');
  const [email, setEmail] = useState('doctor@caregrid.demo');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const choose = (role) => { setSelected(role); setEmail(`${role === 'SUPER_ADMIN' ? 'admin' : role.toLowerCase()}@caregrid.demo`); };
  const submit = async (event) => { event.preventDefault(); setError(''); try { await login(email, password, selected); } catch (loginError) { setError(loginError.message); } };
  return <main className="loginPage"><section className="loginCard"><div className="loginBrand"><div className="logo">CG</div><div><b>CAREGRID</b><small>ICU RESOURCE ARBITRATION PLATFORM</small></div></div><span className="eyebrow">SECURE DEMO ACCESS</span><h1>Intelligent clinical decision support for constrained ICU capacity.</h1><p className="loginLead">Select your role to enter the CareGrid command platform.</p><div className="roleCards">{roles.map(([value, title, description, Icon]) => <button type="button" className={`roleCard ${selected === value ? 'selected' : ''}`} onClick={() => choose(value)} key={value}><Icon size={20}/><b>{title}</b><small>{description}</small></button>)}</div><form onSubmit={submit}><label>Email<input value={email} onChange={(event) => setEmail(event.target.value)} type="email" autoComplete="username" required /></label><label>Password<input value={password} onChange={(event) => setPassword(event.target.value)} type="password" autoComplete="current-password" required /></label>{error && <div className="notice" role="alert">{error}</div>}<button className="primary wide" type="submit"><Activity size={16}/> Sign in as {roles.find(([value]) => value === selected)?.[1]}</button></form><p className="loginDisclaimer">CareGrid is a hackathon prototype using synthetic/de-identified data. It is not a clinical system.</p></section></main>;
}
