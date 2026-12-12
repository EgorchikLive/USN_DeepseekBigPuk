import React, { useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import Layout from '../components/Layout';
import { getSpreadsheetError } from '../api/spreadsheet';
import { roleLabel, submitRegistration } from '../api/registration';

export default function RoleSelection() {
  const navigate = useNavigate();
  const location = useLocation();
  const profile = location.state?.profile || {};
  const [role, setRole] = useState('');
  const [combined, setCombined] = useState(false);
  const [player, setPlayer] = useState('');
  const [teammate, setTeammate] = useState('');
  const [needTeammate, setNeedTeammate] = useState(false);
  const [consentData, setConsentData] = useState(false);
  const [consentRules, setConsentRules] = useState(false);
  const consentsGiven = consentData && consentRules;
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  const handleContinue = async () => {
    if (role === 'judge') {
      navigate('/register/slots', { state: { ...location.state, role, consentsGiven } });
      return;
    }
    const nextState = { ...location.state, role, combined, player, teammate, needTeammate, consentsGiven };
    setSubmitting(true);
    setError('');
    try {
      const application = await submitRegistration(nextState);
      navigate('/register/sent', { state: { ...nextState, roleLabel: roleLabel(role), application } });
    } catch (submitError) {
      setError(getSpreadsheetError(submitError));
    } finally {
      setSubmitting(false);
    }
  };
  const tournament = location.state?.tournament;
  const isExpress = tournament?.format?.toLowerCase().includes('экспресс');
  const isTeam = tournament?.format?.toLowerCase().includes('команд');
  const roles = isExpress || isTeam
    ? [
        ['player', 'Игрок', isTeam ? 'партия в командном турнире' : 'партия в основном турнире'],
        ['viewer', 'Зритель', 'только просмотр игр'],
        ['judge', 'Судья', 'открывает блок 3 — доступность по слотам'],
      ]
    : [
        ['adviser', 'Секундант', 'только в формате «Классика»'],
        ['player', 'Игрок', 'партия в основном турнире'],
        ['viewer', 'Зритель', 'только просмотр игр'],
        ['judge', 'Судья', 'открывает блок 3 — доступность по слотам'],
      ];

  return (
    <Layout title="USN · Регистрация участника" rightContent={<span className="header-pill">{tournament ? `${tournament.title} · ${tournament.format}` : 'Выбор роли'}</span>}>
      <div className="registration-shell" style={{ width: 540, paddingTop: 48 }}>
        <div className="back-step">
          <button className="back-link" onClick={() => navigate(-1)}>← К проверке</button>
          <span className="step">Шаг 2 из 3</span>
        </div>
        <h2 className="block-title">Блок 2 · Данные и выбор роли</h2>
        <div className="role-card">
          <div className="profile-name">{profile.full_name || 'Профиль участника'}</div>
          <span className="role-label">Роль на турнире:</span>
          <div className="role-grid" style={isExpress ? { gridTemplateColumns: 'repeat(3, 1fr)' } : undefined}>
            {roles.map(([value, title, hint]) => (
              <div key={value} className={`role-option ${role === value ? 'selected' : ''}`} onClick={() => setRole(value)}>
                <span className="radio-dot" />
                <div><strong>{title}</strong><small>{hint}</small></div>
              </div>
            ))}
          </div>
          <span className="combined-label">Совмещенная роль:</span>
          <div className={`combined-option ${combined ? 'selected' : ''}`} onClick={() => setCombined(!combined)}>
            <span className="radio-dot" /><span>Игрок и секундант другого игрока</span>
          </div>
          {(role === 'adviser' || combined) && (
            <div className="player-field">
              <label>Игрок:</label>
              <input className="text-input" value={player} onChange={e => setPlayer(e.target.value)} placeholder="фамилия и имя" />
            </div>
          )}
          {isTeam && role === 'player' && (
            <div className="team-player-field">
              <label>Сокомандник:</label>
              <input className="text-input" value={teammate} onChange={e => setTeammate(e.target.value)} placeholder="фамилия и имя" />
              <label className="team-checkbox">
                <input type="checkbox" checked={needTeammate} onChange={e => setNeedTeammate(e.target.checked)} />
                <span>хочу сокомандника</span>
              </label>
            </div>
          )}
          <div className="consents">
            <label className="consent">
              <input type="checkbox" checked={consentData} onChange={e => setConsentData(e.target.checked)} />
              <span>Согласен на обработку персональных данных и фото- и видеосъемку на турнире</span>
            </label>
            <label className="consent">
              <input type="checkbox" checked={consentRules} onChange={e => setConsentRules(e.target.checked)} />
              <span>Обязуюсь соблюдать правила турнира</span>
            </label>
          </div>
          {error && <p className="spreadsheet-state error" role="alert">{error}</p>}
          <button
            className="primary-button"
            style={{ width: '240px' }}
            disabled={!role || !consentsGiven || submitting}
            title={!consentsGiven ? 'Отметьте оба согласия' : undefined}
            onClick={handleContinue}
          >
            {role === 'judge' ? 'Далее: выбор слотов' : submitting ? 'Отправляем...' : 'Отправить заявку'}
          </button>
        </div>
      </div>
    </Layout>
  );
}