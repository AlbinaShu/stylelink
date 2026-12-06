import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useAuth } from '../../features/auth/hooks/useAuth';
import { onboardingError, startOnboardingGeneration } from '../../features/onboarding/api/onboarding.api';
import { hasMeasurements } from '../../features/onboarding/model/flow';
import Button from '../../shared/ui/Button/Button';
import shell from '../../shared/ui/PublicHeader/PublicHeader.module.css';
import styles from './AuthFlowPage.module.css';

export default function AuthFlowPage({ funnel = false }: { funnel?: boolean }) {
  const [params, setParams] = useSearchParams();
  const variant = params.get('variant') === 'B' ? 'B' : 'A';
  const mode = params.get('mode') === 'login' ? 'login' : params.get('mode') === 'register' || funnel ? 'register' : 'login';
  const auth = useAuth();
  const navigate = useNavigate();
  const [stage, setStage] = useState<'credentials' | 'code'>('credentials');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [resendAt, setResendAt] = useState(0);
  const [now, setNow] = useState(Date.now());
  const pending = useRef(false);
  const verified = useRef(false);
  const resendSeconds = Math.max(0, Math.ceil((resendAt - now) / 1000));

  useEffect(() => {
    if (!funnel && auth.isLoggedIn && !pending.current) navigate('/profile', { replace: true });
  }, [auth.isLoggedIn, navigate, funnel]);

  useEffect(() => {
    if (!resendAt) return;
    const timer = window.setInterval(() => {
      const time = Date.now(); setNow(time);
      if (time >= resendAt) window.clearInterval(timer);
    }, 500);
    return () => window.clearInterval(timer);
  }, [resendAt]);

  const startCooldown = () => { const time = Date.now(); setNow(time); setResendAt(time + 30000); };
  const credentials = () => ({ email: email.trim().toLowerCase(), password });
  const editEmail = () => { setStage('credentials'); setCode(''); verified.current = false; setError(''); };
  const switchMode = () => {
    if (pending.current) return;
    editEmail(); setPassword('');
    const next = new URLSearchParams(params); next.set('mode', mode === 'login' ? 'register' : 'login');
    setParams(next, { replace: true });
  };
  const finish = async () => {
    setPassword(''); setCode(''); auth.setRegistrationInProgress(false);
    if (!funnel) { navigate('/profile', { replace: true }); return; }
    const returnTo = params.get('returnTo');
    if (returnTo && /^\/results\/[a-f0-9-]+(?:\?|$)/i.test(returnTo)) { navigate(returnTo, { replace: true }); return; }
    if (!hasMeasurements()) { navigate(`/measurements?variant=${variant}`); return; }
    const generation = await startOnboardingGeneration();
    if (!generation?.id) throw new Error('missing_generation_id');
    navigate(`/results/${generation.id}?variant=${variant}`, { replace: true });
  };
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (pending.current) return;
    setError('');
    if (auth.isLoggedIn && funnel) {
      // Preserve the explicit generation action for an already signed-in user.
    } else if (stage === 'code') {
      if (!/^\d{6}$/.test(code)) { setError('Введите 6 цифр из письма.'); document.getElementById('auth-code')?.focus(); return; }
    } else {
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) { setError('Введите корректный email.'); document.getElementById('auth-email')?.focus(); return; }
      if (password.length < (mode === 'register' ? 8 : 1)) { setError(mode === 'register' ? 'Пароль должен содержать не менее 8 символов.' : 'Введите пароль.'); document.getElementById('auth-password')?.focus(); return; }
    }
    pending.current = true; setLoading(true);
    try {
      if (auth.isLoggedIn && funnel) { await finish(); return; }
      if (stage === 'code') {
        if (!verified.current) { await auth.verifyCode(credentials().email, code); verified.current = true; }
        const response = await auth.register(credentials());
        if (!response.access_token) throw new Error('missing_access_token');
        await finish();
      } else if (mode === 'login') {
        const response = await auth.login(credentials());
        if (!response.access_token) throw new Error('missing_access_token');
        await finish();
      } else {
        const response = await auth.identify(credentials().email);
        if (response?.exists === true) {
          const loginResponse = await auth.login(credentials());
          if (!loginResponse.access_token) throw new Error('missing_access_token');
          setPassword(''); setCode(''); auth.setRegistrationInProgress(false);
          // Keep the request draft; an existing account resumes from its profile.
          navigate('/profile', { replace: true });
          return;
        }
        if (response?.exists !== false) throw new Error('missing_identification');
        await auth.requestCode(credentials().email);
        setStage('code'); setCode(''); verified.current = false; startCooldown();
        requestAnimationFrame(() => document.getElementById('auth-code')?.focus());
      }
    } catch (reason) { setError(reason instanceof Error && reason.message === 'generation_limit_exhausted' ? 'Доступные подборы закончились.' : reason instanceof Error && reason.message === 'incomplete_onboarding_draft' ? 'Заполните параметры и пожелания перед подбором.' : onboardingError(reason)); }
    finally { pending.current = false; setLoading(false); }
  };
  const resend = async () => {
    if (pending.current || resendSeconds > 0) return;
    pending.current = true; setLoading(true); setError('');
    try { await auth.requestCode(credentials().email); verified.current = false; setCode(''); startCooldown(); }
    catch (reason) { setError(onboardingError(reason)); }
    finally { pending.current = false; setLoading(false); }
  };

  return <div className={`${shell.page} ${styles.screen}`}>
    <main id="main-content" className={styles.card} aria-labelledby="auth-title">
      {stage === 'code' && !auth.isLoggedIn ? <button type="button" className={styles.textAction} onClick={editEmail} disabled={loading}>Назад</button> : <Link className={styles.textAction} to={funnel ? `/preferences?variant=${variant}` : `/?variant=${variant}`}>Назад</Link>}
      <Link className={styles.brand} to={`/?variant=${variant}`}>AI StyleLink</Link>
      {funnel && stage === 'credentials' && mode === 'register' && <span className={styles.step} aria-current="step">Шаг 3 из 3 · Аккаунт</span>}
      <h1 id="auth-title">{auth.isLoggedIn && funnel ? 'Получите свои 3 образа' : stage === 'code' ? 'Подтвердите почту' : mode === 'login' ? 'Войдите в аккаунт' : funnel ? 'Зарегистрируйтесь, чтобы получить подборку' : 'Создайте аккаунт'}</h1>
      <p className={styles.intro}>{auth.isLoggedIn && funnel ? 'Вы вошли в аккаунт. Можно перейти к подбору образов.' : stage === 'code' ? 'Отправили на вашу почту шестизначный код. Введите его, чтобы завершить регистрацию.' : funnel && mode === 'register' ? 'Первый подбор на аккаунт — бесплатно: 3 образа под ваш запрос из товаров Яндекс Маркета.' : 'Подбирайте образы без сотни просмотренных карточек товаров'}</p>
      <form className={styles.form} onSubmit={submit} noValidate>
        {!auth.isLoggedIn && (stage === 'code' ? <label className={styles.field} htmlFor="auth-code"><span>Код из письма</span><input id="auth-code" className={styles.code} inputMode="numeric" autoComplete="one-time-code" value={code} maxLength={6} placeholder="— — — — — —" disabled={loading} onChange={event => { setCode(event.target.value.replace(/\D/g, '').slice(0, 6)); setError(''); }} /></label> : <>
          <label className={styles.field} htmlFor="auth-email"><span>Электронная почта</span><input id="auth-email" name="email" type="email" autoComplete="email" placeholder="Введите email" value={email} maxLength={254} disabled={loading} onChange={event => { setEmail(event.target.value); setError(''); }} /></label>
          <label className={styles.field} htmlFor="auth-password"><span>Пароль</span><input id="auth-password" name="password" type="password" autoComplete={mode === 'login' ? 'current-password' : 'new-password'} placeholder={mode === 'login' ? 'Введите пароль' : 'Не менее 8 символов'} value={password} maxLength={128} disabled={loading} onChange={event => { setPassword(event.target.value); setError(''); }} /></label>
        </>)}
        {!auth.isLoggedIn && stage === 'credentials' && mode === 'register' && <p className={styles.consent}>Нажимая «Создать аккаунт», вы принимаете условия сервиса и политику конфиденциальности.</p>}
        {error && <p className={styles.error} role="alert">{error}</p>}
        <Button title={auth.isLoggedIn && funnel ? 'Получить образы' : stage === 'code' ? funnel ? 'Подтвердить и получить подборку' : 'Подтвердить и открыть профиль' : mode === 'login' ? 'Войти' : 'Создать аккаунт'} htmlType="submit" size="lg" block className={styles.submit} isLoading={loading} />
      </form>
      {!auth.isLoggedIn && (stage === 'code' ? <>
        <button type="button" className={styles.textAction} onClick={editEmail} disabled={loading}>Изменить почту</button>
        {resendSeconds > 0 ? <p className={styles.resend}>Повторная отправка кода — через {resendSeconds} секунд.</p> : <button type="button" className={`${styles.textAction} ${styles.resendAction}`} onClick={resend} disabled={loading}>Отправить код повторно</button>}
      </> : <button type="button" className={styles.textAction} onClick={switchMode} disabled={loading}>{mode === 'login' ? 'Нет аккаунта? Зарегистрироваться' : 'Уже есть аккаунт? Войти'}</button>)}
    </main>
  </div>;
}
