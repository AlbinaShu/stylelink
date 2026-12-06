import Button from '../../shared/ui/Button/Button';
import type { ReactNode } from 'react';
import { benefits, faqColumns, legalDocuments, plans } from './landing-content';
import type { LandingCopy, LandingVariant } from './landing-content';
import styles from './LandingPage.module.css';

interface ActionProps { copy: LandingCopy; onStart: () => void }

function ResponsiveCopy({ desktop, mobile }: { desktop: ReactNode; mobile: ReactNode }) {
  return <><span className={styles.desktopOnly}>{desktop}</span><span className={styles.mobileOnly}>{mobile}</span></>;
}

export function LandingHero({ variant, copy, onStart }: ActionProps & { variant: LandingVariant }) {
  return (
    <section className={`${styles.hero} ${variant === 'A' ? styles.heroA : styles.heroB}`} aria-labelledby="landing-title">
      <div className={`${styles.container} ${styles.heroGrid}`}>
        <div className={styles.heroCopy}>
          <span className={styles.tag}>{copy.tag}</span>
          <h1 id="landing-title"><ResponsiveCopy desktop={copy.title.map((line, index) => <span key={line}>{index > 0 && <br />}{line}</span>)} mobile={variant === 'B' ? <>Готовые образы.<br />Без сотни<br />карточек.</> : copy.title.map((line, index) => <span key={line}>{index > 0 && <br />}{line}</span>)} /></h1>
          <p className={styles.heroDescription}><ResponsiveCopy desktop={copy.description} mobile={variant === 'B' ? 'Вещи с Яндекс Маркета и Wildberries — под ваши параметры, повод и бюджет. С рекомендацией размера.' : copy.description} /></p>
          <Button title={copy.action} size="lg" onClick={onStart} className={styles.heroButton} />
          <p className={styles.heroNote}><ResponsiveCopy desktop={copy.note} mobile={variant === 'B' ? 'Первый подбор — 3 образа с Яндекс Маркета бесплатно. Подборка доступна в вашем аккаунте.' : copy.note} /></p>
          <div className={styles.marketplaces}><span className={styles.tag}>Яндекс Маркет</span><span className={styles.tag}>Wildberries</span></div>
        </div>
        <img className={styles.heroImage} src="/images/landing-people.png" width="1536" height="1024" alt="Три женщины разного роста и телосложения в повседневных образах" fetchPriority="high" />
      </div>
    </section>
  );
}

export function LandingBenefits() {
  return (
    <section className={styles.benefits} aria-labelledby="benefits-title">
      <div className={styles.container}>
        <h2 id="benefits-title"><ResponsiveCopy desktop="Не подгоняйте себя под одежду." mobile="Одежда под вас." /></h2>
        <p className={styles.sectionDescription}><ResponsiveCopy desktop="Подберём одежду под вас: рост, пропорции и комфортную посадку." mobile="Учитываем рост и пропорции, рекомендуем размер и собираем образ в рамках бюджета." /></p>
        <div className={styles.threeColumns}>
          {benefits.map((benefit, index) => <article className={styles.benefitCard} key={benefit.title}>
            <span className={styles.cardNumber}>{String(index + 1).padStart(2, '0')}</span>
            <h3><ResponsiveCopy desktop={benefit.title} mobile={index === 0 ? 'Ваша посадка' : benefit.title} /></h3><p><ResponsiveCopy desktop={benefit.text} mobile={index === 0 ? 'Plus-size, высокий или невысокий рост — начнём с ваших параметров.' : index === 1 ? 'Покажем, на какие параметры и таблицу продавца опираемся.' : benefit.text} /></p>
          </article>)}
        </div>
      </div>
    </section>
  );
}

export function LandingHowItWorks({ copy }: { copy: LandingCopy }) {
  const steps = [
    { title: <>01 / Ваши параметры<br />и пожелания</>, text: copy.firstStep },
    { title: <>02 / ИИ находит<br />подходящие вещи</>, text: copy.secondStep },
    { title: <>03 / Три образа,<br />готовые к покупке</>, text: copy.thirdStep },
  ];
  return (
    <section id="how-it-works" className={styles.how} aria-labelledby="how-title">
      <div className={styles.container}>
        <div className={styles.sectionHeading}>
          <span className={styles.eyebrow}>Как это работает</span>
          <h2 id="how-title"><ResponsiveCopy desktop="От ваших параметров к готовым образам" mobile="Как это работает" /></h2>
          <p>{copy.howIntro}</p>
        </div>
        <div className={styles.threeColumns}>{steps.map((step, index) => <article className={styles.step} key={index}>
          <h3><ResponsiveCopy desktop={step.title} mobile={['01 / Параметры и пожелания', '02 / ИИ ищет вещи и размеры', '03 / Три готовых образа'][index]} /></h3><p>{step.text}</p>
        </article>)}</div>
      </div>
    </section>
  );
}

export function LandingExample({ copy, onStart }: ActionProps) {
  return (
    <section id="outfit-example" className={styles.example} aria-labelledby="example-title">
      <div className={`${styles.container} ${styles.exampleGrid}`}>
        <img src="/images/landing-outfit.png" width="1024" height="1024" loading="lazy" alt="Пример образа: коричневый жакет, светлые брюки, кеды и бордовая сумка" />
        <div className={styles.exampleCopy}>
          <span className={styles.exampleTag}>Пример результата</span>
          <h2 id="example-title"><ResponsiveCopy desktop={<>Один из трёх образов.<br />Всё сочетается.</>} mobile="Один из трёх образов." /></h2>
          <p><ResponsiveCopy desktop="Пример образа с Яндекс Маркета: жакет, брюки, кеды и сумка. У каждой вещи — цена и рекомендация размера." mobile="Пример образа с Яндекс Маркета: жакет, брюки, кеды и сумка. Товары и цены демонстрационные." /></p>
          <strong className={styles.examplePrice}>10 770 ₽ из 12 000 ₽</strong>
          <small>Демонстрационный образ. Цены и товары — примеры.</small>
          <Button title={copy.action} size="lg" onClick={onStart} className={styles.exampleButton} />
        </div>
      </div>
    </section>
  );
}

export function LandingPricing({ copy, onStart, onPlan }: ActionProps & { onPlan: (title: string) => void }) {
  return (
    <section id="pricing" className={styles.pricing} aria-labelledby="pricing-title">
      <div className={styles.container}>
        <div className={styles.sectionHeading}>
          <span className={styles.eyebrow}>Тарифы</span>
          <h2 id="pricing-title">Первый подбор — бесплатно</h2>
          <p><ResponsiveCopy desktop="Создайте аккаунт и получите 3 образа. Для следующих подборов выберите пакет." mobile="Создайте аккаунт и получите 3 образа. Затем можно выбрать пакет подборов." /></p>
        </div>
        <div className={styles.freePlan}>
          <div><h3><ResponsiveCopy desktop="Первое знакомство — бесплатно" mobile="Первое знакомство" /></h3><strong className={styles.freePrice}>Бесплатно</strong><p>1 бесплатный подбор на аккаунт — 3 образа из товаров Яндекс Маркета</p></div>
          <Button title={copy.action} size="lg" onClick={onStart} />
        </div>
        <div className={styles.threeColumns}>{plans.map(plan => <article className={`${styles.planCard} ${plan.featured ? styles.featured : ''} ${plan.original ? styles.planWithOriginal : ''}`} key={plan.id}>
          <h3>{plan.title}</h3>
          <div className={styles.planPriceBlock}>
            {plan.original && <div className={styles.originalPrice}><s>{plan.original}</s><span>по отдельности</span></div>}
            <div className={styles.planPrice}><strong>{plan.price}</strong></div>
          </div>
          <p className={styles.planAmount}>{plan.amount}</p>
          <p className={styles.planMarketplaces}>Яндекс Маркет + Wildberries</p>
          <Button title="Выбрать пакет" size="lg" block onClick={() => onPlan(plan.title)} />
        </article>)}</div>
        <small className={styles.pricingNote}>Стоимость пакетов сравнена с покупкой подборов по одному за 499 ₽. Вещи оплачиваются отдельно.</small>
      </div>
    </section>
  );
}

export function LandingFaq() {
  return (
    <section className={styles.faq} aria-labelledby="faq-title">
      <div className={styles.container}>
        <h2 id="faq-title"><ResponsiveCopy desktop="Перед первым подбором" mobile="Частые вопросы" /></h2>
        <div className={styles.faqColumns}>{faqColumns.map((column, index) => <div key={index}>{column.map((item, itemIndex) => <article key={item.title}><h3><ResponsiveCopy desktop={item.title} mobile={index === 0 && itemIndex === 0 ? 'Нужно ли фото?' : index === 1 && itemIndex === 0 ? 'Где покупать?' : item.title} /></h3><p><ResponsiveCopy desktop={item.text} mobile={index === 0 && itemIndex === 0 ? 'Нет, достаточно указать параметры.' : item.text} /></p></article>)}</div>)}</div>
      </div>
    </section>
  );
}

export function LandingFooter({ copy, onStart, onDocument }: ActionProps & { onDocument: (title: string) => void }) {
  return (
    <footer className={styles.footer}>
      <section className={styles.footerCta}>
        <div className={`${styles.container} ${styles.footerCtaInner}`}>
          <div><h2><ResponsiveCopy desktop="Вещи, в которых вы — это вы." mobile="Вещи для вашей жизни." /></h2><p>{copy.footerNote}</p></div>
          <Button title={copy.action} size="lg" className={styles.heroButton} onClick={onStart} />
        </div>
      </section>
      <div className={styles.container}>
        <div className={styles.footerColumns}>
          <div><a className={styles.brand} href="#top">AI StyleLink</a><p>Образы под ваши параметры,<br />повод и бюджет.</p></div>
          <nav aria-label="Сервис"><h3>Сервис</h3><a href="#how-it-works">Как это работает</a><a href="#pricing">Тарифы</a><a href="mailto:aistylelink@gmail.com">Поддержка</a></nav>
          <nav aria-label="Документы"><h3>Документы</h3>{legalDocuments.map(title => <button type="button" key={title} onClick={() => onDocument(title)}>{title}</button>)}</nav>
        </div>
        <div className={styles.footerBottom}><span>© 2026 AI StyleLink</span></div>
      </div>
    </footer>
  );
}
