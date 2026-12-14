import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Alert } from 'antd';
import { ArrowLeftOutlined, ArrowRightOutlined, ReloadOutlined } from '@ant-design/icons';
import Brand from '../../shared/ui/Brand/Brand';
import Button from '../../shared/ui/Button/Button';
import LanguageSwitcher from '../../shared/ui/LanguageSwitcher/LanguageSwitcher';
import { useLanguage } from '../../shared/i18n/LanguageContext';
import { useAuth } from '../../features/auth/hooks/useAuth';
import { getProfile } from '../../features/profile/api/profile.api';
import { getBodyAdvice, type BodyAdvice, type BodyMeasurements, type BodyShape } from '../../features/body-advice/api';
import styles from './BodyAdvicePage.module.css';

const STORAGE = 'stylelink-body-advice-v1';
type Fields = Record<'height' | 'chest' | 'waist' | 'hips' | 'shoe_size' | 'foot_length', string> & { gender: 'female' | 'male' };
interface SavedAdvice { fields: Fields; measurements: BodyMeasurements; result: BodyAdvice; seen: Record<string, string[]> }
const emptyFields: Fields = { gender: 'female', height: '', chest: '', waist: '', hips: '', shoe_size: '', foot_length: '' };
const inputs = [
  { key: 'height', label: 'Рост, см', placeholder: 'Например, 170', min: 120, max: 230, required: true },
  { key: 'chest', label: 'Обхват груди, см', placeholder: 'Например, 96', min: 50, max: 200, required: true },
  { key: 'waist', label: 'Обхват талии, см', placeholder: 'Например, 76', min: 40, max: 220, required: true },
  { key: 'hips', label: 'Обхват бёдер, см', placeholder: 'Например, 102', min: 50, max: 220, required: true },
  { key: 'shoe_size', label: 'Размер обуви (RU)', placeholder: 'Например, 39', min: 25, max: 55, required: false },
  { key: 'foot_length', label: 'Длина стопы, см', placeholder: 'Например, 25,5', min: 15, max: 36, required: false },
] as const;

function restore(): SavedAdvice | null {
  try {
    const saved = JSON.parse(sessionStorage.getItem(STORAGE) || 'null') as SavedAdvice | null;
    if (!saved?.result?.options?.length || !saved.measurements || !saved.fields || !saved.seen) return null;
    // Previous results can still point at the first set of SVG illustrations.
    for (const option of [saved.result.shape, ...saved.result.options]) {
      option.image = option.image.replace(/\.svg$/, '.png');
    }
    if (saved.measurements.gender === 'male' && !saved.result.options.some(option => option.id === 'hourglass')) {
      saved.result.options.push({ id: 'hourglass', name: 'Песочные часы', image: '/images/body-shapes/male-hourglass.png' });
    }
    return saved;
  } catch { return null; }
}

export default function BodyAdvicePage() {
  const { t } = useLanguage();
  const { isLoggedIn } = useAuth();
  const navigate = useNavigate();
  const [saved] = useState(restore);
  const [fields, setFields] = useState<Fields>(saved?.fields ?? emptyFields);
  const [result, setResult] = useState<BodyAdvice | null>(saved?.result ?? null);
  const [measurements, setMeasurements] = useState<BodyMeasurements | null>(saved?.measurements ?? null);
  const [editing, setEditing] = useState(!saved);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const seen = useRef<Record<string, string[]>>(saved?.seen ?? {});
  const dirty = useRef(false);
  const inFlight = useRef(false);
  const resultHeading = useRef<HTMLHeadingElement>(null);
  const formHeading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    if (!isLoggedIn || saved) return;
    let active = true;
    void getProfile().then(profile => {
      if (!profile || !active || dirty.current) return;
      setFields(current => ({ ...current,
        gender: profile.gender === 'male' ? 'male' : 'female',
        height: profile.height ? String(profile.height) : '',
        chest: profile.chest ? String(profile.chest) : '',
        waist: profile.waist ? String(profile.waist) : '',
        hips: profile.hips ? String(profile.hips) : '',
        shoe_size: profile.shoe_size ? String(profile.shoe_size) : '',
      }));
    }).catch(() => undefined);
    return () => { active = false; };
  }, [isLoggedIn, saved]);

  function updateField(key: keyof Fields, value: string) {
    dirty.current = true;
    setFields(current => ({ ...current, [key]: value }));
    setErrors(current => ({ ...current, [key]: '' }));
    setError(null);
  }

  async function recommend(values: BodyMeasurements, shape?: BodyShape) {
    if (inFlight.current) return;
    inFlight.current = true;
    setPending(true);
    setError(null);
    try {
      const historyKey = `${values.gender}:${shape ?? ''}`;
      const response = await getBodyAdvice(values, shape, shape ? seen.current[historyKey] ?? [] : []);
      const key = `${values.gender}:${response.shape.id}`;
      // The first classification has no selected shape yet, so retrieve an unseen set if necessary.
      const final = !shape && seen.current[key]?.length
        ? await getBodyAdvice(values, response.shape.id, seen.current[key]) : response;
      const currentIds = final.sections.map(section => section.id);
      seen.current[key] = final.cycle_reset ? currentIds : [...(seen.current[key] ?? []), ...currentIds];
      setResult(final);
      setMeasurements(values);
      setEditing(false);
      try { sessionStorage.setItem(STORAGE, JSON.stringify({ fields, measurements: values, result: final, seen: seen.current })); } catch { /* Continue without browser persistence. */ }
      requestAnimationFrame(() => { resultHeading.current?.focus(); window.scrollTo({ top: 0 }); });
    } catch { setError(t('Не удалось получить рекомендации. Попробуйте ещё раз.')); }
    finally { setPending(false); inFlight.current = false; }
  }

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const nextErrors: Record<string, string> = {};
    const values: Record<string, number | null> = {};
    for (const input of inputs) {
      const raw = fields[input.key].trim().replace(',', '.');
      const value = Number(raw);
      if (!raw && !input.required) { values[input.key] = null; continue; }
      if (!/^\d+(\.\d+)?$/.test(raw) || !Number.isFinite(value) || value < input.min || value > input.max) {
        nextErrors[input.key] = t('Укажите значение от {min} до {max}.', { min: input.min, max: input.max });
      }
      values[input.key] = value;
    }
    setErrors(nextErrors);
    const firstInvalid = inputs.find(input => nextErrors[input.key]);
    if (firstInvalid) { document.getElementById(`body-${firstInvalid.key}`)?.focus(); return; }
    void recommend({ ...values, gender: fields.gender } as BodyMeasurements);
  }

  function continueToOutfit() {
    if (!measurements) return;
    try { sessionStorage.setItem('stylelink-body-handoff', JSON.stringify(measurements)); } catch { /* Navigation still works. */ }
    navigate(isLoggedIn ? '/outfit-generation' : '/auth?mode=register');
  }

  return <div className={styles.page}>
    <header className={styles.header}>
      <Link to={isLoggedIn ? '/main' : '/'} aria-label="AI StyleLink"><Brand /></Link>
      <nav><LanguageSwitcher /><Link to={isLoggedIn ? '/main' : '/auth'}>{isLoggedIn ? t('Мои образы') : t('Войти')}</Link></nav>
    </header>
    <main className={styles.main}>
      {editing ? <>
        <p className={styles.eyebrow}>{t('Фасоны по параметрам')}</p>
        <div className={styles.formLayout}>
          <section>
            <h1 ref={formHeading} tabIndex={-1}>{t('Какие фасоны вам подойдут?')}</h1>
            <p className={styles.lead}>{t('Укажите параметры, чтобы получить рекомендации по посадке и фасонам. Регистрация не нужна.')}</p>
            <form className={styles.form} onSubmit={submit} noValidate>
              <fieldset className={styles.gender} disabled={pending}>
                <legend>{t('Для кого подбираем')}</legend>
                {(['female', 'male'] as const).map(gender => <label key={gender}>
                  <input type="radio" name="gender" value={gender} checked={fields.gender === gender} onChange={() => updateField('gender', gender)} />
                  <span>{gender === 'female' ? t('Женщина') : t('Мужчина')}</span>
                </label>)}
              </fieldset>
              <div className={styles.fields}>
                {inputs.map(input => <div key={input.key} className={styles.field}>
                  <label htmlFor={`body-${input.key}`}>{t(input.label)}{!input.required && <span> · {t('необязательно')}</span>}</label>
                  <input id={`body-${input.key}`} type="text" inputMode="decimal" value={fields[input.key]}
                    placeholder={t(input.placeholder)} maxLength={6} disabled={pending} required={input.required}
                    aria-invalid={Boolean(errors[input.key])} aria-describedby={errors[input.key] ? `${input.key}-error` : undefined}
                    onChange={event => updateField(input.key, event.target.value)} />
                  {errors[input.key] && <span className={styles.fieldError} id={`${input.key}-error`}>{errors[input.key]}</span>}
                </div>)}
              </div>
              <details className={styles.measureHelp}><summary>{t('Как правильно измерить параметры')}</summary>
                <p>{t('Измеряйте по телу, не затягивая ленту. Грудь и бёдра — по самой широкой части, талию — по естественной линии сгиба. Держите ленту горизонтально.')}</p>
                <p>{t('Размер обуви и длина стопы не влияют на тип фигуры. Их можно указать для следующего подбора вещей.')}</p>
              </details>
              {error && <Alert type="error" showIcon title={error} />}
              <Button block htmlType="submit" title={t('Получить рекомендации')} isLoading={pending} />
              <p className={styles.caption}>{t('Параметры используются для расчёта пропорций. Результат сохраняется в этой вкладке браузера.')}</p>
            </form>
            <p className={styles.caption}>{t('Все фигуры разные. Здесь нет «правильных» параметров.')}</p>
          </section>
          <aside className={styles.aside}>
            <h2>{t('Одежда должна подходить вам.')}</h2>
            <img src="/images/body-advice-editorial.webp" alt={t('Три разных силуэта в повседневных образах')} />
            <p>{t('Вы сами выбираете, что подчеркнуть и какую посадку предпочесть. Мы предложим варианты, а решение за вами.')}</p>
          </aside>
        </div>
      </> : result && measurements && <>
        <button type="button" className={styles.back} onClick={() => { setEditing(true); setError(null); requestAnimationFrame(() => formHeading.current?.focus()); }}>
          <ArrowLeftOutlined /> {t('Изменить параметры')}
        </button>
        <h1 ref={resultHeading} tabIndex={-1}>{t('Больше свободы в выборе')}</h1>
        <p className={styles.lead}>{t('Фасоны, ткани и детали, с которых можно начать.')}</p>
        <div className={styles.resultLayout}>
          <section className={styles.figureCard}>
            <img className={styles.figure} src={result.shape.image} alt={t('Схема пропорций фигуры')} />
            <h2>{t(result.shape.name)}</h2>
            <p>{measurements.height} {t('см')} · {measurements.chest} / {measurements.waist} / {measurements.hips}</p>
          </section>
          <section className={styles.advice} aria-busy={pending}>
            <p className={styles.explanation}>{result.explanation}</p>
            <p className={styles.note}>{t('Это ориентир по обхватам. Ширина плеч и особенности посадки могут менять впечатление от силуэта.')}</p>
            <div className={styles.adviceCards}>
              {result.sections.map(section => <article key={section.id}><h2>{t(section.title)}</h2><p>{section.text}</p></article>)}
            </div>
            {error && <Alert type="error" showIcon title={error} />}
            <button type="button" className={styles.refresh} disabled={pending} onClick={() => { void recommend(measurements, result.shape.id); }}>
              <ReloadOutlined spin={pending} /> {t('Другие советы для этого силуэта')}
            </button>
            <details className={styles.otherShapes}>
              <summary>{t('Другой силуэт описывает вас точнее?')}</summary>
              <p>{t('Выберите подходящую схему — советы обновятся.')}</p>
              <div className={styles.shapeOptions}>
                {result.options.map(option => <button type="button" key={option.id} disabled={pending}
                  aria-pressed={option.id === result.shape.id} onClick={() => { void recommend(measurements, option.id); }}>
                  <img src={option.image} alt="" /><span>{t(option.name)}</span>
                </button>)}
              </div>
            </details>
          </section>
        </div>
        <section className={styles.continue}>
          <div><h2>{t('Теперь подберём реальные вещи?')}</h2><p>{t('Ваши параметры уже заполнены. Дальше — повод, стиль и бюджет.')}</p></div>
          <Button title={isLoggedIn ? t('Подобрать образы') : t('Создать аккаунт и подобрать образы')} suffix={<ArrowRightOutlined />} onClick={continueToOutfit} />
        </section>
        <p className={styles.caption}>{t('Рекомендации — отправная точка. Любой фасон можно носить, если вам в нём комфортно.')}</p>
      </>}
    </main>
  </div>;
}
