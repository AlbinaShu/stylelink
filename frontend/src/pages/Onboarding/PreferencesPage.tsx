import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import PublicHeader from '../../shared/ui/PublicHeader/PublicHeader';
import shell from '../../shared/ui/PublicHeader/PublicHeader.module.css';
import Button from '../../shared/ui/Button/Button';
import { MISSING_SOURCE, PREFERENCES_KEY, buildPrompt, hasMeasurements, preferenceLocation, readMeasurements, readPreferences, styleOptions, seasonOptions } from '../../features/onboarding/model/flow';
import type { Preferences } from '../../features/onboarding/model/flow';
import styles from './Onboarding.module.css';

export default function PreferencesPage() {
  const [params] = useSearchParams();
  const variant = params.get('variant') === 'B' ? 'B' : 'A';
  const navigate = useNavigate();
  const [values, setValues] = useState(readPreferences);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(true);
  const measurements = readMeasurements();
  useEffect(() => { try { sessionStorage.setItem(PREFERENCES_KEY, JSON.stringify(values)); setSaved(true); } catch { setSaved(false); } }, [values]);
  const change = <K extends keyof Preferences>(key: K, value: Preferences[K]) => { setValues(current => ({ ...current, [key]: value })); setError(''); };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!hasMeasurements()) { setError('Сначала укажите параметры тела и размер обуви или длину стопы.'); return; }
    if (!values.request.trim()) { setError('Расскажите, какой образ вам нужен.'); return; }
    const budget = Number(values.budget.replace(/\s/g, '').replace(',', '.'));
    if (!Number.isFinite(budget) || budget <= 0) { setError('Укажите бюджет больше 0 ₽.'); return; }
    if (!preferenceLocation(values).valid) { setError('Укажите город (до 150 символов) и выберите сезон.'); return; }
    if (buildPrompt(values).length > 500) { setError('Сократите пожелания: общий объём — до 500 символов.'); return; }
    if (!saved) { setError('Не удалось сохранить параметры в браузере. Разрешите хранение данных, чтобы продолжить.'); return; }
    navigate(`/account?variant=${variant}`);
  };
  const field = (key: Exclude<keyof Preferences, 'styles'>, label: string, placeholder: string) => <label className={styles.field}><span>{label}</span><input className={styles.input} name={key} value={values[key]} placeholder={placeholder} inputMode={key === 'budget' ? 'decimal' : undefined} maxLength={key === 'city' ? 150 : 500} onChange={event => change(key, event.target.value)} /></label>;
  return <div id="top" className={shell.page}>
    <PublicHeader variant={variant} />
    <main id="main-content" className={`${shell.container} ${styles.main} ${styles.requestMain} ${variant === 'B' ? styles.requestMainB : ''}`}>
      <Link className={styles.back} to={variant === 'A' ? '/recommendations?variant=A' : '/measurements?variant=B'}>Назад</Link>
      <div className={styles.progress}><span className={styles.tag} aria-current="step">Шаг 2/3. Ваш запрос</span></div>
      <div className={styles.preferencesGrid}>
        <div><h1>Какой образ нужен?</h1><p className={styles.preferencesDescription}>{variant === 'A' ? 'Рекомендации уже учтены. Добавьте повод, стиль и бюджет.' : 'Параметры сохранены. Укажите повод, стиль и бюджет.'}</p>
          <form className={`${styles.form} ${styles.requestForm} ${variant === 'A' ? styles.requestFormA : ''}`} onSubmit={submit} noValidate><h2>Повод и пожелания</h2>
            {variant === 'A' && <section className={styles.fasonSummary} aria-label="Фасоны по вашим параметрам"><h3>Фасоны по вашим параметрам</h3><p>{MISSING_SOURCE}</p></section>}
            <label className={styles.requestText}><span>Ваш текст:</span><textarea name="request" value={values.request} maxLength={500} placeholder="В офис и на прогулку. Хочу свободную посадку." onChange={event => change('request', event.target.value)} /></label>
            <fieldset className={styles.optionGroup}><legend>Стиль — можно выбрать несколько</legend><div className={`${styles.optionChips} ${styles.styleChips}`}>{styleOptions.map(style => <button className={styles.optionChip} type="button" key={style} aria-pressed={values.styles.includes(style)} onClick={() => change('styles', values.styles.includes(style) ? values.styles.filter(item => item !== style) : [...values.styles, style])}>{style}</button>)}</div></fieldset>
            {variant === 'B' && <p className={styles.styleHint}>Можно не выбирать — предложим нейтральные варианты.</p>}
            <div className={styles.twoColumns}>{field('budget', 'Бюджет одного образа, ₽', '12 000')}{field('city', 'Город', 'Москва')}</div>
            <fieldset className={styles.optionGroup}><legend>Сезон</legend><div className={styles.optionChips}>{seasonOptions.map(season => <button className={`${styles.optionChip} ${styles.seasonChip}`} type="button" key={season.value} aria-pressed={values.season === season.value} onClick={() => change('season', season.value)}>{season.label}</button>)}</div></fieldset>
            {field('include', 'Что включить в образ', 'Жакет, брюки, обувь и сумка')}{field('fit', 'Что важно для посадки', 'Не обтягивать живот, брюки не подшивать')}{field('exclude', 'Что исключить — необязательно', 'Каблуки, шерсть')}
            <p className={styles.hint}>Для первого бесплатного подбора нужен аккаунт. Ваш запрос сохранится.</p>
            {error && <p role="alert" className={styles.error}>{error}</p>}
            <Button title="Получить 3 образа бесплатно" htmlType="submit" size="lg" block className={styles.next} />
          </form>
        </div>
        <aside className={styles.summary}><h2>Ваши параметры</h2><strong>{measurements.height || MISSING_SOURCE} см · {measurements.chest || MISSING_SOURCE} / {measurements.waist || MISSING_SOURCE} / {measurements.hips || MISSING_SOURCE}</strong><p className={styles.missing}>{MISSING_SOURCE}<br />{MISSING_SOURCE}<br />{MISSING_SOURCE}</p><Link className={styles.textLink} to={`/measurements?variant=${variant}`}>Изменить параметры</Link><h3>Первый бесплатный подбор</h3><span className={styles.tag}>Яндекс Маркет</span><small>3 образа с Яндекс Маркета. Если подходящих вещей не найдётся, предложим изменить условия.</small></aside>
      </div>
    </main>
  </div>;
}
