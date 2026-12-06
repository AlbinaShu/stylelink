import { useState } from 'react';
import type { FormEvent } from 'react';
import { Modal } from 'antd';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import PublicHeader from '../../shared/ui/PublicHeader/PublicHeader';
import publicStyles from '../../shared/ui/PublicHeader/PublicHeader.module.css';
import Button from '../../shared/ui/Button/Button';
import { useMeasurementsDraft, validateMeasurements } from '../../features/onboarding/model/useMeasurementsDraft';
import type { MeasurementKey } from '../../features/onboarding/model/useMeasurementsDraft';
import { measurementInstructions, measurementsFields, measurementsVariants, shoeFields } from './measurements-content';
import styles from './MeasurementsPage.module.css';
import { MISSING_SOURCE } from '../../features/onboarding/model/flow';

export default function MeasurementsPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const variant = searchParams.get('variant')?.toUpperCase() === 'B' ? 'B' : 'A';
  const copy = measurementsVariants[variant];
  const { values, update, isSaved } = useMeasurementsDraft();
  const [errors, setErrors] = useState<Partial<Record<MeasurementKey, string>>>({});
  const [status, setStatus] = useState('');
  const [dialog, setDialog] = useState<'measure' | 'terms' | null>(null);

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const nextErrors = validateMeasurements(values);
    setErrors(nextErrors);
    const firstInvalid = [...measurementsFields, ...shoeFields].find(({ key }) => nextErrors[key]);
    if (firstInvalid) {
      setStatus('');
      document.getElementById(`measurement-${firstInvalid.key}`)?.focus();
      return;
    }
    if (!isSaved) { setStatus('Не удалось сохранить параметры в браузере. Разрешите хранение данных, чтобы продолжить.'); return; }
    navigate(variant === 'A' ? '/recommendations?variant=A' : '/preferences?variant=B');
  };

  return (
    <div id="top" className={`${publicStyles.page} ${styles.screen}`} data-measurements-variant={variant}>
      <PublicHeader variant={variant} />
      <main id="main-content" className={`${publicStyles.container} ${styles.main}`}>
        {variant === 'B' && <Link className={styles.back} to="/?variant=B">Назад</Link>}
        <div className={styles.progress}>
          <span className={styles.tag}>{copy.tag}</span>
          {copy.breadcrumb && <span className={styles.breadcrumb} aria-current="step">{copy.breadcrumb}</span>}
        </div>
        <div className={styles.columns}>
          <div className={styles.formColumn}>
            <h1>{copy.title}</h1>
            <p className={styles.description}>{copy.description}</p>
            <form className={styles.form} onSubmit={submit} noValidate>
              <div className={styles.formHeading}>
                <h2>параметры в сантиметрах</h2>
              </div>
              <div className={styles.fields}>
                {[...measurementsFields, ...shoeFields].map(field => <div className={styles.field} key={field.key}>
                  <label htmlFor={`measurement-${field.key}`}>{field.label}</label>
                  <input id={`measurement-${field.key}`} name={field.key} type="text" inputMode="decimal" autoComplete="off"
                    value={values[field.key]} placeholder={field.placeholder} maxLength={12} required={field.key !== 'shoe_size' && field.key !== 'foot_length'}
                    aria-invalid={Boolean(errors[field.key])} aria-describedby={[errors[field.key] ? `error-${field.key}` : '', field.key === 'shoe_size' || field.key === 'foot_length' ? 'shoe-hint' : ''].filter(Boolean).join(' ') || undefined}
                    onChange={event => {
                      update(field.key, event.target.value);
                      setErrors(current => ({ ...current, [field.key]: undefined, ...(field.key === 'shoe_size' || field.key === 'foot_length' ? { shoe_size: undefined, foot_length: undefined } : {}) }));
                      setStatus('');
                    }} />
                  {errors[field.key] && <p className={styles.fieldError} id={`error-${field.key}`}>{errors[field.key]}</p>}
                </div>)}
              </div>
              <p id="shoe-hint" className={styles.shoeHint}>Заполните хотя бы одно поле: размер обуви или длину стопы. Если знаете оба значения, укажите оба.</p>
              <p className={styles.hint}>Измеряйте по телу без утягивания сантиметровой ленты.</p>
              <Button htmlType="submit" title={copy.action} size="lg" block className={styles.submit} />
              <p className={styles.consent}>Нажимая кнопку, вы соглашаетесь на обработку параметров для подбора.{' '}
                <button type="button" className={styles.termsButton} onClick={() => setDialog('terms')}>Условия обработки данных.</button>
              </p>
              {status && <p role="status" className={styles.status}>{status}</p>}
            </form>
            <p className={styles.bodyNote}>Все фигуры разные. Здесь нет «правильных» параметров.</p>
          </div>
          <aside className={styles.aside} aria-labelledby="comfort-title">
            <span className={styles.tag}>ВАЖНО ТОЛЬКО ВАШЕ УДОБСТВО</span>
            <h2 id="comfort-title">Одежда должна<br />подходить вам.</h2>
            <img src="/images/landing-people.png" width="1536" height="1024" alt="Три женщины разного роста и телосложения в повседневных образах" />
            <p>Вы сами выбираете, что подчеркнуть и какую посадку предпочесть. AI даст варианты и объяснит рекомендации.</p>
            <small>Не знаете параметры? Вернитесь к этому шагу после измерения — данные можно изменить.</small>
          </aside>
        </div>
      </main>
      <Modal open={dialog !== null} title={dialog === 'measure' ? 'Как измерить параметры' : 'Условия обработки данных'}
        onCancel={() => setDialog(null)} footer={null} className={styles.modal}>
        {dialog === 'measure' ? <>
          <p>Измеряйте по телу, держите ленту горизонтально и не затягивайте её.</p>
          <dl>{measurementInstructions.map(item => <div key={item.title}><dt>{item.title}</dt><dd>{item.text}</dd></div>)}</dl>
        </> : <p>{MISSING_SOURCE}</p>}
      </Modal>
    </div>
  );
}
