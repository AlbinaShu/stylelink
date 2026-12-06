import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import PublicHeader from '../../shared/ui/PublicHeader/PublicHeader';
import shell from '../../shared/ui/PublicHeader/PublicHeader.module.css';
import Button from '../../shared/ui/Button/Button';
import { MISSING_SOURCE, readMeasurements } from '../../features/onboarding/model/flow';
import styles from './Onboarding.module.css';

export default function RecommendationsPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const variant = params.get('variant') === 'B' ? 'B' : 'A';
  const measurements = readMeasurements();
  return <div id="top" className={shell.page}>
    <PublicHeader variant={variant} />
    <main id="main-content" className={`${shell.container} ${styles.main} ${styles.recommendationsMain}`}>
      <div className={styles.progress}><span className={styles.tag} aria-current="step">Шаг 1/3. Фасоны по параметрам</span></div>
      <div className={styles.heading}><h1>Больше свободы в выборе</h1><p className={styles.description} data-missing-source="body-analysis">{MISSING_SOURCE}</p></div>
      <div className={styles.measureTags}>{[['height', 'Рост'], ['chest', 'Грудь'], ['waist', 'Талия'], ['hips', 'Бёдра']].map(([key, label]) => <span className={styles.tag} key={key}>{label} {measurements[key as keyof typeof measurements] || MISSING_SOURCE}{measurements[key as keyof typeof measurements] ? ' см' : ''}</span>)}<Link className={styles.textLink} to={`/measurements?variant=${variant}`}>Изменить параметры</Link></div>
      <div className={styles.recommendations}>{['Комфортная посадка', 'Силуэт по желанию', 'Ваши акценты'].map((title, index) => <article className={styles.recommendation} key={title}><span>0{index + 1}</span><h2>{title}</h2><p data-missing-source="body-recommendation">{MISSING_SOURCE}</p></article>)}</div>
      <section className={styles.recommendationsCta}><div><h2>Теперь подберём реальные вещи?</h2><p>Параметры уже заполнены. Укажите повод и бюджет, затем создайте аккаунт, чтобы получить подборку.</p><small>1 бесплатный подбор на аккаунт · 3 образа с Яндекс Маркета</small></div><Button title="Подобрать 3 образа бесплатно" size="lg" block onClick={() => navigate(`/preferences?variant=${variant}`)} /></section>
      <p className={styles.note}>Рекомендации — отправная точка. Любой фасон можно носить, если вам в нём комфортно.</p>
    </main>
  </div>;
}
