import { Alert, Button } from 'antd';
import { useNavigate } from 'react-router-dom';
import { useLanguage } from '../../../../shared/i18n/LanguageContext';
import type { IGeneration } from '../../types';
import styles from './GenerationFailure.module.css';

const CATEGORY_NAMES: Record<string, string> = {
  top: 'Верх', bottom: 'Брюки или юбка', shoes: 'Обувь', outerwear: 'Верхняя одежда',
  accessory: 'Аксессуары', dress: 'Платье',
};

export default function GenerationFailure({ generation }: { generation: IGeneration }) {
  const { t } = useLanguage();
  const navigate = useNavigate();
  const failure = generation.failure;
  const details = failure?.details;
  const missing = details?.missing?.map(category => t(CATEGORY_NAMES[category] ?? category)).join(', ');
  return <section className={styles.root}>
    <Alert showIcon type={failure?.kind === 'no_matches' ? 'warning' : 'error'}
      title={t(failure?.title ?? 'Не удалось завершить подбор')}
      description={<div className={styles.message}>
        <p>{t(failure?.message ?? 'Во время подбора произошла ошибка. Подробная причина не сохранена.')}</p>
        {missing && <p>{t('Не найдены категории — {categories}.', { categories: missing })}</p>}
        {details?.minimum_outfit_price != null && <p>{t('Самый доступный найденный комплект — {price} ₽.', {
          price: Math.ceil(details.minimum_outfit_price).toLocaleString('ru-RU'),
        })}</p>}
        <p>{t(failure?.suggestion ?? 'Повторите попытку. Если ошибка повторится, сообщите номер подбора в поддержку.')}</p>
      </div>} />
    <p className={styles.refund}>{t('Неудачный подбор не расходует доступные попытки.')}</p>
    <div className={styles.actions}>
      <Button type="primary" onClick={() => navigate('/outfit-generation', {
        state: { generationDraft: generation },
      })}>{t('Изменить запрос и параметры')}</Button>
      <Button onClick={() => navigate('/main')}>{t('К моим подборам')}</Button>
    </div>
    <p className={styles.reference}>{t('Номер подбора — {id}', { id: generation.id })}</p>
  </section>;
}
