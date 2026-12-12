import { useLocation, useNavigate } from 'react-router-dom';
import Layout from '../components/Layout';

export default function ApplicationSent() {
  const navigate = useNavigate();
  const location = useLocation();
  const isJudge = location.state?.role === 'judge';

  return (
    <Layout title="USN">
      <div className="sent-page">
        <div className="sent-circle">✓</div>
        <h1>Заявка принята</h1>
        <p className="sent-text">
          {isJudge
            ? 'Организатор рассмотрит заявку и выбранные слоты. Статус заявки можно посмотреть в разделе «Мои заявки».'
            : 'Организатор рассмотрит заявку. Статус заявки можно посмотреть в разделе «Мои заявки».'}
        </p>
        <div className="sent-actions">
          <button className="primary-button" onClick={() => navigate('/tournaments')}>На главную</button>
          <button className="primary-button" onClick={() => navigate('/applications')}>Мои заявки</button>
        </div>
      </div>
    </Layout>
  );
}
