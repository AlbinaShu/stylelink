import { useLocation, useNavigate } from 'react-router-dom';
import styles from './PublicHeader.module.css';

export default function PublicHeader({ variant = 'A' }: { variant?: 'A' | 'B' }) {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const home = pathname === '/' ? '' : `/?variant=${variant}`;

  return (
    <>
      <a href="#main-content" className={styles.skipLink}>Перейти к содержимому</a>
      <header className={styles.header}>
        <div className={`${styles.container} ${styles.headerInner}`}>
          <a href={home || '#top'} className={styles.brand}>AI StyleLink</a>
          <nav className={styles.nav} aria-label="Основная навигация">
            <a href={`${home}#how-it-works`}>Как это работает</a>
            <a href={`${home}#outfit-example`}>Пример образа</a>
            <a href={`${home}#pricing`}>Тарифы</a>
          </nav>
          <button type="button" className={styles.login} onClick={() => navigate(`/auth?mode=login&variant=${variant}`)}>Войти</button>
        </div>
      </header>
    </>
  );
}
