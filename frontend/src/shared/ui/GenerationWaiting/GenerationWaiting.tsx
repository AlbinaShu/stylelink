import { Loading3QuartersOutlined } from '@ant-design/icons';
import { Link } from 'react-router-dom';
import type { ReactNode } from 'react';
import shell from '../PublicHeader/PublicHeader.module.css';
import styles from './GenerationWaiting.module.css';

interface Props {
  variant?: 'A' | 'B';
  children?: ReactNode;
}

export default function GenerationWaiting({ variant = 'A', children }: Props) {
  return <div className={`${shell.page} ${styles.page}`}>
    <header className={styles.header}><div className={`${shell.container} ${styles.headerInner}`}>
      <Link className={shell.brand} to={`/?variant=${variant}`}>AI StyleLink</Link>
      <Link className={styles.menu} to="/profile">Меню</Link>
    </div></header>
    <main id="main-content" className={`${shell.container} ${styles.main}`}>
      <section className={styles.panel} role="status" aria-live="polite" aria-labelledby="waiting-title">
        <h1 id="waiting-title">Ищем подходящие вам товары, чтобы собрать образ</h1>
        <Loading3QuartersOutlined spin className={styles.spinner} aria-hidden="true" />
        <p>Ожидание может занять 4–5 минут. Можно закрыть страницу и вернуться к результату позже.</p>
      </section>
      {children}
    </main>
  </div>;
}
