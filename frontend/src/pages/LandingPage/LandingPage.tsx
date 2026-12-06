import { useState } from 'react';
import { Modal } from 'antd';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { landingVariants, landingUi } from './landing-content';
import {
  LandingHero, LandingBenefits, LandingHowItWorks, LandingExample,
  LandingPricing, LandingFaq, LandingFooter,
} from './LandingSections';
import styles from './LandingPage.module.css';
import PublicHeader from '../../shared/ui/PublicHeader/PublicHeader';
import { experimentVariant } from '../../features/onboarding/model/flow';

function LandingPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const variant = experimentVariant('entry', searchParams.get('variant'));
  const copy = landingVariants[variant];
  const [dialog, setDialog] = useState<{ title: string; text: string } | null>(null);

  const onStart = () => {
    navigate(`/measurements?variant=${variant}`);
  };

  return (
    <div id="top" className={styles.page} data-landing-variant={variant}>
      <PublicHeader variant={variant} />
      <main id="main-content">
        <LandingHero variant={variant} copy={copy} onStart={onStart} />
        <LandingBenefits />
        <LandingHowItWorks copy={copy} />
        <LandingExample copy={copy} onStart={onStart} />
        <LandingPricing copy={copy} onStart={onStart}
          onPlan={title => setDialog({ title, text: landingUi.paymentUnavailable })} />
        <LandingFaq />
      </main>
      <LandingFooter copy={copy} onStart={onStart}
        onDocument={title => setDialog({ title, text: landingUi.documentUnavailable })} />
      <Modal open={dialog !== null} title={dialog?.title} onCancel={() => setDialog(null)}
        footer={null} className={styles.dialog}>
        <p>{dialog?.text}</p>
      </Modal>
    </div>
  );
}

export default LandingPage;
