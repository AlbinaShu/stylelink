// Development-only gallery; excluded from the production entrypoint.
import { useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Input } from 'antd';
import { LanguageProvider } from '../src/shared/i18n/LanguageProvider';
import Button from '../src/shared/ui/Button/Button';
import '../src/styles/index.css';
import './ui-preview.css';

function Preview() {
  const [saved, setSaved] = useState(false);
  const [loading, setLoading] = useState(false);
  return (
    <main className="ui-preview">
      <header><a href="/">AI StyleLink</a><span>Компоненты · этап 1</span></header>
      <h1>Общая основа интерфейса</h1>
      <p>Проверяем кнопки, поля и оформление перед сборкой страниц.</p>
      <section>
        <h2>Кнопки</h2>
        <p>Основная, дополнительная и текстовая. Все используют общие настройки.</p>
        <div className="ui-preview-row">
          <Button title="Собрать образ" size="lg" onClick={() => setSaved(!saved)} />
          <Button title="Изменить мерки" variant="secondary" size="lg" />
          <Button title="Назад" variant="text" size="lg" />
        </div>
        <p role="status">{saved ? 'Нажатие работает. Это локальная проверка, данные не отправлены.' : 'Нажмите «Собрать образ», чтобы проверить отклик.'}</p>
        <div className="ui-preview-row">
          <Button title="Маленькая" size="sm" />
          <Button title="Обычная" />
          <Button title="Большая" size="lg" />
        </div>
        <div className="ui-preview-row">
          <Button title="Недоступно" isDisabled />
          <Button title="Недоступно" variant="secondary" isDisabled />
          <Button title="Недоступно" variant="text" isDisabled />
          <Button title="Подбираем образы" isLoading />
        </div>
        <Button title={loading ? 'Проверяем…' : 'Проверить загрузку'} variant="secondary" isLoading={loading}
          onClick={() => { setLoading(true); window.setTimeout(() => setLoading(false), 1000); }} />
      </section>
      <section>
        <h2>Поля и тема</h2>
        <p>Поля Ant Design получают цвета и скругления из тех же CSS-переменных.</p>
        <label htmlFor="preview-height">Рост, см</label>
        <Input id="preview-height" type="number" min={100} max={230} placeholder="Например, 164" />
      </section>
      <section><h2>На всю ширину</h2><Button title="Продолжить" size="lg" block /></section>
    </main>
  );
}

createRoot(document.getElementById('root')!).render(<LanguageProvider><Preview /></LanguageProvider>);
