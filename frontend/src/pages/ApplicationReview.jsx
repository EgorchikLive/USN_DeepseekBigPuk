import { useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import Layout from '../components/Layout';
import apiClient from '../api/client';
import { getSpreadsheetError } from '../api/spreadsheet';

export default function ApplicationReview() {
  const navigate = useNavigate();
  const location = useLocation();
  const state = location.state || {};
  const tournament = state.tournament;
  const profile = state.profile || {};
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const format = tournament?.format || 'Формат не указан';
  const roleLabels = { adviser: 'Секундант', player: 'Игрок', viewer: 'Зритель', judge: 'Судья' };
  const roleLabel = roleLabels[state.role] || 'Игрок';
  const teamRole = format.toLowerCase().includes('команд');

  const submitApplication = async () => {
    setSubmitting(true);
    setError('');
    try {
      const currentRole = state.role === 'judge'
        ? 'Voter'
        : state.role.charAt(0).toUpperCase() + state.role.slice(1);
      const { data: application } = await apiClient.post('/registration/', {
        competition_id: String(state.competitionId || tournament?.id || ''),
        email: profile.email,
        phone: profile.phone,
        full_name: profile.full_name,
        company: profile.company,
        club: profile.club,
        position: profile.position,
        country: profile.country,
        city: profile.city,
        current_role: currentRole,
        linked_participant_id: state.player || null,
        combined: Boolean(state.combined),
        time_slot_ids: state.role === 'judge'
          ? (state.slots || []).map(slotId => {
            const slot = tournament?.schedule?.find(item => item.id === slotId);
            return Number(slot?.time_slot_id ?? slotId);
          })
          : [],
      });
      navigate('/register/sent', {
        state: { ...state, roleLabel, application },
      });
    } catch (submitError) {
      setError(getSpreadsheetError(submitError));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Layout title="USN" rightContent={tournament?.format || 'Проверка заявки'}>
      <div className="review-page">
        <h1>Проверка заявки</h1>
        <div className="review-layout">
          <aside className="review-side">
            <div className="review-tournament">
              <h2>{tournament?.title || 'Турнир'}</h2>
              <span className="review-format">{format}</span>
              <p>{tournament?.dates?.join(' · ') || 'Дата не указана'}</p>
              <span className="review-role-label">Роль:</span>
              <span className="review-role">{roleLabel}</span>
              {state.role === 'judge' && (
                <div className="review-slots">
                  <span>Слоты:</span>
                  <div>
                    {state.slots?.length
                      ? state.slots.map(slotId => {
                        const slot = tournament?.schedule?.find(item => item.id === slotId);
                        return <span key={slotId}>{slot ? `${slot.time} · ${slot.phase || ''}` : slotId}</span>;
                      })
                      : <span>Слоты не выбраны</span>}
                  </div>
                  <button type="button" onClick={() => navigate('/slots/change', { state })}>← К изменению слотов</button>
                </div>
              )}
            </div>
            <div className="review-consents">
              {[1, 2, 3].map(item => (
                <label key={item}>
                  <input type="checkbox" defaultChecked />
                  <span>Согласие на обработку персональных данных<br />и фото-видеосъёмку на турнире</span>
                </label>
              ))}
            </div>
          </aside>

          <div className="review-form">
            <Field label="Email" value={profile.email} />
            <Field label="Телефон" value={profile.phone} />
            <Field label="ФИО" value={profile.full_name} />
            <Field label="Страна" value={profile.country} />
            <Field label="Город" value={profile.city} />
            <Field label="Компания" value={profile.company} />
            <Field label="Клуб / школа" value={profile.club} />
            <Field label="Должность" value={profile.position} />

            {state.role === 'adviser' && (
              <Field label="Выбранный игрок" value={state.player} />
            )}
            {teamRole && state.role === 'player' && (
              <div className="review-team">
                <span>Состав команды</span>
                <div className="review-team-members">
                  {[profile.full_name, state.teammate].filter(Boolean).map((name, index) => (
                    <span key={`${name}-${index}`}>{name}</span>
                  ))}
                  {!profile.full_name && !state.teammate && <span>Состав не заполнен</span>}
                </div>
              </div>
            )}
            {error && <p className="spreadsheet-state error" role="alert">{error}</p>}
            <button
              className="primary-button review-submit"
              disabled={submitting}
              onClick={submitApplication}
            >
              {submitting ? 'Отправляем...' : 'Сохранить / Отправить'}
            </button>
          </div>
        </div>
      </div>
    </Layout>
  );
}

function Field({ label, value }) {
  return (
    <label className="review-field">
      <span>{label}</span>
      <input value={value || ''} readOnly />
    </label>
  );
}
