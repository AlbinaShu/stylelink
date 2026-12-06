import type { ReactNode } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import LandingPage from './pages/LandingPage/LandingPage';
import MeasurementsPage from './pages/MeasurementsPage/MeasurementsPage';
import RecommendationsPage from './pages/Onboarding/RecommendationsPage';
import PreferencesPage from './pages/Onboarding/PreferencesPage';
import AccountPage from './pages/Onboarding/AccountPage';
import ResultsPage from './pages/ResultsPage/ResultsPage';
import GenerationWaiting from './shared/ui/GenerationWaiting/GenerationWaiting';
import AuthFlowPage from './pages/Onboarding/AuthFlowPage';
import MainPage from './pages/MainPage/MainPage';
import OutfitsPage from './pages/OutfitsPage/OutfitsPage';
import PlansPage from './pages/PlansPage/PlansPage';
import ProfilePage from './pages/ProfilePage/ProfilePage';
import SupportPage from './pages/SupportPage/SupportPage';
import OutfitGenerationPage from './pages/OutfitGenerationPage/OutfitGenerationPage';
import GenerationLoadingPage from './pages/GenerationLoadingPage/GenerationLoadingPage';
import GenerationResultsPage from './pages/GenerationResultsPage/GenerationResultsPage';
import { useAuth } from './features/auth/hooks/useAuth';
import SurveyPopup from './features/survey/components/SurveyPopup/SurveyPopup';
import SurveyEmailPage from './pages/SurveyEmailPage/SurveyEmailPage';
import { useSessionLifecycle } from './features/experiment-events/hooks/useSessionLifecycle';

interface IRouteProps {
  children: ReactNode;
}

function ProtectedRoute({ children }: IRouteProps) {
  const { isLoggedIn } = useAuth();
  useSessionLifecycle();

  return isLoggedIn
    ? <>
        {children}
        <SurveyPopup />
      </>
    : <Navigate to="/" replace />;
}

export function AppRouter() {
  return (
    <Routes>
      <Route
        path="/"
        element={<LandingPage />}
      />

      <Route
        path="/auth"
        element={<AuthFlowPage />}
      />

      <Route path="/survey" element={<SurveyEmailPage />} />
      <Route path="/measurements" element={<MeasurementsPage />} />
      <Route path="/recommendations" element={<RecommendationsPage />} />
      <Route path="/preferences" element={<PreferencesPage />} />
      <Route path="/account" element={<AccountPage />} />
      <Route path="/results" element={<ResultsPage />} />
      <Route path="/results/:generationId" element={<ResultsPage />} />
      <Route path="/waiting" element={<GenerationWaiting />} />

      <Route
        path="/main"
        element={
          <ProtectedRoute>
            <MainPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/outfits"
        element={
          <ProtectedRoute>
            <OutfitsPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/outfit-generation"
        element={
          <ProtectedRoute>
            <OutfitGenerationPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/outfit-generation/:generationId/loading"
        element={
          <ProtectedRoute>
            <GenerationLoadingPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/outfit-generation/:generationId/results"
        element={
          <ProtectedRoute>
            <GenerationResultsPage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/profile"
        element={
          <ProtectedRoute>
            <ProfilePage />
          </ProtectedRoute>
        }
      />

      <Route
        path="/support"
        element={
          <ProtectedRoute>
            <SupportPage />
          </ProtectedRoute>
        }
      />

      <Route path="/plans" element={
        <ProtectedRoute><PlansPage /></ProtectedRoute>
      } />

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
