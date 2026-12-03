import { useLocation, useNavigate } from 'react-router-dom';
import Layout from '../components/Layout';

export default function ApplicationSent() {
  const navigate = useNavigate();
  const location = useLocation();
  const isJudge = location.state?.role === 'judge';
  const application = location.state?.application;
  const isLocal = application?.storage_mode === 'local';

  return (
    <Layout title="USN">
      <div className="sent-page">
        <div className="sent-circle">✓</div>
        <h1>Заявка отправлена</h1>
        <div className="sent-pills">
          <span>{isLocal ? 'Локальная база' : 'USN API'}</span>
          {application?.id && <span>ID заявки: {application.id}</span>}
          {application?.status && <span>Статус: {application.status}</span>}
        </div>
        <p className="sent-text">
          {isLocal
            ? 'Заявка сохранена на сервере, но пока не передана в USN API.'
            : isJudge
              ? 'Заявка и выбранные слоты отправлены во внешнюю систему турниров.'
              : 'Заявка отправлена во внешнюю систему турниров.'}
        </p>
        <div className="sent-actions">
          <button className="primary-button" onClick={() => navigate('/tournaments')}>На главную</button>
          <button className="primary-button" onClick={() => navigate('/applications')}>Мои заявки</button>
        </div>
      </div>
    </Layout>
  );
}
