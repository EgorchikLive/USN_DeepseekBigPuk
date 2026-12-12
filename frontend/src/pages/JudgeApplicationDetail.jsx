import { useEffect, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import Layout from '../components/Layout';
import { fetchJudgeApplication, getSpreadsheetError } from '../api/spreadsheet';

export default function JudgeApplicationDetail() {
  const navigate = useNavigate();
  const location = useLocation();
  const { applicationId, competitionId } = useParams();
  const [loadedState, setLoadedState] = useState({
    applicationId: null,
    application: null,
    error: '',
  });
  const loading = !location.state?.application
    && loadedState.applicationId !== applicationId;
  const application = location.state?.application
    || (loadedState.applicationId === applicationId ? loadedState.application : null);
  const error = location.state?.application
    ? ''
    : loadedState.applicationId === applicationId
      ? loadedState.error
      : '';
  const tournamentId = competitionId
    || application?.tournament_id
    || String(application?.id || '').match(/^(.*)-\d+-JUDGE_\d+$/i)?.[1];
  const statusLabels = {
    pending: 'На рассмотрении',
    approved: 'Подтверждена',
    confirmed: 'Подтверждена',
    rejected: 'Отклонена',
    declined: 'Отклонена',
    reserve: 'В резерве',
  };
  const judgeName = application?.name || application?.full_name || '';
  const judgeId = application?.judge_id || application?.user_id || '';
  const returnTo = location.state?.returnTo || (
    tournamentId
      ? `/organizer/tournaments/${tournamentId}/applications`
      : '/judge-applications'
  );

  useEffect(() => {
    if (location.state?.application) return undefined;
    let active = true;
    fetchJudgeApplication(applicationId, competitionId)
      .then(data => {
        if (active) {
          setLoadedState({
            applicationId,
            application: data,
            error: '',
          });
        }
      })
      .catch(loadError => {
        if (active) {
          setLoadedState({
            applicationId,
            application: null,
            error: getSpreadsheetError(loadError),
          });
        }
      });

    return () => { active = false; };
  }, [applicationId, competitionId, location.state]);

  return (
    <Layout title="USN · Заявка судьи">
      <div className="judge-detail-page">
        <button className="judge-detail-back" onClick={() => navigate(returnTo)}>
          ← К ответам
        </button>
        {loading && <p className="spreadsheet-state">Загружаем заявку...</p>}
        {error && <p className="spreadsheet-state error" role="alert">{error}</p>}
        {!loading && !error && application && (
          <>
            {application.tournament_title && (
              <p className="judge-detail-tournament">
                {[application.tournament_title, application.tournament_format]
                  .filter(Boolean)
                  .join(' · ')}
                {application.tournament_dates?.length
                  ? ` · ${application.tournament_dates.join(' · ')}`
                  : ''}
              </p>
            )}
            <h1 style={{ margin: '8px 0 4px', fontSize: 22 }}>
              Заявка судьи{judgeName ? `: ${judgeName}` : judgeId ? `: ${judgeId}` : ''}
            </h1>
            <p style={{ margin: '0 0 16px', fontSize: 13, color: '#626e82' }}>
              Данные судьи и его доступность по слотам. Назначение в слоты делается в распределении турнира.
            </p>
            {tournamentId && (
              <button
                className="primary-button"
                style={{ width: 240, marginBottom: 20 }}
                onClick={() => navigate(`/organizer/tournaments/${encodeURIComponent(tournamentId)}`)}
              >
                К распределению турнира
              </button>
            )}
            <div className="judge-detail-layout">
              <section className="judge-personal">
                <h2>Данные судьи</h2>
                <ReadOnlyField label="Фамилия и имя" value={judgeName} />
                <ReadOnlyField label="ID судьи" value={judgeId} />
                <ReadOnlyField label="Роль" value="Судья" />
                <ReadOnlyField label="Город" value={application.city} />
                <ReadOnlyField label="Клуб / школа" value={application.club} />
                <ReadOnlyField label="Как представить участникам" value={application.introduction} />
                <ReadOnlyField label="Telegram" value={application.telegram} />
                <ReadOnlyField
                  label="Статус заявки"
                  value={statusLabels[String(application.status || '').toLowerCase()] || application.status}
                />
              </section>

              <section className="judge-detail-slots">
                <h2>Доступность по слотам</h2>
                {application.availability.length ? (
                  application.availability.map((item, index) => (
                    <article className="judge-availability-response" key={`${item.period}-${index}`}>
                      <strong>{item.period}</strong>
                      <span>{item.answer}</span>
                    </article>
                  ))
                ) : (
                  <p className="spreadsheet-state">Слоты доступности не указаны.</p>
                )}
              </section>
            </div>
          </>
        )}
      </div>
    </Layout>
  );
}

function ReadOnlyField({ label, value }) {
  if (!value) return null;
  return (
    <div className="judge-field">
      <span>{label}</span>
      <div className="judge-readonly-value">{value}</div>
    </div>
  );
}
