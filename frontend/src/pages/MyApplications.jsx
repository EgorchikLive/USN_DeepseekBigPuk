import { useNavigate } from 'react-router-dom';
import Layout from '../components/Layout';

export default function MyApplications() {
  const navigate = useNavigate();

  return (
    <Layout title="USN · Мои заявки">
      <div className="applications-page">
        <section className="applications-empty">
          <h1>Личные заявки</h1>
          <p>
            Для просмотра заявки откройте нужный турнир и введите email,
            указанный при регистрации. Личный кабинет с историей заявок пока
            не подключён.
          </p>
          <button
            className="primary-button"
            onClick={() => navigate('/tournaments')}
          >
            К турнирам
          </button>
        </section>
      </div>
    </Layout>
  );
}
